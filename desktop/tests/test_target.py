"""
Tests for turning a target length into a plan.

The numbers here are the ones the preset buttons will actually produce, so a
change in the search shows up as a change in what the buttons do rather than
as a passing test about an abstraction.
"""

import unittest

from focus.core.plan import BLOCKS_RANGE, MINUTE_MS, SETS_RANGE, FocusSettings
from focus.core.target import (
    CUSTOM_RANGE,
    PRESET_MINUTES,
    plan_for_target,
    preset_label,
)


class ThePresets(unittest.TestCase):
    def test_one_hour_is_two_blocks(self):
        plan = plan_for_target(60)
        self.assertEqual(plan.settings.focus_blocks_per_set, 2)
        self.assertEqual(plan.settings.sets, 1)
        self.assertEqual(plan.total_ms, 55 * MINUTE_MS)

    def test_two_hours_is_a_classic_pomodoro_set(self):
        plan = plan_for_target(120)
        self.assertEqual(plan.settings.focus_blocks_per_set, 4)
        self.assertEqual(plan.settings.sets, 1)
        self.assertEqual(plan.total_ms, 115 * MINUTE_MS)

    def test_four_hours_gets_a_long_break_in_the_middle(self):
        # The tie break earns its place here. Eight blocks straight through
        # and two sets of four are both five minutes from the target, and
        # only one of them lets you stop for fifteen minutes halfway.
        plan = plan_for_target(240)
        self.assertEqual(plan.settings.sets, 2)
        self.assertEqual(plan.settings.focus_blocks_per_set, 4)
        self.assertEqual(plan.total_ms, 245 * MINUTE_MS)

    def test_every_preset_lands_within_ten_minutes(self):
        for minutes in PRESET_MINUTES:
            with self.subTest(minutes=minutes):
                plan = plan_for_target(minutes)
                self.assertLessEqual(abs(plan.difference_ms), 10 * MINUTE_MS)

    def test_the_presets_are_the_ones_asked_for(self):
        self.assertEqual(PRESET_MINUTES, (60, 120, 240))


class ChoosingTheShape(unittest.TestCase):
    def test_it_never_changes_the_durations(self):
        # The length of a focus block is the thing being asked for. Stretching
        # it to make the arithmetic land exactly on the hour would be solving
        # a different problem.
        base = FocusSettings(focus_minutes=50, short_break_minutes=10, long_break_minutes=20)
        plan = plan_for_target(120, base)
        self.assertEqual(plan.settings.focus_minutes, 50)
        self.assertEqual(plan.settings.short_break_minutes, 10)
        self.assertEqual(plan.settings.long_break_minutes, 20)

    def test_it_stays_inside_what_the_settings_allow(self):
        for minutes in (1, 15, 60, 240, 600, 10_000):
            plan = plan_for_target(minutes)
            with self.subTest(minutes=minutes):
                self.assertGreaterEqual(plan.settings.focus_blocks_per_set, BLOCKS_RANGE[0])
                self.assertLessEqual(plan.settings.focus_blocks_per_set, BLOCKS_RANGE[1])
                self.assertGreaterEqual(plan.settings.sets, SETS_RANGE[0])
                self.assertLessEqual(plan.settings.sets, SETS_RANGE[1])

    def test_a_tiny_target_gets_the_smallest_real_plan(self):
        plan = plan_for_target(1)
        self.assertEqual(plan.settings.focus_blocks_per_set, 1)
        self.assertEqual(plan.settings.sets, 1)

    def test_a_target_longer_than_anything_possible_gets_the_longest(self):
        plan = plan_for_target(10_000)
        self.assertEqual(plan.settings.focus_blocks_per_set, BLOCKS_RANGE[1])
        self.assertEqual(plan.settings.sets, SETS_RANGE[1])

    def test_a_negative_target_does_not_crash(self):
        self.assertEqual(plan_for_target(-30).target_ms, 0)

    def test_the_answer_does_not_depend_on_search_order(self):
        # Two shapes equally far from the target must resolve the same way
        # every time, or the same button gives a different plan on different
        # days.
        for minutes in range(15, 300, 5):
            with self.subTest(minutes=minutes):
                first = plan_for_target(minutes).settings
                second = plan_for_target(minutes).settings
                self.assertEqual(first, second)

    def test_longer_targets_never_get_shorter_plans(self):
        previous = 0
        for minutes in range(30, 400, 10):
            total = plan_for_target(minutes).total_ms
            with self.subTest(minutes=minutes):
                self.assertGreaterEqual(total, previous)
            previous = total

    def test_the_difference_says_which_way_it_missed(self):
        self.assertLess(plan_for_target(60).difference_ms, 0)
        self.assertGreater(plan_for_target(240).difference_ms, 0)


class WhatItSays(unittest.TestCase):
    def test_a_single_set_reads_plainly(self):
        self.assertEqual(plan_for_target(120).describe(), "4 x 25 min, 1 h 55 min with breaks")

    def test_several_sets_say_so(self):
        self.assertIn("2 sets of 4 x 25 min", plan_for_target(240).describe())

    def test_one_block_per_set_is_spelled_out_rather_than_as_arithmetic(self):
        # "2 sets of 1 x 50 min" is arithmetic, not English.
        base = FocusSettings(focus_minutes=50, short_break_minutes=10)
        description = plan_for_target(120, base).describe()
        self.assertNotIn("sets of 1 x", description)
        self.assertIn("long breaks between", description)

    def test_the_labels_read_as_hours(self):
        self.assertEqual(preset_label(60), "1 hr")
        self.assertEqual(preset_label(120), "2 hrs")
        self.assertEqual(preset_label(240), "4 hrs")
        self.assertEqual(preset_label(90), "90 min")

    def test_a_custom_target_has_sensible_bounds(self):
        low, high = CUSTOM_RANGE
        self.assertLess(low, high)
        self.assertGreaterEqual(low, 15)
        # The longest plan the settings allow, so the slider cannot ask for
        # something the search can never reach.
        longest = plan_for_target(10_000).total_ms // MINUTE_MS
        self.assertLessEqual(high, longest + 60)
