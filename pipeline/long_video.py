#!/usr/bin/env python3
"""Long-form mode: one 16:9 step-by-step tutorial (~7-10 min) per day.

Like tutorial Shorts, every step comes ONLY from official docs fetched during
the run; commands not found verbatim in the docs are dropped. Topics live in
data/long_topics.json and are never repeated (dedup against earlier long
videos in data/posted.csv as well as the backlog's own used flags).
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import timedelta
from pathlib import Path

from pipeline.common import (
    CHANNEL_URL,
    KIND_LONG,
    ROOT,
    WORK_DIR,
    clamp_description,
    fit_tags,
    now_utc,
    parse_iso,
    read_posted,
    slugify,
    today_ist,

    prefer_open_llm_topics,
)
from pipeline.dedup import long_conflict
from pipeline.docfetch import DocFetchError, fetch_doc_text
from pipeline.growth import VOICES, collapse_adjacent_repeats, collapse_scene_narrations, normalize_hook, series_line, stable_index
from pipeline.images import attach_backgrounds
from pipeline.tutorials import command_in_source, fetch_sources, resolve_logo

LONG_TOPICS_PATH = ROOT / "data" / "long_topics.json"
LONG_TOPIC = "LONG_TUTORIAL"
MAX_TOPIC_TRIES = 4
MAX_DOC_FAILURES = 10
MAX_TOPIC_FAILURES = 3
DOC_RETRY_HOURS = 6
# Long scripts need the strongest free-tier models; the lite models often answer
# "docs not enough" or write scripts that are too short. Shorts keep lite first.
LONG_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
MIN_CHAPTERS, MAX_CHAPTERS = 5, 9
MIN_WORDS, MAX_WORDS = 900, 1900  # ~7-14 min at the long-video voice rate
LOW_BACKLOG = 10

# Varied wording/layout per video so uploads never look templated.
INTRO_LINES = (
    "By the end of this video you will have it working on your own machine.",
    "Follow along step by step; every command here comes from the official docs.",
    "Grab a coffee, open your laptop, and let's do this together.",
    "No fluff: just the exact steps, in the order a beginner needs them.",
    "Pause whenever you need to. Each chapter is one clear task.",
)
OUTRO_LINES = (
    "If this helped, subscribe to Naveen Daily for a new full tutorial every day.",
    "Tell me in the comments which tool you want next, and subscribe so you don't miss it.",
    "Save this video for later, and subscribe for daily step-by-step tech tutorials.",
    "That's it. Like the video if it worked for you, and subscribe for more guides.",
)
LAYOUTS = ("sidebar-left", "sidebar-right", "card-bottom")
PALETTES = (
    {"bg": "#0A1F44", "accent": "#FFB300", "accent2": "#4FC3F7"},
    {"bg": "#1B0F33", "accent": "#00E5FF", "accent2": "#FF4081"},
    {"bg": "#062A23", "accent": "#FFD600", "accent2": "#69F0AE"},
    {"bg": "#2A0A0A", "accent": "#FF6D00", "accent2": "#FFF59D"},
    {"bg": "#0B0F1A", "accent": "#00B8D4", "accent2": "#FFAB40"},
)


class SkipLong(Exception):
    """No long video could be made this run."""


def load_long_backlog(path: Path = LONG_TOPICS_PATH) -> dict:
    if not path.exists():
        return {"topics": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_long_backlog(data: dict, path: Path = LONG_TOPICS_PATH) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def long_candidates(data: dict, rows: list[dict], topic_id: str | None = None) -> list[dict]:
    topics = data.get("topics") or []
    if topic_id:
        return [t for t in topics if t.get("id") == topic_id]
    used = [t for t in topics if t.get("used")]
    used.sort(key=lambda t: str(t.get("used_date") or ""))
    last_cat = used[-1].get("category") if used else None
    out = []
    for t in topics:
        if t.get("used") or t.get("skipped"):
            continue
        retry_after = parse_iso(t.get("retry_after"))
        if retry_after and now_utc() < retry_after:
            continue
        dup = long_conflict(t.get("title") or "", t.get("sources") or [], rows)
        if dup:
            print(f"Dedup: skipping long topic {t.get('id')} (too close to '{dup.get('headline')}')", flush=True)
            continue
        # a new long topic must also differ from every other used long topic
        if any(long_conflict(t.get("title") or "", t.get("sources") or [],
                             [{"headline": u.get("title"), "source_url": (u.get("sources") or [""])[0], "kind": KIND_LONG}])
               for u in used):
            continue
        out.append(t)
    fresh = [t for t in out if t.get("category") != last_cat]
    repeat = [t for t in out if t.get("category") == last_cat]
    ordered = prefer_open_llm_topics(fresh) + prefer_open_llm_topics(repeat)
    # Try untouched topics before ones whose retry delay has elapsed.
    return [t for t in ordered if not t.get("retry_after")] + [t for t in ordered if t.get("retry_after")]


def mark_long_used(topic_id: str, video_url: str | None = None, path: Path = LONG_TOPICS_PATH) -> int:
    data = load_long_backlog(path)
    for t in data.get("topics") or []:
        if t.get("id") == topic_id:
            t["used"] = True
            t["used_date"] = today_ist()
            if video_url:
                t["video_url"] = video_url
    save_long_backlog(data, path)
    left = sum(1 for t in data.get("topics") or [] if not t.get("used"))
    if left < LOW_BACKLOG:
        print(f"WARNING: long-video backlog low ({left} left) - add topics to data/long_topics.json", flush=True)
    return left


def mark_long_skipped(topic_id: str, reason: str, path: Path = LONG_TOPICS_PATH) -> None:
    """Permanently retire a topic whose docs cannot support a valid long script."""
    data = load_long_backlog(path)
    for t in data.get("topics") or []:
        if t.get("id") == topic_id:
            t["skipped"] = True
            t["skipped_date"] = today_ist()
            t["skipped_reason"] = (reason or "")[:200]
    save_long_backlog(data, path)


def defer_long_topic(topic_id: str, reason: str, path: Path = LONG_TOPICS_PATH,
                     *, retire_after: int | None = MAX_TOPIC_FAILURES,
                     hours: int = DOC_RETRY_HOURS) -> None:
    """Persist a failed topic's cooldown so later runs try other topics first."""
    try:
        data = load_long_backlog(path)
        for t in data.get("topics") or []:
            if t.get("id") != topic_id:
                continue
            now = now_utc()
            t["last_failure_at"] = now.isoformat(timespec="seconds")
            t["last_failure_reason"] = (reason or "")[:300]
            if retire_after is not None:
                count = int(t.get("failure_count") or 0) + 1
                t["failure_count"] = count
                if count >= retire_after and not t.get("skipped"):
                    t["skipped"] = True
                    t["skipped_date"] = today_ist()
                    t["skipped_reason"] = (reason or "")[:200]
            delay = hours * (4 ** (min(int(t.get("failure_count") or 1), 2) - 1)) if retire_after is not None else hours
            t["retry_after"] = (now + timedelta(hours=delay)).isoformat(timespec="seconds")
            if t.get("skipped"):
                print(f"Long topic {topic_id} retired", flush=True)
            else:
                print(f"Long topic {topic_id} deferred until {t['retry_after']}", flush=True)
        save_long_backlog(data, path)
    except OSError as exc:
        print(f"WARNING: could not record long topic failure: {exc}", flush=True)


