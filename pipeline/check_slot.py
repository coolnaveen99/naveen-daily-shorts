#!/usr/bin/env python3
"""Stdlib-only gate: should this Actions run install tools and render?

Used as the first Python step in .github/workflows/shorts.yml so no-op
slots (quiet hours, 25-minute gap, daily cap, YouTube block) skip ffmpeg
and pip. Imports only pipeline.common (standard library).
"""

from __future__ import annotations

import argparse
import os
import sys

from pipeline.common import now_ist_iso, should_spend_slot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check whether a pipeline slot should render.")
    parser.add_argument("--theme", default="")
    parser.add_argument("--mode", default="auto")
    parser.add_argument("--tutorial", default="")
    parser.add_argument("--long-topic", default="")
    parser.add_argument("--script", default="")
    parser.add_argument("--skip-upload", action="store_true")
    args = parser.parse_args(argv)

    run, reason = should_spend_slot(
        mode=args.mode,
        theme=args.theme,
        tutorial=args.tutorial,
        script=args.script or None,
        long_topic=args.long_topic,
        skip_upload=args.skip_upload,
    )
    print(
        f"Slot check at {now_ist_iso()}: {'RUN' if run else 'SKIP'} ({reason})",
        flush=True,
    )
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"run={'true' if run else 'false'}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: slot check failed ({exc}); caller should continue with a full run", file=sys.stderr)
        raise SystemExit(1)
