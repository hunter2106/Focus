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
    tick_interval,
)
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart

START = SessionStart(wall_ms=1_700_000_000_000, boot_ms=400_000)
BLOCKING = ("discord", "vlc")


def at(effective_ms, settings=None, blocking=BLOCKING):
    """
    The window's contents after this much effort.

    The parameter used to be time since the start, and most of these cases
    read the same either way: the plan does not care where its input came
    from, which is why switching the input was safe.
    """
    session = Session(settings or FocusSettings(), START)
    return overlay_state(session, effective_ms, START.wall_ms + effective_ms, blocking)


class WithNoSession(unittest.TestCase):
    def test_there_is_nothing_to_show(self):
        state = overlay_state(None, 0, 1)
        self.assertFalse(state.visible)
        self.assertEqual(state.accent, ACCENT_IDLE)
        self.assertEqual(state.clock, "")

    def test_the_tooltip_says_so_plainly(self):
        self.assertEqual(overlay_state(None, 0, 1).tooltip, "No focus session is running")


class DuringFocus(unittest.TestCase):
    def test_it_shows_the_phase_and_the_countdown(self):
        state = at(0)
        self.assertTrue(state.visible)
        self.assertEqual(state.label, "Focus")
        self.assertEqual(state.clock, "25:00")
        self.assertIn("1 of 7", state.detail)
        # And when the whole plan ends, which the countdown above cannot say.
        self.assertIn("left", state.detail)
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

    def test_the_tooltip_leaves_the_countdown_out(self):
        # The clock is on screen an inch away, and repeating it here made the
        # text change every second. A tooltip whose text is reset while it is
        # showing never times out, so it sat there permanently and read as a
        # notification that would not go away.
        self.assertNotIn(at(0).clock, at(0).tooltip)
        self.assertNotIn("left", at(0).tooltip)

    def test_the_tooltip_changes_only_when_the_phase_does(self):
        within_phase = {at(ms).tooltip for ms in (0, 1_000, 60_000, 20 * MINUTE_MS)}
        self.assertEqual(len(within_phase), 1)
        self.assertNotEqual(at(0).tooltip, at(26 * MINUTE_MS).tooltip)


class TimeLeftToFinish(unittest.TestCase):
    """
    The clock counts this block down. This is the other question: when is the
    whole thing over, breaks included, which is what you ask before deciding
    whether to start something else.
    """

    def _state(self, elapsed_ms, blocks=4, minutes=25):
        session = Session(
            FocusSettings(focus_minutes=minutes, focus_blocks_per_set=blocks),
            START,
        )
        return overlay_state(session, elapsed_ms, START.wall_ms + elapsed_ms,)

    def test_at_the_start_it_is_the_whole_plan(self):
        session = Session(FocusSettings(focus_minutes=25, focus_blocks_per_set=4), START)
        total = session.settings.build_plan().total_ms
        self.assertEqual(self._state(0).session_remaining_ms, total)

    def test_it_counts_down_with_the_session(self):
        first = self._state(0).session_remaining_ms
        later = self._state(10 * MINUTE_MS).session_remaining_ms
        self.assertEqual(first - later, 10 * MINUTE_MS)

    def test_it_keeps_counting_through_a_break(self):
        """
        Breaks are part of when you finish, so the figure must not stall
        during one. The phase clock restarts; this does not.
        """
        session = Session(FocusSettings(focus_minutes=25, focus_blocks_per_set=4), START)
        during_break = 26 * MINUTE_MS
        before = self._state(during_break).session_remaining_ms
        after = self._state(during_break + MINUTE_MS).session_remaining_ms
        self.assertEqual(before - after, MINUTE_MS)

    def test_it_never_goes_negative(self):
        session = Session(FocusSettings(focus_minutes=25, focus_blocks_per_set=4), START)
        total = session.settings.build_plan().total_ms
        # One tick before the end, since the plan is over after it.
        self.assertGreaterEqual(self._state(total - 1).session_remaining_ms, 0)

    def test_there_is_none_without_a_session(self):
        self.assertEqual(overlay_state(None, 0, 1).session_remaining_ms, 0)

    def test_the_detail_line_carries_it(self):
        detail = self._state(0).detail
        self.assertIn("\u00b7", detail, "the house separator, not a dash")
        self.assertIn("left", detail)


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
        self.assertEqual(overlay_state(None, 0, 1).detail, "No session")


class ClockTampering(unittest.TestCase):
    """
    The window reads no clock for the countdown any more, so there is
    nothing here to wind. What is left is the one place a wall clock still
    reaches the display: the finish time, which is a lower bound.
    """

    def test_the_countdown_comes_from_the_effort_and_nothing_else(self):
        session = Session(FocusSettings(), START)
        honest = overlay_state(session, 60_000, START.wall_ms + 60_000)
        cheated = overlay_state(session, 60_000, START.wall_ms + 9_000_000)
        self.assertEqual(honest.clock, cheated.clock)

    def test_only_the_earliest_finish_moves_with_the_wall_clock(self):
        # Which it must: it is a wall clock time, and saying when the plan
        # could be done needs to know what time it is now.
        session = Session(FocusSettings(), START)
        honest = overlay_state(session, 60_000, START.wall_ms + 60_000)
        later = overlay_state(session, 60_000, START.wall_ms + 9_000_000)
        self.assertNotEqual(honest.finish_at, later.finish_at)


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


