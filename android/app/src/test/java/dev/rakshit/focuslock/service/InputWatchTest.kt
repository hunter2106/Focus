package dev.rakshit.focuslock.service

import dev.rakshit.focuslock.core.IDLE_THRESHOLD_MS
import dev.rakshit.focuslock.core.isWorking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test

/**
 * Tests for the one fact the arithmetic cannot work out for itself: when this
 * phone was last touched.
 *
 * Small, and worth having anyway. Everything here is a decision rather than
 * plumbing, and two of them are the kind that would never be noticed if they
 * were wrong: a phone in a pocket reading as busy, and a restarted process
 * reporting zero rather than nothing.
 */
class InputWatchTest {

    @Before
    fun clear() {
        InputWatch.forget()
    }

    @Test
    fun `before anything is seen there is no reading at all`() {
        // Not zero, which would claim you had just put the phone down, and
        // not a large number, which would claim you had left. A process that
        // has just started does not know, and the span gets dropped.
        assertNull(InputWatch.idleMs(50_000L))
    }

    @Test
    fun `an input with the screen on is how long ago it was`() {
        InputWatch.record(10_000L, screenOn = true)
        assertEquals(0L, InputWatch.idleMs(10_000L))
        assertEquals(3_000L, InputWatch.idleMs(13_000L))
        // A plain subtraction, and deliberately not written as the threshold:
        // the two were the same number once, and the day the threshold moved
        // this test failed for a reason that had nothing to do with it.
        assertEquals(10_000L, InputWatch.idleMs(20_000L))
    }

    @Test
    fun `nothing counts while the screen is off`() {
        // A phone in a pocket still produces window changes, and a
        // notification arriving is one. Crediting those would quietly make
        // every figure flattering, which is the one failure that makes the
        // whole measurement worthless.
        InputWatch.record(10_000L, screenOn = false)
        assertNull(InputWatch.idleMs(10_000L))

        InputWatch.record(20_000L, screenOn = true)
        InputWatch.record(30_000L, screenOn = false)
        assertEquals("the pocket event did not move it", 10_000L, InputWatch.idleMs(30_000L))
        // And far enough past the real input to be away, which is the point:
        // the stamp the pocket event did not move is the one being read.
        assertFalse(isWorking(InputWatch.idleMs(40_000L)!!))
    }

    @Test
    fun `only the latest input is kept`() {
        InputWatch.record(20_000L, screenOn = true)
        InputWatch.record(10_000L, screenOn = true)
        assertEquals("an older event cannot wind it back", 0L, InputWatch.idleMs(20_000L))
        InputWatch.record(25_000L, screenOn = true)
        assertEquals(0L, InputWatch.idleMs(25_000L))
    }

    @Test
    fun `a reading from before the last input is not negative`() {
        // The clock is monotonic so this should not happen, and a negative
        // idle time would read as working through isWorking's lower bound.
        InputWatch.record(20_000L, screenOn = true)
        assertEquals(0L, InputWatch.idleMs(19_000L))
    }
}
