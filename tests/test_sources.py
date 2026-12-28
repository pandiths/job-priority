import time
"""Scanner politeness. Run: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sources  # noqa: E402

LIST = {"jobPostings": [{"title": "Machine Learning Engineer", "externalPath": "/job/Seattle/MLE_R1", "locationsText": "Seattle, WA", "postedOn": "Posted Today"}]}
PAGE = {"jobPostingInfo": {"title": "Machine Learning Engineer", "location": "Seattle, WA", "country": {"descriptor": "United States of America"}, "startDate": "2026-11-05", "jobDescription": "<p>Build models</p>"}}


class WorkdayCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(sources, "WD_CACHE", os.path.join(self.tmp.name, "wd.json"))
        self.patch.start()
        self.sleep = mock.patch.object(sources.time, "sleep")
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def run_board(self):
        calls = []

        def fake_get(url, data=None, headers=None, **kw):
            calls.append(url)
            return json.dumps(LIST if url.endswith("/jobs") else PAGE)

        with mock.patch.object(sources, "get", fake_get):
            jobs = sources.workday("acme.wd5/External")
        return jobs, [u for u in calls if not u.endswith("/jobs")]

    def test_job_pages_are_fetched_once_then_reused(self):
        jobs, pages = self.run_board()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["text"], "Build models")
        self.assertEqual(len(pages), 1)
        jobs, pages = self.run_board()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["text"], "Build models")
        self.assertEqual(pages, [])


class NetworkDrop(unittest.TestCase):
    """The laptop sleeping mid-scan must not make every board read in that moment fail."""
    DOWN = sources.urllib.error.URLError(OSError(8, "nodename nor servname provided, or not known"))

    def setUp(self):
        self.patches = [mock.patch.object(sources.time, "sleep"), mock.patch.object(sources, "cooldowns", return_value={})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def page(self, text="ok"):
        r = mock.Mock()
        r.read.return_value = text.encode()
        return r

    def test_waits_for_the_connection_then_asks_once_more(self):
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=[self.DOWN, self.page("jobs")]) as op, \
                mock.patch.object(sources.socket, "getaddrinfo", side_effect=[OSError(), OSError(), [1]]) as look:
            self.assertEqual(sources.get("https://boards-api.greenhouse.io/v1/boards/x/jobs"), "jobs")
        self.assertEqual(op.call_count, 2)
        self.assertEqual(look.call_count, 3)

    def test_gives_up_when_the_connection_stays_down(self):
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=self.DOWN) as op, \
                mock.patch.object(sources.socket, "getaddrinfo", side_effect=OSError()) as look:
            with self.assertRaises(sources.urllib.error.URLError):
                sources.get("https://api.lever.co/v0/postings/x")
        self.assertEqual(op.call_count, 1)
        self.assertEqual(look.call_count, sources.NET_TRIES)

    def test_asks_at_most_twice(self):
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=self.DOWN) as op, \
                mock.patch.object(sources.socket, "getaddrinfo", return_value=[1]):
            with self.assertRaises(sources.urllib.error.URLError):
                sources.get("https://api.lever.co/v0/postings/x")
        self.assertEqual(op.call_count, 2)

    def test_a_name_that_does_not_exist_is_not_waited_for(self):
        """We are online (the check name resolves) and only this site's name is unknown: fail at once, no waiting."""
        def lookup(host, port):
            if host != sources.NET_CHECK:
                raise OSError()
            return [1]
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=self.DOWN) as op, \
                mock.patch.object(sources.socket, "getaddrinfo", side_effect=lookup) as look, mock.patch.object(sources.time, "sleep") as nap:
            with self.assertRaises(sources.urllib.error.URLError):
                sources.get("https://careers.no-such-company.example/jobs")
        self.assertEqual((op.call_count, look.call_count), (1, 2))
        nap.assert_not_called()

    def test_a_site_needing_newer_tls_is_read_through_curl_with_the_same_identity(self):
        old_tls = sources.urllib.error.URLError("[SSL: TLSV1_ALERT_INTERNAL_ERROR] tlsv1 alert internal error (_ssl.c:1129)")
        calls = []

        def run(cmd, input=None, capture_output=True, timeout=0):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout=b"<html>jobs</html>\n200\thttps://www.ea.com/careers", stderr=b"")
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=old_tls), mock.patch.object(sources.subprocess, "run", run):
            self.assertEqual(sources.get("https://www.ea.com/careers"), "<html>jobs</html>")
        self.assertIn(f"User-Agent: {sources.USER_AGENT}", calls[0])

    def test_a_refusal_through_curl_still_rests_the_site(self):
        old_tls = sources.urllib.error.URLError("[SSL: TLSV1_ALERT_INTERNAL_ERROR] tlsv1 alert internal error")
        run = lambda cmd, input=None, capture_output=True, timeout=0: mock.Mock(returncode=0, stdout=b"denied\n403\thttps://x.example/", stderr=b"")
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=old_tls), mock.patch.object(sources.subprocess, "run", run), mock.patch.object(sources, "_rest") as rest:
            with self.assertRaises(sources.urllib.error.HTTPError) as err:
                sources.get("https://x.example/jobs")
        self.assertEqual(err.exception.code, 403)
        rest.assert_called_once()

    def test_a_site_error_is_never_asked_again(self):
        """A refusal or a broken connection came from the site: no second request, and no waiting."""
        for err in (sources.urllib.error.HTTPError("u", 404, "Not Found", {}, None), sources.urllib.error.URLError(ConnectionResetError(54, "Connection reset by peer"))):
            with mock.patch.object(sources.urllib.request, "urlopen", side_effect=err) as op, \
                    mock.patch.object(sources.socket, "getaddrinfo") as look:
                with self.assertRaises(sources.urllib.error.URLError):
                    sources.get("https://boards-api.greenhouse.io/v1/boards/x/jobs")
            self.assertEqual(op.call_count, 1)
            look.assert_not_called()


