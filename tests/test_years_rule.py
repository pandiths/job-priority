import unittest
import scoring


class YearsRule(unittest.TestCase):
    def job(self, text="", title="Software Engineer"):
        return {"title": title, "company": "Acme", "text": text}

    def test_five_plus_years_is_blocked(self):
        self.assertIn("Requires 5+ years", scoring.blocked(self.job(), 5))
        self.assertIn("Requires 8+ years", scoring.blocked(self.job(), 8))

    def test_four_years_is_allowed_but_ranked_low(self):
        self.assertEqual(scoring.blocked(self.job(), 4), "")
        self.assertLess(scoring.level_score(4, "Software Engineer", ""), scoring.level_score(3, "Software Engineer", ""))
        self.assertLessEqual(scoring.level_score(4, "Software Engineer", ""), 30)

    def test_unknown_or_met_years_are_untouched(self):
        self.assertEqual(scoring.blocked(self.job(), None), "")
        self.assertEqual(scoring.blocked(self.job(), 3), "")
        self.assertEqual(scoring.level_score(None, "Software Engineer", ""), 65)

    def test_capital_one_wording(self):
        text = ("About the team. " * 30 + "\nBasic Qualifications:\nBachelor's Degree\nAt least 4 years of experience in software engineering "
                "(Internship experience does not apply)\nAt least 2 years of experience with public cloud platforms\n"
                "Preferred Qualifications:\n7+ years of experience coding\n" + "x" * 400)
        self.assertEqual(scoring.required_years(text), 4)


if __name__ == "__main__":
    unittest.main()


class SponsorReader(unittest.TestCase):
    def test_refusal_with_eg_list_is_a_no(self):
        t = ("At this time, Capital One will not sponsor a new applicant for employment authorization, or offer any immigration "
             "related support for this position (e.g. H1B, F-1 OPT, F-1 STEM OPT, F-1 CPT, J-1, TN, E-3, and O-1, or any other "
             "forms of work authorization that require immigration support from an employer).")
        self.assertEqual(scoring.sponsor_signal(t), "no")

    def test_plain_yes_still_yes(self):
        self.assertEqual(scoring.sponsor_signal("We offer H-1B visa sponsorship for this role."), "yes")
