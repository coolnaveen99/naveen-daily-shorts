#!/usr/bin/env python3
"""One upload end to end: a long 16:9 tutorial or a Short (tutorial/news).

Used by GitHub Actions. Never uploads when --skip-upload is set.
Schedule: up to 5 long tutorials first each IST day (eligible runs after
00:01 IST), then up to 10 Shorts, for a total cap of 15. Both share the
25-minute gap and the uploadLimitExceeded/quotaExceeded block in
data/state.json.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from pipeline.common import (
    DAILY_CAP,
    KIND_LONG,
    KIND_SHORT,
    OUT_DIR,
    ROOT,
    WORK_DIR,
    can_publish,
    hold_shorts_for_longs,
    long_due,
    next_mode,
    now_ist_iso,
    read_posted,
)

from pipeline.pick_story import SkipStory, pick_story
from pipeline.tutorials import SkipTutorial, mark_used, pick_tutorial, tutorials_left


def _ensure_and_write_presenter(script: dict, script_path: Path, *, kind: str | None = None) -> dict:
    from pipeline.common import load_state
    from pipeline.presenters import assign_presenter
    if not (script.get("presenter") or {}).get("path"):
        script = assign_presenter(script, load_state(), kind=kind)
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return script


def _persist_presenter(script: dict) -> None:
    from pipeline.common import load_state, save_state
    from pipeline.presenters import record_presenter
    state = record_presenter(script, load_state())
    if state.get("last_presenter"):
        save_state({"last_presenter": state["last_presenter"], "last_outfit": state["last_outfit"]})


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


def upload_short(mp4: Path, script_path: Path) -> dict:
    from pipeline.upload import upload_short as do_upload, youtube_client

    script = json.loads(script_path.read_text(encoding="utf-8"))
    record = do_upload(youtube_client(), mp4, script)
    print("UPLOAD_OK", record.get("video_url"), flush=True)
    return record


def render_long(script_path: Path, slug: str) -> dict:
    cmd = [
        sys.executable, str(ROOT / "make_long.py"), str(script_path),
        "--out-dir", str(OUT_DIR), "--work-dir", str(WORK_DIR), "--output-name", slug,
    ]
    print("Rendering long video:", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        raise SystemExit(f"make_long.py failed with exit {proc.returncode}")
    info_path = OUT_DIR / f"{slug}.json"
    if not info_path.exists():
        raise SystemExit(f"Renderer did not produce {info_path}")
    return json.loads(info_path.read_text(encoding="utf-8"))


def run_long(args, rows: list[dict]) -> int | None:
    """Make and upload the daily long tutorial. Returns None when nothing could be
    made (so auto mode can fall back to a Short), else the exit code."""
    from pipeline.long_video import SkipLong, build_long_description, defer_long_topic, mark_long_used, pick_long

    fallback_ok = not args.long_topic and not args.script and getattr(args, "mode", "auto") == "auto"
    script = {}
    # Nothing in this block uploads; upload failures must never create a second video.
    try:
        if args.script:
            script_path = args.script
            script = json.loads(script_path.read_text(encoding="utf-8"))
        else:
            try:
                script = pick_long(topic_id=args.long_topic, rows=rows)
            except SkipLong as exc:
                print(f"No long video this run ({exc})", flush=True)
                return None
            script_path = WORK_DIR / f"{script['slug']}.json"
        print(f"Picked LONG: {script['title']}", flush=True)
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        script_path = WORK_DIR / f"{script['slug']}.json" if not args.script else script_path
        script_path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        script = _ensure_and_write_presenter(script, script_path, kind="long")
        info = render_long(script_path, script["slug"])
        print(f"Rendered {info['mp4']} ({info['duration'] / 60:.1f} min, {info['size_mb']} MB)", flush=True)
        _persist_presenter(script)
        script["description"] = build_long_description(script, info["scenes"], script.get("images"))
        script["thumbnail_path"] = info.get("thumbnail")
        script_path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (Exception, SystemExit) as exc:
        if not fallback_ok or (isinstance(exc, SystemExit) and exc.code in (0, None, 130, 143)):
            raise
        print(f"No long video this run (preparation failed: {exc})", flush=True)
        if isinstance(script, dict) and script.get("long_topic_id"):
            defer_long_topic(script["long_topic_id"], f"preparation failed: {exc}")
        return None
    if args.skip_upload:
        print("Skipping upload (--skip-upload)")
        return 0
    from pipeline.upload import UploadTemporarilyBlocked

    try:
        record = upload_short(Path(info["mp4"]), script_path)
    except UploadTemporarilyBlocked as exc:
        print(f"SKIP: {exc}")
        return 0
    if script.get("long_topic_id"):
        left = mark_long_used(script["long_topic_id"], record.get("video_url"))
        print(f"Marked long topic {script['long_topic_id']} used; {left} left", flush=True)
    return 0


def choose_script(mode: str, theme: str | None, tutorial_id: str | None) -> dict:
    """Pick a tutorial or a news story. Auto mode runs ~70% tutorials (T,T,N,...)."""
    if theme and mode == "auto":
        mode = "news"
    if tutorial_id:
        mode = "tutorial"
    if mode == "auto":
        rows = read_posted()
        mode = next_mode(rows, tutorials_left=tutorials_left(rows=rows)).lower()
        print(f"Auto mix picked: {mode.upper()}", flush=True)
    if mode == "tutorial":
        try:
            return pick_tutorial(topic_id=tutorial_id)
        except SkipTutorial as exc:
            if tutorial_id:
                raise SkipStory(str(exc)) from exc
            print(f"No tutorial this run ({exc}); falling back to news", flush=True)
    return pick_story(theme=theme)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Naveen Daily Shorts pipeline once.")
    parser.add_argument("--theme", default=None, help="Force a theme key (see themes.json)")
    parser.add_argument("--skip-upload", action="store_true", help="Render only; do not call YouTube")
    parser.add_argument("--script", type=Path, default=None, help="Use an existing script JSON instead of Gemini")
    parser.add_argument("--mode", choices=["auto", "tutorial", "news", "long"], default="auto",
                        help="auto = 5 long tutorials first after 00:01 IST, then 10 Shorts (~70%% tutorials / 30%% news)")
    parser.add_argument("--long-topic", default=None, help="Force a long topic id from data/long_topics.json")
    parser.add_argument("--tutorial", default=None, help="Force a tutorial id from data/tutorials.json")
    args = parser.parse_args(argv)

    print(f"Naveen Daily Shorts run at {now_ist_iso()}", flush=True)
    from pipeline.common import publishing_started
    if not publishing_started():
        print("SKIP: publishing starts January 1, 2027 at 00:01 IST", flush=True)
        return 0
    rows = read_posted()
    if (
        args.mode == "auto"
        and not args.theme
        and not args.tutorial
        and not args.script
        and not args.long_topic
        and hold_shorts_for_longs(rows)
        and not long_due(rows)
    ):
        print(
            "Waiting for 00:01 IST long-video slot; Shorts wait until today's long videos are done",
            flush=True,
        )
        return 0
    script_is_long = False
    if args.script:
        try:
            script_is_long = json.loads(args.script.read_text(encoding="utf-8")).get("kind") == KIND_LONG
        except (OSError, ValueError):
            script_is_long = False
    want_long = args.mode == "long" or args.long_topic or script_is_long or (
        args.mode == "auto" and not args.theme and not args.tutorial and not args.script and long_due(rows)
    )
    if want_long:
        ok, reason, info = can_publish(rows=rows, skip_upload=args.skip_upload, kind=KIND_LONG)
        print(f"Today ({info['day']} IST): {info['count']}/{info['cap']} long videos logged", flush=True)
        if ok:
            result = run_long(args, rows)
            if result is not None:
                return result
        else:
            print(f"SKIP long: {reason}", flush=True)
        if args.mode == "long" or args.long_topic or script_is_long:
            return 0
        rows = read_posted()
        # Longs come first. If this run could not make one, make a Short now;
        # the next run tries long topics again while today's long cap remains.
        if args.mode == "auto" and not args.theme and not args.tutorial and not args.script and long_due(rows):
            if not ok:
                # Preserve all upload blocks and the shared gap.
                print(f"SKIP: {reason}", flush=True)
                return 0
            print("Long due and none made this run; falling back to a Short in this run", flush=True)

    ok, reason, info = can_publish(rows=rows, skip_upload=args.skip_upload, kind=KIND_SHORT)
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
            script = choose_script(args.mode, args.theme, args.tutorial)
        except SkipStory as exc:
            print(f"SKIP: {exc}")
            return 0
        script_path = WORK_DIR / f"{script['slug']}.json"
        script_path.write_text(json.dumps(script, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Picked {script['topic']}: {script['title']}", flush=True)
        print(f"Source: {script['source_url']}", flush=True)
        print(f"Playlist: {script.get('playlist')}", flush=True)

    slug = script.get("slug") or script_path.stem
    kind = "tutorial" if (script.get("mode") == "tutorial" or script.get("tutorial_id")) else "news"
    script = _ensure_and_write_presenter(script, script_path, kind=kind)
    mp4 = render_short(script_path, slug)
    print(f"Rendered {mp4}", flush=True)
    _persist_presenter(script)

    if args.skip_upload:
        print("Skipping upload (--skip-upload)")
        return 0

    from pipeline.upload import UploadTemporarilyBlocked

    try:
        record = upload_short(mp4, script_path)
    except UploadTemporarilyBlocked as exc:
        print(f"SKIP: {exc}")
        return 0
    if script.get("tutorial_id"):
        left = mark_used(script["tutorial_id"], record.get("video_url"))
        print(f"Marked tutorial {script['tutorial_id']} used; {left} left in backlog", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit as exc:
        if exc.code not in (0, None):
            from pipeline.chain import record_exception
            record_exception(exc)
        raise
    except Exception as exc:  # noqa: BLE001
        from pipeline.chain import record_exception
        record_exception(exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
