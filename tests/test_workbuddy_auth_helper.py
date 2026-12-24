"""workbuddy_auth_helper.cjs 可独立检查与执行的测试（无 Node 时跳过执行类用例）。"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import signin  # noqa: E402

NODE = shutil.which("node")


class HelperFileTests(unittest.TestCase):
    def test_helper_file_exists_and_signin_points_to_it(self):
        self.assertTrue(os.path.isfile(signin.AUTH_HELPER_PATH))
        self.assertEqual(os.path.basename(signin.AUTH_HELPER_PATH), "workbuddy_auth_helper.cjs")
        self.assertFalse(hasattr(signin, "AUTH_HELPER_JS"))

    def test_missing_helper_raises_clear_reason(self):
        with mock.patch.object(signin, "AUTH_HELPER_PATH", "/nonexistent/helper.cjs"):
            with self.assertRaises(signin.AuthError) as ctx:
                signin._run_auth_helper(sys.executable, {"operation": "probe"})
        self.assertEqual(ctx.exception.reason, "HELPER_MISSING")
        self.assertIn("HELPER_MISSING", signin.AUTH_REASONS)


@unittest.skipUnless(NODE, "node not installed")
class HelperExecutionTests(unittest.TestCase):
    def _run(self, payload):
        proc = subprocess.run(
            [NODE, signin.AUTH_HELPER_PATH],
            input=json.dumps(payload).encode("ascii"),
            capture_output=True,
            timeout=15,
        )
        return proc.returncode, json.loads(proc.stdout.decode("utf-8"))

    def test_probe_without_electron_binding_reports_runtime_unavailable(self):
        code, reply = self._run({"version": 1, "operation": "probe"})
        self.assertEqual(code, 1)
        self.assertEqual(reply, {"version": 1, "ok": False, "reason": "RUNTIME_UNAVAILABLE"})

    def test_decrypt_rejects_invalid_envelope(self):
        code, reply = self._run({"version": 1, "operation": "decrypt", "value": {}})
        self.assertEqual(code, 1)
        self.assertEqual(reply["reason"], "UNSUPPORTED_ENVELOPE")

    def test_unknown_operation_is_protocol_error(self):
        code, reply = self._run({"version": 1, "operation": "nope"})
        self.assertEqual(code, 1)
        self.assertEqual(reply["reason"], "HELPER_PROTOCOL")

    def test_malformed_json_is_protocol_error(self):
        proc = subprocess.run(
            [NODE, signin.AUTH_HELPER_PATH],
            input=b"not-json",
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 1)
        reply = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(reply["reason"], "HELPER_PROTOCOL")


if __name__ == "__main__":
    unittest.main()
