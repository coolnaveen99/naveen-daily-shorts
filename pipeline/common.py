"""Shared paths, theme table, posted.csv helpers and publish-gate state."""

from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
# Daily target: 5 long 16:9 tutorials first, then 10 Shorts (15 total).
# Both kinds still share the 25-minute gap and the uploadLimitExceeded /
# quotaExceeded block in data/state.json. A 15/day target may re-hit
# YouTube's new-channel rolling cap; the block/backoff must stay intact.
SHORTS_DAILY_CAP = 10
LONG_DAILY_CAP = 5
DAILY_CAP = SHORTS_DAILY_CAP  # Shorts cap (kept for older callers/tests)
TOTAL_DAILY_CAP = SHORTS_DAILY_CAP + LONG_DAILY_CAP
LONG_SLOT_HOUR_IST = 0  # longs go out first, from 00:01 IST each day
PUBLISH_START_IST = "2027-01-01T00:01:00+05:30"
SHORTS_FALLBACK_HOUR_IST = 18  # after this hour a failed long no longer blocks Shorts
DEDUP_DAYS = 60
MIN_GAP_MINUTES = 25
UPLOAD_BLOCK_HOURS = 12
CHANNEL_ID = "UCi6N4zCZHPny7yLd3TnGTag"
CHANNEL_HANDLE = "@naveendailyofficial"
CHANNEL_URL = "https://www.youtube.com/@naveendailyofficial"

POSTED_CSV = ROOT / "data" / "posted.csv"
STATE_PATH = ROOT / "data" / "state.json"
THEMES_PATH = ROOT / "themes.json"
WORK_DIR = ROOT / "work"
OUT_DIR = ROOT / "out"

POSTED_FIELDS = [
    "date",
    "headline",
    "source_url",
    "video_url",
    "music_track",
    "topic",
    "posted_at",
    "kind",
]
KIND_SHORT = "short"
KIND_LONG = "long"

THEME_ORDER = [
    "TECH",
    "CAREER",
    "AI",
    "SECURITY",
    "MOBILE",
    "SPACE",
    "QUICK",
    "EV",
    "GAMING",
    "APPS",
    "UPCOMING",
]
PLAYLISTS_PATH = ROOT / "data" / "playlists.json"
TUTORIALS_PATH = ROOT / "data" / "tutorials.json"
SETTINGS_PATH = ROOT / "data" / "settings.json"
# Categories boosted while gaming is paused (open-source LLMs and practical AI).
OPEN_LLM_CATEGORIES = frozenset({"local-ai", "ai-tools"})
TUTORIAL_TOPIC = "TUTORIAL"
MAX_DESCRIPTION = 4900   # YouTube limit is 5000 characters
MAX_TAGS_CHARS = 480     # YouTube limit is 500 characters
MAX_HASHTAGS = 15        # YouTube ignores every hashtag if there are more than 15
BROAD_HASHTAGS = ["#Shorts", "#Tech", "#TechTips", "#Tutorial", "#HowTo", "#AI"]
NEWS_HASHTAGS = ["#Shorts", "#Tech", "#TechNews", "#AI", "#Technology", "#TechUpdate", "#TechNewsIndia"]
# Personal bike vlogs — never auto-post news here.
EXCLUDED_PLAYLISTS = {"Ride Diaries"}

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "utm_cid",
    "fbclid",
    "gclid",
    "gbraid",
    "wbraid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
    "source",
    "rss",
    "feature",
    "si",
}

_TITLE_STOP = {
    "the",
    "a",
    "an",
    "to",
    "of",
    "and",
    "in",
    "on",
    "for",
    "with",
    "at",
    "is",
    "its",
    "as",
    "by",
    "from",
    "shorts",
}


def load_themes() -> dict:
    data = json.loads(THEMES_PATH.read_text())
    return data.get("themes") or data


