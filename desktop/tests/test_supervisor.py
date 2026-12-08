"""
Tests for what the daemon should be doing at a given instant.

The loop that uses this keeps no state, so these cases are the whole of its
behaviour. The ones worth reading twice are the boundaries, where being a
second late in one direction leaves a blocked app running and in the other
leaves it frozen into the break.
"""

import inspect
import unittest

from focus.core.plan import MINUTE_MS, FocusSettings, PhaseKind, Session, SessionStart
from focus.core.supervisor import MIN_SLEEP_MS, POLL_MS, Enforcement, tick

START = SessionStart(wall_ms=1_700_000_000_000, boot_ms=500_000)


def at(effective_ms: int, settings: FocusSettings | None = None):
    """
    The decision after this much effort has been banked.

    Effort, not time since the start. For most of these cases the two read
    the same, because a plan does not care where its input came from, which
    is the whole reason switching the input was safe.
    """
    session = Session(settings or FocusSettings(), START)
    return tick(session, effective_ms)


class NoSession(unittest.TestCase):
    def test_nothing_is_held_when_no_session_is_running(self):
        result = tick(None, 1)
        self.assertIs(result.enforcement, Enforcement.RELEASE)
        self.assertIsNone(result.phase)
        self.assertFalse(result.should_hold)

    def test_no_session_is_not_the_same_as_a_finished_one(self):
        # The daemon releases and then clears a finished session, and does
        # nothing at all when there was never one. Folding the two together is
        # the mistake that cost the phone two attempts.
        self.assertFalse(tick(None, 1).session_over)

    def test_it_still_waits_a_full_poll_interval(self):
        self.assertEqual(tick(None, 1).sleep_ms, POLL_MS)


class DuringFocus(unittest.TestCase):
    def test_apps_are_held_from_the_first_instant(self):
        result = at(0)
        self.assertIs(result.enforcement, Enforcement.HOLD)
        self.assertIs(result.phase, PhaseKind.FOCUS)
        self.assertTrue(result.should_hold)
        self.assertEqual(result.remaining_ms, 25 * MINUTE_MS)

    def test_the_reason_names_the_phase(self):
        self.assertEqual(at(0).reason, "focus phase 1 of 7")

    def test_it_polls_while_there_is_plenty_of_time_left(self):
        # So an app launched mid phase is caught, rather than running free
        # until the next boundary.
        self.assertEqual(at(60_000).sleep_ms, POLL_MS)

    def test_it_cannot_sleep_to_the_boundary_and_must_not_try(self):
        # remaining_ms is effort remaining now, and when that effort will be
        # done is not known: it depends on work not yet started. Sleeping it
        # off would be sleeping through the phase. So focus keeps the poll it
        # already had, which it needs anyway for apps launched mid phase.
        result = at(25 * MINUTE_MS - 400)
        self.assertEqual(result.remaining_ms, 400)
        self.assertEqual(result.sleep_ms, POLL_MS)
        self.assertIs(result.enforcement, Enforcement.HOLD)

    def test_the_last_millisecond_of_effort_does_not_become_a_spin(self):
        result = at(25 * MINUTE_MS - 1)
        self.assertEqual(result.remaining_ms, 1)
        self.assertEqual(result.sleep_ms, POLL_MS)

    def test_a_stalled_phase_costs_one_wakeup_a_second_and_no_more(self):
        # The clock standing still is the ordinary case now, not an error,
        # and it must not turn into a busy loop.
        self.assertEqual(at(MINUTE_MS).sleep_ms, POLL_MS)


