"""run_all_checkin 的契约测试：退出码映射、日志汇入与汇总摘要。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import run_all_checkin as rac  # noqa: E402

WRITE_AND_EXIT = (
    "import sys\n"
    "path, text, code = sys.argv[1], sys.argv[2], int(sys.argv[3])\n"
    "with open(path, 'a', encoding='utf-8') as fh:\n"
    "    fh.write(text)\n"
    "sys.exit(code)\n"
)


class ParseLogLineTests(unittest.TestCase):
    def test_signin_prefixed_json_becomes_structured_record(self):
        line = '[2026-12-18 22:14:26] {"result": "CLAIMED", "report": "成功领取 100 积分"}'
        rec = rac.parse_log_line(line, "signin")
        self.assertEqual(rec["script"], "signin")
        self.assertEqual(rec["time"], "2026-12-18 22:14:26")
        self.assertEqual(rec["result"], "CLAIMED")
        self.assertEqual(rec["report"], "成功领取 100 积分")
        self.assertNotIn("raw", rec)

    def test_jsonl_record_keeps_its_own_script_and_time(self):
        rec = rac.parse_log_line(
            '{"script": "trae_checkin_api", "time": "2026-12-18 22:14:26", "result": "ALREADY"}',
            "TraeCN",
        )
        self.assertEqual(
            rec,
            {"script": "trae_checkin_api", "time": "2026-12-18 22:14:26", "result": "ALREADY"},
        )

    def test_jsonl_without_script_uses_system_default(self):
        rec = rac.parse_log_line('{"result": "SKIP", "msg": "剩 9 天"}', "trae_keepalive")
        self.assertEqual(rec["script"], "trae_keepalive")
        self.assertEqual(rec["msg"], "剩 9 天")

    def test_prefixed_non_json_falls_back_to_raw_with_original_script(self):
        line = "[2026-12-18 22:14:26] Traceback (most recent call last):"
        rec = rac.parse_log_line(line, "trae_keepalive")
        self.assertEqual(rec["script"], "trae_keepalive")
        self.assertEqual(rec["time"], "2026-12-18 22:14:26")
        self.assertIn("Traceback", rec["raw"])

    def test_non_json_line_is_not_labelled_signin_for_other_systems(self):
        rec = rac.parse_log_line("plain failure line", "qoder_checkin")
        self.assertEqual(rec["script"], "qoder_checkin")
        self.assertEqual(rec["raw"], "plain failure line")

    def test_blank_line_is_ignored(self):
        self.assertIsNone(rac.parse_log_line("   ", "signin"))


class ShipDetailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.signin_log = os.path.join(self.tmp.name, "signin.log")
        self.trae_log = os.path.join(self.tmp.name, "trae_checkin.log")
        self.all_log = os.path.join(self.tmp.name, "all_checkin.log")
        logs = dict(rac.SYSTEM_LOGS)
        logs["WorkBuddy"] = self.signin_log
        logs["TraeCN"] = self.trae_log
        for patcher in (
            mock.patch.object(rac, "SYSTEM_LOGS", logs),
            mock.patch.object(rac, "LOG_FILE", self.all_log),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _append(path, text):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)

    def _shipped(self):
        with open(self.all_log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_signin_prefix_is_shipped_as_structured_json(self):
        self._append(self.signin_log, '[2026-12-18 22:14:26] {"result": "CLAIMED", "report": "ok"}\n')
        offset, records = rac.ship_detail("WorkBuddy", 0)
        self.assertEqual(offset, os.path.getsize(self.signin_log))
        self.assertEqual(len(records), 1)
        self.assertEqual(
            self._shipped(),
            [{"script": "signin", "time": "2026-12-18 22:14:26", "result": "CLAIMED", "report": "ok"}],
        )

    def test_only_new_lines_are_shipped_from_previous_offset(self):
        self._append(self.signin_log, '[2026-12-18 22:14:26] {"result": "ALREADY"}\n')
        offset, _ = rac.ship_detail("WorkBuddy", 0)
        self._append(self.signin_log, '[2026-12-18 22:15:00] {"result": "CLAIMED"}\n')
        _, records = rac.ship_detail("WorkBuddy", offset)
        self.assertEqual([r["result"] for r in records], ["CLAIMED"])
        self.assertEqual([r["result"] for r in self._shipped()], ["ALREADY", "CLAIMED"])

    def test_shrunk_log_is_read_from_start(self):
        self._append(
            self.signin_log,
            '[2026-12-18 22:14:26] {"result": "ALREADY", "report": "previous run"}\n',
        )
        offset, _ = rac.ship_detail("WorkBuddy", 0)
        with open(self.signin_log, "w", encoding="utf-8") as fh:
            fh.write('[2026-12-19 10:20:00] {"result": "NEW"}\n')
        _, records = rac.ship_detail("WorkBuddy", offset)
        self.assertEqual(records[0]["result"], "NEW")

    def test_non_json_line_keeps_its_system_script(self):
        self._append(self.trae_log, "node crashed\n")
        _, records = rac.ship_detail("TraeCN", 0)
        self.assertEqual(records[0]["script"], "trae_checkin_api")
        self.assertEqual(records[0]["raw"], "node crashed")


class ClassifyStepTests(unittest.TestCase):
    WORKBUDDY = {0: "ok"}
    QODER = {0: "ok", 3: "login_required"}
    TRAE_CN = {0: "ok", 2: "ok", 3: "login_required"}
    TRAE_TOKEN = {0: "ok", 2: "login_required"}

    def test_workbuddy_exit_2_is_fail_not_ok(self):
        self.assertEqual(rac.classify_step(2, self.WORKBUDDY), "fail")

    def test_workbuddy_no_auth_record_upgrades_to_login_required(self):
        self.assertEqual(
            rac.classify_step(2, self.WORKBUDDY, {"result": "NO_AUTH"}), "login_required"
        )

    def test_workbuddy_auth_rejected_record_upgrades_to_login_required(self):
        self.assertEqual(
            rac.classify_step(1, self.WORKBUDDY, {"result": "AUTH_REJECTED"}), "login_required"
        )

    def test_workbuddy_generic_error_record_stays_fail(self):
        self.assertEqual(rac.classify_step(2, self.WORKBUDDY, {"result": "ERROR"}), "fail")
        self.assertEqual(rac.classify_step(1, self.WORKBUDDY, {"result": "NETWORK"}), "fail")

    def test_qoder_exit_2_is_fail_after_contract_change(self):
        self.assertEqual(rac.classify_step(2, self.QODER), "fail")

    def test_qoder_exit_3_is_login_required(self):
        self.assertEqual(rac.classify_step(3, self.QODER), "login_required")

    def test_trae_cn_already_checked_in_exit_2_is_ok(self):
        self.assertEqual(rac.classify_step(2, self.TRAE_CN), "ok")

    def test_trae_keepalive_exit_2_is_login_required(self):
        self.assertEqual(rac.classify_step(2, self.TRAE_TOKEN), "login_required")

    def test_unlisted_exit_code_is_fail(self):
        self.assertEqual(rac.classify_step(99, {0: "ok"}), "fail")

    def test_timeout_is_fail(self):
        self.assertEqual(rac.classify_step(None, {0: "ok"}), "fail")

    def test_build_steps_declares_explicit_maps(self):
        steps = {s["name"]: s for s in rac.build_steps("py", "node", platform="win32")}
        self.assertEqual(set(steps), {"TraeToken", "WorkBuddy", "Qoder", "TraeCN"})
        for step in steps.values():
            self.assertIn("codes", step)
        self.assertNotEqual(steps["WorkBuddy"]["codes"].get(2), "ok")
        self.assertNotEqual(steps["Qoder"]["codes"].get(2), "ok")
        self.assertEqual(steps["TraeCN"]["codes"][2], "ok")
        self.assertEqual(steps["TraeToken"]["codes"][2], "login_required")
        self.assertEqual(steps["TraeToken"]["codes"].get(1, "fail"), "fail")

    def test_build_steps_skips_qoder_on_macos(self):
        names = {s["name"] for s in rac.build_steps("py", "node", platform="darwin")}
        self.assertEqual(names, {"TraeToken", "WorkBuddy", "TraeCN"})


class FormatDetailTests(unittest.TestCase):
    def test_prefers_structured_record_over_stdout(self):
        detail = rac.format_step_detail(
            0, 3, "noise\n", record={"result": "CLAIMED", "report": "成功领取 100 积分"}
        )
        self.assertEqual(detail, "exit=0 3s CLAIMED 成功领取 100 积分")

    def test_falls_back_to_stdout_tail_without_record(self):
        detail = rac.format_step_detail(1, 2, "[INFO] a\n[ERROR] boom\n")
        self.assertEqual(detail, "exit=1 2s [INFO] a | [ERROR] boom")

    def test_uses_exit_code_only_when_no_output(self):
        self.assertEqual(rac.format_step_detail(0, 6), "exit=0 6s")

    def test_timeout_returns_error_text(self):
        self.assertEqual(rac.format_step_detail(None, 420, error="timeout>420s"), "timeout>420s")

    def test_summarize_record_falls_back_to_results_messages(self):
        rec = {"result": "ERROR", "results": [{"phase": "login_required", "msg": "token 无效"}]}
        self.assertEqual(rac.summarize_record(rec), "ERROR token 无效")


class MainContractTests(unittest.TestCase):
    def _run_main(self, steps, system_logs, tmp):
        all_log = os.path.join(tmp, "all_checkin.log")
        out = io.StringIO()
        with mock.patch.object(rac, "build_steps", return_value=steps), \
                mock.patch.object(rac, "SYSTEM_LOGS", system_logs), \
                mock.patch.object(rac, "LOG_FILE", all_log), \
                mock.patch.object(rac, "LOCK_FILE", os.path.join(tmp, ".run_all.lock")), \
                mock.patch.object(rac, "PENDING_FILE", os.path.join(tmp, "missing.json")), \
                redirect_stdout(out):
            code = rac.main()
        with open(all_log, encoding="utf-8") as fh:
            records = [json.loads(line) for line in fh if line.strip()]
        return code, records, out.getvalue()

    @staticmethod
    def _step(name, log_path, log_text, exit_code, codes):
        return {
            "name": name,
            "cmd": [sys.executable, "-c", WRITE_AND_EXIT, log_path, log_text, str(exit_code)],
            "timeout": 30,
            "env": None,
            "codes": codes,
        }

    def test_silent_workbuddy_no_auth_is_not_ok_and_reason_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            signin_log = os.path.join(tmp, "signin.log")
            line = ('[2026-12-18 22:14:26] {"result": "NO_AUTH", '
                    '"report": "未找到 WorkBuddy 登录凭据"}\n')
            steps = [self._step("WorkBuddy", signin_log, line, 2, {0: "ok"})]
            code, records, printed = self._run_main(
                steps, {"WorkBuddy": signin_log}, tmp
            )
            self.assertEqual(code, 1)
            self.assertEqual(records[0]["script"], "signin")
            self.assertEqual(records[0]["result"], "NO_AUTH")
            summary = records[-1]
            self.assertEqual(summary["summary"], {"ok": 0, "login_required": 1, "failed": 0})
            step_result = summary["results"][0]
            self.assertEqual(step_result["result"], "login_required")
            self.assertIn("NO_AUTH", step_result["detail"])
            self.assertIn("未找到 WorkBuddy 登录凭据", step_result["detail"])
            self.assertIn("需要重新登录", printed)

    def test_trae_cn_exit_2_is_still_ok_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            trae_log = os.path.join(tmp, "trae_checkin.log")
            line = ('{"script": "trae_checkin_api", "time": "2026-12-18 22:14:26", '
                    '"result": "ALREADY", "msg": "今日已签"}\n')
            steps = [self._step("TraeCN", trae_log, line, 2, {0: "ok", 2: "ok", 3: "login_required"})]
            code, records, _ = self._run_main(steps, {"TraeCN": trae_log}, tmp)
            self.assertEqual(code, 0)
            summary = records[-1]
            self.assertEqual(summary["script"], "run_all_checkin")
            self.assertEqual(summary["result"], "OK")
            self.assertEqual(summary["summary"], {"ok": 1, "login_required": 0, "failed": 0})
            self.assertEqual(summary["results"][0]["result"], "ok")
            self.assertIn("ALREADY 今日已签", summary["results"][0]["detail"])

    def test_generic_exit_2_stays_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            signin_log = os.path.join(tmp, "signin.log")
            line = ('[2026-12-18 22:14:26] {"result": "ERROR", '
                    '"report": "脚本运行异常（RuntimeError）"}\n')
            steps = [self._step("WorkBuddy", signin_log, line, 2, {0: "ok"})]
            code, records, _ = self._run_main(steps, {"WorkBuddy": signin_log}, tmp)
            self.assertEqual(code, 1)
            summary = records[-1]
            self.assertEqual(summary["result"], "FAIL")
            self.assertEqual(summary["summary"], {"ok": 0, "login_required": 0, "failed": 1})
            self.assertEqual(summary["results"][0]["result"], "fail")
            self.assertIn("脚本运行异常", summary["results"][0]["detail"])

    def test_running_instance_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, ".run_all.lock")
            all_log = os.path.join(tmp, "all_checkin.log")
            held = rac.RunLock(lock_path)
            self.assertTrue(held.acquire())
            self.addCleanup(held.release)
            out = io.StringIO()
            with mock.patch.object(rac, "LOCK_FILE", lock_path), \
                    mock.patch.object(rac, "LOG_FILE", all_log), \
                    mock.patch.object(rac, "PENDING_FILE", os.path.join(tmp, "none.json")), \
                    mock.patch.object(rac, "build_steps") as build_mock, \
                    redirect_stdout(out):
                code = rac.main()
            self.assertEqual(code, 0)
            build_mock.assert_not_called()
            self.assertIn("跳过", out.getvalue())
            with open(all_log, encoding="utf-8") as fh:
                records = [json.loads(line) for line in fh if line.strip()]
            self.assertEqual(records[0]["script"], "run_all_checkin")
            self.assertEqual(records[0]["result"], "SKIPPED")
            self.assertEqual(records[0]["reason"], "already_running")
            self.assertIn("pid=%d" % os.getpid(), records[0]["holder"])

    def test_lock_is_released_after_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            signin_log = os.path.join(tmp, "signin.log")
            line = '[2026-12-18 22:14:26] {"result": "ALREADY", "report": "ok"}\n'
            steps = [self._step("WorkBuddy", signin_log, line, 0, {0: "ok"})]
            code, _, _ = self._run_main(steps, {"WorkBuddy": signin_log}, tmp)
            self.assertEqual(code, 0)
            again = rac.RunLock(os.path.join(tmp, ".run_all.lock"))
            self.assertTrue(again.acquire())
            again.release()

    def test_oversized_summary_log_is_rotated_before_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            signin_log = os.path.join(tmp, "signin.log")
            all_log = os.path.join(tmp, "all_checkin.log")
            with open(all_log, "w", encoding="utf-8") as fh:
                fh.write("old-content-" * 10 + "\n")
            line = '[2026-12-18 22:14:26] {"result": "ALREADY", "report": "ok"}\n'
            steps = [self._step("WorkBuddy", signin_log, line, 0, {0: "ok"})]
            with mock.patch.object(rac, "LOG_MAX_BYTES", 10):
                code, records, _ = self._run_main(steps, {"WorkBuddy": signin_log}, tmp)
            self.assertEqual(code, 0)
            self.assertEqual(len(records), 2)  # 明细 + 汇总，均为本次运行写入
            self.assertEqual(records[-1]["script"], "run_all_checkin")
            self.assertTrue(os.path.exists(all_log + ".1"))
            with open(all_log + ".1", encoding="utf-8") as fh:
                self.assertIn("old-content-", fh.read())


if __name__ == "__main__":
    unittest.main()
