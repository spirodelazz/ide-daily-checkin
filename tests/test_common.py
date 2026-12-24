"""共享基建测试：北京时间、结果协议与单实例锁。"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import common  # noqa: E402


class ClockTests(unittest.TestCase):
    def test_bj_now_is_utc_plus_8(self):
        text = common.bj_now()
        self.assertRegex(text, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        ts = parsed.replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
        self.assertLess(abs(ts - time.time()), 5)

    def test_today_and_date_match_now(self):
        self.assertEqual(common.bj_today(), common.bj_now()[:10])
        self.assertEqual(common.bj_date().isoformat(), common.bj_today())

    def test_custom_format(self):
        self.assertEqual(len(common.bj_now("%Y%m%d")), 8)


class ResultProtocolTests(unittest.TestCase):
    def test_exit_code_constants(self):
        self.assertEqual(
            (common.EXIT_OK, common.EXIT_FAIL, common.EXIT_LOGIN_REQUIRED), (0, 1, 3)
        )

    def test_result_record_has_uniform_shape(self):
        rec = common.result_record("demo", "OK", extra=1)
        self.assertEqual(rec["script"], "demo")
        self.assertEqual(rec["result"], "OK")
        self.assertEqual(rec["extra"], 1)
        self.assertRegex(rec["time"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_append_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.jsonl")
            self.assertTrue(common.append_jsonl(path, {"a": 1}))
            self.assertTrue(common.append_jsonl(path, {"a": 2}))
            with open(path, encoding="utf-8") as fh:
                self.assertEqual([json.loads(line) for line in fh], [{"a": 1}, {"a": 2}])

    def test_append_jsonl_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(common.append_jsonl(tmp, {"a": 1}))


class JsonHelperTests(unittest.TestCase):
    def test_read_json_tolerates_bom_empty_and_broken_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.json")
            self.assertEqual(common.read_json(path, {"d": 1}), {"d": 1})
            with open(path, "w", encoding="utf-8-sig") as fh:
                fh.write('{"x": 1}')
            self.assertEqual(common.read_json(path, {}), {"x": 1})
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("")
            self.assertEqual(common.read_json(path, {"e": 1}), {"e": 1})
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{broken")
            self.assertEqual(common.read_json(path, {"e": 2}), {"e": 2})

    def test_atomic_write_json_roundtrip_no_temp_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            common.atomic_write_json(path, {"账号": 1})
            self.assertEqual(common.read_json(path, None), {"账号": 1})
            self.assertEqual(os.listdir(tmp), ["state.json"])
            if os.name != "nt":
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_atomic_write_json_replaces_old_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            common.atomic_write_json(path, {"a": "long" * 10})
            common.atomic_write_json(path, {"a": 1})
            self.assertEqual(common.read_json(path, None), {"a": 1})


class RotateLogTests(unittest.TestCase):
    def test_small_log_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "all.log")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("small\n")
            self.assertFalse(common.rotate_log(path, max_bytes=100, backups=3))
            self.assertTrue(os.path.exists(path))

    def test_missing_log_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(common.rotate_log(os.path.join(tmp, "missing.log"), max_bytes=1))

    def test_rotates_and_shifts_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "all.log")
            files = {path: "newest", path + ".1": "older1", path + ".2": "older2"}
            for name, text in files.items():
                with open(name, "w", encoding="utf-8") as fh:
                    fh.write(text)
            self.assertTrue(common.rotate_log(path, max_bytes=1, backups=3))
            self.assertFalse(os.path.exists(path))
            with open(path + ".1", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "newest")
            with open(path + ".2", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "older1")
            with open(path + ".3", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "older2")


class ExpJwtTests(unittest.TestCase):
    @staticmethod
    def _token(payload):
        def seg(obj):
            raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
            return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        return "%s.%s.sig" % (seg({"alg": "none"}), seg(payload))

    def test_coerce_exp_units(self):
        self.assertEqual(common.coerce_exp(1700000000), 1700000000)
        self.assertEqual(common.coerce_exp(1700000000000), 1700000000)
        self.assertEqual(common.coerce_exp("1700000000"), 1700000000)
        self.assertEqual(common.coerce_exp("1700000000000"), 1700000000)
        expected = int(datetime(2026, 10, 18, 12, 13, 54, tzinfo=timezone.utc).timestamp())
        self.assertEqual(common.coerce_exp("2026-10-18T12:13:54Z"), expected)
        self.assertEqual(common.coerce_exp("2026-10-18T20:13:54+08:00"), expected)
        for bad in (None, "", 0, "0", False, True, "not-a-date"):
            self.assertEqual(common.coerce_exp(bad), 0)

    def test_jwt_helpers(self):
        token = self._token({"sub": "u-123", "exp": 1799999999})
        self.assertEqual(common.jwt_uid(token), "u-123")
        self.assertEqual(common.jwt_exp(token), 1799999999)
        self.assertEqual(common.jwt_payload(token)["sub"], "u-123")
        self.assertEqual(common.jwt_exp(self._token({"uid": "x"})), 0)
        self.assertEqual(common.jwt_uid(self._token({"userId": 42})), "42")
        self.assertEqual(common.jwt_uid("not-a-jwt"), "")
        self.assertEqual(common.jwt_exp(""), 0)
        self.assertEqual(common.jwt_payload("a.!!!.c"), {})


class RunLockTests(unittest.TestCase):
    CHILD = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from common import RunLock\n"
        "lock = RunLock(sys.argv[2])\n"
        "print('LOCKED' if lock.acquire() else 'BUSY')\n"
        "lock.release()\n"
    )

    def test_second_acquire_fails_until_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".test.lock")
            first = common.RunLock(path)
            self.assertTrue(first.acquire())
            self.assertIn("pid=%d" % os.getpid(), first.holder())
            second = common.RunLock(path)
            self.assertFalse(second.acquire())
            self.assertIn("pid=%d" % os.getpid(), second.holder())
            first.release()
            self.assertTrue(second.acquire())
            second.release()
            second.release()  # 幂等

    def test_acquire_is_reentrant_for_same_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = common.RunLock(os.path.join(tmp, ".test.lock"))
            self.assertTrue(lock.acquire())
            self.assertTrue(lock.acquire())
            lock.release()
            other = common.RunLock(os.path.join(tmp, ".test.lock"))
            self.assertTrue(other.acquire())
            other.release()

    def test_lock_blocks_other_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".test.lock")
            lock = common.RunLock(path)
            self.assertTrue(lock.acquire())
            self.addCleanup(lock.release)
            args = [sys.executable, "-c", self.CHILD, SCRIPTS, path]
            busy = subprocess.run(args, capture_output=True, text=True, timeout=30)
            self.assertEqual(busy.stdout.strip(), "BUSY")
            lock.release()
            locked = subprocess.run(args, capture_output=True, text=True, timeout=30)
            self.assertEqual(locked.stdout.strip(), "LOCKED")


if __name__ == "__main__":
    unittest.main()
