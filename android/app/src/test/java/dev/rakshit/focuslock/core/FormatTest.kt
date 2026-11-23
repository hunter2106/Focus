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
    fun `the default plan length reads correctly`() {
        val plan = FocusSettings().buildPlan()
        assertEquals("1 h 55 min", formatSpan(plan.totalMs))
        assertEquals("1 h 40 min", formatSpan(plan.focusMs))
    }
}
