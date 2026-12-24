"""probe_streak.py 的输出与退出码测试。"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import probe_streak  # noqa: E402


class ProbeStreakTests(unittest.TestCase):
    def _run(self, argv, get_result=None, get_error=None, auth_file="/tmp/auth"):
        out = io.StringIO()
        get_mock = mock.Mock(return_value=get_result, side_effect=get_error)
        with mock.patch.object(probe_streak.signin, "find_auth_file", return_value=(auth_file, [])), \
                mock.patch.object(probe_streak.signin, "load_session_retry", return_value={}), \
                mock.patch.object(probe_streak.signin, "resolve_session", return_value={"auth": {}}), \
                mock.patch.object(probe_streak.signin, "build_headers", return_value={}), \
                mock.patch.object(probe_streak.signin, "get", get_mock), \
                redirect_stdout(out):
            code = probe_streak.main(argv)
        return code, out.getvalue().strip()

    def test_days_success(self):
        body = {"data": {"streak": {"days": 7}}}
        code, out = self._run(["--days"], get_result=(200, body))
        self.assertEqual((code, out), (0, "days=7"))

    def test_days_missing_field_returns_minus_one(self):
        code, out = self._run(["--days"], get_result=(200, {"data": {}}))
        self.assertEqual((code, out), (1, "days=-1"))

    def test_days_without_credentials_returns_minus_one(self):
        code, out = self._run(["--days"], get_result=(200, {}), auth_file=None)
        self.assertEqual((code, out), (1, "days=-1"))

    def test_days_when_request_raises_returns_minus_one(self):
        code, out = self._run(["--days"], get_error=RuntimeError("boom"))
        self.assertEqual((code, out), (1, "days=-1"))

    def test_human_mode_prints_http_and_body(self):
        body = {"data": {"streak": {"days": 3}}}
        code, out = self._run([], get_result=(200, body))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("HTTP 200"))
        self.assertIn('"days": 3', out)

    def test_human_mode_error_is_non_zero_with_message(self):
        code, out = self._run([], get_error=RuntimeError("boom"))
        self.assertEqual(code, 1)
        self.assertIn("probe failed", out)
        self.assertIn("boom", out)


if __name__ == "__main__":
    unittest.main()
