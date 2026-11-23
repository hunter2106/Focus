"""
Tests for the session arithmetic.

These numbers are not arbitrary: they are what the Kotlin in
android/.../core/FocusPlan.kt produces for the same settings. The phone and
the PC enforce one session from the same two facts, so if these shapes ever
drift apart the two devices will disagree about when a break starts, and
nothing else in either codebase would notice.
"""

import unittest

from focus.core.plan import (
    MINUTE_MS,
    FocusPlan,
    FocusSettings,
    Phase,
    PhaseKind,
    Session,
    SessionStart,
    adopt,
    elapsed_ms,
)

F, S, L = PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.LONG_BREAK


class PlanShape(unittest.TestCase):
    def test_the_default_plan_matches_the_kotlin(self):
        plan = FocusSettings().build_plan()
        self.assertEqual([p.kind for p in plan.phases], [F, S, F, S, F, S, F])
        self.assertEqual(plan.total_ms, 115 * MINUTE_MS)
        self.assertEqual(plan.focus_ms, 100 * MINUTE_MS)

    def test_a_session_ends_on_focus_not_on_a_break(self):
        # Finishing the plan should mean the work is done, not that a break is
        # over, so there is never a trailing break to sit through.
        for sets in range(1, 4):
            for blocks in range(1, 5):
                plan = FocusSettings(sets=sets, focus_blocks_per_set=blocks).build_plan()
                with self.subTest(sets=sets, blocks=blocks):
                    self.assertIs(plan.phases[-1].kind, F)

    def test_two_sets_are_joined_by_one_long_break(self):
        plan = FocusSettings(sets=2).build_plan()
        self.assertEqual(
            [p.kind for p in plan.phases],
            [F, S, F, S, F, S, F, L, F, S, F, S, F, S, F],
        )
        self.assertEqual(len(plan.phases), 15)
        self.assertEqual(plan.total_ms, 245 * MINUTE_MS)
        self.assertEqual([p.kind for p in plan.phases].count(L), 1)

    def test_a_single_block_is_just_one_focus_phase(self):
        plan = FocusSettings(focus_blocks_per_set=1).build_plan()
        self.assertEqual([p.kind for p in plan.phases], [F])

    def test_a_plan_needs_a_phase(self):
        with self.assertRaises(ValueError):
            FocusPlan(())

    def test_a_phase_cannot_be_empty(self):
        with self.assertRaises(ValueError):
            Phase(F, 0)


class Clamping(unittest.TestCase):
    def test_values_out_of_range_are_pulled_in_not_rejected(self):
        wild = FocusSettings(
            focus_minutes=1, short_break_minutes=0, long_break_minutes=999,
            focus_blocks_per_set=0, sets=99,
        ).sanitized()
        self.assertEqual(wild.focus_minutes, 5)
        self.assertEqual(wild.short_break_minutes, 1)
        self.assertEqual(wild.long_break_minutes, 120)
        self.assertEqual(wild.focus_blocks_per_set, 1)
        self.assertEqual(wild.sets, 6)

    def test_no_setting_can_produce_a_zero_length_phase(self):
        plan = FocusSettings(focus_minutes=0, short_break_minutes=0, sets=0).build_plan()
        for phase in plan.phases:
            self.assertGreater(phase.duration_ms, 0)

    def test_settings_survive_a_round_trip(self):
        original = FocusSettings(focus_minutes=50, sets=2)
        self.assertEqual(FocusSettings.from_dict(original.to_dict()), original)

    def test_an_unknown_field_falls_back_to_the_default(self):
        self.assertEqual(FocusSettings.from_dict({}), FocusSettings())


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.plan = FocusSettings().build_plan()

    def test_the_session_starts_in_focus(self):
        snapshot = self.plan.snapshot_at(0)
        self.assertIsNotNone(snapshot)
        self.assertIs(snapshot.kind, F)
        self.assertEqual(snapshot.index, 0)
        self.assertEqual(snapshot.remaining_ms, 25 * MINUTE_MS)
        self.assertEqual(snapshot.human_index, 1)

    def test_the_last_millisecond_of_a_phase_is_still_that_phase(self):
        snapshot = self.plan.snapshot_at(25 * MINUTE_MS - 1)
        self.assertIs(snapshot.kind, F)
        self.assertEqual(snapshot.index, 0)
        self.assertEqual(snapshot.remaining_ms, 1)

    def test_the_boundary_itself_belongs_to_the_next_phase(self):
        snapshot = self.plan.snapshot_at(25 * MINUTE_MS)
        self.assertIs(snapshot.kind, S)
        self.assertEqual(snapshot.index, 1)
        self.assertEqual(snapshot.elapsed_in_phase_ms, 0)

    def test_past_the_end_is_none_and_none_means_finished(self):
        self.assertIsNone(self.plan.snapshot_at(self.plan.total_ms))
        self.assertIsNone(self.plan.snapshot_at(self.plan.total_ms + 1))
        self.assertIsNone(self.plan.next_boundary_ms(self.plan.total_ms))

    def test_a_clock_that_moves_backwards_reads_as_the_start(self):
        snapshot = self.plan.snapshot_at(-5_000)
        self.assertIs(snapshot.kind, F)
        self.assertEqual(snapshot.elapsed_in_phase_ms, 0)

    def test_the_next_boundary_is_the_only_thing_a_timer_needs(self):
        self.assertEqual(self.plan.next_boundary_ms(0), 25 * MINUTE_MS)
        self.assertEqual(self.plan.next_boundary_ms(25 * MINUTE_MS), 30 * MINUTE_MS)
        self.assertEqual(self.plan.next_boundary_ms(29 * MINUTE_MS), 30 * MINUTE_MS)

    def test_every_boundary_is_reachable_by_walking_the_plan(self):
        at = 0
        seen = []
        while True:
            boundary = self.plan.next_boundary_ms(at)
            if boundary is None:
                break
            seen.append(boundary)
            at = boundary
        self.assertEqual(seen[-1], self.plan.total_ms)
        self.assertEqual(len(seen), len(self.plan.phases))

    def test_progress_runs_from_zero_to_one_within_a_phase(self):
        self.assertEqual(self.plan.snapshot_at(0).fraction_done, 0.0)
        self.assertAlmostEqual(
            self.plan.snapshot_at(int(12.5 * MINUTE_MS)).fraction_done, 0.5, places=6
        )


