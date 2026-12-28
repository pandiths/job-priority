import sqlite3
import unittest
from unittest import mock

import learn
import radar

SNOW = {"id": "snow|iam", "company": "Snowflake", "title": "SWE IAM", "url": "https://jobs.ashbyhq.com/snowflake/d699971b-0c25-48e4-8733-7e8bd2328536"}
ACME = {"id": "acme|swe", "company": "Acme", "title": "SWE", "url": "https://jobs.ashbyhq.com/acme/e500bcf3-19d8-4d3c-b340-4d76e4a55b40"}


def mem():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(learn.SCHEMA)
    return c


def f(id, label, value="", type="text", options=None):
    return dict(id=id, label=label, value=value, type=type, options=options or [])


class Learning(unittest.TestCase):
    def review(self, c, job, radar_fields, your_fields):
        learn.record(c, job["id"], radar_fields, "2026-11-14T10:00", radar=True)
        learn.record(c, job["id"], your_fields, "2026-11-14T10:05")
        return learn.relearn(c, job, "2026-11-14T10:05")

    def test_changed_and_added_answers_are_lessons(self):
        c = mem()
        got = self.review(c, SNOW,
                          [f(0, "How did you hear about us?*", "LinkedIn", "select", ["LinkedIn", "Company website"]), f(1, "Where have you most recently worked?"), f(2, "Full Name", "Skanda")],
                          [f(0, "How did you hear about us?*", "Company website", "select", ["LinkedIn", "Company website"]), f(1, "Where have you most recently worked?", "Software Solutions USA"), f(2, "Full Name", "Skanda")])
        self.assertEqual({(l["label"], l["radar"], l["yours"]) for l in got},
                         {("How did you hear about us?*", "LinkedIn", "Company website"), ("Where have you most recently worked?", "", "Software Solutions USA")})

    def test_cleared_field_is_not_a_lesson(self):
        c = mem()
        self.assertEqual(self.review(c, SNOW, [f(0, "Website", "x.com")], [f(0, "Website", "")]), [])

    def test_radar_refill_does_not_overwrite_its_own_baseline(self):
        c = mem()
        learn.record(c, SNOW["id"], [f(0, "Pronouns", "")], "t1", radar=True)
        learn.record(c, SNOW["id"], [f(0, "Pronouns", "he/him")], "t2")
        learn.record(c, SNOW["id"], [f(0, "Pronouns", "he/him")], "t3", radar=True)  # Fill pressed again
        self.assertEqual([l["yours"] for l in learn.relearn(c, SNOW, "t3")], ["he/him"])

    def test_later_radar_pass_is_not_his_lesson(self):
        c = mem()
        learn.record(c, SNOW["id"], [f(0, "Employer", "")], "t1", radar=True)   # site filler left it blank
        learn.record(c, SNOW["id"], [f(0, "Employer", "")], "t2")                # he hasn't touched it
        learn.record(c, SNOW["id"], [f(0, "Employer", "Acme")], "t3", radar=True)  # Radar's finishing pass filled it
        self.assertEqual(learn.relearn(c, SNOW, "t3"), [])

    def test_radar_fill_replaces_first_seen_baseline(self):
        c = mem()
        learn.record(c, SNOW["id"], [f(0, "City", "")], "t1")  # watcher saw the blank page first
        learn.record(c, SNOW["id"], [f(0, "City", "Sunnyvale")], "t2", radar=True)
        learn.record(c, SNOW["id"], [f(0, "City", "Sunnyvale")], "t3")
        self.assertEqual(learn.relearn(c, SNOW, "t3"), [])

    def test_never_used_automatically(self):
        for label, typ, ans in [("Will you require sponsorship?", "radio", "Yes"), ("Desired salary", "text", "150000"),
                                ("I agree to the privacy notice", "checkbox", "checked"), ("Why do you want to join?", "textarea", "Because"),
                                ("Anything else?", "text", "x" * 200)]:
            self.assertFalse(learn.usable(dict(label=label, type=typ, yours=ans, company="Snowflake"), "Acme"), label)

    def test_company_specific_answer_stays_with_company(self):
        l = dict(label="Have you worked at Snowflake before?", type="radio", yours="No", company="Snowflake")
        self.assertTrue(learn.usable(l, "Snowflake"))
        self.assertFalse(learn.usable(l, "Acme"))

    def test_answers_for_next_form(self):
        c = mem()
        self.review(c, SNOW,
                    [f(0, "How did you hear about us?", "LinkedIn", "select", ["LinkedIn", "Company website"]), f(1, "Where have you most recently worked?")],
                    [f(0, "How did you hear about us?", "Company website", "select", ["LinkedIn", "Company website"]), f(1, "Where have you most recently worked?", "Software Solutions USA")])
        form = [f(5, "How did you hear about us? *", "LinkedIn", "select", ["LinkedIn", "Company Website", "Referral"]),  # Radar's old answer again
                f(6, "Where have you most recently worked", ""),
                f(7, "Phone", "")]
        got = {a["id"]: (a["answer"], a["replace"]) for a in learn.answers_for(form, learn.bank(c, "Acme"))}
        self.assertEqual(got, {5: ("Company Website", True), 6: ("Software Solutions USA", False)})

    def test_leaves_a_different_existing_answer(self):
        c = mem()
        self.review(c, SNOW, [f(0, "Preferred name", "")], [f(0, "Preferred name", "Skanda")])
        self.assertEqual(learn.answers_for([f(1, "Preferred name", "Sk")], learn.bank(c, "Acme")), [])

    def test_option_missing_skips(self):
        c = mem()
        self.review(c, SNOW, [f(0, "Pick", "A", "radio", ["A", "B"])], [f(0, "Pick", "B", "radio", ["A", "B"])])
        self.assertEqual(learn.answers_for([f(1, "Pick", "", "radio", ["A", "C"])], learn.bank(c, "Acme")), [])

    def test_forgotten_lesson_not_used(self):
        c = mem()
        self.review(c, SNOW, [f(0, "Preferred name", "")], [f(0, "Preferred name", "Skanda")])
        c.execute("INSERT INTO lessons_forgotten VALUES(?,?,?)", (learn.key("Preferred name"), "skanda", "t"))
        self.assertEqual(learn.bank(c, "Acme"), [])

    def test_prompt_block(self):
        self.assertEqual(learn.prompt_block([]), "")
        self.assertIn('"Pronouns" -> he/him', learn.prompt_block([dict(label="Pronouns", yours="he/him")]))


