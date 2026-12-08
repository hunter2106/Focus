"""
Tests for the clock that only runs while you are working.

Two of these matter more than the rest, because they are the whole reason the
daemon is allowed to believe a figure measured by a process the user owns:

  * effective_ms never goes down, whatever arrives and in whatever order.
  * effective_ms never advances by more than the span the daemon timed on its
    own monotonic clock.

Together those mean a forged claim is no better than telling the truth about
having been present the whole time, which is exactly the behaviour that came
before this file existed. Everything else here is arithmetic.
"""

import unittest

from focus.core.effort import (
    CLAIM_BANK_MS,
    CLAIM_STALE_MS,
    Claim,
    EffectiveClock,
    advance,
    combine,
    creditable,
    decode,
    encode,
    started,
)
from focus.core.plan import FocusSettings

SECOND = 1_000
MINUTE = 60_000
HOUR = 60 * MINUTE

#: Twenty-five on, five off, four times. The default, so the numbers in these
#: tests are the numbers a real session has.
PLAN = FocusSettings(
    focus_minutes=25,
    short_break_minutes=5,
    focus_blocks_per_set=4,
    sets=1,
).build_plan()

FOCUS_MS = 25 * MINUTE
BREAK_MS = 5 * MINUTE


class WorkingMovesTheClock(unittest.TestCase):
    def test_a_span_you_worked_all_of_moves_it_by_all_of_it(self):
        self.assertEqual((10 * MINUTE, 10 * MINUTE), advance(0, PLAN, 10 * MINUTE, 10 * MINUTE))

    def test_a_span_you_worked_part_of_moves_it_by_that_part(self):
        effective, _ = advance(0, PLAN, 10 * MINUTE, 4 * MINUTE)
        self.assertEqual(4 * MINUTE, effective)

    def test_a_span_you_sat_through_does_not_move_it_at_all(self):
        effective, _ = advance(0, PLAN, 10 * MINUTE, 0)
        self.assertEqual(0, effective)

    def test_and_that_is_the_stall_rather_than_an_error(self):
        # The phase stays where it is and the session stays unfinished. This
        # is the feature, not a failure to credit something.
        effective, _ = advance(20 * MINUTE, PLAN, HOUR, 0)
        self.assertEqual(20 * MINUTE, effective)

    def test_a_zero_span_changes_nothing(self):
        self.assertEqual((7 * MINUTE, 0), advance(7 * MINUTE, PLAN, 0, 0))

    def test_a_backwards_span_changes_nothing(self):
        self.assertEqual((7 * MINUTE, 0), advance(7 * MINUTE, PLAN, -5000, 5000))

    def test_more_activity_than_span_is_clamped_to_the_span(self):
        # A reporter claiming it saw ten minutes of work inside a one minute
        # window is clamped here as well as by creditable, because this
        # function is reachable from the overlay's own smoothing too.
        effective, _ = advance(0, PLAN, MINUTE, 10 * MINUTE)
        self.assertEqual(MINUTE, effective)


class BreaksRunOnTheOrdinaryClock(unittest.TestCase):
    """
    A break is rest, and rest is measured in time passing. Sitting still
    through a break is what a break is for.
    """

    def test_a_break_advances_whether_or_not_you_touched_anything(self):
        effective, _ = advance(FOCUS_MS, PLAN, 3 * MINUTE, 0)
        self.assertEqual(FOCUS_MS + 3 * MINUTE, effective)

    def test_a_break_is_not_counted_as_focus_wall_time(self):
        _, focus_wall = advance(FOCUS_MS, PLAN, 3 * MINUTE, 0)
        self.assertEqual(0, focus_wall)

    def test_typing_through_a_break_does_not_bank_it_for_the_next_block(self):
        # Ten minutes of solid typing starting at the break boundary. Five go
        # on the break, which needed none of them, and only the other five
        # reach the block after it. Banking the lot would start every block a
        # fifth finished.
        effective, _ = advance(FOCUS_MS, PLAN, 10 * MINUTE, 10 * MINUTE)
        self.assertEqual(FOCUS_MS + BREAK_MS + 5 * MINUTE, effective)

    def test_a_span_crossing_out_of_focus_spends_its_activity_in_order(self):
        # One minute of focus left, ten minutes of span, all of it active.
        # One minute finishes the block, five run the break, four start the
        # next block.
        effective, focus_wall = advance(
            FOCUS_MS - MINUTE, PLAN, 10 * MINUTE, 10 * MINUTE
        )
        self.assertEqual(FOCUS_MS + BREAK_MS + 4 * MINUTE, effective)
        self.assertEqual(5 * MINUTE, focus_wall)

    def test_a_span_can_cross_several_boundaries_at_once(self):
        # An hour of solid work from a standing start: block, break, block,
        # and five minutes into the second break.
        effective, _ = advance(0, PLAN, HOUR, HOUR)
        self.assertEqual(HOUR, effective)


