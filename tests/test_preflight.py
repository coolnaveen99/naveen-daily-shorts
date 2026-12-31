
import contextlib
import io
import os
import unittest
from unittest.mock import patch

from pipeline import preflight
from pipeline.common import CHANNEL_ID

ENV = {
    "YT_CLIENT_ID": "dummy-client-id",
    "YT_CLIENT_SECRET": "dummy-client-secret",
    "YT_REFRESH_TOKEN": "dummy-refresh-token",
    "GEMINI_API_KEY": "dummy-gemini-key",
}


class PreflightTest(unittest.TestCase):
    def run_check(self, responses, env=ENV):
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch.object(preflight, "request_json", side_effect=responses) as req:
            with contextlib.redirect_stdout(out):
                code = preflight.main()
        return code, out.getvalue(), req

    def test_success(self):
        code, out, req = self.run_check([
            {"access_token": "dummy-access-token"},
            {"items": [{"id": CHANNEL_ID}]},
            {"models": []},
        ])
        self.assertEqual(code, 0)
        self.assertIn("YouTube: OK", out)
        self.assertIn("Gemini: OK", out)
        self.assertEqual(req.call_count, 3)
        for value in [*ENV.values(), "dummy-access-token"]:
            self.assertNotIn(value, out)

    def test_failure_redacts_and_checks_both(self):
        code, out, req = self.run_check([
            preflight.PreflightError("HTTP 400 invalid_grant dummy-refresh-token"),
            preflight.PreflightError("HTTP 403 dummy-gemini-key"),
        ])
        self.assertEqual(code, 1)
        self.assertIn("YouTube: FAIL", out)
        self.assertIn("Gemini: FAIL", out)
        self.assertIn("invalid_grant", out)
        for value in ENV.values():
            self.assertNotIn(value, out)

    def test_missing_and_wrong_channel(self):
        code, out, req = self.run_check([], env={})
        self.assertEqual(code, 1)
        self.assertEqual(req.call_count, 0)
        code, out, _ = self.run_check([
            {"access_token": "dummy-access-token"},
            {"items": [{"id": "another-channel"}]},
            {},
        ])
        self.assertEqual(code, 1)
        self.assertIn("does not match", out)
