"""Inbox replies: what counts as job mail, matching to the tracker, record and undo. Run: python3 -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import inbox  # noqa: E402
import radar  # noqa: E402

ROWS = [dict(date="2026-10-12", company="Stripe", role="Full stack engineer", status="LIKELY SUBMITTED", resume_file="", notes="", i=0),
        dict(date="2026-10-15", company="Plaid", role="Machine Learning Engineer - Lendscore", status="SUBMITTED", resume_file="", notes="", i=1),
        dict(date="2026-10-16", company="Plaid", role="Software Engineer - Data Platform", status="SUBMITTED", resume_file="", notes="", i=2)]
KEYS = {"stripe", "plaid"}


class JobMail(unittest.TestCase):
    def test_ats_confirmation_is_kept(self):
        self.assertTrue(inbox.job_related("Stripe <no-reply@us.greenhouse-mail.io>", "Thank you for applying to Stripe", "We received your application", KEYS))

    def test_company_named_reply_is_kept(self):
        self.assertTrue(inbox.job_related("Ana <ana@plaid.com>", "Next steps", "We'd like to schedule an interview for the Plaid role", KEYS))

    def test_job_alerts_and_unrelated_mail_are_skipped(self):
        self.assertFalse(inbox.job_related("LinkedIn <jobs-noreply@linkedin.com>", "New jobs for Machine Learning Engineer", "Apply to Stripe now", KEYS))
        self.assertFalse(inbox.job_related("Mom <mom@example.com>", "Dinner", "See you Sunday", KEYS))


class FakeIMAP:
    calls = []

    def __init__(self, host):
        FakeIMAP.calls = [("connect", host)]

    def login(self, a, p):
        self.calls.append(("login", a))

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))

    def uid(self, cmd, *args):
        self.calls.append(("uid", cmd) + args)
        if cmd == "SEARCH":
            return "OK", [b"7"]
        raw = b"Message-ID: <m7@x>\r\nFrom: no-reply@greenhouse.io\r\nSubject: Thanks for applying\r\nDate: Mon, 2 Nov 2026 10:00:00 -0800\r\n\r\nWe received your application to Stripe."
        return "OK", [(b"7 (BODY[] {1})", raw)]

    def logout(self):
        pass


class ReadOnly(unittest.TestCase):
    def test_mailbox_is_opened_read_only_and_messages_are_peeked(self):
        got = list(inbox.fetch("me@gmail.com", "pw", imap=FakeIMAP))
        self.assertEqual(got[0][0], "<m7@x>")
        self.assertIn("We received your application", got[0][4])
        self.assertIn(("select", '"[Gmail]/All Mail"', True), FakeIMAP.calls)
        fetches = [c for c in FakeIMAP.calls if c[:2] == ("uid", "FETCH")]
        self.assertTrue(fetches and all("PEEK" in c[3] for c in fetches))
        self.assertFalse([c for c in FakeIMAP.calls if c[:2] == ("uid", "STORE") or c[0] in ("store", "expunge", "append")])


class Match(unittest.TestCase):
    def test_single_application_at_company(self):
        self.assertEqual(inbox.match("Stripe", "", ROWS)["role"], "Full stack engineer")

    def test_role_words_pick_between_two(self):
        self.assertEqual(inbox.match("Plaid", "Machine Learning Engineer, Lendscore", ROWS)["role"], "Machine Learning Engineer - Lendscore")

    def test_unclear_role_is_left_for_the_user(self):
        self.assertIsNone(inbox.match("Plaid", "", ROWS))
        self.assertIsNone(inbox.match("Unknown Co", "Engineer", ROWS))


class RecordAndUndo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [mock.patch.object(radar, "DB", os.path.join(self.tmp.name, "t.db")), mock.patch.object(radar, "tracker_list", return_value=ROWS)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def test_confirmation_marks_submitted_and_undo_restores(self):
        c = radar.db()
        with mock.patch.object(radar.subprocess, "run") as run:
            ch = radar.inbox_record(c, None, "Stripe", "Full stack engineer", "applied")
            self.assertEqual(run.call_args[0][0][2:6], ["set", "Stripe", "=Full stack engineer", "SUBMITTED"])
            c.execute("INSERT INTO inbox(msg_id,state,applied) VALUES('m1','recorded',?)", (radar.json.dumps(ch),))
            radar.inbox_undo(c, "m1")
            self.assertEqual(run.call_args[0][0][2:6], ["set", "Stripe", "=Full stack engineer", "LIKELY SUBMITTED"])

    def test_rejection_sets_outcome_and_undo_clears_it(self):
        c = radar.db()
        ch = radar.inbox_record(c, None, "Plaid", "Software Engineer - Data Platform", "rejected")
        self.assertEqual(c.execute("SELECT outcome FROM outcomes").fetchone()["outcome"], "rejected")
        c.execute("INSERT INTO inbox(msg_id,state,applied) VALUES('m2','recorded',?)", (radar.json.dumps(ch),))
        radar.inbox_undo(c, "m2")
        self.assertIsNone(c.execute("SELECT outcome FROM outcomes").fetchone())


if __name__ == "__main__":
    unittest.main()
