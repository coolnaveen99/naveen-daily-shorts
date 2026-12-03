#!/usr/bin/env python3
"""Upload a rendered Short with the YouTube Data API v3 and add it to a playlist."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from pipeline.common import (
    CHANNEL_ID,
    KIND_LONG,
    KIND_SHORT,
    STATE_PATH,
    append_posted,
    clamp_description,
    fit_tags,
    format_utc_ist,
    load_playlist_ids,
    read_posted,
    record_last_post,
    set_upload_blocked,
    today_ist,
)
from pipeline.growth import (
    COMMENT_SCOPE_HINT,
    build_engagement_comment,
    needs_force_ssl_scope,
)
from pipeline.qc import MediaQcError, assert_media_ok

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
CATEGORY_SCIENCE_TECH = "28"
PRIVACY_STATUS = "public"  # unaudited API projects are forced to private by YouTube
TOKEN_EXPIRED_MSG = "YouTube refresh token expired - re-run tools/get_refresh_token.py"
BLOCKED_REASONS = {"uploadLimitExceeded", "quotaExceeded", "dailyLimitExceeded"}
RETRIABLE_STATUS_CODES = {500, 502, 503, 504}
MAX_UPLOAD_RETRIES = 8


class UploadTemporarilyBlocked(Exception):
    """Channel daily upload cap or API quota is exhausted; try later."""

    def __init__(self, reason: str, until: datetime):
        self.reason = reason
        self.until = until
        super().__init__(
            f"YouTube {reason}; uploads blocked until {format_utc_ist(until)}"
        )


class TokenExpiredError(SystemExit):
    """Refresh token is expired or revoked; fail loudly."""

    def __init__(self, message: str = TOKEN_EXPIRED_MSG):
        super().__init__(message)


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def http_error_reasons(exc: BaseException) -> list[str]:
    reasons: list[str] = []
    details = getattr(exc, "error_details", None) or []
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict) and item.get("reason"):
                reasons.append(str(item["reason"]))
    content = _as_text(getattr(exc, "content", "") or "")
    if content:
        try:
            data = json.loads(content)
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                for item in err.get("errors") or []:
                    if isinstance(item, dict) and item.get("reason"):
                        reasons.append(str(item["reason"]))
                status = err.get("status")
                if status:
                    reasons.append(str(status))
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    blob = f"{content} {exc}".lower()
    for token in (*BLOCKED_REASONS, "invalid_grant"):
        if token.lower() in blob:
            reasons.append(token)
    seen: set[str] = set()
    unique: list[str] = []
    for reason in reasons:
        key = reason.strip()
        if key and key not in seen:
            seen.add(key)
            unique.append(key)
    return unique


def is_invalid_grant(exc: BaseException) -> bool:
    text = str(exc).lower()
    if "invalid_grant" in text:
        return True
    if "token has been expired" in text or "token has been revoked" in text:
        return True
    return any(r.lower() == "invalid_grant" for r in http_error_reasons(exc))


def blocked_reason(exc: BaseException) -> str | None:
    reasons = http_error_reasons(exc)
    lowered = {r.lower(): r for r in reasons}
    for name in BLOCKED_REASONS:
        if name.lower() in lowered:
            return name
    text = _as_text(getattr(exc, "content", "") or "") + " " + str(exc)
    low = text.lower()
    if "upload limit" in low or "uploadlimitexceeded" in low:
        return "uploadLimitExceeded"
    if "quota exceeded" in low or "quotaexceeded" in low:
        return "quotaExceeded"
    return None


def raise_for_youtube_error(exc: BaseException, state_path: Path = STATE_PATH) -> None:
    """Re-raise token errors loudly, or turn cap/quota errors into a soft block."""
    if is_invalid_grant(exc):
        raise TokenExpiredError() from exc
    reason = blocked_reason(exc)
    if reason:
        until = set_upload_blocked(reason, path=state_path)
        print(
            f"SKIP: YouTube {reason}. Later runs will skip until {format_utc_ist(until)}.",
            flush=True,
        )
        raise UploadTemporarilyBlocked(reason, until) from exc
    raise exc


def youtube_credentials() -> Credentials:
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get("YT_REFRESH_TOKEN")
    missing = [n for n, v in (
        ("YT_CLIENT_ID", client_id),
        ("YT_CLIENT_SECRET", client_secret),
        ("YT_REFRESH_TOKEN", refresh_token),
    ) if not v]
    if missing:
        raise SystemExit("Missing YouTube secrets: " + ", ".join(missing))
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        if is_invalid_grant(exc):
            raise TokenExpiredError() from exc
        raise
    return creds


def youtube_client():
    return build("youtube", "v3", credentials=youtube_credentials(), cache_discovery=False)


def resolve_playlist_id(youtube, name: str) -> str | None:
    """Prefer the stored ID in data/playlists.json, then look up by title."""
    stored = load_playlist_ids().get((name or "").strip())
    if stored:
        return stored
    return find_playlist_id(youtube, name)


def find_playlist_id(youtube, name: str) -> str | None:
    name = (name or "").strip().lower()
    if not name:
        return None
    token = None
    while True:
        resp = youtube.playlists().list(
            part="snippet",
            mine=True,
            maxResults=50,
            pageToken=token,
        ).execute()
        for item in resp.get("items") or []:
            title = (item.get("snippet") or {}).get("title") or ""
            if title.strip().lower() == name:
                return item["id"]
        token = resp.get("nextPageToken")
        if not token:
            return None


def add_to_playlist(youtube, playlist_id: str, video_id: str) -> None:
    youtube.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        },
    ).execute()


def _resumable_upload(request, state_path: Path = STATE_PATH) -> dict:
    """Resume-safe upload with backoff on 5xx/network errors.

    Pattern from YouTube's official python/upload_video.py sample: retry
    next_chunk() on 500/502/503/504 and socket errors. Do not retry
    uploadLimitExceeded or quotaExceeded — those need a long wait.
    """
    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"  upload {int(status.progress() * 100)}%", flush=True)
            retries = 0
        except HttpError as exc:
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            if status_code in RETRIABLE_STATUS_CODES and retries < MAX_UPLOAD_RETRIES:
                retries += 1
                delay = min(2 ** retries, 60) + random.random()
                print(
                    f"Transient upload error HTTP {status_code}; "
                    f"retry {retries}/{MAX_UPLOAD_RETRIES} in {delay:.1f}s",
                    flush=True,
                )
                time.sleep(delay)
                continue
            raise_for_youtube_error(exc, state_path=state_path)
        except (OSError, ConnectionError, TimeoutError) as exc:
            if retries < MAX_UPLOAD_RETRIES:
                retries += 1
                delay = min(2 ** retries, 60) + random.random()
                print(
                    f"Transient network error ({exc}); "
                    f"retry {retries}/{MAX_UPLOAD_RETRIES} in {delay:.1f}s",
                    flush=True,
                )
                time.sleep(delay)
                continue
            raise
    if not isinstance(response, dict) or "id" not in response:
        raise RuntimeError(f"Upload failed with an unexpected response: {response}")
    return response



def post_engagement_comment(youtube, video_id: str, script: dict) -> str | None:
    """Post a top-level question + playlist link. Soft-skips if the token lacks force-ssl."""
    text = (script.get("comment") or "").strip() or build_engagement_comment(script)
    if not text or not video_id:
        return None
    try:
        youtube.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "channelId": CHANNEL_ID,
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": text}},
                }
            },
        ).execute()
        print("Posted a top-level comment (pin it manually in YouTube Studio).", flush=True)
        return text
    except Exception as exc:  # noqa: BLE001
        if needs_force_ssl_scope(exc):
            print(f"SKIP comment: {COMMENT_SCOPE_HINT}", flush=True)
        else:
            print(f"WARNING: could not post comment: {exc}", file=sys.stderr)
        return None


def _norm_title(title: str) -> str:
    return " ".join((title or "").lower().split())


def _parse_rfc3339(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def find_recent_same_title(youtube, title: str, hours: float = 36) -> str | None:
    """Return a video id when this exact title is already on the channel.

    Uses channels.list + playlistItems.list (1 unit each), not search.list
    (100 units). Any API failure skips the guard and allows the upload.
    """
    try:
        ch = youtube.channels().list(part="contentDetails", mine=True).execute()
        items = ch.get("items") or []
        if not items:
            return None
        uploads = ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
        if not uploads:
            return None
        resp = youtube.playlistItems().list(part="snippet", playlistId=uploads, maxResults=25).execute()
        want = _norm_title(title)[:100]
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        for item in resp.get("items") or []:
            sn = item.get("snippet") or {}
            published = _parse_rfc3339(sn.get("publishedAt") or "")
            if published is not None and published < cutoff:
                continue
            if _norm_title(sn.get("title") or "")[:100] != want:
                continue
            vid = ((sn.get("resourceId") or {}).get("videoId")) or ""
            if vid:
                return vid
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: duplicate check skipped: {type(exc).__name__}", flush=True)
    return None


def status_body(script: dict) -> dict:
    """Photoreal presenters speak lines they never said, so the synthetic flag is on.

    GoGo Smart Kids stays false: those characters are stylized and fictional.
    """
    return {
        "privacyStatus": script.get("privacy") or PRIVACY_STATUS,
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": True,
    }


def set_custom_thumbnail(youtube, video_id: str, path: Path) -> bool:
    """thumbnails.set works with the youtube/youtube.upload scopes on a phone-verified
    channel. A still-processing video is retried. Any other failure is a soft skip."""
    if not path or not path.exists():
        return False
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    for attempt in range(4):
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(path), mimetype=mime),
            ).execute()
            print(f"Custom thumbnail set ({path.name})", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            retry = attempt < 3 and any(word in text for word in ("processing", "not found", "failedprecondition"))
            if not retry:
                print(f"SKIP thumbnail: {exc}", flush=True)
                return False
            time.sleep(5)
    return False


def upload_short(youtube, mp4: Path, script: dict, state_path: Path = STATE_PATH) -> dict:
    title = re.sub(r"\s*#shorts\b", "", (script.get("title") or ""), flags=re.I)
    title = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", title).replace("<", "").replace(">", "")
    title = re.sub(r"\s+", " ", title).strip(" |-")[:100]
    description = clamp_description(script.get("description") or "")
    tags = fit_tags(script.get("tags") or [])
    try:
        assert_media_ok(mp4)
    except MediaQcError as exc:
        raise SystemExit(f"Refusing to upload: {exc}") from exc
    dup = find_recent_same_title(youtube, title)
    if dup:
        kind = KIND_LONG if script.get("kind") == KIND_LONG else KIND_SHORT
        url = f"https://www.youtube.com/watch?v={dup}" if kind == KIND_LONG else f"https://youtube.com/shorts/{dup}"
        print(f"SKIP upload: this title is already on the channel ({dup})", flush=True)
        if script.get("no_log"):
            print("Test upload: not written to posted.csv", flush=True)
            return {
                "date": today_ist(),
                "headline": script.get("headline") or title,
                "video_url": url,
                "video_id": dup,
                "privacy": script.get("privacy") or "public",
                "kind": kind,
            }
        if not any((r.get("video_id") == dup) for r in read_posted()):
            posted_at = datetime.now(timezone.utc)
            record = {
                "date": today_ist(),
                "headline": script.get("headline") or title,
                "source_url": script.get("source_url") or (script.get("source_urls") or [""])[0],
                "video_url": url,
                "music_track": "none",
                "topic": script.get("topic") or "",
                "posted_at": posted_at.isoformat(),
                "kind": kind,
                "video_id": dup,
                "privacy": "public",
                "playlist": script.get("playlist") or "",
            }
            append_posted(record)
            record_last_post(posted_at, path=state_path)
            print(f"Logged existing upload to data/posted.csv ({record['date']})", flush=True)
            return record
        return {
            "date": today_ist(),
            "headline": script.get("headline") or title,
            "video_url": url,
            "video_id": dup,
            "privacy": "public",
            "playlist": script.get("playlist") or "",
            "kind": kind,
        }
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": CATEGORY_SCIENCE_TECH,
            "defaultLanguage": "en",
            "defaultAudioLanguage": script.get("defaultAudioLanguage") or "en-IN",
        },
        "status": status_body(script),
    }
    media = MediaFileUpload(str(mp4), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    try:
        response = _resumable_upload(request, state_path=state_path)
    except RefreshError as exc:
        raise_for_youtube_error(exc, state_path=state_path)
        raise  # pragma: no cover
    video_id = response["id"]
    privacy = ((response.get("status") or {}).get("privacyStatus")) or PRIVACY_STATUS
    kind = KIND_LONG if script.get("kind") == KIND_LONG else KIND_SHORT
    if kind == KIND_LONG:
        url = f"https://www.youtube.com/watch?v={video_id}"
    else:
        url = f"https://youtube.com/shorts/{video_id}"
    print(f"Uploaded {video_id} ({privacy}): {url}", flush=True)
    if script.get("no_log"):
        print("Test upload: not written to posted.csv", flush=True)
        return {
            "date": today_ist(),
            "headline": script.get("headline") or title,
            "video_url": url,
            "video_id": video_id,
            "privacy": privacy,
            "kind": kind,
        }

    playlist = script.get("playlist") or ""
    for name in [playlist] + list(script.get("extra_playlists") or []):
        if not name:
            continue
        playlist_id = resolve_playlist_id(youtube, name)
        if playlist_id:
            try:
                add_to_playlist(youtube, playlist_id, video_id)
                print(f"Added to playlist {name} ({playlist_id})", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: could not add to playlist {name}: {exc}", file=sys.stderr)
        else:
            print(f"WARNING: playlist not found on the channel: {name}", file=sys.stderr)

    if script.get("thumbnail_path"):
        set_custom_thumbnail(youtube, video_id, Path(script["thumbnail_path"]))

    post_engagement_comment(youtube, video_id, script)

    posted_at = datetime.now(timezone.utc)
    record = {
        "date": today_ist(),
        "headline": script.get("headline") or title,
        "source_url": script.get("source_url") or (script.get("source_urls") or [""])[0],
        "video_url": url,
        "music_track": "none",
        "topic": script.get("topic") or "",
        "posted_at": posted_at.isoformat(),
        "kind": kind,
        "video_id": video_id,
        "privacy": privacy,
        "playlist": playlist,
    }
    append_posted(record)
    record_last_post(posted_at, path=state_path)
    try:
        from pipeline.common import read_posted
        from pipeline.learn import refresh
        refresh(youtube, read_posted())
    except Exception as exc:  # noqa: BLE001
        print(f"WARNING: view scores not updated: {exc}", file=sys.stderr)
    print(f"Logged to data/posted.csv ({record['date']})", flush=True)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upload a Naveen Daily Short to YouTube.")
    parser.add_argument("mp4", type=Path)
    parser.add_argument("script_json", type=Path)
    args = parser.parse_args(argv)
    if not args.mp4.exists():
        raise SystemExit(f"MP4 not found: {args.mp4}")
    script = json.loads(args.script_json.read_text(encoding="utf-8"))
    try:
        youtube = youtube_client()
        record = upload_short(youtube, args.mp4, script)
    except UploadTemporarilyBlocked as exc:
        print(f"SKIP: {exc}", flush=True)
        return 0
    print(json.dumps({k: record[k] for k in ("video_id", "video_url", "privacy", "playlist", "date")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
