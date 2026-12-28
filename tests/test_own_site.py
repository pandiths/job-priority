"""Ashby boards whose hosted pages are off route to the company's own careers page. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402

ID = "06675830-9b99-4347-8436-8110ca9c99a4"
JOB = dict(id="cursor|x", company="Cursor", title="Software Engineer, Model Routing & Inference", url=f"https://jobs.ashbyhq.com/cursor/{ID}")


class OwnSite(unittest.TestCase):
    def test_slug_from_title_when_the_page_names_the_same_posting(self):
        self.assertEqual(radar.own_site_url(JOB, fetch=lambda u: "applyUrl " + ID), "https://cursor.com/careers/software-engineer-model-routing-inference")

    def test_none_when_the_page_is_for_another_posting(self):
        self.assertIsNone(radar.own_site_url(JOB, fetch=lambda u: "some other job"))

    def test_none_when_the_fetch_fails(self):
        def boom(u):
            raise OSError("down")
        self.assertIsNone(radar.own_site_url(JOB, fetch=boom))

    def test_other_ashby_boards_unchanged(self):
        job = dict(JOB, url=f"https://jobs.ashbyhq.com/ramp/{ID}")
        self.assertIsNone(radar.own_site_url(job, fetch=lambda u: ID))
        self.assertEqual(radar.fill_target_for(job)[0], "ashby")

    def test_listing_does_not_fetch(self):
        self.assertEqual(radar.fill_target_for(JOB, resolve=False), ("generic", "https://cursor.com/careers/"))


if __name__ == "__main__":
    unittest.main()