class TheHoverControls(unittest.TestCase):
    """
    Tests for what the timer offers under the pointer.

    The buttons never come and go, only their enabled state. A row that
    gained and lost buttons would resize the window under the pointer, and a
    control that vanishes as you reach for it is worse than a greyed one.
    """

    def _controls(self, elapsed_ms=None, hovered=True):
        from focus.core.display import controls_for

        if elapsed_ms is None:
            return controls_for(None, 0, hovered)
        session = Session(FocusSettings(), START)
        return controls_for(session, elapsed_ms, hovered)

    def test_they_appear_on_hover_and_not_otherwise(self):
        self.assertTrue(self._controls(hovered=True).shown)
        self.assertFalse(self._controls(hovered=False).shown)

    def test_with_no_session_you_can_start_but_not_stop(self):
        controls = self._controls()
        self.assertTrue(controls.can_start)
        self.assertFalse(controls.can_stop)

    def test_while_a_session_runs_you_can_stop_but_not_start(self):
        controls = self._controls(elapsed_ms=60_000)
        self.assertFalse(controls.can_start)
        self.assertTrue(controls.can_stop)

    def test_during_a_break_it_is_still_a_running_session(self):
        # A break is part of the session, so starting another would replace
        # the one you are in the middle of.
        controls = self._controls(elapsed_ms=26 * MINUTE_MS)
        self.assertFalse(controls.can_start)
        self.assertTrue(controls.can_stop)

    def test_a_finished_session_lets_you_start_again(self):
        total = FocusSettings().build_plan().total_ms
        controls = self._controls(elapsed_ms=total + 1_000)
        self.assertTrue(controls.can_start)
        self.assertFalse(controls.can_stop)

    def test_both_say_they_will_ask_for_a_password(self):
        # Because they will, and a button that silently needs one is a button
        # that looks broken when the dialog is behind another window.
        idle = self._controls()
        self.assertIn("password", idle.start_tooltip)
        running = self._controls(elapsed_ms=60_000)
        self.assertIn("password", running.stop_tooltip)

    def test_a_disabled_button_says_why(self):
        self.assertIn("already running", self._controls(elapsed_ms=60_000).start_tooltip)
        self.assertIn("Nothing to stop", self._controls().stop_tooltip)

    def test_start_needs_a_task_when_the_day_has_any(self):
        from focus.core.display import controls_for
        from focus.core.tasks import CHOICE_NONE, CHOICE_NOTHING, CHOICE_TASK, Day, Task

        day = Day(tasks=(Task(name="DSA"),))
        refused = controls_for(None, 0, hovered=True,
                               day=day, choice=CHOICE_NOTHING)
        self.assertFalse(refused.can_start)
        self.assertIn("Pick a task", refused.blocked_reason)
        for choice in (CHOICE_TASK, CHOICE_NONE):
            with self.subTest(choice=choice):
                allowed = controls_for(None, 0, hovered=True,
                                       day=day, choice=choice)
                self.assertTrue(allowed.can_start)
                self.assertEqual(allowed.blocked_reason, "")

    def test_a_day_with_no_tasks_may_always_start(self):
        # Nothing to choose, so refusing would leave the app unusable for
        # anyone who has not written a config yet.
        from focus.core.display import controls_for
        from focus.core.tasks import CHOICE_NOTHING, Day

        controls = controls_for(None, 0, hovered=True,
                               day=Day(), choice=CHOICE_NOTHING)
        self.assertTrue(controls.can_start)

    def test_the_buttons_offered_never_change(self):
        # Only their enabled state does, which is what keeps the window from
        # resizing under the pointer.
        from dataclasses import fields

        names = {f.name for f in fields(self._controls())}
        self.assertEqual(
            names,
            {"shown", "can_start", "can_stop", "start_tooltip", "stop_tooltip",
             "blocked_reason", "closes", "close_tooltip"},
        )

    def test_with_no_session_the_close_button_closes(self):
        controls = self._controls()
        self.assertTrue(controls.closes)
        self.assertEqual("Close the timer", controls.close_tooltip)

    def test_mid_session_it_hides_instead(self):
        """
        The timer is the only thing on this machine watching whether you are
        working, and a focus phase now advances by nothing else. A timer that
        quit would leave a block that no amount of typing could finish, and
        the only way out would be the password.
        """
        controls = self._controls(elapsed_ms=60_000)
        self.assertFalse(controls.closes)
        self.assertIn("Hide", controls.close_tooltip)
        self.assertIn("keeps counting", controls.close_tooltip)

    def test_a_break_is_mid_session_too(self):
        # The break ends on its own, but the focus phase after it would open
        # with nothing reporting, so the window stays alive through both.
        controls = self._controls(elapsed_ms=26 * 60_000)
        self.assertFalse(controls.closes)

    def test_once_the_plan_is_over_it_closes_again(self):
        controls = self._controls(elapsed_ms=FocusSettings().build_plan().total_ms + 1)
        self.assertTrue(controls.closes)

    def test_there_is_no_pause(self):
        # A pause reachable without a password is a way to end a focus phase
        # without one, which is the single thing this project exists to
        # prevent. If pause ever arrives it should arrive deliberately, with
        # this test changed on purpose.
        from dataclasses import fields

        names = {f.name for f in fields(self._controls())}
        self.assertNotIn("can_pause", names)


