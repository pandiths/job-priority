import json, os, sys, unittest
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar

JOB = dict(id="acme|engineer", company="Acme", title="Engineer", url="https://job-boards.greenhouse.io/acme/jobs/1", sources=["x"])


def runner(out):
    return lambda *a, **k: SimpleNamespace(stdout=json.dumps(out) if out is not None else "", returncode=0)


class ResumeReadback(unittest.TestCase):
    def test_tailored_resume_on_the_form_says_nothing(self):
        self.assertEqual(radar.resume_readback(JOB, "/x/Skanda_Pandith_Resume_Acme.pdf", run=runner({"status": "ours"})), [])

    def test_another_resume_is_a_hard_warning(self):
        lines = radar.resume_readback(JOB, "/x/Skanda_Pandith_Resume_Acme.pdf", run=runner({"status": "other", "found": ["202604_Resume.pdf"]}))
        self.assertEqual(len(lines), 1)
        self.assertTrue(radar.NOT_RIGHT.match(lines[0]))
        self.assertIn("202604_Resume.pdf", lines[0])

    def test_unreadable_is_a_soft_note_not_a_failure(self):
        for out in ({"status": "none"}, {"error": "No open tab for this job."}, None):
            lines = radar.resume_readback(JOB, "/x/r.pdf", run=runner(out))
            self.assertTrue(lines[0].startswith("?? "))
            self.assertFalse(radar.NOT_RIGHT.match(lines[0]))


class FillerError(unittest.TestCase):
    def test_the_fillers_own_line_wins(self):
        self.assertEqual(radar.filler_error("x\n!! No application form found on the page.\nERR boom"), "No application form found on the page.")

    def test_a_script_error_on_one_form_does_not_stop_a_batch(self):
        why = radar.filler_error("ERR locator.selectOption: Timeout 30000ms exceeded.\nCall log:")
        self.assertIn("locator.selectOption", why)
        self.assertFalse(radar.BATCH_HALT.search(why))

    def test_silence_is_blamed_on_chrome_and_stops_a_batch(self):
        self.assertTrue(radar.BATCH_HALT.search(radar.filler_error("")))


if __name__ == "__main__":
    unittest.main()
