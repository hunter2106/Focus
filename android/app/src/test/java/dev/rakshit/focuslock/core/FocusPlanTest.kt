package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FocusPlanTest {

    private val defaults = FocusSettings()

    @Test
    fun `default plan is four focus blocks separated by three short breaks`() {
        val plan = defaults.buildPlan()
        assertEquals(
            listOf(
                PhaseKind.FOCUS,
                PhaseKind.SHORT_BREAK,
                PhaseKind.FOCUS,
                PhaseKind.SHORT_BREAK,
                PhaseKind.FOCUS,
                PhaseKind.SHORT_BREAK,
                PhaseKind.FOCUS,
            ),
            plan.phases.map { it.kind },
        )
    }

    @Test
    fun `a session always ends on a focus block, never on a break`() {
        for (sets in FocusSettings.SETS_RANGE) {
            for (blocks in FocusSettings.BLOCKS_RANGE) {
                val plan = FocusSettings(sets = sets, focusBlocksPerSet = blocks).buildPlan()
                assertEquals(
                    "sets=$sets blocks=$blocks ended on a break",
                    PhaseKind.FOCUS,
                    plan.phases.last().kind,
                )
            }
        }
    }

    @Test
    fun `a long break closes every set except the last`() {
        val plan = FocusSettings(sets = 3, focusBlocksPerSet = 2).buildPlan()
        assertEquals(
            listOf(
                PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.FOCUS, PhaseKind.LONG_BREAK,
                PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.FOCUS, PhaseKind.LONG_BREAK,
                PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.FOCUS,
            ),
            plan.phases.map { it.kind },
        )
    }

    @Test
    fun `total and focus time add up`() {
        val plan = defaults.buildPlan()
        assertEquals((4 * 25 + 3 * 5) * MINUTE_MS, plan.totalMs)
        assertEquals(4 * 25 * MINUTE_MS, plan.focusMs)
    }

    @Test
    fun `the first millisecond is in the first phase`() {
        val snapshot = defaults.buildPlan().snapshotAt(0)!!
        assertEquals(0, snapshot.index)
        assertEquals(PhaseKind.FOCUS, snapshot.kind)
        assertEquals(25 * MINUTE_MS, snapshot.remainingMs)
        assertEquals(0f, snapshot.fractionDone, 0.0001f)
    }

    @Test
    fun `a phase boundary belongs to the phase that is starting`() {
        val plan = defaults.buildPlan()
        val focusMs = 25 * MINUTE_MS

        val lastMsOfFocus = plan.snapshotAt(focusMs - 1)!!
        assertEquals(PhaseKind.FOCUS, lastMsOfFocus.kind)
        assertEquals(0, lastMsOfFocus.index)

        val firstMsOfBreak = plan.snapshotAt(focusMs)!!
        assertEquals(PhaseKind.SHORT_BREAK, firstMsOfBreak.kind)
        assertEquals(1, firstMsOfBreak.index)
        assertEquals(0, firstMsOfBreak.elapsedInPhaseMs)
    }

    @Test
    fun `the plan is finished at exactly its total duration`() {
        val plan = defaults.buildPlan()
        assertTrue(plan.snapshotAt(plan.totalMs - 1) != null)
        assertNull(plan.snapshotAt(plan.totalMs))
        assertNull(plan.snapshotAt(plan.totalMs + 10 * MINUTE_MS))
    }

    @Test
    fun `a clock that moves backwards reads as the start, not as a crash`() {
        val snapshot = defaults.buildPlan().snapshotAt(-5_000)!!
        assertEquals(0, snapshot.index)
        assertEquals(0, snapshot.elapsedInPhaseMs)
    }

    @Test
    fun `the next boundary is where the running phase ends`() {
        val plan = defaults.buildPlan()
        val focusMs = 25 * MINUTE_MS
        assertEquals(focusMs, plan.nextBoundaryMs(0))
        assertEquals(focusMs, plan.nextBoundaryMs(focusMs - 1))
        assertEquals(focusMs + 5 * MINUTE_MS, plan.nextBoundaryMs(focusMs))
        assertNull(plan.nextBoundaryMs(plan.totalMs))
    }

    @Test
    fun `every boundary lands on a real phase change`() {
        val plan = FocusSettings(sets = 2, focusBlocksPerSet = 3).buildPlan()
        var elapsed = 0L
        var seen = 0
        while (true) {
            val boundary = plan.nextBoundaryMs(elapsed) ?: break
            val before = plan.snapshotAt(boundary - 1)!!
            val after = plan.snapshotAt(boundary)
            if (after != null) {
                assertEquals("boundary at $boundary did not advance the phase", before.index + 1, after.index)
            }
            elapsed = boundary
            seen++
        }
        assertEquals(plan.phases.size, seen)
    }

    @Test
    fun `out of range settings are clamped instead of producing a broken plan`() {
        val absurd = FocusSettings(
            focusMinutes = 0,
            shortBreakMinutes = -10,
            longBreakMinutes = 9_999,
            focusBlocksPerSet = 0,
            sets = 400,
        )
        val s = absurd.sanitized()
        assertEquals(FocusSettings.FOCUS_RANGE.first, s.focusMinutes)
        assertEquals(FocusSettings.SHORT_BREAK_RANGE.first, s.shortBreakMinutes)
        assertEquals(FocusSettings.LONG_BREAK_RANGE.last, s.longBreakMinutes)
        assertEquals(FocusSettings.BLOCKS_RANGE.first, s.focusBlocksPerSet)
        assertEquals(FocusSettings.SETS_RANGE.last, s.sets)

        // The real point: a nonsense settings object still builds a usable plan.
        val plan = absurd.buildPlan()
        assertTrue(plan.phases.all { it.durationMs > 0 })
    }
}

class ElapsedTimeTest {

    private val start = SessionStart(wallMs = 1_000_000L, realtimeMs = 50_000L)

    @Test
    fun `normal case counts from the monotonic clock`() {
        val elapsed = elapsedMs(start, nowWallMs = 1_060_000L, nowRealtimeMs = 110_000L)
        assertEquals(60_000L, elapsed)
    }

    @Test
    fun `winding the wall clock forward does not end a focus phase early`() {
        // The user jumps the system clock two hours ahead. Realtime is honest.
        val elapsed = elapsedMs(start, nowWallMs = 1_000_000L + 2 * 3_600_000L, nowRealtimeMs = 110_000L)
        assertEquals(60_000L, elapsed)
    }

    @Test
    fun `after a reboot the wall clock takes over`() {
        // Realtime restarted near zero, so it is below the recorded start.
        val elapsed = elapsedMs(start, nowWallMs = 1_600_000L, nowRealtimeMs = 8_000L)
        assertEquals(600_000L, elapsed)
    }

    @Test
    fun `a wall clock moved backwards never goes negative`() {
        val elapsed = elapsedMs(start, nowWallMs = 500_000L, nowRealtimeMs = 8_000L)
        assertEquals(0L, elapsed)
    }
}