class TheTrackedTimeBadge(unittest.TestCase):
    """
    The one line of tracking on the floating timer.

    Four cases, and the one that matters is "a session is running and nothing
    is counting it". That has to read as absent rather than as zero, because
    zero is a claim about the person and absent is a claim about the tracker.
    """

    def _live(self, **kwargs):
        from focus.core.activity import Live

        defaults = dict(tracking=True, working=False, studied=None, worked_today_ms=0)
        defaults.update(kwargs)
        return Live(**defaults)

    def _studied(self, worked_ms, focus_ms):
        from focus.core.activity import Studied

        return Studied(worked_ms=worked_ms, watched_ms=focus_ms, focus_elapsed_ms=focus_ms)

    def test_working_right_now_is_a_filled_dot(self):
        from focus.core.display import BADGE_WORKING, DOT_WORKING, studied_badge

        badge = studied_badge(self._live(working=True, studied=self._studied(45_000, 60_000)))
        self.assertTrue(badge.text.startswith(DOT_WORKING))
        self.assertEqual(badge.state, BADGE_WORKING)

    def test_having_stopped_is_a_hollow_one(self):
        from focus.core.display import BADGE_RESTING, DOT_RESTING, studied_badge

        badge = studied_badge(self._live(working=False, studied=self._studied(45_000, 60_000)))
        self.assertTrue(badge.text.startswith(DOT_RESTING))
        self.assertEqual(badge.state, BADGE_RESTING)

    def test_the_two_dots_are_the_same_width(self):
        # The badge sits in a 132 pixel window. A dot that changed width would
        # shift the text beside it every time you paused.
        from focus.core.display import DOT_RESTING, DOT_WORKING

        self.assertEqual(len(DOT_WORKING), len(DOT_RESTING))

    def test_the_first_minute_reads_as_a_clock_too(self):
        from focus.core.display import studied_badge

        badge = studied_badge(self._live(working=True, studied=self._studied(45_000, 60_000)))
        self.assertIn("0:45", badge.text)

    def test_after_a_minute_it_keeps_the_seconds(self):
        from focus.core.display import studied_badge

        badge = studied_badge(self._live(working=True, studied=self._studied(2_880_000, 3_300_000)))
        self.assertIn("48:00", badge.text)

    def test_an_untracked_session_says_so_rather_than_showing_zero(self):
        from focus.core.display import BADGE_OFF, studied_badge

        badge = studied_badge(self._live(tracking=False, studied=self._studied(0, 600_000)))
        self.assertEqual(badge.text, "not tracked")
        self.assertEqual(badge.state, BADGE_OFF)

    def test_with_no_session_it_shows_what_the_day_came_to(self):
        from focus.core.display import studied_badge

        badge = studied_badge(self._live(worked_today_ms=7_800_000))
        self.assertEqual(badge.text, "2:10:00 today")

    def test_with_nothing_done_today_it_says_nothing_at_all(self):
        from focus.core.display import studied_badge

        self.assertEqual(studied_badge(self._live()).text, "")


