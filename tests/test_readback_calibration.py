import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

import radar


def mem_db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""CREATE TABLE jobs(company TEXT, title TEXT, eval TEXT);
        CREATE TABLE apply_scores(company TEXT, role TEXT, score REAL, at TEXT, PRIMARY KEY(company, role));
        CREATE TABLE visa_checks(id TEXT PRIMARY KEY, at TEXT, result TEXT);""")
    return c


JOB = {"id": "acme|swe", "url": "https://jobs.lever.co/acme/e500bcf3-19d8-4d3c-b340-4d76e4a55b40", "company": "Acme", "title": "SWE"}


class VisaReadback(unittest.TestCase):
    def run_with(self, checked):
        c = mem_db()
        fake = lambda *a, **k: SimpleNamespace(stdout=json.dumps({"checked": checked}))
        with mock.patch.object(radar, "db", return_value=c):
            return radar.visa_readback(JOB, run=fake), c

    def test_wrong_answer_is_flagged_first_and_saved(self):
        r, c = self.run_with([{"question": "Will you require sponsorship?", "answer": "No", "expected": "Yes", "status": "wrong"},
                              {"question": "Authorized to work?", "answer": "Yes", "expected": "Yes", "status": "ok"}])
        self.assertTrue(r["lines"][0].startswith("!! WRONG visa answer"))
        self.assertEqual(c.execute("SELECT count(*) FROM visa_checks").fetchone()[0], 1)

    def test_all_ok_says_so(self):
        r, _ = self.run_with([{"question": "Authorized to work?", "answer": "Yes", "expected": "Yes", "status": "ok"}])
        self.assertEqual(r["lines"], ["Visa answers read back: all 1 match your standing answers."])

    def test_no_tab_never_fails_the_fill(self):
        fake = lambda *a, **k: SimpleNamespace(stdout=json.dumps({"error": "No open tab for this job."}))
        r = radar.visa_readback(JOB, run=fake)
        self.assertEqual(r["checked"], [])
        self.assertIn("Check them yourself", r["lines"][0])


class Calibration(unittest.TestCase):
    def test_bands_and_abbreviated_titles(self):
        c = mem_db()
        hi = {"parts": {"fit": 90, "timing": 0, "level": 90, "sponsor": 90, "brand": 90, "location": 100}}
        lo = {"parts": {"fit": 50, "timing": 100, "level": 50, "sponsor": 50, "brand": 50, "location": 50}}
        c.execute("INSERT INTO jobs VALUES('Acme','Software Engineer II, Backend',?)", (json.dumps(hi),))
        c.execute("INSERT INTO jobs VALUES('Beta','Forward Deployed Engineer',?)", (json.dumps(lo),))
        apps = [dict(company="Acme", role="SWE II Backend", outcome="interview"),
                dict(company="Beta", role="FDE", outcome="rejected"),
                dict(company="Gamma", role="Data Engineer", outcome="")]
        r = radar.calibration(c, apps)
        rows = {x["band"]: x for x in r["rows"]}
        self.assertEqual(rows["80 and up"]["positive"], 1)   # posting age ignored: timing 0 doesn't drag it down
        self.assertEqual(rows["under 70"]["rejected"], 1)
        self.assertEqual(rows["not scored by Radar"]["applied"], 1)
        self.assertFalse(r["enough"])


if __name__ == "__main__":
    unittest.main()
