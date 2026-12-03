"""Duplicate-title guard must not call the expensive search endpoint."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.upload import _norm_title, find_recent_same_title, status_body  # noqa: E402
from pipeline.qc import MediaQcError, assert_media_ok  # noqa: E402


class _Call:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class _FakeYouTube:
    def __init__(self, items):
        self.items = items
        self.parts = []

    def channels(self):
        return self

    def playlistItems(self):
        return self

    def list(self, **kwargs):
        self.parts.append(kwargs.get("part"))
        if kwargs.get("part") == "contentDetails":
            return _Call({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU_test"}}}]})
        return _Call({"items": self.items})


def _item(title: str, video_id: str, published: datetime) -> dict:
    stamp = published.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"snippet": {"title": title, "publishedAt": stamp, "resourceId": {"videoId": video_id}}}


class DuplicateGuardTests(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(_norm_title("  Hello   World "), "hello world")

    def test_matches_recent_exact_title_only(self):
        now = datetime.now(timezone.utc)
        yt = _FakeYouTube([
            _item("A different headline", "old111", now),
            _item("Python 3.14 ships", "abc123", now - timedelta(hours=2)),
            _item("Python 3.14 ships", "stale999", now - timedelta(days=5)),
        ])
        self.assertEqual(find_recent_same_title(yt, "python   3.14 ships"), "abc123")
        self.assertIsNone(find_recent_same_title(yt, "Brand new story"))
        self.assertNotIn("id,snippet", yt.parts)
        self.assertTrue(all(p in {"contentDetails", "snippet"} for p in yt.parts))

    def test_api_failure_does_not_block_upload(self):
        class Boom:
            def channels(self):
                raise RuntimeError("offline")

        self.assertIsNone(find_recent_same_title(Boom(), "Hello"))

    def test_presenter_videos_are_marked_synthetic_and_not_for_kids(self):
        body = status_body({"privacy": "unlisted"})
        self.assertFalse(body["selfDeclaredMadeForKids"])
        self.assertTrue(body["containsSyntheticMedia"])
        self.assertEqual(body["privacyStatus"], "unlisted")


class LoudnessGateTests(unittest.TestCase):
    def test_a_silent_file_is_refused(self):
        import subprocess
        dest = Path("/tmp/naveen-silent-qc.mp4")
        subprocess.check_call(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=4",
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "4",
             "-c:v", "libx264", "-b:v", "80k", "-pix_fmt", "yuv420p", "-c:a", "aac", str(dest)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        with self.assertRaises(MediaQcError):
            assert_media_ok(dest)


if __name__ == "__main__":
    unittest.main()
