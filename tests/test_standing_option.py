import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar


class StandingOption(unittest.TestCase):
    def test_plain_yes_no(self):
        self.assertEqual(radar.standing_option(["Yes", "No"], "Yes"), "Yes")
        self.assertEqual(radar.standing_option(["Yes", "No", "None of the above"], "No"), "No")
        self.assertEqual(radar.standing_option(["No - never", "Yes"], "No"), "No - never")

    def test_yes_that_says_no_sponsorship_is_never_picked(self):
        opts = ["Yes, and I will not require sponsorship now or in the future",
                "Yes, but I will require sponsorship now or in the future to maintain work authorization",
                "No, I am not currently authorized to work in this location"]
        self.assertEqual(radar.standing_option(opts, "Yes"), opts[1])

    def test_yes_that_claims_citizenship_is_never_picked(self):
        opts = ["Yes - I have US work authorization as a Citizen or US Permanent Resident / Green Card Holder",
                "Yes - I have US work authorization via a non-immigrant visa (e.g. F-1, H-1B, L-1, TN)", "No"]
        self.assertEqual(radar.standing_option(opts, "Yes"), opts[1])

    def test_several_honest_options_are_left_for_him(self):
        self.assertIsNone(radar.standing_option(["Yes, on OPT", "Yes, on H-1B", "No"], "Yes"))

    def test_no_match(self):
        self.assertIsNone(radar.standing_option(["Maybe"], "Yes"))


if __name__ == "__main__":
    unittest.main()
