package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Test

class FormatTest {

    @Test
    fun `a whole number of minutes reads as that many minutes`() {
        assertEquals("25:00", formatClock(25 * MINUTE_MS))
        assertEquals("5:00", formatClock(5 * MINUTE_MS))
    }

    @Test
    fun `seconds are padded`() {
        assertEquals("9:05", formatClock(9 * MINUTE_MS + 5_000))
    }

    @Test
    fun `hours appear only once there is an hour to show`() {
        assertEquals("59:59", formatClock(59 * MINUTE_MS + 59_000))
        assertEquals("1:00:00", formatClock(60 * MINUTE_MS))
        assertEquals("1:02:30", formatClock(62 * MINUTE_MS + 30_000))
    }

    @Test
    fun `a part second rounds up, so the clock never shows zero while time is left`() {
        // Showing 0:00 for a whole second before the phase actually ends reads
        // like the app is stuck.
        assertEquals("0:01", formatClock(1))
        assertEquals("0:01", formatClock(999))
        assertEquals("0:01", formatClock(1_000))
        assertEquals("0:02", formatClock(1_001))
    }

    @Test
    fun `zero and negative both read as zero`() {
        assertEquals("0:00", formatClock(0))
        assertEquals("0:00", formatClock(-5_000))
    }

    @Test
    fun `a span reads in hours and minutes`() {
        assertEquals("25 min", formatSpan(25 * MINUTE_MS))
        assertEquals("1 h", formatSpan(60 * MINUTE_MS))
        assertEquals("1 h 55 min", formatSpan(115 * MINUTE_MS))
    }

    @Test
    fun `a measured total reads as a clock, down to the second`() {
        assertEquals("0:00", formatLive(0L))
        assertEquals("0:09", formatLive(9_400L))
        assertEquals("45:00", formatLive(45 * MINUTE_MS))
        assertEquals("12:30", formatLive(12 * MINUTE_MS + 30_000L))
        assertEquals("2:15:09", formatLive(2 * 3600_000L + 15 * MINUTE_MS + 9_000L))
    }

    @Test
    fun `it floors where the countdown rounds up`() {
        // A second you have not finished working is not a second you worked,
        // and the same millisecond in a countdown is a second still to go.
        assertEquals("0:00", formatLive(1L))
        assertEquals("0:01", formatClock(1L))
    }

    @Test
    fun `nothing negative reaches the screen`() {
        assertEquals("0:00", formatLive(-5_000L))
    }

    @Test
    fun `a plan length is still words`() {
        // The rule, as a test: words for a decision, a clock for a
        // measurement. Mirrors the same pair in desktop/tests/test_format.py.
        assertEquals("25 min", formatSpan(25 * MINUTE_MS))
        assertEquals("25:00", formatLive(25 * MINUTE_MS))
    }

    @Test
    fun `the default plan length reads correctly`() {
        val plan = FocusSettings().buildPlan()
        assertEquals("1 h 55 min", formatSpan(plan.totalMs))
        assertEquals("1 h 40 min", formatSpan(plan.focusMs))
    }
}