class WallTimeSpentInAFocusBlock(unittest.TestCase):
    """
    The denominator for "twenty-five minutes of work took forty-eight minutes
    of clock". It cannot be derived from the plan and the clock, because the
    clock advances by exactly what was credited and the share would read one
    hundred per cent for every session ever.
    """

    def test_it_counts_the_idle_part_of_a_focus_block(self):
        _, focus_wall = advance(0, PLAN, 10 * MINUTE, 4 * MINUTE)
        self.assertEqual(10 * MINUTE, focus_wall)

    def test_a_block_sat_through_entirely_still_counts_as_wall_time(self):
        _, focus_wall = advance(0, PLAN, 10 * MINUTE, 0)
        self.assertEqual(10 * MINUTE, focus_wall)

    def test_it_is_not_the_same_number_as_the_effort(self):
        effective, focus_wall = advance(0, PLAN, 20 * MINUTE, 5 * MINUTE)
        self.assertEqual(5 * MINUTE, effective)
        self.assertEqual(20 * MINUTE, focus_wall)

    def test_time_after_the_plan_has_finished_counts_as_neither(self):
        over = PLAN.total_ms + MINUTE
        effective, focus_wall = advance(over, PLAN, 10 * MINUTE, 10 * MINUTE)
        self.assertEqual(over, effective)
        self.assertEqual(0, focus_wall)


class WhatAClaimMayBuy(unittest.TestCase):
    """
    The floor. A reporter runs as the user and can say anything; what it
    cannot do is make a focus phase end sooner than the wall clock would.
    """

    def test_a_claim_is_clamped_to_the_span_the_daemon_timed(self):
        # An hour claimed inside a one second tick buys one second.
        self.assertEqual(SECOND, creditable(HOUR, 0, SECOND))

    def test_which_is_the_whole_security_argument(self):
        # Spelt out: a liar's best outcome over any number of ticks is the
        # sum of the spans, which is the wall clock.
        credited = 0
        spent = 0
        for _ in range(10):
            step = creditable(HOUR, spent, SECOND)
            spent += step
            credited += step
        self.assertEqual(10 * SECOND, credited)

    def test_you_cannot_spend_what_has_already_been_spent(self):
        self.assertEqual(0, creditable(5 * SECOND, 5 * SECOND, MINUTE))

    def test_a_backlog_is_spendable_up_to_the_bank(self):
        self.assertEqual(CLAIM_BANK_MS, creditable(10 * MINUTE, 0, MINUTE))

    def test_and_the_bank_is_the_most_one_quiet_reporter_can_buy(self):
        # A reporter silent for an hour arrives with an hour of backlog. It
        # moves the clock by the bank and then has to speak again.
        self.assertEqual(CLAIM_BANK_MS, creditable(HOUR, 0, HOUR))

    def test_a_claim_that_went_backwards_credits_nothing(self):
        # A phone reinstalled mid session arrives claiming less than it has
        # already spent. The answer is to stall, not to rewind.
        self.assertEqual(0, creditable(SECOND, 10 * SECOND, MINUTE))

    def test_a_negative_span_credits_nothing(self):
        self.assertEqual(0, creditable(HOUR, 0, -SECOND))


class WhichReporterIsBelieved(unittest.TestCase):
    def claim(self, worked_ms, *, session=1_000, received=0):
        return Claim(
            session_start_wall_ms=session,
            worked_ms=worked_ms,
            received_wall_ms=received,
        )

    def test_the_largest_fresh_claim_wins(self):
        claims = [self.claim(3 * MINUTE), self.claim(9 * MINUTE)]
        self.assertEqual(9 * MINUTE, combine(claims, 1_000, 0))

    def test_two_devices_are_never_added_together(self):
        # Overlapping observations of one person. Adding them would let a
        # laptop and a phone on the same desk earn a block twice as fast.
        claims = [self.claim(5 * MINUTE), self.claim(5 * MINUTE)]
        self.assertEqual(5 * MINUTE, combine(claims, 1_000, 0))

    def test_a_claim_about_another_session_is_ignored(self):
        claims = [self.claim(MINUTE), self.claim(HOUR, session=2_000)]
        self.assertEqual(MINUTE, combine(claims, 1_000, 0))

    def test_a_stale_claim_is_ignored(self):
        claims = [
            self.claim(MINUTE, received=0),
            self.claim(HOUR, received=-CLAIM_STALE_MS - 1),
        ]
        self.assertEqual(MINUTE, combine(claims, 1_000, 0))

    def test_a_dead_reporter_cannot_hold_the_figure_down(self):
        # Dropped rather than counted as zero, which matters because this is
        # a maximum and a zero would be harmless but a stale large figure
        # would not be.
        claims = [self.claim(0, received=-CLAIM_STALE_MS - 1), self.claim(9 * MINUTE)]
        self.assertEqual(9 * MINUTE, combine(claims, 1_000, 0))

    def test_a_claim_from_the_future_is_a_broken_clock_and_is_dropped(self):
        self.assertEqual(0, combine([self.claim(HOUR, received=MINUTE)], 1_000, 0))

    def test_no_claims_at_all_is_nothing_earned(self):
        self.assertEqual(0, combine([], 1_000, 0))

    def test_a_negative_claim_cannot_pull_the_total_below_zero(self):
        self.assertEqual(0, combine([self.claim(-HOUR)], 1_000, 0))


