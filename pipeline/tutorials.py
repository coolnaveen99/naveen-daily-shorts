#!/usr/bin/env python3
"""Tutorial mode: one evergreen how-to Short from the curated backlog.

Steps come ONLY from the official doc fetched during the run. Every on-screen
command must appear verbatim in that text, otherwise it is dropped. If no
source can be fetched the topic is skipped (never invented).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

from pipeline.common import (
    BROAD_HASHTAGS,
    CHANNEL_URL,
    ROOT,
    TUTORIAL_TOPIC,
    TUTORIALS_PATH,
    WORK_DIR,
    build_hashtags,
    clamp_description,
    fit_tags,
    how_to_playlist,
    KIND_SHORT,
    normalize_url,
    read_posted,
    rows_of_kind,
    slugify,
    today_ist,

    prefer_open_llm_topics,
)
from pipeline.growth import collapse_adjacent_repeats, finalize_script, has_meta_phrase, normalize_hook, sanitize_spoken_text, series_line, trim_adjacent_overlap
from pipeline.images import attach_backgrounds
from pipeline.docfetch import DocFetchError, fetch_doc_text
from pipeline.dedup import long_teaser_of, short_conflict

LOW_BACKLOG = 5
MAX_TOPIC_TRIES = 3
MIN_STEPS, MAX_STEPS = 3, 5
END_HEADLINE = "Follow Naveen Daily for a new tech trick every day"
END_NARRATION = "Follow Naveen Daily for a new tech trick every day."


class SkipTutorial(Exception):
    """No tutorial could be made this run (backlog empty or sources down)."""


# ---------------------------------------------------------------------------
# Backlog
# ---------------------------------------------------------------------------

def load_backlog(path: Path = TUTORIALS_PATH) -> dict:
    if not path.exists():
        return {"topics": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_backlog(data: dict, path: Path = TUTORIALS_PATH) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def unused_topics(data: dict, rows: list[dict] | None = None) -> list[dict]:
    """Unused backlog topics that no earlier Short covered (same URL forever,
    or a near-duplicate title/keywords within DEDUP_DAYS). Long videos do not
    block a Short: it becomes a linked teaser instead (see pick_tutorial)."""
    shorts = rows_of_kind(rows or [], KIND_SHORT)
    posted = {normalize_url(r.get("source_url") or "") for r in shorts}
    out = []
    for topic in data.get("topics") or []:
        if topic.get("used"):
            continue
        if any(normalize_url(u) in posted for u in topic.get("sources") or []):
            continue
        dup = short_conflict(topic.get("title") or "", topic.get("sources") or [], shorts)
        if dup:
            print(f"Dedup: skipping tutorial {topic.get('id')} (too close to '{dup.get('headline')}')", flush=True)
            continue
        out.append(topic)
    return out


def tutorials_left(path: Path = TUTORIALS_PATH, rows: list[dict] | None = None) -> int:
    return len(unused_topics(load_backlog(path), rows))


def last_used_category(data: dict) -> str | None:
    used = [t for t in data.get("topics") or [] if t.get("used") and t.get("used_date")]
    if not used:
        return None
    used.sort(key=lambda t: str(t.get("used_date")))
    return used[-1].get("category")


def candidate_topics(data: dict, rows: list[dict] | None = None, topic_id: str | None = None) -> list[dict]:
    """Unused topics in backlog order, but not the same category twice in a row."""
    pool = unused_topics(data, rows)
    if topic_id:
        return [t for t in data.get("topics") or [] if t.get("id") == topic_id]
    last = last_used_category(data)
    fresh = [t for t in pool if t.get("category") != last]
    repeat = [t for t in pool if t.get("category") == last]
    return prefer_open_llm_topics(fresh) + prefer_open_llm_topics(repeat)


def pick_tutorial_topic(data: dict, rows: list[dict] | None = None, topic_id: str | None = None) -> dict:
    cands = candidate_topics(data, rows, topic_id)
    if not cands:
        raise SkipTutorial("Tutorial backlog is empty")
    return cands[0]


def series_number(data: dict, series: str) -> int:
    return 1 + sum(1 for t in data.get("topics") or [] if t.get("series") == series and t.get("used"))


def mark_used(topic_id: str, video_url: str | None = None, path: Path = TUTORIALS_PATH,
              day: str | None = None) -> int:
    """Mark a topic used; returns how many unused topics remain (warns when low)."""
    data = load_backlog(path)
    for topic in data.get("topics") or []:
        if topic.get("id") == topic_id:
            topic["used"] = True
            topic["used_date"] = day or today_ist()
            if video_url:
                topic["video_url"] = video_url
    save_backlog(data, path)
    left = len(unused_topics(data))
    warn_if_low(left)
    return left


def warn_if_low(left: int) -> None:
    if left < LOW_BACKLOG:
        print(
            f"WARNING: tutorial backlog low ({left} unused topics left) - add topics to data/tutorials.json",
            file=sys.stderr,
            flush=True,
        )


# ---------------------------------------------------------------------------
# Sources and logos
# ---------------------------------------------------------------------------

def fetch_sources(topic: dict, fetch=fetch_doc_text, max_chars: int = 9000) -> str:
    """Fetch every official source; raise DocFetchError if none worked."""
    texts = []
    errors = []
    sources = topic.get("sources") or []
    per = max(3000, max_chars // max(1, len(sources)))
    for url in sources:
        try:
            text = fetch(url, max_chars=per, anchor=topic.get("anchor"))
            texts.append(f"SOURCE: {url}\n{text}")
        except DocFetchError as exc:
            errors.append(str(exc))
    if not texts:
        raise DocFetchError("; ".join(errors) or "no sources listed")
    return "\n\n".join(texts)


def resolve_logo(topic: dict, cache_dir: Path | None = None) -> str | None:
    """Committed official logo first, then a run-time download of logo_url. None on failure."""
    rel = topic.get("logo_file")
    if rel and (ROOT / rel).exists():
        return str(ROOT / rel)
    url = topic.get("logo_url")
    if not url or not re.match(r"^https://", url):
        return None
    cache_dir = cache_dir or (WORK_DIR / "logos")
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"{slugify(topic.get('brand') or topic.get('id') or 'logo')}.png"
    if dest.exists():
        return str(dest)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "NaveenDailyShorts/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            body = resp.read(2_000_000)
        if not ctype.startswith("image/"):
            return None
        dest.write_bytes(body)
        from PIL import Image

        Image.open(dest).verify()
        return str(dest)
    except Exception as exc:  # noqa: BLE001
        print(f"Logo download failed ({url}): {exc}; rendering without it", flush=True)
        try:
            dest.unlink()
        except OSError:
            pass
        return None


def resolve_images(topic: dict, cache_dir: Path | None = None) -> list[dict]:
    """Official product screenshots listed in image_urls; skipped on any failure."""
    out = []
    cache_dir = cache_dir or (WORK_DIR / "images")
    for i, url in enumerate(topic.get("image_urls") or []):
        if not re.match(r"^https://", str(url)):
            continue
        dest = cache_dir / f"{topic.get('id', 'img')}-{i}.png"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "NaveenDailyShorts/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                if not (resp.headers.get("Content-Type") or "").lower().startswith("image/"):
                    continue
                dest.write_bytes(resp.read(5_000_000))
            from PIL import Image

            Image.open(dest).verify()
            out.append({"path": str(dest), "credit": topic.get("brand") or ""})
        except Exception as exc:  # noqa: BLE001
            print(f"Image download failed ({url}): {exc}; skipping it", flush=True)
    return out


# ---------------------------------------------------------------------------
# Gemini prompt and validation
# ---------------------------------------------------------------------------

def build_tutorial_prompt(topic: dict, doc_text: str) -> str:
    return f"""You write 35-50 second YouTube Shorts tutorials for "Naveen Daily", an Indian tech channel.
