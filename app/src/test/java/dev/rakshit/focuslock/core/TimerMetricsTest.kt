package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class TimerMetricsTest {

    // The real content area of an Edge 60 Pro at density 450, once the status
    // bar, title and bottom bar are taken out.
    private val uprightW = 434
    private val uprightH = 790
    private val sidewaysW = 964
    private val sidewaysH = 264

    @Test
    fun `upright stacks and uses the full ring`() {
        val m = timerMetrics(uprightW, uprightH)
        assertEquals(TimerLayout.STACKED, m.layout)
        assertEquals(RING_MAX_DP, m.ringDp)
    }

    @Test
    fun `on its side it goes side by side`() {
        assertEquals(TimerLayout.SIDE_BY_SIDE, timerMetrics(sidewaysW, sidewaysH).layout)
    }

    /**
     * The regression this exists for. A fixed 260dp ring took the whole of the
     * 264dp content height on its side, pushing the start button off screen
     * so it had to be scrolled to.
     */
    @Test
    fun `the ring leaves room for the controls on its side`() {
        val m = timerMetrics(sidewaysW, sidewaysH)
        assertTrue(
            "ring ${m.ringDp}dp must leave room in ${sidewaysH}dp of height",
            m.ringDp <= sidewaysH - 32,
        )
    }

    @Test
    fun `the ring never exceeds the height it is given`() {
        val sizes = listOf(
            320 to 480, 434 to 790, 964 to 264, 600 to 300,
            800 to 1200, 280 to 200, 1280 to 800,
        )
        for ((w, h) in sizes) {
            val m = timerMetrics(w, h)
            assertTrue("ring ${m.ringDp}dp too tall for ${w}x$h", m.ringDp <= maxOf(h, RING_MIN_DP))
            assertTrue("ring ${m.ringDp}dp too wide for ${w}x$h", m.ringDp <= maxOf(w, RING_MIN_DP))
        }
    }

    @Test
    fun `a tall landscape tablet still stacks`() {
        assertEquals(TimerLayout.STACKED, timerMetrics(1280, 800).layout)
    }

    @Test
    fun `the ring is never smaller than the floor`() {
        assertEquals(RING_MIN_DP, timerMetrics(140, 120).ringDp)
    }
}
