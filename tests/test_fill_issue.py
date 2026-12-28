"""Report a filling problem: Skanda's note on what went wrong is kept with that run's filler log; nothing else changes."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402


class FillIssue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(radar, "DB", os.path.join(self.tmp.name, "t.db"))
        self.p.start()
        c = radar.db()
        c.execute("INSERT INTO jobs(id,company,title,url,state) VALUES('nike|pe','Nike','Product Engineer II','https://nike.example/job','new')")
        c.commit()
        self.log = os.path.join(self.tmp.name, "fill_last.log")

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_report_is_saved_with_the_log_of_that_job(self):
        open(self.log, "w").write("2026-11-18T10:00 nike|pe (workday) exit 0\nfilled 12, failed: Country")
        r = radar.fill_issue("nike|pe", kind="empty", note="Country was left blank", log_file=self.log)
        self.assertTrue(r["ok"])
        (i,) = radar.fill_issues()
        self.assertEqual((i["company"], i["role"], i["kind"], i["note"], i["what"]), ("Nike", "Product Engineer II", "empty", "Country was left blank", "Fields were left empty"))
        self.assertIn("failed: Country", i["log"])
        self.assertEqual(radar.db().execute("SELECT state FROM jobs WHERE id='nike|pe'").fetchone()[0], "new")

    def test_log_of_another_job_is_not_attached(self):
        open(self.log, "w").write("2026-11-18T10:00 stripe|swe (greenhouse) exit 0\nfilled 30")
        radar.fill_issue("nike|pe", kind="wrong", log_file=self.log)
        self.assertEqual(radar.fill_issues()[0]["log"], "")

    def test_a_kind_is_required_and_other_needs_words(self):
        self.assertFalse(radar.fill_issue("nike|pe", kind="", log_file=self.log)["ok"])
        self.assertFalse(radar.fill_issue("nike|pe", kind="other", note="  ", log_file=self.log)["ok"])
        self.assertFalse(radar.fill_issue("nope", kind="empty", log_file=self.log)["ok"])
        self.assertEqual(radar.fill_issues(), [])

    def test_update_replaces_and_remove_deletes(self):
        radar.fill_issue("nike|pe", kind="empty", log_file=self.log)
        radar.fill_issue("nike|pe", kind="blank", note="tab closed", log_file=self.log)
        self.assertEqual([i["kind"] for i in radar.fill_issues()], ["blank"])
        self.assertTrue(radar.fill_issue("nike|pe", undo=True)["ok"])
        self.assertEqual(radar.fill_issues(), [])

    def test_a_filled_form_that_is_not_in_the_scan_can_be_reported_by_name(self):
        r = radar.fill_issue(company="Intel", role="AI Frameworks Engineer", kind="stopped", log_file=self.log)
        self.assertTrue(r["ok"])
        self.assertEqual(radar.fill_issues()[0]["key"], "row:Intel|AI Frameworks Engineer")


if __name__ == "__main__":
    unittest.main()