class RadarHooks(unittest.TestCase):
    def setUp(self):
        self.c = mem()
        p = mock.patch.object(radar, "db", return_value=self.c)
        p.start()
        self.addCleanup(p.stop)

    def test_after_fill_records_baseline_and_watches(self):
        watched = []
        lines = radar.after_fill(ACME, snap=lambda j: [f(0, "City", "Sunnyvale")], use=lambda j, fl: [], watch=watched.append)
        self.assertEqual(lines, [])
        self.assertEqual(watched, [ACME])
        self.assertEqual(self.c.execute("SELECT base, base_src FROM form_values").fetchone()[:], ("Sunnyvale", "radar"))

    def test_after_fill_only_reads_on_workday(self):
        job = dict(ACME, url="https://intel.wd1.myworkdayjobs.com/en-US/External/job/US-California-Folsom/AI-Frameworks-Engineer_JR0289178")
        called = []
        radar.after_fill(job, snap=lambda j: [f(0, "Job Title", "")], use=lambda j, fl: called.append("use") or [],
                         watch=lambda j: None, finish=lambda j, fl: called.append("finish") or [])
        self.assertEqual(called, [])
        self.assertEqual(self.c.execute("SELECT count(*) FROM form_values").fetchone()[0], 1)

    def test_after_fill_never_raises(self):
        def boom(j):
            raise RuntimeError("x")
        self.assertTrue(radar.after_fill(ACME, snap=boom, use=None, watch=lambda j: None)[0].startswith("?? Learning skipped"))

    def test_review_tick_learns_and_stops_when_tab_gone(self):
        radar.after_fill(ACME, snap=lambda j: [f(0, "Pronouns", "")], use=lambda j, fl: [], watch=lambda j: None)
        with mock.patch.object(radar, "fill_running", return_value=False):
            self.assertTrue(radar.review_tick(ACME, snap=lambda j: [f(0, "Pronouns", "he/him")]))
            self.assertFalse(radar.review_tick(ACME, snap=lambda j: None))
        self.assertEqual([l["yours"] for l in radar.lessons_view()], ["he/him"])

    def test_review_tick_waits_while_filling(self):
        with mock.patch.object(radar, "fill_running", return_value=True):
            self.assertTrue(radar.review_tick(ACME, snap=lambda j: self.fail("read during a fill")))

    def test_use_lessons_fills_and_reports(self):
        radar.after_fill(SNOW, snap=lambda j: [f(0, "Where have you most recently worked?", "")], use=lambda j, fl: [], watch=lambda j: None)
        with mock.patch.object(radar, "fill_running", return_value=False):
            radar.review_tick(SNOW, snap=lambda j: [f(0, "Where have you most recently worked?", "Software Solutions USA")])
        sent = {}

        def run(cmd, input=None, **kw):
            sent["cmd"], sent["input"] = cmd, input
            return mock.Mock(stdout='{"filled": 1, "failed": []}')
        lines = radar.use_lessons(ACME, [f(3, "Where have you most recently worked?", "")], run=run)
        self.assertIn("--apply", sent["cmd"])
        self.assertIn("Software Solutions USA", sent["input"])
        self.assertEqual(len(lines), 1)
        self.assertIn("from your Snowflake review", lines[0])


