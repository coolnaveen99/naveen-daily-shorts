#!/usr/bin/env python3
"""Upload a rendered Short with the YouTube Data API v3 and add it to a playlist."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from pipeline.common import append_posted, load_playlist_ids, today_ist

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
CATEGORY_SCIENCE_TECH = "28"
PRIVACY_STATUS = "public"  # unaudited API projects are forced to private by YouTube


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
    creds.refresh(Request())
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


def upload_short(youtube, mp4: Path, script: dict) -> dict:
    title = (script.get("title") or "")[:100]
    description = script.get("description") or ""
    tags = script.get("tags") or []
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": CATEGORY_SCIENCE_TECH,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en-IN",
        },
        "status": {
            "privacyStatus": PRIVACY_STATUS,
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(mp4), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"  upload {int(status.progress() * 100)}%", flush=True)
    video_id = response["id"]
    privacy = ((response.get("status") or {}).get("privacyStatus")) or PRIVACY_STATUS
    url = f"https://youtube.com/shorts/{video_id}"
    print(f"Uploaded {video_id} ({privacy}): {url}", flush=True)

    playlist = script.get("playlist") or ""
    if playlist:
        playlist_id = resolve_playlist_id(youtube, playlist)
        if playlist_id:
            try:
                add_to_playlist(youtube, playlist_id, video_id)
                print(f"Added to playlist {playlist} ({playlist_id})", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"WARNING: could not add to playlist {playlist}: {exc}", file=sys.stderr)
        else:
            print(f"WARNING: playlist not found on the channel: {playlist}", file=sys.stderr)

    record = {
        "date": today_ist(),
        "headline": script.get("headline") or title,
        "source_url": script.get("source_url") or (script.get("source_urls") or [""])[0],
        "video_url": url,
        "music_track": "none",
        "topic": script.get("topic") or "",
        "video_id": video_id,
        "privacy": privacy,
        "playlist": playlist,
    }
    append_posted(record)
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
    youtube = youtube_client()
    record = upload_short(youtube, args.mp4, script)
    print(json.dumps({k: record[k] for k in ("video_id", "video_url", "privacy", "playlist", "date")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
