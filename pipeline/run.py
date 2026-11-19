#!/usr/bin/env python3
"""One Short end to end: pick a story, render it, upload it.

Used by GitHub Actions. Never uploads when --skip-upload is set.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from pipeline.common import (
    DAILY_CAP,
    OUT_DIR,
    ROOT,
    WORK_DIR,
    can_publish,
    now_ist_iso,
)
from pipeline.pick_story import SkipStory, pick_story


def render_short(script_path: Path, slug: str) -> Path:
    cmd = [
        sys.executable,
        str(ROOT / "make_short.py"),
        str(script_path),
        "--out-dir", str(OUT_DIR),
        "--work-dir", str(WORK_DIR),
        "--output-name", slug,
    ]
    print("Rendering:", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        raise SystemExit(f"make_short.py failed with exit {proc.returncode}")
    mp4 = OUT_DIR / f"{slug}.mp4"
    if not mp4.exists():
        raise SystemExit(f"Renderer did not produce {mp4}")
    return mp4


def upload_short(mp4: Path, script_path: Path) -> None:
    from pipeline.upload import upload_short as do_upload, youtube_client

    script = json.loads(script_path.read_text(encoding="utf-8"))
    record = do_upload(youtube_client(), mp4, script)
    print("UPLOAD_OK", record.get("video_url"), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Naveen Daily Shorts pipeline once.")
    parser.add_argument("--theme", default=None, help="Force a theme key (see themes.json)")
    parser.add_argument("--skip-upload", action="store_true", help="Render only; do not call YouTube")
    parser.add_argument("--script", type=Path, default=None, help="Use an existing script JSON instead of Gemini")
    args = parser.parse_args(argv)

    print(f"Naveen Daily Shorts run at {now_ist_iso()}", flush=True)
    ok, reason, info = can_publish(skip_upload=args.skip_upload)
    print(
        f"Today ({info['day']} IST): {info['count']}/{DAILY_CAP} Shorts already logged",
        flush=True,
    )
    if not ok:
        print(f"SKIP: {reason}")
        return 0
    if args.skip_upload:
        print("Upload checks skipped (--skip-upload); will render only", flush=True)

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.script:
        script_path = args.script
        script = json.loads(script_path.read_text(encoding="utf-8"))
        print(f"Using existing script {script_path}", flush=True)
    else:
        try:
            script = pick_story(theme=args.theme)
        except SkipStory as exc:
            print(f"SKIP: {exc}")
            return 0
        script_path = WORK_DIR / f"{script['slug']}.json"
        script_path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Picked {script['topic']}: {script['title']}", flush=True)
        print(f"Source: {script['source_url']}", flush=True)

    slug = script.get("slug") or script_path.stem
    mp4 = render_short(script_path, slug)
    print(f"Rendered {mp4}", flush=True)

    if args.skip_upload:
        print("Skipping upload (--skip-upload)")
        return 0

    from pipeline.upload import UploadTemporarilyBlocked

    try:
        upload_short(mp4, script_path)
    except UploadTemporarilyBlocked as exc:
        print(f"SKIP: {exc}")
        return 0
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