def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def now_ist_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_utc_ist(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    ist = dt.astimezone(IST)
    return f"{dt.strftime('%Y-%m-%d %H:%M UTC')} ({ist.strftime('%Y-%m-%d %H:%M IST')})"


def load_state(path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(updates: dict, path: Path = STATE_PATH) -> dict:
    state = load_state(path)
    state.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return state


def upload_blocked_until(path: Path = STATE_PATH, now: datetime | None = None) -> datetime | None:
    raw = load_state(path).get("upload_blocked_until")
    until = parse_iso(raw if isinstance(raw, str) else None)
    if not until:
        return None
    if (now or now_utc()) >= until:
        return None
    return until


def upload_block_reason(path: Path = STATE_PATH) -> str:
    reason = load_state(path).get("upload_block_reason") or "upload blocked"
    return str(reason)


def set_upload_blocked(
    reason: str,
    hours: float = UPLOAD_BLOCK_HOURS,
    path: Path = STATE_PATH,
    now: datetime | None = None,
) -> datetime:
    now = now or now_utc()
    until = now + timedelta(hours=hours)
    save_state(
        {
            "upload_blocked_until": until.isoformat(),
            "upload_block_reason": reason,
            "upload_blocked_at": now.isoformat(),
        },
        path=path,
    )
    return until


def record_last_post(at: datetime | None = None, path: Path = STATE_PATH) -> datetime:
    at = at or now_utc()
    save_state({"last_posted_at": at.isoformat()}, path=path)
    return at


def last_posted_at(
    rows: list[dict] | None = None,
    state_path: Path = STATE_PATH,
) -> datetime | None:
    candidates: list[datetime] = []
    dt = parse_iso(load_state(state_path).get("last_posted_at"))
    if dt:
        candidates.append(dt)
    rows = rows if rows is not None else read_posted()
    for row in reversed(rows):
        dt = parse_iso(row.get("posted_at") or "")
        if dt:
            candidates.append(dt)
            break
    return max(candidates) if candidates else None


def publishing_started(now: datetime | None = None) -> bool:
    return (now or now_utc()) >= datetime.fromisoformat(PUBLISH_START_IST)


def can_publish(
    rows: list[dict] | None = None,
    skip_upload: bool = False,
    now: datetime | None = None,
    state_path: Path = STATE_PATH,
    kind: str = KIND_SHORT,
) -> tuple[bool, str, dict]:
    """Return whether expensive work should run for a Short or a long video.

    The per-kind daily cap always applies. The YouTube block marker and the
    25-minute gap (shared by both kinds) are skipped with --skip-upload.
    """
    rows = rows if rows is not None else read_posted()
    now = now or now_utc()
    cap = LONG_DAILY_CAP if kind == KIND_LONG else SHORTS_DAILY_CAP
    ok_cap, count, day = under_daily_cap(rows, kind=kind)
    info = {"count": count, "day": day, "cap": cap, "kind": kind,
            "total": len(posted_today(rows, day))}
    if not ok_cap:
        label = "long videos" if kind == KIND_LONG else "Shorts"
        return False, f"daily cap of {cap} {label} already reached", info
    if info["total"] >= TOTAL_DAILY_CAP:
        return False, f"daily total of {TOTAL_DAILY_CAP} uploads already reached", info
    if skip_upload:
        return True, "skip_upload", info
    blocked = upload_blocked_until(path=state_path, now=now)
    if blocked:
        reason = upload_block_reason(path=state_path)
        return (
            False,
            f"YouTube {reason}; uploads blocked until {format_utc_ist(blocked)}",
            {**info, "blocked_until": blocked.isoformat(), "reason": reason},
        )
    posted = last_posted_at(rows, state_path=state_path)
    if posted is not None:
        elapsed = (now - posted).total_seconds()
        info["seconds_since_last_post"] = elapsed
        min_seconds = MIN_GAP_MINUTES * 60
        if elapsed < min_seconds:
            waited = max(0, int(elapsed // 60))
            return (
                False,
                f"only {waited} min since last upload; need a {MIN_GAP_MINUTES}-minute gap",
                info,
            )
    return True, "ok", info




def should_spend_slot(
    *,
    mode: str = "auto",
    theme: str | None = None,
    tutorial: str | None = None,
    script=None,
    long_topic: str | None = None,
    skip_upload: bool = False,
    rows: list[dict] | None = None,
    now: datetime | None = None,
    state_path: Path = STATE_PATH,
) -> tuple[bool, str]:
    """Whether a run should install tools and render, or exit before that work.

    Mirrors the auto-mode gates in pipeline.run so GitHub Actions can skip
    ffmpeg and pip when the slot cannot upload (quiet hours, 25-minute gap,
    daily cap, or a YouTube block). Manual overrides still honour those
    publish checks; --skip-upload still skips the gap and block, as can_publish
    does. Unexpected caller values are treated as empty.
    """
    def _present(value) -> bool:
        if value is None or value is False:
            return False
        return bool(str(value).strip())

    mode = (mode or "auto").strip().lower() or "auto"
    now = now or now_utc()
    rows = rows if rows is not None else read_posted()
    script_is_long = False
    if _present(script):
        try:
            raw = Path(script).read_text(encoding="utf-8")
            script_is_long = json.loads(raw).get("kind") == KIND_LONG
        except (OSError, ValueError):
            script_is_long = False

    auto = (
        mode == "auto"
        and not _present(theme)
        and not _present(tutorial)
        and not _present(script)
        and not _present(long_topic)
    )
    if auto and hold_shorts_for_longs(rows, now=now) and not long_due(rows, now=now):
        return False, "Waiting for 00:01 IST long-video slot; Shorts wait until today's long videos are done"

    want_long = mode == "long" or _present(long_topic) or script_is_long or (auto and long_due(rows, now=now))
    if want_long:
        ok, reason, _info = can_publish(
            rows=rows, skip_upload=skip_upload, now=now, state_path=state_path, kind=KIND_LONG,
        )
        if ok:
            return True, "long video slot is open"
        forced_long = mode == "long" or _present(long_topic) or script_is_long
        if forced_long:
            return False, reason
        if auto and long_due(rows, now=now) and now.astimezone(IST).hour < SHORTS_FALLBACK_HOUR_IST:
            return False, f"Long due and none made this run; holding Shorts until the next run ({reason})"

    ok, reason, _info = can_publish(
        rows=rows, skip_upload=skip_upload, now=now, state_path=state_path, kind=KIND_SHORT,
    )
    if ok:
        return True, "Shorts slot is open"
    return False, reason


def row_kind(row: dict) -> str:
    return KIND_LONG if (row.get("kind") or "").strip().lower() == KIND_LONG else KIND_SHORT


def rows_of_kind(rows: list[dict], kind: str) -> list[dict]:
    return [r for r in rows if row_kind(r) == kind]


def longs_today(rows: list[dict], now: datetime | None = None) -> int:
    """How many long videos are already logged for the IST day of *now*."""
    now = now or now_utc()
    day = now.astimezone(IST).date().isoformat()
    return len(rows_of_kind(posted_today(rows, day), KIND_LONG))


def longs_pause_until(path: Path | None = None) -> datetime | None:
    """Optional auto-long pause from PAUSE_LONGS_UNTIL or settings pause_longs_until."""
    raw = os.environ.get("PAUSE_LONGS_UNTIL") or load_settings(path).get("pause_longs_until") or ""
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt


def longs_are_paused(now: datetime | None = None, path: Path | None = None) -> bool:
    now = now or now_utc()
    until = longs_pause_until(path)
    return bool(until and now < until)


def long_due(rows: list[dict], now: datetime | None = None) -> bool:
    """True after the 7 AM IST slot while today's long count is under LONG_DAILY_CAP."""
    now = now or now_utc()
    if longs_are_paused(now=now):
        return False
    ist = now.astimezone(IST)
    if (ist.hour, ist.minute) < (LONG_SLOT_HOUR_IST, 1):
        return False
    return longs_today(rows, now) < LONG_DAILY_CAP


def hold_shorts_for_longs(rows: list[dict], now: datetime | None = None) -> bool:
    """True while today's long videos are not yet finished (including before 7 AM IST).

    Auto mode skips Shorts in this window so the 5 longs go out first each day.
    A pause_longs_until / PAUSE_LONGS_UNTIL flag lifts this hold so Shorts can
    use morning slots while long-script models are unavailable.
    """
    now = now or now_utc()
    if longs_are_paused(now=now):
        return False
    return longs_today(rows, now) < LONG_DAILY_CAP


def _migrate_posted_rows(path: Path) -> None:
    if not path.exists():
        return
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    if fields == POSTED_FIELDS:
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=POSTED_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in POSTED_FIELDS})


def read_posted(path: Path = POSTED_CSV) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def posted_today(rows: list[dict], day: str | None = None) -> list[dict]:
    day = day or today_ist()
    return [r for r in rows if (r.get("date") or "").strip() == day]


def under_daily_cap(rows: list[dict] | None = None, kind: str = KIND_SHORT) -> tuple[bool, int, str]:
    rows = rows if rows is not None else read_posted()
    day = today_ist()
    count = len(rows_of_kind(posted_today(rows, day), kind))
    cap = LONG_DAILY_CAP if kind == KIND_LONG else SHORTS_DAILY_CAP
    return count < cap, count, day


def append_posted(row: dict, path: Path = POSTED_CSV) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _migrate_posted_rows(path)
        new_file = False
    else:
        new_file = True
    if not row.get("posted_at"):
        row = {**row, "posted_at": now_utc().isoformat()}
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=POSTED_FIELDS, lineterminator="\n")
        if new_file:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in POSTED_FIELDS})


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    url = url.split("#")[0]
    try:
        parts = urlparse(url)
    except ValueError:
        return url.rstrip("/").lower()
    scheme = (parts.scheme or "https").lower()
    host = (parts.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(":80") and scheme == "http":
        host = host[:-3]
    elif host.endswith(":443") and scheme == "https":
        host = host[:-4]
    path = parts.path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query = urlencode(query_pairs)
    return urlunparse((scheme, host, path, "", query, "")).lower()


def _plain_title(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip().lower())
    text = re.sub(r"\s*#\s*shorts\s*$", "", text, flags=re.I).strip()
    return text


def _title_tokens(text: str) -> set[str]:
    text = re.sub(r"#\s*shorts\b", " ", text or "", flags=re.I)
    text = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    return {w for w in text.split() if len(w) > 1 and w not in _TITLE_STOP}


def titles_similar(left: str, right: str, threshold: float = 0.75) -> bool:
    a = _plain_title(left)
    b = _plain_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if shorter in longer and (len(shorter) >= 24 or len(shorter.split()) >= 4):
        return True
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    union = len(ta | tb)
    if not union:
        return False
    return (inter / union) >= threshold and inter >= 4


def already_posted(rows: list[dict], source_url: str, headline: str) -> bool:
    url = normalize_url(source_url)
    for row in rows:
        if url and normalize_url(row.get("source_url") or "") == url:
            return True
        if titles_similar(headline, row.get("headline") or ""):
            return True
    return False


def load_playlist_ids(path: Path | None = None) -> dict[str, str]:
    """Map playlist title -> YouTube playlist ID (news + how_to sections).

    Empty IDs are ignored, so a placeholder like "How-To Tutorials": "" is safe.
    """
    path = path or PLAYLISTS_PATH
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    sections = [data.get("news"), data.get("how_to")]
    if not any(isinstance(sec, dict) for sec in sections):
        sections = [data]
    for sec in sections:
        if isinstance(sec, dict):
            out.update({k: v.strip() for k, v in sec.items() if isinstance(v, str) and v.strip()})
    return out


def how_to_playlist(path: Path | None = None) -> str | None:
    """Title of the dedicated tutorials playlist, once its ID is filled in."""
    ids = load_playlist_ids(path)
    data_path = path or PLAYLISTS_PATH
    if not data_path.exists():
        return None
    data = json.loads(data_path.read_text(encoding="utf-8"))
    section = data.get("how_to") if isinstance(data, dict) else None
    if not isinstance(section, dict):
        return None
    for title in section:
        if ids.get(title):
            return title
    return None


def load_settings(path: Path | None = None) -> dict:
    """Read data/settings.json. Keys that start with _ are comments."""
    path = path or SETTINGS_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def gaming_enabled(path: Path | None = None) -> bool:
    """Whether the GAMING theme and other game-news stories are allowed.

    Controlled by `gaming_enabled` in data/settings.json. Missing file or
    missing key means gaming is on (the historical default).
    """
    data = load_settings(path)
    if "gaming_enabled" not in data:
        return True
    return bool(data.get("gaming_enabled"))


def prefer_open_llm(path: Path | None = None) -> bool:
    """When gaming is paused, prefer open-source LLM and practical AI topics."""
    return not gaming_enabled(path)


def active_news_themes(path: Path | None = None) -> list[str]:
    if gaming_enabled(path):
        return list(THEME_ORDER)
    return [t for t in THEME_ORDER if t != "GAMING"]


def prefer_open_llm_topics(topics: list[dict], path: Path | None = None) -> list[dict]:
    """Keep order, but move local-ai / ai-tools topics to the front when boosted."""
    if not prefer_open_llm(path):
        return list(topics)
    pref = [t for t in topics if (t.get("category") or "") in OPEN_LLM_CATEGORIES]
    rest = [t for t in topics if (t.get("category") or "") not in OPEN_LLM_CATEGORIES]
    return pref + rest


def next_mode(rows: list[dict], day: str | None = None, tutorials_left: int = 1) -> str:
    """Return "TUTORIAL" or "NEWS" so each day runs T,T,N,T,T,N,... (~70/30).

    Based on what was actually posted today, so a skipped run never shifts
    the mix for long. Falls back to news when the tutorial backlog is empty.
    """
    if tutorials_left <= 0:
        return "NEWS"
    today = rows_of_kind(posted_today(rows, day or today_ist()), KIND_SHORT)
    tut = sum(1 for r in today if (r.get("topic") or "").strip().upper() == TUTORIAL_TOPIC)
    news = len(today) - tut
    return "NEWS" if tut >= 2 * (news + 1) else "TUTORIAL"


def next_theme(rows: list[dict], day: str | None = None, gaming_on: bool | None = None, scores: dict | None = None) -> str:
    """Round-robin all active news themes.

    Never repeats the last posted topic. Prefers the least-used theme today,
    then the least-used overall so every playlist gets Shorts across days.
    When gaming is paused, GAMING is skipped and that slot is given to AI
    (unless AI was the last theme, to avoid posting it twice in a row).
    """
    if gaming_on is None:
        gaming_on = gaming_enabled()
    day = day or today_ist()
    rows = [r for r in rows if (r.get("topic") or "").strip().upper() in THEME_ORDER]
    last = (rows[-1].get("topic") or "").strip().upper() if rows else ""
    if scores is None:
        try:
            from pipeline.learn import load_scores
            scores = load_scores()
        except Exception:
            scores = {}
    today_counts = Counter(
        (r.get("topic") or "").strip().upper() for r in posted_today(rows, day)
    )
    all_counts = Counter((r.get("topic") or "").strip().upper() for r in rows)

    def pick(themes: list[str]) -> str:
        candidates = [t for t in themes if t != last] or list(themes)
        candidates.sort(
            key=lambda t: (today_counts[t], all_counts[t], -float(scores.get(t) or 0), THEME_ORDER.index(t))
        )
        return candidates[0]

    if gaming_on:
        return pick(THEME_ORDER)
    # Reallocate the paused GAMING slot to open-source / AI news.
    if pick(THEME_ORDER) == "GAMING" and last != "AI":
        return "AI"
    return pick(active_news_themes())


def slugify(text: str, fallback: str = "short") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:60].strip("-") or fallback)


