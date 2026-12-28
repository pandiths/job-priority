"""Job-alert emails as a source. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest
from email.message import EmailMessage

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts  # noqa: E402

MAIL = """Your job alert for "Machine Learning Engineer" AND (LLM OR GenAI) in United States
30+ new jobs match your preferences.
Manage alerts: https://www.linkedin.com/comm/jobs/alerts?x=1

AI Engineer
T-Mobile
Bellevue, WA
Top applicant
View job: https://www.linkedin.com/comm/jobs/view/4491110337/?trackingId=abc&refId=def

---------------------------------------------------------


Software Engineer Graduate
Hewlett Packard Enterprise
Sunnyvale, CA
$160K-$230K / year
This company is actively hiring
1 school alum
View job: https://www.linkedin.com/comm/jobs/view/4490617246/?trackingId=zzz

---------------------------------------------------------

Senior Staff Engineer
Acme
London, England, United Kingdom
View job: https://www.linkedin.com/comm/jobs/view/4490000001/?t=1

---------------------------------------------------------

Mystery Corp
View job: https://www.linkedin.com/comm/jobs/view/4490000002/?t=1

---------------------------------------------------------
See all jobs: https://www.linkedin.com/comm/jobs/search?x=2
"""


class FakeImap:
    """Stands in for imaplib.IMAP4_SSL; records everything asked of the mailbox."""
    calls = []

    def __init__(self, host, port):
        FakeImap.calls = [("connect", host)]

    def login(self, a, p):
        FakeImap.calls.append(("login", a))

    def select(self, box, readonly=False):
        FakeImap.calls.append(("select", box, readonly))

    def search(self, charset, *q):
        FakeImap.calls.append(("search",) + q)
        return "OK", [b"1 2"]

    def fetch(self, ids, what):
        FakeImap.calls.append(("fetch", ids, what))
        m = EmailMessage()
        m["Subject"] = "AI Engineer job at T-Mobile"
        m.set_content(MAIL)
        m.add_alternative("<html><b>ignored</b></html>", subtype="html")
        return "OK", [(b"1 (BODY[] {1}", m.as_bytes()), b")", (b"2 (BODY[] {1}", m.as_bytes()), b")"]

    def logout(self):
        FakeImap.calls.append(("logout",))


class LinkedInAlerts(unittest.TestCase):
    def test_each_card_becomes_one_role(self):
        jobs = alerts.parse_linkedin(MAIL)
        self.assertEqual([(j["title"], j["company"], j["location"]) for j in jobs],
                         [("AI Engineer", "T-Mobile", "Bellevue, WA"), ("Software Engineer Graduate", "Hewlett Packard Enterprise", "Sunnyvale, CA"), ("Senior Staff Engineer", "Acme", "London, England, United Kingdom")])
        self.assertEqual(jobs[0]["url"], "https://www.linkedin.com/jobs/view/4491110337/")  # no tracking codes
        self.assertEqual(jobs[0]["ats"], "li:4491110337")
        self.assertIsNone(jobs[0]["posted"])  # the email doesn't say when the role was posted
        self.assertEqual((jobs[0]["salary"], jobs[1]["salary"]), (None, "$160K-$230K / year"))

    def test_a_card_missing_its_title_is_not_guessed(self):
        self.assertNotIn("Mystery Corp", [j["company"] for j in alerts.parse_linkedin(MAIL)] + [j["title"] for j in alerts.parse_linkedin(MAIL)])

    def test_the_mailbox_is_only_read(self):
        jobs = alerts.fetch("me@example.com", "pw", imap=FakeImap)
        self.assertEqual(len(jobs), 3)  # the same role in two emails is one row
        self.assertIn(("select", '"[Gmail]/All Mail"', True), FakeImap.calls)
        fetch = next(c for c in FakeImap.calls if c[0] == "fetch")
        self.assertIn("BODY.PEEK", fetch[2])
        search = next(c for c in FakeImap.calls if c[0] == "search")
        self.assertIn("jobalerts-noreply@linkedin.com", search[2])
        self.assertEqual(FakeImap.calls[-1], ("logout",))
        self.assertFalse([c for c in FakeImap.calls if c[0] in ("store", "append", "delete", "expunge", "copy")])


class WatchedCompanies(unittest.TestCase):
    """A company named in an active LinkedIn alert is watched by that alert, so it leaves the visit-by-hand list."""

    def test_the_alert_email_says_what_it_searches_for(self):
        self.assertEqual(alerts.alert_query(MAIL), '"Machine Learning Engineer" AND (LLM OR GenAI)')
        self.assertEqual(alerts.alert_query("no header here"), "")
        q = []
        alerts.fetch("me@example.com", "pw", imap=FakeImap, queries=q)
        self.assertEqual(set(q), {'"Machine Learning Engineer" AND (LLM OR GenAI)'})

    def test_only_companies_named_in_a_recent_alert_leave_the_list(self):
        import json, tempfile, time
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import radar
        with tempfile.TemporaryDirectory() as d:
            sites, watch = os.path.join(d, "sites.json"), os.path.join(d, "watch.json")
            json.dump(dict(total=750, read=635, covered=24, no_site=10, by_hand=[dict(name="Costco Wholesale", search="Costco", url="u", why="w"), dict(name="Tesla", search="Tesla", url="u", why="w"), dict(name="Valero Energy", search="Valero Energy", url="u", why="w")],
                           alert_links=[dict(url="a", companies=["Costco", "Tesla"]), dict(url="b", companies=["Valero Energy"])]), open(sites, "w"))
            orig = radar.CAREER_SITES
            radar.CAREER_SITES = sites
            try:
                self.assertEqual(len(radar.career_sites(watch)["by_hand"]), 3)   # no alert mail yet: nothing is assumed
                alerts.save_watch(['("software engineer" OR "AI engineer") AND ("Costco" OR "Tesla")'], watch)
                r = radar.career_sites(watch)
                self.assertEqual(([h["name"] for h in r["by_hand"]], r["watched"], [l["on"] for l in r["alert_links"]]), (["Valero Energy"], 2, [True, False]))
                json.dump(dict(at=time.time() - 86400 * 11, queries=['"Costco" OR "Tesla"']), open(watch, "w"))  # the alert went quiet
                self.assertEqual(len(radar.career_sites(watch)["by_hand"]), 3)
            finally:
                radar.CAREER_SITES = orig


if __name__ == "__main__":
    unittest.main()
