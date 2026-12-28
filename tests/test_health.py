import unittest

import radar


def scan(at, **sources):
    return dict(at=at, status=sources)


OK = lambda jobs, boards=None, failed=(): dict(ok=True, jobs=jobs, **({} if boards is None else dict(boards=boards, failed=list(failed), why={b: "HTTP Error 404" for b in failed})))


class Health(unittest.TestCase):
    """The health check must say plainly which ways of finding jobs are working, judged on the newest scan."""

    def row(self, scans, source):
        return next(r for r in radar.health_rows(scans) if r["source"] == source)

    def test_no_scan_no_rows(self):
        self.assertEqual(radar.health_rows([]), [])

    def test_good_source(self):
        r = self.row([scan("d4", Greenhouse=OK(1400, 308, ["a", "b"]))], "Greenhouse")
        self.assertEqual((r["state"], r["read"], r["total"], len(r["failed"])), ("good", 308, 310, 2))
        self.assertEqual(r["failed"][0], dict(board="a", why="HTTP Error 404"))

    def test_refused_source_is_down(self):
        r = self.row([scan("d4", Workday=dict(ok=False, jobs=0, boards=0, failed=["x.wd5/s"], why={}, error="the site asked us to slow down"))], "Workday")
        self.assertEqual(r["state"], "down")
        self.assertIn("slow down", r["note"])

    def test_most_boards_failing_is_partial(self):
        r = self.row([scan("d4", Workday=dict(ok=True, jobs=50, boards=30, failed=["b%d" % i for i in range(209)], why={}, refused_centres=["wd1", "wd5"]))], "Workday")
        self.assertEqual(r["state"], "partial")
        self.assertIn("209 of 239", r["note"])
        self.assertIn("wd1, wd5", r["note"])

    def test_far_fewer_jobs_than_usual_is_low(self):
        old = [scan("d%d" % i, **{"LinkedIn alerts": OK(340)}) for i in (3, 2, 1)]
        r = self.row([scan("d4", **{"LinkedIn alerts": OK(20)})] + old, "LinkedIn alerts")
        self.assertEqual((r["state"], r["usual"]), ("low", 340))
        self.assertEqual(r["last_good"], "d4")

    def test_usual_needs_three_earlier_scans(self):
        r = self.row([scan("d4", Lever=OK(5, 50)), scan("d3", Lever=OK(230, 50))], "Lever")
        self.assertEqual((r["state"], r["usual"]), ("good", None))

    def test_not_set_up_and_missing(self):
        rows = [scan("d4", Adzuna=dict(ok=False, jobs=0, error="Not set up: needs an API key"))]
        self.assertEqual(self.row(rows, "Adzuna")["state"], "off")
        self.assertEqual(self.row(rows, "Ashby")["state"], "unknown")

    def test_last_good_looks_back_past_failures(self):
        scans = [scan("d4", Workday=dict(ok=False, jobs=0, boards=0, failed=[], error="x")), scan("d3", Workday=dict(ok=False, jobs=0, boards=0, failed=[])), scan("d2", Workday=OK(411, 238))]
        self.assertEqual(self.row(scans, "Workday")["last_good"], "d2")

    def test_second_address_is_reported(self):
        r = self.row([scan("d4", Workday=dict(ok=True, jobs=400, boards=230, failed=["a"], why={}, second_address=200, refused_centres=["wd1", "wd5"]))], "Workday")
        self.assertEqual(r["state"], "good")
        self.assertIn("200 read at Workday's second address", r["note"])


class HealthDetail(unittest.TestCase):
    def test_a_jobright_fetch_that_lost_searches_is_partial(self):
        r = radar.jobright_account_note(dict(queries=5, failed=2, jobs=[1] * 30), 12)
        self.assertTrue(r["partial"])
        self.assertIn("3 of 5 searches answered, 30 jobs", r["note"])

    def test_a_jobright_fetch_that_stopped_early_says_why(self):
        r = radar.jobright_account_note(dict(queries=3, failed=0, jobs=[1] * 30), 2, dict(state="stopped", why="the Jobright tab was closed"))
        self.assertTrue(r["partial"])
        self.assertIn("3 of 5 searches answered", r["note"])
        self.assertIn("It ended early: the Jobright tab was closed.", r["note"])

    def test_a_full_recent_jobright_fetch_is_fine(self):
        self.assertFalse(radar.jobright_account_note(dict(queries=5, failed=0, jobs=[1] * 40), 6)["partial"])

    def test_an_old_jobright_result_is_partial(self):
        self.assertTrue(radar.jobright_account_note(dict(queries=5, failed=0, jobs=[1]), 40)["partial"])

    def test_no_jobright_run_gives_no_note(self):
        self.assertIsNone(radar.jobright_account_note(dict(queries=0, failed=0, jobs=[]), 1))

    def test_title_only_listings_are_counted(self):
        r = radar.thin_listing_note(391, 274, 298)
        self.assertFalse(r["partial"])
        self.assertIn("274 have only a Jobright link and 298 have no job description", r["note"])
        self.assertIsNone(radar.thin_listing_note(100, 0, 0))


if __name__ == "__main__":
    unittest.main()