Topic: {topic['title']}
Brand/tool: {topic.get('brand', '')}

Use ONLY the OFFICIAL DOCUMENTATION below. Do not add any step, command, flag,
menu name, version or URL that is not written in it. If it does not contain
enough to teach this topic in {MIN_STEPS}-{MAX_STEPS} steps, return {{"skip": true, "skip_reason": "..."}}.

Rules:
- {MIN_STEPS} to {MAX_STEPS} steps, in the order a beginner does them.
- "command": the exact command, keyboard shortcut or settings path, copied
  character-for-character from the documentation (no prompt symbol like $).
  Use "" when the step has none. Never paraphrase or invent a command.
- "say": 12 to 22 words, Indian English, simple words. Two beats in one line:
  first the exact action (which button, menu, or what the command does), then
  what the viewer should see when it works, using only words from the docs.
  Do NOT read a long command aloud. Do not stop at "click next".
- "label": on-screen step text, max 7 words.
- "hook": at most 12 spoken words. Ask a question or promise the result, with
  no intro ("hey guys", "in this video"). Example:
  "Run ChatGPT-style AI on your own laptop, free and offline."
  Do not end the hook with "here is how", and do not start the first step
  by repeating the last words of the hook.
  Put only words the host should say. Never include writing instructions,
  the labels hook or CTA, or timing notes.
