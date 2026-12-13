"""
Tests for the activity arithmetic.

The heart of it is credit_ms, which answers one question: of the span between
two readings, how much of it were you working? Everything the tracker reports
is that function applied repeatedly, so these cases are the specification.

The property worth keeping in mind while reading them: after your last key
press, exactly one threshold's worth of time is credited, however the samples
happen to land. That is what makes the number independent of the sampling
rate, and it is asserted directly rather than left as a comment.
"""

import unittest

from focus.core.activity import (
    IDLE_THRESHOLD_MS,
    KEEP_RECORDS,
    MAX_GAP_MS,
    Record,
    Sample,
    Studied,
    clamp_threshold,
    credit_ms,
    decode_records,
    encode_records,
    focus_elapsed_ms,
    is_working,
    record_for,
    studied_for,
    worked_since,
)
from focus.core.plan import MINUTE_MS, FocusSettings


class WorkingIsDefinedByTheThreshold(unittest.TestCase):
    def test_a_fresh_input_counts(self):
        self.assertTrue(is_working(0))
        self.assertTrue(is_working(4_999))

    def test_the_threshold_itself_does_not_count(self):
        # Half open, so exactly one of the two definitions applies at the
        # boundary and the two numbers can never both be true.
        self.assertFalse(is_working(IDLE_THRESHOLD_MS))
        self.assertTrue(is_working(IDLE_THRESHOLD_MS - 1))

    def test_a_long_stillness_does_not(self):
        self.assertFalse(is_working(60_000))

    def test_a_shorter_threshold_is_stricter(self):
        self.assertTrue(is_working(6_000, threshold_ms=10_000))
        self.assertFalse(is_working(6_000, threshold_ms=5_000))

    def test_the_threshold_is_clamped_to_something_sensible(self):
        self.assertEqual(clamp_threshold(0), 5_000)
        self.assertEqual(clamp_threshold(10_000), 10_000)
        self.assertEqual(clamp_threshold(10 ** 9), 120_000)


