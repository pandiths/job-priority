import unittest, urllib.error
from unittest import mock

import alerts, bigco, feeds, sources


def refuse(spec):
    raise urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, None)


class WorkdayCentres(unittest.TestCase):
    """One Workday data centre refusing robots must not stop the companies on the data centres that answer."""

    def scan(self, boards, fake, second=False):
        none = lambda *a, **k: []
        with mock.patch.multiple(sources, jobright=none, simplify=none, discover=none, workday=fake, PAUSE_SECONDS=0, retry_dropped=lambda *a: None, wd_second_on=lambda: second), \
             mock.patch.multiple(feeds, jobright_github=none, hn_hiring=none, adzuna=none, jsearch=none, discover_more=none), \
             mock.patch.object(alerts, "linkedin", none), mock.patch.object(bigco, "BIGCO", {}):
            return sources.scan_all(dict(workday=boards))

    def test_refusing_centre_stops_only_itself(self):
        asked = []
        def fake(spec):
            asked.append(spec)
            if sources.wd_centre(spec) in ("wd1", "wd5"):
                refuse(spec)
            return [dict(company=spec, title="Software Engineer", url="u" + spec)]
        boards = ["a.wd5/x", "b.wd1/x", "c.wd5/x", "d.wd1/x", "e.wd5/x", "f.wd1/x", "g.wd108/x", "h.wd504/x", "i.wd5/x"]
        jobs, status = self.scan(boards, fake)
        self.assertEqual(asked, ["a.wd5/x", "b.wd1/x", "c.wd5/x", "d.wd1/x", "g.wd108/x", "h.wd504/x"])  # two no's per centre, then it is left alone
        wd = status["Workday"]
        self.assertEqual((wd["boards"], wd["jobs"], wd["ok"]), (2, 2, True))
        self.assertEqual(wd["refused_centres"], ["wd1", "wd5"])
        self.assertNotIn("error", wd)

    def test_all_refusing_is_reported_as_stopped(self):
        jobs, status = self.scan(["a.wd5/x", "b.wd5/x", "c.wd5/x"], refuse)
        self.assertFalse(status["Workday"]["ok"])
        self.assertIn("slow down", status["Workday"]["error"])

    def test_resting_company_counts_as_a_no(self):
        asked = []
        def fake(spec):
            asked.append(spec)
            if spec.startswith("a."):
                raise RuntimeError("a.wd5.myworkdayjobs.com asked us to slow down; resting until Dec 14 13:00")
            refuse(spec)
        self.scan(["a.wd5/x", "b.wd5/x", "c.wd5/x"], fake)
        self.assertEqual(asked, ["a.wd5/x", "b.wd5/x"])


class SecondAddress(WorkdayCentres):
    """When switched on, a board refused at the usual address is asked for at Workday's second public address."""

    def fake(self, asked, second_refuses=False):
        def f(spec, second=False):
            asked.append((spec, second))
            if sources.wd_centre(spec) in ("wd1", "wd5") and (not second or second_refuses):
                refuse(spec)
            return [dict(company=spec, title="Software Engineer", url="u" + spec)]
        return f

    def test_off_by_default_nothing_is_asked_at_the_second_address(self):
        asked = []
        jobs, status = self.scan(["a.wd5/x", "b.wd5/x", "c.wd5/x"], self.fake(asked))
        self.assertEqual(asked, [("a.wd5/x", False), ("b.wd5/x", False)])
        self.assertNotIn("second_address", status["Workday"])

    def test_on_refused_boards_are_read_at_the_second_address(self):
        asked = []
        jobs, status = self.scan(["a.wd5/x", "b.wd5/x", "c.wd5/x", "g.wd108/x"], self.fake(asked), second=True)
        self.assertEqual(asked, [("a.wd5/x", False), ("a.wd5/x", True), ("b.wd5/x", False), ("b.wd5/x", True), ("c.wd5/x", True), ("g.wd108/x", False)])
        wd = status["Workday"]
        self.assertEqual((wd["boards"], wd["second_address"], wd["ok"]), (4, 3, True))

    def test_on_a_second_address_that_refuses_is_left_alone_too(self):
        asked = []
        jobs, status = self.scan(["a.wd5/x", "b.wd5/x", "c.wd5/x", "d.wd5/x"], self.fake(asked, second_refuses=True), second=True)
        self.assertEqual([a for a in asked if a[1]], [("a.wd5/x", True), ("b.wd5/x", True)])  # two no's there as well, then stop
        self.assertEqual(status["Workday"]["boards"], 0)

    def test_a_board_already_listed_at_the_second_address_is_not_skipped(self):
        asked = []
        def fake(spec, second=False):
            asked.append((spec, second))
            if "@" not in spec.split("/")[0] and not second:
                refuse(spec)
            return [dict(company=spec, title="Software Engineer", url="u" + spec)]
        jobs, status = self.scan(["a.wd5/x", "b.wd5/x", "z@wd5/x"], fake, second=True)
        self.assertIn(("z@wd5/x", False), asked)  # read as listed, even though wd5's usual address has refused twice
        self.assertEqual(status["Workday"]["boards"], 3)
        self.assertEqual(status["Workday"]["refused_centres"], ["wd5"])


    def test_other_address_form(self):
        self.assertEqual(sources.wd_other("nvidia.wd5/NVIDIAExternalCareerSite"), "nvidia@wd5/NVIDIAExternalCareerSite")
        self.assertIsNone(sources.wd_other("hcahealthcare@wd3/hcacareers"))
        self.assertEqual(sources.workday_urls(sources.wd_other("nvidia.wd5/S"))[0], "https://wd5.myworkdaysite.com/wday/cxs/nvidia/S")


if __name__ == "__main__":
    unittest.main()
