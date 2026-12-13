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

from focus.core.activity import IDLE_THRESHOLD_MS, MAX_GAP_MS
from focus.core.effort import (
    CLAIM_BANK_MS,
    CLAIM_STALE_MS,
    QUIET_MS,
    Claim,
    EffectiveClock,
    Effort,
    advance,
    baseline,
    creditable,
    decode,
    describe_clock,
    effort_to_draw,
    encode,
    outstanding,
    spend,
    started,
    unspent,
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

    creditable() is handed a backlog rather than a claim and a baseline,
    because which baseline is the right one depends on how many witnesses
    there are. unspent() does that netting and these call the two together,
    which is how the daemon calls them.
    """

    def buys(self, claimed_ms, spent_ms, span_ms, bank_ms=CLAIM_BANK_MS):
        return creditable(unspent(claimed_ms, spent_ms), span_ms, bank_ms)

    def test_a_claim_is_clamped_to_the_span_the_daemon_timed(self):
        # An hour claimed inside a one second tick buys one second.
        self.assertEqual(SECOND, self.buys(HOUR, 0, SECOND))

    def test_which_is_the_whole_security_argument(self):
        # Spelt out: a liar's best outcome over any number of ticks is the
        # sum of the spans, which is the wall clock.
        credited = 0
        spent = 0
        for _ in range(10):
            step = self.buys(HOUR, spent, SECOND)
            spent += step
            credited += step
        self.assertEqual(10 * SECOND, credited)

    def test_you_cannot_spend_what_has_already_been_spent(self):
        self.assertEqual(0, self.buys(5 * SECOND, 5 * SECOND, MINUTE))

    def test_a_backlog_is_spendable_up_to_the_bank(self):
        self.assertEqual(CLAIM_BANK_MS, self.buys(10 * MINUTE, 0, MINUTE))

    def test_and_the_bank_is_the_most_one_quiet_reporter_can_buy(self):
        # A reporter silent for an hour arrives with an hour of backlog. It
        # moves the clock by the bank and then has to speak again.
        self.assertEqual(CLAIM_BANK_MS, self.buys(HOUR, 0, HOUR))

    def test_a_claim_that_went_backwards_credits_nothing(self):
        # A phone reinstalled mid session arrives claiming less than it has
        # already spent. The answer is to stall, not to rewind.
        self.assertEqual(0, self.buys(SECOND, 10 * SECOND, MINUTE))

    def test_a_negative_span_credits_nothing(self):
        self.assertEqual(0, self.buys(HOUR, 0, -SECOND))

    def test_a_backlog_cannot_be_negative(self):
        self.assertEqual(0, unspent(SECOND, HOUR))
        self.assertEqual(0, unspent(-HOUR, 0))


class WhichReporterIsBelieved(unittest.TestCase):
    """
    The maximum, and what it is taken over.

    Over each source's unpaid backlog, never over the totals themselves.
    This class had eight tests that all passed while the daemon credited
    nothing for the rest of a session the moment two devices had seen
    different amounts of it, because every one of them used a single
    baseline for every source. The ones about freshness and identity are
    unchanged; the ones about two devices are the fix.
    """

    def claim(self, worked_ms, *, session=1_000, received=0):
        return Claim(
            session_start_wall_ms=session,
            worked_ms=worked_ms,
            received_wall_ms=received,
        )

    def owed(self, claims, spent=None, paid=0, session=1_000, now=0):
        return outstanding(claims, spent or {}, paid, session, now)

    def test_the_largest_backlog_wins(self):
        claims = {"a": self.claim(3 * MINUTE), "b": self.claim(9 * MINUTE)}
        self.assertEqual(9 * MINUTE, self.owed(claims))

    def test_two_devices_are_never_added_together(self):
        # Overlapping observations of one person. Adding them would let a
        # laptop and a phone on the same desk earn a block twice as fast.
        claims = {"a": self.claim(5 * MINUTE), "b": self.claim(5 * MINUTE)}
        self.assertEqual(5 * MINUTE, self.owed(claims))

    def test_a_witness_that_saw_less_is_not_dead_weight(self):
        """
        The bug this function was rewritten for, as small as it goes.

        The phone saw five minutes and has been paid for all of it. The
        laptop saw two and has been paid for all of those. Now the laptop
        sees thirty seconds more. Under a maximum over totals the laptop's
        two and a half minutes is below the five already paid out and buys
        nothing, for the rest of the session. Under a maximum over backlogs
        the thirty seconds is thirty seconds.
        """
        claims = {
            "phone": self.claim(5 * MINUTE),
            "laptop": self.claim(2 * MINUTE + 30 * SECOND),
        }
        spent = {"phone": 5 * MINUTE, "laptop": 2 * MINUTE}
        self.assertEqual(30 * SECOND, self.owed(claims, spent, paid=5 * MINUTE))

    def test_and_it_works_the_other_way_round_too(self):
        # Nothing about this is about phones. Either witness may be the one
        # that has seen less of the session.
        claims = {"phone": self.claim(30 * SECOND), "laptop": self.claim(9 * MINUTE)}
        spent = {"phone": 0, "laptop": 9 * MINUTE}
        self.assertEqual(30 * SECOND, self.owed(claims, spent, paid=9 * MINUTE))

    def test_a_claim_about_another_session_is_ignored(self):
        claims = {"a": self.claim(MINUTE), "b": self.claim(HOUR, session=2_000)}
        self.assertEqual(MINUTE, self.owed(claims))

    def test_a_stale_claim_is_ignored(self):
        claims = {
            "a": self.claim(MINUTE, received=0),
            "b": self.claim(HOUR, received=-CLAIM_STALE_MS - 1),
        }
        self.assertEqual(MINUTE, self.owed(claims))

    def test_a_dead_reporter_cannot_hold_the_figure_down(self):
        # Dropped rather than counted as zero, which matters because this is
        # a maximum and a zero would be harmless but a stale large figure
        # would not be.
        claims = {
            "a": self.claim(0, received=-CLAIM_STALE_MS - 1),
            "b": self.claim(9 * MINUTE),
        }
        self.assertEqual(9 * MINUTE, self.owed(claims))

    def test_a_claim_from_the_future_is_a_broken_clock_and_is_dropped(self):
        self.assertEqual(0, self.owed({"a": self.claim(HOUR, received=MINUTE)}))

    def test_no_claims_at_all_is_nothing_earned(self):
        self.assertEqual(0, self.owed({}))

    def test_a_negative_claim_cannot_pull_the_total_below_zero(self):
        self.assertEqual(0, self.owed({"a": self.claim(-HOUR)}))


class WhereASourcesBaselineComesFrom(unittest.TestCase):
    """
    What a reporter is assumed to have been paid for already.

    This is the only place a figure is guessed rather than measured, so it
    is the place to be careful. The guess is always the one that credits
    less.
    """

    def claim(self, worked_ms, *, session=1_000, received=0):
        return Claim(
            session_start_wall_ms=session,
            worked_ms=worked_ms,
            received_wall_ms=received,
        )

    def test_a_source_already_seen_is_its_own_spent_figure(self):
        self.assertEqual(
            7 * MINUTE,
            baseline("a", self.claim(9 * MINUTE), {"a": 7 * MINUTE}, 99 * MINUTE),
        )

    def test_a_new_source_at_the_start_of_a_session_has_nothing_paid_for(self):
        # Nothing has been paid out, so the whole of its first claim is new
        # and is credited. This is the ordinary case and it must not cost
        # anything: it happens at the start of every session.
        self.assertEqual(0, baseline("a", self.claim(5 * SECOND), {}, 0))

    def test_a_new_source_mid_session_is_assumed_to_have_been_paid(self):
        # A phone joining an hour in, or a laptop whose daemon restarted.
        # Its total covers work that was very likely credited already and
        # nothing in the claim says which part.
        self.assertEqual(
            20 * MINUTE,
            baseline("phone", self.claim(20 * MINUTE), {}, 45 * MINUTE),
        )

    def test_but_never_more_than_it_claims(self):
        # Otherwise its baseline would start above its own total and it
        # would have to work the difference off before counting at all.
        self.assertEqual(
            2 * MINUTE, baseline("phone", self.claim(2 * MINUTE), {}, 45 * MINUTE)
        )

    def test_a_restart_mid_session_does_not_buy_the_session_again(self):
        # The whole reason for the default. A daemon restarted after an hour
        # meets a reporter claiming an hour, with an hour already credited.
        claims = {"local": self.claim(HOUR)}
        self.assertEqual(0, outstanding(claims, {}, HOUR, 1_000, 0))


class PayingTheSourcesDown(unittest.TestCase):
    def claim(self, worked_ms, *, session=1_000, received=0):
        return Claim(
            session_start_wall_ms=session,
            worked_ms=worked_ms,
            received_wall_ms=received,
        )

    def after(self, claims, spent=None, paid=0, credited=0, session=1_000, now=0):
        return spend(claims, spent or {}, paid, credited, session, now)

    def test_a_baseline_rises_by_what_was_credited(self):
        claims = {"a": self.claim(MINUTE)}
        self.assertEqual(
            {"a": SECOND}, self.after(claims, {"a": 0}, credited=SECOND)
        )

    def test_not_up_to_the_claim_in_one_step(self):
        # A baseline that jumped to the claim would spend one tick of each
        # report and throw the rest away, which is the interval mismatch
        # cumulative claims exist to survive.
        claims = {"a": self.claim(15 * SECOND)}
        self.assertEqual(
            {"a": SECOND}, self.after(claims, {"a": 0}, credited=SECOND)
        )

    def test_but_never_past_the_claim(self):
        # A source that has stopped growing stops paying, and one that
        # funded nothing this tick is not left owing.
        claims = {"a": self.claim(5 * SECOND)}
        self.assertEqual(
            {"a": 5 * SECOND},
            self.after(claims, {"a": 4 * SECOND}, credited=10 * SECOND),
        )

    def test_and_never_backwards(self):
        # A reporter claiming less than it did could otherwise have its
        # baseline pulled down and earn that work a second time, by
        # restarting or by oscillating on purpose.
        claims = {"a": self.claim(0)}
        self.assertEqual(
            {"a": MINUTE}, self.after(claims, {"a": MINUTE}, credited=SECOND)
        )

    def test_every_live_source_pays_for_the_credit(self):
        # Not only the one whose backlog decided it. They are watching the
        # same person, so leaving the others untouched would let two
        # reporters take turns funding the same second.
        claims = {"a": self.claim(MINUTE), "b": self.claim(MINUTE)}
        self.assertEqual(
            {"a": SECOND, "b": SECOND},
            self.after(claims, {"a": 0, "b": 0}, credited=SECOND),
        )

    def test_a_stale_source_is_left_exactly_as_it_was(self):
        # It did not fund this second and must not be charged for it, or a
        # reporter that comes back would find its backlog spent by work it
        # never saw.
        claims = {
            "live": self.claim(MINUTE),
            "gone": self.claim(MINUTE, received=-CLAIM_STALE_MS - 1),
        }
        after = self.after(claims, {"live": 0, "gone": 0}, credited=SECOND)
        self.assertEqual({"live": SECOND, "gone": 0}, after)

    def test_a_source_about_another_session_is_not_touched_either(self):
        claims = {"other": self.claim(MINUTE, session=2_000)}
        self.assertEqual({}, self.after(claims, credited=SECOND))

    def test_the_figures_handed_in_are_not_modified(self):
        # A dict is handed around between the loop and this; sharing one
        # would make the order of two calls matter.
        before = {"a": 0}
        self.after({"a": self.claim(MINUTE)}, before, credited=SECOND)
        self.assertEqual({"a": 0}, before)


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
            PLAN, 1_700_000_005_000, 505_000, "abc",
            unspent_ms=unspent(5 * SECOND, fresh.credited_total_ms),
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
        # Netted against the clock's own paid out total, which is the right
        # baseline here because there is one reporter. Where there are
        # several the daemon keeps one baseline each: see outstanding().
        return clock.advanced(
            PLAN,
            self.EPOCH + seconds * SECOND,
            self.BOOT + seconds * SECOND if boot is None else boot,
            boot_id,
            unspent_ms=unspent(claimed, clock.credited_total_ms),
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
        after = clock.advanced(
            PLAN, 0, 0, "zzz",
            unspent_ms=unspent(HOUR, clock.credited_total_ms),
        )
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


class ThePairAReaderGets(unittest.TestCase):
    """
    The effort and the wall time it cost, which travel together because they
    are a fraction and a caller handed one of them would guess the other.
    """

    def test_the_clock_hands_over_both_halves(self):
        clock = EffectiveClock(1_000, effective_ms=20 * MINUTE, focus_wall_ms=48 * MINUTE)
        self.assertEqual(Effort(20 * MINUTE, 48 * MINUTE), clock.effort)

    def test_with_no_clock_the_fallback_is_the_old_behaviour(self):
        # Elapsed time as the effort, and the focus part of it as the cost.
        # Twenty-eight minutes in is three minutes past the first block, so
        # twenty-five of those minutes were focus.
        self.assertEqual(
            Effort(28 * MINUTE, 25 * MINUTE), Effort.from_elapsed(PLAN, 28 * MINUTE)
        )

    def test_the_fallback_refuses_to_go_backwards(self):
        self.assertEqual(Effort(0, 0), Effort.from_elapsed(PLAN, -5 * MINUTE))

    def test_the_two_halves_are_not_the_same_number(self):
        # The point of the pair. If they were, the worked share would be a
        # hundred per cent for ever.
        pair = Effort.from_elapsed(PLAN, 40 * MINUTE)
        self.assertNotEqual(pair.effective_ms, pair.focus_wall_ms)


class WhenTheClockLastMoved(unittest.TestCase):
    """
    The stamp that tells "you are away" from "nothing is measuring". Both
    look like a stopped countdown and one of them is a bug report.
    """

    def moved(self, claimed, from_clock):
        return from_clock.advanced(
            PLAN,
            from_clock.updated_wall_ms + SECOND,
            from_clock.updated_boot_ms + SECOND,
            "boot",
            unspent_ms=unspent(claimed, from_clock.credited_total_ms),
        )

    def test_a_fresh_clock_is_stamped_as_having_just_moved(self):
        # Or every session would open by announcing that it is waiting for
        # you, one tick after you started it.
        clock = started(1_000, 50_000, 10_000, "boot")
        self.assertEqual(50_000, clock.moved_wall_ms)
        self.assertEqual(0, clock.quiet_for_ms(50_000))

    def test_working_moves_the_stamp(self):
        first = started(1_000, 50_000, 10_000, "boot")
        moved = self.moved(SECOND, first)
        self.assertEqual(SECOND, moved.effective_ms)
        self.assertEqual(51_000, moved.moved_wall_ms)

    def test_sitting_still_leaves_it_where_it_was(self):
        first = started(1_000, 50_000, 10_000, "boot")
        still = self.moved(0, first)
        self.assertEqual(0, still.effective_ms)
        self.assertEqual(50_000, still.moved_wall_ms)
        self.assertEqual(SECOND, still.quiet_for_ms(51_000))

    def test_a_break_moves_it_without_anybody_working(self):
        # A break runs on the ordinary clock, so it is not a stall and must
        # not be reported as one.
        resting = EffectiveClock(
            1_000,
            effective_ms=FOCUS_MS,
            updated_wall_ms=50_000,
            updated_boot_ms=10_000,
            boot_id="boot",
            moved_wall_ms=50_000,
        )
        moved = self.moved(0, resting)
        self.assertEqual(FOCUS_MS + SECOND, moved.effective_ms)
        self.assertEqual(51_000, moved.moved_wall_ms)

    def test_a_stamp_that_was_never_set_is_no_information_rather_than_fifty_years(self):
        self.assertEqual(0, EffectiveClock(1_000).quiet_for_ms(1_700_000_000_000))


class SayingWhichSilenceThisIs(unittest.TestCase):
    NOW = 1_700_000_000_000

    def running(self, **fields):
        fields.setdefault("updated_wall_ms", self.NOW)
        fields.setdefault("moved_wall_ms", self.NOW)
        return EffectiveClock(1_000, **fields)

    def said(self, clock):
        return describe_clock(clock, PLAN, self.NOW)

    def test_no_clock_at_all_says_so(self):
        self.assertIn("Nothing is keeping", self.said(None))

    def test_a_clock_nobody_has_touched_for_minutes_says_nothing_is_measuring(self):
        stopped = self.running(updated_wall_ms=self.NOW - 10 * MINUTE)
        self.assertIn("nothing is measuring", self.said(stopped))

    def test_a_clock_that_is_moving_says_it_is_counting(self):
        self.assertEqual("Counting while you work", self.said(self.running()))

    def test_a_clock_that_has_stood_still_says_it_is_waiting_on_you(self):
        quiet = self.running(moved_wall_ms=self.NOW - 4 * MINUTE)
        self.assertIn("Waiting on you", self.said(quiet))
        self.assertIn("4 min", self.said(quiet))

    def test_a_pause_for_thought_is_not_called_waiting(self):
        # The threshold exists so the line does not blink on every pause.
        thinking = self.running(moved_wall_ms=self.NOW - QUIET_MS)
        self.assertEqual("Counting while you work", self.said(thinking))

    def test_a_break_is_not_a_stall_however_long_you_sit(self):
        resting = self.running(
            effective_ms=FOCUS_MS + MINUTE, moved_wall_ms=self.NOW - HOUR
        )
        self.assertEqual("Resting, on the ordinary clock", self.said(resting))

    def test_a_finished_plan_is_finished_rather_than_waiting(self):
        done = self.running(effective_ms=PLAN.total_ms + 1)
        self.assertEqual("The plan is finished", self.said(done))

    def test_a_clock_stamped_in_the_future_reads_as_stopped(self):
        # A machine whose time moved, not a very fresh clock.
        ahead = self.running(updated_wall_ms=self.NOW + HOUR)
        self.assertIn("nothing is measuring", self.said(ahead))


class TheStampSurvivesTheRoundTrip(unittest.TestCase):
    def test_it_is_written_and_read_back(self):
        clock = EffectiveClock(
            1_000,
            updated_wall_ms=50_000,
            updated_boot_ms=10_000,
            moved_wall_ms=49_000,
        )
        self.assertEqual(49_000, decode(encode(clock)).moved_wall_ms)

    def test_a_file_written_before_the_stamp_existed_is_still_read(self):
        # Refusing it would restart a running session's plan from zero, for
        # the sake of one line of text. The tick stamp is the honest guess.
        raw = encode(EffectiveClock(1_000, updated_wall_ms=50_000, updated_boot_ms=10_000))
        del raw["moved_wall_ms"]
        restored = decode(raw)
        self.assertIsNotNone(restored)
        self.assertEqual(50_000, restored.moved_wall_ms)


class TheFigureOnTheScreen(unittest.TestCase):
    """
    effort_to_draw, which is the banked figure plus the part of this
    machine's own measurement the daemon has not paid for yet.

    It exists because the two halves of the window disagreed by seconds.
    The dot is this machine's measurement and has no lag; the countdown came
    from the daemon's clock, which is funded by a claim every five seconds
    and pays it out at one second per tick, so the debt stands rather than
    shrinking. A live session measured 33.3 seconds worked against 27.5
    credited while the screen showed 0:08 beside a countdown four seconds
    down.
    """

    def clock(self, effective_ms=0, credited_ms=None, **kwargs):
        base = dict(
            session_start_wall_ms=1_000,
            effective_ms=effective_ms,
            credited_total_ms=effective_ms if credited_ms is None else credited_ms,
            updated_wall_ms=50_000,
            updated_boot_ms=900_000,
            boot_id="abc",
        )
        base.update(kwargs)
        return EffectiveClock(**base)

    def drawn(self, clock, after_ms, worked_ms):
        return effort_to_draw(
            clock,
            PLAN,
            now_wall_ms=50_000 + after_ms,
            now_boot_ms=900_000 + after_ms,
            boot_id="abc",
            worked_ms=worked_ms,
        )

    def test_it_draws_what_the_dot_draws(self):
        # The whole point. Eight seconds measured, four of them paid for,
        # and the countdown is four seconds down from a block that should
        # be eight: this is that session, with the gap closed.
        drawn = self.drawn(self.clock(4 * SECOND), SECOND, worked_ms=8 * SECOND)
        self.assertEqual(8 * SECOND, drawn)

    def test_a_session_that_just_started_is_already_counting(self):
        # Nothing banked and nothing credited, because the first claim has
        # not arrived. Before this the countdown sat at the full block for
        # all five of those seconds.
        self.assertEqual(4 * SECOND, self.drawn(self.clock(), SECOND, worked_ms=4 * SECOND))

    def test_it_stands_still_while_the_daemon_catches_up(self):
        # You stopped: the measurement is not growing. As the backlog is
        # paid, banked rises and the unpaid part falls by the same amount,
        # so the figure on screen does not move. A drawn figure that was
        # corrected downwards would be worse than a late one.
        for paid in range(0, 6):
            with self.subTest(paid=paid):
                clock = self.clock((20 + paid) * SECOND)
                self.assertEqual(
                    25 * SECOND, self.drawn(clock, SECOND, worked_ms=25 * SECOND)
                )

    def test_it_stops_the_instant_the_ledger_stops_counting(self):
        # The ledger stops crediting at the threshold and the dot goes
        # hollow, both from the same reading. The countdown is that same
        # number, so it stops in the same instant rather than five seconds
        # later. Nothing here reads your hands: it is the ledger's figure.
        stopped = 25 * SECOND
        first = self.drawn(self.clock(20 * SECOND), SECOND, worked_ms=stopped)
        later = self.drawn(self.clock(20 * SECOND), 4 * SECOND, worked_ms=stopped)
        self.assertEqual(first, later)

    def test_a_measurement_below_what_is_credited_adds_nothing(self):
        # Another device did the reporting. Its work is in credited_total
        # and not in this machine's record, so there is no unpaid part here
        # and the prediction steps aside rather than guessing.
        clock = self.clock(10 * MINUTE)
        self.assertEqual(10 * MINUTE, self.drawn(clock, SECOND, worked_ms=MINUTE))

    def test_a_break_runs_on_the_ordinary_clock(self):
        # No measurement of your hands is involved in resting, so the whole
        # span counts and an idle hour of it would too.
        banked = FOCUS_MS + MINUTE
        self.assertEqual(
            banked + 9 * SECOND,
            self.drawn(self.clock(banked), 9 * SECOND, worked_ms=0),
        )

    def test_a_span_nobody_watched_draws_what_is_banked(self):
        # Longer than MAX_GAP_MS means the daemon stopped, the machine
        # suspended, or this window was killed. A frozen countdown is the
        # honest answer and the one that says something is wrong, however
        # much this machine has measured since.
        clock = self.clock(MINUTE)
        self.assertEqual(
            MINUTE, self.drawn(clock, MAX_GAP_MS + 1, worked_ms=MINUTE + 10 * SECOND)
        )

    def test_a_clock_that_was_never_stamped_draws_what_is_banked(self):
        never = EffectiveClock(session_start_wall_ms=1_000, effective_ms=MINUTE)
        self.assertEqual(
            MINUTE,
            effort_to_draw(never, PLAN, 50_000, 900_000, "abc", worked_ms=2 * MINUTE),
        )

    def test_no_clock_at_all_draws_nothing(self):
        self.assertEqual(0, effort_to_draw(None, PLAN, 50_000, 900_000, "abc", MINUTE))

    def test_a_finished_plan_draws_the_figure_that_finished_it(self):
        over = PLAN.total_ms + MINUTE
        self.assertEqual(over, self.drawn(self.clock(over), SECOND, worked_ms=over))

    def test_it_never_reaches_the_boundary_of_the_phase_it_is_in(self):
        # The clamp, and the whole safety argument. Landing exactly on a
        # boundary is landing in the next phase, so a prediction that
        # reached it would flip the window to a break while the daemon,
        # which holds the apps, still said focus.
        banked = FOCUS_MS - SECOND
        self.assertEqual(
            FOCUS_MS - 1,
            self.drawn(self.clock(banked), SECOND, worked_ms=FOCUS_MS + MINUTE),
        )

    def test_and_the_phase_it_draws_is_still_the_banked_one(self):
        banked = FOCUS_MS - SECOND
        drawn = self.drawn(self.clock(banked), SECOND, worked_ms=FOCUS_MS + MINUTE)
        self.assertEqual(PLAN.snapshot_at(banked).index, PLAN.snapshot_at(drawn).index)

    def test_the_baseline_is_what_was_paid_for_and_not_the_effort(self):
        # The two come apart across a break, where the clock moves on the
        # ordinary clock and credited_total does not: five minutes of rest
        # puts effective five minutes above everything this machine has
        # worked. Taking effective as the baseline would then swallow every
        # unpaid second of the next focus phase, and the countdown would be
        # back where it started.
        #
        # Two seconds into the second focus block, the first block's work
        # paid for, the break not work at all, and five seconds measured
        # since that nobody has paid for yet.
        banked = FOCUS_MS + BREAK_MS + 2 * SECOND
        clock = self.clock(banked, credited_ms=FOCUS_MS)
        self.assertEqual(
            banked + 5 * SECOND,
            self.drawn(clock, SECOND, worked_ms=FOCUS_MS + 5 * SECOND),
        )