class CreditingASpan(unittest.TestCase):
    def test_typing_throughout_credits_the_whole_span(self):
        worked, watched = credit_ms(Sample(0, 0), Sample(1_000, 0))
        self.assertEqual((worked, watched), (1_000, 1_000))

    def test_stopping_partway_credits_only_the_part_under_the_threshold(self):
        # Last input was at 0. The threshold runs out at 15_000, which is half
        # way through this span, so half of it counts.
        worked, watched = credit_ms(Sample(14_500, 14_500), Sample(15_500, 15_500))
        self.assertEqual((worked, watched), (500, 1_000))

    def test_being_away_already_credits_nothing_worked_but_still_watched(self):
        worked, watched = credit_ms(Sample(20_000, 20_000), Sample(21_000, 21_000))
        self.assertEqual((worked, watched), (0, 1_000))

    def test_one_keypress_credits_exactly_one_threshold(self):
        """
        The property that makes the total independent of the sampling rate.
        One input at t=0 and silence after it should be worth the threshold,
        whether the readings come every 100ms or every 3 seconds.
        """
        for step in (100, 250, 1_000, 3_000):
            with self.subTest(step=step):
                total = 0
                previous = Sample(0, 0)
                for now in range(step, 60_000 + step, step):
                    current = Sample(now, now)
                    worked, _ = credit_ms(previous, current)
                    total += worked
                    previous = current
                self.assertEqual(total, IDLE_THRESHOLD_MS)

    def test_continuous_work_is_credited_in_full_whatever_the_rate(self):
        for step in (100, 1_000, 5_000):
            with self.subTest(step=step):
                total = 0
                previous = Sample(0, 0)
                for now in range(step, 60_000 + step, step):
                    current = Sample(now, 0)
                    worked, _ = credit_ms(previous, current)
                    total += worked
                    previous = current
                self.assertEqual(total, 60_000)

    def test_a_repeated_reading_credits_nothing(self):
        self.assertEqual(credit_ms(Sample(1_000, 0), Sample(1_000, 0)), (0, 0))

    def test_a_clock_that_went_backwards_credits_nothing(self):
        self.assertEqual(credit_ms(Sample(5_000, 0), Sample(4_000, 0)), (0, 0))

    def test_a_gap_nobody_watched_credits_nothing_at_all(self):
        # Not even watched. A span this code did not see is not a span it gets
        # to have an opinion about, in either direction.
        worked, watched = credit_ms(Sample(0, 0), Sample(MAX_GAP_MS + 1, 0))
        self.assertEqual((worked, watched), (0, 0))

    def test_a_span_right_at_the_gap_limit_is_still_credited(self):
        worked, watched = credit_ms(Sample(0, 0), Sample(MAX_GAP_MS, 0))
        self.assertEqual((worked, watched), (MAX_GAP_MS, MAX_GAP_MS))

    def test_the_machine_waking_up_credits_nothing_for_the_sleep(self):
        # Suspended for an hour with the keyboard untouched: the reading comes
        # back enormous and the span is longer than the gap limit, so both
        # guards agree and neither credits it.
        worked, watched = credit_ms(Sample(0, 0), Sample(3_600_000, 3_600_000))
        self.assertEqual((worked, watched), (0, 0))

    def test_a_nonsense_negative_reading_is_treated_as_fresh_input(self):
        worked, _ = credit_ms(Sample(0, 0), Sample(1_000, -5_000))
        self.assertEqual(worked, 1_000)

    def test_worked_never_exceeds_watched(self):
        # The invariant the percentage depends on. Brute forced rather than
        # argued, over spans and readings that include every awkward case.
        for span in (1, 250, 1_000, 9_999, MAX_GAP_MS):
            for idle in (0, 1, 500, 9_999, 10_000, 10_001, 500_000):
                with self.subTest(span=span, idle=idle):
                    worked, watched = credit_ms(Sample(0, 0), Sample(span, idle))
                    self.assertLessEqual(worked, watched)
                    self.assertGreaterEqual(worked, 0)

    def test_a_tighter_threshold_credits_less(self):
        strict, _ = credit_ms(Sample(0, 0), Sample(8_000, 8_000), threshold_ms=5_000)
        loose, _ = credit_ms(Sample(0, 0), Sample(8_000, 8_000), threshold_ms=10_000)
        self.assertEqual(strict, 5_000)
        self.assertEqual(loose, 8_000)


class FocusTimeIsTheDenominator(unittest.TestCase):
    def setUp(self):
        # 2 blocks of 25, one 5 minute break between them: 55 minutes.
        self.plan = FocusSettings(focus_blocks_per_set=2).build_plan()

    def test_nothing_has_elapsed_at_the_start(self):
        self.assertEqual(focus_elapsed_ms(self.plan, 0), 0)

    def test_a_negative_elapsed_is_the_start_rather_than_an_error(self):
        self.assertEqual(focus_elapsed_ms(self.plan, -10_000), 0)

    def test_midway_through_the_first_block(self):
        self.assertEqual(focus_elapsed_ms(self.plan, 10 * MINUTE_MS), 10 * MINUTE_MS)

    def test_a_break_adds_nothing(self):
        """
        The whole reason this function exists. Three minutes into the break,
        28 minutes have passed but only 25 of them were focus, and comparing
        worked time against the wall clock would read as a failure.
        """
        self.assertEqual(focus_elapsed_ms(self.plan, 28 * MINUTE_MS), 25 * MINUTE_MS)

    def test_the_second_block_resumes_counting(self):
        self.assertEqual(focus_elapsed_ms(self.plan, 40 * MINUTE_MS), 35 * MINUTE_MS)

    def test_a_finished_plan_is_all_of_its_focus_time(self):
        self.assertEqual(focus_elapsed_ms(self.plan, 10 * 60 * MINUTE_MS), 50 * MINUTE_MS)
        self.assertEqual(focus_elapsed_ms(self.plan, 55 * MINUTE_MS), self.plan.focus_ms)


