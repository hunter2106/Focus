"""
Tests for the history window.

The arithmetic is tested in test_history.py and the wording is pinned by a
fixture both devices read, so what is left here is the window: that it asks
for the right days, that switching the range changes them, that the figures it
shows are the ones the arithmetic produced, and that opening it twice does not
leave two of them.

Drawing itself is not tested, and deliberately. Asserting the colour of a
pixel is a test of cairo rather than of this project, and the two decisions
that would make a bar wrong, how tall it is and what colour, are both answered
in core and tested there against the phone. What is left is geometry, which
genuinely needs eyes.
"""

import pathlib
import tempfile
import unittest

from focus.core.activity import Record
from focus.core.history import MONTH_DAYS, WEEK_DAYS, DayState
from focus.core.tasks import Day, Task
from focus.daemon import now_wall_ms
from focus.tracking import ActivityStore, day_start_wall_ms

from tests.isolation import have_display, have_gtk, isolate_home

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY_MS = 86_400_000


@unittest.skipUnless(have_gtk() and have_display(), "needs Gtk and a display")
class DetailsWindowTests(unittest.TestCase):
    """
    Shared setup: an isolated home and a store we control.

    Skipped where the toolkit or a display is missing, which is a CI runner.
    These used to error there instead, twenty two of them, on the first build
    after the history window was written: the module imports Gtk, the runner
    has no PyGObject, and a test that cannot run was being counted as a test
    that failed.
    """

    def setUp(self):
        self.home = isolate_home(self)
        # Imported here rather than at module scope, so a machine without the
        # toolkit skips these tests rather than failing to collect the suite.
        from focus import details

        self.details = details
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name) / "activity.json"
        self.store = ActivityStore(self.path)
        self.today = day_start_wall_ms(now_wall_ms())

    def write(self, *worked_hours):
        """Records ending today, oldest first, an hour into each day."""
        count = len(worked_hours)
        records = []
        for index, hours in enumerate(worked_hours):
            if hours <= 0:
                continue
            start = self.today - (count - 1 - index) * DAY_MS + HOUR
            records.append(
                Record(
                    start_wall_ms=start,
                    worked_ms=int(hours * HOUR),
                    watched_ms=int(hours * HOUR) + MINUTE,
                )
            )
        self.store.save(records)
        return records

    def window(self, day=None):
        window = self.details.DetailsWindow(
            store=self.store,
            day=day if day is not None else Day(tasks=(Task("DSA"),), daily_minutes=360),
        )
        self.addCleanup(window.destroy)
        return window


class WhatTheWindowAsksFor(DetailsWindowTests):
    def test_it_opens_on_a_week(self):
        window = self.window()
        self.assertEqual(WEEK_DAYS, window.days_shown)
        self.assertEqual(WEEK_DAYS, len(window.history().bars))

    def test_the_last_bar_is_today(self):
        self.write(1, 1, 1)
        window = self.window()
        self.assertEqual(self.today, window.history().bars[-1].day_start_wall_ms)

    def test_switching_to_a_month_asks_for_thirty_days(self):
        window = self.window()
        window.month_button.set_active(True)
        self.assertEqual(MONTH_DAYS, window.days_shown)
        self.assertEqual(MONTH_DAYS, len(window.history().bars))

    def test_and_switching_back_asks_for_seven(self):
        window = self.window()
        window.month_button.set_active(True)
        window.week_button.set_active(True)
        self.assertEqual(WEEK_DAYS, window.days_shown)
        self.assertEqual(WEEK_DAYS, len(window.history().bars))

    def test_the_chart_is_handed_the_history_it_computed(self):
        self.write(6, 0, 3)
        window = self.window()
        self.assertIsNotNone(window.chart.history)
        self.assertEqual(
            [bar.worked_ms for bar in window.history().bars],
            [bar.worked_ms for bar in window.chart.history.bars],
        )

    def test_a_day_with_no_records_is_still_a_bar(self):
        # The same rule the chart is built on, reaching the window: a gap is
        # a bar of zero, not an absent bar.
        self.write(6, 0, 6)
        window = self.window()
        worked = [bar.worked_ms for bar in window.chart.history.bars]
        self.assertEqual(WEEK_DAYS, len(worked))
        self.assertEqual([6 * HOUR, 0, 6 * HOUR], worked[-3:])


