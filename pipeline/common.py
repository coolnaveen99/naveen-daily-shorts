"""Shared paths, theme table and posted.csv helpers."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
DAILY_CAP = 10
CHANNEL_ID = "UCi6N4zCZHPny7yLd3TnGTag"
CHANNEL_HANDLE = "@naveendailyofficial"
CHANNEL_URL = "https://www.youtube.com/@naveendailyofficial"

POSTED_CSV = ROOT / "data" / "posted.csv"
THEMES_PATH = ROOT / "themes.json"
WORK_DIR = ROOT / "work"
OUT_DIR = ROOT / "out"

POSTED_FIELDS = ["date", "headline", "source_url", "video_url", "music_track", "topic"]

THEME_ORDER = ["TECH", "AI", "MOBILE", "QUICK", "GAMING"]


def load_themes() -> dict:
    data = json.loads(THEMES_PATH.read_text())
    return data.get("themes") or data


def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def now_ist_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z")


def read_posted(path: Path = POSTED_CSV) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def posted_today(rows: list[dict], day: str | None = None) -> list[dict]:
    day = day or today_ist()
    return [r for r in rows if (r.get("date") or "").strip() == day]


def under_daily_cap(rows: list[dict] | None = None) -> tuple[bool, int, str]:
    rows = rows if rows is not None else read_posted()
    day = today_ist()
    count = len(posted_today(rows, day))
    return count < DAILY_CAP, count, day


def append_posted(row: dict, path: Path = POSTED_CSV) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=POSTED_FIELDS, lineterminator="\n")
        if new_file:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in POSTED_FIELDS})


def normalize_url(url: str) -> str:
    url = (url or "").strip().split("#")[0].rstrip("/")
    return url.lower()


def already_posted(rows: list[dict], source_url: str, headline: str) -> bool:
    url = normalize_url(source_url)
    head = re.sub(r"\s+", " ", (headline or "").strip().lower())
    for row in rows:
        if url and normalize_url(row.get("source_url") or "") == url:
            return True
        existing = re.sub(r"\s+", " ", (row.get("headline") or "").strip().lower())
        if head and existing and (head == existing or head in existing or existing in head):
            return True
    return False


def next_theme(rows: list[dict], day: str | None = None) -> str:
    """Rotate themes; never repeat the last topic; prefer the least-used today."""
    day = day or today_ist()
    last = (rows[-1].get("topic") or "").strip().upper() if rows else ""
    counts = Counter((r.get("topic") or "").strip().upper() for r in posted_today(rows, day))
    candidates = [t for t in THEME_ORDER if t != last] or list(THEME_ORDER)
    candidates.sort(key=lambda t: (counts[t], THEME_ORDER.index(t)))
    return candidates[0]


def slugify(text: str, fallback: str = "short") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:60].strip("-") or fallback)
