"""schedule.json 一致性测试：结构、时点格式与安装脚本/文档同步。"""
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
SCHEDULE_PATH = os.path.join(SCRIPTS, "schedule.json")
TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


def load_schedule():
    with open(SCHEDULE_PATH, encoding="utf-8") as fh:
        return json.load(fh)


class ScheduleConfigTests(unittest.TestCase):
    def setUp(self):
        self.schedule = load_schedule()

    def assert_daily(self, job):
        self.assertIsInstance(job["daily"], list)
        self.assertTrue(job["daily"])
        for item in job["daily"]:
            self.assertRegex(item, TIME_PATTERN)
        self.assertEqual(job["daily"], sorted(job["daily"]))
        self.assertEqual(len(job["daily"]), len(set(job["daily"])))

    def test_unified_jobs(self):
        for platform in ("windows", "macos"):
            job = self.schedule["unified"][platform]
            self.assert_daily(job)
        self.assertEqual(self.schedule["unified"]["windows"]["daily"],
                         self.schedule["unified"]["macos"]["daily"])
        self.assertGreater(int(self.schedule["unified"]["windows"]["limit_minutes"]), 0)

    def test_streak_jobs(self):
        for platform in ("windows", "macos"):
            self.assert_daily(self.schedule["streak"][platform])
        self.assertEqual(self.schedule["streak"]["windows"]["daily"],
                         self.schedule["streak"]["macos"]["daily"])

    def test_windows_system_jobs(self):
        for system in ("qoder", "trae"):
            jobs = self.schedule[system]["windows"]
            self.assertEqual(set(jobs), {"checkin", "poll"})
            for job in jobs.values():
                self.assert_daily(job)
                self.assertTrue(job["task"])
                self.assertTrue(job["args"])
                self.assertGreater(int(job["limit_minutes"]), 0)

    def test_expected_task_names_and_labels(self):
        schedule = self.schedule
        self.assertEqual(schedule["unified"]["windows"]["task"], "AllAutoCheckin")
        self.assertEqual(schedule["unified"]["macos"]["label"], "com.idecheckin.all")
        self.assertEqual(schedule["streak"]["macos"]["label"], "com.idecheckin.streakwarmup")
        self.assertEqual(schedule["qoder"]["windows"]["checkin"]["task"], "QoderAutoSignin")
        self.assertEqual(schedule["qoder"]["windows"]["poll"]["task"], "QoderSigninPoll")
        self.assertEqual(schedule["trae"]["windows"]["checkin"]["task"], "TraeAutoSignin")
        self.assertEqual(schedule["trae"]["windows"]["poll"]["task"], "TraeSigninPoll")

    def test_installers_read_schedule_json(self):
        for name in ("install-all-checkin.ps1", "install-all-checkin-macos.sh",
                     "install-qoder-windows.ps1", "install-trae-windows.ps1"):
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("schedule.json", text, name)

    def test_readme_tables_stay_in_sync(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn("、".join(self.schedule["unified"]["macos"]["daily"]), readme)
        self.assertIn("、".join(self.schedule["streak"]["macos"]["daily"]), readme)


if __name__ == "__main__":
    unittest.main()