class TheGoalComesFromTheDay(DetailsWindowTests):
    def test_the_configured_goal_sets_the_line(self):
        window = self.window(day=Day(daily_minutes=360))
        self.assertEqual(6 * HOUR, window.history().goal_ms)

    def test_a_different_goal_moves_it(self):
        window = self.window(day=Day(daily_minutes=480))
        self.assertEqual(8 * HOUR, window.history().goal_ms)

    def test_and_moves_the_colours_with_it(self):
        # Three hours is green against a three hour goal and orange against
        # a six hour one. The window must not have its own idea of either.
        self.write(3)
        six = self.window(day=Day(daily_minutes=360))
        three = self.window(day=Day(daily_minutes=180))
        self.assertIs(DayState.PARTIAL, six.history().bars[-1].state)
        self.assertIs(DayState.MET, three.history().bars[-1].state)

    def test_the_goal_is_re_read_rather_than_held(self):
        # It can be edited in the config while the window is open, and a
        # chart whose colours came from the goal as it was when the window
        # opened would disagree with the line drawn beside them.
        window = self.details.DetailsWindow(store=self.store)
        self.addCleanup(window.destroy)
        self.assertGreater(window.day().daily_minutes, 0)


class TheFiguresItShows(DetailsWindowTests):
    def figures(self, window):
        return {key: label.get_text() for key, label in window.figures.items()}

    def test_they_are_the_words_the_arithmetic_produced(self):
        self.write(6, 0, 3, 6, 6, 0, 6)
        window = self.window()
        history = window.history()
        shown = self.figures(window)
        self.assertEqual(history.describe_average(), shown["average"])
        self.assertEqual(history.describe_goal(), shown["goal"])
        self.assertEqual(history.describe_streak(), shown["streak"])
        self.assertEqual(history.describe_week(), shown["week"])
        self.assertEqual(history.describe_total(), window.heading.get_text())

    def test_the_best_day_is_named(self):
        self.write(2, 7, 1)
        window = self.window()
        self.assertIn("7 h", self.figures(window)["total"])

    def test_an_empty_store_says_so_rather_than_showing_zeroes(self):
        window = self.window()
        self.assertIn("Goal met 0 of 7", self.figures(window)["goal"])
        self.assertIn("No streak yet", self.figures(window)["streak"])

    def test_the_effort_line_is_shown_and_is_the_arithmetic_s_words(self):
        self.write(6, 0, 3)
        window = self.window()
        self.assertEqual(
            window.history().describe_effort(), self.figures(window)["effort"]
        )

    def test_a_bar_meaning_two_things_says_which_is_which(self):
        # The grey is a second fact rather than a weaker shade of the first,
        # so the window has to name it somewhere.
        window = self.window()
        self.assertIn("not working", window.legend.get_text())

    def test_the_chart_is_given_the_watched_figure_too(self):
        # The backdrop is drawn from watched_ms, so a window that handed the
        # chart bars with watched stripped would draw nothing behind them
        # and silently claim every block was fully worked.
        self.write(3)
        window = self.window()
        self.assertGreater(window.chart.history.bars[-1].watched_ms, 0)

    def test_switching_the_range_updates_the_figures(self):
        # Fourteen days: a week window cannot compare against the previous
        # week and a month window can, so the week line has to change.
        self.write(*([1] * 7 + [3] * 7))
        window = self.window()
        week = self.figures(window)["week"]
        window.month_button.set_active(True)
        month = self.figures(window)["week"]
        self.assertNotEqual(week, month)
        self.assertIn("up", month)


@unittest.skipUnless(have_gtk() and have_display(), "needs Gtk and a display")
class OpeningItFromTheTimer(unittest.TestCase):
    """
    The button on the floating timer.

    The thing worth testing is that a second click presents the window that
    is already open rather than building another one drawing the same chart.
    """

    def setUp(self):
        self.home = isolate_home(self)
        import focus.overlay as overlay_module
        from focus.store import SessionStore

        self.overlay_module = overlay_module
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = overlay_module.Overlay(
            SessionStore(pathlib.Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)

    def test_the_timer_has_a_way_into_the_history(self):
        self.assertIsNotNone(self.window.details_button)
        self.assertIn(
            self.window.details_button, self.window.controls.get_children()
        )

    def test_it_says_what_it_does(self):
        self.window.apply_controls()
        self.assertIn("weeks", self.window.details_button.get_tooltip_text())

    def test_clicking_it_opens_one_window(self):
        self.window.details_button.clicked()
        opened = getattr(self.window, "_details", None)
        self.assertIsNotNone(opened)
        self.addCleanup(opened.destroy)

    def test_clicking_it_twice_does_not_open_two(self):
        self.window.details_button.clicked()
        first = self.window._details
        self.addCleanup(first.destroy)
        self.window.details_button.clicked()
        self.assertIs(first, self.window._details)

    def test_closing_it_lets_the_next_click_open_a_fresh_one(self):
        self.window.details_button.clicked()
        first = self.window._details
        first.destroy()
        self.assertIsNone(self.window._details)
        self.window.details_button.clicked()
        second = self.window._details
        self.assertIsNotNone(second)
        self.assertIsNot(first, second)
        self.addCleanup(second.destroy)


if __name__ == "__main__":
    unittest.main()