class FinishForm(unittest.TestCase):
    """What a site's own filler left blank: standing visa answers, Claude for the rest, some always left."""

    def setUp(self):
        self.c = mem()
        for target, value in (("db", self.c),):
            p = mock.patch.object(radar, target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in (("prep_paths", ("n", "/tmp/out", "r")), ("prep_files", ("/tmp/none.html", "p", "c")), ("html_text", "RESUME")):
            p = mock.patch.object(radar, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.calls = []

    def run_stub(self, claude):
        def run(cmd, input=None, **kw):
            self.calls.append((cmd, input))
            if any("answer_form.mjs" in x for x in cmd):
                return mock.Mock(stdout=__import__("json").dumps(dict(answers=claude)))
            return mock.Mock(stdout='{"filled": 9, "failed": []}')
        return run

    FIELDS = [
        dict(id=0, label="Full Name", type="text", value="Skanda", expected=None),
        dict(id=1, label="Where have you most recently worked?", type="text", value="", expected=None),
        dict(id=2, label="Are you currently authorized to work in the country?", type="radio", options=["YES", "NO"], value="", expected="Yes"),
        dict(id=3, label="Which best describes your U.S. person status? citizen ...", type="radio", options=["A", "B"], value="", expected=None),
        dict(id=4, label="I agree to the privacy notice", type="checkbox", value="", expected=None),
        dict(id=5, label="Have you worked here before?", type="radio", options=["YES", "NO"], value="", expected=None),
        dict(id=6, label="Favourite colour", type="text", value="", expected=None),
    ]

    def test_standing_no_does_not_pick_none_of_the_above(self):
        import json
        f = dict(id=0, label="Are you a U.S. citizen?", type="radio", options=["Yes", "None of the above; a different country"], value="", expected="No")
        lines = radar.finish_form(SNOW, [f], run=self.run_stub([]), sponsor=True)
        self.assertFalse(any("--apply" in c for c, _ in self.calls))
        self.assertTrue(lines[0].startswith("?? Still blank"))

    def test_us_person_goes_to_claude_with_the_profile(self):
        import json
        q = dict(id=3, label="Which best describes your “U.S. person” status?", type="radio", options=["I am a U.S. person", "None of the above; I am a citizen of a different country"], value="", expected=None)
        claude = [dict(id=3, leave=False, answer="None of the above; I am a citizen of a different country", choices=[], reason="")]
        radar.finish_form(SNOW, [q], run=self.run_stub(claude), sponsor=True)
        applied = json.loads(next(i for c, i in self.calls if "--apply" in c))
        self.assertEqual((applied[0]["id"], applied[0]["standing"]), (3, True))
        self.calls.clear()
        lines = radar.finish_form(SNOW, [q], run=self.run_stub(claude), sponsor=False)  # no opt-in: left for him
        self.assertEqual(self.calls, [])
        self.assertTrue(lines[0].startswith("?? Still blank"))

    def test_one_time_codes_and_oracle_signature_are_never_reused(self):
        for label in ("Enter verification code digit 1 of six.", "A verification code was sent to you. Enter the 8 character code", "One-time passcode"):
            self.assertIsNotNone(learn.NEVER.search(label), label)
            self.assertFalse(learn.usable(dict(label=label, type="text", yours="7", company="Ford"), "Oracle"), label)
        self.assertFalse(learn.usable(dict(label="Full Name", type="text", yours="Skanda Pandith", company="Oracle"), "Ford"))
        self.assertTrue(learn.usable(dict(label="Preferred first name", type="text", yours="Skanda", company="Oracle"), "Ford"))

    def test_military_is_not_itar(self):
        self.assertIsNone(learn.NEVER.search("Have you ever been directly employed by any government or military entity?"))
        self.assertIsNotNone(learn.NEVER.search("Which best describes your “U.S. person” status?"))

    def lines(self, sponsor=True):
        claude = [dict(id=1, leave=False, answer="Software Solutions USA", choices=[], reason=""),
                  dict(id=5, leave=False, answer="NO", choices=[], reason=""),
                  dict(id=6, leave=True, answer="", choices=[], reason="not in the profile")]
        return radar.finish_form(SNOW, self.FIELDS, run=self.run_stub(claude), sponsor=sponsor)

    def test_fills_blanks_and_reports_the_rest(self):
        import json
        lines = self.lines()
        asked = json.loads(next(i for c, i in self.calls if any("answer_form.mjs" in x for x in c)))
        self.assertEqual([f["id"] for f in asked["fields"]], [1, 3, 5, 6])  # not filled ones, visa or consents; U.S. person is in the profile
        applied = json.loads(next(i for c, i in self.calls if "--apply" in c))
        self.assertEqual({a["id"]: (a["answer"], a.get("standing", False)) for a in applied},
                         {2: ("YES", True), 1: ("Software Solutions USA", False), 5: ("NO", False)})
        self.assertEqual(sum(l.startswith("Also filled") for l in lines), 3)
        left = [l for l in lines if l.startswith("?? Still blank")]
        self.assertEqual(len(left), 2)
        self.assertTrue(any("1 tick box " in l for l in lines))
        self.assertTrue(any("U.S. person" in l for l in left) and any("Favourite colour" in l and "not in the profile" in l for l in left))
        self.assertFalse(any("privacy" in l for l in lines))  # consents are never touched or nagged about here

    def test_visa_left_without_opt_in(self):
        import json
        lines = self.lines(sponsor=False)
        applied = json.loads(next(i for c, i in self.calls if "--apply" in c))
        self.assertNotIn(2, [a["id"] for a in applied])
        self.assertTrue(any("authorized to work" in l and "standing answer is Yes" in l for l in lines))

    def test_general_filler_pass_only_adds_standing_visa_answers(self):
        import json
        lines = radar.finish_form(SNOW, self.FIELDS, run=self.run_stub([]), sponsor=True, ask_claude=False)
        self.assertFalse(any(any("answer_form.mjs" in x for x in c) for c, _ in self.calls))
        applied = json.loads(next(i for c, i in self.calls if "--apply" in c))
        self.assertEqual([(a["id"], a["answer"], a["standing"]) for a in applied], [(2, "YES", True)])
        self.assertEqual(len(lines), 1)

    def test_nothing_blank_asks_nothing(self):
        self.assertEqual(radar.finish_form(SNOW, [self.FIELDS[0]], run=self.run_stub([])), [])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
