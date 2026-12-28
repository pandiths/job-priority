import datetime as dt
import unittest

import radar

TZ = dt.timezone(dt.timedelta(hours=-8))
at = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m, tzinfo=TZ)


class AutoScan(unittest.TestCase):
    def test_first_wake_after_5am_scans_when_nothing_ran_today(self):
        self.assertTrue(radar.auto_scan_due(at(9, 8), at(8, 11, 47), 0, False))

    def test_not_before_5am(self):
        self.assertFalse(radar.auto_scan_due(at(9, 4, 59), at(8, 11), 0, False))

    def test_once_a_day(self):
        self.assertFalse(radar.auto_scan_due(at(9, 20), at(9, 6), 0, False))

    def test_never_inside_the_six_hour_gap(self):
        self.assertFalse(radar.auto_scan_due(at(9, 5, 30), at(8, 23, 50), 0.3, False))

    def test_not_while_a_scan_runs(self):
        self.assertFalse(radar.auto_scan_due(at(9, 8), at(8, 11), 0, True))

    def test_first_ever_scan(self):
        self.assertTrue(radar.auto_scan_due(at(9, 8), None, 0, False))

    def test_last_scan_time_is_compared_in_local_time(self):
        # 03:00 UTC on the 9th is still the evening of the 8th in California.
        self.assertTrue(radar.auto_scan_due(at(9, 8), dt.datetime(2026, 12, 9, 3, tzinfo=dt.timezone.utc), 0, False))


if __name__ == "__main__":
    unittest.main()
