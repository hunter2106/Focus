"""
Reading the effort clock, for the processes that do not own it.

Two answers come out of one reading here, and they are deliberately not the
same answer. What is banked is what the daemon has agreed to and is what
anything deciding must use. What is drawn is that figure plus the seconds
since the last report, and it exists because the window reports every five
seconds: drawn from the banked figure alone, the countdown started five
seconds after the session did and went on falling for five seconds after
the dot beside it had gone hollow.
"""

import tempfile
import unittest
from pathlib import Path

from focus.core.effort import EffectiveClock
from focus.core.plan import FocusSettings, Session, SessionStart
from focus.effortread import drawn_from, effort_from, effort_now
from focus.store import EffectiveStore

SECOND = 1_000
MINUTE = 60_000

START_WALL = 1_700_000_000_000
START_BOOT = 900_000


def a_session() -> Session:
    return Session(
        FocusSettings(focus_minutes=25, short_break_minutes=5, focus_blocks_per_set=4, sets=1),
        SessionStart(wall_ms=START_WALL, boot_ms=START_BOOT),
    )


def a_clock(effective_ms: int, stamped_boot_ms: int) -> EffectiveClock:
    return EffectiveClock(
        session_start_wall_ms=START_WALL,
        effective_ms=effective_ms,
        credited_total_ms=effective_ms,
        updated_wall_ms=START_WALL + stamped_boot_ms - START_BOOT,
        updated_boot_ms=stamped_boot_ms,
        boot_id="abc",
    )


class WithNoSessionThereIsNothingToSay(unittest.TestCase):
    def test_the_banked_figure_is_empty(self):
        self.assertEqual(0, effort_from(None, None, START_WALL, START_BOOT).effective_ms)

    def test_and_the_drawn_one_is_zero(self):
        self.assertEqual(0, drawn_from(None, None, START_WALL, START_BOOT, "abc", MINUTE))


class WithNoClockItIsTheOldWallBehaviour(unittest.TestCase):
    """
    A checkout with no daemon installed, which is how this is developed.
    There is nothing to predict: wall elapsed is already live to the
    millisecond, so both answers are the same and the timer counts down the
    way it did before an effort clock existed.
    """

    def test_the_banked_figure_is_wall_elapsed(self):
        effort = effort_from(None, a_session(), START_WALL + MINUTE, START_BOOT + MINUTE)
        self.assertEqual(MINUTE, effort.effective_ms)

    def test_and_the_drawn_one_is_the_same_figure(self):
        drawn = drawn_from(
            None, a_session(), START_WALL + MINUTE, START_BOOT + MINUTE, "abc",
            worked_ms=MINUTE,
        )
        self.assertEqual(MINUTE, drawn)


class WithAClockTheDrawnFigureRunsAhead(unittest.TestCase):
    def test_the_banked_figure_is_what_the_file_says(self):
        clock = a_clock(10 * MINUTE, START_BOOT + 12 * MINUTE)
        effort = effort_from(clock, a_session(), START_WALL, START_BOOT + 12 * MINUTE)
        self.assertEqual(10 * MINUTE, effort.effective_ms)

    def test_the_drawn_one_adds_what_has_not_been_paid_for(self):
        clock = a_clock(10 * MINUTE, START_BOOT + 12 * MINUTE)
        drawn = drawn_from(
            clock,
            a_session(),
            START_WALL,
            START_BOOT + 12 * MINUTE + 4 * SECOND,
            "abc",
            worked_ms=10 * MINUTE + 6 * SECOND,
        )
        self.assertEqual(10 * MINUTE + 6 * SECOND, drawn)

    def test_and_adds_nothing_when_everything_has_been(self):
        clock = a_clock(10 * MINUTE, START_BOOT + 12 * MINUTE)
        drawn = drawn_from(
            clock,
            a_session(),
            START_WALL,
            START_BOOT + 12 * MINUTE + 4 * SECOND,
            "abc",
            worked_ms=10 * MINUTE,
        )
        self.assertEqual(10 * MINUTE, drawn)


class TheClockIsReadFromTheStore(unittest.TestCase):
    def test_effort_now_finds_the_clock_for_this_session(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = EffectiveStore(Path(directory.name) / "effective.json")
        store.save(a_clock(7 * MINUTE, START_BOOT))
        effort = effort_now(a_session(), START_WALL, START_BOOT, store)
        self.assertEqual(7 * MINUTE, effort.effective_ms)
