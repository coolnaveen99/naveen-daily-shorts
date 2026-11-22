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

from pipeline.dedup import find_duplicate
from pipeline.common import (
    CHANNEL_URL,
    ROOT,
    THEME_ORDER,
    NEWS_HASHTAGS,
    already_posted,
    build_hashtags,
    clamp_description,
    fit_tags,
    load_themes,
    next_theme,
    normalize_url,
    read_posted,
    slugify,
    today_ist,
)
from pipeline.growth import finalize_script, series_line
from pipeline.images import attach_backgrounds


DEFAULT_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
]
MODEL = DEFAULT_MODELS[0]
TRIES_PER_MODEL = 2
# Cap each Gemini HTTP call so a stuck 503 cannot hold the job for minutes.
GEMINI_TIMEOUT_MS = 45_000
MAX_AGE = timedelta(hours=24)
FEED_TIMEOUT = 15
USER_AGENT = (
    "NaveenDailyBot/1.0 (+https://www.youtube.com/@naveendailyofficial)"
)

# Verified live on 2026-11-18. Dead URLs were dropped (see comments).
FEEDS: dict[str, list[str]] = {
    "AI": [
        "https://blog.google/technology/ai/rss/",
        "https://openai.com/news/rss.xml",
        "https://blogs.nvidia.com/feed/",
        "https://huggingface.co/blog/feed.xml",
        "https://github.blog/ai-and-ml/feed/",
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
        # Wearables, laptops, audio, smart home and other gadgets — not just phones.
        "https://9to5toys.com/feed/",
        "https://www.theverge.com/rss/gadgets/index.xml",
        "https://www.engadget.com/rss.xml",
        "https://www.soundguys.com/feed/",
    ],
    "GAMING": [
        "https://news.xbox.com/en-us/feed/",
        "https://blog.playstation.com/feed/",
        "https://www.ign.com/rss/articles/feed",
    ],
    "CAREER": [
        "https://techcrunch.com/category/startups/feed/",
        "https://techcrunch.com/tag/layoffs/feed/",
        "https://www.livemint.com/rss/technology",
        "https://www.livemint.com/rss/industry",
        "https://inc42.com/feed/",  # /buzz/feed/ is intermittently 404
        # economictimes jobs RSS URLs were live but empty (0 items); dropped.
    ],
    "SECURITY": [
        "https://krebsonsecurity.com/feed/",  # trailing slash required
        "https://www.bleepingcomputer.com/feed/",
        "https://thehackernews.com/feeds/posts/default",
    ],
    "SPACE": [
        "https://www.nasa.gov/news-release/feed/",
        "https://www.space.com/feeds.xml",  # /feeds/all redirects here; the short URL can 500
    ],
    "EV": [
        "https://electrek.co/feed/",
        "https://insideevs.com/feed/",  # insideevs.com/rss/news/ returned 404
    ],
    "APPS": [
        "https://techcrunch.com/category/apps/feed/",
        "https://www.socialmediatoday.com/feeds/news",
    ],
    "UPCOMING": [
        "https://www.gsmarena.com/rss-news-reviews.php3",
        "https://feeds.feedburner.com/gadgets360-latest",  # gadgets360.com/rss/news was 403
        "https://9to5google.com/feed/",
        "https://9to5mac.com/feed/",
        "https://www.theverge.com/rss/index.xml",
        "https://9to5toys.com/feed/",
        "https://electrek.co/feed/",  # upcoming cars / EVs
        # smartprix, bgr.in and 91mobiles feeds were dead; dropped.
    ],
}
# Quick Takes stays a mix of the broad tech/mobile/AI/gaming feeds so a
# single run does not have to fetch every niche feed.
_quick: list[str] = []
_seen: set[str] = set()
for _key in ("AI", "TECH", "MOBILE", "GAMING"):
    for _url in FEEDS[_key]:
        if _url not in _seen:
            _seen.add(_url)
            _quick.append(_url)
FEEDS["QUICK"] = _quick

# Upcoming Launches: only items about launches, teasers, dates or leaks.
_UPCOMING_RE = re.compile(
    r"\b("
    r"launch(?:es|ed|ing)?|"
    r"teasers?|"
    r"teas(?:e|es|ed|ing)|"
    r"upcoming|"
    r"coming\s+soon|"
    r"leaks?|leaked|leaking|"
    r"release\s+dates?|"
    r"unveils?|unveiled|unveiling|"
    r"pre-?orders?|"
    r"debuts?|debuted|"
    r"rumou?rs?|rumou?red|"
    r"reportedly|"
    r"launch\s+window|"
    r"release\s+window|"
    r"goes\s+on\s+sale|"
    r"set\s+to\s+(?:launch|arrive|debut|release)|"
    r"first\s+look|"
    r"official(?:ly)?\s+announced"
    r")\b",
    re.I,
)
# Career & Jobs feeds also carry general startup news; keep hiring/layoff stories.
_CAREER_RE = re.compile(
    r"\b("
    r"hir(?:e|es|ed|ing)|"
    r"layoffs?|"
    r"laid\s+off|"
    r"jobs?|"
    r"workforce|"
    r"recruit(?:ing|ment|er|ers)?|"
    r"employment|unemployment|"
    r"headcount|"
    r"staff(?:ing|ed)?|"
    r"careers?|"
    r"intern(?:s|ship|ships)?|"
    r"job\s+cuts?|"
    r"cutting\s+jobs|"
    r"employees?|"
    r"workers?|"
    r"talent|"
    r"h-?1b|"
    r"severance|"
    r"attrition|"
    r"return[\s-]to[\s-]office|"
    r"\brto\b|"
    r"work\s+from\s+home|"
    r"redundan(?:cy|cies)|"
    r"resign(?:s|ed|ation)|"
    r"pay\s+cut|"
    r"salar(?:y|ies)|"
    r"wages?"
    r")\b",
    re.I,
)
THEME_ITEM_FILTERS: dict[str, re.Pattern[str]] = {
    "UPCOMING": _UPCOMING_RE,
    "CAREER": _CAREER_RE,
}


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