class TheProgressBars(unittest.TestCase):
    """
    The day's bar and one per task.

    The case that needed the most care is not a full bar or an empty one, it
    is an empty one with two possible causes. Zero on a task bar means either
    you did none of it or nothing told the tracker which tab you were on, and
    a board that could not say which would make the honest state look like the
    broken one.
    """

    def setUp(self):
        from focus.core.tasks import Day, Task

        self.day = Day(
            tasks=(Task("prep"), Task("guide"), Task("reference")),
            daily_minutes=360,
        )

    def _live(self, worked_today_ms, by_task=(), chosen=""):
        from focus.core.activity import Live

        return Live(
            tracking=True, working=True, studied=None,
            worked_today_ms=worked_today_ms, today_by_task=tuple(sorted(by_task)),
            chosen=chosen,
        )

    def test_a_fresh_day_shows_real_bars_at_zero(self):
        from focus.core.display import BAR_NEXT, BAR_OPEN, bars_for

        board = bars_for(self.day, self._live(0))
        self.assertEqual(board.day.fraction, 0.0)
        self.assertEqual([r.state for r in board.tasks], [BAR_NEXT, BAR_OPEN, BAR_OPEN])
        self.assertEqual(board.note, "", "a day nobody has started needs no explanation")

    def test_the_day_bar_is_real_before_anything_reports_tabs(self):
        from focus.core.display import BAR_DAY, BAR_UNKNOWN, bars_for

        board = bars_for(self.day, self._live(45 * 60_000))
        self.assertEqual(board.day.state, BAR_DAY)
        self.assertAlmostEqual(board.day.fraction, 0.125)
        self.assertIn("45:00", board.day.detail)
        self.assertTrue(all(r.state == BAR_UNKNOWN for r in board.tasks))

    def test_empty_task_bars_say_why_and_what_to_do(self):
        """
        With nothing selected the note has to be actionable, because this is
        the state a new user is in and a bare zero would read as a bug.
        """
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(45 * 60_000))
        self.assertIn("No task is selected", board.note)
        self.assertIn("focusctl on 1", board.note)
        for row in board.tasks:
            # A question mark, not the words. The name has its own column
            # beside this one and spelling it out there ate the name.
            self.assertTrue(row.detail.startswith("? /"), row.detail)

    def test_a_chosen_task_that_has_earned_nothing_yet_reads_differently(self):
        """
        Selected but still at zero is a different state from nothing selected,
        and telling someone who has just chosen a task to choose a task would
        read as the app not having noticed.
        """
        from focus.core.display import BAR_CURRENT, bars_for

        board = bars_for(self.day, self._live(45 * 60_000, chosen="guide"))
        self.assertNotIn("No task is selected", board.note)
        self.assertIn("Nothing claimed any time yet", board.note)
        self.assertEqual(
            [r.state for r in board.tasks if r.label == "guide"], [BAR_CURRENT]
        )
        # And the others are honest zeros rather than unknowns. The selector
        # is working, so nothing here is unreported: drawing them washed out
        # would say the app had not noticed the choice.
        from focus.core.display import BAR_UNKNOWN

        others = [r.state for r in board.tasks if r.label != "guide"]
        self.assertNotIn(BAR_UNKNOWN, others)
        for row in board.tasks:
            self.assertNotIn("not reported", row.detail)

    def test_the_current_task_is_marked_and_says_now(self):
        from focus.core.display import BAR_CURRENT, bars_for

        board = bars_for(self.day, self._live(
            110 * 60_000, (("prep", 60 * 60_000), ("guide", 40 * 60_000)), chosen="guide"))
        marked = [r for r in board.tasks if r.state == BAR_CURRENT]
        self.assertEqual([r.label for r in marked], ["guide"])
        # The blue bar says "now". Saying it in words as well cost the room
        # the task name needed.
        self.assertEqual(marked[0].detail, "40:00 / 2:00:00")

    def test_the_current_task_beats_both_done_and_the_suggestion(self):
        """
        What is actually happening is more use than what was planned. Seeing
        it is how you catch having left the selector on the wrong task.
        """
        from focus.core.display import BAR_CURRENT, bars_for

        board = bars_for(self.day, self._live(
            200 * 60_000, (("prep", 180 * 60_000),), chosen="prep"))
        self.assertEqual(board.tasks[0].state, BAR_CURRENT)

    def test_only_one_task_is_ever_current(self):
        from focus.core.display import BAR_CURRENT, bars_for

        board = bars_for(self.day, self._live(60_000, chosen="prep"))
        self.assertEqual(len([r for r in board.tasks if r.state == BAR_CURRENT]), 1)

    def test_with_attribution_the_bars_fill(self):
        from focus.core.display import BAR_OPEN, bars_for

        board = bars_for(self.day, self._live(
            180 * 60_000, (("prep", 100 * 60_000), ("guide", 60 * 60_000))))
        self.assertEqual(board.tasks[0].state, BAR_OPEN)
        self.assertEqual(board.tasks[0].detail, "1:40:00 / 3:00:00")
        self.assertAlmostEqual(board.tasks[0].fraction, 100 / 180)

    def test_a_finished_task_reads_as_done(self):
        from focus.core.display import BAR_DONE, bars_for

        board = bars_for(self.day, self._live(
            180 * 60_000, (("prep", 180 * 60_000),)))
        self.assertEqual(board.tasks[0].state, BAR_DONE)
        self.assertEqual(board.tasks[0].detail, "done")
        self.assertEqual(board.tasks[0].fraction, 1.0)

    def test_the_task_to_be_on_is_marked(self):
        from focus.core.display import BAR_NEXT, bars_for

        # prep has the most time left in minutes, reference the least, but
        # reference is furthest behind its own smaller share.
        board = bars_for(self.day, self._live(
            180 * 60_000, (("prep", 120 * 60_000), ("guide", 60 * 60_000))))
        marked = [r.label for r in board.tasks if r.state == BAR_NEXT]
        self.assertEqual(marked, ["reference"])

    def test_only_one_task_is_ever_marked_next(self):
        from focus.core.display import BAR_NEXT, bars_for

        board = bars_for(self.day, self._live(60_000, (("prep", 60_000),)))
        self.assertEqual(len([r for r in board.tasks if r.state == BAR_NEXT]), 1)

    def test_the_day_bar_counts_time_no_task_claimed(self):
        """
        Deliberate, and the reason the two can disagree. Six hours at the desk
        is six hours whether or not a task recognised the page, so the day bar
        counts it and the task bars do not.
        """
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(
            360 * 60_000, (("prep", 60 * 60_000),)))
        self.assertEqual(board.day.fraction, 1.0)
        self.assertAlmostEqual(board.tasks[0].fraction, 60 / 180)
        self.assertIn("worked on nothing recognised", board.note)

    def test_the_day_bar_says_how_much_is_left(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(45 * 60_000))
        self.assertEqual(board.day.detail, "45:00 / 6:00:00")
        self.assertEqual(board.day.remaining, "5:15:00 left")

    def test_a_finished_day_says_done_rather_than_nothing_left(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(360 * 60_000))
        self.assertEqual(board.day.remaining, "done")

    def test_every_row_carries_both_percentages(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(
            180 * 60_000, (("prep", 90 * 60_000),), chosen="prep"))
        self.assertEqual(board.day.done_percent, "50.00%")
        self.assertEqual(board.day.left_percent, "50.00%")
        self.assertEqual(board.tasks[0].done_percent, "50.00%")
        self.assertEqual(board.tasks[0].left_percent, "50.00%")

    def test_the_percentages_have_two_decimals(self):
        """
        One percent of a six hour day is three and a half minutes, so a whole
        number would sit still for minutes at a time and look stuck.
        """
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(60_000, (("prep", 60_000),), chosen="prep"))
        self.assertEqual(board.day.done_percent, "0.28%")
        self.assertEqual(board.day.left_percent, "99.72%")

    def test_they_always_add_to_a_hundred(self):
        from focus.core.display import bars_for

        for worked in (0, 1, 60_000, 95 * 60_000, 359 * 60_000, 360 * 60_000):
            board = bars_for(self.day, self._live(worked))
            done = float(board.day.done_percent.rstrip("%"))
            left = float(board.day.left_percent.rstrip("%"))
            self.assertAlmostEqual(done + left, 100.0, places=2)

    def test_an_unreported_task_shows_no_percentage_at_all(self):
        """
        Not 0.00%. Zero and unknown are different claims, and a bar showing
        0.00% for both would be making the wrong one.
        """
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(45 * 60_000))
        self.assertEqual(board.tasks[0].done_percent, "?")
        self.assertEqual(board.tasks[0].left_percent, "?")
        self.assertEqual(board.tasks[0].remaining, "")

    def test_each_task_says_its_own_time_left(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(
            120 * 60_000, (("prep", 60 * 60_000), ("guide", 60 * 60_000)),
            chosen="prep"))
        self.assertEqual(board.tasks[0].remaining, "2:00:00 left")
        self.assertEqual(board.tasks[1].remaining, "1:00:00 left")

    def test_a_finished_task_says_done_rather_than_a_time(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(
            180 * 60_000, (("prep", 180 * 60_000),)))
        self.assertEqual(board.tasks[0].remaining, "done")

    def test_the_day_bar_stops_at_full(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(600 * 60_000, (("prep", 60_000),)))
        self.assertEqual(board.day.fraction, 1.0)

    def test_no_tasks_configured_says_so(self):
        from focus.core.tasks import Day
        from focus.core.display import BAR_UNKNOWN, bars_for

        board = bars_for(Day(), self._live(45 * 60_000))
        self.assertEqual(board.tasks, ())
        self.assertFalse(board.any_tasks)
        self.assertEqual(board.day.state, BAR_UNKNOWN)
        self.assertIn("No tasks set", board.note)

    def test_negative_time_cannot_draw_a_bar(self):
        from focus.core.display import bars_for

        board = bars_for(self.day, self._live(-5000))
        self.assertEqual(board.day.fraction, 0.0)

    def test_every_bar_fraction_stays_in_range(self):
        from focus.core.display import bars_for

        for worked in (0, 1, 60_000, 360 * 60_000, 10_000 * 60_000):
            for claimed in (0, 60_000, 500 * 60_000):
                board = bars_for(self.day, self._live(worked, (("prep", claimed),)))
                rows = [board.day] + list(board.tasks)
                for row in rows:
                    self.assertGreaterEqual(row.fraction, 0.0)
                    self.assertLessEqual(row.fraction, 1.0)


