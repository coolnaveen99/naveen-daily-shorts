import json
import tempfile
import unittest
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from pipeline import common, docfetch, long_video, run


class LongFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "long_topics.json"
        self.topics = [
            {"id": "bad", "title": "Draw Charts with Matplotlib", "category": "data",
             "sources": ["https://example.org/bad"], "used": False},
            {"id": "good", "title": "Study using Anki Flashcards", "category": "productivity",
             "sources": ["https://example.org/good"], "used": False},
        ]
        long_video.save_long_backlog({"topics": self.topics}, self.path)

    def topics_now(self):
        return {t["id"]: t for t in long_video.load_long_backlog(self.path)["topics"]}

    def test_failed_docs_are_deferred_then_retired(self):
        fetched = []

        def fetch(url, **kwargs):
            fetched.append(url)
            raise docfetch.DocFetchError("unavailable")

        for _ in range(3):
            with self.assertRaises(long_video.SkipLong):
                long_video.pick_long(path=self.path, fetch=fetch, write_fn=lambda p: {}, rows=[])
            count = len(fetched)
            with self.assertRaises(long_video.SkipLong):
                long_video.pick_long(path=self.path, fetch=fetch, write_fn=lambda p: {}, rows=[])
            self.assertEqual(len(fetched), count)
            data = long_video.load_long_backlog(self.path)
            for t in data["topics"]:
                t["retry_after"] = (common.now_utc() - timedelta(minutes=1)).isoformat()
            long_video.save_long_backlog(data, self.path)

        self.assertTrue(all(t.get("skipped") for t in self.topics_now().values()))
        self.assertEqual(long_video.long_candidates(long_video.load_long_backlog(self.path), []), [])

    def test_bad_docs_do_not_hide_next_topic(self):
        from test_long import DOC, _raw

        def fetch(url, **kwargs):
            if url.endswith("/bad"):
                raise docfetch.DocFetchError("unavailable")
            return DOC

        with patch.object(long_video, "resolve_logo", return_value=None), \
             patch.object(long_video, "attach_backgrounds", side_effect=lambda s, **k: s), \
             patch("pipeline.presenters.assign_presenter", side_effect=lambda s, *a, **k: s), \
             patch("pipeline.common.load_state", return_value={}):
            script = long_video.pick_long(path=self.path, fetch=fetch, write_fn=lambda p: _raw(), rows=[])
        self.assertEqual(script["long_topic_id"], "good")
        ids = [t["id"] for t in long_video.long_candidates(long_video.load_long_backlog(self.path), [])]
        self.assertEqual(ids, ["good"])
        later = common.now_utc() + timedelta(hours=7)
        with patch.object(long_video, "now_utc", return_value=later):
            ids = [t["id"] for t in long_video.long_candidates(long_video.load_long_backlog(self.path), [])]
        self.assertEqual(ids, ["good", "bad"])

    def test_model_error_defers_topic(self):
        def write(_):
            raise RuntimeError("service unavailable")
        with self.assertRaises(long_video.SkipLong):
            long_video.pick_long(path=self.path, fetch=lambda *a, **k: "docs " * 200, write_fn=write, rows=[])
        t = next(t for t in self.topics_now().values() if t.get("retry_after"))
        self.assertFalse(t.get("skipped"))

    def run_main(self, *, longs=0, shorts=0, gap=False, fail_long=True):
        day = common.today_ist()
        rows = [{"date": day, "kind": "long"} for _ in range(longs)]
        rows += [{"date": day, "kind": "short"} for _ in range(shorts)]
        state = self.root / "state.json"
        if gap:
            state.write_text(json.dumps({"last_posted_at": common.now_utc().isoformat()}))
        real_can = common.can_publish

        def can(**kw):
            return real_can(state_path=state, **kw)

        short = {"slug": "short", "title": "Short", "topic": "AI", "source_url": "https://example.org/s"}
        with ExitStack() as st:
            st.enter_context(patch.object(common, "publishing_started", return_value=True))
            st.enter_context(patch.object(run, "read_posted", return_value=rows))
            st.enter_context(patch.object(run, "hold_shorts_for_longs", return_value=longs < 5))
            st.enter_context(patch.object(run, "long_due", return_value=longs < 5))
            st.enter_context(patch.object(run, "can_publish", side_effect=can))
            if fail_long:
                pick = st.enter_context(patch.object(long_video, "pick_long", side_effect=long_video.SkipLong("none")))
            else:
                pick = st.enter_context(patch.object(long_video, "pick_long", return_value={
                    "slug": "long", "title": "Long", "long_topic_id": "good", "kind": "long"}))
            choose = st.enter_context(patch.object(run, "choose_script", return_value=short))
            st.enter_context(patch.object(run, "WORK_DIR", self.root))
            st.enter_context(patch.object(run, "OUT_DIR", self.root))
            st.enter_context(patch.object(run, "_ensure_and_write_presenter", side_effect=lambda s, *a, **k: s))
            st.enter_context(patch.object(run, "_persist_presenter"))
            rs = st.enter_context(patch.object(run, "render_short", return_value=self.root / "short.mp4"))
            rl = st.enter_context(patch.object(run, "render_long", return_value={
                "mp4": str(self.root / "long.mp4"), "duration": 600, "size_mb": 1, "scenes": []}))
            st.enter_context(patch.object(long_video, "build_long_description", return_value=""))
            up = st.enter_context(patch.object(run, "upload_short", return_value={"video_url": "https://example.org/v"}))
            st.enter_context(patch.object(long_video, "mark_long_used", return_value=1))
            self.assertEqual(run.main(["--mode", "auto"]), 0)
            return pick.call_count, choose.call_count, rl.call_count, rs.call_count, up.call_count

    def test_failed_long_uploads_short_in_same_run(self):
        self.assertEqual(self.run_main(), (1, 1, 0, 1, 1))

    def test_successful_long_has_priority(self):
        self.assertEqual(self.run_main(longs=4, fail_long=False), (1, 0, 1, 0, 1))

    def test_shorts_after_five_longs(self):
        self.assertEqual(self.run_main(longs=5), (0, 1, 0, 1, 1))

    def test_fallback_respects_short_cap(self):
        self.assertEqual(self.run_main(shorts=10), (1, 0, 0, 0, 0))

    def test_gap_prevents_any_upload(self):
        self.assertEqual(self.run_main(gap=True), (0, 0, 0, 0, 0))

    def test_doc_fetch_uses_browser_user_agent(self):
        seen = []
        class Response:
            status = 200
            headers = {"Content-Type": "text/plain"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b"documentation " * 100
        def opener(req, timeout):
            seen.append(req.get_header("User-agent"))
            return Response()
        docfetch.fetch_doc_text("https://example.org", opener=opener)
        self.assertTrue(seen[0].startswith("Mozilla/5.0"))
        self.assertTrue(seen[0].endswith("Safari/537.36"))
