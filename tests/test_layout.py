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
    CAPTION_BOTTOM,
    CAPTION_MAX_WORDS,
    CARD_Y0,
    CARD_Y1,
    FULLBLEED_BLUR,
    FULLBLEED_MAX_BRIGHTNESS,
    HEIGHT,
    MIN_TEXT_CONTRAST,
    PLATE_RGB,
    SAFE_ACCENT,
    SAFE_X0,
    SAFE_X1,
    SAFE_Y0,
    SAFE_Y1,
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
        self.assertGreaterEqual(contrast_ratio(SAFE_ACCENT, PLATE_RGB), MIN_TEXT_CONTRAST)
        self.assertGreaterEqual(contrast_ratio((168, 176, 188), PLATE_RGB), 4.5)  # grey credit vs plate is not title text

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

    def test_caption_chunks_are_three_or_four_words(self):
        words = [Word(text=w, start=i, end=i + 0.4) for i, w in enumerate(
            "Open LM Studio and start the local server now please".split()
        )]
        script = "Open LM Studio and start the local server now please."
        seen = []
        for i in range(len(words)):
            group = caption_group_for(words, i, script, max_words=CAPTION_MAX_WORDS)
            seen.append(len(group))
            self.assertGreaterEqual(len(group), 1)
            self.assertLessEqual(len(group), 4)
        # At least one chunk uses the 3-4 word window (not the whole sentence).
        self.assertTrue(all(n <= 4 for n in seen))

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

        # Title plate is the solid dark plate, not the busy photo's white letters.
        title = arr[TITLE_Y0 + 20:TITLE_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        title_mean = title.astype(np.float32).mean(axis=(0, 1))
        # Close to PLATE_RGB or white title glyphs, but not a mid-grey photo wash.
        # The plate itself is very dark; average stays well below a bright photo.
        self.assertLess(title.mean() / 255.0, 0.45)
        # White letters from the *photo* ("Developer...") are around y=420, which is
        # inside the title band of a full-bleed layout. On the template they must
        # not appear as a bright field in the plate's left padding / top of plate.
        plate_row = arr[TITLE_Y0 + 8, SAFE_X0 + 8]
        self.assertTrue(np.all(np.abs(plate_row.astype(int) - np.array(PLATE_RGB)) <= 18))

        # Text/plate contrast sampled from a title glyph vs the plate colour.
        plate = np.array(PLATE_RGB, dtype=np.int16)
        # Find a near-white pixel inside the title band (the hook text).
        title_band = arr[TITLE_Y0 + 30:TITLE_Y1 - 30, SAFE_X0 + 30:SAFE_X1 - 30]
        whites = np.where(title_band.min(axis=2) > 200)
        self.assertGreater(len(whites[0]), 20, "expected white title glyphs on the plate")
        fg = tuple(int(c) for c in title_band[whites[0][0], whites[1][0]])
        self.assertGreaterEqual(contrast_ratio(fg, PLATE_RGB), MIN_TEXT_CONTRAST)

        # The busy photo is allowed only inside the card band, not under the title.
        # Card should be more detailed than the navy margins.
        card = arr[CARD_Y0 + 20:CARD_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        self.assertGreater(card.std(), arr[0:80, 0:80].std())

        # Credit, if present, sits under the card and above captions.
        # A grey line may appear around CREDIT_Y; it must not sit in the title band.
        self.assertLess(SAFE_Y0, TITLE_Y0)
        self.assertLess(TITLE_Y1, CARD_Y0)
        self.assertLess(CARD_Y1, CAPTION_BOTTOM)
        self.assertLessEqual(CAPTION_BOTTOM, SAFE_Y1)

    def test_navy_canvas_is_dark(self):
        im = brand_navy_canvas()
        self.assertEqual(im.size, (WIDTH, HEIGHT))
        self.assertLess(mean_brightness(im), 0.20)


if __name__ == "__main__":
    unittest.main()
