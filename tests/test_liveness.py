"""Is the posting still open? A site-wide "this job has been filled" notice must not close a job that is still published."""
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar  # noqa: E402
import sources  # noqa: E402

URL = "https://careers.example.com/us/en/job/R1/Software-Engineer-I"
SORRY = "<div style='display:none'>We're sorry… the job you are trying to apply for has been filled.</div>"
DATA = '<script type="application/ld+json">{"@type":"JobPosting","title":"Software Engineer I","hiringOrganization":{"name":"Example"},"datePosted":"2026-11-18"%s,"description":"Build things."}</script>'


def page(html):
    return mock.patch.object(sources, "get", return_value=(URL, "<html><body>" + html + "</body></html>"))


class Liveness(unittest.TestCase):
    def test_hidden_filled_notice_on_a_published_job_is_open(self):
        with page(SORRY + DATA % ""):
            self.assertEqual(radar.liveness({"url": URL}), "open")

    def test_filled_notice_without_job_data_is_closed(self):
        with page(SORRY):
            self.assertEqual(radar.liveness({"url": URL}), "unsure")

    def test_job_data_past_its_end_date_is_closed(self):
        with page(SORRY + DATA % ',"validThrough":"2020-01-01"'):
            self.assertEqual(radar.liveness({"url": URL}), "unsure")

    def test_plain_open_page_is_open_and_a_missing_page_is_closed(self):
        with page("<h1>Software Engineer I</h1>"):
            self.assertEqual(radar.liveness({"url": URL}), "open")
        with mock.patch.object(sources, "get", side_effect=urllib.error.HTTPError(URL, 404, "Not Found", {}, None)):
            self.assertEqual(radar.liveness({"url": URL}), "closed")

    def test_a_refusal_is_never_closed(self):
        with mock.patch.object(sources, "get", side_effect=urllib.error.HTTPError(URL, 403, "Forbidden", {}, None)):
            self.assertEqual(radar.liveness({"url": URL}), "unknown")


class WordsNeverCloseAJob(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(radar, "DB", os.path.join(self.tmp.name, "t.db"))
        self.p.start()
        c = radar.db()
        c.execute("INSERT INTO jobs(id,company,title,url,state) VALUES('ex|se','Example','Software Engineer I',?,'new')", (URL,))
        c.commit()
        self.job = {"id": "ex|se", "url": URL}

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def state(self):
        return radar.db().execute("SELECT state FROM jobs WHERE id='ex|se'").fetchone()[0]

    def test_a_hint_asks_him_and_leaves_the_job_alone(self):
        with page(SORRY):
            self.assertEqual(radar.close_if_gone(self.job), radar.MAYBE_CLOSED)
        self.assertEqual(self.state(), "new")

    def test_he_can_overrule_without_another_request(self):
        with mock.patch.object(sources, "get", side_effect=AssertionError("no request expected")):
            self.assertIsNone(radar.close_if_gone(self.job, he_says_open=True))
        self.assertEqual(self.state(), "new")

    def test_a_page_that_is_gone_still_closes_the_job(self):
        with mock.patch.object(sources, "get", side_effect=urllib.error.HTTPError(URL, 404, "Not Found", {}, None)):
            self.assertIn("has closed", radar.close_if_gone(self.job))
        self.assertEqual(self.state(), "closed")


if __name__ == "__main__":
    unittest.main()
