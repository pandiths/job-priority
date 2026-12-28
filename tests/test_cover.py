"""Cover letter on every form (Skanda, 2026-11-17): after each fill Radar checks the form for a place that takes one,
attaches or pastes it, and says what happened. A miss is never silent."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402
import scoring  # noqa: E402

JOB = dict(id="acme|swe", company="Acme", title="Software Engineer", url="https://jobs.example.com/acme/1")


class CoverReadback(unittest.TestCase):
    def lines(self, result):
        run = lambda cmd, **kw: mock.Mock(stdout=json.dumps(result))
        with mock.patch.object(radar, "job_tab_key", return_value="acme/1"):
            return radar.cover_readback(JOB, "/x/Skanda_Pandith_CoverLetter_AcmeSWE.pdf", run=run)

    def test_every_outcome_is_reported_and_a_miss_is_loud(self):
        self.assertIn("attached", self.lines(dict(status="attached", box="Cover Letter"))[0])
        self.assertIn("pasted as text", self.lines(dict(status="pasted", box="Add a cover letter"))[0])
        self.assertIn("is on the form", self.lines(dict(status="already", box="Cover Letter", file="mine.pdf"))[0])
        self.assertIn("no place for a cover letter", self.lines(dict(status="no_box"))[0])
        for st in ("failed", "no_file"):
            self.assertTrue(self.lines(dict(status=st, box="Cover Letter"))[0].startswith("!! "), st)
        self.assertTrue(self.lines(dict(status="error", error="No open tab for this job."))[0].startswith("?? "))

    def test_a_broken_check_never_breaks_the_fill(self):
        def boom(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 90)
        with mock.patch.object(radar, "job_tab_key", return_value="acme/1"):
            self.assertTrue(radar.cover_readback(JOB, "/x/c.pdf", run=boom)[0].startswith("?? "))

    def test_fill_runs_the_check_and_workday_gets_the_cover_letter_path(self):
        src = open(radar.__file__).read()
        self.assertIn("cover_readback(job, cover)", src)
        self.assertIn("WD_COVER=cover", src)
        self.assertIn("ensure_cover(job, name, out, cover)", src)
        wd = open(os.path.join(scoring.JOBSEARCH, "wdg", "fill_all.js")).read()
        self.assertIn("process.env.WD_COVER", wd)
        self.assertIn("the resume is back in place", wd)  # a one-file site keeps the resume, not the cover letter
        ashby = open(os.path.join(scoring.JOBSEARCH, "ashby_fill.template.js")).read()
        self.assertIn('[class*="description"]', ashby)  # the box's small print names the cover letter (Snowflake)

    def test_check_script_cannot_click(self):
        src = open(os.path.join(radar.D, "apply", "cover_check.cjs")).read()
        for bad in (".click(", ".submit(", "requestSubmit", ".press("):
            self.assertNotIn(bad, src)


class EnsureCover(unittest.TestCase):
    def test_missing_letter_is_written_from_the_saved_posting(self):
        with tempfile.TemporaryDirectory() as out:
            cover = os.path.join(out, "Skanda_Pandith_CoverLetter_AcmeSWE.pdf")
            calls = []
            self.assertFalse(radar.ensure_cover(JOB, "AcmeSWE", out, cover, run=lambda cmd, **kw: calls.append(cmd)))  # no posting text saved: nothing to build from
            self.assertEqual(calls, [])
            open(os.path.join(out, "AcmeSWE.jd.txt"), "w").write("Python, APIs")

            def run(cmd, **kw):
                calls.append((cmd[1:], kw["env"]["TAILOR_OUT"]))
                open(cover, "w").write("pdf")
            self.assertTrue(radar.ensure_cover(JOB, "AcmeSWE", out, cover, run=run))
            self.assertEqual(calls[0][0][1:], ["Acme", "Software Engineer", os.path.join(out, "AcmeSWE.jd.txt"), "AcmeSWE"])
            self.assertEqual(calls[0][1], out)
            self.assertTrue(radar.ensure_cover(JOB, "AcmeSWE", out, cover, run=lambda *a, **k: self.fail("already there")))