class RecordsOnDisk(unittest.TestCase):
    def test_a_record_survives_a_round_trip(self):
        record = Record(start_wall_ms=1_700_000_000_000, task="algebra",
                        worked_ms=1_234, watched_ms=5_678)
        self.assertEqual(decode_records(encode_records([record])), (record,))

    def test_adding_time_never_goes_backwards(self):
        record = Record(start_wall_ms=1).plus(500, 1_000).plus(-9_000, -9_000)
        self.assertEqual((record.worked_ms, record.watched_ms), (500, 1_000))

    def test_records_come_back_oldest_first(self):
        records = [Record(start_wall_ms=n) for n in (300, 100, 200)]
        decoded = decode_records(encode_records(records))
        self.assertEqual([r.start_wall_ms for r in decoded], [100, 200, 300])

    def test_an_unknown_version_reads_as_no_history(self):
        payload = encode_records([Record(start_wall_ms=1)])
        payload["version"] = 99
        self.assertEqual(decode_records(payload), ())

    def test_rubbish_reads_as_no_history_rather_than_raising(self):
        for payload in (None, [], "nope", {}, {"version": 1}, {"version": 1, "records": 7}):
            with self.subTest(payload=payload):
                self.assertEqual(decode_records(payload), ())

    def test_one_bad_row_does_not_lose_the_others(self):
        payload = encode_records([Record(start_wall_ms=1, worked_ms=5)])
        payload["records"].append({"task": "no start time"})
        payload["records"].append("not even a mapping")
        decoded = decode_records(payload)
        self.assertEqual(len(decoded), 1)
        self.assertEqual(decoded[0].worked_ms, 5)

    def test_the_history_is_bounded_and_keeps_the_newest(self):
        records = [Record(start_wall_ms=n) for n in range(KEEP_RECORDS + 50)]
        decoded = decode_records(encode_records(records))
        self.assertEqual(len(decoded), KEEP_RECORDS)
        self.assertEqual(decoded[-1].start_wall_ms, KEEP_RECORDS + 49)

    def test_finding_one_by_its_session_start(self):
        records = (Record(start_wall_ms=10), Record(start_wall_ms=20))
        self.assertEqual(record_for(records, 20).start_wall_ms, 20)
        self.assertIsNone(record_for(records, 30))

    def test_totalling_from_a_moment_onwards(self):
        records = (
            Record(start_wall_ms=100, worked_ms=5),
            Record(start_wall_ms=200, worked_ms=7),
            Record(start_wall_ms=300, worked_ms=11),
        )
        self.assertEqual(worked_since(records, 200), 18)
        self.assertEqual(worked_since(records, 0), 23)
        self.assertEqual(worked_since(records, 1_000), 0)


