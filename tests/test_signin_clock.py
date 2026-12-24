"""signin.py 与共享北京时间的一致性测试。"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import signin  # noqa: E402


class SigninClockTests(unittest.TestCase):
    def test_emit_uses_beijing_time_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "signin.log")
            with mock.patch.object(signin, "bj_now", return_value="2026-12-24 10:20:00"), \
                    mock.patch.dict(os.environ, {"WORKBUDDY_SIGNIN_LOG": log_path}):
                signin.emit({"result": "ALREADY", "report": "ok"}, "silent-poll")
            with open(log_path, encoding="utf-8") as fh:
                line = fh.read()
            self.assertTrue(line.startswith("[2026-12-24 10:20:00] "))
            payload = json.loads(line.split("] ", 1)[1])
            self.assertEqual(payload["result"], "ALREADY")

    def test_save_pending_uses_beijing_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = os.path.join(tmp, "pending.json")
            with mock.patch.object(signin, "PENDING_PATH", pending), \
                    mock.patch.object(signin, "bj_now", return_value="2026-12-24 10:20:00"):
                signin.save_pending([{"code": "x"}])
            with open(pending, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["savedAt"], "2026-12-24 10:20:00")
            self.assertEqual(data["items"], [{"code": "x"}])


if __name__ == "__main__":
    unittest.main()
