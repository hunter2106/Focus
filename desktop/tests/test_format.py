"""
Tests for the countdown and span formatters.

The numbers here are the ones the Kotlin produces for the same input, since
the two sides show the same session and a difference would be a visible
inconsistency rather than a hidden one.
"""

import unittest

from focus.core.format import format_clock, format_span
from focus.core.plan import MINUTE_MS


class Countdown(unittest.TestCase):
    def test_a_phase_that_has_just_begun_shows_its_full_length(self):
        # Rounding up is the whole point. Rounding down shows 24:59 for the
        # first second of a 25 minute phase, which reads as a bug.
        self.assertEqual(format_clock(25 * MINUTE_MS), "25:00")
        self.assertEqual(format_clock(25 * MINUTE_MS - 1), "25:00")

    def test_whole_seconds(self):
        self.assertEqual(format_clock(9 * 60_000 + 5_000), "9:05")
        self.assertEqual(format_clock(0), "0:00")
        self.assertEqual(format_clock(1), "0:01")
        self.assertEqual(format_clock(1_000), "0:01")

    def test_hours_appear_only_when_there_are_some(self):
        self.assertEqual(format_clock(59 * 60_000 + 59_000), "59:59")
        self.assertEqual(format_clock(60 * 60_000), "1:00:00")
        self.assertEqual(format_clock(62 * 60_000 + 30_000), "1:02:30")

    def test_negative_time_reads_as_none_left_rather_than_raising(self):
        self.assertEqual(format_clock(-5_000), "0:00")


class Span(unittest.TestCase):
    def test_minutes_only(self):
        self.assertEqual(format_span(25 * MINUTE_MS), "25 min")
        self.assertEqual(format_span(0), "0 min")

    def test_whole_hours_drop_the_minutes(self):
        self.assertEqual(format_span(120 * MINUTE_MS), "2 h")

    def test_hours_and_minutes(self):
        self.assertEqual(format_span(115 * MINUTE_MS), "1 h 55 min")

    def test_the_default_plan_reads_as_the_phone_shows_it(self):
        from focus.core.plan import FocusSettings

        self.assertEqual(format_span(FocusSettings().build_plan().total_ms), "1 h 55 min")


if __name__ == "__main__":
    unittest.main()
