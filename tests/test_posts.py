"""Hiring posts saved from the browser: one post per click, matched to Radar's jobs by company."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402

POST = "We're hiring! My team is looking for a Software Engineer, Agent Platform to build tooling for agents. DM me or apply: https://lnkd.in/abc"


class Posts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(radar, "DB", os.path.join(self.tmp.name, "t.db"))
        self.p.start()
        jobs = [("stripe|a", "Stripe", "Software Engineer, Agent Platform"), ("stripe|b", "Stripe", "Account Executive"),
                ("meta|a", "Meta", "Software Engineer"), ("scale|a", "Scale AI", "ML Engineer")]
        c = radar.db()
        for i, co, t in jobs:
            c.execute("INSERT INTO jobs(id,company,title,url,state) VALUES(?,?,?,?, 'new')", (i, co, t, "https://x.example/" + i))
        c.commit()
        # The job list itself (scores, buckets) is covered elsewhere; here it is a fixed list.
        self.v = mock.patch.object(radar, "visible", lambda c: [dict(id=i, company=co, title=t, url="https://x.example/" + i, bucket="strong", score=60, location="") for i, co, t in jobs])
        self.v.start()

    def tearDown(self):
        self.v.stop()
        self.p.stop()
        self.tmp.cleanup()

    def test_company_comes_from_the_headline_and_the_named_role_is_first(self):
        r = radar.save_post(dict(text=POST, author="Asha Rao", headline="Engineering Manager at Stripe | ex-Meta", url="https://www.linkedin.com/feed/update/urn:li:activity:1/", links=["https://lnkd.in/abc", "javascript:alert(1)"]))
        self.assertTrue(r["ok"])
        self.assertEqual(r["company"], "Stripe")
        self.assertEqual(r["matches"][0]["title"], "Software Engineer, Agent Platform")
        self.assertEqual(r["links"], ["https://lnkd.in/abc"])

    def test_unknown_company_is_read_from_the_headline(self):
        r = radar.save_post(dict(text=POST, headline="Head of Engineering @ Tinyco - hiring", url=""))
        self.assertEqual(r["company"], "Tinyco")
        self.assertEqual(r["matches"], [])

    def test_company_from_the_text_when_the_headline_has_none(self):
        self.assertEqual(radar.post_company("Building things", "Scale AI is hiring ML engineers in SF", ["Scale AI", "Meta"]), "Scale AI")
        self.assertEqual(radar.post_company("", "We have openings at Nimbus Labs for backend folks", []), "Nimbus Labs")
        self.assertEqual(radar.post_company("", "metadata pipelines are fun", ["Meta"]), "")

    def test_saving_again_updates_and_keeps_a_corrected_company(self):
        a = radar.save_post(dict(text=POST, headline="EM at Stripe", url="https://www.linkedin.com/feed/update/urn:li:activity:1/"))
        c = radar.db()
        c.execute("UPDATE posts SET company='Meta' WHERE id=?", (a["id"],))
        c.commit()
        b = radar.save_post(dict(text=POST + " Edited.", headline="EM at Stripe", url="https://www.linkedin.com/feed/update/urn:li:activity:1/"))
        self.assertTrue(b["again"])
        self.assertEqual((b["id"], b["company"]), (a["id"], "Meta"))
        self.assertEqual(len(radar.posts_list()), 1)

    def test_empty_post_is_refused_and_non_https_post_url_dropped(self):
        self.assertIn("error", radar.save_post(dict(text="hi")))
        self.assertEqual(radar.save_post(dict(text=POST, url="http://evil.example/x"))["url"], "")


if __name__ == "__main__":
    unittest.main()
