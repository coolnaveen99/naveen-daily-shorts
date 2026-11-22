"""Topic de-duplication shared by Shorts (tutorial + news) and long videos.

A candidate is a duplicate of an earlier upload when, inside the window:
- any of its source URLs matches (tracking params, www and trailing / ignored), or
- the titles are near-identical (common.titles_similar), or
- the topic keywords overlap a lot (Jaccard >= threshold and >= 2 shared words),
  after dropping filler such as "how to", "guide", "beginners", "free", "60s".
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from pipeline.common import (
    DEDUP_DAYS,
    IST,
    KIND_LONG,
    KIND_SHORT,
    normalize_url,
    now_utc,
    row_kind,
    titles_similar,
)

_FILLER = {
    "the", "a", "an", "to", "of", "and", "in", "on", "for", "with", "at", "is", "its", "as", "by",
    "from", "your", "you", "my", "it", "this", "that", "how", "what", "why", "use", "using", "get",
    "guide", "tutorial", "beginner", "beginners", "complete", "full", "free", "easy", "quick", "fast",
    "step", "steps", "tips", "tip", "tricks", "pc", "60s", "60", "seconds", "minutes", "minute",
    "new", "best", "learn", "explained", "masterclass", "done", "right", "first", "basics", "shorts",
    "video", "2025", "2026", "vs", "or", "no", "without", "like", "pro", "power", "user",
}


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def topic_tokens(text: str) -> set[str]:
    text = re.sub(r"#\s*shorts\b", " ", text or "", flags=re.I).lower()
    text = re.sub(r"[^a-z0-9+\s]", " ", text)
    return {_stem(w) for w in text.split() if len(w) > 1 and w not in _FILLER}


def keyword_overlap(left: str, right: str) -> tuple[float, int]:
    a, b = topic_tokens(left), topic_tokens(right)
    if not a or not b:
        return 0.0, 0
    inter = len(a & b)
    return inter / len(a | b), inter


def _row_date(row: dict) -> date | None:
    raw = (row.get("date") or "").strip()
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def rows_in_window(rows: list[dict], days: int | None, now: datetime | None = None) -> list[dict]:
    if days is None:
        return list(rows)
    today = (now or now_utc()).astimezone(IST).date()
    cutoff = today - timedelta(days=days)
    out = []
    for row in rows:
        d = _row_date(row)
        if d is None or d >= cutoff:
            out.append(row)
    return out


def find_duplicate(
    title: str,
    urls: list[str] | None,
    rows: list[dict],
    *,
    kinds: set[str] | None = None,
    days: int | None = DEDUP_DAYS,
    now: datetime | None = None,
    threshold: float = 0.5,
    min_shared: int = 2,
) -> dict | None:
    """Return the earlier row this candidate duplicates, or None."""
    wanted = {normalize_url(u) for u in (urls or []) if u}
    wanted.discard("")
    for row in rows_in_window(rows, days, now):
        if kinds is not None and row_kind(row) not in kinds:
            continue
        if wanted and normalize_url(row.get("source_url") or "") in wanted:
            return row
        other = row.get("headline") or ""
        if titles_similar(title, other):
            return row
        score, shared = keyword_overlap(title, other)
        if shared >= min_shared and score >= threshold:
            return row
    return None


def short_conflict(title: str, urls: list[str] | None, rows: list[dict], now: datetime | None = None) -> dict | None:
    """A Short may not repeat another Short's topic within DEDUP_DAYS."""
    return find_duplicate(title, urls, rows, kinds={KIND_SHORT}, days=DEDUP_DAYS, now=now,
                          threshold=0.6, min_shared=3)


def long_teaser_of(title: str, urls: list[str] | None, rows: list[dict]) -> dict | None:
    """Long video this Short would tease (allowed only when the Short links to it)."""
    return find_duplicate(title, urls, rows, kinds={KIND_LONG}, days=None)


def long_conflict(title: str, urls: list[str] | None, rows: list[dict]) -> dict | None:
    """Long videos never duplicate each other (all-time check)."""
    return find_duplicate(title, urls, rows, kinds={KIND_LONG}, days=None, threshold=0.5)
