"""安装脚本与辅助脚本之间接线关系的静态测试。"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")


def read_script(name):
    with open(os.path.join(SCRIPTS, name), encoding="utf-8") as fh:
        return fh.read()


class TraeInstallerWiringTests(unittest.TestCase):
    def test_vbs_accepts_node_path_argument(self):
        vbs = read_script("trae_hidden.vbs")
        self.assertIn("WScript.Arguments.Count > 1", vbs)
        self.assertIn("WScript.Arguments(1)", vbs)

    def test_installer_passes_detected_node_path_to_both_tasks(self):
        ps1 = read_script("install-trae-windows.ps1")
        self.assertGreaterEqual(ps1.count('`"$node`""'), 2)


if __name__ == "__main__":
    unittest.main()