class TheDeskRow(unittest.TestCase):
    """
    How much of a session's focus time you were really here for, as a bar
    rather than a sentence. It is the same shape of fact as the others: a
    part, a whole, and a bar between them.
    """

    def _live(self, worked, watched, elapsed):
        from focus.core.activity import Live, Studied

        return Live(tracking=True, working=True,
                    studied=Studied(worked, watched, elapsed),
                    worked_today_ms=worked)

    def test_it_reports_worked_against_focus_time_so_far(self):
        from focus.core.display import desk_row

        row = desk_row(self._live(5 * MINUTE_MS, 10 * MINUTE_MS, 10 * MINUTE_MS))
        self.assertEqual(row.detail, "5:00 / 10:00")
        self.assertEqual(row.done_percent, "50.00%")
        self.assertEqual(row.left_percent, "50.00%")

    def test_there_is_none_before_any_focus_time(self):
        """
        "0 of 0, 0%" is a fact about the session having just started, not
        about you, so there is no row at all rather than an accusing zero.
        """
        from focus.core.display import desk_row

        self.assertIsNone(desk_row(self._live(0, 0, 0)))

    def test_there_is_none_without_tracking(self):
        from focus.core.activity import Live
        from focus.core.display import desk_row

        self.assertIsNone(desk_row(Live(False, False, None, 0)))

    def test_unwatched_time_is_called_out(self):
        from focus.core.display import desk_row

        row = desk_row(self._live(5 * MINUTE_MS, 6 * MINUTE_MS, 20 * MINUTE_MS))
        self.assertEqual(row.remaining, "14:00 not watched")

    def test_a_few_seconds_unwatched_is_not_worth_saying(self):
        """
        Below a minute that is the sampling interval, not you having left.
        """
        from focus.core.display import desk_row

        row = desk_row(self._live(5 * MINUTE_MS, 10 * MINUTE_MS - 2000, 10 * MINUTE_MS))
        self.assertEqual(row.remaining, "")

    def test_the_board_carries_it(self):
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("a"),), daily_minutes=360)
        board = bars_for(day, self._live(5 * MINUTE_MS, 10 * MINUTE_MS, 10 * MINUTE_MS))
        self.assertIsNotNone(board.desk)
        self.assertEqual(board.desk.label, "At the desk")

    def test_an_empty_day_still_carries_it(self):
        from focus.core.display import bars_for
        from focus.core.tasks import Day

        board = bars_for(Day(), self._live(5 * MINUTE_MS, 10 * MINUTE_MS, 10 * MINUTE_MS))
        self.assertIsNotNone(board.desk)


class WhenTheSessionEnds(unittest.TestCase):
    """A duration says how long; a time says when, without arithmetic."""

    def _state(self, elapsed_ms=0):
        session = Session(FocusSettings(focus_minutes=25, focus_blocks_per_set=4), START)
        return overlay_state(session, elapsed_ms, START.wall_ms + elapsed_ms,)

    def test_it_is_the_remaining_time_as_a_clock(self):
        from focus.core.format import format_time_of_day

        state = self._state()
        expected = format_time_of_day(START.wall_ms + state.session_remaining_ms)
        self.assertEqual(state.finish_at, expected)

    def test_it_moves_only_as_the_plan_slips(self):
        """
        Ten minutes later, ten minutes less remaining, so the same finishing
        time. The clock on the wall does not care how long you have been
        watching it.
        """
        self.assertEqual(self._state(0).finish_at, self._state(10 * MINUTE_MS).finish_at)

    def test_the_detail_line_carries_it_as_the_earliest(self):
        # "ends 19:42" was a promise the clock can no longer keep: it only
        # moves while something can see you working, so the time shown is
        # the soonest it could be and has to say so.
        detail = self._state().detail
        self.assertIn("earliest", detail)
        self.assertNotIn("ends", detail)

    def test_there_is_none_without_a_session(self):
        self.assertEqual(overlay_state(None, 0, 1).finish_at, "")


