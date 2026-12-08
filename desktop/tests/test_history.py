"""
Tests for the day by day chart.

Three things here are worth more than the rest, because they are the ones a
reasonable implementation gets wrong:

    the gap day        a day you did not work must be a bar of zero and not
                       an absent bar, or the chart closes the gap and the
                       streak counted from it is a lie.
    the day in flight  the last bar is today, and today has usually not met
                       a six hour goal yet. Counting it as a miss shows a
                       streak of zero every morning.
    the derived edge   three hours is not a setting. It is half of six, and
                       moving the goal has to move the colour under it.

Each of those has a test that fails if the shortcut is taken.
"""

import unittest

from focus.core.activity import Record
from focus.core.history import (
    DAY_MS,
    MONTH_DAYS,
    PARTIAL_SHARE,
    WEEK_DAYS,
    DayBar,
    DayState,
    History,
    bars_for,
    current_streak,
    history_for,
    longest_streak,
    state_for,
    window,
)

MINUTE = 60_000
HOUR = 60 * MINUTE

#: A Monday midnight, so that a seven day window ends on a Sunday and nothing
#: in the arithmetic can accidentally depend on which day of the week it is.
TODAY = 1796169600000

GOAL_MINUTES = 360
GOAL_MS = GOAL_MINUTES * MINUTE


def days(count: int = WEEK_DAYS, newest: int = TODAY) -> tuple[int, ...]:
    return window(newest, count)


def bar(worked_ms: int, goal_ms: int = GOAL_MS, at: int = TODAY) -> DayBar:
    return DayBar(day_start_wall_ms=at, worked_ms=worked_ms, goal_ms=goal_ms)


def run(states: str, goal_ms: int = GOAL_MS) -> tuple[DayBar, ...]:
    """
    Bars from a shorthand, so a streak case reads as the thing it describes.

    "mm.m" is met, met, missed, met. The letters are the only input that
    matters to a streak, and spelling them out as records would bury the case
    being tested under six lines of setup.
    """
    amounts = {"m": goal_ms, ".": 0, "p": int(goal_ms * PARTIAL_SHARE)}
    starts = days(len(states))
    return tuple(
        DayBar(day_start_wall_ms=start, worked_ms=amounts[letter], goal_ms=goal_ms)
        for start, letter in zip(starts, states)
    )


