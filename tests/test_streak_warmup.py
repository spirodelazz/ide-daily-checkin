"""连签保活的单实例锁测试。"""
import io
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

import streak_warmup  # noqa: E402
from common import RunLock  # noqa: E402


class StreakLockTests(unittest.TestCase):
    def test_second_instance_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = os.path.join(tmp, ".streak.lock")
            log_path = os.path.join(tmp, "streak.log")
            held = RunLock(lock_path)
            self.assertTrue(held.acquire())
            self.addCleanup(held.release)
            with mock.patch.object(streak_warmup, "LOCK_FILE", lock_path), \
                    mock.patch.object(streak_warmup, "LOG_FILE", log_path), \
                    mock.patch.object(streak_warmup, "read_state") as read_state, \
                    redirect_stdout(io.StringIO()):
                code = streak_warmup.main()
            self.assertEqual(code, 0)
            read_state.assert_not_called()
            with open(log_path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("跳过", text)
            self.assertIn("pid=%d" % os.getpid(), text)


if __name__ == "__main__":
    unittest.main()