class JobrightSlowFetch(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.stamp = tempfile.NamedTemporaryFile(delete=False).name
        self.addCleanup(os.remove, self.stamp)

    def test_once_a_day_when_searches_were_sent(self):
        now = os.path.getmtime(self.stamp) + 3600
        self.assertFalse(sources.jobright_due(self.stamp, {"state": "done", "asked": 5, "at": now}, now))
        self.assertFalse(sources.jobright_due(self.stamp, {"state": "restricted", "asked": 1, "at": now}, now))
        self.assertTrue(sources.jobright_due(self.stamp, {"state": "done", "asked": 5}, now + 24 * 3600))

    def test_the_5am_scan_runs_every_day_even_when_it_starts_a_little_early(self):
        five_am = time.mktime((2026, 11, 23, 5, 0, 30, 0, 0, -1))
        os.utime(self.stamp, (five_am, five_am))
        done = {"state": "done", "asked": 5}
        self.assertTrue(sources.jobright_due(self.stamp, done, five_am + 24 * 3600 - 25))   # next day, 25 s "early"
        self.assertFalse(sources.jobright_due(self.stamp, done, five_am + 12 * 3600))       # same day
        self.assertFalse(sources.jobright_due(self.stamp, done, five_am + 19.5 * 3600))     # after midnight but too soon

    def test_a_run_that_sent_nothing_does_not_use_up_the_day(self):
        now = os.path.getmtime(self.stamp) + 3600
        self.assertTrue(sources.jobright_due(self.stamp, {"state": "not_started", "asked": 0, "at": now}, now))
        # an old status from before this launch says nothing about it
        self.assertFalse(sources.jobright_due(self.stamp, {"state": "not_started", "asked": 0, "at": now - 7200}, now))

    def test_message_says_what_really_happened(self):
        self.assertIn("Didn't run: no Jobright tab", sources.jobright_waiting({"state": "not_started", "why": "no Jobright tab is open in the job-search Chrome"}))
        self.assertIn("Running slowly", sources.jobright_waiting({"state": "running", "at": time.time()}))
        self.assertIn("didn't finish", sources.jobright_waiting({"state": "running", "at": time.time() - 5 * 3600}))
        self.assertNotIn("Running", sources.jobright_waiting({}))


if __name__ == "__main__":
    unittest.main()


class RetryDropped(unittest.TestCase):
    """A source whose connection dropped is asked once more; a refusal never is."""

    def test_only_a_dropped_connection_counts(self):
        import http.client, urllib.error
        self.assertTrue(sources.dropped(ConnectionResetError(54, "Connection reset by peer")))
        self.assertTrue(sources.dropped(http.client.IncompleteRead(b"x", 10)))
        self.assertTrue(sources.dropped(urllib.error.URLError(ConnectionResetError(54, "reset"))))
        self.assertFalse(sources.dropped(urllib.error.HTTPError("u", 403, "Forbidden", {}, None)))
        self.assertFalse(sources.dropped(urllib.error.HTTPError("u", 429, "Too Many", {}, None)))
        self.assertFalse(sources.dropped(ValueError("bad json")))

    def test_second_try_fills_in_the_source(self):
        jobs, status = [], {"Jobright GitHub": dict(ok=False, jobs=0, error="reset")}
        sources.retry_dropped([("Jobright GitHub", lambda: [{"title": "ML Engineer"}])], jobs, status)
        self.assertEqual(jobs, [{"title": "ML Engineer", "source": "Jobright GitHub"}])
        self.assertTrue(status["Jobright GitHub"]["ok"])

    def test_second_failure_stays_reported(self):
        def boom():
            raise ConnectionResetError(54, "reset")
        jobs, status = [], {}
        sources.retry_dropped([("LinkedIn alerts", boom)], jobs, status)
        self.assertEqual(jobs, [])
        self.assertFalse(status["LinkedIn alerts"]["ok"])

    def test_jobright_is_never_retried(self):
        self.assertNotIn("Jobright", sources.RETRY_DROPPED)