class WhatIsBeingHeld(unittest.TestCase):
    def test_it_names_them_during_focus(self):
        session = Session(FocusSettings(focus_minutes=25), START)
        state = overlay_state(session, 0, START.wall_ms,
                              blocking=("discord", "slack"))
        self.assertEqual(state.holding, "discord, slack")

    def test_nothing_is_held_during_a_break(self):
        session = Session(FocusSettings(focus_minutes=25, focus_blocks_per_set=4), START)
        during_break = 26 * MINUTE_MS
        state = overlay_state(session, during_break, START.wall_ms + during_break, blocking=("discord",))
        self.assertEqual(state.holding, "nothing")

    def test_an_empty_list_says_nothing_rather_than_being_blank(self):
        session = Session(FocusSettings(focus_minutes=25), START)
        state = overlay_state(session, 0, START.wall_ms)
        self.assertEqual(state.holding, "nothing")


class TheBarWordingBothDevicesShare(unittest.TestCase):
    """
    The contract with the phone's barsFor.

    The wording is meant to be identical on both devices: a figure that reads
    one way on the laptop and another on the phone is two facts, not one.
    Same arrangement as allocations.json, for the same reason.

    Only the comparable part is in the fixture. The phone has no tracking of
    its own, so the desk row has no counterpart there, and the note under the
    bars is deliberately worded differently because the two devices word the
    way out differently.
    """

    @staticmethod
    def _fixture():
        import json
        import pathlib

        path = (pathlib.Path(__file__).resolve().parent.parent.parent
                / "android" / "app" / "src" / "test" / "resources" / "bars.json")
        return json.loads(path.read_text())

    def _live(self, case):
        from focus.core.activity import Live

        return Live(
            tracking=True, working=True, studied=None,
            worked_today_ms=case["worked_ms"],
            today_by_task=tuple(sorted(case["by_task"].items())),
            chosen=case["chosen"],
        )

    def _row(self, bar):
        return {
            "label": bar.label,
            "detail": bar.detail,
            "remaining": bar.remaining,
            "done_percent": bar.done_percent,
            "left_percent": bar.left_percent,
            "measured": bar.measured,
            "state": bar.state,
            "shows_percent": bar.shows_percent,
        }

    def test_every_case_matches_what_this_file_says(self):
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        data = self._fixture()
        self.assertGreater(len(data["cases"]), 8)
        for case in data["cases"]:
            # Each entry is a name and, when it asked for one, a figure. The
            # asks are what make a task starve, so the fixture carries them.
            day = Day(
                tasks=tuple(
                    Task(entry["name"], minutes=entry["minutes"])
                    for entry in case["tasks"]
                ),
                daily_minutes=case["daily_minutes"],
            )
            board = bars_for(day, self._live(case))
            self.assertEqual(
                self._row(board.day), case["day"],
                f"the day row for {case['tasks']} disagrees with bars.json. "
                "Regenerate it with tools/write_bars.py and update the Kotlin.",
            )
            self.assertEqual(
                [self._row(b) for b in board.tasks], case["rows"],
                f"the task rows for {case['tasks']} disagree with bars.json.",
            )

    def test_it_covers_the_states_worth_wording(self):
        """
        A fixture of nothing but half finished bars would pin one sentence
        and leave "done" and "?" free to drift.
        """
        data = self._fixture()
        details = [r["detail"] for c in data["cases"] for r in c["rows"]]
        self.assertTrue(any(d == "done" for d in details), "no finished task")
        self.assertTrue(any(d.startswith("? /") for d in details), "no unknown task")
        self.assertTrue(
            any(d[:1].isdigit() and " / " in d for d in details), "no part way task"
        )
        self.assertTrue(
            any(d == "no time in the day" for d in details), "no crowded out task"
        )
        states = [r["state"] for c in data["cases"] for r in c["rows"]]
        for wanted in ("current", "done", "next", "open", "unknown", "starved"):
            self.assertIn(wanted, states, f"no {wanted} bar in the fixture")