def long_models() -> list[str]:
    raw = os.environ.get("GEMINI_LONG_MODELS", "").strip()
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    return list(LONG_MODELS)


def build_long_prompt(topic: dict, doc_text: str) -> str:
    return f"""You write scripts for 7-10 minute YouTube tutorials (16:9) for "Naveen Daily", an Indian tech channel.
Topic: {topic['title']}
Brand/tool: {topic.get('brand', '')}

Use ONLY the OFFICIAL DOCUMENTATION below. Never add a step, command, flag, menu
name, version, price or URL that is not written in it. If it is not enough for a
real step-by-step tutorial, return {{"skip": true, "skip_reason": "..."}}.

Goal: genuine teaching value a viewer cannot get from a 60-second Short:
context (what it is and why it matters), prerequisites, every step in order,
what success looks like, common mistakes and how to fix them, and a recap.

Rules:
- {MIN_CHAPTERS} to {MAX_CHAPTERS} chapters. Chapter titles max 5 words, specific (not "Step 1").
- Each chapter has 2 to 4 steps. Each step:
  "label": on-screen text, max 8 words;
  "say": narration, 40 to 70 words, Indian English, friendly teacher tone, simple words.
         For every step say four things, in order: why this step, the exact action,
         what should appear on screen, and the one mistake that hides it.
         Do not read long commands aloud; say what they do. Stay inside the docs.
  "command": exact command, shortcut or settings path copied character-for-character
         from the docs (no $ prompt), or "" if none.
- "hook": max 25 spoken words: the concrete result the viewer will have at the end.
  Do not end the hook with "here is how", and do not start the first chapter
  by repeating the last words of the hook.
- "mistakes": 3 items, each {{"label": max 8 words, "say": 25-60 words}}, taken from or implied by the docs.
- "recap": 40-70 words summarising the chapters.
- Total spoken words 1200-1900. No hype, no "hey guys", no "in this video".
- "thumb_text": 2-4 punchy words for the thumbnail (no emoji).

Return ONLY this JSON:
{{
  "hook": "...",
  "thumb_text": "...",
  "intro": "2-3 plain sentences for the YouTube description (no links, no hashtags)",
  "chapters": [{{"title": "...", "steps": [{{"label": "...", "say": "...", "command": "..."}}]}}],
  "mistakes": [{{"label": "...", "say": "..."}}],
  "recap": "...",
  "hashtags": ["5-7 topic hashtags"],
  "tags": ["10-15 search tags without #"]
}}

OFFICIAL DOCUMENTATION:
{doc_text}
"""


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def long_hashtags(*groups, limit: int = 12) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        for raw in group or []:
            tag = re.sub(r"[^0-9A-Za-z_]", "", str(raw).lstrip("#"))
            if not tag or tag.lower() in seen or tag.lower() == "shorts":
                continue
            seen.add(tag.lower())
            out.append(f"#{tag}")
    if "naveendaily" not in seen:
        out.append("#NaveenDaily")
    return out[:limit]


