"""
Tests for reading the escape attempts.

Every combination, because the bug this replaces was a single missing case:
with nothing held, the second attempt appended nothing and the command
concluded that held apps were safe, having tested nothing about held apps.
"""

import unittest

from focus.core.escape import EscapeReport, Verdict

THAW = "thawing the holder"
MIGRATE = "migrating a held process out"


class Verdicts(unittest.TestCase):
    def test_both_refused_is_the_only_secure_answer(self):
        report = EscapeReport(refused=(THAW, MIGRATE))
        self.assertIs(report.verdict, Verdict.SECURE)
        self.assertEqual(report.exit_code, 0)
        self.assertIn("cannot be freed without root", report.summary())

    def test_one_refused_and_one_skipped_is_not_secure(self):
        # The exact case that was reported as secure before. One check ran.
        report = EscapeReport(refused=(THAW,), skipped=(MIGRATE,))
        self.assertIs(report.verdict, Verdict.PARTIAL)
        self.assertNotIn("cannot be freed", report.summary())
        self.assertIn("Still unproven", report.summary())
        self.assertIn(MIGRATE, report.summary())

    def test_a_skipped_check_does_not_fail_the_command(self):
        # It is a gap in the testing, not a failure of the thing tested.
        # Exiting non zero would train anyone watching to ignore the code.
        self.assertEqual(EscapeReport(refused=(THAW,), skipped=(MIGRATE,)).exit_code, 0)

    def test_anything_succeeding_is_insecure_whatever_else_happened(self):
        for report in (
            EscapeReport(succeeded=(THAW,)),
            EscapeReport(refused=(MIGRATE,), succeeded=(THAW,)),
            EscapeReport(refused=(MIGRATE,), succeeded=(THAW,), skipped=("something",)),
            EscapeReport(succeeded=(THAW, MIGRATE)),
        ):
            with self.subTest(report=report):
                self.assertIs(report.verdict, Verdict.INSECURE)
                self.assertEqual(report.exit_code, 1)
                self.assertIn("not giving the guarantee", report.summary())

    def test_one_escape_outweighs_any_number_of_refusals(self):
        report = EscapeReport(refused=("a", "b", "c", "d"), succeeded=(THAW,))
        self.assertIs(report.verdict, Verdict.INSECURE)

    def test_nothing_attempted_at_all_shows_nothing(self):
        report = EscapeReport()
        self.assertIs(report.verdict, Verdict.PARTIAL)
        self.assertEqual(report.exit_code, 0)
        self.assertIn("nothing has been shown", report.summary())

    def test_everything_skipped_shows_nothing(self):
        report = EscapeReport(skipped=(THAW, MIGRATE))
        self.assertIs(report.verdict, Verdict.PARTIAL)
        self.assertIn("nothing has been shown", report.summary())


class Counting(unittest.TestCase):
    def test_attempted_counts_only_what_actually_ran(self):
        report = EscapeReport(refused=(THAW,), succeeded=("x",), skipped=(MIGRATE, "y"))
        self.assertEqual(report.attempted, 2)
        self.assertEqual(report.total, 4)

    def test_the_summary_names_the_fraction_that_ran(self):
        report = EscapeReport(refused=(THAW,), skipped=(MIGRATE,))
        self.assertIn("1 of 2 checks ran", report.summary())

    def test_a_report_with_nothing_in_it_counts_nothing(self):
        self.assertEqual(EscapeReport().attempted, 0)
        self.assertEqual(EscapeReport().total, 0)


if __name__ == "__main__":
    unittest.main()