- "result": optional. One short on-screen outcome line the viewer should see
  after the steps work (a success message, URL, or status copied from the
  documentation). Use "" if the docs do not state a concrete outcome. Do not
  invent values. Never include hook, CTA, or timing notes.
- Total spoken words (hook + all steps) between 80 and 140. Each step must be
  long enough to say the action and the result. Do not write a
  closing or channel line; a single subscribe sentence is added later.
- No hype, no prices, no claims that are not in the documentation.

Return ONLY this JSON:
{{
  "hook": "...",
  "result": "",
  "steps": [{{"label": "...", "say": "...", "command": "..."}}],
  "intro": "1-2 plain sentences for the YouTube description (no links, no hashtags)",
  "hashtags": ["5-7 topic-specific hashtags"],
  "tags": ["10-15 YouTube search tags without #"]
}}

OFFICIAL DOCUMENTATION:
{doc_text}
"""


def _canon(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower().replace("\u2019", "'"))


def command_in_source(command: str, doc_text: str) -> bool:
    """True if the command appears in the doc, ignoring whitespace/case and a leading $."""
    cmd = (command or "").strip().strip("`").strip()
    cmd = re.sub(r"^[$>#]\s+", "", cmd)
    if not cmd:
        return True
    return _canon(cmd) in _canon(doc_text)


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def validate_tutorial(raw: dict, topic: dict, doc_text: str, backlog: dict) -> dict:
    """Turn Gemini's JSON into a renderable script; drop any unverified command."""
    if raw.get("skip"):
        raise SkipTutorial(raw.get("skip_reason") or "Gemini said the doc was not enough")
    hook = normalize_hook(str(raw.get("hook") or ""))
    if not hook:
        raise ValueError("Tutorial is missing a hook")
    if has_meta_phrase(hook):
        raise ValueError("Tutorial hook contains meta phrases")
    outcome = sanitize_spoken_text(re.sub(r"\s+", " ", str(raw.get("result") or raw.get("outcome") or "")).strip())
    if not outcome or has_meta_phrase(outcome) or _words(outcome) > 16:
        outcome = ""
    steps = []
    dropped = 0
    for step in raw.get("steps") or []:
        if not isinstance(step, dict):
            continue
        say = sanitize_spoken_text(re.sub(r"\s+", " ", str(step.get("say") or "")).strip())
        if has_meta_phrase(say):
            continue
        label = sanitize_spoken_text(re.sub(r"\s+", " ", str(step.get("label") or say)).strip()) or say
        command = str(step.get("command") or "").strip().strip("`").strip()
        command = re.sub(r"^[$>]\s+", "", command)
        if not say:
            continue
        if command and not command_in_source(command, doc_text):
            print(f"Dropping unverified command: {command!r}", flush=True)
            command = ""
            dropped += 1
        steps.append({"label": label[:80], "say": say, "command": command[:300]})
    steps = steps[:MAX_STEPS]
    if len(steps) < MIN_STEPS:
        raise ValueError(f"Only {len(steps)} usable steps")
    if dropped > 1:
        raise ValueError(f"{dropped} commands were not in the official source")

    hook = collapse_adjacent_repeats(hook)
    for i, step in enumerate(steps):
        step["say"] = collapse_adjacent_repeats(step["say"])
        prev = hook if i == 0 else steps[i - 1]["say"]
        left, right = trim_adjacent_overlap(prev, step["say"], keep_left=True)
        if i == 0:
            hook = left
        else:
            steps[i - 1]["say"] = left
        step["say"] = right
    steps = [s for s in steps if s["say"]]
    if len(steps) < MIN_STEPS:
        raise ValueError(f"Only {len(steps)} usable steps")
    script = re.sub(r"\s+", " ", " ".join([hook] + [s["say"] for s in steps])).strip()
    script = collapse_adjacent_repeats(script)

    series = topic.get("series") or "Tech in 60s"
    number = series_number(backlog, series)
    brand = topic.get("brand") or ""
    sources = topic.get("sources") or []
    title = topic["title"]

    hashtags = build_hashtags(
        BROAD_HASHTAGS[1:5], topic.get("hashtags") or [], raw.get("hashtags") or [], BROAD_HASHTAGS[5:]
    )
    tags = fit_tags(
        [topic["title"], f"how to {topic['title']}", brand, series]
        + [str(t) for t in raw.get("tags") or []]
        + [h.lstrip("#") for h in hashtags]
    )

    lines = []
    intro = re.sub(r"\s+", " ", str(raw.get("intro") or "")).strip()
    lines.append(intro or hook)
    lines.append("")
    lines.append("Steps:")
    for i, s in enumerate(steps, 1):
        lines.append(f"{i}. {s['label']}: {s['say']}")
        if s["command"]:
            lines.append(f"   Command: {s['command']}")
    lines.append("")
    lines.append("Official source" + ("s" if len(sources) > 1 else "") + ":")
    lines.extend(sources)
    lines.append("")
    if brand:
        lines.append(
            f"Logo: {brand}. Logos and product names are trademarks of their owners; "
            "Naveen Daily is not affiliated with or endorsed by them."
        )
    lines.append(f"Series: {series} #{number}")

    how_to = how_to_playlist()
    playlist = how_to or topic.get("playlist") or "AI Builds & Tools"
    extra = [topic["playlist"]] if how_to and topic.get("playlist") and topic["playlist"] != how_to else []
    more = series_line(playlist)
    if more:
        lines.append(more)
    lines.append(f"Follow Naveen Daily for daily tech tutorials & AI news: {CHANNEL_URL}")
    lines.append("")
    lines.append(" ".join(hashtags))
    description = clamp_description("\n".join(lines))

    kicker = f"{series.upper()} #{number}"
    scenes = [{
        "id": "hook",
        "narration": hook,
        "headline": hook,
        "hook_text": hook,
        "kicker": kicker,
        "subhead": topic["title"],
        "visual": "hook",
        "motion": "zoom_in",
        "result": outcome,
    }]
    for i, s in enumerate(steps, 1):
        scenes.append({
            "id": f"step{i}",
            "narration": s["say"],
            "headline": s["label"],
            "kicker": f"STEP {i}",
            "command": s["command"],
            "visual": "terminal",
            "motion": "slide_up",
        })
    scenes.append({
        "id": "end",
        "narration": END_NARRATION,
        "headline": END_HEADLINE,
        "visual": "endcard",
        "motion": "zoom_in",
    })

    result = {
        "slug": slugify(f"how-to-{topic['id']}"),
        "mode": "tutorial",
        "tutorial_id": topic["id"],
        "topic": TUTORIAL_TOPIC,
        "title": title,
        "headline": topic["title"],
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "playlist": playlist,
        "extra_playlists": extra,
        "source_url": sources[0] if sources else "",
        "source_urls": sources,
        "brand": brand,
        "logo_credit": f"Logo: {brand}" if brand else "",
        "steps": steps,
        "script": script,
        "scenes": scenes,
        "result": outcome,
    }
    result = finalize_script(result, tutorial=True, seed=topic["id"], max_words=140)
    words = _words(result["script"])
    if words < 45 or words > 140:
        raise ValueError(f"Tutorial word count {words} is outside 45-140")
    return result