class ThePlanAsBlocks(unittest.TestCase):
    """
    segments_for: the plan drawn as boxes rather than as one creeping bar.

    A single bar across a two hour session says almost nothing. Four blocks
    with breaks between them is what the plan is, and the count underneath is
    the only line in this app whose job is to feel good.
    """

    def _session(self, focus=25, blocks=4, sets=1):
        return Session(
            FocusSettings(focus_minutes=focus, focus_blocks_per_set=blocks, sets=sets),
            START,
        )

    def _board(self, elapsed_ms, **kwargs):
        from focus.core.display import segments_for

        session = self._session(**kwargs)
        return segments_for(session, elapsed_ms)

    def test_with_no_session_there_are_no_blocks(self):
        from focus.core.display import segments_for

        board = segments_for(None, 0)
        self.assertFalse(board.any)
        self.assertEqual(board.caption, "")

    def test_one_box_per_phase_breaks_included(self):
        # Four focus blocks and the three short breaks between them.
        board = self._board(0)
        self.assertEqual(len(board.segments), 7)
        self.assertEqual([s.is_focus for s in board.segments],
                         [True, False, True, False, True, False, True])

    def test_at_the_start_nothing_is_done_and_the_first_is_current(self):
        from focus.core.display import SEGMENT_CURRENT, SEGMENT_TODO

        board = self._board(0)
        self.assertEqual(board.segments[0].state, SEGMENT_CURRENT)
        self.assertEqual(board.segments[0].fraction, 0.0)
        self.assertTrue(all(s.state == SEGMENT_TODO for s in board.segments[1:]))
        self.assertEqual(board.blocks_done, 0)
        self.assertEqual(board.block_now, 1)

    def test_a_finished_block_is_done_and_counted(self):
        from focus.core.display import SEGMENT_DONE

        # 25 min focus, then 5 min break: half way through the break.
        board = self._board((25 + 2) * MINUTE_MS)
        self.assertEqual(board.segments[0].state, SEGMENT_DONE)
        self.assertEqual(board.segments[0].fraction, 1.0)
        self.assertEqual(board.blocks_done, 1)
        # Zero during a break, because no block is running.
        self.assertEqual(board.block_now, 0)

    def test_breaks_are_not_counted_as_blocks_done(self):
        # Nobody is proud of having had a break, and a figure that went up
        # for resting would cheapen the one that goes up for working.
        board = self._board((25 + 5 + 1) * MINUTE_MS)
        self.assertEqual(board.blocks_done, 1)
        self.assertEqual(board.blocks_total, 4)

    def test_the_current_block_carries_how_far_through_it_is(self):
        board = self._board(int(12.5 * MINUTE_MS))
        self.assertAlmostEqual(board.segments[0].fraction, 0.5, places=3)

    def test_a_finished_session_reports_every_block_done(self):
        # The work happened; the daemon simply has not cleared the file.
        board = self._board(10 * 60 * MINUTE_MS)
        self.assertEqual(board.blocks_done, board.blocks_total)
        self.assertEqual(board.caption, "All 4 blocks done")

    def test_the_caption_says_which_block_and_how_many_are_banked(self):
        self.assertEqual(self._board(0).caption, "Block 1 of 4 · 0 done")
        self.assertEqual(
            self._board((25 + 5 + 1) * MINUTE_MS).caption,
            "Block 2 of 4 · 1 done",
        )

    def test_on_a_break_the_caption_says_so(self):
        self.assertEqual(
            self._board((25 + 2) * MINUTE_MS).caption,
            "1 of 4 done · on a break",
        )

    def test_the_widths_are_the_real_durations(self):
        # The window draws boxes in proportion to these, so a five minute
        # break has to arrive as five minutes rather than as "a break".
        board = self._board(0)
        self.assertEqual(board.segments[0].duration_ms, 25 * MINUTE_MS)
        self.assertEqual(board.segments[1].duration_ms, 5 * MINUTE_MS)

    def test_the_indices_match_the_plan(self):
        board = self._board(0)
        self.assertEqual([s.index for s in board.segments], list(range(7)))

    def test_a_single_block_plan_has_one_box_and_no_breaks(self):
        board = self._board(0, blocks=1)
        self.assertEqual(len(board.segments), 1)
        self.assertEqual(board.blocks_total, 1)
        self.assertEqual(board.caption, "Block 1 of 1 · 0 done")


class HowWideEachBlockIsDrawn(unittest.TestCase):
    """
    The one piece of the strip with no clock in it.

    It was inside the GTK draw handler, where the only way to check it was to
    look at the window, and the phone was about to get a second copy of the
    same judgement written by hand. Now it is a function over values, so both
    screens draw one plan the same way and a test can say what "the same"
    means.
    """

    def widths(self, minutes, usable, minimum=5.0):
        from focus.core.display import segment_widths

        return segment_widths([m * MINUTE_MS for m in minutes], usable, minimum)

    def test_one_block_takes_the_whole_row(self):
        self.assertEqual(self.widths([25], 250.0), (250.0,))

    def test_equal_blocks_get_equal_widths(self):
        self.assertEqual(self.widths([25, 25], 250.0), (125.0, 125.0))

    def test_a_block_twice_as_long_is_twice_as_wide(self):
        short, long = self.widths([10, 20], 300.0)
        self.assertAlmostEqual(long, short * 2)

    def test_the_widths_fill_the_row_exactly(self):
        widths = self.widths([25, 5, 25, 5, 25, 5, 25], 250.0)
        self.assertAlmostEqual(sum(widths), 250.0)

    def test_nothing_to_draw_is_no_widths(self):
        from focus.core.display import segment_widths

        self.assertEqual(segment_widths([], 250.0), ())

    def test_a_short_break_is_still_a_visible_box(self):
        # Five minutes beside fifty is a eleventh of the row, which in a strip
        # this narrow is a line rather than a box. Its honest share is 3.6 and
        # the minimum is the whole reason this is not one division.
        widths = self.widths([5, 50], 40.0)
        self.assertAlmostEqual(widths[0], 5.0)

    def test_the_minimum_is_paid_for_by_the_widest(self):
        # Not by scaling everything down, which would undo the minimum that
        # was just applied. The small box keeps its floor and the big one
        # gives up the difference, so the row still ends where it should.
        widths = self.widths([5, 50], 40.0)
        self.assertAlmostEqual(widths[0], 5.0)
        self.assertAlmostEqual(widths[1], 35.0)
        self.assertAlmostEqual(sum(widths), 40.0)

    def test_a_block_wide_enough_already_is_left_alone(self):
        # The floor is a floor, not a target: at a sane width the five minute
        # break is simply drawn to scale.
        widths = self.widths([5, 50], 220.0)
        self.assertAlmostEqual(widths[0], 20.0)
        self.assertAlmostEqual(widths[1], 200.0)

    def test_a_row_too_narrow_for_its_minimums_overflows_rather_than_vanishing(self):
        # Twelve boxes at five pixels need sixty and there are thirty. A
        # clipped row still reads as a count; an empty one does not.
        widths = self.widths([5] * 12, 30.0)
        self.assertEqual(widths, (5.0,) * 12)

    def test_no_room_at_all_still_returns_one_width_per_block(self):
        widths = self.widths([25, 5, 25], 0.0)
        self.assertEqual(len(widths), 3)
        self.assertTrue(all(w >= 5.0 for w in widths))

    def test_a_zero_duration_is_treated_as_the_smallest_real_one(self):
        from focus.core.display import segment_widths

        # Phase refuses a zero length, so this cannot arrive through a plan.
        # It takes a plain sequence, so it does not get to assume that.
        widths = segment_widths([0, 60_000], 200.0)
        self.assertEqual(len(widths), 2)
        self.assertLess(widths[0], widths[1])


