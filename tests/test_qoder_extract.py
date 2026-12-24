"""qoder_extract.py 的退出码、账号写回与安装路径发现测试。"""
import base64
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

import common  # noqa: E402
import qoder_extract  # noqa: E402


def _jwt(payload):
    def seg(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return "%s.%s.sig" % (seg({"alg": "none"}), seg(payload))


EMPTY_DEVICE = {
    "clientType": "10", "machineOS": "x86_64_windows", "machineHostname": "h",
    "machineId": "id", "machineToken": "", "machineCode": "", "machineType": "", "version": "",
}


class QoderExtractTests(unittest.TestCase):
    def _run_main(self, argv, token, device=None):
        out = io.StringIO()
        with mock.patch.object(qoder_extract, "get_device",
                               return_value=(device or dict(EMPTY_DEVICE), None)), \
                mock.patch.object(qoder_extract, "get_token", return_value=token), \
                redirect_stdout(out):
            code = qoder_extract.main(argv)
        return code, out.getvalue()

    def test_missing_token_returns_login_required(self):
        code, _ = self._run_main([], None)
        self.assertEqual(code, common.EXIT_LOGIN_REQUIRED)

    def test_json_mode_reports_missing_token_with_non_zero_exit(self):
        code, out = self._run_main(["--json"], None)
        self.assertEqual(code, common.EXIT_LOGIN_REQUIRED)
        self.assertIsNone(json.loads(out)["token"])

    def test_no_write_with_token_is_success(self):
        token = {"accessToken": _jwt({"sub": "u1"}), "refreshToken": "rt", "expiresAt": 1799999999}
        code, out = self._run_main(["--no-write"], token)
        self.assertEqual(code, common.EXIT_OK)
        self.assertIn("预览模式", out)

    def test_write_token_appends_new_account_with_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            accounts = os.path.join(tmp, "qoder_accounts.json")
            tok = {"accessToken": _jwt({"sub": "u-42"}), "refreshToken": "rt-1",
                   "expiresAt": 1799999999}
            with mock.patch.object(qoder_extract, "ACCOUNTS_FILE", accounts):
                qoder_extract.write_token(tok)
            with open(accounts, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(len(doc["accounts"]), 1)
            acct = doc["accounts"][0]
            self.assertEqual(acct["uid"], "u-42")
            self.assertEqual(acct["expiresAt"], 1799999999)
            self.assertEqual(acct["refreshToken"], "rt-1")

    def test_write_token_updates_matching_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            accounts = os.path.join(tmp, "qoder_accounts.json")
            with open(accounts, "w", encoding="utf-8") as fh:
                json.dump({"accounts": [{"name": "主号", "uid": "u-42",
                                         "accessToken": "old", "refreshToken": "rt-old"}]}, fh)
            tok = {"accessToken": _jwt({"sub": "u-42"}), "refreshToken": "rt-new",
                   "expiresAt": 1800000000}
            with mock.patch.object(qoder_extract, "ACCOUNTS_FILE", accounts):
                qoder_extract.write_token(tok)
            with open(accounts, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(len(doc["accounts"]), 1)
            self.assertEqual(doc["accounts"][0]["refreshToken"], "rt-new")
            self.assertEqual(doc["accounts"][0]["expiresAt"], 1800000000)

    def test_help_returns_ok_without_touching_device(self):
        with mock.patch.object(qoder_extract, "get_device") as get_device, \
                redirect_stdout(io.StringIO()):
            code = qoder_extract.main(["--help"])
        self.assertEqual(code, 0)
        get_device.assert_not_called()


class InstallRootTests(unittest.TestCase):
    def test_env_override_comes_first_and_legacy_dir_is_last(self):
        custom = os.path.abspath("/custom/qoder")
        with mock.patch.dict(os.environ, {"QODER_INSTALL_DIR": "/custom/qoder"}, clear=False):
            roots = qoder_extract.install_roots(include_registry=False)
        self.assertEqual(roots[0], custom)
        self.assertEqual(roots[-1], qoder_extract.LEGACY_INSTALL_DIR)

    def test_candidate_uses_explicit_umid_exe_first(self):
        with mock.patch.dict(os.environ, {"QODER_UMID_EXE": "/opt/qoder/runtime-info.exe"}, clear=False):
            self.assertEqual(qoder_extract.candidate_umid_exes(),
                             ["/opt/qoder/runtime-info.exe"])


if __name__ == "__main__":
    unittest.main()
