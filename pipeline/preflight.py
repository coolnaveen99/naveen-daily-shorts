#!/usr/bin/env python3
"""Check YouTube and Gemini credentials without generating or uploading anything."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

from pipeline.common import CHANNEL_ID

TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_URL = "https://www.googleapis.com/youtube/v3/channels?part=id&mine=true"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
REQUIRED = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "GEMINI_API_KEY")


class PreflightError(Exception):
    pass


def redact(text: str, secrets: list[str]) -> str:
    for value in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(value, "[redacted]")
        text = text.replace(urllib.parse.quote_plus(value), "[redacted]")
    text = re.sub(r"(AIza[0-9A-Za-z_-]+|ya29\.[0-9A-Za-z_.-]+|1//[0-9A-Za-z_-]+|GOCSPX-[0-9A-Za-z_-]+)", "[redacted]", text)
    return " ".join(text.split())[:600]


def request_json(url: str, *, data: dict | None = None, headers: dict | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8", "replace"))
            err = payload.get("error", "")
            if isinstance(err, dict):
                detail = ": ".join(str(err[k]) for k in ("status", "message") if err.get(k))
            else:
                detail = ": ".join(str(v) for v in (err, payload.get("error_description")) if v)
        except (ValueError, AttributeError, OSError):
            pass
        raise PreflightError(f"HTTP {exc.code}" + (f" {detail}" if detail else "")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PreflightError(f"network error: {getattr(exc, 'reason', exc)}") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PreflightError("API returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise PreflightError("API returned an unexpected response")
    return payload


def main() -> int:
    env = {name: os.environ.get(name, "") for name in REQUIRED}
    secrets = list(env.values())
    failed = False

    def report(label: str, ok: bool, detail: str) -> None:
        nonlocal failed
        failed = failed or not ok
        status = "OK" if ok else "FAIL"
        message = redact(f"{label}: {status} - {detail}", secrets)
        if ok:
            print(message, flush=True)
        else:
            stop_file = os.environ.get("CHAIN_STOP_FILE")
            transient = detail.startswith("network error:") or re.match(r"HTTP (429|5[0-9][0-9])\b", detail)
            if stop_file and not transient:
                try:
                    Path(stop_file).write_text(label + " credential check failed" + chr(10), encoding="utf-8")
                except OSError:
                    pass
            # Keep remote error text from being interpreted as a workflow command.
            print(f"::error::{message.replace('%', '%25')}", flush=True)

    missing_yt = [n for n in REQUIRED[:3] if not env[n].strip()]
    try:
        if missing_yt:
            raise PreflightError("missing secret(s): " + ", ".join(missing_yt))
        token = request_json(TOKEN_URL, data={
            "client_id": env["YT_CLIENT_ID"],
            "client_secret": env["YT_CLIENT_SECRET"],
            "refresh_token": env["YT_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        })
        access = token.get("access_token")
        if not isinstance(access, str) or not access:
            raise PreflightError("OAuth response did not contain an access token")
        secrets.append(access)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::add-mask::{access}", flush=True)
        channels = request_json(YOUTUBE_URL, headers={"Authorization": f"Bearer {access}"})
        ids = [item.get("id") for item in channels.get("items", []) if isinstance(item, dict)]
        if not ids:
            raise PreflightError("authenticated account has no accessible YouTube channel")
        if CHANNEL_ID not in ids:
            raise PreflightError("authenticated account does not match the Naveen Daily YouTube channel")
        report("YouTube", True, "refresh token and channel access verified")
    except (PreflightError, ValueError, TypeError) as exc:
        report("YouTube", False, f"{exc}. Check YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN; renew the YouTube token if it expired (docs/youtube-token-renewal.md)")

    try:
        if not env["GEMINI_API_KEY"].strip():
            raise PreflightError("missing secret: GEMINI_API_KEY")
        request_json(GEMINI_URL, headers={"x-goog-api-key": env["GEMINI_API_KEY"]})
        report("Gemini", True, "models list access verified")
    except (PreflightError, ValueError, TypeError) as exc:
        report("Gemini", False, f"{exc}. Check or replace GEMINI_API_KEY")

    if failed:
        print("::error::API key preflight failed; stopping before any video generation or upload.", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
