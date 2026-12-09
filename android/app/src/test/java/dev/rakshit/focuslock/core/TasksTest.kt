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

    @Test
    fun `every division in the shared fixture matches this implementation`() {
        // The cases above cover days nobody has adjusted. These cover the
        // asks, and they carry the whole division rather than the figures,
        // because every part of it is a place the two languages could
        // disagree: what was given, what was asked, what did not fit, who
        // was left with nothing, and the sentence that explains it. The
        // wording is in the fixture on purpose: two devices telling the same
        // person two different things about one day is the drift that
        // matters most and the one a figure-only fixture would miss.
        val divisions = fixture().getJSONArray("divisions")
        assertTrue("no divisions in the fixture", divisions.length() > 10)
        for (i in 0 until divisions.length()) {
            val case = divisions.getJSONObject(i)
            val asks = case.getJSONArray("asks")
            val day = Day(
                tasks = (0 until asks.length()).map { index ->
                    Task(
                        name = "task ${index + 1}",
                        minutes = if (asks.isNull(index)) null else asks.getInt(index),
                    )
                },
                dailyMinutes = case.getInt("minutes"),
            )
            val division = day.divide()
            val where = "${case.getInt("minutes")} min with asks $asks: " +
                "the fixture and Tasks.kt disagree"
            val allocated = case.getJSONArray("allocated")
            assertEquals(
                where,
                (0 until allocated.length()).map { allocated.getLong(it) },
                division.grants.map { it.allocatedMs },
            )
            val asked = case.getJSONArray("asked")
            assertEquals(
                where,
                (0 until asked.length()).map {
                    if (asked.isNull(it)) null else asked.getLong(it)
                },
                division.grants.map { it.askedMs },
            )
            val short = case.getJSONArray("short")
            assertEquals(
                where,
                (0 until short.length()).map { short.getLong(it) },
                division.grants.map { it.shortMs },
            )
            val starved = case.getJSONArray("starved")
            assertEquals(
                where,
                (0 until starved.length()).map { starved.getString(it) },
                division.starved,
            )
            assertEquals(where, case.getLong("unallocated_ms"), division.unallocatedMs)
            assertEquals(where, case.getLong("over_asked_ms"), division.overAskedMs)
            assertEquals(where, case.getBoolean("full"), division.full)
            assertEquals(where, case.getString("describe"), division.describe())
        }
    }

    @Test
    fun `a day arriving without any asks divides as it always did`() {
        // The compatibility case: a payload from a build that had never
        // heard of an ask says nothing about minutes, and nothing about the
        // division may change because of it.
        val payload = JSONObject(
            """{"daily_minutes": 360, "tasks": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}"""
        )
        assertEquals(
            listOf(hours(3.0), hours(2.0), hours(1.0)),
            parseDay(payload).allocations(),
        )
    }

    @Test
    fun `an ask on the wire is read, and junk on the wire is not`() {
        // Without this the phone would divide the same day differently from
        // the laptop, which is the one thing a mirrored calculation must
        // never do. Junk reads as no ask rather than as none of the day, and
        // a negative ask as zero, both as on the laptop.
        val payload = JSONObject(
            """{"daily_minutes": 360, "tasks": [
                 {"name": "a", "minutes": 120},
                 {"name": "b", "minutes": "soon"},
                 {"name": "c", "minutes": -30}]}"""
        )
        val day = parseDay(payload)
        assertEquals(listOf(120, null, 0), day.tasks.map { it.minutes })
        assertEquals(hours(2.0), day.allocationFor("a"))
        assertEquals(hours(4.0), day.allocationFor("b"))
        assertEquals(0L, day.allocationFor("c"))
    }

    @Test
    fun `an ask survives being stored`() {
        // sanitized() rebuilds every task, and a field was lost there once.
        assertEquals(90, Day(listOf(Task("a", minutes = 90))).sanitized().tasks[0].minutes)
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

/**
 * The three states a choice can be in, and what each one allows.
 *
 * A mirror of the same tests in desktop/tests/test_tasks.py, because the rule
 * is the rule on both devices: a session that claims no task counts hours
 * against nothing, so the bars that are supposed to tell you whether the day
 * went where you meant it to stay empty and the app quietly becomes a clock.
 */
class ChoiceTest {

    private val dayStart = 1_763_913_600_000L
    private val morning = dayStart + 9 * 60 * MINUTE_MS

    private fun day(vararg names: String) = Day(names.map { Task(it) }, 360)

    @Test
    fun `nothing stored is nothing chosen`() {
        assertEquals(Choice.NOTHING, choiceState(day("a"), null, dayStart))
    }

    @Test
    fun `a named task is a task`() {
        val choice = choiceState(day("a", "b"), Chosen("b", morning), dayStart)
        assertEquals(Choice.TASK, choice)
    }

    @Test
    fun `an empty name with a real time is a deliberate none`() {
        // The whole reason Chosen is not just a string. There are three
        // states, not two, and this is the one that is a decision.
        val choice = choiceState(day("a"), Chosen.noneAt(morning), dayStart)
        assertEquals(Choice.NONE, choice)
        assertTrue(Chosen.noneAt(morning).isNone)
    }

    @Test
    fun `a task that has left the day reads as nothing chosen`() {
        // The safe failure is being asked to choose again. The unsafe one is
        // crediting hours to a task the day no longer contains.
        val choice = choiceState(day("a"), Chosen("gone", morning), dayStart)
        assertEquals(Choice.NOTHING, choice)
    }

    @Test
    fun `yesterdays choice has expired`() {
        // A standing choice should survive a break and a walk to the kitchen,
        // but not a night's sleep.
        val choice = choiceState(day("a"), Chosen("a", dayStart - 1), dayStart)
        assertEquals(Choice.NOTHING, choice)
    }

    @Test
    fun `yesterdays none has expired too`() {
        val choice = choiceState(day("a"), Chosen.noneAt(dayStart - 1), dayStart)
        assertEquals(Choice.NOTHING, choice)
    }

    @Test
    fun `a session may not start with nothing chosen`() {
        assertTrue(!mayStart(day("a"), Choice.NOTHING))
        assertTrue(whyNotStart(day("a"), Choice.NOTHING).isNotEmpty())
    }

    @Test
    fun `a deliberate none may start`() {
        assertTrue(mayStart(day("a"), Choice.NONE))
        assertEquals("", whyNotStart(day("a"), Choice.NONE))
    }

    @Test
    fun `a task may start`() {
        assertTrue(mayStart(day("a"), Choice.TASK))
    }

    @Test
    fun `a day with no tasks may always start`() {
        // Nothing to choose, so refusing would leave the app unusable before
        // the PC has ever sent a task list.
        assertTrue(mayStart(Day(), Choice.NOTHING))
        assertEquals("", whyNotStart(Day(), Choice.NOTHING))
    }

    @Test
    fun `the reason names both ways out`() {
        // Refusing a session without saying that None is an option would make
        // None undiscoverable.
        val reason = whyNotStart(day("a"), Choice.NOTHING)
        assertTrue(reason.contains("task"))
        assertTrue(reason.contains("None"))
    }

    @Test
    fun `midnight is the start of the day the moment is in`() {
        val zone = java.time.ZoneId.of("Asia/Kolkata")
        val afternoon = java.time.ZonedDateTime.of(2025, 11, 24, 13, 30, 0, 0, zone)
        val midnight = java.time.ZonedDateTime.of(2025, 11, 24, 0, 0, 0, 0, zone)
        assertEquals(
            midnight.toInstant().toEpochMilli(),
            dayStartWallMs(afternoon.toInstant().toEpochMilli(), zone),
        )
    }

    @Test
    fun `work past midnight counts towards the day it started`() {
        // A session begun at half past eleven and finished at one belongs to
        // the day it started, which is how anyone describes a night's work.
        val zone = java.time.ZoneId.of("Asia/Kolkata")
        val lateNight = java.time.ZonedDateTime.of(2025, 11, 24, 23, 30, 0, 0, zone)
        val afterOne = java.time.ZonedDateTime.of(2025, 11, 25, 1, 0, 0, 0, zone)
        val before = dayStartWallMs(lateNight.toInstant().toEpochMilli(), zone)
        val after = dayStartWallMs(afterOne.toInstant().toEpochMilli(), zone)
        assertTrue("the boundary has to be crossed", after > before)
        assertEquals(Choice.TASK, choiceState(day("a"), Chosen("a", before), before))
        assertEquals(Choice.NOTHING, choiceState(day("a"), Chosen("a", before), after))
    }
}

/**
 * adoptChoice: what each device does with the task the other insisted on.
 *
 * Mirrors adopt_choice in tasks.py, and is the other half of the same rule.
 * Both devices refuse to start without a task and send the name with the
 * session, so both take the other's name as their own standing choice.
 * Without it a session pushed across was tracked against nothing.
 */
class AdoptChoiceTest {

    private val sessionStart = 5_000_000L

    private fun day(vararg names: String) = Day(names.map { Task(it) }, 360)

    @Test
    fun `a named task becomes the choice`() {
        val choice = adoptChoice(day("a", "b"), null, "b", sessionStart)
        assertEquals(Chosen("b", sessionStart), choice)
    }

    @Test
    fun `an unnamed session says nothing so nothing changes`() {
        assertNull(adoptChoice(day("a"), null, "", sessionStart))
    }

    @Test
    fun `a task the day does not contain is refused`() {
        assertNull(adoptChoice(day("a"), null, "gone", sessionStart))
    }

    @Test
    fun `your own later choice outranks the session`() {
        val mine = Chosen("a", sessionStart + 60_000L)
        assertNull(adoptChoice(day("a", "b"), mine, "b", sessionStart))
    }

    @Test
    fun `an earlier choice is replaced`() {
        val stale = Chosen("a", sessionStart - 60_000L)
        assertEquals(Chosen("b", sessionStart), adoptChoice(day("a", "b"), stale, "b", sessionStart))
    }

    @Test
    fun `the same task again is not a change`() {
        // This is read on every poll. Returning a choice every time would
        // rewrite storage for the length of the session.
        val already = Chosen("b", sessionStart - 1)
        assertNull(adoptChoice(day("b"), already, "b", sessionStart))
    }

    @Test
    fun `a deliberate none made after the session is left alone`() {
        assertNull(adoptChoice(day("b"), Chosen.noneAt(sessionStart + 1), "b", sessionStart))
    }

    @Test
    fun `the name is taken from the day rather than the wire`() {
        // So surrounding space in a pushed name cannot create a choice that
        // then matches no task when it is read back.
        assertEquals(Chosen("b", sessionStart), adoptChoice(day("b"), null, "  b  ", sessionStart))
    }

    @Test
    fun `it does not expire at the day boundary`() {
        // Unlike choiceState. The session is now, and a session is evidence
        // about now whatever hour it began in.
        assertEquals(Chosen("b", 1L), adoptChoice(day("b"), null, "b", 1L))
    }
}
