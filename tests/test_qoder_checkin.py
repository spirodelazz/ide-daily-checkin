"""Qoder 脚本退出码契约测试。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import qoder_checkin  # noqa: E402


class QoderExitCodeTests(unittest.TestCase):
    def test_success_states_are_0(self):
        phases = [{"phase": "claimed"}, {"phase": "already"}, {"phase": "pending"}]
        self.assertEqual(qoder_checkin.exit_code_for(phases), 0)

    def test_empty_results_are_0(self):
        self.assertEqual(qoder_checkin.exit_code_for([]), 0)

    def test_error_is_1(self):
        self.assertEqual(
            qoder_checkin.exit_code_for([{"phase": "claimed"}, {"phase": "error"}]), 1
        )

    def test_login_required_is_3(self):
        self.assertEqual(
            qoder_checkin.exit_code_for([{"phase": "login_required"}]), 3
        )

    def test_login_required_takes_precedence_over_error(self):
        results = [{"phase": "error"}, {"phase": "login_required"}]
        self.assertEqual(qoder_checkin.exit_code_for(results), 3)


class QoderBudgetTests(unittest.TestCase):
    def setUp(self):
        self._saved = (
            qoder_checkin._started_at,
            qoder_checkin._budget_seconds,
            qoder_checkin._budget_warning,
        )

    def tearDown(self):
        (qoder_checkin._started_at,
         qoder_checkin._budget_seconds,
         qoder_checkin._budget_warning) = self._saved

    @staticmethod
    def _account():
        return {"name": "t", "uid": "u1", "accessToken": "a", "refreshToken": "r",
                "expiresAt": time.time() + 86400 * 30}

    def test_parse_budget_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QODER_BUDGET_SECONDS", None)
            val, warn = qoder_checkin._parse_budget()
        self.assertEqual(val, qoder_checkin.DEFAULT_BUDGET_SECONDS)
        self.assertIsNone(warn)

    def test_parse_budget_invalid_falls_back_with_warning(self):
        with mock.patch.dict(os.environ, {"QODER_BUDGET_SECONDS": "abc"}):
            val, warn = qoder_checkin._parse_budget()
        self.assertEqual(val, qoder_checkin.DEFAULT_BUDGET_SECONDS)
        self.assertIn("不是数字", warn)

    def test_parse_budget_non_positive_falls_back(self):
        for raw in ("0", "-5"):
            with mock.patch.dict(os.environ, {"QODER_BUDGET_SECONDS": raw}):
                val, warn = qoder_checkin._parse_budget()
            self.assertEqual(val, qoder_checkin.DEFAULT_BUDGET_SECONDS)
            self.assertIn("正数", warn)

    def test_parse_budget_clamps_to_maximum(self):
        with mock.patch.dict(os.environ, {"QODER_BUDGET_SECONDS": "999"}):
            val, warn = qoder_checkin._parse_budget()
        self.assertEqual(val, qoder_checkin.MAX_BUDGET_SECONDS)
        self.assertIn("上限", warn)

    def test_parse_budget_accepts_valid_value(self):
        with mock.patch.dict(os.environ, {"QODER_BUDGET_SECONDS": "42"}):
            self.assertEqual(qoder_checkin._parse_budget(), (42.0, None))

    def test_budget_max_stays_below_parent_timeout(self):
        self.assertLess(qoder_checkin.MAX_BUDGET_SECONDS, 120)

    def test_raw_skips_request_when_budget_exhausted(self):
        with mock.patch.object(qoder_checkin, "_budget_left", return_value=0.2), \
                mock.patch.object(qoder_checkin, "_opener") as opener:
            status, body, _ = qoder_checkin._raw("https://example.invalid", "/x", "GET")
        self.assertEqual(status, qoder_checkin.BUDGET_OUT_STATUS)
        self.assertIn("error", body)
        opener.open.assert_not_called()

    def test_api_call_stops_on_budget_out(self):
        with mock.patch.object(qoder_checkin, "base_urls", return_value=["https://a", "https://b"]), \
                mock.patch.object(qoder_checkin, "_BASE", ""), \
                mock.patch.object(
                    qoder_checkin, "_raw",
                    return_value=(qoder_checkin.BUDGET_OUT_STATUS, {"error": "budget"}, "https://a"),
                ) as raw:
            status, _, _ = qoder_checkin.api_call("/x")
        self.assertEqual(status, qoder_checkin.BUDGET_OUT_STATUS)
        self.assertEqual(raw.call_count, 1)

    def test_run_account_reports_budget_exhaustion_before_query(self):
        with mock.patch.object(qoder_checkin, "ensure_token", return_value=(True, "", False)), \
                mock.patch.object(qoder_checkin, "_budget_left", return_value=0.5), \
                mock.patch.object(qoder_checkin, "query_campaigns") as query:
            result = qoder_checkin.run_account(self._account())
        self.assertEqual(result["phase"], "error")
        self.assertIn("预算", result["msg"])
        query.assert_not_called()

    def test_empty_retry_stops_when_budget_cannot_cover_wait(self):
        with mock.patch.object(qoder_checkin, "ensure_token", return_value=(True, "", False)), \
                mock.patch.object(qoder_checkin, "empty_retry_plan", return_value=(3, 20)), \
                mock.patch.object(
                    qoder_checkin, "query_campaigns", return_value=(200, {"campaigns": []})
                ) as query, \
                mock.patch.object(qoder_checkin, "_budget_left", return_value=10), \
                mock.patch.object(qoder_checkin.time, "sleep") as sleep:
            result = qoder_checkin.run_account(self._account())
        self.assertEqual(result["phase"], "pending")
        self.assertIn("预算", result["msg"])
        self.assertEqual(query.call_count, 1)
        sleep.assert_not_called()

    def test_claim_budget_out_is_reported_as_failure(self):
        campaigns = {"campaigns": [
            {"actionType": "CLAIM_BENEFIT", "claimStatus": "CLAIMABLE", "campaignId": "c1"},
        ]}
        with mock.patch.object(qoder_checkin, "ensure_token", return_value=(True, "", False)), \
                mock.patch.object(qoder_checkin, "empty_retry_plan", return_value=(1, 0)), \
                mock.patch.object(qoder_checkin, "query_campaigns", return_value=(200, campaigns)), \
                mock.patch.object(qoder_checkin, "_budget_left", return_value=10), \
                mock.patch.object(
                    qoder_checkin, "api_call",
                    return_value=(qoder_checkin.BUDGET_OUT_STATUS, {"error": "budget"}, ""),
                ):
            result = qoder_checkin.run_account(self._account())
        self.assertEqual(result["phase"], "error")
        self.assertIn("预算", result["msg"])
        self.assertIn("1/1", result["msg"])

    def test_ensure_token_budget_out_is_not_login_required(self):
        acc = {"accessToken": "soon-expired", "refreshToken": "rt",
               "expiresAt": time.time() - 10}
        with mock.patch.object(qoder_checkin, "_budget_left", return_value=0.5):
            ok, msg, needs_login = qoder_checkin.ensure_token(acc)
        self.assertFalse(ok)
        self.assertFalse(needs_login)
        self.assertIn("预算", msg)

    def test_ensure_token_auth_failure_is_login_required(self):
        acc = {"accessToken": "", "refreshToken": ""}
        ok, _, needs_login = qoder_checkin.ensure_token(acc)
        self.assertFalse(ok)
        self.assertTrue(needs_login)

    def test_push_timeout_respects_budget(self):
        with mock.patch.object(qoder_checkin, "_budget_left", return_value=3):
            self.assertEqual(qoder_checkin._push_timeout(), 3)
        with mock.patch.object(qoder_checkin, "_budget_left", return_value=30):
            self.assertEqual(qoder_checkin._push_timeout(), 10.0)
        with mock.patch.object(qoder_checkin, "_budget_left", return_value=0.5):
            self.assertEqual(qoder_checkin._push_timeout(), 0)

    def test_main_without_accounts_returns_login_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "qoder.log")
            with mock.patch.object(qoder_checkin, "load_accounts", return_value=[]), \
                    mock.patch.object(qoder_checkin, "LOG_FILE", log_path), \
                    mock.patch.dict(os.environ, {}, clear=False), \
                    redirect_stdout(io.StringIO()):
                os.environ.pop("QODER_BUDGET_SECONDS", None)
                code = qoder_checkin.main(["silent"])
            self.assertEqual(code, qoder_checkin.EXIT_LOGIN_REQUIRED)
            with open(log_path, encoding="utf-8") as fh:
                rec = json.loads(fh.readline())
            self.assertEqual(rec["script"], "qoder_checkin")
            self.assertEqual(rec["result"], "ERROR")
            self.assertRegex(rec["time"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


if __name__ == "__main__":
    unittest.main()
