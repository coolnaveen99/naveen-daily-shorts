#!/usr/bin/env python3
"""Run this once on your own computer to get a YouTube refresh token.

Usage:
  python tools/get_refresh_token.py /path/to/client_secret.json

A browser window opens. Sign in with the Google account that owns the
Naveen Daily channel, approve access, then copy the refresh token it prints
into the GitHub secret YT_REFRESH_TOKEN.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a YouTube OAuth refresh token.")
    parser.add_argument(
        "client_secret",
        type=Path,
        help="The Desktop OAuth client JSON downloaded from Google Cloud Console",
    )
    args = parser.parse_args(argv)
    path = args.client_secret
    if not path.exists():
        raise SystemExit(f"File not found: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    if "installed" not in data and "web" not in data:
        raise SystemExit(
            "That JSON is not an OAuth client secret. In Google Cloud Console, "
            "create an OAuth client of type 'Desktop app' and download that file."
        )

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise SystemExit("Missing packages. Run: pip install google-auth-oauthlib google-auth")

    flow = InstalledAppFlow.from_client_secrets_file(str(path), SCOPES)
    creds = flow.run_local_server(
        port=0,
        prompt="consent",
        authorization_prompt_message="Your browser will open. Sign in as the Naveen Daily channel owner and click Allow.\n",
    )
    if not creds.refresh_token:
        raise SystemExit(
            "No refresh token was returned. Delete the app's access in "
            "https://myaccount.google.com/permissions and run this again, "
            "making sure you click Allow."
        )

    print()
    print("Save these as GitHub Actions secrets (Settings → Secrets and variables → Actions):")
    print()
    print(f"  YT_CLIENT_ID      = {creds.client_id}")
    print(f"  YT_CLIENT_SECRET  = {creds.client_secret}")
    print(f"  YT_REFRESH_TOKEN  = {creds.refresh_token}")
    print()
    print("Keep this token private. Anyone with it can upload to your channel.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
