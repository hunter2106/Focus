package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The figure the screen draws between two reports.
 *
 * The service samples every five seconds, so without this the countdown sat
 * still and then jumped five seconds, four times a minute, which reads as a
 * timer that is broken rather than one that is earned. What is drawn is the
 * ledger's own arithmetic run forward from the clock's stamp, so it is the
 * number the next report will contain rather than a guess at it.
 *
 * Two invariants matter more than any single case here, and both have tests
 * of their own at the bottom: it never draws less than is banked, and it
 * never draws a different phase than is banked.
 */
class EffortToDrawTest {

    private val plan = FocusSettings(
        focusMinutes = 25,
        shortBreakMinutes = 5,
        focusBlocksPerSet = 2,
        sets = 1,
    ).buildPlan()

    private fun clock(
        effectiveMs: Long,
        stampedRealtimeMs: Long = 1_000_000L,
        stampedWallMs: Long = 1_700_000_000_000L,
    ) = EffortClock(
        sessionStartWallMs = 1_700_000_000_000L,
        effectiveMs = effectiveMs,
        updatedWallMs = stampedWallMs,
        updatedRealtimeMs = stampedRealtimeMs,
        movedWallMs = stampedWallMs,
    )

    private fun drawn(
        clock: EffortClock?,
        sinceMs: Long = 0L,
        idleMs: Long? = 0L,
    ): Long = effortToDraw(
        clock = clock,
        plan = plan,
        nowWallMs = 1_700_000_000_000L + sinceMs,
        nowRealtimeMs = 1_000_000L + sinceMs,
        idleMs = idleMs,
    )

    @Test
    fun `no clock draws nothing, which is the start of the plan`() {
        assertEquals(0L, drawn(null, sinceMs = 3_000L))
    }

    @Test
    fun `a clock nobody has stamped draws what is banked`() {
        // The defaults say "never stamped", and a span measured from zero
        // would be fifty years of credit.
        val never = EffortClock(sessionStartWallMs = 1L, effectiveMs = 60_000L)
        assertEquals(
            60_000L,
            effortToDraw(never, plan, 1_700_000_000_000L, 1_000_000L, idleMs = 0L),
        )
    }

    @Test
    fun `typing right now draws the whole span`() {
        assertEquals(63_000L, drawn(clock(60_000L), sinceMs = 3_000L, idleMs = 0L))
    }

    @Test
    fun `sitting still past the threshold draws nothing extra`() {
        assertEquals(60_000L, drawn(clock(60_000L), sinceMs = 3_000L, idleMs = 30_000L))
    }

    @Test
    fun `a touch inside the threshold is worth the whole span`() {
        // Six seconds since the report and the last touch four seconds ago.
        // Every instant in those six seconds had an input less than fifteen
        // seconds behind it, so all six count. This is the same property the
        // ledger has: one keypress is worth one threshold.
        assertEquals(
            66_000L,
            drawn(clock(60_000L), sinceMs = 6_000L, idleMs = 4_000L),
        )
    }

    @Test
    fun `a hand that stopped part way through the span earns part of it`() {
        // Six seconds since the report, and the last touch nineteen seconds
        // ago. The threshold ran out four seconds ago, so the instants that
        // counted are the first two of the six.
        assertEquals(
            62_000L,
            drawn(clock(60_000L), sinceMs = 6_000L, idleMs = 19_000L),
        )
    }

    @Test
    fun `no idle reading at all earns nothing`() {
        // A third answer, distinct from zero and from a long time. The
        // service has not seen an input since it started, so there is no
        // reading to credit from.
        assertEquals(60_000L, drawn(clock(60_000L), sinceMs = 3_000L, idleMs = null))
    }

    @Test
    fun `a gap longer than the watch is not credited`() {
        assertEquals(
            60_000L,
            drawn(clock(60_000L), sinceMs = MAX_GAP_MS + 1, idleMs = 0L),
        )
    }

    @Test
    fun `a backwards clock earns nothing rather than rewinding`() {
        assertEquals(60_000L, drawn(clock(60_000L), sinceMs = -5_000L, idleMs = 0L))
    }

    @Test
    fun `a break draws real time, with no reading of your hands`() {
        // Inside the break after the first focus block. Breaks run on the
        // ordinary clock, so the span counts whatever your hands did.
        val inBreak = 25 * 60_000L + 1_000L
        assertEquals(
            inBreak + 3_000L,
            drawn(clock(inBreak), sinceMs = 3_000L, idleMs = 30_000L),
        )
    }

    @Test
    fun `a finished plan draws the figure that finished it`() {
        val over = plan.totalMs + 5_000L
        assertEquals(over, drawn(clock(over), sinceMs = 3_000L, idleMs = 0L))
    }

    @Test
    fun `the drawing fills the phase it is in and never leaves it`() {
        // One second of focus left and five seconds of typing since the
        // report. The ring fills to a millisecond short of the boundary and
        // waits there, because landing on it is landing in the break, and the
        // phase is the banked figure's to decide.
        val nearly = 25 * 60_000L - 1_000L
        assertEquals(
            25 * 60_000L - 1L,
            drawn(clock(nearly), sinceMs = 5_000L, idleMs = 0L),
        )
    }

    @Test
    fun `it never draws a phase other than the one that is banked`() {
        // The invariant the whole safety argument rests on, over every
        // instant of the plan and every reading of your hands.
        var banked = 0L
        while (banked < plan.totalMs + 60_000L) {
            for (idle in listOf(0L, 3_000L, 9_999L, 10_000L, 60_000L)) {
                val value = drawn(clock(banked), sinceMs = 5_000L, idleMs = idle)
                assertTrue("drawn $value went below banked $banked", value >= banked)
                assertEquals(
                    "banked $banked with idle $idle changed phase",
                    plan.snapshotAt(banked)?.index,
                    plan.snapshotAt(value)?.index,
                )
            }
            banked += 977L
        }
    }
}
