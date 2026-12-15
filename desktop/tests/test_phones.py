"""
Tests for the lines the window shows about paired phones.

Small, and worth having because every one of these cases has a wrong
answer that looks plausible: a phone never heard from reading as fifty six
years ago, a clock that went backwards reading as a date in the future,
and a code that has expired still sitting there looking usable.
"""

import unittest

from focus.core.phones import (
    DAY_MS,
    HOUR_MS,
    MINUTE_MS,
    NOW_MS,
    code_line,
    describe_seen,
    summary,
)

NOW = 1_700_000_000_000


class WhenAPhoneWasLastHere(unittest.TestCase):
    def test_a_phone_that_just_spoke_is_here_now(self):
        self.assertEqual(describe_seen(NOW, NOW), "here now")
        self.assertEqual(describe_seen(NOW - NOW_MS + 1, NOW), "here now")

    def test_it_says_how_it_got_here_when_it_knows(self):
        self.assertEqual(describe_seen(NOW, NOW, "on this network"), "here now on this network")

    def test_minutes_hours_and_days(self):
        self.assertEqual(describe_seen(NOW - 5 * MINUTE_MS, NOW), "5 min ago")
        self.assertEqual(describe_seen(NOW - HOUR_MS, NOW), "1 hour ago")
        self.assertEqual(describe_seen(NOW - 3 * HOUR_MS, NOW), "3 hours ago")
        self.assertEqual(describe_seen(NOW - DAY_MS, NOW), "1 day ago")
        self.assertEqual(describe_seen(NOW - 9 * DAY_MS, NOW), "9 days ago")

    def test_a_phone_never_heard_from_is_not_a_length_of_time(self):
        # Zero is not a time. Treated as one it reads as fifty six years.
        self.assertEqual(describe_seen(0, NOW), "not seen since it was added")
        self.assertEqual(describe_seen(-1, NOW), "not seen since it was added")

    def test_a_clock_that_went_backwards_reads_as_now(self):
        # Happens when the laptop wakes with a stale clock. The honest
        # answer is not a negative age printed as a huge positive one.
        self.assertEqual(describe_seen(NOW + HOUR_MS, NOW), "here now")


class TheCodeWhileItLasts(unittest.TestCase):
    def test_it_shows_the_code_and_the_time_it_has_left(self):
        self.assertEqual(code_line("481902", 120_000), "481902   2:00 left")
        self.assertEqual(code_line("481902", 61_000), "481902   1:01 left")

    def test_a_part_second_still_counts_as_a_second(self):
        # Or the last second of a code reads as none left while it works.
        self.assertEqual(code_line("481902", 1), "481902   0:01 left")

    def test_a_code_with_no_time_is_nothing_to_show(self):
        self.assertEqual(code_line("481902", 0), "")
        self.assertEqual(code_line("481902", -5), "")
        self.assertEqual(code_line("", 120_000), "")


class TheHeading(unittest.TestCase):
    def test_it_counts_rather_than_leaving_a_blank(self):
        self.assertEqual(summary(0), "No phones yet")
        self.assertEqual(summary(1), "1 phone")
        self.assertEqual(summary(4), "4 phones")


if __name__ == "__main__":
    unittest.main()