class WhatItSays(unittest.TestCase):
    def test_before_any_focus_time_there_is_nothing_to_report(self):
        studied = Studied(worked_ms=0, watched_ms=0, focus_elapsed_ms=0)
        self.assertEqual(studied.share, 0.0)
        self.assertEqual(studied.percent, 0)
        self.assertIn("Not in a focus block", studied.describe())

    def test_the_share_is_worked_over_focus_time(self):
        studied = Studied(worked_ms=20 * MINUTE_MS, watched_ms=25 * MINUTE_MS,
                          focus_elapsed_ms=25 * MINUTE_MS)
        self.assertEqual(studied.percent, 80)
        self.assertEqual(
            studied.describe(), "Worked 20 min of 25 min in focus blocks, 80%"
        )

    def test_the_first_minute_says_seconds_rather_than_zero(self):
        # Both figures are being watched and both start at zero: neither is a
        # plan length, since the second is the focus time spent so far.
        # Without format_worked on both, the opening sentence of every session
        # read "Worked 12s of 0 min focus so far, 60%", which looks like a
        # broken number rather than a true one. The phone shows this same
        # sentence, so it is worth getting right once.
        studied = Studied(worked_ms=12_000, watched_ms=20_000, focus_elapsed_ms=20_000)
        self.assertEqual(studied.describe(), "Worked 12s of 20s in focus blocks, 60%")

        half = Studied(worked_ms=30_000, watched_ms=60_000, focus_elapsed_ms=60_000)
        self.assertEqual(half.describe(), "Worked 30s of 1 min in focus blocks, 50%")

    def test_past_a_minute_both_figures_read_the_same_way(self):
        # The negative control for the one above: format_worked and
        # format_span agree from a minute up, so this must not start saying
        # "60s" or "90s" for figures that have whole minutes in them.
        studied = Studied(worked_ms=90_000, watched_ms=120_000, focus_elapsed_ms=120_000)
        self.assertEqual(studied.describe(), "Worked 1 min of 2 min in focus blocks, 75%")

    def test_a_share_over_one_is_clamped(self):
        # Cannot happen from credit_ms, which never credits more than it
        # watched, but a hand edited file must not produce 140%.
        studied = Studied(worked_ms=99, watched_ms=99, focus_elapsed_ms=10)
        self.assertEqual(studied.percent, 100)

    def test_unwatched_time_is_named_rather_than_counted_either_way(self):
        studied = Studied(worked_ms=10 * MINUTE_MS, watched_ms=10 * MINUTE_MS,
                          focus_elapsed_ms=25 * MINUTE_MS)
        self.assertEqual(studied.unwatched_ms, 15 * MINUTE_MS)
        self.assertIn("15 min not watched", studied.describe())

    def test_a_few_seconds_of_slop_is_not_worth_mentioning(self):
        studied = Studied(worked_ms=1_000, watched_ms=20_000, focus_elapsed_ms=25_000)
        self.assertNotIn("not watched", studied.describe())

    def test_watching_more_than_elapsed_is_not_negative_unwatched_time(self):
        studied = Studied(worked_ms=0, watched_ms=5_000, focus_elapsed_ms=1_000)
        self.assertEqual(studied.unwatched_ms, 0)

    def test_building_it_from_a_record_and_the_wall_time_in_blocks(self):
        record = Record(start_wall_ms=1, worked_ms=20 * MINUTE_MS, watched_ms=25 * MINUTE_MS)
        studied = studied_for(record, 25 * MINUTE_MS)
        self.assertEqual(studied.focus_elapsed_ms, 25 * MINUTE_MS)
        self.assertEqual(studied.percent, 80)

    def test_the_denominator_is_the_clock_and_not_the_effort(self):
        """
        The one that would have gone unnoticed. The effort clock advances by
        exactly the work credited, so a badge that derived its denominator
        from the plan and the effort would read one hundred per cent for
        every session for ever: twenty minutes of work out of twenty minutes
        of effort. The wall time those twenty minutes took is the only
        comparison worth drawing, and it is a number nothing but the clock
        can supply.
        """
        record = Record(start_wall_ms=1, worked_ms=20 * MINUTE_MS, watched_ms=20 * MINUTE_MS)
        plan = FocusSettings(focus_blocks_per_set=2).build_plan()
        effort = 20 * MINUTE_MS

        derived = studied_for(record, focus_elapsed_ms(plan, effort))
        self.assertEqual(derived.percent, 100)

        # Forty eight minutes of clock bought those twenty minutes of work.
        measured = studied_for(record, 48 * MINUTE_MS)
        self.assertEqual(measured.percent, 42)

    def test_no_record_yet_is_zero_rather_than_an_error(self):
        self.assertEqual(studied_for(None, 60_000).worked_ms, 0)


if __name__ == "__main__":
    unittest.main()
