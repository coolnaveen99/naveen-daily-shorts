#!/usr/bin/env python3
"""Unit tests for skip gates, title dedupe, Gemini failover and YouTube backoff."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.common import (  # noqa: E402
    already_posted,
    can_publish,
    last_posted_at,
    normalize_url,
    record_last_post,
    set_upload_blocked,
    titles_similar,
    upload_blocked_until,
)
from pipeline.pick_story import generate_script  # noqa: E402
from pipeline.upload import (  # noqa: E402
    TOKEN_EXPIRED_MSG,
    TokenExpiredError,
    UploadTemporarilyBlocked,
    blocked_reason,
    http_error_reasons,
    is_invalid_grant,
    raise_for_youtube_error,
)


def _http_error(status: int, reason: str, message: str = "") -> Exception:
    class FakeResp:
        def __init__(self, status: int):
            self.status = status

    class FakeHttpError(Exception):
        def __init__(self):
            self.resp = FakeResp(status)
            payload = {
                "error": {
                    "code": status,
                    "message": message or reason,
                    "errors": [{"reason": reason, "message": message or reason}],
                }
            }
            self.content = json.dumps(payload).encode("utf-8")
            self.error_details = [{"reason": reason}]
            super().__init__(f"HttpError {status} {reason}")

    return FakeHttpError()


class DedupeTests(unittest.TestCase):
    def test_normalize_url_strips_tracking_and_www(self):
        raw = "https://www.TechCrunch.com/2026/11/18/humyn-labs/?utm_source=rss&utm_medium=feed#comments"
        self.assertEqual(
            normalize_url(raw),
            "https://techcrunch.com/2026/11/18/humyn-labs",
        )
        self.assertEqual(
            normalize_url("https://techcrunch.com/2026/11/18/humyn-labs/"),
            normalize_url(raw),
        )

    def test_already_posted_matches_url_or_similar_title(self):
        rows = [
            {
                "source_url": "https://example.com/story?utm_source=rss",
                "headline": "Microsoft unveils Copilot Workspaces and Code 2 models at Ignite 2026",
            }
        ]
        self.assertTrue(
            already_posted(rows, "https://www.example.com/story", "A completely different headline")
        )
        self.assertTrue(
            already_posted(
                rows,
                "https://other.example/new",
                "Microsoft unveils Copilot Workspaces and Code 2 models at Ignite 2026 #Shorts",
            )
        )
        self.assertTrue(
            already_posted(
                rows,
                "https://other.example/new",
                "Microsoft unveils Copilot Workspaces and Code 2 coding models at Ignite 2026",
            )
        )
        self.assertFalse(
            already_posted(rows, "https://other.example/new", "NASA launches a new Mars rover")
        )

    def test_short_unrelated_titles_are_not_false_positives(self):
        self.assertFalse(titles_similar("AI", "Microsoft unveils AI tools at Ignite"))
        self.assertFalse(titles_similar("New update", "NASA shares a new update from Mars"))


class StateAndSkipTests(unittest.TestCase):
    def test_upload_block_skips_until_expiry(self):
        now = datetime(2026, 11, 19, 5, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            until = set_upload_blocked("uploadLimitExceeded", hours=12, path=path, now=now)
            self.assertEqual(until, now + timedelta(hours=12))
            self.assertEqual(upload_blocked_until(path=path, now=now), until)
            ok, reason, _ = can_publish(rows=[], skip_upload=False, now=now + timedelta(hours=1), state_path=path)
            self.assertFalse(ok)
            self.assertIn("uploadLimitExceeded", reason)
            self.assertIsNone(upload_blocked_until(path=path, now=now + timedelta(hours=12)))
            ok, _, _ = can_publish(rows=[], skip_upload=False, now=now + timedelta(hours=12), state_path=path)
            self.assertTrue(ok)

    def test_skip_upload_ignores_block_and_gap(self):
        now = datetime(2026, 11, 19, 5, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            set_upload_blocked("quotaExceeded", hours=12, path=path, now=now)
            record_last_post(now, path=path)
            ok, reason, _ = can_publish(rows=[], skip_upload=True, now=now, state_path=path)
            self.assertTrue(ok)
            self.assertEqual(reason, "skip_upload")

    def test_daily_cap_still_blocks_skip_upload(self):
        day = __import__("pipeline.common", fromlist=["today_ist"]).today_ist()
        rows = [{"date": day, "headline": f"story {i}", "source_url": f"https://ex/{i}"} for i in range(10)]
        ok, reason, info = can_publish(rows=rows, skip_upload=True)
        self.assertFalse(ok)
        self.assertIn("daily cap", reason)
        self.assertEqual(info["count"], 10)

    def test_min_gap_since_last_post(self):
        now = datetime(2026, 11, 19, 5, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            rows = [{"date": "2026-11-19", "headline": "Earlier Short", "posted_at": now.isoformat()}]
            ok, reason, _ = can_publish(rows=rows, skip_upload=False, now=now + timedelta(minutes=10), state_path=path)
            self.assertFalse(ok)
            self.assertIn("25-minute gap", reason)
            ok, _, _ = can_publish(rows=rows, skip_upload=False, now=now + timedelta(minutes=25), state_path=path)
            self.assertTrue(ok)
            self.assertEqual(last_posted_at(rows, state_path=path), now)


class YouTubeErrorTests(unittest.TestCase):
    def test_parses_upload_limit_and_quota(self):
        limit = _http_error(400, "uploadLimitExceeded", "The user has exceeded the number of videos they may upload.")
        quota = _http_error(403, "quotaExceeded", "The request cannot be completed because you have exceeded your quota.")
        self.assertIn("uploadLimitExceeded", http_error_reasons(limit))
        self.assertEqual(blocked_reason(limit), "uploadLimitExceeded")
        self.assertEqual(blocked_reason(quota), "quotaExceeded")

    def test_upload_limit_writes_state_and_is_soft(self):
        now_prefix = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            exc = _http_error(400, "uploadLimitExceeded")
            with self.assertRaises(UploadTemporarilyBlocked) as ctx:
                raise_for_youtube_error(exc, state_path=path)
            self.assertEqual(ctx.exception.reason, "uploadLimitExceeded")
            self.assertGreaterEqual(ctx.exception.until, now_prefix + timedelta(hours=11))
            self.assertTrue(path.exists())
            self.assertIn("uploadLimitExceeded", path.read_text(encoding="utf-8"))

    def test_invalid_grant_fails_loudly(self):
        exc = Refreshish("invalid_grant: Token has been expired or revoked.")
        self.assertTrue(is_invalid_grant(exc))
        with self.assertRaises(TokenExpiredError) as ctx:
            raise_for_youtube_error(exc)
        self.assertEqual(str(ctx.exception), TOKEN_EXPIRED_MSG)
        self.assertEqual(ctx.exception.code, TOKEN_EXPIRED_MSG)


class Refreshish(Exception):
    pass


class GeminiFailoverTests(unittest.TestCase):
    def setUp(self):
        self.sleep_patch = patch("pipeline.pick_story.time.sleep", return_value=None)
        self.sleep_patch.start()

    def tearDown(self):
        self.sleep_patch.stop()

    def test_two_tries_then_next_model(self):
        calls: list[str] = []

        def generate(model: str):
            calls.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("503 unavailable: high demand")
            if model == "gemini-3.5-flash" and calls.count(model) == 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return DummyResponse("ok from " + model)

        result, used = generate_script(
            client=None,
            prompt="hello",
            models=["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite"],
            tries_per_model=2,
            generate_fn=generate,
            list_fn=lambda exclude: [],
        )
        self.assertEqual(used, "gemini-3.5-flash")
        self.assertEqual(result.text, "ok from gemini-3.5-flash")
        self.assertEqual(
            calls,
            ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash"],
        )

    def test_missing_model_fails_over_immediately(self):
        calls: list[str] = []

        def generate(model: str):
            calls.append(model)
            if model == "gemini-3.8-flash":
                err = RuntimeError("404 model not found")
                err.status_code = 404
                raise err
            return DummyResponse("ok")

        _, used = generate_script(
            client=None,
            prompt="hello",
            models=["gemini-3.8-flash", "gemini-3.1-flash-lite"],
            tries_per_model=2,
            generate_fn=generate,
            list_fn=lambda exclude: [],
        )
        self.assertEqual(used, "gemini-3.1-flash-lite")
        self.assertEqual(calls, ["gemini-3.8-flash", "gemini-3.1-flash-lite"])

    def test_list_models_fallback(self):
        def generate(model: str):
            if model != "gemini-2.0-flash":
                raise RuntimeError("503 overloaded")
            return DummyResponse("listed")

        result, used = generate_script(
            client=None,
            prompt="hello",
            models=["gemini-3.8-flash"],
            tries_per_model=1,
            generate_fn=generate,
            list_fn=lambda exclude: ["gemini-2.0-flash"],
        )
        self.assertEqual(used, "gemini-2.0-flash")
        self.assertEqual(result.text, "listed")


class DummyResponse:
    def __init__(self, text: str):
        self.text = text


class ResumableBackoffTests(unittest.TestCase):
    def test_retries_5xx_then_succeeds(self):
        from pipeline.upload import _resumable_upload

        class Transient(Exception):
            def __init__(self, status: int):
                self.resp = type("R", (), {"status": status})()
                self.content = b'{"error":{"errors":[{"reason":"backendError"}]}}'
                super().__init__(f"HTTP {status}")

        # HttpError is the type caught; patch by subclassing it at runtime is
        # heavy, so we drive the helper through a tiny fake request plus the
        # real HttpError class.
        from googleapiclient.errors import HttpError

        attempts = {"n": 0}

        class Resp:
            def __init__(self, status: int, reason: bytes = b"ok"):
                self.status = status
                self.reason = reason

        def next_chunk():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise HttpError(Resp(503, b"unavailable"), b'{"error":{"message":"backend"}}')
            status = Mock()
            status.progress.return_value = 1.0
            return status, {"id": "abc123"}

        request = Mock()
        request.next_chunk.side_effect = next_chunk
        with tempfile.TemporaryDirectory() as tmp, patch("pipeline.upload.time.sleep", return_value=None):
            response = _resumable_upload(request, state_path=Path(tmp) / "state.json")
        self.assertEqual(response["id"], "abc123")
        self.assertEqual(attempts["n"], 3)

    def test_upload_limit_is_not_retried(self):
        from googleapiclient.errors import HttpError
        from pipeline.upload import _resumable_upload

        class Resp:
            def __init__(self):
                self.status = 400
                self.reason = b"Bad Request"

        payload = json.dumps(
            {"error": {"errors": [{"reason": "uploadLimitExceeded"}], "message": "limit"}}
        ).encode()

        request = Mock()
        request.next_chunk.side_effect = HttpError(Resp(), payload)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            with self.assertRaises(UploadTemporarilyBlocked):
                _resumable_upload(request, state_path=path)
            self.assertTrue(path.exists())
        self.assertEqual(request.next_chunk.call_count, 1)


if __name__ == "__main__":
    unittest.main()
