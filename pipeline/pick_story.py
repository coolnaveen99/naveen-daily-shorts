#!/usr/bin/env python3
"""Pick one fresh official-source news story with Gemini + Google Search grounding."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from pipeline.common import (
    CHANNEL_URL,
    ROOT,
    already_posted,
    load_themes,
    next_theme,
    read_posted,
    slugify,
    today_ist,
)

MODEL = "gemini-2.5-flash"

ALLOWED_SOURCE_HINTS = """
Prefer only official or clearly reputable primary sources, for example:
- Company newsrooms and blogs (Microsoft, Google, Apple, Samsung, Xiaomi, Sony,
  NVIDIA, AMD, Intel, Amazon, Meta, OpenAI, Anthropic, DeepMind, IBM, Oracle,
  Cisco, Adobe, OVHcloud, and similar)
- Platform blogs (Android, Chrome, Windows, PlayStation, Xbox, Nintendo, Steam,
  Epic, YouTube Official Blog, GitHub Blog, AWS, Azure, Google Cloud)
- Official press kits and investor/press releases
Do NOT use rumours, leaks, Reddit, Twitter/X threads, or unverified recap sites
as the primary source. Do not invent a URL.
"""


class SkipStory(Exception):
    """Nothing new is available for this run."""


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("Gemini returned an empty response")
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"Gemini response was not JSON: {text[:500]}")
    return json.loads(text[start : end + 1])


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def _build_scenes(script: str, title: str, kicker: str, scenes: list | None) -> list[dict]:
    """Use Gemini scenes when they look valid; otherwise split the script simply."""
    cleaned: list[dict] = []
    if isinstance(scenes, list):
        for i, raw in enumerate(scenes):
            if not isinstance(raw, dict):
                continue
            narration = (raw.get("narration") or "").strip()
            if not narration:
                continue
            scene = {
                "id": raw.get("id") or f"scene{i+1}",
                "narration": narration,
                "headline": (raw.get("headline") or narration)[:120],
                "visual": raw.get("visual") or "typography",
                "motion": raw.get("motion") or "slide_up",
            }
            for key in ("subhead", "kicker", "cards", "stats"):
                if raw.get(key):
                    scene[key] = raw[key]
            cleaned.append(scene)
    if len(cleaned) >= 4:
        if cleaned[-1].get("visual") != "endcard":
            cleaned[-1]["visual"] = "endcard"
            cleaned[-1]["id"] = "end"
        if cleaned[0].get("visual") not in {"hook", "typography"}:
            cleaned[0]["visual"] = "hook"
        return cleaned

    # Fallback: split into hook / facts / why / end.
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", script) if p.strip()]
    if len(parts) < 4:
        raise ValueError("Script is too short to build scenes")
    hook, end = parts[0], parts[-1]
    why_idx = next((i for i, p in enumerate(parts) if p.lower().startswith("why it matters")), len(parts) - 2)
    middle = parts[1:why_idx]
    why = " ".join(parts[why_idx:-1]) or parts[-2]
    built = [
        {"id": "hook", "narration": hook, "headline": hook, "visual": "hook", "motion": "zoom_in"},
    ]
    mid_text = " ".join(middle) if middle else parts[1]
    built.append({
        "id": "announce",
        "narration": mid_text,
        "headline": title[:80],
        "kicker": kicker,
        "visual": "typography",
        "motion": "slide_up",
    })
    built.append({
        "id": "why",
        "narration": why,
        "headline": why,
        "kicker": "WHY IT MATTERS",
        "visual": "statement",
        "motion": "slide_up",
    })
    built.append({
        "id": "end",
        "narration": end,
        "headline": "Follow Naveen Daily for daily tech news",
        "visual": "endcard",
        "motion": "zoom_in",
    })
    return built


def _validate(story: dict, rows: list[dict], themes: dict) -> dict:
    if story.get("skip"):
        raise SkipStory(story.get("skip_reason") or "Gemini found no fresh official story")

    topic = (story.get("topic") or "").strip().upper()
    if topic not in themes:
        raise ValueError(f"Unknown topic {topic!r}")
    theme = themes[topic]

    title = (story.get("title") or "").strip()
    title = re.sub(r"\s+", " ", title)
    if not title:
        raise ValueError("Missing title")
    if "#shorts" not in title.lower():
        if len(title) <= 80:
            title = f"{title} #Shorts"
    if len(title) > 90:
        title = title[:90].rstrip()
        # Keep it legal if we trimmed mid-hashtag
        if title.lower().endswith("#short"):
            title = title[: title.lower().rfind("#")].rstrip()
            if len(title) <= 80:
                title = f"{title} #Shorts"

    script = re.sub(r"\s+", " ", (story.get("script") or "").strip())
    words = _word_count(script)
    if words < 55 or words > 130:
        raise ValueError(f"Script word count {words} is outside 55–130")
    if "follow naveen daily" not in script.lower():
        script = script.rstrip() + " Follow Naveen Daily for daily tech news."

    source_url = (story.get("source_url") or "").strip()
    if not re.match(r"^https?://", source_url):
        raise ValueError(f"Missing or invalid source_url: {source_url!r}")

    headline = re.sub(r"\s+", " ", (story.get("headline") or title).strip())
    headline = re.sub(r"\s*#shorts\s*$", "", headline, flags=re.I).strip()
    if already_posted(rows, source_url, headline):
        raise SkipStory(f"Already posted: {headline}")

    hashtags = story.get("hashtags") or []
    if isinstance(hashtags, str):
        hashtags = hashtags.split()
    tags = story.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    norm_hash = []
    for h in hashtags:
        h = str(h).strip()
        if not h:
            continue
        if not h.startswith("#"):
            h = "#" + h.lstrip("#")
        norm_hash.append(h)
    if "#naveendaily" not in [h.lower() for h in norm_hash]:
        norm_hash.insert(0, "#naveendaily")
    if "#Shorts" not in norm_hash and "#shorts" not in [h.lower() for h in norm_hash]:
        norm_hash.append("#Shorts")

    description = (story.get("description") or "").strip()
    if source_url not in description:
        description = (description + f"\nSource: {source_url}").strip()
    if CHANNEL_URL not in description:
        description += f"\nFollow Naveen Daily for daily tech & AI news: {CHANNEL_URL}"
    hash_line = " ".join(norm_hash)
    if "#naveendaily" not in description.lower():
        description += "\n" + hash_line

    slug = slugify(story.get("slug") or headline)
    kicker = (story.get("kicker") or today_ist())
    # Prefer a short human date if Gemini didn't supply one
    scenes = _build_scenes(script, headline, kicker, story.get("scenes"))

    return {
        "slug": slug,
        "topic": topic,
        "title": title,
        "headline": headline,
        "description": description.strip(),
        "tags": [str(t).strip() for t in tags if str(t).strip()][:15],
        "hashtags": norm_hash,
        "playlist": theme["playlist"],
        "source_url": source_url,
        "source_urls": [source_url],
        "script": script,
        "tts": {
            "engine": "edge-tts",
            "voice": "en-IN-NeerjaExpressiveNeural",
            "rate": "+15%",
        },
        "scenes": scenes,
    }


def build_prompt(theme_key: str, themes: dict, rows: list[dict]) -> str:
    theme = themes[theme_key]
    used = []
    for row in rows[-40:]:
        used.append(f"- {row.get('date')}: {row.get('headline')} ({row.get('source_url')})")
    used_block = "\n".join(used) if used else "(none yet)"
    other = [f"{k} ({themes[k]['playlist']})" for k in themes if k != theme_key]
    return f"""You are the news editor for the YouTube Shorts channel Naveen Daily
