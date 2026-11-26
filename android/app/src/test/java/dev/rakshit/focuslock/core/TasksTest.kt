package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val HOUR_MS = 60L * MINUTE_MS

private fun hours(count: Double): Long = (count * HOUR_MS).toLong()

class TasksTest {

    // -- the example that started it -----------------------------------

    @Test
    fun `six hours over three tasks is three two and one`() {
        assertEquals(listOf(hours(3.0), hours(2.0), hours(1.0)), allocationsMs(3, 360))
    }

    @Test
    fun `one task gets the whole day`() {
        assertEquals(listOf(hours(6.0)), allocationsMs(1, 360))
    }

    @Test
    fun `two tasks split two to one`() {
        assertEquals(listOf(hours(4.0), hours(2.0)), allocationsMs(2, 360))
    }

    @Test
    fun `four tasks descend evenly`() {
        assertEquals(
            listOf(hours(2.4), hours(1.8), hours(1.2), hours(0.6)),
            allocationsMs(4, 360),
        )
    }

    @Test
    fun `no tasks is no shares`() {
        assertEquals(emptyList<Long>(), allocationsMs(0, 360))
        assertEquals(emptyList<Int>(), weightsFor(0))
    }

    @Test
    fun `weights descend to one`() {
        assertEquals(listOf(3, 2, 1), weightsFor(3))
        assertEquals(listOf(1), weightsFor(1))
    }

    // -- the invariant -------------------------------------------------

    @Test
    fun `the parts always add up, for every count and every total`() {
        for (count in 1..MAX_TASKS) {
            for (minutes in DAILY_RANGE) {
                val shares = allocationsMs(count, minutes)
                assertEquals(count, shares.size)
                assertEquals(
                    "$count tasks over $minutes min did not add up",
                    minutes.toLong() * MINUTE_MS,
                    shares.sum(),
                )
            }
        }
    }

    @Test
    fun `nobody gets nothing`() {
        for (count in 1..MAX_TASKS) {
            for (minutes in listOf(DAILY_RANGE.first, 360, DAILY_RANGE.last)) {
                assertTrue(allocationsMs(count, minutes).all { it > 0L })
            }
        }
    }

    @Test
    fun `higher priority never gets less`() {
        for (count in 1..MAX_TASKS) {
            val shares = allocationsMs(count, 360)
            assertEquals(shares.sortedDescending(), shares)
        }
    }

    // -- the fixture both languages are tested on ----------------------

    /**
     * The contract with desktop/focus/core/tasks.py.
     *
     * The same arithmetic exists twice, in two languages, and two
     * implementations of one calculation drift. Neither side can call the
     * other, so both are checked against this file. A change in the Python
     * turns its own test red until the fixture is regenerated, and
     * regenerating it turns this one red until the Kotlin is changed to
     * match. Drift therefore cannot be silent, which is the only property
     * worth having.
     */
    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("allocations.json")
        assertNotNull(
            "allocations.json is missing. Generate it with tools/write_allocations.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    @Test
    fun `every case in the shared fixture matches this implementation`() {
        val data = fixture()
        val cases = data.getJSONArray("cases")
        assertTrue("the fixture is suspiciously small", cases.length() > 300)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val count = case.getInt("count")
            val minutes = case.getInt("minutes")
            val wanted = case.getJSONArray("shares")
            val shares = allocationsMs(count, minutes)
            assertEquals(
                "$count tasks over $minutes min: the fixture and Tasks.kt disagree",
                (0 until wanted.length()).map { wanted.getLong(it) },
                shares,
            )
        }
    }

    @Test
    fun `the fixture agrees about how long a minute is`() {
        assertEquals(MINUTE_MS, fixture().getLong("minute_ms"))
    }

    // -- nothing is written down twice ---------------------------------

    @Test
    fun `changing the total moves every part`() {
        val tasks = listOf(Task("a"), Task("b"), Task("c"))
        assertEquals(
            listOf(hours(3.0), hours(2.0), hours(1.0)),
            Day(tasks, 360).allocations(),
        )
        assertEquals(
            listOf(hours(1.5), hours(1.0), hours(0.5)),
            Day(tasks, 180).allocations(),
        )
    }

    @Test
    fun `reordering moves the hours with the order`() {
        assertEquals(hours(4.0), Day(listOf(Task("a"), Task("b")), 360).allocationFor("a"))
        assertEquals(hours(2.0), Day(listOf(Task("b"), Task("a")), 360).allocationFor("a"))
    }

    @Test
    fun `a task not in the day is allocated nothing`() {
        assertEquals(0L, Day(listOf(Task("a")), 360).allocationFor("b"))
    }

