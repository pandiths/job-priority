"""The fillers' "don't submit" guard must only hold while a filler is working: left on, it swallows Skanda's own
click on Submit (Woven by Toyota and Palantir Lever forms, 2026-11-16)."""
import os
import re
import subprocess
import unittest

import radar
import scoring


class FillGuard(unittest.TestCase):
    def test_every_template_guard_is_conditional_and_released(self):
        for name in ("lever_fill.template.js", "ashby_fill.template.js", "gh_fill.template.js"):
            src = open(os.path.join(scoring.JOBSEARCH, name)).read()
            # every preventDefault in a guard sits behind the window.__claudeFill switch
            for m in re.finditer(r"e\.preventDefault\(\); e\.stopImmediatePropagation\(\);", src):
                self.assertIn("window.__claudeFill", src[max(0, m.start() - 60):m.start()], name)
            self.assertRegex(src, r"__claudeFill\s*=\s*false|GUARD\(p,\s*false\)", name)

    def test_no_other_filler_blocks_clicks_or_submits(self):
        """The Workday filler, the general filler and the extension must hold no guard at all."""
        files = [os.path.join(scoring.JOBSEARCH, "wdg", "fill_all.js"), os.path.join(scoring.JOBSEARCH, "cdp_run.js")]
        for d in ("apply", "extension"):
            files += [os.path.join(radar.D, d, f) for f in os.listdir(os.path.join(radar.D, d)) if f.endswith((".js", ".mjs", ".cjs")) and f != "release_guard.js"]
        for f in files:
            src = open(f).read()
            for m in re.finditer(r"preventDefault\(\)|stopImmediatePropagation\(\)|addEventListener\(['\"]submit", src):
                self.assertIn("window.__claudeFill", src[max(0, m.start() - 80):m.start()], f)

    def test_release_runs_the_release_script_and_reports_blocked_tabs(self):
        calls = []

        class R:
            stdout = 'GUARD {"released":1,"blocked":["https://jobs.lever.co/x/apply"]}\n'

        def run(cmd, **k):
            calls.append(cmd)
            return R()
        self.assertEqual(radar.release_guards(run=run), ["https://jobs.lever.co/x/apply"])
        self.assertTrue(calls[0][-1].endswith("release_guard.js"))

    def test_release_never_raises(self):
        def boom(cmd, **k):
            raise subprocess.TimeoutExpired(cmd, 1)
        self.assertEqual(radar.release_guards(run=boom), [])
        self.assertEqual(radar.release_guards(run=lambda cmd, **k: None), [])

    def test_release_script_only_switches_the_guard_off(self):
        src = open(os.path.join(radar.D, "apply", "release_guard.js")).read()
        self.assertIn("window.__claudeFill = false", src)
        self.assertNotRegex(src, r"\.click\(|\.submit\(|requestSubmit")


class DailyScanStart(unittest.TestCase):
    """The daily scan waits out a short remainder of the 6-hour gap; nothing ever shortens the gap."""

    def test_no_recent_scan_means_go(self):
        self.assertEqual(radar.scan_start(0, daily=True), "go")
        self.assertEqual(radar.scan_start(0, daily=False), "go")

    def test_the_daily_scan_waits_when_the_gap_ends_within_the_hour(self):
        self.assertEqual(radar.scan_start(0.5, daily=True), 0.5 * 3600 + 5)

    def test_a_long_remainder_or_a_manual_scan_is_skipped(self):
        self.assertEqual(radar.scan_start(3, daily=True), "skip")
        self.assertEqual(radar.scan_start(0.5, daily=False), "skip")


class FillAnyway(unittest.TestCase):
    """The 85 check can be lifted by Skanda's own "Fill anyway", and by nothing else."""

    def test_passing_resume_fills(self):
        self.assertIsNone(radar.fill_allowed({"state": "ready", "passed": True, "pages": 1}))

    def test_low_score_is_refused_unless_he_says_fill_anyway(self):
        low = {"state": "ready", "passed": False, "pages": 1, "ats_after": 82.8}
        self.assertIn("passes the ATS check", radar.fill_allowed(low))
        self.assertIsNone(radar.fill_allowed(low, below_gate=True))

    def test_fill_anyway_never_lifts_a_missing_or_long_resume(self):
        self.assertIn("Prepare the resume first", radar.fill_allowed({"state": "none"}, below_gate=True))
        self.assertIn("one page", radar.fill_allowed({"state": "ready", "passed": False, "pages": 2, "ats_after": 90}, below_gate=True))


if __name__ == "__main__":
    unittest.main()


class BlockNote(unittest.TestCase):
    def test_fill_result_names_radars_own_block_first(self):
        line = radar.block_note({"id": "x"}, eval_of={"block": "Security clearance"})
        self.assertEqual(len(line), 1)
        self.assertTrue(line[0].startswith("!! ") and "Security clearance" in line[0])
        self.assertEqual(radar.block_note({"id": "x"}, eval_of={"block": ""}), [])
        self.assertEqual(radar.block_note({"id": "no such job"}), [])
        src = open(radar.__file__).read()
        self.assertIn("needs_you=block_note(job) + ", src)


class WorkdayHandoff(unittest.TestCase):
    """A careers page that opens its Apply link on Workday in a new tab: the Workday filler takes over that tab."""
    JOB = dict(id="caremark|aiengineer", url="https://jobs.cvshealth.com/us/en/job/R1094134/AI-Engineer")

    def test_finds_the_workday_tab_with_the_same_requisition(self):
        tabs = [dict(type="page", url=self.JOB["url"]),
                dict(type="page", url="https://cvshealth.wd1.myworkdayjobs.com/CVS_Health_Careers/job/NY---Work-from-hom/AI-Engineer_R1094134/apply?source=CareerMarketingSite")]
        self.assertEqual(radar.workday_tab_for(self.JOB, tabs), "https://cvshealth.wd1.myworkdayjobs.com/CVS_Health_Careers/job/NY---Work-from-hom/AI-Engineer_R1094134")

    def test_ignores_other_jobs_and_workday_postings_themselves(self):
        other = [dict(type="page", url="https://cvshealth.wd1.myworkdayjobs.com/CVS_Health_Careers/job/NY/Data-Engineer_R2000001/apply/applyManually")]
        self.assertIsNone(radar.workday_tab_for(self.JOB, other))
        self.assertIsNone(radar.workday_tab_for(dict(url="https://x.wd1.myworkdayjobs.com/en-US/S/job/A/B_R1094134"), other))
        self.assertIsNone(radar.workday_tab_for(dict(url="https://careers.example.com/jobs/ai-engineer"), other))
