#!/usr/bin/env python3
"""Cartoon presenters: alternation, outfits, en-IN voices, no photo backgrounds."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.presenters import (  # noqa: E402
    ASSETS,
    PRESENTER_ORDER,
    PRESENTERS,
    SAREE,
    YOUNG,
    amplitude_envelope,
    assign_presenter,
    cutout_path,
    load_cutout,
    motion_at,
    next_outfit_id,
    next_presenter_id,
    record_presenter,
    strip_backgrounds,
    transform_cutout,
    voice_for,
)
from pipeline.images import attach_backgrounds  # noqa: E402
from make_short import (  # noqa: E402
    BRAND_NAVY,
    MIN_TEXT_CONTRAST,
    SAFE_X0,
    SAFE_X1,
    SAFE_Y0,
    SAFE_Y1,
    contrast_ratio,
    prepare_chrome,
    render_scene_frame,
    resolve_theme,
)
import make_short as ms  # noqa: E402


class CatalogTests(unittest.TestCase):
    def test_two_presenters_with_five_outfits_each(self):
        self.assertEqual(PRESENTER_ORDER, (SAREE, YOUNG))
        self.assertEqual(PRESENTERS[SAREE]["gender"], "female")
        self.assertEqual(PRESENTERS[YOUNG]["gender"], "male")
        for pid in PRESENTER_ORDER:
            outfits = PRESENTERS[pid]["outfits"]
            self.assertGreaterEqual(len(outfits), 5)
            for outfit in outfits:
                path = cutout_path(pid, outfit["id"])
                self.assertTrue(path.exists(), f"missing {path}")
                im = load_cutout(pid, outfit["id"])
                self.assertEqual(im.mode, "RGBA")
                alpha = np.asarray(im.getchannel("A"))
                self.assertGreater((alpha == 0).mean(), 0.2)
                self.assertGreater((alpha > 200).mean(), 0.08)


class RotationTests(unittest.TestCase):
    def test_presenters_alternate_and_outfits_skip_the_last(self):
        self.assertEqual(next_presenter_id(None), SAREE)
        self.assertEqual(next_presenter_id(SAREE), YOUNG)
        self.assertEqual(next_presenter_id(YOUNG), SAREE)
        last = "green-gold"
        nxt = next_outfit_id(SAREE, last)
        self.assertNotEqual(nxt, last)
        self.assertEqual(next_outfit_id(SAREE, nxt), next_outfit_id(SAREE, nxt))  # stable
        # A full cycle never immediately repeats.
        seen = []
        cur = None
        for _ in range(len(PRESENTERS[SAREE]["outfits"]) + 2):
            cur = next_outfit_id(SAREE, cur)
            if seen:
                self.assertNotEqual(cur, seen[-1])
            seen.append(cur)

    def test_record_keeps_the_other_character_last_outfit(self):
        state = {"last_presenter": SAREE, "last_outfit": {SAREE: "green-gold", YOUNG: "grey-hoodie"}}
        script = assign_presenter({"title": "Demo", "mode": "tutorial", "scenes": []}, state)
        self.assertEqual(script["presenter"]["id"], YOUNG)
        self.assertNotEqual(script["presenter"]["outfit"], "grey-hoodie")
        updated = record_presenter(script, state)
        self.assertEqual(updated["last_presenter"], YOUNG)
        self.assertEqual(updated["last_outfit"][SAREE], "green-gold")
        self.assertEqual(updated["last_outfit"][YOUNG], script["presenter"]["outfit"])

    def test_assign_stamps_en_in_voice_and_strips_photos(self):
        raw = {
            "title": "Demo",
            "mode": "tutorial",
            "images": [{"path": "/tmp/photo.jpg", "credit": "Wikimedia"}],
            "scenes": [
                {"id": "hook", "visual": "hook", "background": "/tmp/photo.jpg", "image_credit": "Image: x"},
                {"id": "end", "visual": "endcard"},
            ],
        }
        out = assign_presenter(raw, {}, presenter_id=SAREE, outfit_id="peach-green")
        self.assertEqual(out["presenter"]["id"], SAREE)
        self.assertEqual(out["tts"]["voice"], "en-IN-NeerjaNeural")
        self.assertTrue(str(out["tts"]["fallback"]).startswith("en-IN-"))
        self.assertEqual(out["defaultAudioLanguage"], "en-IN")
        self.assertEqual(out["images"], [])
        self.assertNotIn("background", out["scenes"][0])
        young = assign_presenter({"mode": "long", "scenes": []}, {}, presenter_id=YOUNG)
        self.assertEqual(young["tts"]["voice"], "en-IN-PrabhatNeural")
        self.assertTrue(str(young["tts"]["fallback"]).startswith("en-IN-"))
        self.assertEqual(voice_for(YOUNG, kind="long")["lang"], "en-IN")

    def test_attach_backgrounds_no_longer_fetches_photos(self):
        script = {
            "images": [{"url": "https://example.com/x.jpg"}],
            "scenes": [{"background": "a.jpg", "image_credit": "Image: x"}],
        }
        out = attach_backgrounds(script)
        self.assertEqual(out["images"], [])
        self.assertNotIn("background", out["scenes"][0])
        # The original helper still exists as a no-op wrapper, not a network fetch.
        self.assertIs(out, script)


class MotionAndRenderTests(unittest.TestCase):
    def test_amplitude_and_motion_are_stable(self):
        sr = 16000
        t = np.linspace(0, 1, sr, endpoint=False)
        tone = (0.6 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
        env = amplitude_envelope(tone, sr, 30, 1.0)
        self.assertEqual(len(env), 30)
        self.assertTrue(np.all(env >= 0) and np.all(env <= 1))
        self.assertGreater(float(env.mean()), 0.2)
        m = motion_at(0.5, 0.8, seed=1)
        self.assertIn("bob", m)
        self.assertGreater(m["scale"], 1.0)
        cut = load_cutout(SAREE, "green-gold")
        posed = transform_cutout(cut, scale=1.02, tilt=1.5, blink=0.96, target_h=200)
        self.assertEqual(posed.mode, "RGBA")
        self.assertGreater(posed.size[1], 100)

    def test_short_frame_uses_presenter_not_a_photo(self):
        theme = resolve_theme(ms.load_themes(ms.DEFAULT_THEMES), "TUTORIAL")
        chrome = prepare_chrome(theme, ROOT / "assets" / "logo.jpg", [])
        chrome.presenter = load_cutout(YOUNG, "green-hoodie")
        chrome.presenter_id = YOUNG
        chrome.amplitude = np.array([0.7], dtype=np.float32)
        # A busy typographic "photo" must not appear; the presenter stands on navy.
        busy = Image.new("RGB", (1080, 1920), (240, 240, 240))
        chrome.backgrounds = {"busy": busy}
        scene = {
            "id": "hook",
            "visual": "hook",
            "hook_text": "Want a ChatGPT-style API running on your own computer?",
            "headline": "Want a ChatGPT-style API running on your own computer?",
            "background": "busy",
            "motion": "zoom_in",
            "start": 0.0,
            "end": 3.0,
            "result": "Server running on http://localhost:1234",
            "command": "lms server start",
        }
        frame = render_scene_frame(scene, 0.8, 3.0, theme, chrome)
        self.assertEqual(frame.size, (ms.WIDTH, ms.HEIGHT))
        arr = np.asarray(frame)
        # Forbidden YouTube overlay bands stay near navy.
        self.assertLess(arr[0:SAFE_Y0].mean() / 255.0, 0.22)
        self.assertLess(arr[SAFE_Y1:].mean() / 255.0, 0.22)
        self.assertLess(arr[:, SAFE_X1:].mean() / 255.0, 0.22)
        # The former photo band is not a washed-out white typographic photo.
        band = arr[ms.PHOTO_Y0 + 20:ms.PHOTO_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        self.assertLess(band.mean() / 255.0, 0.55)
        # Some non-navy presenter pixels (skin / clothing) exist in the band.
        navy = np.array(BRAND_NAVY, dtype=np.int16)
        dist = np.linalg.norm(band.astype(np.int16) - navy, axis=2)
        self.assertGreater((dist > 40).mean(), 0.05)
        whites = np.where(arr[ms.HEADER_Y0 + 20:ms.HEADER_Y1 - 20, SAFE_X0 + 90:SAFE_X1 - 20].min(axis=2) > 200)
        self.assertGreater(len(whites[0]), 20)
        fg = tuple(int(c) for c in arr[ms.HEADER_Y0 + 20:ms.HEADER_Y1 - 20, SAFE_X0 + 90:SAFE_X1 - 20][whites[0][0], whites[1][0]])
        self.assertGreaterEqual(contrast_ratio(fg, BRAND_NAVY), MIN_TEXT_CONTRAST)


if __name__ == "__main__":
    unittest.main()