def _norm_hashtag(tag: str) -> str:
    tag = re.sub(r"[^0-9A-Za-z_]", "", str(tag or "").lstrip("#"))
    return f"#{tag}" if tag else ""


def build_hashtags(*groups, limit: int = MAX_HASHTAGS) -> list[str]:
    """Merge hashtag lists: #Shorts first, deduped (case-insensitive), at most `limit`."""
    seen: set[str] = set()
    out: list[str] = ["#Shorts"]
    seen.add("#shorts")
    for group in groups:
        if isinstance(group, str):
            group = group.split()
        for raw in group or []:
            tag = _norm_hashtag(raw)
            if not tag or tag.lower() in seen:
                continue
            seen.add(tag.lower())
            out.append(tag)
    if "#naveendaily" not in seen:
        out.append("#naveendaily")
    return out[:limit]


def tags_length(tags: list[str]) -> int:
    """Length as YouTube counts it: commas between tags, quotes around tags with spaces."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


def fit_tags(tags, limit: int = MAX_TAGS_CHARS) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags or []:
        tag = re.sub(r"[<>,\"]", "", str(raw)).strip().lstrip("#")
        if not tag or tag.lower() in seen or len(tag) > 100:
            continue
        if tags_length(out + [tag]) > limit:
            continue
        seen.add(tag.lower())
        out.append(tag)
    return out


def clamp_description(text: str, limit: int = MAX_DESCRIPTION) -> str:
    """Keep the description under YouTube's limit, preserving the hashtag line at the end."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", (text or ""))
    text = text.replace("<", "‹").replace(">", "›").strip()
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    tail = lines[-1] if lines and lines[-1].startswith("#") else ""
    head = text[: limit - len(tail) - 2].rsplit("\n", 1)[0]
    return (head + ("\n" + tail if tail else "")).strip()