({CHANNEL_URL}). Today's date is {today_ist()} (Asia/Kolkata).

Pick ONE fresh news story that fits the assigned theme:
  theme key: {theme_key}
  on-screen tag: {theme.get('tag') or theme_key}
  playlist: {theme['playlist']}

{ALLOWED_SOURCE_HINTS}

The story must NOT already be in this posted list:
{used_block}

If this theme has no genuinely new official story, pick one official story for
the next-best theme from: {', '.join(other)}.
Only skip if there is truly nothing new and official for any theme.

Write in clear Indian English (natural, spoken, no slang, no hype, no clickbait).
The voiceover is an Indian female presenter. Keep names, product names and
figures accurate. Do not use game footage, trailers, or logos in the brief —
this channel is text-led graphics only.

Return ONLY a JSON object with this shape:
{{
  "skip": false,
  "skip_reason": null,
  "topic": "{theme_key}",
  "title": "headline, max 90 characters including the #Shorts suffix",
  "headline": "plain headline without hashtags, for our log",
  "kicker": "short date or label such as 18 NOV 2026",
  "slug": "kebab-case-slug",
  "script": "70 to 110 words. Start with a one-sentence hook as a question or surprise. Then the fact, one or two supporting details, a 'Why it matters:' sentence, and end with: Follow Naveen Daily for daily tech news.",
  "description": "2-3 short lines summarising the story, then Source: <url>, then a follow line, then hashtags",
  "source_url": "https://official-source...",
  "source_name": "publisher name",
  "hashtags": ["#naveendaily", "#Shorts"],
  "tags": ["up to 12 YouTube tags without hashes"],
  "playlist": "{theme['playlist']}",
  "scenes": [
    {{"id": "hook", "narration": "first sentence of the script", "headline": "hook line", "visual": "hook", "motion": "zoom_in"}},
    {{"id": "announce", "narration": "announcement sentence", "headline": "short fact", "subhead": "optional", "kicker": "DATE", "visual": "typography", "motion": "slide_up"}},
    {{"id": "detail", "narration": "supporting detail", "headline": "short detail", "visual": "typography", "motion": "slide_up"}},
    {{"id": "why", "narration": "Why it matters: ...", "headline": "the implication", "kicker": "WHY IT MATTERS", "visual": "statement", "motion": "slide_up"}},
    {{"id": "end", "narration": "Follow Naveen Daily for daily tech news.", "headline": "Follow Naveen Daily for daily tech news", "visual": "endcard", "motion": "zoom_in"}}
  ]
}}

