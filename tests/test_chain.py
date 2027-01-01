import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from pipeline import chain, common


def rows(longs=1, shorts=0, day="2027-01-01", posted="2027-01-01T10:00:00+00:00"):
    result = []
    for kind, count in (("long", longs), ("short", shorts)):
        for i in range(count):
            result.append({"date": day, "kind": kind, "video_url": f"{kind}-{i}", "posted_at": posted})
    return result


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = datetime.fromisoformat("2027-01-01T10:10:00+00:00")
        self.rows = rows()
        self.state = {}
        self.runs = []
        self.steps = {}
        self.active = []
        self.sleeps = []
        self.dispatched = 0
        env = {
            "GITHUB_REPOSITORY": "coolnaveen99/naveen-daily-shorts",
            "GITHUB_RUN_ID": "100",
            "CHAIN_FAILED": "false",
            "CHAIN_ATTEMPTED": "true",
            "CHAIN_PERSIST": "success",
            "CHAIN_STOP_FILE": str(Path(self.tmp.name) / "stop"),
            "CHAIN_BEFORE_FILE": str(Path(self.tmp.name) / "before.csv"),
            "GITHUB_OUTPUT": str(Path(self.tmp.name) / "output"),
        }
        Path(env["CHAIN_BEFORE_FILE"]).write_text("date,kind,video_url,posted_at" + chr(10))

        def sleep(seconds):
            self.sleeps.append(seconds)
            self.now += timedelta(seconds=seconds)

        def dispatch(_):
            self.dispatched += 1

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for p in (
            patch.dict(os.environ, env),
            patch.object(common, "now_utc", side_effect=lambda: self.now),
            patch.object(common, "longs_are_paused", return_value=False),
            patch.object(chain, "read_remote", side_effect=lambda: (self.rows, self.state)),
            patch.object(chain.time, "sleep", side_effect=sleep),
            patch.object(chain.GitHub, "recent", side_effect=lambda: self.runs),
            patch.object(chain.GitHub, "others_active", side_effect=lambda: self.active),
            patch.object(chain.GitHub, "steps", side_effect=lambda rid: self.steps.get(rid, [])),
            patch.object(chain.GitHub, "dispatch", autospec=True, side_effect=dispatch),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            stack.enter_context(p)

    def previous(self, rid, conclusion, attempted="success", title="Naveen Daily Shorts", extra=None):
        self.runs.append({
            "id": rid, "status": "completed", "conclusion": conclusion,
            "created_at": "2027-01-01T09:00:00+00:00", "display_title": title,
        })
        self.steps[rid] = [{"name": chain.RUN_STEP, "conclusion": attempted}] + (extra or [])

    def test_waits_for_gap_then_dispatches(self):
        self.assertEqual(chain.main(), 0)
        self.assertEqual(self.dispatched, 1)
        self.assertEqual(sum(self.sleeps), 15 * 60 + 15)

    def test_stops_when_both_caps_reached(self):
        self.rows = rows(5, 10)
        chain.main()
        self.assertEqual(self.dispatched, 0)
        self.assertEqual(self.sleeps, [])

    def test_continues_to_shorts_after_long_cap(self):
        self.rows = rows(5, 3)
        chain.main()
        self.assertEqual(self.dispatched, 1)

    def test_new_ist_day_has_new_caps(self):
        self.now = datetime.fromisoformat("2027-01-01T18:40:00+00:00")
        self.rows = rows(5, 10)
        chain.main()
        self.assertEqual(self.dispatched, 1)

    def test_midnight_waits_until_start_minute(self):
        self.now = datetime.fromisoformat("2027-01-01T18:30:20+00:00")
        self.rows = rows(4, 10, day="2027-01-01", posted="2027-01-01T18:10:00+00:00")
        chain.main()
        self.assertEqual(self.dispatched, 1)
        self.assertGreaterEqual(self.now, datetime.fromisoformat("2027-01-02T00:01:00+05:30"))

    def test_other_active_run_prevents_dispatch(self):
        self.active = [{"id": 101, "display_title": "Naveen Daily Shorts"}]
        chain.main()
        self.assertEqual(self.dispatched, 0)

    def test_render_only_handoff(self):
        self.active = [{"id": 101, "display_title": chain.RENDER_ONLY_TITLE}]
        chain.main()
        self.assertEqual(self.dispatched, 0)
        self.assertIn("handoff=true", Path(os.environ["GITHUB_OUTPUT"]).read_text())
        self.previous(99, "success", extra=[{"name": chain.HANDOFF_STEP, "conclusion": "success"}])
        self.assertTrue(chain.handoff_exists(chain.GitHub("x/y", 100)))

    def test_skipped_topics_without_upload_continue_with_delay(self):
        self.now += timedelta(hours=1)
        os.environ["CHAIN_ATTEMPTED"] = "true"
        Path(os.environ["CHAIN_BEFORE_FILE"]).write_text(
            chr(10).join(["date,kind,video_url,posted_at", "2027-01-01,long,long-0,2027-01-01T10:00:00+00:00", ""]))
        chain.main()
        self.assertEqual(self.dispatched, 1)
        self.assertEqual(sum(self.sleeps), 25 * 60)

    def test_failure_retries_before_limit(self):
        os.environ["CHAIN_FAILED"] = "true"
        self.previous(99, "failure", "failure")
        chain.main()
        self.assertEqual(self.dispatched, 1)

    def test_three_failures_stop_despite_noop_and_key_check(self):
        os.environ["CHAIN_FAILED"] = "true"
        self.previous(99, "success", "skipped")
        self.previous(98, "failure", "failure")
        self.previous(97, "success", "skipped", title=chain.KEY_CHECK_TITLE)
        self.previous(96, "failure", "failure")
        chain.main()
        self.assertEqual(self.dispatched, 0)

    def test_success_resets_failure_streak(self):
        os.environ["CHAIN_FAILED"] = "true"
        self.previous(99, "success")
        self.previous(98, "failure", "failure")
        self.previous(97, "failure", "failure")
        chain.main()
        self.assertEqual(self.dispatched, 1)

    def test_credential_failure_stops_immediately(self):
        os.environ["CHAIN_FAILED"] = "true"
        chain.record_exception(SystemExit("YouTube refresh token expired - re-run tools/get_refresh_token.py"))
        self.assertFalse(Path(os.environ["CHAIN_STOP_FILE"]).exists())
        chain.record_exception(RuntimeError("invalid_grant"))
        chain.main()
        self.assertEqual(self.dispatched, 0)
        self.assertIn("credential_stop=true", Path(os.environ["GITHUB_OUTPUT"]).read_text())

    def test_noop_does_not_restart_after_credential_failure(self):
        os.environ["CHAIN_ATTEMPTED"] = "false"
        self.previous(99, "failure", "skipped",
                      extra=[{"name": chain.STOP_STEP, "conclusion": "success"}])
        chain.main()
        self.assertEqual(self.dispatched, 0)

    def test_unsaved_data_stops(self):
        os.environ["CHAIN_PERSIST"] = "failure"
        chain.main()
        self.assertEqual(self.dispatched, 0)

    def test_youtube_quota_stops(self):
        self.state = {"upload_blocked_until": "2027-01-01T20:00:00+00:00"}
        chain.main()
        self.assertEqual(self.dispatched, 0)


class ActiveRunsTests(unittest.TestCase):
    def test_excludes_self_and_read_only_key_checks(self):
        gh = chain.GitHub("x/y", 100)
        data = {"workflow_runs": [
            {"id": 100, "display_title": "Naveen Daily Shorts"},
            {"id": 101, "display_title": chain.KEY_CHECK_TITLE},
            {"id": 102, "display_title": "Naveen Daily Shorts"},
        ]}
        with patch.object(gh, "get", return_value=data):
            self.assertEqual([r["id"] for r in gh.others_active()], [102])
