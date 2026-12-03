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
    CANONICAL_CTA,
    COMMENT_SCOPE_HINT,
    TITLE_LIMIT,
    build_engagement_comment,
    collapse_adjacent_repeats,
    collapse_scene_narrations,
    dedupe_spoken_script,
    finalize_script,
    format_short_title,
    has_meta_phrase,
    loop_ending,
    named_cta,
    needs_force_ssl_scope,
    normalize_hook,
    pick_presentation,
    sanitize_spoken_text,
    trim_adjacent_overlap,
)
from pipeline.images import (  # noqa: E402
    append_image_credits,
    assign_backgrounds,
    credit_label,
    extract_image_urls,
    is_text_heavy_image,
    keywords_from,
    looks_text_metadata,
    prepare_cover,
    search_stock,
)
from pipeline.upload import post_engagement_comment  # noqa: E402


class HookTitleCtaTests(unittest.TestCase):
    def test_normalize_hook_strips_weak_intros(self):
        hook = normalize_hook("In this video, run Ollama on your own laptop")
        self.assertTrue(hook.startswith("Run Ollama"))
        self.assertTrue(hook.endswith("."))

    def test_a_long_hook_fits_the_first_two_seconds(self):
        hook = normalize_hook(
            "Run Ollama on your own laptop today and then also install the extra tools and the models and the desktop app after that"
        )
        self.assertLessEqual(len(hook.split()), 14)
        self.assertTrue(hook.endswith("."))

    def test_format_short_title_drops_shorts_and_caps_length(self):
        title = format_short_title("Install Ollama on Windows in 60s #Shorts")
        self.assertEqual(title, "Install Ollama on Windows in 60s")
        self.assertLessEqual(len(title), TITLE_LIMIT)
        long_title = format_short_title("A" * 80)
        self.assertLessEqual(len(long_title), 60)

    def test_loop_ending_is_exactly_one_named_cta(self):
        ending = loop_ending("Run AI on your own laptop, free and offline.", "Follow for a new tech trick daily.")
        self.assertEqual(ending, CANONICAL_CTA)
        self.assertIn("Naveen Daily", ending)
        self.assertNotIn("first second", ending.lower())
        self.assertNotIn("That's how", ending)
        question = loop_ending("Want ChatGPT on your laptop?", "Save this, and follow for the next tutorial.")
        self.assertEqual(question, CANONICAL_CTA)
        self.assertNotIn("first second", question.lower())
        self.assertEqual(ending.count("."), 1)

    def test_sanitize_spoken_text_strips_meta_phrases(self):
        dirty = (
            "Install Ollama. The first second has the answer. "
            "A punchy spoken first line of max 12 words. Then pull a model."
        )
        clean = sanitize_spoken_text(dirty)
        self.assertIn("Install Ollama", clean)
        self.assertIn("pull a model", clean)
        self.assertFalse(has_meta_phrase(clean))
        self.assertNotRegex(clean, r"(?i)first second")
        self.assertNotRegex(clean, r"(?i)punchy")
        self.assertNotRegex(clean, r"(?i)max 12 words")
        leaked = sanitize_spoken_text("Hook: Run a local model offline. That's how — run a local model offline.")
        self.assertIn("Run a local model offline", leaked)
        self.assertNotRegex(leaked, r"(?i)that's how")
        self.assertFalse(has_meta_phrase(leaked))
        self.assertTrue(has_meta_phrase("The first second is the answer."))
        self.assertEqual(named_cta("Follow for a new tech trick daily."), CANONICAL_CTA)
        self.assertIn("Naveen Daily", named_cta("Follow Naveen Daily for more tech tutorials."))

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
        self.assertIn("Naveen Daily", out["scenes"][-1]["headline"])
        self.assertEqual(out["scenes"][-1]["narration"], named_cta(out["scenes"][-1]["narration"]))
        self.assertNotIn("That's how", out["script"])
        self.assertNotRegex(out["script"], r"(?i)first second")
        self.assertFalse(has_meta_phrase(out["script"]))
        self.assertIn("comment", out)
        self.assertTrue(out["comment"])


