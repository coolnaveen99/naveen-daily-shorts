"""Upload the 3D spoken test. Unlisted. Not written to posted.csv."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.upload import upload_short, youtube_client  # noqa: E402

VIDEO = Path(__file__).resolve().parent / "sample-3d.mp4"


def main() -> None:
    if not VIDEO.is_file():
        raise SystemExit(f"Missing {VIDEO}")
    stamp = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %H:%M")
    title = f"TEST lip sync delete me | Naveen Daily | {stamp}"
    record = upload_short(
        youtube_client(),
        VIDEO,
        {
            "title": title,
            "description": (
                "Test only. Unlisted so it can be deleted after review. "
                "3D classroom, lip-synced: Hello! Watch my mouth. "
                "Can you hear my voice? Delete this after you watch it."
            ),
            "tags": ["Naveen Daily"],
            "kind": "short",
            "privacy": "unlisted",
            "no_log": True,
            "topic": "pipeline-test",
            "headline": title,
        },
    )
    print(f"REVIEW {record['video_url']}")


if __name__ == "__main__":
    main()
