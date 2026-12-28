"""Apply 10: picks the best fillable jobs from one source, prepares and fills them one by one, never past the gate. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402


def job(i, score=70, sources=("Jobright GitHub",), company=None, **kw):
    d = dict(id=f"j{i}", company=company or f"Co{i}", title=f"Role {i}", score=score, sources=list(sources), state="new", bucket="strong", fillable=True, eval={})
    d.update(kw)
    return d


class Candidates(unittest.TestCase):
    def test_only_this_source_open_fillable_best_first_one_per_company(self):
        jobs = [job(1, 60), job(2, 90), job(3, 80, sources=("Greenhouse",)), job(4, 85, fillable=False), job(5, 70, bucket="filled"),
                job(6, 75, bucket="blocked"), job(7, 65, state="dismissed"), job(8, 88, company="Co2"), job(9, 72, sources=("SimplifyJobs", "Lever")),
                job(10, 99, eval={"cooldown": "applied here last week"}), job(11, 50, sources=("Jobright",))]
        self.assertEqual([j["id"] for j in radar.batch_candidates("github", jobs)], ["j2", "j9", "j1"])
        self.assertEqual([j["id"] for j in radar.batch_candidates("jobright", jobs)], ["j11"])
        self.assertEqual([j["id"] for j in radar.batch_candidates("all", jobs)], ["j2", "j3", "j9", "j1", "j11"])


class Run(unittest.TestCase):
    def setUp(self):
        radar.BATCH.update(running=False, stop=False, source="github", items=[], note="")

    def run_batch(self, cands, states, fills, want=2):
        """states: job id -> list of prep_status answers in order; fills: job id -> fill result."""
        calls = []

        def status(j):
            s = states[j["id"]]
            return s.pop(0) if len(s) > 1 else s[0]

        def prepare(j):
            calls.append(("prepare", j["id"]))
            return {"state": "running"}

        def do_fill(j, **kw):
            calls.append(("fill", j["id"], kw))
            return fills[j["id"]]
        n = radar.batch_run(cands, want=want, row=lambda i: dict(id=i), status=status, prepare=prepare, do_fill=do_fill, sleep=lambda s: None)
        return n, calls, {i["id"]: i["step"] for i in radar.BATCH["items"]}

    def test_prepares_then_fills_and_stops_at_the_target(self):
        ready = {"state": "ready", "passed": True, "pages": 1, "ats_after": 91}
        n, calls, steps = self.run_batch([job(1), job(2), job(3)], {"j1": [{"state": "none"}, {"state": "running"}, ready], "j2": [ready], "j3": [ready]},
                                         {"j1": {"ok": True, "needs_you": ["?? one"]}, "j2": {"ok": True, "needs_you": []}, "j3": {"ok": True}})
        self.assertEqual(n, 2)
        self.assertEqual(calls, [("prepare", "j1"), ("fill", "j1", {}), ("fill", "j2", {})])  # j2 had a resume; j3 not needed
        self.assertEqual(steps, {"j1": "filled", "j2": "filled"})

    def test_a_resume_under_the_gate_is_skipped_never_filled(self):
        low = {"state": "ready", "passed": False, "pages": 1, "ats_after": 82.8}
        ready = {"state": "ready", "passed": True, "pages": 1, "ats_after": 90}
        n, calls, steps = self.run_batch([job(1), job(2)], {"j1": [low], "j2": [ready]}, {"j2": {"ok": True}})
        self.assertEqual((n, steps), (1, {"j1": "skipped", "j2": "filled"}))
        self.assertEqual(calls, [("fill", "j2", {})])  # no below_gate, no he_says_open, ever

    def test_a_failed_fill_moves_on_but_a_hidden_chrome_stops_the_batch(self):
        ready = {"state": "ready", "passed": True, "pages": 1, "ats_after": 90}
        n, _, steps = self.run_batch([job(1), job(2), job(3)], {"j1": [ready], "j2": [ready], "j3": [ready]},
                                     {"j1": {"ok": False, "error": "This site has no automatic filler yet."}, "j2": {"ok": False, "error": "The job-search Chrome window is hidden"}, "j3": {"ok": True}})
        self.assertEqual((n, steps), (0, {"j1": "failed", "j2": "failed"}))
        self.assertTrue(radar.BATCH["note"].startswith("Stopped"))

    def test_a_form_with_the_wrong_resume_or_a_wrong_visa_answer_is_not_counted(self):
        ready = {"state": "ready", "passed": True, "pages": 1, "ats_after": 90}
        n, _, steps = self.run_batch([job(1), job(2), job(3)], {"j1": [ready], "j2": [ready], "j3": [ready]},
                                     {"j1": {"ok": True, "needs_you": ['!! Wrong resume on the form: it holds "old.pdf", not the one tailored for this job (new.pdf). Replace it before submitting.']},
                                      "j2": {"ok": True, "needs_you": ['!! WRONG visa answer: "Will you require sponsorship?" is "No", should be Yes. Fix it before submitting.']},
                                      "j3": {"ok": True, "needs_you": ["?? Couldn't confirm the tailored resume is attached (x). Check the resume box before submitting."]}}, want=3)
        self.assertEqual((n, steps), (1, {"j1": "failed", "j2": "failed", "j3": "filled"}))
        self.assertTrue(radar.BATCH["items"][0]["note"].startswith("Filled, but not right yet: Wrong resume"))
        self.assertFalse(radar.BATCH["note"].startswith("Stopped"))

    def test_stop_ends_before_the_next_job(self):
        radar.BATCH["stop"] = True
        n, calls, steps = self.run_batch([job(1)], {"j1": [{"state": "ready", "passed": True}]}, {"j1": {"ok": True}})
        self.assertEqual((n, calls, steps), (0, [], {}))

    def test_tries_at_most_twice_the_target(self):
        low = {"state": "ready", "passed": False, "pages": 1, "ats_after": 70}
        n, _, steps = self.run_batch([job(i) for i in range(9)], {f"j{i}": [low] for i in range(9)}, {}, want=2)
        self.assertEqual((n, len(steps)), (0, 4))


class Start(unittest.TestCase):
    def test_refuses_unknown_source_empty_list_and_a_second_batch(self):
        radar.BATCH.update(running=False, stop=False, items=[], note="")
        self.assertIn("Unknown", radar.batch_start("linkedin", jobs=[])["error"])
        self.assertIn("No open", radar.batch_start("jobright", jobs=[job(1)])["error"])
        radar.BATCH["running"] = True
        try:
            self.assertIn("already running", radar.batch_start("github", jobs=[job(1)])["error"])
        finally:
            radar.BATCH["running"] = False


if __name__ == "__main__":
    unittest.main()
