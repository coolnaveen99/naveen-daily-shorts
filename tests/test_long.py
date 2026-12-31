import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline.common import (
    IST,
    KIND_LONG,
    LONG_DAILY_CAP,
    SHORTS_DAILY_CAP,
    TOTAL_DAILY_CAP,
    can_publish,
    hold_shorts_for_longs,
    long_due,
    next_mode,
    should_spend_slot,
    today_ist,
)
from pipeline.dedup import find_duplicate, long_conflict, long_teaser_of, short_conflict
from pipeline.long_video import (
    build_long_description,
    chapter_marks,
    long_candidates,
    long_hashtags,
    presentation,
    validate_long,
)
from pipeline.tutorials import link_long_teaser, unused_topics

DOC = "Run git switch -c topic to create a branch. Use git stash list to see stashes. " * 5
TOPIC = {"id": "long-git", "title": "Git Essentials: Branch and Stash", "brand": "Git",
         "sources": ["https://git-scm.com/docs/git-switch"], "playlist": "AI Builds & Tools",
         "hashtags": ["#Git"], "category": "dev"}


def _say(n=60):
    return " ".join(["word"] * n)


def _raw(chapters=6, steps=3, cmd="git switch -c"):
    return {
        "hook": "Master Git branches and stash in ten minutes.",
        "thumb_text": "Git Stash",
        "intro": "Intro text.",
        "chapters": [{"title": f"Chapter {i}", "steps": [
            {"label": f"Step {j}", "say": _say(), "command": cmd if j == 0 else ""} for j in range(steps)]}
            for i in range(chapters)],
        "mistakes": [{"label": "Oops", "say": _say(30)}],
        "recap": _say(40),
        "hashtags": ["#Shorts", "#GitTips"],
        "tags": ["git"],
    }


