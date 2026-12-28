"""Workday watch: after a fill stops on a page the user must fix, Radar refills once the tab moves on. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402

JOB = dict(id="intel|x", url="https://intel.wd1.myworkdayjobs.com/en-US/External/job/US-Arizona-Phoenix/AI-Dev_JR0288049")


def steps(*seq):
    it = iter(seq)
    last = [seq[-1]]
    return lambda url: next(it, last[0])


class WdKey(unittest.TestCase):
    def test_job_slug_from_each_url_shape(self):
        self.assertEqual(radar.wd_key(JOB["url"]), "AI-Dev_JR0288049")
        self.assertEqual(radar.wd_key(JOB["url"] + "/apply/applyManually"), "AI-Dev_JR0288049")
        self.assertEqual(radar.wd_key("https://ebay.wd5.myworkdayjobs.com/en-US/apply/job/Austin/Full-Stack_R0076602"), "Full-Stack_R0076602")


class Watch(unittest.TestCase):
    def run_watch(self, step_fn, refill_results):
        calls = []

        def refill(job):
            calls.append(job["id"])
            return refill_results.pop(0) if refill_results else {"ok": True}
        t = radar.watch_workday(JOB, minutes=0.02, poll=0, step=step_fn, refill=refill)
        t.join(5)
        return calls

    def test_refills_once_the_tab_moves_past_the_stuck_page(self):
        calls = self.run_watch(steps("step 3 Application Questions", "step 3 Application Questions", "step 4 Voluntary Disclosures"), [])
        self.assertEqual(calls, ["intel|x"])
        self.assertNotIn("intel|x", radar.WATCHING)

    def test_does_nothing_while_the_user_is_still_on_the_page(self):
        calls = self.run_watch(steps("step 3 Application Questions"), [])
        self.assertEqual(calls, [])

    def test_stops_when_the_tab_is_closed(self):
        calls = self.run_watch(steps("step 3 Application Questions", "NO_TAB", "step 4 Voluntary Disclosures"), [])
        self.assertEqual(calls, [])

    def test_waits_for_another_form_then_refills(self):
        calls = self.run_watch(steps("step 3", "step 4", "step 4"), [{"ok": False, "error": "Another form is being filled. Try again in a minute."}])
        self.assertEqual(calls, ["intel|x", "intel|x"])


class WatchKeepsThePress(unittest.TestCase):
    """The refill is the same Fill press carrying on: it must keep "Fill anyway", or the 85 check refuses it silently."""

    def watch(self, result, **kw):
        seen, notes = [], []
        masters = self.masters = []
        old = radar.fill, radar.note_refill_refused
        radar.fill = lambda job, below_gate=False, he_says_open=False, master=False: (masters.append(master), seen.append((below_gate, he_says_open)))[1] or result
        radar.note_refill_refused = lambda job, why, log_file=None: notes.append(why)
        try:
            radar.watch_workday(JOB, minutes=0.02, poll=0, step=steps("step 1", "step 2"), **kw).join(5)
        finally:
            radar.fill, radar.note_refill_refused = old
        return seen, notes

    def test_fill_anyway_carries_into_the_refill(self):
        self.assertEqual(self.watch({"ok": True}, below_gate=True, he_says_open=True), ([(True, True)], []))

    def test_a_normal_fill_does_not_gain_the_override(self):
        self.assertEqual(self.watch({"ok": True})[0], [(False, False)])

    def test_master_resume_carries_into_the_refill(self):
        self.watch({"ok": True}, master=True)
        self.assertEqual(self.masters, [True])
        self.watch({"ok": True})
        self.assertEqual(self.masters, [False])

    def test_a_refused_refill_is_written_down(self):
        self.assertEqual(self.watch({"ok": False, "error": "Prepare the resume first."})[1], ["Prepare the resume first."])


if __name__ == "__main__":
    unittest.main()
