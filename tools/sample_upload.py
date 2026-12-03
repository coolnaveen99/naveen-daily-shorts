"""Upload one unlisted Naveen Daily Short so the owner can review it and delete it.

Does not write data/posted.csv and does not move the post timer.
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.upload import upload_short, youtube_client  # noqa: E402


def _card(path: Path, title: str) -> None:
    image = Image.new("RGB", (1080, 1920), (11, 29, 54))
    draw = ImageDraw.Draw(image)
    font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    font = ImageFont.truetype(str(font_path), 72) if font_path.exists() else ImageFont.load_default()
    small = ImageFont.truetype(str(font_path), 42) if font_path.exists() else font
    draw.text((80, 760), "TEST", fill=(255, 196, 0), font=font)
    draw.text((80, 880), "Naveen Daily", fill=(255, 255, 255), font=font)
    draw.text((80, 1040), title, fill=(180, 210, 255), font=small)
    draw.text((80, 1160), "Unlisted. Delete after review.", fill=(200, 200, 200), font=small)
    image.save(path)


def main() -> None:
    stamp = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %H:%M")
    title = f"TEST delete me | Naveen Daily | {stamp}"
    work = Path("/tmp/naveen-sample-upload")
    work.mkdir(parents=True, exist_ok=True)
    card = work / "card.png"
    video = work / "sample.mp4"
    _card(card, stamp)
    subprocess.check_call([
        "ffmpeg", "-y", "-loop", "1", "-i", str(card),
        "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
        "-t", "8", "-vf", "scale=1080:1920,format=yuv420p",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(video),
    ])
    record = upload_short(
        youtube_client(),
        video,
        {
            "title": title,
            "description": "Pipeline test for Naveen Daily. Not a real short. Safe to delete after review.",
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