def _passes_theme_filter(theme_key: str, item: dict) -> bool:
    pattern = THEME_ITEM_FILTERS.get(theme_key)
    if not pattern:
        return True
    # Upcoming: match the title only. Summaries cause false hits such as
    # "made its debut last month" or "Black Friday deals launched".
    if theme_key == "UPCOMING":
        return bool(pattern.search(item.get("title") or ""))
    blob = f"{item.get('title') or ''} {item.get('summary') or ''}"
    return bool(pattern.search(blob))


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
            if find_duplicate(item["title"], [item["link"]], rows, threshold=0.6, min_shared=3):
                continue
            if not _passes_theme_filter(theme_key, item):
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

    script = re.sub(r"\s+", " ", (story.get("script") or "").strip())
    words = _word_count(script)
    if words < 50 or words > 140:
        raise ValueError(f"Script word count {words} is outside 50–140")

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
    norm_hash = build_hashtags(NEWS_HASHTAGS[1:3], hashtags, NEWS_HASHTAGS[3:])
    slug = slugify(story.get("slug") or headline)
    kicker = (story.get("kicker") or today_ist())
    scenes = _build_scenes(script, headline, kicker, story.get("scenes"))
    playlist = theme["playlist"]
    description = build_news_description(
        (story.get("description") or "").strip(), scenes, source_url, norm_hash,
        playlist=playlist,
    )
    result = {
        "slug": slug,
        "topic": topic,
        "title": title,
        "headline": headline,
        "description": description,
        "tags": fit_tags([str(t).strip() for t in tags] + [h.lstrip("#") for h in norm_hash]),
        "hashtags": norm_hash,
        "playlist": playlist,
        "source_url": source_url,
        "source_urls": [source_url],
        "script": script,
        "scenes": scenes,
    }
    result = finalize_script(result, tutorial=False, seed=slug or source_url, max_words=130)
    words = _word_count(result["script"])
    if words < 55 or words > 130:
        raise ValueError(f"Script word count {words} is outside 55–130")
    return result


