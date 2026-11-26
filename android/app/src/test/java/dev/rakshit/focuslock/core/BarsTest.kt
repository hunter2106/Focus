package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BarsTest {

    private fun progress(workedMs: Long, byTask: Map<String, Long>) =
        ReportedProgress(
            dayStartWallMs = 0L,
            workedMs = workedMs,
            byTask = byTask,
            reportedWallMs = 0L,
        )

    // -- the fixture both devices are worded against -------------------

    /**
     * The contract with desktop/focus/core/display.py.
     *
     * A figure that reads one way on the laptop and another on the phone is
     * two facts, not one. Same arrangement as allocations.json: the Python
     * generates it and tests itself against it, this tests against it too,
     * so a change on either side turns one of them red.
     */
    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("bars.json")
        assertNotNull(
            "bars.json is missing. Generate it with tools/write_bars.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    private fun check(row: BarRow, wanted: JSONObject, where: String) {
        assertEquals("$where label", wanted.getString("label"), row.label)
        assertEquals("$where detail", wanted.getString("detail"), row.detail)
        assertEquals("$where remaining", wanted.getString("remaining"), row.remaining)
        assertEquals("$where done %", wanted.getString("done_percent"), row.donePercent)
        assertEquals("$where left %", wanted.getString("left_percent"), row.leftPercent)
        assertEquals("$where measured", wanted.getBoolean("measured"), row.measured)
    }

    @Test
    fun `every bar is worded exactly as the pc words it`() {
        val cases = fixture().getJSONArray("cases")
        assertTrue("the fixture is suspiciously small", cases.length() > 8)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val names = case.getJSONArray("tasks")
            val day = Day(
                tasks = (0 until names.length()).map { Task(names.getString(it)) },
                dailyMinutes = case.getInt("daily_minutes"),
            )
            val byTask = mutableMapOf<String, Long>()
            val raw = case.getJSONObject("by_task")
            for (key in raw.keys()) byTask[key] = raw.getLong(key)

            val board = barsFor(day, progress(case.getLong("worked_ms"), byTask))
            check(board.day, case.getJSONObject("day"), "case $i day")

            val rows = case.getJSONArray("rows")
            assertEquals("case $i row count", rows.length(), board.tasks.size)
            for (r in 0 until rows.length()) {
                check(board.tasks[r], rows.getJSONObject(r), "case $i row $r")
            }
        }
    }

    // -- what the phone knows that the pc does not ---------------------

    @Test
    fun `nothing reported at all is unknown, not zero`() {
        val day = Day(listOf(Task("a"), Task("b")), 360)
        val board = barsFor(day, null)
        assertEquals(BarState.UNKNOWN, board.day.state)
        assertEquals("?", board.day.donePercent)
        assertTrue(board.tasks.all { it.state == BarState.UNKNOWN })
        assertTrue(board.tasks.all { !it.measured })
        assertEquals("The PC has not reported any hours yet.", board.note)
    }

    @Test
    fun `worked time with nothing claiming it says so and says where to fix it`() {
        val day = Day(listOf(Task("a")), 360)
        val board = barsFor(day, progress(45L * 60 * MINUTE_MS, emptyMap()))
        assertEquals(BarState.DAY, board.day.state)
        assertEquals(BarState.UNKNOWN, board.tasks.first().state)
        assertTrue(board.note.contains("Pick one on the PC"))
    }

    @Test
    fun `no tasks configured says so rather than drawing nothing`() {
        val board = barsFor(Day(), progress(60_000L, emptyMap()))
        assertTrue(board.tasks.isEmpty())
        assertTrue(board.note.contains("No tasks set"))
    }

    @Test
    fun `the day bar counts time no task claimed`() {
        val day = Day(listOf(Task("a"), Task("b"), Task("c")), 360)
        val board = barsFor(day, progress(6L * 60 * 60_000L, mapOf("a" to 60L * 60_000L)))
        assertEquals(1.0, board.day.fraction, 0.0001)
        assertTrue(board.note.contains("nothing recognised"))
    }

    @Test
    fun `one task is marked as the one to be on`() {
        val day = Day(listOf(Task("a"), Task("b"), Task("c")), 360)
        val board = barsFor(day, progress(60_000L, mapOf("a" to 60_000L)))
        assertEquals(1, board.tasks.count { it.state == BarState.NEXT })
    }

    @Test
    fun `a finished task reads as done`() {
        val day = Day(listOf(Task("a")), 360)
        val board = barsFor(day, progress(6L * 60 * 60_000L, mapOf("a" to 6L * 60 * 60_000L)))
        assertEquals(BarState.DONE, board.tasks.first().state)
        assertEquals("done", board.tasks.first().detail)
    }

    @Test
    fun `no bar ever draws past its own end`() {
        val day = Day(listOf(Task("a"), Task("b")), 360)
        for (worked in listOf(0L, 1L, 60_000L, 100L * 60 * 60_000L)) {
            val board = barsFor(day, progress(worked, mapOf("a" to worked)))
            for (row in listOf(board.day) + board.tasks) {
                assertTrue("fraction ${row.fraction}", row.fraction in 0.0..1.0)
            }
        }
    }

    @Test
    fun `the two percentages always add to a hundred`() {
        val day = Day(listOf(Task("a")), 360)
        for (worked in listOf(0L, 60_000L, 95L * 60_000L, 359L * 60_000L)) {
            val board = barsFor(day, progress(worked, mapOf("a" to worked)))
            val done = board.day.donePercent.removeSuffix("%").toDouble()
            val left = board.day.leftPercent.removeSuffix("%").toDouble()
            assertEquals(100.0, done + left, 0.01)
        }
    }
}
