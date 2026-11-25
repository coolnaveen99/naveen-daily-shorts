#!/usr/bin/env python3
"""Visual standard: navy template, card image, 7:1 contrast, safe zones."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import make_short as ms  # noqa: E402
from make_short import (  # noqa: E402
    BRAND_NAVY,
    CAPTION_BOTTOM,
    CAPTION_MAX_WORDS,
    CAPTION_TOP,
    CARD_Y0,
    CARD_Y1,
    CREDIT_RGB,
    CREDIT_Y,
    FULLBLEED_BLUR,
    FULLBLEED_MAX_BRIGHTNESS,
    GREEN_RGB,
    HEIGHT,
    MIN_TEXT_CONTRAST,
    PLATE_RGB,
    SAFE_ACCENT,
    SAFE_X0,
    SAFE_X1,
    SAFE_Y0,
    SAFE_Y1,
    STAGE_Y0,
    STAGE_Y1,
    TITLE_MAX_LINES,
    TITLE_Y0,
    TITLE_Y1,
    WIDTH,
    Word,
    brand_navy_canvas,
    caption_group_for,
    contrast_ratio,
    fit_title_lines,
    flatten_fullbleed,
    mean_brightness,
    pick_key_words,
    prepare_chrome,
    prepare_short_layout,
    readable_accent,
    render_scene_frame,
    resolve_theme,
)


def _theme() -> dict:
    themes = ms.load_themes(ms.DEFAULT_THEMES)
    return resolve_theme(themes, "TUTORIAL")


def _busy_photo() -> Image.Image:
    """Simulate the pre-fix LM Studio frame: large typography under the title."""
    im = Image.new("RGB", (1080, 1920), (40, 60, 90))
    d = ImageDraw.Draw(im)
    try:
        fnt = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 96)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 56)
    except OSError:
        fnt = ImageFont.load_default()
        small = fnt
    d.text((80, 420), "Developer...", fill=(255, 255, 255), font=fnt)
    d.text((80, 560), "REST, and OpenAI", fill=(255, 255, 255), font=small)
    d.text((80, 640), "compatible", fill=(255, 255, 255), font=small)
    return im


class ContrastTests(unittest.TestCase):
    def test_white_and_accent_on_plate_meet_aaa(self):
        self.assertGreaterEqual(contrast_ratio((255, 255, 255), PLATE_RGB), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio((255, 255, 255), BRAND_NAVY), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio(SAFE_ACCENT, PLATE_RGB), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio(SAFE_ACCENT, BRAND_NAVY), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio(CREDIT_RGB, BRAND_NAVY), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio((168, 176, 188), PLATE_RGB), 4.5)  # legacy grey vs plate

    def test_readable_accent_falls_back_when_too_dark(self):
        # Near-black would fail 7:1 on the navy plate.
        self.assertEqual(readable_accent((20, 40, 20), PLATE_RGB), SAFE_ACCENT)
        self.assertGreaterEqual(contrast_ratio(readable_accent("#39FF88"), PLATE_RGB), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio(readable_accent("#FFD54A"), PLATE_RGB), MIN_TEXT_CONTRAST)


class TitleCaptionTests(unittest.TestCase):
    def test_title_is_at_most_two_lines(self):
        hook = "Want a ChatGPT-style API running on your own computer?"
        fnt, lines, size = fit_title_lines(hook, "black", 770, 86, 40, TITLE_MAX_LINES)
        self.assertLessEqual(len(lines), 2)
        self.assertTrue(all("…" not in line for line in lines))
        self.assertIn("computer", " ".join(lines).lower())
        dummy = ImageDraw.Draw(Image.new("RGB", (4, 4)))
        for line in lines:
            self.assertLessEqual(ms.text_size(dummy, line, fnt)[0], 770)
        long = "Want a ChatGPT-style API running on your own computer with a very long extra promise attached"
        fnt, lines, _size = fit_title_lines(long, "black", 770, 86, 40, TITLE_MAX_LINES)
        self.assertLessEqual(len(lines), 2)
        for line in lines:
            self.assertLessEqual(ms.text_size(dummy, line, fnt)[0], 770)

    def test_caption_chunks_are_two_or_three_words(self):
        self.assertEqual(CAPTION_MAX_WORDS, 3)
        words = [Word(text=w, start=i, end=i + 0.4) for i, w in enumerate(
            "Open LM Studio and start the local server now please".split()
        )]
        script = "Open LM Studio and start the local server now please."
        seen = []
        for i in range(len(words)):
            group = caption_group_for(words, i, script, max_words=CAPTION_MAX_WORDS)
            seen.append(len(group))
            self.assertGreaterEqual(len(group), 2)
            self.assertLessEqual(len(group), 3)
        self.assertTrue(all(n <= 3 for n in seen))
        # 4-word sentence splits 2+2 rather than leaving a 1-word leftover.
        four = [Word(text=w, start=i, end=i + 0.4) for i, w in enumerate("start the local server".split())]
        sizes = {len(caption_group_for(four, i, "start the local server.", max_words=3)) for i in range(4)}
        self.assertEqual(sizes, {2})

    def test_pick_key_words_prefers_channel_name(self):
        keys = pick_key_words("Follow Naveen Daily for a new tech trick every day")
        self.assertEqual(keys, {"naveen", "daily"})


class BackdropAndTemplateTests(unittest.TestCase):
    def test_flatten_fullbleed_blurs_and_darkens(self):
        im = Image.new("RGB", (200, 200), (220, 220, 220))
        d = ImageDraw.Draw(im)
        d.rectangle((20, 20, 40, 180), fill=(255, 255, 255))
        out = flatten_fullbleed(im, blur=FULLBLEED_BLUR, max_brightness=FULLBLEED_MAX_BRIGHTNESS)
        self.assertLessEqual(mean_brightness(out), FULLBLEED_MAX_BRIGHTNESS + 1e-6)
        # A 40px blur should smear the sharp bar so edge contrast collapses.
        arr = np.asarray(out, dtype=np.int16)
        edge = int(np.abs(arr[:, 25] - arr[:, 50]).mean())
        self.assertLess(edge, 40)

    def test_render_keeps_text_off_the_photo_and_in_safe_zone(self):
        theme = _theme()
        notes: list[str] = []
        chrome = prepare_chrome(theme, ROOT / "assets" / "logo.jpg", notes)
        busy = _busy_photo()
        chrome.backgrounds = {"busy": busy}
        scene = {
            "id": "hook",
            "visual": "hook",
            "hook_text": "Want a ChatGPT-style API running on your own computer?",
            "headline": "Want a ChatGPT-style API running on your own computer?",
            "narration": "Want a ChatGPT-style API running on your own computer?",
            "background": "busy",
            "image_credit": "Image: Wikimedia Commons / photograph (CC)",
            "motion": "zoom_in",
            "start": 0.0,
            "end": 3.0,
        }
        frame = render_scene_frame(scene, 1.0, 3.0, theme, chrome)
        self.assertEqual(frame.size, (WIDTH, HEIGHT))
        arr = np.asarray(frame)

        # Forbidden bands stay near brand navy — no full-bleed typography leaking in.
        def band_mean(y0, y1, x0=0, x1=WIDTH):
            return arr[y0:y1, x0:x1].astype(np.float32).mean() / 255.0

        self.assertLess(band_mean(0, SAFE_Y0), 0.22)
        self.assertLess(band_mean(SAFE_Y1, HEIGHT), 0.22)
        self.assertLess(band_mean(0, HEIGHT, SAFE_X1, WIDTH), 0.22)

        # Header sits on the navy canvas, not the busy photo's white letters.
        title = arr[TITLE_Y0 + 20:TITLE_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        self.assertLess(title.mean() / 255.0, 0.45)
        # White letters from the *photo* ("Developer...") must not appear in the
        # header's left padding (beside the logo, above the photo card).
        header_px = arr[TITLE_Y0 + 8, SAFE_X0 + 8]
        self.assertLess(header_px.mean() / 255.0, 0.18)
        self.assertTrue(np.all(np.abs(header_px.astype(int) - np.array(BRAND_NAVY)) <= 24))

        # Title glyph contrast against the navy canvas.
        title_band = arr[TITLE_Y0 + 30:TITLE_Y1 - 30, SAFE_X0 + 90:SAFE_X1 - 30]
        whites = np.where(title_band.min(axis=2) > 200)
        self.assertGreater(len(whites[0]), 20, "expected white title glyphs in the header")
        fg = tuple(int(c) for c in title_band[whites[0][0], whites[1][0]])
        self.assertGreaterEqual(contrast_ratio(fg, BRAND_NAVY), MIN_TEXT_CONTRAST)

        # Background photos are no longer drawn. The former photo band stays off the title
        # and is either navy or a presenter, never a full-bleed typographic photo.
        card = arr[CARD_Y0 + 20:CARD_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        self.assertLess(card.mean() / 255.0, 0.55)

        # Stack: header, photo, lower stage, captions, credit, all in the safe box.
        self.assertEqual(SAFE_X0, 54)
        self.assertLess(SAFE_Y0, TITLE_Y0)
        self.assertLess(TITLE_Y1, CARD_Y0)
        self.assertLess(CARD_Y1, STAGE_Y0)
        self.assertLess(STAGE_Y1, CAPTION_TOP)
        self.assertLess(CAPTION_BOTTOM, CREDIT_Y)
        self.assertLess(CREDIT_Y, SAFE_Y1)
        self.assertLessEqual(CAPTION_BOTTOM, SAFE_Y1)

    def test_navy_canvas_is_dark(self):
        im = brand_navy_canvas()
        self.assertEqual(im.size, (WIDTH, HEIGHT))
        self.assertLess(mean_brightness(im), 0.20)

    def test_prepare_short_layout_stamps_steps_without_inventing_a_result(self):
        data = {
            "title": "Turn LM Studio into a Local API Server",
            "scenes": [
                {"id": "hook", "visual": "hook", "hook_text": "Want a ChatGPT-style API?", "headline": "Want a ChatGPT-style API?"},
                {"id": "step1", "visual": "terminal", "headline": "Open LM Studio", "command": ""},
                {"id": "step2", "visual": "terminal", "headline": "Start the server", "command": "lms server start"},
                {"id": "step3", "visual": "terminal", "headline": "Call the API", "command": "curl localhost:1234"},
                {"id": "end", "visual": "endcard", "headline": "Follow Naveen Daily for a new tech trick every day"},
            ],
        }
        prepare_short_layout(data)
        self.assertEqual(data["result"], "")
        hook, s1, s2, s3, end = data["scenes"]
        self.assertEqual(hook["layout_result"], "")
        self.assertEqual((s2["step_n"], s2["step_m"]), (2, 3))
        self.assertAlmostEqual(s2["layout_progress"], 2 / 3)
        self.assertEqual(s2["layout_title"], "Turn LM Studio into a Local API Server")
        self.assertEqual(end["layout_progress"], 1.0)
        data["result"] = "The first second has the answer"
        prepare_short_layout(data)
        self.assertEqual(data["result"], "")  # sanitizer drops meta; never invent

    def test_result_first_hook_shows_watch_this_badge(self):
        theme = _theme()
        notes: list[str] = []
        chrome = prepare_chrome(theme, ROOT / "assets" / "logo.jpg", notes)
        chrome.backgrounds = {"busy": _busy_photo()}
        scene = {
            "id": "hook",
            "visual": "hook",
            "hook_text": "Want a ChatGPT-style API running on your own computer?",
            "headline": "Want a ChatGPT-style API running on your own computer?",
            "command": "lms server start",
            "result": "Server running on http://localhost:1234",
            "background": "busy",
            "motion": "zoom_in",
            "start": 0.0,
            "end": 3.0,
        }
        frame = render_scene_frame(scene, 0.8, 3.0, theme, chrome)
        arr = np.asarray(frame)
        # WATCH THIS badge sits in the terminal title bar, top-right of the lower card.
        bar = arr[STAGE_Y0 + 12:STAGE_Y0 + 44, SAFE_X1 - 260:SAFE_X1 - 20]
        green = np.all(np.abs(bar.astype(int) - np.array(GREEN_RGB)) <= 28, axis=2)
        self.assertGreater(int(green.sum()), 80, "expected a green WATCH THIS badge on the hook")
        # Result URL uses brand blue in the terminal body.
        body = arr[STAGE_Y0 + 70:STAGE_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        blues = np.all(np.abs(body.astype(int) - np.array(ms.BLUE_RGB)) <= 28, axis=2)
        self.assertGreater(int(blues.sum()), 40, "expected the result URL in the terminal")

    def test_end_card_has_wordmark_and_hides_small_header_logo(self):
        theme = _theme()
        notes: list[str] = []
        chrome = prepare_chrome(theme, ROOT / "assets" / "logo.jpg", notes)
        scene = {
            "id": "end",
            "visual": "endcard",
            "headline": "Follow Naveen Daily for a new tech trick every day",
            "narration": "Follow Naveen Daily for a new tech trick every day",
            "motion": "zoom_in",
            "start": 0.0,
            "end": 3.0,
        }
        frame = render_scene_frame(scene, 1.0, 3.0, theme, chrome)
        arr = np.asarray(frame)
        # Title may start at the left edge (no small header logo). The 140px ND logo
        # and NAVEEN DAILY wordmark sit in the tight stage card (y 600–1120).
        mid = arr[640:1080, (SAFE_X0 + SAFE_X1) // 2 - 80:(SAFE_X0 + SAFE_X1) // 2 + 80]
        whites = np.where(mid.min(axis=2) > 200)
        self.assertGreater(len(whites[0]), 80, "expected the 140px ND logo + wordmark")
        # Captions slot should contain a solid card-coloured plate for FOLLOW DAILY.
        cap = arr[CAPTION_TOP:CAPTION_BOTTOM, SAFE_X0:SAFE_X1]
        self.assertGreater(cap.std(), 8)

    def test_layout_fonts_are_bundled_with_ofl(self):
        fonts = ROOT / "fonts"
        for family, ttf in (
            ("Montserrat", "Montserrat-VariableFont_wght.ttf"),
            ("Inter", "Inter-VariableFont_opsz,wght.ttf"),
            ("JetBrainsMono", "JetBrainsMono-VariableFont_wght.ttf"),
        ):
            self.assertTrue((fonts / family / ttf).exists(), f"missing {family} font")
            ofl = (fonts / family / "OFL.txt").read_text(encoding="utf-8")
            self.assertIn("SIL Open Font License", ofl)


if __name__ == "__main__":
    unittest.main()