class DuringABreak(unittest.TestCase):
    def test_apps_are_released_the_moment_the_break_starts(self):
        result = at(25 * MINUTE_MS)
        self.assertIs(result.enforcement, Enforcement.RELEASE)
        self.assertIs(result.phase, PhaseKind.SHORT_BREAK)
        self.assertEqual(result.remaining_ms, 5 * MINUTE_MS)
        self.assertFalse(result.session_over)

    def test_the_long_break_between_sets_also_releases(self):
        settings = FocusSettings(sets=2)
        # Phase index 7 is the long break: four focus blocks and three short
        # breaks come first.
        result = at(115 * MINUTE_MS, settings)
        self.assertIs(result.phase, PhaseKind.LONG_BREAK)
        self.assertIs(result.enforcement, Enforcement.RELEASE)

    def test_focus_resumes_at_the_end_of_the_break(self):
        self.assertIs(at(30 * MINUTE_MS).enforcement, Enforcement.HOLD)

    def test_it_wakes_at_the_end_of_the_break_rather_than_after_it(self):
        # Being late here means apps stay frozen into the break, which is the
        # more annoying direction to be wrong in. A break still can sleep to
        # its boundary, because a break runs on the ordinary clock and that
        # boundary is a time rather than an amount of work.
        self.assertEqual(at(30 * MINUTE_MS - 250).sleep_ms, 250)

    def test_and_the_last_millisecond_of_a_break_still_does_not_spin(self):
        self.assertEqual(at(30 * MINUTE_MS - 1).sleep_ms, MIN_SLEEP_MS)


class WhenThePlanEnds(unittest.TestCase):
    def test_the_session_is_over_and_everything_is_released(self):
        total = FocusSettings().build_plan().total_ms
        result = at(total)
        self.assertIs(result.enforcement, Enforcement.RELEASE)
        self.assertTrue(result.session_over)
        self.assertIsNone(result.phase)
        self.assertEqual(result.reason, "the plan has finished")

    def test_it_stays_over_however_long_afterwards(self):
        total = FocusSettings().build_plan().total_ms
        self.assertTrue(at(total + 10 * 60 * 60 * 1000).session_over)


class ClockTampering(unittest.TestCase):
    """
    There is nothing here to tamper with any more, and that is the test.

    tick() used to read two clocks and was careful about both. It now takes
    one number and reads nothing, so winding a clock cannot reach it: a wound
    clock would have to get past the accumulation first, which is where those
    cases moved to. See TheSpanTheClockMeasuresForItself and
    TheClockOnlyEverGoesForward in test_effort.py, which cover the backwards
    wall clock, the backwards boot clock, the reboot and the suspend.
    """

    def test_the_decision_takes_no_clock_at_all(self):
        # A structural test rather than a behavioural one, because the
        # guarantee is an absence. If a clock ever comes back into this
        # signature, the thing above stops being true quietly.
        parameters = set(inspect.signature(tick).parameters)
        self.assertEqual({"session", "effective_ms", "poll_ms"}, parameters)

    def test_the_same_effort_always_gives_the_same_answer(self):
        # Which is what makes the daemon, the window and the phone agree
        # without talking: they are all pure functions of this one number.
        session = Session(FocusSettings(), START)
        self.assertEqual(tick(session, 60_000), tick(session, 60_000))

    def test_effort_that_went_backwards_reads_as_the_start_of_the_session(self):
        # Cannot happen, because the clock only ever goes forward, but this
        # function is not the place that guarantees it.
        result = tick(Session(FocusSettings(), START), -10_000)
        self.assertIs(result.enforcement, Enforcement.HOLD)
        self.assertEqual(result.remaining_ms, 25 * MINUTE_MS)


class EveryPhaseOfAWholeSession(unittest.TestCase):
    def test_holding_matches_the_focus_phases_and_nothing_else(self):
        # Walked rather than spot checked, so an off by one in the phase
        # arithmetic cannot hide between the cases above.
        settings = FocusSettings(focus_minutes=5, short_break_minutes=1, focus_blocks_per_set=3)
        plan = settings.build_plan()
        expected = [p.kind.is_focus for p in plan.phases]
        seen = []
        elapsed = 0
        for phase in plan.phases:
            mid = elapsed + phase.duration_ms // 2
            seen.append(at(mid, settings).should_hold)
            elapsed += phase.duration_ms
        self.assertEqual(seen, expected)
        self.assertTrue(at(plan.total_ms, settings).session_over)


if __name__ == "__main__":
    unittest.main()
