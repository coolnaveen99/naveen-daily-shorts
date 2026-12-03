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
    WOMAN_DENIM,
    WOMAN_PINK,
    WOMAN_STRIPED,
    WOMAN_TEAL,
    WOMAN_YELLOW,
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
    def test_seven_presenters_with_cutouts(self):
        women = (WOMAN_DENIM, WOMAN_PINK, WOMAN_YELLOW, WOMAN_STRIPED, WOMAN_TEAL)
        self.assertEqual(PRESENTER_ORDER, (SAREE, YOUNG) + women)
        self.assertEqual(PRESENTERS[SAREE]["gender"], "female")
        self.assertEqual(PRESENTERS[YOUNG]["gender"], "male")
        self.assertEqual(len(PRESENTERS[SAREE]["outfits"]), 5)
        self.assertEqual(len(PRESENTERS[YOUNG]["outfits"]), 5)
        woman_voices = set()
        for pid in women:
            self.assertEqual(PRESENTERS[pid]["gender"], "female")
            self.assertEqual(len(PRESENTERS[pid]["outfits"]), 1)
            voice = PRESENTERS[pid]["voice"]["name"]
            self.assertTrue(voice.startswith("en-IN-"))
            self.assertIn("Neerja", voice)
            woman_voices.add(voice)
        self.assertGreaterEqual(len(woman_voices), 2)
        for pid in PRESENTER_ORDER:
            outfits = PRESENTERS[pid]["outfits"]
            self.assertGreaterEqual(len(outfits), 1)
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
        self.assertEqual(next_presenter_id(YOUNG), WOMAN_DENIM)
        self.assertEqual(next_presenter_id(WOMAN_TEAL), SAREE)
        seen_p, cur_p = [], None
        for _ in range(len(PRESENTER_ORDER) + 2):
            cur_p = next_presenter_id(cur_p)
            if seen_p:
                self.assertNotEqual(cur_p, seen_p[-1])
            seen_p.append(cur_p)
        self.assertEqual(len(set(seen_p[: len(PRESENTER_ORDER)])), len(PRESENTER_ORDER))
        # A one-outfit character keeps that outfit (no other variant to rotate to).
        self.assertEqual(next_outfit_id(WOMAN_DENIM, "denim-jacket"), "denim-jacket")
        last = "green-gold"
        nxt = next_outfit_id(SAREE, last)
        self.assertNotEqual(nxt, last)
        self.assertEqual(next_outfit_id(SAREE, nxt), next_outfit_id(SAREE, nxt))  # stable
        # A full cycle never immediately repeats and visits every outfit.
        seen = []
        cur = None
        n_outfits = len(PRESENTERS[SAREE]["outfits"])
        for _ in range(n_outfits + 2):
            cur = next_outfit_id(SAREE, cur)
            if seen:
                self.assertNotEqual(cur, seen[-1])
            seen.append(cur)
        self.assertEqual(len(set(seen[:n_outfits])), n_outfits)
        self.assertEqual(next_outfit_id(SAREE, "green-gold", prefer="peach-green"), "peach-green")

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
        denim = assign_presenter({"mode": "tutorial", "scenes": []}, {}, presenter_id=WOMAN_DENIM)
        self.assertIn("Neerja", denim["tts"]["voice"])
        self.assertTrue(str(denim["tts"]["fallback"]).startswith("en-IN-"))
        self.assertEqual(denim["defaultAudioLanguage"], "en-IN")
        pink = assign_presenter({"mode": "tutorial", "scenes": []}, {}, presenter_id=WOMAN_PINK)
        self.assertIn("Neerja", pink["tts"]["voice"])
        self.assertNotEqual(denim["tts"]["voice"], pink["tts"]["voice"])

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