def _row(day, headline, url="", kind="", video_url="", minutes_ago=None):
    row = {"date": day, "headline": headline, "source_url": url, "video_url": video_url, "kind": kind, "topic": "TUTORIAL"}
    if minutes_ago is not None:
        row["posted_at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    return row


class CapsAndScheduleTest(unittest.TestCase):
    def test_caps_are_10_shorts_plus_5_longs(self):
        self.assertEqual(SHORTS_DAILY_CAP, 10)
        self.assertEqual(LONG_DAILY_CAP, 5)
        self.assertEqual(TOTAL_DAILY_CAP, 15)
        day = today_ist()
        rows = [_row(day, f"short {i}", f"https://ex/{i}", minutes_ago=600 - i * 30) for i in range(10)]
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            ok, reason, _ = can_publish(rows=rows, state_path=state)
            self.assertFalse(ok)
            self.assertIn("Shorts", reason)
            ok, _, info = can_publish(rows=rows, state_path=state, kind=KIND_LONG)
            self.assertTrue(ok, info)
            rows.extend(_row(day, f"long {i}", kind="long", minutes_ago=400 - i * 30) for i in range(4))
            ok, _, info = can_publish(rows=rows, state_path=state, kind=KIND_LONG)
            self.assertTrue(ok, info)
            rows.append(_row(day, "long 5", kind="long", minutes_ago=40))
            ok, reason, _ = can_publish(rows=rows, state_path=state, kind=KIND_LONG)
            self.assertFalse(ok)
            self.assertIn("long", reason)

    def test_total_cap_blocks_long_after_a_heavy_day(self):
        day = today_ist()
        rows = [_row(day, f"old-cap short {i}", minutes_ago=800 - i * 30) for i in range(15)]
        ok, reason, _ = can_publish(rows=rows, skip_upload=True, kind=KIND_LONG)
        self.assertFalse(ok)
        self.assertIn("total", reason)
        rows = [_row(day, f"short {i}", minutes_ago=800 - i * 30) for i in range(10)]
        ok, _, info = can_publish(rows=rows, skip_upload=True, kind=KIND_LONG)
        self.assertTrue(ok, info)

    def test_gap_and_block_shared_by_both_kinds(self):
        day = today_ist()
        rows = [_row(day, "short", minutes_ago=10)]
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            ok, reason, _ = can_publish(rows=rows, state_path=state, kind=KIND_LONG)
            self.assertFalse(ok)
            self.assertIn("25-minute", reason)
            state.write_text(json.dumps({
                "upload_blocked_until": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(),
                "upload_block_reason": "uploadLimitExceeded"}))
            ok, reason, _ = can_publish(rows=[], state_path=state, kind=KIND_LONG)
            self.assertFalse(ok)
            self.assertIn("uploadLimitExceeded", reason)

    def test_long_due_after_0001_ist_until_daily_cap(self):
        evening = datetime(2026, 11, 23, 7, 10, tzinfo=IST)
        morning = datetime(2026, 11, 23, 0, 0, tzinfo=IST)
        self.assertFalse(long_due([], now=morning))
        self.assertTrue(hold_shorts_for_longs([], now=morning))
        self.assertTrue(long_due([], now=evening))
        one = [_row("2026-11-23", "x", kind="long")]
        self.assertTrue(long_due(one, now=evening))
        four = [_row("2026-11-23", f"x{i}", kind="long") for i in range(4)]
        self.assertTrue(long_due(four, now=evening))
        five = [_row("2026-11-23", f"x{i}", kind="long") for i in range(5)]
        self.assertFalse(long_due(five, now=evening))
        self.assertFalse(hold_shorts_for_longs(five, now=evening))
        self.assertTrue(long_due([_row("2026-11-22", "x", kind="long")], now=evening))

    def test_long_rows_do_not_shift_shorts_mix(self):
        day = "2026-11-23"
        rows = [_row(day, "a"), _row(day, "b"), _row(day, "L", kind="long")]
        self.assertEqual(next_mode(rows, day), "NEWS")


class DedupTest(unittest.TestCase):
    def test_short_blocked_within_60_days_only(self):
        today = datetime.now(IST).date()
        recent = [_row((today - timedelta(days=10)).isoformat(), "Install Ollama on Windows in 60s")]
        old = [_row((today - timedelta(days=90)).isoformat(), "Install Ollama on Windows in 60s")]
        self.assertIsNotNone(short_conflict("Install Ollama on Windows Fast", [], recent))
        self.assertIsNone(short_conflict("Install Ollama on Windows Fast", [], old))
        self.assertIsNone(short_conflict("Free Up Space on Windows (Storage Sense)", [], recent))

    def test_url_match_ignores_tracking(self):
        rows = [_row(today_ist(), "Something", "https://www.example.com/doc/?utm_source=x")]
        self.assertIsNotNone(find_duplicate("Other title", ["https://example.com/doc"], rows))

    def test_long_videos_never_repeat(self):
        rows = [_row("2025-01-01", "Ollama Full Beginner Guide: Run AI Locally", kind="long")]
        self.assertIsNotNone(long_conflict("Ollama Complete Guide: Run AI Locally on Your PC", [], rows))
        self.assertIsNone(long_conflict("Docker for Beginners: Containers and Compose", [], rows))
        # Shorts never block a long video
        self.assertIsNone(long_conflict("Ollama Guide Run AI Locally", [], [_row(today_ist(), "Run AI Locally with Ollama")]))

    def test_short_teaser_links_long_video(self):
        rows = [_row(today_ist(), "Git Essentials: Branch, Stash, Undo and Rebase", "https://git-scm.com/docs/git-stash",
                     kind="long", video_url="https://www.youtube.com/watch?v=abc")]
        topic = {"id": "git-stash", "title": "Save Work with git stash", "sources": ["https://git-scm.com/docs/git-stash"]}
        self.assertIsNotNone(long_teaser_of(topic["title"], topic["sources"], rows))
        # the long video's URL does not hide the tutorial Short from the backlog
        self.assertEqual(len(unused_topics({"topics": [topic]}, rows)), 1)
        script = link_long_teaser({"description": "Steps", "comment": "Q?"}, topic, rows)
        self.assertTrue(script["description"].startswith("Full step-by-step video: https://www.youtube.com/watch?v=abc"))
        self.assertIn("watch?v=abc", script["comment"])


class LongScriptTest(unittest.TestCase):
    def test_validate_builds_chapters_and_drops_unverified_commands(self):
        script = validate_long(_raw(), TOPIC, DOC)
        self.assertEqual(script["kind"], "long")
        self.assertEqual(len(script["chapters"]), 6)
        self.assertEqual(script["scenes"][0]["visual"], "title")
        self.assertEqual(script["scenes"][-1]["visual"], "recap")
        self.assertIn("git switch -c", script["commands"])
        self.assertNotIn("#Shorts", script["hashtags"])
        bad = _raw(cmd="git push --force-everything")
        with self.assertRaises(ValueError):
            validate_long(bad, TOPIC, DOC)

    def test_too_short_or_too_few_chapters_rejected(self):
        with self.assertRaises(ValueError):
            validate_long(_raw(chapters=3), TOPIC, DOC)
        raw = _raw()
        for ch in raw["chapters"]:
            for st in ch["steps"]:
                st["say"] = "short"
        with self.assertRaises(ValueError):
            validate_long(raw, TOPIC, DOC)

    def test_chapter_timestamps_in_description(self):
        script = validate_long(_raw(), TOPIC, DOC)
        t = 0.0
        for sc in script["scenes"]:
            sc["start"] = t
            t += 25.0
        desc = build_long_description(script, script["scenes"])
        self.assertIn("\n00:00 Intro", desc)
        self.assertIn("Chapter 0", desc)
        self.assertIn("https://git-scm.com/docs/git-switch", desc)
        self.assertNotIn("#Shorts", desc)

    def test_chapter_marks_merge_short_chapters(self):
        scenes = [{"chapter": "Intro", "start": 0}, {"chapter": "A", "start": 20}, {"chapter": "B", "start": 25},
                  {"chapter": "C", "start": 60}]
        marks = chapter_marks(scenes)
        self.assertEqual([m[1] for m in marks], ["Intro", "B", "C"])

    def test_presentation_varies_by_topic(self):
        seen = {(presentation(f"t{i}")["layout"], presentation(f"t{i}")["intro_line"]) for i in range(12)}
        self.assertGreater(len(seen), 3)
        self.assertEqual(presentation("x"), presentation("x"))

    def test_long_candidates_skip_used_and_rotate_category(self):
        data = {"topics": [
            {"id": "a", "title": "Docker Containers for Beginners", "category": "dev", "used": True, "used_date": "2026-11-20", "sources": ["https://d/1"]},
            {"id": "b", "title": "Python Setup Done Right", "category": "dev", "sources": ["https://p/1"]},
            {"id": "c", "title": "Excel Lookup Masterclass", "category": "office", "sources": ["https://e/1"]},
            {"id": "d", "title": "Docker Containers Beginner Guide", "category": "dev", "sources": ["https://d/2"]},
        ]}
        ids = [t["id"] for t in long_candidates(data, [])]
        self.assertEqual(ids, ["c", "b"])

    def test_long_candidates_prefer_open_llm_when_gaming_paused(self):
        data = {"topics": [
            {"id": "pc", "title": "Windows Terminal Setup", "category": "pc", "sources": ["https://p/1"]},
            {"id": "llm", "title": "vLLM OpenAI-Compatible Server", "category": "local-ai", "sources": ["https://v/1"]},
            {"id": "dev", "title": "FastAPI Path Params", "category": "dev", "sources": ["https://f/1"]},
        ]}
        ids = [t["id"] for t in long_candidates(data, [])]
        self.assertEqual(ids[0], "llm")

    def test_long_hashtags(self):
        tags = long_hashtags(["#Shorts", "#Git"], ["git"])
        self.assertEqual(tags, ["#Git", "#NaveenDaily"])

    def test_backlog_file_is_valid(self):
        data = json.loads(Path("data/long_topics.json").read_text())
        ids = [t["id"] for t in data["topics"]]
        self.assertGreaterEqual(len(ids), 60)
        self.assertEqual(len(ids), len(set(ids)))
        for t in data["topics"]:
            self.assertTrue(t["sources"] and all(u.startswith("https://") for u in t["sources"]))
        titles = [t["title"] for t in data["topics"]]
        for i, a in enumerate(titles):
            rows = [{"headline": b, "kind": "long", "date": "2026-01-01"} for b in titles[:i]]
            self.assertIsNone(long_conflict(a, [], rows), a)


class RendererHelpersTest(unittest.TestCase):
    def test_caption_events_and_ass(self):
        import make_long

        scenes = [{"start": 10.0, "words": [{"text": f"w{i}", "start": i * 0.3, "end": i * 0.3 + 0.25} for i in range(20)]}]
        events = make_long.caption_events(scenes)
        self.assertEqual(len(events), 3)
        self.assertAlmostEqual(events[0][0], 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.ass"
            make_long.write_ass(path, events, "#FFB300")
            text = path.read_text()
            self.assertIn("PlayResX: 1920", text)
            self.assertIn("Dialogue: 0,0:00:10.00", text)


    def test_overlay_chunk_ranges_cover_the_timeline(self):
        import make_long
        self.assertEqual(make_long.overlay_chunk_ranges(50, 20), [(0.0, 20.0), (20.0, 20.0), (40.0, 10.0)])
        self.assertEqual(make_long.overlay_chunk_ranges(20, 20), [(0.0, 20.0)])
        self.assertEqual(make_long.overlay_chunk_ranges(20.5, 20), [(0.0, 20.0), (20.0, 0.5)])
        self.assertEqual(make_long.overlay_chunk_ranges(0, 20), [(0.0, 0.0)])
        spans = make_long.overlay_chunk_ranges(610, 20)
        self.assertEqual(len(spans), 31)
        self.assertAlmostEqual(sum(length for _, length in spans), 610)

    def test_padded_overlay_fits_in_the_reserved_column(self):
        import make_long
        from pipeline.presenters import overlay_canvas_size
        ow, oh = overlay_canvas_size(make_long.OVERLAY_TARGET_H, pad_feather=True)
        self.assertLessEqual(ow + 24, make_long.PRESENTER_RESERVE)
        ox, oy = make_long.overlay_position("sidebar-left", ow, oh)
        # Overlay stays in the right column and above the caption zone.
        self.assertGreaterEqual(ox, make_long.W - make_long.PRESENTER_RESERVE)
        self.assertLessEqual(ox + ow, make_long.W)
        self.assertLessEqual(oy + oh, make_long.H - make_long.CAPTION_ZONE + 8)
        # Step typography still has a readable width.
        cx = 560 + 90
        cw = (make_long.W - make_long.PRESENTER_RESERVE) - cx
        self.assertGreaterEqual(cw, 480)


    def test_title_and_recap_stay_out_of_the_presenter_column(self):
        """Intro/recap typography must not sit under a left- or right-side host."""
        import numpy as np
        import make_long
        from pipeline.presenters import overlay_canvas_size

        title = "UFW Firewall on Ubuntu: Allow, Deny and Status"
        palette = {"bg": "#0B0F1A", "accent": "#00B8D4", "accent2": "#FFAB40"}
        chapters = ["Allow incoming ports", "Deny outgoing traffic", "Check status"]
        ow, oh = overlay_canvas_size(make_long.OVERLAY_TARGET_H, pad_feather=True)
        for layout in ("sidebar-left", "sidebar-right", "card-bottom"):
            ox, oy = make_long.overlay_position(layout, ow, oh)
            px0, _, px1, _ = make_long.typography_panel(layout, 0, make_long.H)
            self.assertFalse(px1 > ox and px0 < ox + ow, f"{layout} typography intersects overlay")
            self.assertGreaterEqual(px1 - px0, 700, layout)
            script = {"presentation": {"layout": layout, "palette": palette}}
            for visual, scene in (
                ("title", {"visual": "title", "headline": title}),
                ("recap", {"visual": "recap", "bullets": chapters}),
            ):
                im = make_long.render_slide(scene, script, chapters, logo=None, cache={})
                crop = np.asarray(im.crop((ox, oy, ox + ow, oy + oh)))
                white = (crop[:, :, 0] > 200) & (crop[:, :, 1] > 200) & (crop[:, :, 2] > 200)
                self.assertEqual(int(white.sum()), 0, f"{visual} {layout}: white text in presenter column")
                content = np.asarray(im.crop((px0, 260, px1, 820)))
                content_white = (content[:, :, 0] > 200) & (content[:, :, 1] > 200) & (content[:, :, 2] > 200)
                self.assertGreater(int(content_white.sum()), 400, f"{visual} {layout}: title text missing from content column")

    def test_chunked_overlay_mux_keeps_alpha_and_duration(self):

        """A hand sitting on the clip edge stays visible; the plate is not a black box."""
        import numpy as np
        from PIL import Image
        import make_long
        from pipeline.presenters import overlay_canvas_size

        duration = 2.4
        chunk_s = 1.0
        fps = make_long.FPS
        # Navy slide with a magenta field so a black plate would be obvious.
        slide = Image.new("RGB", (make_long.W, make_long.H), (10, 17, 40))
        # Unique hand colour on the LEFT edge of a navy clip plate.
        plate = Image.new("RGB", (480, 640), (11, 26, 58))
        for y in range(280, 400):
            for x in range(0, 24):
                plate.putpixel((x, y), (230, 70, 40))
        env = np.zeros(int(duration * fps) + 1, dtype=np.float32)
        from pipeline.presenter_clips import Clip, ClipPack, _jpeg_bytes
        talking = Clip(kind="talking", fps=fps)
        talking.encoded = [_jpeg_bytes(plate)] * 8
        pack = ClipPack("test", "edge-hand", clips={"talking": talking})
        kinds = ["talking"] * (int(duration * fps) + 2)
        cut = plate.convert("RGBA")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            slide.save(work / "slide-000.png")
            (work / "slides.txt").write_text(
                "file 'slide-000.png'\nduration {0:.3f}\nfile 'slide-000.png'\n".format(duration)
            )
            slides = make_long.encode_slides_video(work, duration)
            ow, oh = overlay_canvas_size(make_long.OVERLAY_TARGET_H, pad_feather=True)
            ox, oy = make_long.overlay_position("sidebar-left", ow, oh)
            body = make_long.mux_presenter_chunks(
                work, slides, total=duration, ox=ox, oy=oy,
                cut=cut, env=env, pack=pack, scenes=[], seed=0,
                target_h=make_long.OVERLAY_TARGET_H, kinds=kinds,
                chunk_s=chunk_s, pad_feather=True,
            )

            self.assertTrue(body.is_file())
            # Two 1.0s chunks + a 0.4s chunk.
            self.assertEqual(len(list((work / "mux-parts").glob("part-*.mp4"))), 3)
            # qtrle intermediates must be deleted after each chunk.
            self.assertEqual(list((work / "mux-parts").glob("ov-*.mov")), [])
            frame_path = work / "frame.png"
            make_long._ffmpeg([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-ss", "0.8", "-i", str(body), "-frames:v", "1", "-update", "1",
                str(frame_path),
            ])
            frame = Image.open(frame_path).convert("RGB")
            self.assertEqual(frame.size, (make_long.W, make_long.H))
            # Canvas corners stay brand navy, not black (alpha was preserved).
            for pt in ((8, 8), (1911, 8), (8, 1071), (1911, 1071)):
                r, g, b = frame.getpixel(pt)
                self.assertLess(abs(r - 10) + abs(g - 17) + abs(b - 40), 30, pt)
            # Search the reserved column for the orange hand; it must not be faded away.
            col = frame.crop((ox, oy, ox + ow, oy + oh))
            arr = np.asarray(col)
            orange = (arr[:, :, 0] > 160) & (arr[:, :, 1] < 120) & (arr[:, :, 2] < 90)
            self.assertGreater(int(orange.sum()), 200, "edge hand was cropped or faded")

    def test_thumbnail_soft_skips_on_error(self):
        from pipeline.upload import set_custom_thumbnail

        class Boom:
            def thumbnails(self):
                raise RuntimeError("403 forbidden")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.jpg"
            p.write_bytes(b"x")
            self.assertFalse(set_custom_thumbnail(Boom(), "vid", p))


if __name__ == "__main__":
    unittest.main()


class SlotCheckTest(unittest.TestCase):
    def _state(self, tmp, **payload):
        path = Path(tmp) / "state.json"
        path.write_text("{}" if not payload else __import__("json").dumps(payload))
        return path

    def test_skips_before_start_and_runs_at_0001_ist(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            for before in (
                datetime(2027, 1, 1, 0, 0, tzinfo=IST),
                datetime(2027, 1, 2, 0, 0, tzinfo=IST),
            ):
                run, _ = should_spend_slot(now=before, rows=[], state_path=state)
                self.assertFalse(run)
            from pipeline.common import publishing_started
            self.assertFalse(publishing_started(datetime(2026, 12, 31, 23, 59, tzinfo=IST)))
            self.assertFalse(publishing_started(datetime(2027, 1, 1, 0, 0, tzinfo=IST)))
            self.assertTrue(publishing_started(datetime(2027, 1, 1, 0, 1, tzinfo=IST)))
            start = datetime(2027, 1, 1, 0, 1, tzinfo=IST)
            run, reason = should_spend_slot(now=start, rows=[], state_path=state)
            self.assertTrue(run)
            self.assertIn("long", reason)

    def test_runs_when_a_long_slot_is_open(self):
        at = datetime(2026, 12, 1, 7, 10, tzinfo=IST)
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            run, reason = should_spend_slot(now=at, rows=[], state_path=state)
            self.assertTrue(run)
            self.assertIn("long", reason)

    def test_skips_gap_and_holds_shorts_until_6pm(self):
        at = datetime(2026, 12, 1, 8, 40, tzinfo=IST)
        day = "2026-12-01"
        rows = [_row(day, "long 1", kind="long")]
        rows[0]["posted_at"] = (at - timedelta(minutes=10)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            run, reason = should_spend_slot(now=at, rows=rows, state_path=state)
            self.assertFalse(run)
            self.assertIn("holding Shorts", reason)
            self.assertIn("25-minute", reason)

    def test_after_6pm_gap_still_skips_shorts_fallback(self):
        at = datetime(2026, 12, 1, 18, 10, tzinfo=IST)
        day = "2026-12-01"
        rows = [_row(day, "long 1", kind="long")]
        rows[0]["posted_at"] = (at - timedelta(minutes=10)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            run, reason = should_spend_slot(now=at, rows=rows, state_path=state)
            self.assertFalse(run)
            self.assertIn("25-minute", reason)

    def test_skips_when_daily_total_cap_reached(self):
        at = datetime.now(IST).replace(hour=20, minute=40, second=0, microsecond=0)
        day = today_ist()
        rows = [_row(day, f"long {i}", kind="long", minutes_ago=400 - i * 30) for i in range(5)]
        rows += [_row(day, f"short {i}", minutes_ago=200 - i * 30) for i in range(10)]
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            run, reason = should_spend_slot(now=at, rows=rows, state_path=state)
            self.assertFalse(run, reason)
            self.assertTrue("cap" in reason or "total" in reason or "Shorts" in reason, reason)

    def test_skip_upload_still_runs_when_gap_would_block(self):
        at = datetime(2026, 12, 1, 8, 40, tzinfo=IST)
        day = "2026-12-01"
        rows = [_row(day, "long 1", kind="long")]
        rows[0]["posted_at"] = (at - timedelta(minutes=10)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            state = self._state(tmp)
            run, reason = should_spend_slot(
                now=at, rows=rows, state_path=state, skip_upload=True,
            )
            self.assertTrue(run, reason)