def presentation(seed: str) -> dict:
    voice = dict(VOICES[stable_index(f"{seed}:lvoice", len(VOICES))])
    return {
        "voice": {"engine": "edge-tts", "name": voice["name"], "fallback": voice.get("fallback"), "rate": "+5%"},
        "intro_line": INTRO_LINES[stable_index(f"{seed}:intro", len(INTRO_LINES))],
        "outro_line": OUTRO_LINES[stable_index(f"{seed}:outro", len(OUTRO_LINES))],
        "layout": LAYOUTS[stable_index(f"{seed}:layout", len(LAYOUTS))],
        "palette": PALETTES[stable_index(f"{seed}:pal", len(PALETTES))],
    }


def validate_long(raw: dict, topic: dict, doc_text: str) -> dict:
    """Turn Gemini's JSON into a renderable long script; drop unverified commands."""
    if raw.get("skip"):
        raise SkipLong(raw.get("skip_reason") or "docs not enough for a long tutorial")
    hook = normalize_hook(_clean(raw.get("hook")))
    if not hook:
        raise ValueError("long script has no hook")
    pres = presentation(topic["id"])
    chapters_in = [c for c in raw.get("chapters") or [] if isinstance(c, dict)][:MAX_CHAPTERS]
    dropped = 0
    total_cmds = 0
    chapters: list[dict] = []
    for ch in chapters_in:
        steps = []
        for st in (ch.get("steps") or [])[:4]:
            if not isinstance(st, dict):
                continue
            say = _clean(st.get("say"))
            if not say:
                continue
            cmd = _clean(st.get("command")).strip("`")
            cmd = re.sub(r"^[$>]\s+", "", cmd)
            if cmd:
                total_cmds += 1
                if not command_in_source(cmd, doc_text):
                    print(f"Dropping unverified command: {cmd!r}", flush=True)
                    dropped += 1
                    cmd = ""
            steps.append({"label": _clean(st.get("label") or say)[:90], "say": say, "command": cmd[:300]})
        if steps:
            chapters.append({"title": _clean(ch.get("title"))[:60] or f"Part {len(chapters) + 1}", "steps": steps})
    if len(chapters) < MIN_CHAPTERS:
        raise ValueError(f"only {len(chapters)} usable chapters")
    if dropped > max(2, total_cmds // 4):
        raise ValueError(f"{dropped} commands were not in the official docs")

    mistakes = [m for m in raw.get("mistakes") or [] if isinstance(m, dict) and _clean(m.get("say"))][:4]
    recap = _clean(raw.get("recap"))

    brand = topic.get("brand") or ""
    scenes: list[dict] = [{
        "id": "intro", "chapter": "Intro", "kicker": brand.upper() or "TUTORIAL",
        "headline": topic["title"],
        "narration": collapse_adjacent_repeats(f"{hook} {pres['intro_line']}"),
        "visual": "title",
    }]
    for ci, ch in enumerate(chapters, 1):
        for si, st in enumerate(ch["steps"], 1):
            scenes.append({
                "id": f"c{ci}s{si}", "chapter": ch["title"], "chapter_no": ci,
                "kicker": f"CHAPTER {ci} - STEP {si}", "headline": st["label"],
                "narration": collapse_adjacent_repeats(st["say"]), "command": st["command"], "visual": "step",
            })
    if mistakes:
        for mi, m in enumerate(mistakes, 1):
            scenes.append({
                "id": f"m{mi}", "chapter": "Common mistakes", "kicker": f"MISTAKE {mi}",
                "headline": _clean(m.get("label"))[:90], "narration": _clean(m.get("say")), "visual": "mistake",
            })
    scenes.append({
        "id": "recap", "chapter": "Recap", "kicker": "RECAP", "headline": "What you learned",
        "narration": collapse_adjacent_repeats(f"{recap} {pres['outro_line']}".strip()), "visual": "recap",
        "bullets": [c["title"] for c in chapters],
    })
    collapse_scene_narrations(scenes)
    # Drop body scenes whose narration was a complete duplicate of the previous line.
    scenes = [
        s for s in scenes
        if (s.get("narration") or "").strip() or s.get("visual") in {"title", "recap"}
    ]
    script_text = " ".join(s["narration"] for s in scenes)
    words = _words(script_text)
    if words < MIN_WORDS or words > MAX_WORDS:
        raise ValueError(f"long script word count {words} outside {MIN_WORDS}-{MAX_WORDS}")

    sources = topic.get("sources") or []
    hashtags = long_hashtags(topic.get("hashtags") or [], raw.get("hashtags") or [], ["#Tutorial", "#HowTo", "#TechTips"])
    tags = fit_tags([topic["title"], f"{brand} tutorial", f"{brand} for beginners", f"how to use {brand}"]
                    + list(topic.get("keywords") or []) + [str(t) for t in raw.get("tags") or []]
                    + [h.lstrip("#") for h in hashtags])
    commands = []
    for ch in chapters:
        for st in ch["steps"]:
            if st["command"] and st["command"] not in commands:
                commands.append(st["command"])
    return {
        "kind": KIND_LONG,
        "slug": slugify(topic["id"]),
        "long_topic_id": topic["id"],
        "topic": LONG_TOPIC,
        "title": topic["title"][:100],
        "headline": topic["title"],
        "thumb_text": _clean(raw.get("thumb_text"))[:40] or brand,
        "intro": _clean(raw.get("intro")) or hook,
        "hook": hook,
        "brand": brand,
        "playlist": topic.get("playlist") or "AI Builds & Tools",
        "source_url": sources[0] if sources else "",
        "source_urls": sources,
        "chapters": chapters,
        "commands": commands,
        "hashtags": hashtags,
        "tags": tags,
        "scenes": scenes,
        "script": script_text,
        "presentation": pres,
        "tts": pres["voice"],
        "description": "",
        "comment": f"Which step was most useful for you? Tell me what {brand or 'tool'} tutorial you want next.",
    }


def fmt_ts(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def chapter_marks(scenes: list[dict], min_len: float = 10.0) -> list[tuple[float, str]]:
    """First start time of each chapter; merges chapters shorter than YouTube's 10 s minimum."""
    marks: list[tuple[float, str]] = []
    for sc in scenes:
        name = sc.get("chapter") or ""
        if not marks or marks[-1][1] != name:
            marks.append((float(sc.get("start", 0.0)), name))
    marks[0] = (0.0, marks[0][1])
    out: list[tuple[float, str]] = []
    for i, (t, name) in enumerate(marks):
        nxt = marks[i + 1][0] if i + 1 < len(marks) else None
        if out and nxt is not None and nxt - t < min_len:
            continue
        out.append((t, name))
    return out


def build_long_description(script: dict, scenes: list[dict], images: list[dict] | None = None) -> str:
    lines = [script.get("intro") or script.get("hook") or "", ""]
    marks = chapter_marks(scenes)
    if len(marks) >= 3:
        lines.append("Chapters:")
        lines.extend(f"{fmt_ts(t)} {name}" for t, name in marks)
        lines.append("")
    if script.get("commands"):
        lines.append("Commands used (copied from the official docs):")
        lines.extend(f"- {c}" for c in script["commands"][:20])
        lines.append("")
    sources = script.get("source_urls") or []
    lines.append("Official documentation:")
    lines.extend(sources)
    lines.append("")
    if script.get("brand"):
        lines.append(f"{script['brand']} and other product names are trademarks of their owners; "
                     "Naveen Daily is not affiliated with or endorsed by them.")
    lines.append("Narrated with a synthetic voice; steps checked against the official docs above.")
    more = series_line(script.get("playlist"))
    if more:
        lines.append(more)
    lines.append(f"Subscribe for a new full tutorial every day: {CHANNEL_URL}")
    text = "\n".join(lines)
    if images:
        from pipeline.images import append_image_credits

        text = append_image_credits(text, images)
    text = text.rstrip() + "\n\n" + " ".join(script.get("hashtags") or [])
    return clamp_description(text)


def pick_long(api_key: str | None = None, topic_id: str | None = None, path: Path = LONG_TOPICS_PATH,
              fetch=fetch_doc_text, write_fn=None, rows: list[dict] | None = None) -> dict:
    data = load_long_backlog(path)
    rows = rows if rows is not None else read_posted()
    cands = long_candidates(data, rows, topic_id)
    if not cands:
        raise SkipLong("long-video backlog is empty (add topics to data/long_topics.json)")
    last_model = [""]
    write_fn_is_live = write_fn is None
    if write_fn is None:
        api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise SkipLong("GEMINI_API_KEY is not set")
        from google import genai

        from pipeline.pick_story import _extract_json, generate_script

        client = genai.Client(api_key=api_key)

        def write_fn(prompt: str) -> dict:
            response, model = generate_script(client, prompt, models=long_models(), timeout_ms=180_000)
            last_model[0] = model
            print(f"Long script written with {model}", flush=True)
            return _extract_json((response.text or "").strip())

    script_tries = 0
    doc_failures = 0
    for topic in cands:
        if script_tries >= MAX_TOPIC_TRIES or doc_failures >= MAX_DOC_FAILURES:
            break
        try:
            doc_text = fetch_sources(topic, fetch=fetch, max_chars=24000)
        except DocFetchError as exc:
            print(f"SKIP long topic {topic['id']}: docs unavailable ({exc})", flush=True)
            doc_failures += 1
            if not topic_id:
                defer_long_topic(topic["id"], f"docs unavailable ({exc})", path)
            continue
        script_tries += 1
        print(f"Long topic {topic['id']}: {topic['title']} ({len(doc_text)} chars of docs)", flush=True)
        script = None
        last_exc: Exception | None = None
        service_error = False
        prompt = build_long_prompt(topic, doc_text)
        for attempt in range(3):
            try:
                try:
                    raw = write_fn(prompt)
                except (ValueError, SkipLong):
                    raise
                except Exception as exc:  # noqa: BLE001
                    # A model/API outage is not the topic's fault; fall back to a Short.
                    service_error = True
                    last_exc = exc
                    break
                if not isinstance(raw, dict):
                    raise ValueError("long script is not a JSON object")
                script = validate_long(raw, topic, doc_text)
                break
            except SkipLong as exc:
                last_exc = exc
                break
            except (ValueError, TypeError, AttributeError) as exc:
                last_exc = exc
                print(
                    f"Long script attempt {attempt + 1}/3 for {topic['id']} failed: {exc}",
                    flush=True,
                )
                prompt = (
                    build_long_prompt(topic, doc_text)
                    + f"\n\nCRITICAL: Your previous draft was rejected ({exc}). "
                    "Write 6-8 chapters with 3 steps each. Each step's \"say\" must be 40-70 words "
                    "and must include why, the action, what appears, and the mistake that hides it. "
                    "Total spoken words MUST be 1200-1900. Do not write a short overview."
                )
        if service_error:
            print(f"SKIP long topic {topic['id']}: script service error ({last_exc})", flush=True)
            if not topic_id:
                defer_long_topic(topic["id"], f"script service error ({last_exc})", path, retire_after=None, hours=1)
            break
        if script is None:
            print(f"SKIP long topic {topic['id']}: {last_exc}", flush=True)
            # Retire the topic for good so later runs try fresh ones. A skip from a
            # lite model is only a strike; two strikes (or any stronger model) retire it.
            if not topic_id and write_fn_is_live:
                lite = "lite" in (last_model[0] or "")
                strikes = int(topic.get("skip_count") or 0) + (1 if lite else 2)
                try:
                    if strikes >= 2:
                        mark_long_skipped(topic["id"], str(last_exc), path)
                        print(f"Marked long topic {topic['id']} skipped for good", flush=True)
                    else:
                        d = load_long_backlog(path)
                        for t in d.get("topics") or []:
                            if t.get("id") == topic["id"]:
                                t["skip_count"] = strikes
                        save_long_backlog(d, path)
                except OSError as exc:
                    print(f"WARNING: could not record skip: {exc}", flush=True)
            if not topic_id and write_fn_is_live:
                current = next((t for t in load_long_backlog(path).get("topics") or [] if t.get("id") == topic["id"]), {})
                if not current.get("skipped"):
                    defer_long_topic(topic["id"], str(last_exc), path, hours=DOC_RETRY_HOURS)
            elif not topic_id:
                defer_long_topic(topic["id"], str(last_exc), path)
            continue
        logo = resolve_logo(topic)
        if logo:
            script["logo_path"] = logo
        script = attach_backgrounds(script, min_count=5, max_count=8)
        from pipeline.common import load_state
        from pipeline.presenters import assign_presenter
        script = assign_presenter(script, load_state(), kind="long")
        script["description"] = ""  # rebuilt after render, when chapter times are known
        return script
    raise SkipLong("no long topic produced a valid script this run")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write one long tutorial script.")
    parser.add_argument("--topic", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        script = pick_long(topic_id=args.topic)
    except SkipLong as exc:
        print(f"SKIP: {exc}")
        return 0
    out = args.out or (WORK_DIR / f"{script['slug']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "slug": script["slug"], "path": str(out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