class ClipLibraryTests(unittest.TestCase):
    def test_every_outfit_has_clips_and_fallback_covers_gaps(self):
        from pipeline.presenter_clips import CLIP_KINDS, KIND_FALLBACK, clip_kinds_for, clip_path, outfit_has_clips
        for pid, info in PRESENTERS.items():
            for outfit in info["outfits"]:
                oid = outfit["id"]
                self.assertTrue(outfit_has_clips(pid, oid), f"{pid}/{oid}")
                kinds = set(clip_kinds_for(pid, oid))
                self.assertIn("talking", kinds, f"{pid}/{oid}")
                for kind in CLIP_KINDS:
                    path = clip_path(pid, oid, kind)
                    if path.is_file():
                        self.assertGreater(path.stat().st_size, 10_000, path)
                        self.assertLess(path.stat().st_size, 1_200_000, path)
                    else:
                        alts = KIND_FALLBACK.get(kind, ())
                        self.assertTrue(
                            any(alt in kinds for alt in alts),
                            f"{pid}/{oid} missing {kind} with no fallback",
                        )

    def test_assign_stamps_clip_kinds_for_any_outfit(self):
        script = assign_presenter({"mode": "tutorial", "scenes": []}, {}, presenter_id=SAREE)
        self.assertEqual(script["presenter"]["outfit"], "green-gold")
        self.assertTrue(script["presenter"]["has_clips"])
        self.assertIn("talking", script["presenter"]["clip_kinds"])
        forced = assign_presenter({"mode": "tutorial", "scenes": []}, {}, presenter_id=SAREE, outfit_id="peach-green")
        self.assertEqual(forced["presenter"]["outfit"], "peach-green")
        self.assertTrue(forced["presenter"]["has_clips"])
        self.assertEqual(set(forced["presenter"]["clip_kinds"]), {"talking", "pointing", "idle", "wave"})

    def test_speaking_mask_ignores_short_gaps(self):
        from pipeline.presenter_clips import speaking_mask
        fps = 30
        env = np.zeros(30, dtype=np.float32)
        env[0:10] = 0.8
        env[12:30] = 0.8  # 2-frame (~67ms) gap, shorter than 250ms hold
        mask = speaking_mask(env, fps, hold=0.25, thresh=0.12)
        self.assertTrue(mask[10] and mask[11])
        silent = np.zeros(30, dtype=np.float32)
        silent[0:5] = 0.8
        mask2 = speaking_mask(silent, fps, hold=0.25, thresh=0.12)
        # A long trailing silence becomes idle.
        self.assertFalse(mask2[20])

    def test_clip_kind_follows_scene_and_silence(self):
        from pipeline.presenter_clips import clip_kind_at
        hook = {"id": "hook", "visual": "hook", "start": 0.0, "end": 3.0}
        step = {"id": "s1", "visual": "step", "command": "lms server start", "start": 3.0, "end": 8.0}
        recap = {"id": "recap", "visual": "recap", "start": 8.0, "end": 12.0}
        end = {"id": "end", "visual": "endcard", "start": 12.0, "end": 15.0}
        scenes = [hook, step, recap, end]
        self.assertEqual(clip_kind_at(1.0, scenes, True), "wave")
        self.assertEqual(clip_kind_at(1.0, scenes, False), "idle")
        self.assertEqual(clip_kind_at(5.0, scenes, True), "pointing")
        self.assertEqual(clip_kind_at(9.0, scenes, True), "wave")
        self.assertIsNone(clip_kind_at(13.0, scenes, True))
        talk = {"id": "s2", "visual": "step", "start": 0.0, "end": 4.0}
        self.assertEqual(clip_kind_at(1.0, [talk], True), "talking")
        doing = {"id": "s", "visual": "terminal", "narration": "Open LM Studio from the start menu.", "command": "", "start": 0.0, "end": 4.0}
        self.assertEqual(clip_kind_at(1.0, [doing], True), "pointing")

    def test_bake_loop_shortens_and_is_seamless(self):
        from pipeline.presenter_clips import bake_loop_frames, blend_frames
        frames = []
        for i in range(40):
            # A moving red bar so the seam is measurable.
            im = Image.new("RGB", (16, 16), (0, 0, 40 + i))
            frames.append(im)
        looped = bake_loop_frames(frames, fade=4)
        self.assertEqual(len(looped), 36)
        # Last frame should be very close to the frame just before the first (F[C-1] vs F[C]).
        a = np.asarray(looped[0], dtype=np.int16)
        b = np.asarray(looped[-1], dtype=np.int16)
        self.assertLess(np.abs(a - b).mean(), 8)

    def test_fit_clip_frame_soft_edge_keeps_the_interior(self):
        from pipeline.presenter_clips import fit_clip_frame
        # A solid navy plate: corners fade, the centre (and any "garment") stays opaque.
        plate = Image.new("RGB", (480, 640), (11, 26, 58))
        out = fit_clip_frame(plate, 640, feather=40)
        self.assertEqual(out.mode, "RGBA")
        self.assertEqual(out.size, (480, 640))
        self.assertLess(out.getpixel((2, 2))[3], 40)
        self.assertLess(out.getpixel((479, 2))[3], 40)
        self.assertEqual(out.getpixel((240, 320))[3], 255)
        self.assertEqual(out.getpixel((240, 320))[:3], (11, 26, 58))

    def test_fit_clip_frame_pad_feather_keeps_edge_hands_opaque(self):
        from pipeline.presenter_clips import clip_edge_pad, fit_clip_frame
        # A unique "hand" colour on the left edge must stay fully opaque after padding.
        plate = Image.new("RGB", (480, 640), (11, 26, 58))
        for y in range(300, 360):
            for x in range(0, 18):
                plate.putpixel((x, y), (220, 80, 40))
        from pipeline.presenter_clips import clip_edge_pad
        feather = 40
        pad = clip_edge_pad(feather)
        out = fit_clip_frame(plate, 640, feather=feather, pad_feather=True)
        self.assertEqual(out.size, (480 + 2 * pad, 640 + 2 * pad))
        # Original left-edge hand, now inset by the pad, is solid.
        px = out.getpixel((pad + 8, pad + 330))
        self.assertEqual(px[:3], (220, 80, 40))
        self.assertGreaterEqual(px[3], 250)
        self.assertLess(out.getpixel((2, 2))[3], 40)

    def test_short_frame_falls_back_to_still_without_clips(self):
        # clip_pack=None forces the still + bob even when the outfit has clips.
        theme = resolve_theme(ms.load_themes(ms.DEFAULT_THEMES), "TUTORIAL")
        chrome = prepare_chrome(theme, ROOT / "assets" / "logo.jpg", [])
        chrome.presenter = load_cutout(SAREE, "peach-green")
        chrome.presenter_id = SAREE
        chrome.clip_pack = None
        chrome.amplitude = np.array([0.7], dtype=np.float32)
        scene = {
            "id": "hook", "visual": "hook",
            "hook_text": "Want a local API?",
            "headline": "Want a local API?",
            "start": 0.0, "end": 3.0,
            "result": "Server running",
        }
        frame = render_scene_frame(scene, 0.8, 3.0, theme, chrome)
        self.assertEqual(frame.size, (ms.WIDTH, ms.HEIGHT))
        arr = np.asarray(frame)
        navy = np.array(BRAND_NAVY, dtype=np.int16)
        band = arr[ms.PHOTO_Y0 + 20:ms.PHOTO_Y1 - 20, SAFE_X0 + 20:SAFE_X1 - 20]
        dist = np.linalg.norm(band.astype(np.int16) - navy, axis=2)
        self.assertGreater((dist > 40).mean(), 0.05)


class OverlayPipeTests(unittest.TestCase):
    def test_overlay_does_not_leak_ffmpeg_pipes(self):
        import gc
        import warnings
        from pipeline.presenters import write_overlay_video

        cut = Image.new("RGBA", (80, 120), (200, 100, 80, 255))
        env = np.array([0.2, 0.5], dtype=np.float32)
        dest = Path("/tmp/overlay-pipe.mov")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            write_overlay_video(cut, env, dest, 0.2, fps=10, target_h=120, pack=None)
            gc.collect()
        leaks = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(leaks, [], [str(w.message) for w in leaks])
        self.assertGreater(dest.stat().st_size, 500)


if __name__ == "__main__":
    unittest.main()