    @Test
    fun `the daily total is clamped`() {
        assertEquals(DAILY_RANGE.first, clampDailyMinutes(DAILY_RANGE.first - 100))
        assertEquals(DAILY_RANGE.last, clampDailyMinutes(DAILY_RANGE.last + 100))
        assertEquals(DAILY_RANGE.last.toLong() * MINUTE_MS, Day(emptyList(), 99999).totalMs)
    }

    // -- a day that can be stored --------------------------------------

    @Test
    fun `unnamed and duplicate tasks are dropped and names trimmed`() {
        val day = Day(listOf(Task("  a  "), Task(" "), Task("a"), Task("b"))).sanitized()
        assertEquals(listOf("a", "b"), day.tasks.map { it.name })
    }

    @Test
    fun `the list is capped`() {
        val day = Day((1..20).map { Task("t$it") }).sanitized()
        assertEquals(MAX_TASKS, day.tasks.size)
    }

    @Test
    fun `a task can be found by position, one based`() {
        val day = Day(listOf(Task("a"), Task("b"), Task("c")), 360)
        assertEquals("b", day.taskAt(2)?.name)
        assertNull("zero can only be a mistake", day.taskAt(0))
        assertNull(day.taskAt(9))
    }

    // -- the chosen task -----------------------------------------------

    @Test
    fun `a choice made today points at its task`() {
        val day = Day(listOf(Task("a"), Task("b")), 360)
        assertEquals("b", chosenTask(day, Chosen("b", 5000), 1000)?.name)
    }

    @Test
    fun `yesterdays choice is not evidence about today`() {
        val day = Day(listOf(Task("a")), 360)
        assertNull(chosenTask(day, Chosen("a", 500), 1000))
    }

    @Test
    fun `a choice naming a task no longer in the day is ignored`() {
        val day = Day(listOf(Task("a")), 360)
        assertNull(chosenTask(day, Chosen("gone", 5000), 1000))
    }

    @Test
    fun `no choice at all`() {
        assertNull(chosenTask(Day(listOf(Task("a")), 360), null, 1000))
    }

    // -- the bars ------------------------------------------------------

    @Test
    fun `one bar per task in priority order`() {
        val day = Day(listOf(Task("a"), Task("b"), Task("c")), 360)
        val bars = progressFor(day, mapOf("a" to hours(1.0), "b" to hours(2.0)))
        assertEquals(listOf("a", "b", "c"), bars.map { it.name })
        assertEquals(listOf(hours(3.0), hours(2.0), hours(1.0)), bars.map { it.allocatedMs })
        assertEquals(listOf(hours(1.0), hours(2.0), 0L), bars.map { it.workedMs })
    }

    @Test
    fun `negative recorded time is refused`() {
        val day = Day(listOf(Task("a")), 360)
        assertEquals(0L, progressFor(day, mapOf("a" to -5000L)).first().workedMs)
    }

    @Test
    fun `the bar stops at full but the figure does not`() {
        val bar = Progress("a", hours(1.0), hours(1.5))
        assertEquals(1.0, bar.fraction, 0.0001)
        assertTrue(bar.done)
        assertEquals(hours(0.5), bar.overrunMs)
        assertEquals(0L, bar.remainingMs)
    }

    @Test
    fun `the day bar ignores time on anything else`() {
        val day = Day(listOf(Task("a")), 360)
        val bar = dayProgress(day, mapOf("a" to hours(1.0), "unrelated" to hours(5.0)))
        assertEquals(hours(1.0), bar.workedMs)
    }

    @Test
    fun `the task to be on is the one furthest behind its own share`() {
        val bars = listOf(
            Progress("a", hours(3.0), hours(2.0)),
            Progress("b", hours(1.0), hours(0.1)),
        )
        assertTrue(bars[0].remainingMs > bars[1].remainingMs)
        assertEquals("b", behind(bars)?.name)
    }

    @Test
    fun `finished tasks are not suggested`() {
        val bars = listOf(
            Progress("a", hours(1.0), hours(1.0)),
            Progress("b", hours(2.0), hours(1.0)),
        )
        assertEquals("b", behind(bars)?.name)
    }

    @Test
    fun `nothing left to suggest`() {
        val bars = listOf(
            Progress("a", hours(1.0), hours(1.0)),
            Progress("b", hours(2.0), hours(2.0)),
        )
        assertNull(behind(bars))
    }

    @Test
    fun `a fresh day suggests the top priority`() {
        val day = Day(listOf(Task("a"), Task("b"), Task("c")), 360)
        assertEquals("a", behind(progressFor(day, emptyMap()))?.name)
    }
}
