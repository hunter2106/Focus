"""
Tests for what the timer says.

The window renders this and decides nothing, which is what stops the overlay
and the main window disagreeing about the time remaining: neither of them
works it out.
"""

import unittest

from focus.core.display import (
    ACCENT_BREAK,
    ACCENT_FOCUS,
    ACCENT_IDLE,
    TICK_HIDDEN_MS,
    TICK_VISIBLE_MS,
    overlay_state,
    summary,
    tick_interval,
)
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart

START = SessionStart(wall_ms=1_700_000_000_000, boot_ms=400_000)
BLOCKING = ("discord", "vlc")


def at(elapsed_ms, settings=None, blocking=BLOCKING):
    session = Session(settings or FocusSettings(), START)
    return overlay_state(session, START.wall_ms + elapsed_ms, START.boot_ms + elapsed_ms, blocking)


class WithNoSession(unittest.TestCase):
    def test_there_is_nothing_to_show(self):
        state = overlay_state(None, 1, 1)
        self.assertFalse(state.visible)
        self.assertEqual(state.accent, ACCENT_IDLE)
        self.assertEqual(state.clock, "")

    def test_the_tooltip_says_so_plainly(self):
        self.assertEqual(overlay_state(None, 1, 1).tooltip, "No focus session is running")


class DuringFocus(unittest.TestCase):
    def test_it_shows_the_phase_and_the_countdown(self):
        state = at(0)
        self.assertTrue(state.visible)
        self.assertEqual(state.label, "Focus")
        self.assertEqual(state.clock, "25:00")
        self.assertEqual(state.detail, "1 of 7")
        self.assertEqual(state.accent, ACCENT_FOCUS)

    def test_a_phase_that_just_began_reads_as_its_full_length(self):
        # Rounding up, mirrored from the phone. Flooring would show 24:59 for
        # the first second, which reads as a bug to anyone watching it start.
        self.assertEqual(at(1).clock, "25:00")
        self.assertEqual(at(999).clock, "25:00")

    def test_progress_runs_from_nothing_to_everything(self):
        self.assertEqual(at(0).progress, 0.0)
        self.assertAlmostEqual(at(int(12.5 * MINUTE_MS)).progress, 0.5, places=5)
        self.assertGreater(at(25 * MINUTE_MS - 1).progress, 0.999)

    def test_it_names_what_is_being_held(self):
        self.assertEqual(at(0).blocking, BLOCKING)
        self.assertIn("discord, vlc", at(0).tooltip)


class DuringABreak(unittest.TestCase):
    def test_the_accent_changes_and_the_label_is_plain(self):
        state = at(26 * MINUTE_MS)
        self.assertTrue(state.visible)
        self.assertEqual(state.label, "Break")
        self.assertEqual(state.accent, ACCENT_BREAK)

    def test_a_long_break_is_named_as_one(self):
        state = at(115 * MINUTE_MS, FocusSettings(sets=2))
        self.assertEqual(state.label, "Long break")
        self.assertEqual(state.accent, ACCENT_BREAK)

    def test_nothing_is_listed_as_held_during_a_break(self):
        # Because nothing is. Showing the blocklist here would say the apps
        # are being held when they have just been released.
        state = at(26 * MINUTE_MS)
        self.assertEqual(state.blocking, ())
        self.assertIn("Holding: nothing", state.tooltip)


class WhenThePlanEnds(unittest.TestCase):
    def test_the_timer_disappears(self):
        total = FocusSettings().build_plan().total_ms
        state = at(total)
        self.assertFalse(state.visible)
        self.assertEqual(state.label, "Done")

    def test_a_finished_session_is_not_the_same_as_none_in_the_wording(self):
        total = FocusSettings().build_plan().total_ms
        self.assertEqual(at(total).detail, "Session finished")
        self.assertEqual(overlay_state(None, 1, 1).detail, "No session")


class ClockTampering(unittest.TestCase):
    def test_winding_the_clock_forward_does_not_move_the_timer(self):
        session = Session(FocusSettings(), START)
        honest = overlay_state(session, START.wall_ms + 60_000, START.boot_ms + 60_000)
        cheated = overlay_state(session, START.wall_ms + 9_000_000, START.boot_ms + 60_000)
        self.assertEqual(honest.clock, cheated.clock)


class TheMainWindowsText(unittest.TestCase):
    def test_with_no_session_it_invites_you_to_start_one(self):
        lines = summary(None, 1, 1, blocking=BLOCKING)
        self.assertEqual(lines.heading, "No session running")
        self.assertEqual(lines.clock, "")
        self.assertIn("discord", lines.blocking)

    def test_it_shows_the_task_the_phase_and_the_plan(self):
        session = Session(FocusSettings(), START)
        lines = summary(session, START.wall_ms + 60_000, START.boot_ms + 60_000,
                        task="DSA: segment trees", blocking=BLOCKING)
        self.assertEqual(lines.heading, "DSA: segment trees")
        self.assertIn("Focus, phase 1 of 7", lines.phase)
        self.assertEqual(lines.clock, "24:00")
        self.assertIn("7 phases", lines.plan)
        self.assertIn("1 h 55 min", lines.plan)
        self.assertIn("25 min focus", lines.plan)

    def test_a_finished_session_says_it_is_waiting_to_be_cleared(self):
        session = Session(FocusSettings(), START)
        total = session.settings.build_plan().total_ms
        lines = summary(session, START.wall_ms + total, START.boot_ms + total, task="x")
        self.assertIn("Finished", lines.phase)
        self.assertEqual(lines.clock, "")

    def test_an_unnamed_task_still_gets_a_heading(self):
        session = Session(FocusSettings(), START)
        lines = summary(session, START.wall_ms, START.boot_ms)
        self.assertEqual(lines.heading, "Focus session")


if __name__ == "__main__":
    unittest.main()


class HowOftenItLooks(unittest.TestCase):
    """
    The overlay is autostarted at login and spends most of its life hidden,
    so it should not read the session four times a second to show nothing.
    """

    def test_it_polls_slowly_while_there_is_nothing_to_show(self):
        self.assertEqual(tick_interval(False), TICK_HIDDEN_MS)
        self.assertEqual(TICK_HIDDEN_MS, 1_000)

    def test_it_polls_often_enough_for_a_countdown_to_look_smooth(self):
        self.assertEqual(tick_interval(True), TICK_VISIBLE_MS)
        self.assertLessEqual(TICK_VISIBLE_MS, 250)

    def test_the_two_rates_are_genuinely_different(self):
        self.assertGreater(TICK_HIDDEN_MS, TICK_VISIBLE_MS)
