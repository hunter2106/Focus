package dev.rakshit.focuslock.core

import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * When the whole plan ends, as opposed to when this block does.
 *
 * The clock on the ring answers the second question and used to be the only
 * thing on the phone's screen, so "am I free in twenty minutes or in two
 * hours" had no answer there at all. The laptop has said both for a while;
 * this is the phone catching up, with the same words.
 */
class TimerFaceTest {

    // A Monday at 09:00 in Kolkata, pinned so the wall clock strings in here
    // do not depend on where the machine running the test happens to be.
    private val zone = ZoneId.of("Asia/Kolkata")
    private val start = SessionStart(wallMs = 1_763_955_000_000L, realtimeMs = 400_000L)

    /**
     * The face at a point in the plan, with the wall clock that far on too.
     *
     * Two parameters where there was one, because the face now draws from
     * two different clocks: the plan's position comes from the effort
     * banked, and the earliest finishing time comes from the wall. These
     * cases were written when the two were the same number, and passing it
     * twice keeps every one of them meaning what it did.
     */
    private fun faceAt(elapsedMs: Long, settings: FocusSettings = FocusSettings()) =
        timerFace(
            session = LocalSession(start, settings),
            effectiveMs = elapsedMs,
            nowWallMs = start.wallMs + elapsedMs,
            zone = zone,
        )

    @Test
    fun `nothing running has nothing to say`() {
        val face = timerFace(null, effectiveMs = 0L, nowWallMs = start.wallMs, zone = zone)
        assertEquals("", face.phaseOf)
        assertEquals("", face.finishAt)
        assertEquals("", face.remainder)
        assertEquals(0.0, face.sessionFraction, 1e-12)
    }

    @Test
    fun `a finished plan has nothing to say either`() {
        assertEquals("", faceAt(999 * MINUTE_MS).remainder)
    }

    @Test
    fun `the phase reads as a position in the plan`() {
        assertEquals("1 of 7", faceAt(0L).phaseOf)
        assertEquals("2 of 7", faceAt(27 * MINUTE_MS).phaseOf)
    }

    @Test
    fun `the remaining time is the whole plan, breaks included`() {
        // The default plan is four 25 minute blocks with three 5 minute
        // breaks: 115 minutes, not 100.
        assertEquals(115L * MINUTE_MS, faceAt(0L).sessionRemainingMs)
    }

    @Test
    fun `it counts down with the session`() {
        assertEquals(105L * MINUTE_MS, faceAt(10 * MINUTE_MS).sessionRemainingMs)
    }

    @Test
    fun `the finish is a wall clock time rather than a duration`() {
        // A duration answers how long and a time answers when, and the second
        // is the one you compare against the rest of your day without doing
        // arithmetic. 09:00 plus 115 minutes.
        assertEquals("10:55", faceAt(0L).finishAt)
    }

    @Test
    fun `the line says both, worded as the laptop words it`() {
        assertEquals("1 h 55 min of work left · 10:55 earliest", faceAt(0L).remainder)
    }

    @Test
    fun `the fraction covers the whole plan and not just this block`() {
        // Ten minutes into a 115 minute plan, not ten minutes into a 25
        // minute block. The ring already shows the second one.
        assertEquals(10.0 / 115.0, faceAt(10 * MINUTE_MS).sessionFraction, 1e-12)
    }

    @Test
    fun `the fraction never leaves zero to one`() {
        for (elapsed in listOf(0L, 1L, 60L * MINUTE_MS, 114L * MINUTE_MS)) {
            assertTrue(faceAt(elapsed).sessionFraction in 0.0..1.0)
        }
    }

    @Test
    fun `a one block plan ends when its only block does`() {
        val face = faceAt(0L, FocusSettings(focusMinutes = 30, focusBlocksPerSet = 1))
        assertEquals(30L * MINUTE_MS, face.sessionRemainingMs)
        assertEquals("30 min of work left · 09:30 earliest", face.remainder)
    }
}