class WhichColourADayGets(unittest.TestCase):
    def test_exactly_the_goal_is_met(self):
        self.assertIs(DayState.MET, state_for(GOAL_MS, GOAL_MS))

    def test_one_millisecond_short_is_not(self):
        self.assertIs(DayState.PARTIAL, state_for(GOAL_MS - 1, GOAL_MS))

    def test_exactly_half_the_goal_is_partial(self):
        self.assertIs(DayState.PARTIAL, state_for(GOAL_MS // 2, GOAL_MS))

    def test_one_millisecond_under_half_is_missed(self):
        self.assertIs(DayState.MISSED, state_for(GOAL_MS // 2 - 1, GOAL_MS))

    def test_nothing_worked_is_missed(self):
        self.assertIs(DayState.MISSED, state_for(0, GOAL_MS))

    def test_more_than_the_goal_is_still_met(self):
        self.assertIs(DayState.MET, state_for(12 * HOUR, GOAL_MS))

    def test_no_goal_means_nothing_is_ever_met(self):
        # Rather than everything being met by dividing by zero. A chart that
        # says you hit a target you never set is worse than one saying nothing.
        for worked in (0, HOUR, 20 * HOUR):
            self.assertIs(DayState.MISSED, state_for(worked, 0))
            self.assertIs(DayState.MISSED, state_for(worked, -1))


class TheThreeHourEdgeIsHalfTheGoalAndNotAThing(unittest.TestCase):
    """
    The asked-for colours were six hours and three. This is the test that
    says the second one is not written down anywhere.
    """

    def test_at_the_asked_for_goal_the_edges_are_six_hours_and_three(self):
        self.assertIs(DayState.MET, state_for(6 * HOUR, GOAL_MS))
        self.assertIs(DayState.PARTIAL, state_for(3 * HOUR, GOAL_MS))
        self.assertIs(DayState.MISSED, state_for(3 * HOUR - 1, GOAL_MS))

    def test_a_four_hour_goal_moves_the_orange_edge_to_two(self):
        # The negative control for a hardcoded three hours. An implementation
        # with 3 * HOUR written in it passes the test above and fails here.
        goal = 4 * HOUR
        self.assertIs(DayState.PARTIAL, state_for(2 * HOUR, goal))
        self.assertIs(DayState.MISSED, state_for(2 * HOUR - 1, goal))
        # And three hours against a four hour goal is partial, not met.
        self.assertIs(DayState.PARTIAL, state_for(3 * HOUR, goal))

    def test_a_ten_hour_goal_moves_it_to_five(self):
        goal = 10 * HOUR
        self.assertIs(DayState.PARTIAL, state_for(5 * HOUR, goal))
        self.assertIs(DayState.MISSED, state_for(5 * HOUR - 1, goal))
        # Three hours, which the old wording called orange, is red here.
        self.assertIs(DayState.MISSED, state_for(3 * HOUR, goal))

    def test_the_goal_comes_from_your_config_and_is_clamped(self):
        # Not from a constant in the chart. 360 is what tasks.py already
        # defaults to, which is why the asked-for line is at six hours.
        self.assertEqual(GOAL_MS, history_for((), days(), GOAL_MINUTES).goal_ms)
        self.assertEqual(8 * HOUR, history_for((), days(), 480).goal_ms)
        # Nonsense in a config file cannot produce a chart whose colours
        # mean nothing.
        self.assertGreater(history_for((), days(), -5).goal_ms, 0)
        self.assertGreater(history_for((), days(), 0).goal_ms, 0)


class HowTallTheBarIs(unittest.TestCase):
    def test_nothing_is_flat_and_the_goal_is_full(self):
        self.assertEqual(0.0, bar(0).share)
        self.assertEqual(1.0, bar(GOAL_MS).share)

    def test_half_the_goal_is_half_the_bar(self):
        self.assertAlmostEqual(0.5, bar(GOAL_MS // 2).share, places=5)

    def test_a_long_day_fills_the_bar_rather_than_overflowing_it(self):
        self.assertEqual(1.0, bar(20 * HOUR).share)

    def test_but_the_figure_itself_is_not_clamped(self):
        # The bar is capped for drawing. The number still says ten hours,
        # because that is what you did.
        self.assertEqual(10 * HOUR, bar(10 * HOUR).worked_ms)
        self.assertIn("10 h", bar(10 * HOUR).worked)

    def test_no_goal_leaves_every_bar_flat_rather_than_dividing_by_zero(self):
        self.assertEqual(0.0, bar(5 * HOUR, goal_ms=0).share)


class ADayYouDidNotWorkIsStillADay(unittest.TestCase):
    def test_every_day_in_the_window_gets_a_bar(self):
        starts = days(WEEK_DAYS)
        bars = bars_for([Record(start_wall_ms=starts[0], worked_ms=HOUR)], starts, GOAL_MS)
        self.assertEqual(WEEK_DAYS, len(bars))

    def test_the_bars_are_in_the_order_the_days_were_given(self):
        starts = days(WEEK_DAYS)
        bars = bars_for((), starts, GOAL_MS)
        self.assertEqual(list(starts), [b.day_start_wall_ms for b in bars])

    def test_a_gap_day_is_a_bar_of_zero_and_not_a_missing_bar(self):
        # The whole point. Worked Monday and Wednesday, nothing Tuesday.
        starts = days(3)
        bars = bars_for(
            [
                Record(start_wall_ms=starts[0], worked_ms=7 * HOUR),
                Record(start_wall_ms=starts[2], worked_ms=7 * HOUR),
            ],
            starts,
            GOAL_MS,
        )
        self.assertEqual([7 * HOUR, 0, 7 * HOUR], [b.worked_ms for b in bars])

    def test_and_that_gap_breaks_the_streak(self):
        # The negative control for dropping empty days. An implementation
        # that left Tuesday out would see two consecutive met days here and
        # report a streak of two.
        starts = days(3)
        bars = bars_for(
            [
                Record(start_wall_ms=starts[0], worked_ms=7 * HOUR),
                Record(start_wall_ms=starts[2], worked_ms=7 * HOUR),
            ],
            starts,
            GOAL_MS,
        )
        self.assertEqual(1, longest_streak(bars))
        self.assertEqual(1, current_streak(bars))

    def test_no_days_asked_for_means_no_bars(self):
        self.assertEqual((), bars_for([Record(start_wall_ms=TODAY, worked_ms=HOUR)], (), GOAL_MS))


class WhichDayARecordLandsOn(unittest.TestCase):
    def test_several_sessions_in_one_day_add_up(self):
        starts = days(1)
        bars = bars_for(
            [
                Record(start_wall_ms=starts[0] + HOUR, worked_ms=2 * HOUR, watched_ms=3 * HOUR),
                Record(start_wall_ms=starts[0] + 5 * HOUR, worked_ms=HOUR, watched_ms=HOUR),
            ],
            starts,
            GOAL_MS,
        )
        self.assertEqual(3 * HOUR, bars[0].worked_ms)
        self.assertEqual(4 * HOUR, bars[0].watched_ms)

    def test_a_record_at_the_first_instant_of_the_window_is_in(self):
        starts = days(2)
        bars = bars_for([Record(start_wall_ms=starts[0], worked_ms=HOUR)], starts, GOAL_MS)
        self.assertEqual(HOUR, bars[0].worked_ms)

    def test_a_record_one_millisecond_before_it_is_out(self):
        starts = days(2)
        bars = bars_for([Record(start_wall_ms=starts[0] - 1, worked_ms=HOUR)], starts, GOAL_MS)
        self.assertEqual(0, sum(b.worked_ms for b in bars))

    def test_work_late_on_the_last_day_still_counts(self):
        # The last day runs to the end of its own day, not to the next start
        # in the sequence. A session begun at half past eleven tonight is
        # today's work, which is how anyone describes a night's work and what
        # tracking.py already decided for the day total.
        starts = days(2)
        late = starts[-1] + DAY_MS - MINUTE
        bars = bars_for([Record(start_wall_ms=late, worked_ms=HOUR)], starts, GOAL_MS)
        self.assertEqual(HOUR, bars[-1].worked_ms)

    def test_tomorrow_does_not(self):
        starts = days(2)
        bars = bars_for([Record(start_wall_ms=starts[-1] + DAY_MS, worked_ms=HOUR)], starts, GOAL_MS)
        self.assertEqual(0, sum(b.worked_ms for b in bars))

    def test_a_record_far_in_the_past_is_ignored_rather_than_folded_in(self):
        starts = days(WEEK_DAYS)
        old = Record(start_wall_ms=starts[0] - 400 * DAY_MS, worked_ms=20 * HOUR)
        bars = bars_for([old], starts, GOAL_MS)
        self.assertEqual(0, sum(b.worked_ms for b in bars))

    def test_negative_figures_in_a_record_cannot_pull_a_day_below_zero(self):
        starts = days(1)
        bars = bars_for(
            [Record(start_wall_ms=starts[0], worked_ms=-5 * HOUR, watched_ms=-1)],
            starts,
            GOAL_MS,
        )
        self.assertEqual(0, bars[0].worked_ms)
        self.assertEqual(0, bars[0].watched_ms)


class TheDayInFlight(unittest.TestCase):
    """
    The last bar is today. A six hour goal is rarely met by breakfast.
    """

    def test_today_not_finished_does_not_zero_a_run_of_good_days(self):
        self.assertEqual(3, current_streak(run("mmm.")))

    def test_today_finished_joins_the_run(self):
        self.assertEqual(4, current_streak(run("mmmm")))

    def test_a_miss_before_today_still_ends_it(self):
        # Passed over, not forgiven. Yesterday was missed, so whatever came
        # before yesterday is not a current streak.
        self.assertEqual(0, current_streak(run("mmm..")))

    def test_yesterday_alone_counts_while_today_is_in_flight(self):
        self.assertEqual(1, current_streak(run("..m.")))

    def test_a_partial_day_is_not_a_streak_day(self):
        # Orange is not green. This is the negative control for a streak
        # written against "did any work" rather than "met the goal".
        self.assertEqual(0, current_streak(run("ppp")))
        self.assertEqual(0, longest_streak(run("ppp")))

    def test_no_days_at_all(self):
        self.assertEqual(0, current_streak(()))
        self.assertEqual(0, longest_streak(()))

    def test_one_day_either_way(self):
        self.assertEqual(1, current_streak(run("m")))
        self.assertEqual(0, current_streak(run(".")))


class TheLongestRunAnywhere(unittest.TestCase):
    def test_it_finds_a_run_in_the_middle(self):
        self.assertEqual(3, longest_streak(run(".mmm.")))

    def test_it_is_the_longest_and_not_the_last(self):
        self.assertEqual(3, longest_streak(run("mmm.m")))

    def test_it_does_not_count_today_twice(self):
        bars = run("mmmm")
        self.assertEqual(4, longest_streak(bars))
        self.assertEqual(4, current_streak(bars))

    def test_every_day_met(self):
        self.assertEqual(WEEK_DAYS, longest_streak(run("m" * WEEK_DAYS)))


class TheFiguresBesideTheChart(unittest.TestCase):
    def worked(self, *hours: float, goal_minutes: int = GOAL_MINUTES) -> History:
        starts = days(len(hours))
        records = [
            Record(start_wall_ms=start, worked_ms=int(h * HOUR), watched_ms=int(h * HOUR) + MINUTE)
            for start, h in zip(starts, hours)
            if h > 0
        ]
        return history_for(records, starts, goal_minutes)

    def test_the_total_is_the_sum(self):
        self.assertEqual(10 * HOUR, self.worked(6, 4).total_ms)

    def test_the_average_counts_the_days_you_did_nothing(self):
        # Two days of six hours across four days is three a day, not six.
        # An average over only working days answers a different question and
        # flatters a week with days off in it.
        self.assertEqual(3 * HOUR, self.worked(6, 0, 6, 0).average_ms)

    def test_the_weekly_average_matches_the_total_over_exactly_a_week(self):
        # They are the same sum stated twice, so they must not differ by a
        # minute of rounding.
        history = self.worked(*([6] * WEEK_DAYS))
        self.assertEqual(history.total_ms, history.weekly_average_ms)

    def test_the_weekly_average_scales_a_longer_window(self):
        history = self.worked(*([3] * 14))
        self.assertEqual(21 * HOUR, history.weekly_average_ms)

    def test_days_met_counts_only_green(self):
        self.assertEqual(2, self.worked(6, 3, 7, 1, 0).days_met)

    def test_the_best_day(self):
        self.assertEqual(7 * HOUR, self.worked(6, 3, 7, 1).best_ms)

    def test_an_empty_window_has_no_figures_and_does_not_divide_by_zero(self):
        empty = History(bars=(), goal_ms=GOAL_MS)
        self.assertEqual(0, empty.total_ms)
        self.assertEqual(0, empty.average_ms)
        self.assertEqual(0, empty.weekly_average_ms)
        self.assertEqual(0, empty.best_ms)
        self.assertEqual(0, empty.days)

    def test_watched_time_is_carried_through(self):
        self.assertEqual(2 * HOUR + 2 * MINUTE, self.worked(1, 1).watched_ms)


class ThisWeekAgainstLast(unittest.TestCase):
    def history(self, *hours: float) -> History:
        starts = days(len(hours))
        records = [
            Record(start_wall_ms=start, worked_ms=int(h * HOUR))
            for start, h in zip(starts, hours)
            if h > 0
        ]
        return history_for(records, starts, GOAL_MINUTES)

    def test_the_week_is_the_last_seven_days(self):
        # Fourteen days, one hour each in the first week and two in the
        # second. The week figure must not be the whole fortnight.
        history = self.history(*([1] * 7 + [2] * 7))
        self.assertEqual(14 * HOUR, history.week_ms)
        self.assertEqual(7 * HOUR, history.previous_week_ms)
        self.assertEqual(7 * HOUR, history.week_change_ms)

    def test_a_short_window_reports_no_previous_week(self):
        # Zero rather than a partial sum. Comparing this week against four
        # days of last week reports a fall that did not happen.
        history = self.history(*([2] * WEEK_DAYS))
        self.assertEqual(0, history.previous_week_ms)
        self.assertEqual(0, history.week_change_ms)

    def test_one_day_short_of_a_fortnight_is_still_not_comparable(self):
        history = self.history(*([2] * 13))
        self.assertEqual(0, history.previous_week_ms)

    def test_a_worse_week_is_a_negative_change(self):
        history = self.history(*([3] * 7 + [1] * 7))
        self.assertLess(history.week_change_ms, 0)

    def test_a_month_window_compares_only_the_two_most_recent_weeks(self):
        history = self.history(*([5] * 16 + [1] * 7 + [2] * 7))
        self.assertEqual(14 * HOUR, history.week_ms)
        self.assertEqual(7 * HOUR, history.previous_week_ms)


class TheWordsBesideTheChart(unittest.TestCase):
    def history(self, *hours: float, goal_minutes: int = GOAL_MINUTES) -> History:
        starts = days(len(hours))
        records = [
            Record(start_wall_ms=start, worked_ms=int(h * HOUR))
            for start, h in zip(starts, hours)
            if h > 0
        ]
        return history_for(records, starts, goal_minutes)

    def test_one_day_met_is_not_called_days(self):
        self.assertIn("1 of 7 day", self.history(6, 0, 0, 0, 0, 0, 0).describe_goal())
        self.assertNotIn("1 days", self.history(6, 0, 0, 0, 0, 0, 0).describe_goal())

    def test_two_days_met_is(self):
        self.assertIn("2 of 7 days", self.history(6, 6, 0, 0, 0, 0, 0).describe_goal())

    def test_one_day_of_streak_is_not_called_days(self):
        self.assertIn("1 day running", self.history(6).describe_streak())

    def test_no_streak_and_no_best_says_so_once(self):
        self.assertEqual("No streak yet", self.history(1, 1).describe_streak())

    def test_a_broken_streak_still_names_the_best(self):
        text = self.history(6, 6, 6, 0, 0).describe_streak()
        self.assertIn("No streak", text)
        self.assertIn("best 3", text)

    def test_a_running_streak_shorter_than_the_best_names_both(self):
        text = self.history(6, 6, 6, 0, 6, 0).describe_streak()
        self.assertIn("1 day running", text)
        self.assertIn("best 3", text)

    def test_a_running_streak_that_is_the_best_does_not_repeat_itself(self):
        text = self.history(6, 6, 6).describe_streak()
        self.assertIn("3 days running", text)
        self.assertNotIn("best", text)

    def test_the_week_is_worded_up_or_down_rather_than_signed(self):
        # A bare minus beside a figure reads as the figure being negative.
        better = self.history(*([1] * 7 + [3] * 7)).describe_week()
        worse = self.history(*([3] * 7 + [1] * 7)).describe_week()
        self.assertIn("up", better)
        self.assertIn("down", worse)
        self.assertNotIn("-", worse)

    def test_a_week_with_nothing_to_compare_just_says_the_week(self):
        text = self.history(*([2] * 7)).describe_week()
        self.assertIn("this week", text)
        self.assertNotIn("up", text)
        self.assertNotIn("down", text)

    def test_nothing_tracked_says_so_rather_than_zero(self):
        self.assertEqual("Nothing tracked yet", History(bars=(), goal_ms=GOAL_MS).describe_total())

    def test_the_average_names_both_rates(self):
        text = self.history(*([6] * 7)).describe_average()
        self.assertIn("a day", text)
        self.assertIn("a week", text)


class SittingAgainstWorking(unittest.TestCase):
    """
    The gap the chart could not show.

    worked is the part of a block your hands were moving; watched is the part
    something was looking. A bar drawn from worked alone says you did three
    hours and will not say whether that took three hours or nine, which is
    exactly the question "am I being effective" asks.
    """

    def bar(self, worked_hours, watched_hours, goal_hours=6):
        return DayBar(
            day_start_wall_ms=0,
            worked_ms=int(worked_hours * HOUR),
            watched_ms=int(watched_hours * HOUR),
            goal_ms=int(goal_hours * HOUR),
        )

    def history(self, pairs, goal_hours=6):
        bars = tuple(
            DayBar(
                day_start_wall_ms=index * DAY_MS,
                worked_ms=int(worked * HOUR),
                watched_ms=int(watched * HOUR),
                goal_ms=int(goal_hours * HOUR),
            )
            for index, (worked, watched) in enumerate(pairs)
        )
        return History(bars=bars, goal_ms=int(goal_hours * HOUR))

    def test_the_gap_is_the_watching_you_did_not_work_through(self):
        self.assertEqual(7 * HOUR, self.bar(2, 9).idle_ms)

    def test_a_day_you_worked_every_watched_minute_has_no_gap(self):
        self.assertEqual(0, self.bar(5, 5).idle_ms)

    def test_a_day_nobody_watched_has_no_gap_rather_than_a_negative_one(self):
        # Not a day you idled through. Nothing was there to say either way.
        self.assertEqual(0, self.bar(0, 0).idle_ms)

    def test_and_a_figure_that_came_back_wrong_cannot_draw_downwards(self):
        # worked cannot exceed watched by arithmetic, but these survive a
        # file and a wire, and a negative gap is a bar growing out of the
        # bottom of the chart.
        self.assertEqual(0, self.bar(9, 2).idle_ms)

    def test_the_share_is_worked_over_watched(self):
        self.assertEqual(50, self.bar(4, 8).effective_percent)

    def test_rounded_half_up_so_both_devices_say_the_same_number(self):
        # 3 of 8 is 37.5%. Python rounds half to even and gives 38 only by
        # accident of the next bit; Java rounds half up. Written out, both
        # say 38.
        self.assertEqual(38, self.bar(3, 8).effective_percent)

    def test_nothing_watched_is_unknown_and_not_nought_percent(self):
        self.assertIsNone(self.bar(0, 0).effective_percent)

    def test_but_watched_and_not_worked_really_is_nought_percent(self):
        self.assertEqual(0, self.bar(0, 7).effective_percent)

    def test_the_backdrop_is_drawn_on_the_chart_s_own_scale(self):
        history = self.history([(2, 9)])
        bar = history.bars[0]
        self.assertAlmostEqual(
            9 * HOUR / history.scale_ms, bar.watched_height(history.scale_ms)
        )
        self.assertGreater(
            bar.watched_height(history.scale_ms), bar.height(history.scale_ms)
        )

    def test_the_scale_makes_room_for_the_tallest_backdrop(self):
        # Nine hours sat against a six hour goal and a two hour day. Without
        # the busiest day in the scale the backdrop is clipped flat at the
        # ceiling, which reads as a short day rather than a long one.
        history = self.history([(2, 9)])
        self.assertEqual(9 * HOUR, history.busiest_ms)
        self.assertLess(history.bars[0].watched_height(history.scale_ms), 1.0)
        self.assertGreater(history.bars[0].watched_height(history.scale_ms), 0.85)

    def test_a_window_adds_its_gaps_day_by_day(self):
        history = self.history([(2, 9), (3, 4), (0, 0)])
        self.assertEqual(8 * HOUR, history.idle_ms)

    def test_one_impossible_day_cannot_pay_for_another_s_idling(self):
        # Summed in total rather than per day, a day whose worked somehow
        # exceeded its watched would cancel out a day of real sitting.
        history = self.history([(9, 2), (1, 8)])
        self.assertEqual(7 * HOUR, history.idle_ms)

    def test_the_window_s_share_is_its_worked_over_its_watched(self):
        history = self.history([(3, 6), (3, 6)])
        self.assertEqual(50, history.effective_percent)

    def test_a_window_nothing_watched_is_unknown(self):
        self.assertIsNone(self.history([(0, 0), (0, 0)]).effective_percent)


class TheWordsForTheGap(unittest.TestCase):
    def history(self, pairs, goal_hours=6):
        return SittingAgainstWorking().history(pairs, goal_hours)

    def test_it_leads_with_the_share_and_follows_with_the_waste(self):
        self.assertEqual(
            "22% effective · 7 h idle in focus blocks",
            self.history([(2, 9)]).describe_effort(),
        )

    def test_a_day_with_nothing_wasted_does_not_say_nought_seconds_idle(self):
        self.assertEqual("100% effective", self.history([(5, 5)]).describe_effort())

    def test_nothing_watched_says_so_rather_than_claiming_nought_percent(self):
        self.assertEqual(
            "Nothing watched yet", self.history([(0, 0)]).describe_effort()
        )

    def test_it_says_focus_blocks_rather_than_today(self):
        # Load bearing. Watched time is only credited inside a focus phase,
        # so this is not a claim about the hours of your day.
        self.assertIn("focus blocks", self.history([(2, 9)]).describe_effort())


class TheWindowOfDays(unittest.TestCase):
    def test_it_ends_on_the_day_given(self):
        self.assertEqual(TODAY, window(TODAY, WEEK_DAYS)[-1])

    def test_it_is_oldest_first(self):
        starts = window(TODAY, WEEK_DAYS)
        self.assertEqual(list(starts), sorted(starts))

    def test_the_days_are_contiguous(self):
        starts = window(TODAY, MONTH_DAYS)
        gaps = {b - a for a, b in zip(starts, starts[1:])}
        self.assertEqual({DAY_MS}, gaps)

    def test_it_is_as_long_as_asked(self):
        self.assertEqual(WEEK_DAYS, len(window(TODAY, WEEK_DAYS)))
        self.assertEqual(MONTH_DAYS, len(window(TODAY, MONTH_DAYS)))

    def test_a_nonsense_length_still_gives_one_day(self):
        # So that a bad setting cannot produce a chart with no bars, which
        # would read as "you have never worked".
        for count in (0, -1, -400):
            self.assertEqual(1, len(window(TODAY, count)))


class TheRealRecordsOnThisMachine(unittest.TestCase):
    """
    One test over the shape the store actually hands back, rather than over
    records built in a test. Record.from_dict is what reads the file, and a
    chart that works on constructed records and not on decoded ones would be
    green here and wrong on the machine.
    """

    def test_a_decoded_record_charts_the_same_as_a_built_one(self):
        starts = days(2)
        raw = {
            "start_wall_ms": starts[0],
            "task": "DSA",
            "worked_ms": 4 * HOUR,
            "watched_ms": 5 * HOUR,
            "by_task": {"DSA": 4 * HOUR},
        }
        decoded = bars_for([Record.from_dict(raw)], starts, GOAL_MS)
        built = bars_for(
            [Record(start_wall_ms=starts[0], worked_ms=4 * HOUR, watched_ms=5 * HOUR)],
            starts,
            GOAL_MS,
        )
        self.assertEqual(
            [(b.worked_ms, b.watched_ms, b.state) for b in built],
            [(b.worked_ms, b.watched_ms, b.state) for b in decoded],
        )


if __name__ == "__main__":
    unittest.main()


class HowTallToDrawIt(unittest.TestCase):
    """
    The scale, which is not the same as the share.

    The first drawing capped every bar at the goal line, so an eight hour day
    and a six hour one were the same height and the line could not be
    exceeded. A target you cannot beat is decoration.
    """

    def history(self, *hours, goal_minutes=GOAL_MINUTES):
        starts = days(len(hours))
        records = [
            Record(start_wall_ms=start + MINUTE, worked_ms=int(h * HOUR))
            for start, h in zip(starts, hours)
            if h > 0
        ]
        return history_for(records, starts, goal_minutes)

    def test_a_day_over_the_goal_is_drawn_taller_than_one_that_just_met_it(self):
        history = self.history(8, 6)
        tall, just = history.bars[0], history.bars[1]
        self.assertGreater(tall.height(history.scale_ms), just.height(history.scale_ms))
        # The negative control for the first drawing: share says they are
        # the same, which is correct for share and wrong for a bar.
        self.assertEqual(tall.share, just.share)

    def test_the_scale_is_the_goal_when_nothing_beat_it(self):
        history = self.history(3, 1)
        self.assertEqual(GOAL_MS + GOAL_MS // 10, history.scale_ms)

    def test_the_scale_grows_to_the_best_day_when_something_did(self):
        history = self.history(12, 1)
        self.assertEqual(12 * HOUR + (12 * HOUR) // 10, history.scale_ms)

    def test_the_tallest_bar_does_not_touch_the_ceiling(self):
        history = self.history(12, 1)
        self.assertLess(history.bars[0].height(history.scale_ms), 1.0)
        self.assertGreater(history.bars[0].height(history.scale_ms), 0.85)

    def test_the_goal_line_sits_below_the_top_when_a_day_beat_it(self):
        history = self.history(12, 1)
        self.assertLess(history.goal_height, 1.0)
        self.assertGreater(history.goal_height, 0.0)
        # And the bar that beat it is drawn above the line.
        self.assertGreater(history.bars[0].height(history.scale_ms), history.goal_height)

    def test_a_day_that_met_the_goal_exactly_sits_on_the_line(self):
        history = self.history(6, 1)
        self.assertAlmostEqual(
            history.goal_height, history.bars[0].height(history.scale_ms), places=6
        )

    def test_an_empty_chart_still_divides_by_something(self):
        history = History(bars=(), goal_ms=0)
        self.assertGreater(history.scale_ms, 0)
        self.assertEqual(0.0, history.goal_height)

    def test_a_bar_against_no_scale_is_flat_rather_than_an_error(self):
        self.assertEqual(0.0, bar(5 * HOUR).height(0))
