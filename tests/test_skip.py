"""Skip button: a skipped job leaves the working lists and can be brought back; a filled form's tracker row follows it;
a submitted application is never touched. Tracker status changes must hit the exact role only."""
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402
import scoring  # noqa: E402


def rows(*r):
    by = {}
    for i, (co, role, st) in enumerate(r):
        by.setdefault(scoring.company_key(co), []).append(dict(company=co, role=role, status=st, date="2026-11-17", notes="", i=i, tokens=scoring.tokens(role)))
    return by


class Skip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tracker = rows()
        self.p = [mock.patch.object(radar, "DB", os.path.join(self.tmp.name, "t.db")), mock.patch.object(scoring, "tracker_rows", side_effect=lambda: self.tracker)]
        for p in self.p:
            p.start()
        c = radar.db()
        for jid, co, title in (("twilio|se", "Twilio", "Software Engineer (L2)"), ("c3|fde", "C3 AI", "Forward Deployed Engineer - Federal"), ("oracle|pse", "Oracle", "Platform Software Engineer")):
            c.execute("INSERT INTO jobs(id,company,title,state) VALUES(?,?,?,'new')", (jid, co, title))
        c.commit()
        self.calls = []
        self.run = lambda cmd, **kw: self.calls.append(cmd[2:])

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def state(self, jid):
        return radar.db().execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0]

    def test_unfilled_job_is_skipped_without_touching_the_tracker_and_comes_back(self):
        self.assertTrue(radar.skip_job("twilio|se", run=self.run)["ok"])
        self.assertEqual((self.state("twilio|se"), self.calls), ("dismissed", []))
        self.assertIsNotNone(radar.db().execute("SELECT at FROM skips WHERE job_id='twilio|se'").fetchone())
        self.assertTrue(radar.skip_job("twilio|se", undo=True, run=self.run)["ok"])
        self.assertEqual((self.state("twilio|se"), self.calls), ("new", []))
        self.assertIsNone(radar.db().execute("SELECT at FROM skips WHERE job_id='twilio|se'").fetchone())

    def test_filled_form_goes_to_skipped_in_the_tracker_and_undo_restores_its_status(self):
        self.tracker = rows(("C3 AI", "Forward Deployed Engineer - Federal", "NEEDS YOU"))
        radar.skip_job("c3|fde", run=self.run)
        self.assertEqual(self.calls, [["set", "C3 AI", "=Forward Deployed Engineer - Federal", "SKIPPED"]])
        self.tracker = rows(("C3 AI", "Forward Deployed Engineer - Federal", "SKIPPED"))
        radar.skip_job("c3|fde", undo=True, run=self.run)
        self.assertEqual(self.calls[-1], ["set", "C3 AI", "=Forward Deployed Engineer - Federal", "NEEDS YOU"])
        self.assertEqual(self.state("c3|fde"), "new")

    def test_submitted_application_cannot_be_skipped(self):
        self.tracker = rows(("Oracle", "Platform Software Engineer", "SUBMITTED"))
        r = radar.skip_job("oracle|pse", run=self.run)
        self.assertFalse(r["ok"])
        self.assertEqual((self.state("oracle|pse"), self.calls), ("new", []))
        self.assertFalse(radar.skip_job("nope", run=self.run)["ok"])


class TrackerExactRole(unittest.TestCase):
    def test_equals_prefix_changes_only_that_role(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(os.path.join(scoring.JOBSEARCH, "tracker.py"), d)
            os.mkdir(os.path.join(d, "Downloads"))
            with open(os.path.join(d, "applications.csv"), "w", newline="") as f:
                w = csv.writer(f)
                w.writerows([["date", "company", "role", "status", "resume_file", "notes"],
                             ["2026-11-01", "Snowflake", "Software Engineer", "FILLED - TAB OPEN", "", ""],
                             ["2026-11-02", "Snowflake", "Software Engineer, Identity & Access Management", "SUBMITTED", "", ""]])
            subprocess.run([sys.executable, os.path.join(d, "tracker.py"), "set", "Snowflake", "=Software Engineer", "SKIPPED"], env=dict(os.environ, HOME=d), capture_output=True, check=True)
            with open(os.path.join(d, "applications.csv")) as f:
                got = {r["role"]: r["status"] for r in csv.DictReader(f)}
            self.assertEqual(got, {"Software Engineer": "SKIPPED", "Software Engineer, Identity & Access Management": "SUBMITTED"})
