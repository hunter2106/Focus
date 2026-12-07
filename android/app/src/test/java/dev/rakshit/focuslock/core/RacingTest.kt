package dev.rakshit.focuslock.core

import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.atomic.AtomicInteger

class RacingTest {

    private val usb = Endpoint("127.0.0.1", 46337, Reach.USB)
    private val saved = Endpoint("192.168.1.28", 46337, Reach.SAVED)
    private val found = Endpoint("192.168.1.99", 46337, Reach.DISCOVERED)

    private fun ok() = ApiResult.Ok(null)
    private fun failed(why: String = "no route") = ApiResult.Failed(why)

    @Test
    fun `the first to answer wins, even when it is ranked last`() = runBlocking {
        val reached = raceToReach(listOf(usb, saved, found)) { endpoint ->
            when (endpoint) {
                usb -> { delay(200); ok() }
                saved -> { delay(200); ok() }
                else -> ok()
            }
        }
        assertEquals(found, reached?.endpoint)
    }

    @Test
    fun `a slow address that works beats a fast one that fails`() = runBlocking {
        val reached = raceToReach(listOf(usb, saved)) { endpoint ->
            if (endpoint == usb) failed("refused") else { delay(50); ok() }
        }
        assertEquals(saved, reached?.endpoint)
        assertTrue(reached?.result is ApiResult.Ok)
    }

    @Test
    fun `a refused token is an answer, not a reason to keep looking`() = runBlocking {
        val reached = raceToReach(listOf(usb, saved)) { endpoint ->
            if (endpoint == usb) ApiResult.Unauthorised else { delay(100); ok() }
        }
        assertEquals(usb, reached?.endpoint)
        assertEquals(ApiResult.Unauthorised, reached?.result)
    }

    @Test
    fun `a conflict is an answer too`() = runBlocking {
        val reached = raceToReach(listOf(usb)) { ApiResult.Conflict(null) }
        assertTrue(reached?.result is ApiResult.Conflict)
    }

    @Test
    fun `when everything fails the best ranked failure is reported`() = runBlocking {
        val reached = raceToReach(listOf(usb, saved, found)) { endpoint ->
            when (endpoint) {
                usb -> { delay(80); failed("no cable") }
                saved -> failed("no route")
                else -> failed("not found")
            }
        }
        assertEquals("the message should be about the likeliest address",
            usb, reached?.endpoint)
        assertEquals(ApiResult.Failed("no cable"), reached?.result)
    }

    @Test
    fun `nothing to try is null, which is not the same as everything failing`() = runBlocking {
        assertNull(raceToReach(emptyList()) { ok() })
        val allFailed = raceToReach(listOf(usb)) { failed() }
        assertTrue("everything failing still names an endpoint", allFailed != null)
    }

    @Test
    fun `every address is asked, not just the first`() = runBlocking {
        val asked = mutableSetOf<Endpoint>()
        raceToReach(listOf(usb, saved, found)) { endpoint ->
            synchronized(asked) { asked.add(endpoint) }
            delay(20)
            failed()
        }
        assertEquals(setOf(usb, saved, found), asked)
    }

    @Test
    fun `they are asked at once rather than one after another`() = runBlocking {
        /**
         * The whole point. Three addresses that each take 150ms must finish
         * in about 150ms, not 450: a phone that has left the house still has
         * the home address saved, and sequential attempts would pay the full
         * timeout for it before reaching the cable.
         */
        val started = System.currentTimeMillis()
        raceToReach(listOf(usb, saved, found)) { delay(150); failed() }
        val took = System.currentTimeMillis() - started
        assertTrue("three parallel 150ms attempts took ${took}ms", took < 400)
    }

    @Test
    fun `the losers are not waited for`() = runBlocking {
        val started = System.currentTimeMillis()
        val reached = raceToReach(listOf(usb, saved)) { endpoint ->
            if (endpoint == usb) ok() else { delay(3_000); ok() }
        }
        val took = System.currentTimeMillis() - started
        assertEquals(usb, reached?.endpoint)
        assertTrue("waited ${took}ms for a loser", took < 1_000)
    }

    @Test
    fun `a single address still works`() = runBlocking {
        val reached = raceToReach(listOf(saved)) { ok() }
        assertEquals(saved, reached?.endpoint)
    }

    @Test
    fun `each address is asked exactly once`() = runBlocking {
        val calls = AtomicInteger(0)
        raceToReach(listOf(usb, saved, found)) { calls.incrementAndGet(); failed() }
        assertEquals(3, calls.get())
    }
}

/**
 * The same race over something that is not an ApiResult.
 *
 * The chart comes back as a report or as null, which is what these pin: that
 * a null is not an answer and does not stop the race, and that all nulls
 * still return something rather than looking like "nothing to try".
 */
class RacingAnythingTest {

    private val usb = Endpoint("127.0.0.1", 46337, Reach.USB)
    private val saved = Endpoint("192.168.1.28", 46337, Reach.SAVED)

    private fun answered(value: String?) = value != null

    @Test
    fun `a null is not an answer and the race goes on`() = runBlocking {
        val got = raceToAnswer(listOf(usb, saved), ::answered) { endpoint ->
            if (endpoint == usb) null else { delay(50); "a month of bars" }
        }
        assertEquals(saved, got?.endpoint)
        assertEquals("a month of bars", got?.value)
    }

    @Test
    fun `everything coming back null is still an attempt, not nothing to try`() = runBlocking {
        val got = raceToAnswer(listOf(usb, saved), ::answered) { null }
        assertEquals(usb, got?.endpoint)
        assertNull(got?.value)
    }

    @Test
    fun `nothing to try is the only null`() = runBlocking {
        assertNull(raceToAnswer(emptyList(), ::answered) { "unreachable" })
    }

    @Test
    fun `the losers are not waited for`() = runBlocking {
        val started = System.currentTimeMillis()
        val got = raceToAnswer(listOf(usb, saved), ::answered) { endpoint ->
            if (endpoint == usb) "here" else { delay(3_000); "late" }
        }
        val took = System.currentTimeMillis() - started
        assertEquals(usb, got?.endpoint)
        assertTrue("waited ${took}ms for a loser", took < 1_000)
    }

    @Test
    fun `each address is asked exactly once`() = runBlocking {
        val calls = AtomicInteger(0)
        raceToAnswer(listOf(usb, saved), ::answered) { calls.incrementAndGet(); null }
        assertEquals(2, calls.get())
    }
}
