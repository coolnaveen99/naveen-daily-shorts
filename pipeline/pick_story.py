#!/usr/bin/env python3
"""Pick one fresh official-source news story from RSS feeds, then script it with Gemini."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

import feedparser

from pipeline.common import (
    CHANNEL_URL,
    ROOT,
    THEME_ORDER,
    already_posted,
    load_themes,
    next_theme,
    normalize_url,
    read_posted,
    slugify,
    today_ist,
)

MODEL = "gemini-3.8-flash"
MAX_AGE = timedelta(hours=24)
FEED_TIMEOUT = 15
USER_AGENT = (
    "NaveenDailyBot/1.0 (+https://www.youtube.com/@naveendailyofficial)"
)

# Verified live on 2026-11-18. Dead URLs were dropped.
FEEDS: dict[str, list[str]] = {
    "AI": [
        "https://blog.google/technology/ai/rss/",
        "https://openai.com/news/rss.xml",
        "https://blogs.nvidia.com/feed/",
    ],
    "TECH": [
        "https://www.theverge.com/rss/index.xml",
        "https://techcrunch.com/feed/",
        "https://arstechnica.com/feed/",
    ],
    "MOBILE": [
        "https://www.gsmarena.com/rss-news-reviews.php3",
        "https://9to5google.com/feed/",
        "https://9to5mac.com/feed/",
    ],
    "GAMING": [
        "https://news.xbox.com/en-us/feed/",
        "https://blog.playstation.com/feed/",
        "https://www.ign.com/rss/articles/feed",
    ],
}
FEEDS["QUICK"] = [
    url for urls in FEEDS.values() for url in urls
]

_feed_cache: dict[str, list[dict]] = {}


class SkipStory(Exception):
    """Nothing new is available for this run."""


def _strip_html(text: str) -> str:
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", text or "")
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _entry_dt(entry: dict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass
    for key in ("published", "updated"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def _download_feed(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=FEED_TIMEOUT) as resp:
        return resp.read()


def fetch_feed(url: str) -> list[dict]:
    if url in _feed_cache:
        return _feed_cache[url]
    items: list[dict] = []
    try:
        parsed = feedparser.parse(_download_feed(url))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"WARNING: feed failed {url}: {exc}", file=sys.stderr, flush=True)
        _feed_cache[url] = items
        return items

    now = datetime.now(timezone.utc)
    for entry in parsed.entries or []:
        title = _strip_html(entry.get("title") or "")
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue
        published = _entry_dt(entry)
        if published is None or (now - published) > MAX_AGE or published > now + timedelta(minutes=15):
            continue
        summary = _strip_html(
            entry.get("summary") or entry.get("description") or ""
        )[:800]
        items.append(
            {
                "title": title,
                "link": link,
                "summary": summary,
                "published": published,
                "source_name": (parsed.feed.get("title") or "").strip(),
                "feed": url,
            }
        )
    _feed_cache[url] = items
    return items


def _theme_candidates(theme_key: str, rows: list[dict]) -> list[dict]:
    seen: set[str] = set()
    candidates: list[dict] = []
    for url in FEEDS.get(theme_key) or []:
        for item in fetch_feed(url):
            key = normalize_url(item["link"])
            if not key or key in seen:
                continue
            seen.add(key)
            if already_posted(rows, item["link"], item["title"]):
                continue
            item = dict(item)
            item["theme"] = theme_key
            candidates.append(item)
    candidates.sort(key=lambda i: i["published"], reverse=True)
    return candidates


def pick_feed_item(theme: str | None, rows: list[dict], themes: dict) -> dict:
    start = (theme or next_theme(rows)).upper()
    if start not in themes:
        raise SystemExit(f"Unknown theme {start}")
    last = (rows[-1].get("topic") or "").strip().upper() if rows else ""
    order = [start] + [t for t in THEME_ORDER if t != start]
    # Still avoid immediately repeating the last posted theme when we have to rotate.
    if last and last in order and last != start:
        order = [t for t in order if t != last] + [last]

    tried: list[str] = []
    for key in order:
        if key not in themes:
            continue
        tried.append(key)
        candidates = _theme_candidates(key, rows)
        if candidates:
            item = candidates[0]
            print(
                f"Picked RSS item for {key}: {item['title']} ({item['link']})",
                flush=True,
            )
            return item
        print(f"No fresh unused {key} items in the last 24 hours", flush=True)
    raise SkipStory(
        "No fresh unused official stories in the last 24 hours "
        f"(tried {', '.join(tried)})"
    )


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


def _validate(story: dict, rows: list[dict], themes: dict, source_url: str) -> dict:
    if story.get("skip"):
        raise SkipStory(story.get("skip_reason") or "Gemini found no usable story")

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

    source_url = (story.get("source_url") or source_url or "").strip()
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


def build_prompt(item: dict, theme_key: str, themes: dict) -> str:
    theme = themes[theme_key]
    return f"""You are the script writer for the YouTube Shorts channel Naveen Daily