class TheSpanTheClockMeasuresForItself(unittest.TestCase):
    def clock(self, **kwargs):
        base = dict(
            session_start_wall_ms=1_000,
            updated_wall_ms=50_000,
            updated_boot_ms=900_000,
            boot_id="abc",
        )
        base.update(kwargs)
        return EffectiveClock(**base)

    def test_it_uses_the_boot_clock_while_the_machine_has_not_rebooted(self):
        span = self.clock().span_since(
            now_wall_ms=0, now_boot_ms=900_000 + 7 * SECOND, boot_id="abc"
        )
        self.assertEqual(7 * SECOND, span)

    def test_a_suspend_is_counted_because_the_boot_clock_counts_it(self):
        span = self.clock().span_since(
            now_wall_ms=0, now_boot_ms=900_000 + HOUR, boot_id="abc"
        )
        self.assertEqual(HOUR, span)

    def test_across_a_reboot_it_falls_back_to_the_wall_clock(self):
        span = self.clock().span_since(
            now_wall_ms=50_000 + 3 * MINUTE, now_boot_ms=20, boot_id="xyz"
        )
        self.assertEqual(3 * MINUTE, span)

    def test_a_wall_clock_that_went_backwards_measures_nothing(self):
        span = self.clock().span_since(now_wall_ms=0, now_boot_ms=20, boot_id="xyz")
        self.assertEqual(0, span)

    def test_a_boot_clock_that_went_backwards_measures_nothing(self):
        span = self.clock().span_since(now_wall_ms=0, now_boot_ms=5, boot_id="abc")
        self.assertEqual(0, span)

    def test_a_clock_that_was_never_stamped_has_no_span_to_credit(self):
        # Reachable only from a hand built clock, since started() always
        # stamps and decode() refuses a file missing the field. It measures
        # nothing rather than treating the epoch as the last update, which
        # would hand it fifty-five years of span.
        never = EffectiveClock(session_start_wall_ms=1_000)
        self.assertEqual(0, never.span_since(1_700_000_000_000, 500_000, "abc"))

    def test_a_session_begins_at_zero_and_its_first_tick_measures_from_there(self):
        fresh = started(1_000, now_wall_ms=1_700_000_000_000, now_boot_ms=500_000, boot_id="abc")
        self.assertEqual(0, fresh.effective_ms)
        moved = fresh.advanced(
            PLAN, 1_700_000_005_000, 505_000, "abc", total_claimed_ms=5 * SECOND
        )
        self.assertEqual(5 * SECOND, moved.effective_ms)


