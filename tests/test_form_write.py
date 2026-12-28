"""Ask Claude to write answers: tab matching and the read -> write -> fill flow, with Chrome and Claude faked."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402


class TabKey(unittest.TestCase):
    def test_each_board(self):
        self.assertEqual(radar.tab_key("https://jobs.ashbyhq.com/writer/ce86adec-e8ce-4bbf-a706-43795a982de6"), "ce86adec-e8ce-4bbf-a706-43795a982de6")
        self.assertEqual(radar.tab_key("https://job-boards.greenhouse.io/stripe/jobs/8332676"), "token=8332676")
        self.assertEqual(radar.tab_key("https://stripe.com/jobs/search?gh_jid=8332676"), "token=8332676")
        self.assertEqual(radar.tab_key("https://intel.wd1.myworkdayjobs.com/en-US/External/job/US-AZ/AI-Dev_JR0288049"), "AI-Dev_JR0288049")


class Flow(unittest.TestCase):
    def fake(self, questions, answers):
        calls = []

        class P:
            def __init__(self, out): self.stdout, self.stderr = out, ""

        def run(cmd, input=None, **kw):
            calls.append((os.path.basename(cmd[1]), cmd[2] if len(cmd) > 2 else "", input))
            if cmd[1].endswith("tab_text.mjs") and cmd[2] == "read":
                return P(json.dumps({"questions": questions}))
            if cmd[1].endswith("form_writer.mjs"):
                return P(json.dumps({"answers": answers}))
            return P(json.dumps({"filled": [{"id": a["id"]} for a in json.loads(input)]}))
        return run, calls

    def test_only_empty_questions_are_written_and_left_ones_are_not_typed(self):
        qs = [dict(id="q0", label="Why us?", max=0, value=""), dict(id="q1", label="Portfolio", max=0, value="https://x"), dict(id="q2", label="Salary?", max=0, value="")]
        ans = [dict(id="q0", answer="Because…", leave=False, reason="", facts_used=["agents"]), dict(id="q2", answer="", leave=True, reason="salary", facts_used=[])]
        run, calls = self.fake(qs, ans)
        r = radar.form_write(dict(id="w", company="Writer", title="SWE", url="https://jobs.ashbyhq.com/writer/ce86adec-e8ce-4bbf-a706-43795a982de6", text="jd"), run=run)
        sent = json.loads(calls[1][2])["questions"]
        self.assertEqual([q["id"] for q in sent], ["q0", "q2"])  # the filled portfolio box is not rewritten
        self.assertEqual(json.loads(calls[2][2]), [{"id": "q0", "answer": "Because…"}])  # the left question is not typed
        self.assertEqual([(a["filled"], a["left"]) for a in r["answers"]], [(True, False), (False, True)])

    def test_rewrite_request_includes_filled_questions(self):
        run, calls = self.fake([dict(id="q0", label="Why us?", max=0, value="old")], [])
        radar.form_write(dict(id="w", company="W", title="S", url="https://jobs.ashbyhq.com/w/ce86adec-e8ce-4bbf-a706-43795a982de6", text=""), "rewrite it shorter", run=run)
        self.assertEqual([q["id"] for q in json.loads(calls[1][2])["questions"]], ["q0"])


if __name__ == "__main__":
    unittest.main()