Rules for scenes:
- The narrations, concatenated, must match the script almost word for word.
- 5 to 7 scenes. The first is the hook, the last is the end card.
- Use visual "cards" only if you also include a "cards" array of {{"title","body"}} pairs (max 3).
- No logos, no screenshots, no footage instructions.

If you must skip, return: {{"skip": true, "skip_reason": "brief reason"}}
"""


def pick_story(api_key: str | None = None, theme: str | None = None) -> dict:
    api_key = api_key or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set")

    from google import genai
    from google.genai import types

    themes = load_themes()
    rows = read_posted()
    theme_key = (theme or next_theme(rows)).upper()
    if theme_key not in themes:
        raise SystemExit(f"Unknown theme {theme_key}")

    prompt = build_prompt(theme_key, themes, rows)
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.3,
        ),
    )
    raw = (response.text or "").strip()
    story = _extract_json(raw)
    return _validate(story, rows, themes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pick one fresh official-source Shorts story.")
    parser.add_argument("--theme", default=None, help="Force a theme key (AI, TECH, MOBILE, QUICK, GAMING)")
    parser.add_argument("--out", type=Path, default=None, help="Write the script JSON here")
    args = parser.parse_args(argv)
    try:
        story = pick_story(theme=args.theme)
    except SkipStory as exc:
        print(f"SKIP: {exc}")
        return 0
    out = args.out or (ROOT / "work" / f"{story['slug']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(story, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "slug": story["slug"], "topic": story["topic"], "title": story["title"], "source_url": story["source_url"], "path": str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 — CLI boundary
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