class TamperResistance(unittest.TestCase):
    def test_boot_time_is_preferred_over_the_wall_clock(self):
        start = SessionStart(wall_ms=1_000_000, boot_ms=50_000)
        # The wall clock has been wound forward an hour, boot time has not.
        self.assertEqual(
            elapsed_ms(start, now_wall_ms=1_000_000 + 3_600_000, now_boot_ms=50_000 + 60_000),
            60_000,
        )

    def test_winding_the_clock_forward_does_not_end_a_focus_phase(self):
        session = Session(FocusSettings(), SessionStart(wall_ms=0, boot_ms=0))
        honest = session.snapshot(now_wall_ms=60_000, now_boot_ms=60_000)
        cheated = session.snapshot(now_wall_ms=99_000_000, now_boot_ms=60_000)
        self.assertEqual(honest, cheated)
        self.assertIs(cheated.kind, F)

    def test_after_a_reboot_the_wall_clock_takes_over(self):
        start = SessionStart(wall_ms=1_000_000, boot_ms=900_000)
        # Boot time has gone backwards, which can only mean a reboot.
        self.assertEqual(
            elapsed_ms(start, now_wall_ms=1_000_000 + 120_000, now_boot_ms=4_000),
            120_000,
        )

    def test_elapsed_time_is_never_negative(self):
        start = SessionStart(wall_ms=1_000_000, boot_ms=900_000)
        self.assertEqual(elapsed_ms(start, now_wall_ms=0, now_boot_ms=1_000), 0)


class Adoption(unittest.TestCase):
    def test_a_session_adopted_ten_minutes_in_is_ten_minutes_in(self):
        ten_minutes = 10 * MINUTE_MS
        start = adopt(start_wall_ms=1_000_000, now_wall_ms=1_000_000 + ten_minutes,
                      now_boot_ms=777_000)
        self.assertEqual(
            elapsed_ms(start, now_wall_ms=1_000_000 + ten_minutes, now_boot_ms=777_000),
            ten_minutes,
        )

    def test_the_adopting_device_lands_in_the_same_phase_as_the_other_one(self):
        # The phone starts a session. Only the wall clock can cross the wire,
        # because boot times are local and unrelated, so this is the check that
        # the two devices agree about which phase is running.
        settings = FocusSettings()
        phone = Session(settings, SessionStart(wall_ms=1_700_000_000_000, boot_ms=12_345))
        # 27 minutes in, which is inside the first short break rather than on
        # a boundary, where either side of the join would be a valid answer.
        age = 27 * MINUTE_MS
        now_wall = 1_700_000_000_000 + age
        pc = Session(settings, adopt(phone.start.wall_ms, now_wall, now_boot_ms=98_765_000))
        self.assertEqual(
            pc.snapshot(now_wall, 98_765_000),
            phone.snapshot(now_wall, 12_345 + age),
        )
        self.assertIs(pc.snapshot(now_wall, 98_765_000).kind, S)
        self.assertEqual(pc.snapshot(now_wall, 98_765_000).remaining_ms, 3 * MINUTE_MS)

    def test_adopting_a_session_that_just_started_reads_as_zero(self):
        start = adopt(start_wall_ms=5_000_000, now_wall_ms=5_000_000, now_boot_ms=4_000)
        self.assertEqual(elapsed_ms(start, 5_000_000, 4_000), 0)

    def test_a_start_time_in_the_future_does_not_run_the_session_backwards(self):
        start = adopt(start_wall_ms=9_000_000, now_wall_ms=5_000_000, now_boot_ms=4_000)
        self.assertEqual(elapsed_ms(start, 5_000_000, 4_000), 0)


if __name__ == "__main__":
    unittest.main()