class CollapseAdjacentRepeatsTests(unittest.TestCase):
    def test_collapses_repeated_here_is_how_sentence(self):
        self.assertEqual(
            collapse_adjacent_repeats("Here is how. Here is how."),
            "Here is how.",
        )
        self.assertEqual(
            collapse_adjacent_repeats("Here is how, here is how."),
            "Here is how.",
        )

    def test_collapses_hook_then_step_overlap(self):
        spoken = collapse_adjacent_repeats(
            "Want a local API? Here is how. Here is how you start the server."
        )
        self.assertEqual(spoken, "Want a local API? Here is how you start the server.")
        self.assertEqual(spoken.lower().count("here is how"), 1)

    def test_is_case_and_punctuation_insensitive(self):
        spoken = collapse_adjacent_repeats("HERE IS HOW! here is how, you install Ollama.")
        self.assertEqual(spoken.lower().count("here is how"), 1)
        self.assertRegex(spoken, r"(?i)you install ollama")
        self.assertNotRegex(spoken, r"(?i)here is how[,!.]?\s+here is how")

    def test_does_not_collapse_a_run_of_the_same_word(self):
        filler = " ".join(["word"] * 60) + "."
        self.assertEqual(collapse_adjacent_repeats(filler), filler)
        scenes = [
            {"id": "a", "narration": filler},
            {"id": "b", "narration": filler},
        ]
        collapse_scene_narrations(scenes)
        self.assertEqual(scenes[0]["narration"], filler)
        self.assertEqual(scenes[1]["narration"], filler)

    def test_does_not_strip_nonadjacent_or_distinct_phrases(self):
        kept = collapse_adjacent_repeats("Open the app. Then open the settings.")
        self.assertEqual(kept, "Open the app. Then open the settings.")
        # A later, non-adjacent reuse of the same phrase should stay.
        later = collapse_adjacent_repeats(
            "Here is how you install it. Then restart. Here is how you run it."
        )
        self.assertEqual(later.lower().count("here is how"), 2)

    def test_trim_adjacent_overlap_keeps_hook_scene(self):
        hook, step = trim_adjacent_overlap(
            "Want a local API? Here is how.",
            "Here is how you start the server.",
            keep_left=True,
        )
        self.assertEqual(hook, "Want a local API?")
        self.assertEqual(step, "Here is how you start the server.")
        hook, step = trim_adjacent_overlap(
            "Here is how.",
            "Here is how you start the server.",
            keep_left=True,
        )
        self.assertEqual(hook, "Here is how.")
        self.assertEqual(step, "You start the server.")

    def test_collapse_scene_narrations_across_hook_and_step(self):
        scenes = [
            {"id": "hook", "narration": "Want a local API? Here is how."},
            {"id": "step1", "narration": "Here is how you start the server."},
            {"id": "step2", "narration": "Then save the file."},
        ]
        collapse_scene_narrations(scenes)
        spoken = " ".join(s["narration"] for s in scenes)
        self.assertEqual(spoken.lower().count("here is how"), 1)
        self.assertEqual(scenes[0]["narration"], "Want a local API?")
        self.assertEqual(scenes[1]["narration"], "Here is how you start the server.")
        self.assertEqual(scenes[2]["narration"], "Then save the file.")

    def test_finalize_and_dedupe_strip_repeated_here_is_how(self):
        raw = {
            "title": "Start a local API in 60s",
            "headline": "Start a local API in 60s",
            "script": (
                "Want a local API? Here is how. Here is how you start the server. "
                "Follow Naveen Daily for a new tech trick every day."
            ),
            "scenes": [
                {"id": "hook", "narration": "Want a local API? Here is how.", "visual": "hook"},
                {"id": "step1", "narration": "Here is how you start the server.", "visual": "terminal"},
                {"id": "end", "narration": "Follow Naveen Daily for a new tech trick every day.", "visual": "endcard"},
            ],
            "playlist": "AI Builds & Tools",
            "tutorial_id": "local-api",
        }
        out = finalize_script(raw, tutorial=True, seed="local-api", max_words=140)
        self.assertEqual(out["script"].lower().count("here is how"), 1)
        self.assertNotRegex(out["script"], r"(?i)here is how[,!.]?\s+here is how")
        # Stale render-time scripts are cleaned the same way.
        stale = dedupe_spoken_script({
            "script": "Here is how, here is how you install Ollama.",
            "scenes": [
                {"id": "hook", "narration": "Here is how, here is how you install Ollama."},
            ],
        })
        self.assertEqual(stale["script"].lower().count("here is how"), 1)
        self.assertNotRegex(stale["script"], r"(?i)here is how,\s+here is how")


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

    def test_looks_text_metadata_flags_wiki_and_scans(self):
        self.assertTrue(looks_text_metadata("File:Persian Wikipedia article.png", "Wikimedia Commons"))
        self.assertTrue(looks_text_metadata("Screenshot of a settings page"))
        self.assertFalse(looks_text_metadata("Wikimedia Commons / Ada (CC BY-SA 4.0)", "laptop on a desk"))

    def test_is_text_heavy_image_rejects_documents_not_photos(self):
        from PIL import ImageDraw, ImageFont

        doc = Image.new("RGB", (900, 1400), (250, 250, 248))
        draw = ImageDraw.Draw(doc)
        try:
            fnt = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
        except OSError:
            fnt = ImageFont.load_default()
        y = 40
        line = "The first paragraph of a document page describes the official steps. "
        for i in range(36):
            draw.text((40, y), (line * 3)[i % 20:] + f" line {i} more words here.", fill=(20, 20, 20), font=fnt)
            y += 34
        self.assertTrue(is_text_heavy_image(doc))

        typo = Image.new("RGB", (800, 1200), (30, 24, 18))
        tdraw = ImageDraw.Draw(typo)
        try:
            big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        except OSError:
            big = fnt
        yy = 80
        for word in ("GUIDA", "ALLO", "STUDIO", "DELLA", "LINGUA", "ITALIANA", "VOLUME", "PRIMO"):
            tdraw.text((60, yy), word, fill=(245, 240, 230), font=big)
            yy += 110
        self.assertTrue(is_text_heavy_image(typo))

        photo = Image.new("RGB", (900, 1400), (0, 0, 0))
        pdraw = ImageDraw.Draw(photo)
        for i, color in enumerate(((80, 140, 200), (40, 90, 50), (180, 150, 90), (30, 40, 70))):
            pdraw.ellipse((60 + i * 40, 120 + i * 180, 700 - i * 30, 520 + i * 180), fill=color)
        # Soft photographic noise, not glyph rows.
        import numpy as np
        arr = np.asarray(photo, dtype=np.int16)
        rng = np.random.default_rng(0)
        arr = np.clip(arr + rng.normal(0, 8, arr.shape), 0, 255).astype(np.uint8)
        from PIL import Image as _Image, ImageFilter
        photo = _Image.fromarray(arr, "RGB").filter(ImageFilter.GaussianBlur(radius=6))
        self.assertFalse(is_text_heavy_image(photo))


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