({CHANNEL_URL}). Today's date is {today_ist()} (Asia/Kolkata).

Write an original voiceover about this single news item. Use only the title,
summary and link below. Do not invent facts, names, dates or figures that are
not in that material. Do not copy sentences from the summary — rewrite in
your own words.

Theme key: {theme_key}
On-screen tag: {theme.get('tag') or theme_key}
Playlist: {theme['playlist']}

Title: {item['title']}
Summary: {item['summary'] or '(no summary; use the title only)'}
Source URL: {item['link']}
Source name: {item.get('source_name') or ''}

Write in clear Indian English (natural, spoken, no slang, no hype, no clickbait).
The voiceover is an Indian female presenter. This channel is text-led graphics
only — do not mention footage, trailers or logos.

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
  "description": "2-3 short lines summarising the story, then Source: {item['link']}, then a follow line, then hashtags",
  "source_url": "{item['link']}",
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

Rules for the JSON:
- title must be 90 characters or fewer, including #Shorts.
- script must be 70 to 110 words, original wording, no copying from the summary.
- description must include the source link.
- The narrations, concatenated, must match the script almost word for word.
- 5 to 7 scenes. The first is the hook, the last is the end card.
- Use visual "cards" only if you also include a "cards" array of {{"title","body"}} pairs (max 3).

If the item is not a real news story, return: {{"skip": true, "skip_reason": "brief reason"}}
"""


def _status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    resp = getattr(exc, "response", None)
    if resp is not None:
        value = getattr(resp, "status_code", None) or getattr(resp, "status", None)
        if isinstance(value, int):
            return value
    return None


def _is_retryable(exc: BaseException) -> bool:
    status = _status_code(exc)
    if status in (429, 503):
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "429",
            "503",
            "unavailable",
            "resource_exhausted",
            "resource exhausted",
            "overloaded",
            "try again later",
            "high demand",
        )
    )


def _flash_models(client, exclude: set[str]) -> list[str]:
    names: list[str] = []
    try:
        for model in client.models.list():
            name = (getattr(model, "name", None) or "").removeprefix("models/")
            low = name.lower()
            if "flash" not in low:
                continue
            if any(skip in low for skip in ("embed", "tts", "image", "exp", "robotics")):
                continue
            if name in exclude or name.lower() in {n.lower() for n in exclude}:
                continue
            names.append(name)
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: could not list models: {exc}", file=sys.stderr, flush=True)
        return []

    def rank(name: str) -> tuple[int, str]:
        low = name.lower()
        if "3.8" in low:
            return (0, low)
        if "gemini-3" in low:
            return (1, low)
        if "2.5" in low:
            return (2, low)
        if "2.0" in low or "gemini-2" in low:
            return (3, low)
        return (4, low)

    names.sort(key=rank)
    # Unique while preserving order
    seen: set[str] = set()
    ordered: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _generate(client, prompt: str, model: str):
    from google.genai import types

    return client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.3,
        ),
    )


def generate_script(client, prompt: str, model: str = MODEL):
    last_exc: BaseException | None = None
    for attempt in range(4):  # first try + up to 3 backoff retries
        try:
            print(f"Calling {model} (attempt {attempt + 1}/4)", flush=True)
            return _generate(client, prompt, model), model
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if not _is_retryable(exc) or attempt == 3:
                break
            delay = 2 ** (attempt + 1)
            print(
                f"Model {model} returned a retryable error; waiting {delay}s",
                flush=True,
            )
            time.sleep(delay)

    tried = {model}
    for alt in _flash_models(client, tried):
        print(f"Falling back to {alt}", flush=True)
        try:
            return _generate(client, prompt, alt), alt
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if _is_retryable(exc):
                tried.add(alt)
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Gemini returned no response")


def pick_story(api_key: str | None = None, theme: str | None = None) -> dict:
    api_key = api_key or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set")

    from google import genai

    themes = load_themes()
    rows = read_posted()
    item = pick_feed_item(theme, rows, themes)
    theme_key = item["theme"]

    prompt = build_prompt(item, theme_key, themes)
    client = genai.Client(api_key=api_key)
    response, used_model = generate_script(client, prompt)
    print(f"Script written with {used_model}", flush=True)
    raw = (response.text or "").strip()
    story = _extract_json(raw)
    if not story.get("topic"):
        story["topic"] = theme_key
    if not story.get("source_url"):
        story["source_url"] = item["link"]
    return _validate(story, rows, themes, item["link"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pick one fresh official-source Shorts story from RSS feeds.")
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
