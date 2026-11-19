#!/usr/bin/env python3
"""Tests for hooks, titles, CTAs, comments, and photo backgrounds."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.growth import (  # noqa: E402
    COMMENT_SCOPE_HINT,
    TITLE_LIMIT,
    build_engagement_comment,
    finalize_script,
    format_short_title,
    loop_ending,
    needs_force_ssl_scope,
    normalize_hook,
    pick_presentation,
)
from pipeline.images import (  # noqa: E402
    append_image_credits,
    assign_backgrounds,
    credit_label,
    extract_image_urls,
    keywords_from,
    prepare_cover,
    search_stock,
)
from pipeline.upload import post_engagement_comment  # noqa: E402


class HookTitleCtaTests(unittest.TestCase):
    def test_normalize_hook_strips_weak_intros(self):
        hook = normalize_hook("In this video, run Ollama on your own laptop")
        self.assertTrue(hook.startswith("Run Ollama"))
        self.assertTrue(hook.endswith("."))

    def test_format_short_title_drops_shorts_and_caps_length(self):
        title = format_short_title("Install Ollama on Windows in 60s #Shorts")
        self.assertEqual(title, "Install Ollama on Windows in 60s")
        self.assertLessEqual(len(title), TITLE_LIMIT)
        long_title = format_short_title("A" * 80)
        self.assertLessEqual(len(long_title), 60)

    def test_loop_ending_flows_back_to_hook(self):
        ending = loop_ending("Run AI on your own laptop, free and offline.", "Follow for a new tech trick daily.")
        self.assertIn("Follow for a new tech trick daily.", ending)
        self.assertIn("Run AI on your own laptop, free and offline", ending)

    def test_voice_choice_is_stable(self):
        a = pick_presentation("ollama-quickstart", tutorial=True)
        b = pick_presentation("ollama-quickstart", tutorial=True)
        self.assertEqual(a["voice"]["name"], b["voice"]["name"])
        self.assertIn(a["voice"]["name"], {
            "en-IN-NeerjaExpressiveNeural",
            "en-IN-PrabhatNeural",
            "en-US-JennyNeural",
        })

    def test_finalize_script_sets_hook_title_cta_and_comment(self):
        raw = {
            "title": "Run a local LLM with Ollama #Shorts",
            "headline": "Run a local LLM with Ollama",
            "script": (
                "In this video, run a local LLM on your laptop. "
                "Install Ollama from the official site. Pull a model. Start chatting. "
                "Follow Naveen Daily for daily tech news."
            ),
            "scenes": [
                {"id": "hook", "narration": "In this video, run a local LLM on your laptop.", "visual": "hook"},
                {"id": "step1", "narration": "Install Ollama from the official site.", "visual": "terminal"},
                {"id": "step2", "narration": "Pull a model. Start chatting.", "visual": "terminal"},
                {"id": "end", "narration": "Follow Naveen Daily for daily tech news.", "visual": "endcard"},
            ],
            "playlist": "AI Builds & Tools",
            "tutorial_id": "ollama-quickstart",
        }
        out = finalize_script(raw, tutorial=True, seed="ollama-quickstart", max_words=140)
        self.assertEqual(out["scenes"][0]["hook_text"], out["scenes"][0]["headline"])
        self.assertTrue(out["scenes"][0]["hook_text"].startswith("Run a local LLM"))
        self.assertLessEqual(len(out["title"]), 60)
        self.assertNotIn("#Shorts", out["title"])
        self.assertIn("Follow", out["scenes"][-1]["headline"])
        self.assertIn("comment", out)
        self.assertTrue(out["comment"])


class ImageBackgroundTests(unittest.TestCase):
    def test_extract_prefers_og_image_and_skips_icons(self):
        html = """
        <html><head>
          <meta property="og:image" content="https://docs.example.com/press/hero.jpg">
          <link rel="image_src" href="https://docs.example.com/press/hero.jpg">
        </head><body>
          <img src="/icons/logo-32.png" width="32" height="32">
          <img src="https://tracker.example.com/pixel.gif">
          <img src="/media/screenshot.png" srcset="/media/screenshot.png 800w, /media/screenshot-2x.png 1600w" width="800" height="500">
        </body></html>
        """
        found = extract_image_urls(html, "https://docs.example.com/guide")
        urls = [item["url"] for item in found]
        self.assertEqual(urls[0], "https://docs.example.com/press/hero.jpg")
        self.assertIn("https://docs.example.com/media/screenshot-2x.png", urls)
        self.assertTrue(all("pixel.gif" not in u and "/icons/" not in u for u in urls))
        self.assertEqual(found[0]["credit"], "docs.example.com")

    def test_assign_backgrounds_changes_with_beats(self):
        scenes = [{"id": f"s{i}"} for i in range(4)]
        images = [
            {"path": "/tmp/a.jpg", "credit": "site-a.com"},
            {"path": "/tmp/b.jpg", "credit": "Wikimedia Commons / Ada (CC BY-SA 4.0)"},
        ]
        assign_backgrounds(scenes, images)
        self.assertEqual(scenes[0]["background"], "/tmp/a.jpg")
        self.assertNotEqual(scenes[0]["background"], scenes[1]["background"])
        self.assertTrue(all(s["image_credit"].startswith("Image: ") for s in scenes))

    def test_prepare_cover_is_exact_size(self):
        im = Image.new("RGB", (1600, 900), (20, 80, 160))
        cover = prepare_cover(im, 1080, 1920)
        self.assertEqual(cover.size, (1080, 1920))

    def test_append_image_credits_before_hashtags(self):
        desc = "Steps here.\n\n#Shorts #Tech"
        images = [{"credit": "ollama.com"}, {"credit": "Wikimedia Commons / Ada (CC BY-SA 4.0)"}]
        out = append_image_credits(desc, images)
        self.assertIn("Image: ollama.com", out)
        self.assertTrue(out.endswith("#Shorts #Tech"))
        self.assertLess(out.index("Image: ollama.com"), out.index("#Shorts #Tech"))

    def test_credit_label_prefixes_once(self):
        self.assertEqual(credit_label({"credit": "Image: already"}), "Image: already")
        self.assertEqual(credit_label({"credit": "pexels.com"}), "Image: pexels.com")

    def test_stock_search_skipped_without_keys(self):
        with patch.dict("os.environ", {"PEXELS_API_KEY": "", "PIXABAY_API_KEY": ""}, clear=False):
            self.assertEqual(search_stock("laptop"), [])

    def test_keywords_prefer_brand_and_title(self):
        words = keywords_from("Ollama", "Install Ollama on Windows in 60s")
        self.assertIn("Ollama", words)


class CommentScopeTests(unittest.TestCase):
    def test_refresh_token_tool_requests_force_ssl(self):
        path = ROOT / "tools" / "get_refresh_token.py"
        spec = importlib.util.spec_from_file_location("get_refresh_token", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertIn("https://www.googleapis.com/auth/youtube.upload", mod.SCOPES)
        self.assertIn("https://www.googleapis.com/auth/youtube", mod.SCOPES)
        self.assertIn("https://www.googleapis.com/auth/youtube.force-ssl", mod.SCOPES)

    def test_needs_force_ssl_scope_detects_permission_errors(self):
        class Fake(Exception):
            def __init__(self):
                self.content = b'{"error":{"errors":[{"reason":"insufficientPermissions"}]}}'
                super().__init__("Request had insufficient authentication scopes")

        self.assertTrue(needs_force_ssl_scope(Fake()))
        self.assertFalse(needs_force_ssl_scope(RuntimeError("commentsDisabled")))

    def test_comment_insert_soft_skips_missing_scope(self):
        class FakeHttp(Exception):
            def __init__(self):
                self.content = b'{"error":{"message":"Request had insufficient authentication scopes"}}'
                super().__init__("insufficient authentication scopes")

        youtube = Mock()
        youtube.commentThreads.return_value.insert.return_value.execute.side_effect = FakeHttp()
        script = {"comment": "Tried this? Comment if it worked.", "playlist": "AI Builds & Tools"}
        with patch("sys.stdout"):
            self.assertIsNone(post_engagement_comment(youtube, "abc123", script))
        youtube.commentThreads.return_value.insert.assert_called_once()

    def test_engagement_comment_can_include_playlist_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "playlists.json"
            path.write_text(json.dumps({"news": {"AI Builds & Tools": "PLTESTLIST01"}}))
            text = build_engagement_comment({"slug": "x", "playlist": "AI Builds & Tools"}, path=path)
        self.assertIn("youtube.com/playlist?list=PLTESTLIST01", text)
        self.assertIn("?", text)


if __name__ == "__main__":
    unittest.main()