class TheBlockStripBothDevicesShare(unittest.TestCase):
    """
    The contract with the phone's segmentsFor and segmentWidths.

    Same arrangement as allocations.json and bars.json, for the same reason:
    neither side can call the other, so both are checked against one file
    generated from this one. A change on either side turns one of these red.
    """

    @staticmethod
    def _fixture():
        import json
        import pathlib

        path = (pathlib.Path(__file__).resolve().parent.parent.parent
                / "android" / "app" / "src" / "test" / "resources" / "segments.json")
        return json.loads(path.read_text())

    def test_the_fixture_is_there_at_all(self):
        data = self._fixture()
        self.assertTrue(data["blocks"], "no block cases; run tools/write_segments.py")
        self.assertTrue(data["widths"], "no width cases; run tools/write_segments.py")

    def test_every_block_case_matches_what_this_file_says(self):
        from focus.core.display import segments_for

        for case in self._fixture()["blocks"]:
            with self.subTest(settings=case["settings"], elapsed=case["elapsed_ms"]):
                settings = FocusSettings(**case["settings"])
                session = Session(settings=settings, start=SessionStart(0, 0))
                board = segments_for(session, case["elapsed_ms"])
                self.assertEqual(board.caption, case["caption"])
                self.assertEqual(board.blocks_done, case["blocks_done"])
                self.assertEqual(board.blocks_total, case["blocks_total"])
                self.assertEqual(board.block_now, case["block_now"])
                self.assertEqual(len(board.segments), len(case["segments"]))
                for segment, want in zip(board.segments, case["segments"]):
                    self.assertEqual(segment.index, want["index"])
                    self.assertEqual(segment.is_focus, want["focus"])
                    self.assertEqual(segment.state, want["state"])
                    self.assertEqual(segment.duration_ms, want["duration_ms"])
                    self.assertAlmostEqual(segment.fraction, want["fraction"], places=12)

    def test_every_width_case_matches_what_this_file_says(self):
        from focus.core.display import segment_widths

        for case in self._fixture()["widths"]:
            with self.subTest(durations=case["durations_ms"], usable=case["usable"]):
                widths = segment_widths(case["durations_ms"], case["usable"])
                self.assertEqual(len(widths), len(case["widths"]))
                for got, want in zip(widths, case["widths"]):
                    self.assertAlmostEqual(got, want, places=9)


class ATaskCrowdedOutOfTheDay(unittest.TestCase):
    """
    What a bar says when its task was allotted nothing.

    It used to say "0s / 0s", 0.00% done, 100.00% left and "0s left", which
    reads as a task you have not started. The truth is the opposite: there was
    never anything to start, because the tasks above it took the whole day.
    The same four figures were being used for two opposite facts.
    """

    def _day(self, *, total=480):
        from focus.core.tasks import Day, Task

        # big asks for four hours and mid for nearly seven, so mid is cut to
        # what is left and everything below it gets nothing at all.
        return Day(
            tasks=(
                Task("big", minutes=240),
                Task("mid", minutes=400),
                Task("rest"),
                Task("last", minutes=45),
            ),
            daily_minutes=total,
        )

    def _live(self, worked_today_ms=0, by_task=(), chosen=""):
        from focus.core.activity import Live

        return Live(
            tracking=True, working=True, studied=None,
            worked_today_ms=worked_today_ms, today_by_task=tuple(sorted(by_task)),
            chosen=chosen,
        )

    def _rows(self, **kwargs):
        from focus.core.display import bars_for

        return {row.label: row for row in bars_for(self._day(), self._live(**kwargs)).tasks}

    def test_it_says_there_was_no_time_rather_than_none_left(self):
        from focus.core.display import BAR_STARVED

        row = self._rows()["rest"]
        self.assertEqual(BAR_STARVED, row.state)
        self.assertEqual("no time in the day", row.detail)
        self.assertEqual("", row.remaining)

    def test_it_has_no_percentage_at_all(self):
        # Not "?", which would mean a figure exists and nothing reported it.
        # Nothing divided by nothing is not a percentage.
        row = self._rows()["rest"]
        self.assertFalse(row.shows_percent)
        self.assertEqual(0.0, row.fraction)

    def test_a_measured_task_still_shows_its_percentage(self):
        self.assertTrue(self._rows()["big"].shows_percent)

    def test_every_task_below_the_line_is_starved_not_just_the_first(self):
        from focus.core.display import BAR_STARVED

        rows = self._rows()
        self.assertEqual(BAR_STARVED, rows["rest"].state)
        self.assertEqual(BAR_STARVED, rows["last"].state)

    def test_time_worked_on_it_anyway_is_not_thrown_away(self):
        from focus.core.display import BAR_STARVED

        row = self._rows(worked_today_ms=40 * MINUTE_MS,
                         by_task=(("rest", 40 * MINUTE_MS),))["rest"]
        self.assertEqual(BAR_STARVED, row.state)
        self.assertIn("40:00", row.detail)
        self.assertIn("not in the day", row.detail)

    def test_being_the_task_you_are_on_does_not_hide_it(self):
        # The blue "this is where the next second is going" beside "0s / 0s"
        # was the exact nonsense this exists to stop. If the task you are on
        # has no time in the day, that is the thing worth seeing.
        from focus.core.display import BAR_STARVED

        self.assertEqual(BAR_STARVED, self._rows(chosen="rest")["rest"].state)

    def test_a_day_nobody_crowded_has_no_starved_rows(self):
        from focus.core.display import BAR_STARVED, bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("a"), Task("b")), daily_minutes=360)
        board = bars_for(day, self._live())
        self.assertNotIn(BAR_STARVED, [row.state for row in board.tasks])