def link_long_teaser(script: dict, topic: dict, rows: list[dict]) -> dict:
    """If a long video already covers this topic, the Short becomes its teaser
    and must link to it (first description line + pinned-comment draft)."""
    long_row = long_teaser_of(topic.get("title") or "", topic.get("sources") or [], rows)
    url = (long_row or {}).get("video_url") or ""
    if not url:
        return script
    script["linked_long_url"] = url
    script["description"] = clamp_description(f"Full step-by-step video: {url}\n\n" + (script.get("description") or ""))
    if script.get("comment"):
        script["comment"] = f"{script['comment']}\nFull tutorial: {url}"
    print(f"Short is a teaser of long video {url}; link added", flush=True)
    return script


def pick_tutorial(api_key: str | None = None, topic_id: str | None = None,
                  path: Path = TUTORIALS_PATH, fetch=fetch_doc_text, write_fn=None) -> dict:
    """Pick the next topic whose official source fetches, and write its script."""
    backlog = load_backlog(path)
    rows = read_posted()
    cands = candidate_topics(backlog, rows, topic_id)
    if not cands:
        raise SkipTutorial("Tutorial backlog is empty")
    warn_if_low(len(unused_topics(backlog, rows)))

    if write_fn is None:
        api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit("GEMINI_API_KEY is not set")
        from google import genai

        from pipeline.pick_story import _extract_json, generate_script

        client = genai.Client(api_key=api_key)

        def write_fn(prompt: str) -> dict:
            response, model = generate_script(client, prompt)
            print(f"Tutorial written with {model}", flush=True)
            return _extract_json((response.text or "").strip())

    for topic in cands[:MAX_TOPIC_TRIES]:
        try:
            doc_text = fetch_sources(topic, fetch=fetch)
        except DocFetchError as exc:
            print(f"SKIP topic {topic['id']}: official source unavailable ({exc})", flush=True)
            continue
        print(f"Tutorial topic {topic['id']}: {topic['title']} ({len(doc_text)} chars of official doc)", flush=True)
        raw = write_fn(build_tutorial_prompt(topic, doc_text))
        try:
            script = validate_tutorial(raw, topic, doc_text, backlog)
        except SkipTutorial as exc:
            print(f"SKIP topic {topic['id']}: {exc}", flush=True)
            continue
        logo = resolve_logo(topic)
        if logo:
            script["logo_path"] = logo
        else:
            script["logo_credit"] = ""
        # Official screenshots listed on the topic, then og:image / in-page
        # photos from the doc, then CC-licensed fallbacks. Logo stays a badge.
        script["image_urls"] = list(topic.get("image_urls") or [])
        link_long_teaser(script, topic, rows)
        script = attach_backgrounds(script)
        from pipeline.common import load_state
        from pipeline.presenters import assign_presenter
        script = assign_presenter(script, load_state(), kind="tutorial")
        return script
    raise SkipTutorial("No tutorial topic had a reachable official source this run")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write one tutorial Short script from the backlog.")
    parser.add_argument("--topic", default=None, help="Force a topic id from data/tutorials.json")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        script = pick_tutorial(topic_id=args.topic)
    except SkipTutorial as exc:
        print(f"SKIP: {exc}")
        return 0
    out = args.out or (WORK_DIR / f"{script['slug']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "slug": script["slug"], "title": script["title"], "path": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