class TheClockOnlyEverGoesForward(unittest.TestCase):
    """
    The invariant the phase index never going backwards rests on. If any of
    these can be made to fail, a session can be rewound, and a session that
    can be rewound is a focus phase that can be escaped.
    """

    #: A real epoch stamp rather than zero. Zero is how the dataclass says
    #: "never stamped", so a test clock pinned at the epoch measures no span
    #: and quietly proves nothing.
    EPOCH = 1_700_000_000_000
    BOOT = 500_000

    def start(self):
        return started(
            1_000, now_wall_ms=self.EPOCH, now_boot_ms=self.BOOT, boot_id="abc"
        )

    def at(self, clock, seconds, claimed, boot_id="abc", boot=None):
        return clock.advanced(
            PLAN,
            self.EPOCH + seconds * SECOND,
            self.BOOT + seconds * SECOND if boot is None else boot,
            boot_id,
            total_claimed_ms=claimed,
        )

    def test_a_claim_arriving_twice_is_credited_once(self):
        first = self.at(self.start(), 1, claimed=SECOND)
        second = self.at(first, 2, claimed=SECOND)
        self.assertEqual(SECOND, first.effective_ms)
        self.assertEqual(SECOND, second.effective_ms)

    def test_a_claim_that_regressed_does_not_rewind_the_clock(self):
        clock = self.at(self.start(), 10, claimed=10 * SECOND)
        after = self.at(clock, 20, claimed=0)
        self.assertEqual(10 * SECOND, clock.effective_ms)
        self.assertEqual(clock.effective_ms, after.effective_ms)

    def test_a_backwards_wall_clock_does_not_rewind_it(self):
        clock = self.at(self.start(), 10, claimed=10 * SECOND)
        after = clock.advanced(PLAN, 0, 0, "zzz", total_claimed_ms=HOUR)
        self.assertGreaterEqual(after.effective_ms, clock.effective_ms)

    def test_a_reboot_does_not_rewind_it(self):
        clock = self.at(self.start(), 10, claimed=10 * SECOND)
        after = self.at(clock, 11, claimed=HOUR, boot_id="new-boot", boot=5)
        self.assertGreaterEqual(after.effective_ms, clock.effective_ms)

    def test_and_a_focus_phase_earns_nothing_across_a_reboot(self):
        # Nobody was reporting while the machine was off, so the span across
        # it is real but the claim did not grow. A reboot is an absence, and
        # an absence earns nothing.
        clock = self.at(self.start(), 10, claimed=10 * SECOND)
        after = self.at(clock, 3_610, claimed=10 * SECOND, boot_id="new-boot", boot=5)
        self.assertEqual(clock.effective_ms, after.effective_ms)

    def test_no_run_of_ticks_can_outpace_the_wall_clock(self):
        # The floor, over a hundred ticks of a reporter claiming an hour each
        # time: the clock cannot exceed the time that actually passed.
        clock = self.start()
        for tick in range(1, 101):
            clock = self.at(clock, tick, claimed=HOUR)
        self.assertLessEqual(clock.effective_ms, 100 * SECOND)


class WhetherItIsWaitingOnYou(unittest.TestCase):
    def test_a_focus_phase_with_the_clock_still_is_stalled(self):
        self.assertTrue(EffectiveClock(1_000, effective_ms=MINUTE).stalled(PLAN))

    def test_a_break_is_not_stalling_even_though_you_are_not_working(self):
        self.assertFalse(
            EffectiveClock(1_000, effective_ms=FOCUS_MS + MINUTE).stalled(PLAN)
        )

    def test_a_finished_plan_is_not_stalling_either(self):
        self.assertFalse(
            EffectiveClock(1_000, effective_ms=PLAN.total_ms + 1).stalled(PLAN)
        )


class WhoTheClockBelongsTo(unittest.TestCase):
    def test_a_clock_knows_its_session(self):
        self.assertTrue(EffectiveClock(1_000).belongs_to(1_000))

    def test_and_disowns_every_other_one(self):
        # What stops a leftover file giving a fresh session a head start.
        self.assertFalse(EffectiveClock(1_000).belongs_to(2_000))


class WrittenDownAndReadBack(unittest.TestCase):
    def clock(self):
        return EffectiveClock(
            session_start_wall_ms=1_700_000_000_000,
            effective_ms=742_000,
            credited_total_ms=742_000,
            focus_wall_ms=981_500,
            updated_wall_ms=1_700_000_981_500,
            updated_boot_ms=123_456_789,
            boot_id="4f2a1c3e",
        )

    def test_a_clock_survives_the_round_trip_unchanged(self):
        self.assertEqual(self.clock(), decode(encode(self.clock())))

    def test_a_file_from_the_future_is_refused_rather_than_guessed_at(self):
        raw = encode(self.clock())
        raw["version"] = 99
        self.assertIsNone(decode(raw))

    def test_a_missing_field_is_refused_whole(self):
        raw = encode(self.clock())
        del raw["effective_ms"]
        self.assertIsNone(decode(raw))

    def test_rubbish_is_refused(self):
        for raw in (None, [], "", 7, {"version": 1}):
            self.assertIsNone(decode(raw))

    def test_refusing_means_the_session_starts_from_the_beginning(self):
        # Which is the safe direction: a focus phase is held rather than
        # skipped. Stated as a test because it is the reason decode may
        # return None at all.
        self.assertIsNone(decode({"version": 1, "effective_ms": 600_000}))

    def test_a_negative_figure_on_disk_is_clamped_rather_than_trusted(self):
        raw = encode(self.clock())
        raw["effective_ms"] = -5
        restored = decode(raw)
        self.assertIsNotNone(restored)
        self.assertEqual(0, restored.effective_ms)


if __name__ == "__main__":
    unittest.main()
