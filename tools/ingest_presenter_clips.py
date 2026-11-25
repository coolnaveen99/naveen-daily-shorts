#!/usr/bin/env python3
"""Ingest Grok Imagine presenter clips into assets/presenters/clips/."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.presenter_clips import clip_path, ingest_clip  # noqa: E402

ASSET = Path("/cursor/stores/user/grok-bot/agents/37cd38f7-5e86-448f-8568-72f192e50a5c/assets")

SOURCES = [
    ("saree", "green-gold", "talking", "f63429e108ea4649e014e5645ffd1aa2cc4aec426dcd79facefc716d3c4b5015.mp4"),
    ("saree", "green-gold", "pointing", "3b433764bdaef6b0cb6ddc78d42b2413997276a17ae542bf56f309a0098ab99e.mp4"),
    ("saree", "green-gold", "idle", "f3eea18f05842e968a2f1af29a2d76e0cc175cc2e5c51febf97e0ca2b46c839b.mp4"),
    ("saree", "green-gold", "wave", "4f063135c8d5c46759e1eef0f211a8ee1a08347eac08f6c933842276a63225ca.mp4"),
    ("young", "green-hoodie", "talking", "5d0703be4414807fb0182e2a99206476f75114cd821d1f6c7bb016cad9c10d2f.mp4"),
    ("young", "green-hoodie", "pointing", "3b64379ccc543fc2c570e8c51580757dc49517dc3ae22c074305d83f6315e654.mp4"),
    ("young", "green-hoodie", "idle", "7d28dfeec6400e5c28f008c376955effb7df128af6356f004390bcb7aacd57ce.mp4"),
    ("young", "green-hoodie", "wave", "68530d38f8dff0350e4cb5bf3ea2cafb6f187871c2588daa4d7f63e45239a531.mp4"),
]


def main() -> int:
    for pid, oid, kind, fn in SOURCES:
        src = ASSET / fn
        dest = clip_path(pid, oid, kind)
        if not src.is_file():
            print(f"MISSING {pid}/{oid}/{kind} {src}", file=sys.stderr)
            return 1
        info = ingest_clip(src, dest)
        kb = info["bytes"] / 1024
        print(
            f"{pid}/{oid}/{kind}: {info['src_frames']} -> {info['out_frames']} frames "
            f"@ {info['fps']:.2f} fps, {kb:.0f} KB"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