def build_news_description(intro: str, scenes: list[dict], source_url: str, hashtags: list[str], playlist: str | None = None) -> str:
    """Intro, numbered key points, official source, follow line, hashtags."""
    intro_lines = [
        ln for ln in intro.splitlines()
        if ln.strip() and not ln.strip().startswith("#") and not ln.lower().startswith("source")
        and "youtube.com/@naveendaily" not in ln
    ]
    points = []
    for scene in scenes:
        if scene.get("visual") in {"hook", "endcard"}:
            continue
        text = (scene.get("narration") or scene.get("headline") or "").strip()
        if text and text not in points:
            points.append(text)
    parts = ["\n".join(intro_lines).strip()]
    if points:
        parts.append("Key points:\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(points, 1)))
    parts.append(f"Official source: {source_url}")
    more = series_line(playlist)
    if more:
        parts.append(more)
    parts.append(f"Follow Naveen Daily for daily tech & AI news: {CHANNEL_URL}")
    parts.append(" ".join(hashtags))
    return clamp_description("\n\n".join(p for p in parts if p))


def _upcoming_rules(theme_key: str) -> str:
    if theme_key != "UPCOMING":
        return ""
    return (
        "\nUpcoming Launches rules:\n"
        "- Cover launch dates, official teasers and confirmed specs for phones, "
        "gadgets, laptops, wearables, consoles or cars/EVs.\n"
        "- If the source presents the item as a leak, rumour, unofficial report "
        "or unconfirmed claim, you MUST use the word \"reportedly\" in both the "
        "title and the script. Never state a leak or rumour as fact.\n"
        "- Official teasers, confirmed launch dates and confirmed specs may be "
        "stated as fact.\n"
    )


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
{_upcoming_rules(theme_key)}
Write in clear Indian English (natural, spoken, no slang, no hype, no clickbait).
The voiceover is a clear Indian English presenter. This channel is text-led graphics
only — do not mention footage, trailers or logos.

Return ONLY a JSON object with this shape:
{{
  "skip": false,
  "skip_reason": null,
  "topic": "{theme_key}",
  "title": "keyword-first headline, max 60 characters, no hashtags, with a short curiosity hook",
  "headline": "plain headline without hashtags, for our log",
  "kicker": "short date or label such as 18 NOV 2026",
  "slug": "kebab-case-slug",
  "script": "70 to 110 words. Start with a punchy one-sentence hook as a question or bold promise (no 'hey guys' or 'in this video'). Then the fact, one or two supporting details, and a 'Why it matters:' sentence. Do not write a subscribe line; one is added automatically so the ending loops back to the hook.",
  "description": "2-3 short plain lines summarising the story (no links, no hashtags; key points and the source are added automatically)",
  "source_url": "{item['link']}",
  "source_name": "publisher name",
  "hashtags": ["6-8 topic-specific hashtags, e.g. company, product, technology names"],
  "tags": ["10-15 YouTube search tags without hashes"],
  "playlist": "{theme['playlist']}",
  "scenes": [
    {{"id": "hook", "narration": "first sentence of the script", "headline": "the hook line, shown large on screen", "visual": "hook", "motion": "zoom_in"}},
    {{"id": "announce", "narration": "announcement sentence", "headline": "short fact", "subhead": "optional", "kicker": "DATE", "visual": "typography", "motion": "slide_up"}},
    {{"id": "detail", "narration": "supporting detail", "headline": "short detail", "visual": "typography", "motion": "slide_up"}},
    {{"id": "why", "narration": "Why it matters: ...", "headline": "the implication", "kicker": "WHY IT MATTERS", "visual": "statement", "motion": "slide_up"}},
    {{"id": "end", "narration": "short subscribe CTA", "headline": "short subscribe CTA", "visual": "endcard", "motion": "zoom_in"}}
  ]
}}

Rules for the JSON:
- title must be 60 characters or fewer, keyword first, no hashtags. #Shorts goes in the description only.
- script must be 70 to 110 words, original wording, no copying from the summary.
- description must include the source link.
- The narrations, concatenated, must match the script almost word for word.
- 5 to 7 scenes. The first is the hook, the last is the end card.
- Use visual "cards" only if you also include a "cards" array of {{"title","body"}} pairs (max 3).

If the item is not a real news story, return: {{"skip": true, "skip_reason": "brief reason"}}
"""


def configured_models() -> list[str]:
    raw = os.environ.get("GEMINI_MODELS", "").strip()
    if raw:
        return [part.strip() for part in raw.split(",") if part.strip()]
    return list(DEFAULT_MODELS)


def _is_model_missing(exc: BaseException) -> bool:
    status = _status_code(exc)
    if status in (404,):
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "not found",
            "is not found for",
            "not supported",
            "unknown model",
        )
    ) and status in (400, 404, None)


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
            "timeout",
            "timed out",
            "deadline",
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


def _generate(client, prompt: str, model: str, timeout_ms: int = GEMINI_TIMEOUT_MS):
    from google.genai import types

    return client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.3,
            http_options=types.HttpOptions(timeout=timeout_ms),
        ),
    )


def generate_script(
    client,
    prompt: str,
    models: list[str] | None = None,
    tries_per_model: int = TRIES_PER_MODEL,
    generate_fn=None,
    list_fn=None,
    timeout_ms: int = GEMINI_TIMEOUT_MS,
):
    """Write a script, failing over quickly across free-tier flash models.

    Tries each configured model up to twice, then the next model, then
    whatever flash models list_models() still returns. No Search grounding.
    """
    generate_fn = generate_fn or (lambda model: _generate(client, prompt, model, timeout_ms))
    models = list(models or configured_models())
    if not models:
        models = list(DEFAULT_MODELS)
    last_exc: BaseException | None = None
    tried: set[str] = set()

    def _try_model(model: str, attempts: int) -> tuple | None:
        nonlocal last_exc
        tried.add(model)
        for attempt in range(attempts):
            try:
                print(f"Calling {model} (attempt {attempt + 1}/{attempts})", flush=True)
                return generate_fn(model), model
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if _is_model_missing(exc):
                    print(f"Model {model} is not available; trying the next one", flush=True)
                    return None
                if not _is_retryable(exc):
                    raise
                if attempt + 1 >= attempts:
                    print(
                        f"Model {model} still retryable after {attempts} tries; moving on",
                        flush=True,
                    )
                    return None
                delay = 2 ** attempt  # 1s, then fail over
                print(
                    f"Model {model} returned a retryable error; waiting {delay}s",
                    flush=True,
                )
                time.sleep(delay)
        return None

    for model in models:
        result = _try_model(model, tries_per_model)
        if result is not None:
            return result

    list_fn = list_fn or (lambda exclude: _flash_models(client, exclude))
    for alt in list_fn(tried):
        print(f"Falling back to {alt}", flush=True)
        result = _try_model(alt, 1)
        if result is not None:
            return result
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
    script = _validate(story, rows, themes, item["link"])
    return attach_backgrounds(script)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pick one fresh official-source Shorts story from RSS feeds.")
    parser.add_argument("--theme", default=None, help="Force a theme key (TECH, CAREER, AI, SECURITY, MOBILE, SPACE, QUICK, EV, GAMING, APPS, UPCOMING)")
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
