package dev.rakshit.focuslock.core

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for the day by day chart.
 *
 * Two halves. The first reads history.json and checks that this side draws
 * the same chart the laptop does, case for case and figure for figure. The
 * second tests the three things a reasonable implementation gets wrong, here
 * rather than only in Python, so that a mistake made on this side alone is
 * caught on this side alone:
 *
 *   the gap day        a day you did not work must be a bar of zero and not
 *                      an absent bar, or the chart closes the gap and the
 *                      streak counted from it is a lie.
 *   the day in flight  the last bar is today, and today has usually not met
 *                      a six hour goal yet.
 *   the derived edge   three hours is not a setting. It is half of six, and
 *                      moving the goal has to move the colour under it.
 */
class HistoryTest {

    private val minute = 60_000L
    private val hour = 60 * minute
    private val goalMinutes = 360
    private val goalMs = goalMinutes * minute
    private val today = 1796169600000L

    // -- the fixture both devices are drawn against --------------------

    /**
     * The contract with desktop/focus/core/history.py.
     *
     * Same arrangement as bars.json and allocations.json: the Python
     * generates it and tests itself against it, this tests against it too,
     * so a change on either side turns one of them red.
     */
    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("history.json")
        assertNotNull(
            "history.json is missing. Generate it with tools/write_history.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    /**
     * The case's records, through the real decoder rather than built by hand.
     *
     * decodeRecords is what reads the file on the phone, so a chart that
     * works on constructed records and not on decoded ones would be green
     * here and wrong on the device.
     */
    private fun recordsOf(case: JSONObject): List<ActivityRecord> {
        val rows: JSONArray = case.getJSONArray("records")
        return decodeRecords(JSONObject().put("version", 1).put("records", rows).toString())
    }

    private fun dayStartsOf(case: JSONObject): List<Long> {
        val raw = case.getJSONArray("day_starts")
        return (0 until raw.length()).map { raw.getLong(it) }
    }

    @Test
    fun `the fixture has cases to check`() {
        // So that a fixture that silently became empty cannot make every
        // other test in this class pass by iterating over nothing.
        val cases = fixture().getJSONArray("cases")
        assertTrue("history.json has no cases", cases.length() >= 15)
    }

    @Test
    fun `every bar matches the laptop`() {
        val cases = fixture().getJSONArray("cases")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val name = case.getString("name")
            val history = historyFor(
                recordsOf(case),
                dayStartsOf(case),
                case.getInt("daily_minutes"),
            )

            assertEquals("$name goal", case.getLong("goal_ms"), history.goalMs)
            assertEquals("$name scale", case.getLong("scale_ms"), history.scaleMs)
            assertEquals(
                "$name goal line",
                case.getInt("goal_height_percent").toLong(),
                Math.round(history.goalHeight * 100),
            )

            val wantedBars = case.getJSONArray("bars")
            assertEquals("$name bar count", wantedBars.length(), history.bars.size)
            for (d in 0 until wantedBars.length()) {
                val wanted = wantedBars.getJSONObject(d)
                val bar = history.bars[d]
                val where = "$name day $d"
                assertEquals(
                    "$where day start",
                    wanted.getLong("day_start_wall_ms"),
                    bar.dayStartWallMs,
                )
                assertEquals("$where worked", wanted.getLong("worked_ms"), bar.workedMs)
                assertEquals("$where watched", wanted.getLong("watched_ms"), bar.watchedMs)
                assertEquals("$where state", wanted.getString("state"), bar.state.wire)
                assertEquals(
                    "$where share",
                    wanted.getInt("share_percent").toLong(),
                    Math.round(bar.share * 100),
                )
                assertEquals("$where worked words", wanted.getString("worked"), bar.worked)
                assertEquals(
                    "$where height",
                    wanted.getInt("height_percent").toLong(),
                    Math.round(bar.height(history.scaleMs) * 100),
                )
                assertEquals(
                    "$where backdrop",
                    wanted.getInt("watched_height_percent").toLong(),
                    Math.round(bar.watchedHeight(history.scaleMs) * 100),
                )
                assertEquals("$where idle", wanted.getLong("idle_ms"), bar.idleMs)
                // Null and zero are different claims and the fixture carries
                // the difference, so read it as one rather than defaulting.
                if (wanted.isNull("effective_percent")) {
                    assertNull("$where effective", bar.effectivePercent)
                } else {
                    assertEquals(
                        "$where effective",
                        wanted.getInt("effective_percent"),
                        bar.effectivePercent,
                    )
                }
            }
        }
    }

    @Test
    fun `every figure beside the chart matches the laptop`() {
        val cases = fixture().getJSONArray("cases")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val name = case.getString("name")
            val history = historyFor(
                recordsOf(case),
                dayStartsOf(case),
                case.getInt("daily_minutes"),
            )

            assertEquals("$name days", case.getInt("days"), history.days)
            assertEquals("$name total", case.getLong("total_ms"), history.totalMs)
            assertEquals("$name watched", case.getLong("watched_ms"), history.watchedMs)
            assertEquals("$name average", case.getLong("average_ms"), history.averageMs)
            assertEquals(
                "$name weekly average",
                case.getLong("weekly_average_ms"),
                history.weeklyAverageMs,
            )
            assertEquals("$name week", case.getLong("week_ms"), history.weekMs)
            assertEquals(
                "$name previous week",
                case.getLong("previous_week_ms"),
                history.previousWeekMs,
            )
            assertEquals(
                "$name week change",
                case.getLong("week_change_ms"),
                history.weekChangeMs,
            )
            assertEquals("$name days met", case.getInt("days_met"), history.daysMet)
            assertEquals("$name best day", case.getLong("best_ms"), history.bestMs)
            assertEquals("$name streak", case.getInt("streak"), history.streak)
            assertEquals("$name best streak", case.getInt("best_streak"), history.bestStreak)
            assertEquals("$name busiest", case.getLong("busiest_ms"), history.busiestMs)
            assertEquals("$name idle", case.getLong("idle_ms"), history.idleMs)
            if (case.isNull("effective_percent")) {
                assertNull("$name effective", history.effectivePercent)
            } else {
                assertEquals(
                    "$name effective",
                    case.getInt("effective_percent"),
                    history.effectivePercent,
                )
            }
        }
    }

    @Test
    fun `every word beside the chart matches the laptop`() {
        val cases = fixture().getJSONArray("cases")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val name = case.getString("name")
            val history = historyFor(
                recordsOf(case),
                dayStartsOf(case),
                case.getInt("daily_minutes"),
            )
            assertEquals(
                "$name total words",
                case.getString("describe_total"),
                history.describeTotal(),
            )
            assertEquals(
                "$name average words",
                case.getString("describe_average"),
                history.describeAverage(),
            )
            assertEquals(
                "$name goal words",
                case.getString("describe_goal"),
                history.describeGoal(),
            )
            assertEquals(
                "$name streak words",
                case.getString("describe_streak"),
                history.describeStreak(),
            )
            assertEquals(
                "$name week words",
                case.getString("describe_week"),
                history.describeWeek(),
            )
            assertEquals(
                "$name effort words",
                case.getString("describe_effort"),
                history.describeEffort(),
            )
        }
    }

    // -- which colour a day gets ---------------------------------------

    @Test
    fun `exactly the goal is met and a millisecond short is not`() {
        assertEquals(DayState.MET, stateFor(goalMs, goalMs))
        assertEquals(DayState.PARTIAL, stateFor(goalMs - 1, goalMs))
    }

    @Test
    fun `exactly half the goal is partial and a millisecond under is missed`() {
        assertEquals(DayState.PARTIAL, stateFor(goalMs / 2, goalMs))
        assertEquals(DayState.MISSED, stateFor(goalMs / 2 - 1, goalMs))
    }

    @Test
    fun `no goal means nothing is ever met`() {
        // Rather than everything being met by dividing by zero.
        for (worked in listOf(0L, hour, 20 * hour)) {
            assertEquals(DayState.MISSED, stateFor(worked, 0L))
            assertEquals(DayState.MISSED, stateFor(worked, -1L))
        }
    }

    @Test
    fun `at the asked for goal the edges are six hours and three`() {
        assertEquals(DayState.MET, stateFor(6 * hour, goalMs))
        assertEquals(DayState.PARTIAL, stateFor(3 * hour, goalMs))
        assertEquals(DayState.MISSED, stateFor(3 * hour - 1, goalMs))
    }

    @Test
    fun `a four hour goal moves the orange edge to two`() {
        // The negative control for a hardcoded three hours. An implementation
        // with 3 * hour written in it passes the test above and fails here.
        val goal = 4 * hour
        assertEquals(DayState.PARTIAL, stateFor(2 * hour, goal))
        assertEquals(DayState.MISSED, stateFor(2 * hour - 1, goal))
        assertEquals(DayState.PARTIAL, stateFor(3 * hour, goal))
    }

    @Test
    fun `a ten hour goal moves it to five`() {
        val goal = 10 * hour
        assertEquals(DayState.PARTIAL, stateFor(5 * hour, goal))
        assertEquals(DayState.MISSED, stateFor(5 * hour - 1, goal))
        // Three hours, which the old wording called orange, is red here.
        assertEquals(DayState.MISSED, stateFor(3 * hour, goal))
    }

    @Test
    fun `the goal comes from the day settings and is clamped`() {
        assertEquals(goalMs, historyFor(emptyList(), window(today, 7), goalMinutes).goalMs)
        assertEquals(8 * hour, historyFor(emptyList(), window(today, 7), 480).goalMs)
        assertTrue(historyFor(emptyList(), window(today, 7), -5).goalMs > 0L)
        assertTrue(historyFor(emptyList(), window(today, 7), 0).goalMs > 0L)
    }

    // -- how tall the bar is -------------------------------------------

    @Test
    fun `a long day fills the bar rather than overflowing it`() {
        val bar = DayBar(dayStartWallMs = today, workedMs = 20 * hour, goalMs = goalMs)
        assertEquals(1.0, bar.share, 0.0001)
        // But the figure itself is not clamped.
        assertEquals(20 * hour, bar.workedMs)
    }

    @Test
    fun `no goal leaves the bar flat rather than dividing by zero`() {
        val bar = DayBar(dayStartWallMs = today, workedMs = 5 * hour, goalMs = 0L)
        assertEquals(0.0, bar.share, 0.0001)
    }

    // -- a day you did not work is still a day -------------------------

    private fun barsOf(vararg workedHours: Double, goal: Long = goalMs): List<DayBar> {
        val starts = window(today, workedHours.size)
        val records = starts.zip(workedHours.toList())
            .filter { (_, h) -> h > 0 }
            .map { (start, h) ->
                ActivityRecord(startWallMs = start + hour, workedMs = (h * hour).toLong())
            }
        return barsFor(records, starts, goal)
    }

    @Test
    fun `a gap day is a bar of zero and not a missing bar`() {
        val bars = barsOf(7.0, 0.0, 7.0)
        assertEquals(3, bars.size)
        assertEquals(listOf(7 * hour, 0L, 7 * hour), bars.map { it.workedMs })
    }

    @Test
    fun `and that gap breaks the streak`() {
        // The negative control for dropping empty days. An implementation
        // leaving the middle day out would see two consecutive met days.
        val bars = barsOf(7.0, 0.0, 7.0)
        assertEquals(1, longestStreak(bars))
        assertEquals(1, currentStreak(bars))
    }

    @Test
    fun `several sessions in one day add up`() {
        val starts = window(today, 1)
        val bars = barsFor(
            listOf(
                ActivityRecord(startWallMs = starts[0] + hour, workedMs = 2 * hour, watchedMs = 3 * hour),
                ActivityRecord(startWallMs = starts[0] + 5 * hour, workedMs = hour, watchedMs = hour),
            ),
            starts,
            goalMs,
        )
        assertEquals(3 * hour, bars[0].workedMs)
        assertEquals(4 * hour, bars[0].watchedMs)
    }

    @Test
    fun `work late on the last day still counts but tomorrow does not`() {
        val starts = window(today, 2)
        val late = starts.last() + DAY_MS - minute
        assertEquals(
            hour,
            barsFor(listOf(ActivityRecord(startWallMs = late, workedMs = hour)), starts, goalMs)
                .last().workedMs,
        )
        val tomorrow = starts.last() + DAY_MS
        assertEquals(
            0L,
            barsFor(listOf(ActivityRecord(startWallMs = tomorrow, workedMs = hour)), starts, goalMs)
                .sumOf { it.workedMs },
        )
    }

    @Test
    fun `a record before the window is ignored rather than folded in`() {
        val starts = window(today, 7)
        val old = ActivityRecord(startWallMs = starts.first() - 400 * DAY_MS, workedMs = 20 * hour)
        assertEquals(0L, barsFor(listOf(old), starts, goalMs).sumOf { it.workedMs })
    }

    @Test
    fun `no days asked for means no bars`() {
        val record = ActivityRecord(startWallMs = today, workedMs = hour)
        assertEquals(emptyList<DayBar>(), barsFor(listOf(record), emptyList(), goalMs))
    }

    // -- the day in flight ---------------------------------------------

    /** "mm.m" is met, met, missed, met. See the Python test for why. */
    private fun run(states: String): List<DayBar> {
        val starts = window(today, states.length)
        return starts.zip(states.toList()).map { (start, letter) ->
            val worked = when (letter) {
                'm' -> goalMs
                'p' -> (goalMs * PARTIAL_SHARE).toLong()
                else -> 0L
            }
            DayBar(dayStartWallMs = start, workedMs = worked, goalMs = goalMs)
        }
    }

    @Test
    fun `today not finished does not zero a run of good days`() {
        assertEquals(3, currentStreak(run("mmm.")))
    }

    @Test
    fun `today finished joins the run`() {
        assertEquals(4, currentStreak(run("mmmm")))
    }

    @Test
    fun `a miss before today still ends it`() {
        assertEquals(0, currentStreak(run("mmm..")))
    }

    @Test
    fun `yesterday alone counts while today is in flight`() {
        assertEquals(1, currentStreak(run("..m.")))
    }

    @Test
    fun `a partial day is not a streak day`() {
        // Orange is not green. The negative control for a streak written
        // against "did any work" rather than "met the goal".
        assertEquals(0, currentStreak(run("ppp")))
        assertEquals(0, longestStreak(run("ppp")))
    }

    @Test
    fun `no days at all`() {
        assertEquals(0, currentStreak(emptyList()))
        assertEquals(0, longestStreak(emptyList()))
    }

    @Test
    fun `the longest run is the longest and not the last`() {
        assertEquals(3, longestStreak(run("mmm.m")))
        assertEquals(3, longestStreak(run(".mmm.")))
    }

    // -- the figures ---------------------------------------------------

    private fun history(vararg workedHours: Double, goal: Int = goalMinutes): StudyHistory {
        val starts = window(today, workedHours.size)
        val records = starts.zip(workedHours.toList())
            .filter { (_, h) -> h > 0 }
            .map { (start, h) ->
                ActivityRecord(
                    startWallMs = start + hour,
                    workedMs = (h * hour).toLong(),
                    watchedMs = (h * hour).toLong() + minute,
                )
            }
        return historyFor(records, starts, goal)
    }

    @Test
    fun `the average counts the days you did nothing`() {
        // Two days of six hours across four days is three a day, not six.
        assertEquals(3 * hour, history(6.0, 0.0, 6.0, 0.0).averageMs)
    }

    @Test
    fun `the weekly average matches the total over exactly a week`() {
        val h = history(6.0, 6.0, 6.0, 6.0, 6.0, 6.0, 6.0)
        assertEquals(h.totalMs, h.weeklyAverageMs)
    }

    @Test
    fun `the week is the last seven days and not the whole fortnight`() {
        val hours = DoubleArray(7) { 1.0 } + DoubleArray(7) { 2.0 }
        val h = history(*hours)
        assertEquals(14 * hour, h.weekMs)
        assertEquals(7 * hour, h.previousWeekMs)
        assertEquals(7 * hour, h.weekChangeMs)
    }

    @Test
    fun `a short window reports no previous week`() {
        // Zero rather than a partial sum. Comparing this week against four
        // days of last week reports a fall that did not happen.
        val h = history(2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0)
        assertEquals(0L, h.previousWeekMs)
        assertEquals(0L, h.weekChangeMs)
    }

    @Test
    fun `an empty window has no figures and does not divide by zero`() {
        val empty = StudyHistory(bars = emptyList(), goalMs = goalMs)
        assertEquals(0L, empty.totalMs)
        assertEquals(0L, empty.averageMs)
        assertEquals(0L, empty.weeklyAverageMs)
        assertEquals(0L, empty.bestMs)
        assertEquals(0, empty.days)
        assertEquals("Nothing tracked yet", empty.describeTotal())
    }

    // -- the wording ---------------------------------------------------

    @Test
    fun `one day is not called days`() {
        assertTrue(history(6.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0).describeGoal().contains("1 of 7 day"))
        assertTrue(!history(6.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0).describeGoal().contains("1 days"))
        assertTrue(history(6.0).describeStreak().contains("1 day running"))
    }

    @Test
    fun `a broken streak still names the best`() {
        val text = history(6.0, 6.0, 6.0, 0.0, 0.0).describeStreak()
        assertTrue(text, text.contains("No streak"))
        assertTrue(text, text.contains("best 3"))
    }

    @Test
    fun `a running streak that is the best does not repeat itself`() {
        val text = history(6.0, 6.0, 6.0).describeStreak()
        assertTrue(text, text.contains("3 days running"))
        assertTrue(text, !text.contains("best"))
    }

    @Test
    fun `the week is worded up or down rather than signed`() {
        val better = history(*(DoubleArray(7) { 1.0 } + DoubleArray(7) { 3.0 })).describeWeek()
        val worse = history(*(DoubleArray(7) { 3.0 } + DoubleArray(7) { 1.0 })).describeWeek()
        assertTrue(better, better.contains("up"))
        assertTrue(worse, worse.contains("down"))
        assertTrue(worse, !worse.contains("-"))
    }

    // -- the window ----------------------------------------------------

    @Test
    fun `the window ends on the day given and is oldest first`() {
        val starts = window(today, WEEK_DAYS)
        assertEquals(today, starts.last())
        assertEquals(starts.sorted(), starts)
        assertEquals(WEEK_DAYS, starts.size)
    }

    @Test
    fun `the days are contiguous`() {
        val starts = window(today, MONTH_DAYS)
        val gaps = starts.zipWithNext { a, b -> b - a }.toSet()
        assertEquals(setOf(DAY_MS), gaps)
    }

    @Test
    fun `a nonsense length still gives one day`() {
        // So a bad setting cannot produce a chart with no bars, which would
        // read as "you have never worked".
        for (count in listOf(0, -1, -400)) {
            assertEquals(1, window(today, count).size)
        }
    }

    @Test
    fun `an unknown state on the wire reads as missed`() {
        // Rather than throwing. A fixture or a payload from a newer build
        // naming a state this one does not know should degrade to the
        // cautious answer, not crash the details screen.
        assertEquals(DayState.MISSED, DayState.from("sparkly"))
        assertEquals(DayState.MET, DayState.from("met"))
    }
}

/**
 * Which chart the details screen draws, and the wire it arrives on.
 *
 * Split from HistoryTest so a failure says whether the arithmetic broke or
 * the plumbing did.
 */
class HistoryWireTest {

    private val minute = 60_000L
    private val hour = 60 * minute
    private val today = 1796169600000L
    private val now = today + 12 * hour

    /**
     * Day totals as the laptop builds them: from the same records, not made
     * up alongside them.
     *
     * Writing the two independently made a day with no work carry a minute of
     * watched time on one side and none on the other, and the test that the
     * two routes agree failed on a difference the sender cannot produce.
     */
    private fun totals(vararg workedHours: Double): List<DayTotal> {
        val starts = window(today, workedHours.size)
        return barsFor(records(*workedHours), starts, 0L).map { bar ->
            DayTotal(
                dayStartWallMs = bar.dayStartWallMs,
                workedMs = bar.workedMs,
                watchedMs = bar.watchedMs,
            )
        }
    }

    private fun records(vararg workedHours: Double): List<ActivityRecord> {
        val starts = window(today, workedHours.size)
        return starts.zip(workedHours.toList())
            .filter { (_, h) -> h > 0 }
            .map { (start, h) ->
                ActivityRecord(
                    startWallMs = start + hour,
                    workedMs = (h * hour).toLong(),
                    watchedMs = (h * hour).toLong() + minute,
                )
            }
    }

    // -- the two routes have to agree ----------------------------------

    @Test
    fun `totals draw the same chart the records do`() {
        // The sender has records and the receiver has totals. If these two
        // ever disagree the phone and the laptop show different fortnights.
        val starts = window(today, 7)
        val fromRecords = historyFor(records(6.0, 0.0, 3.0, 7.0, 0.0, 0.0, 6.0), starts, 360)
        val fromTotals = historyFromTotals(totals(6.0, 0.0, 3.0, 7.0, 0.0, 0.0, 6.0), starts, 360)
        assertEquals(
            fromRecords.bars.map { Triple(it.workedMs, it.watchedMs, it.state) },
            fromTotals.bars.map { Triple(it.workedMs, it.watchedMs, it.state) },
        )
        assertEquals(fromRecords.streak, fromTotals.streak)
        assertEquals(fromRecords.scaleMs, fromTotals.scaleMs)
    }

    @Test
    fun `a total for a day outside the window is ignored`() {
        val starts = window(today, 3)
        val stray = DayTotal(dayStartWallMs = today - 100 * DAY_MS, workedMs = 20 * hour)
        val chart = historyFromTotals(totals(1.0, 1.0, 1.0) + stray, starts, 360)
        assertEquals(3 * hour, chart.totalMs)
    }

    // -- reading it off the wire ---------------------------------------

    @Test
    fun `a chart parses back out of what the daemon sends`() {
        val json = """
            {"days":[
              {"day_start_wall_ms":$today,"worked_ms":${6 * hour},"watched_ms":${7 * hour}}
            ],"daily_minutes":360,"reported_wall_ms":$now}
        """.trimIndent()
        val report = parseHistoryReport(json, now)
        assertNotNull(report)
        assertEquals(1, report!!.days.size)
        assertEquals(360, report.dailyMinutes)
        assertEquals(6 * hour, report.days[0].workedMs)
    }

    @Test
    fun `the arrival time is this phone's clock and not the laptop's`() {
        // A laptop running ten minutes fast would otherwise hand this phone
        // a chart that looked stale the moment it arrived.
        val json = """{"days":[{"day_start_wall_ms":$today,"worked_ms":1}],
            "daily_minutes":360,"reported_wall_ms":${now - 3 * 3_600_000L}}""".trimIndent()
        val report = parseHistoryReport(json, now)!!
        assertEquals(now, report.receivedWallMs)
        assertTrue(report.fresh(now))
    }

    @Test
    fun `rubbish on the wire is no chart rather than a crash`() {
        for (text in listOf(null, "", "   ", "{", "[]", "null", """{"days":[]}""")) {
            assertEquals(text ?: "null", null, parseHistoryReport(text, now))
        }
    }

    @Test
    fun `one unreadable day costs that day and not the chart`() {
        val json = """
            {"days":[
              {"day_start_wall_ms":$today,"worked_ms":${hour}},
              {"worked_ms":500},
              {"day_start_wall_ms":${today + DAY_MS},"worked_ms":${2 * hour}}
            ],"daily_minutes":360}
        """.trimIndent()
        val report = parseHistoryReport(json, now)!!
        assertEquals(2, report.days.size)
    }

    @Test
    fun `days arrive sorted even when they are sent out of order`() {
        val json = """
            {"days":[
              {"day_start_wall_ms":${today + DAY_MS},"worked_ms":1},
              {"day_start_wall_ms":$today,"worked_ms":2}
            ],"daily_minutes":360}
        """.trimIndent()
        val report = parseHistoryReport(json, now)!!
        assertEquals(listOf(today, today + DAY_MS), report.days.map { it.dayStartWallMs })
    }

    // -- which source wins ---------------------------------------------

    @Test
    fun `the laptop wins while its answer is fresh`() {
        val starts = window(today, 3)
        val remote = HistoryReport(totals(6.0, 6.0, 6.0), 360, now)
        val chart = chartToDraw(remote, records(1.0, 1.0, 1.0), starts, 360, now)
        assertEquals(18 * hour, chart.totalMs)
    }

    @Test
    fun `a shut laptop falls back to this phone's own records`() {
        val starts = window(today, 3)
        val stale = HistoryReport(totals(6.0, 6.0, 6.0), 360, now - HISTORY_STALE_MS - 1)
        val chart = chartToDraw(stale, records(1.0, 1.0, 1.0), starts, 360, now)
        assertEquals(3 * hour, chart.totalMs)
    }

    @Test
    fun `no laptop answer at all falls back too`() {
        val starts = window(today, 3)
        val chart = chartToDraw(null, records(1.0, 1.0, 1.0), starts, 360, now)
        assertEquals(3 * hour, chart.totalMs)
    }

    @Test
    fun `the two are never added together`() {
        // The negative control. Both devices measure the same hours, so a sum
        // would double every day worked with the phone beside you and call a
        // three hour day a six hour one.
        val starts = window(today, 3)
        val remote = HistoryReport(totals(3.0, 3.0, 3.0), 360, now)
        val chart = chartToDraw(remote, records(3.0, 3.0, 3.0), starts, 360, now)
        assertEquals(9 * hour, chart.totalMs)
        assertTrue(chart.bars.none { it.met })
    }

    @Test
    fun `the goal follows the source`() {
        // A chart drawn from the laptop's days is judged by the laptop's
        // goal, because that is the pair the laptop sent.
        val starts = window(today, 2)
        val remote = HistoryReport(totals(5.0, 5.0), 240, now)
        assertEquals(4 * hour, chartToDraw(remote, emptyList(), starts, 600, now).goalMs)
        assertEquals(
            10 * hour,
            chartToDraw(null, emptyList(), starts, 600, now).goalMs,
        )
    }

    @Test
    fun `an empty remote chart is treated as no answer`() {
        val starts = window(today, 3)
        val empty = HistoryReport(emptyList(), 360, now)
        val chart = chartToDraw(empty, records(2.0, 2.0, 2.0), starts, 360, now)
        assertEquals(6 * hour, chart.totalMs)
    }
}

/**
 * The gap between sitting and working, checked on this side rather than
 * only through the fixture.
 *
 * The fixture proves the two devices agree. These prove this device is right
 * about the cases the fixture would still pass if both sides were wrong
 * together, which is the one thing a shared fixture cannot catch.
 */
class SittingAgainstWorkingTest {

    private val hour = 3_600_000L

    private fun bar(workedHours: Double, watchedHours: Double, goalHours: Double = 6.0) =
        DayBar(
            dayStartWallMs = 0L,
            workedMs = (workedHours * hour).toLong(),
            watchedMs = (watchedHours * hour).toLong(),
            goalMs = (goalHours * hour).toLong(),
        )

    private fun history(vararg pairs: Pair<Double, Double>, goalHours: Double = 6.0) =
        StudyHistory(
            bars = pairs.mapIndexed { index, (worked, watched) ->
                DayBar(
                    dayStartWallMs = index * DAY_MS,
                    workedMs = (worked * hour).toLong(),
                    watchedMs = (watched * hour).toLong(),
                    goalMs = (goalHours * hour).toLong(),
                )
            },
            goalMs = (goalHours * hour).toLong(),
        )

    @Test
    fun `the gap is the watching you did not work through`() {
        assertEquals(7 * hour, bar(2.0, 9.0).idleMs)
    }

    @Test
    fun `a day you worked every watched minute has no gap`() {
        assertEquals(0L, bar(5.0, 5.0).idleMs)
    }

    @Test
    fun `a figure that came back wrong cannot draw downwards`() {
        assertEquals(0L, bar(9.0, 2.0).idleMs)
    }

    @Test
    fun `the share is worked over watched, rounded half up`() {
        assertEquals(50, bar(4.0, 8.0).effectivePercent)
        // 37.5%, which Java rounds up and Python rounds to even. Written out
        // in both, so both say 38.
        assertEquals(38, bar(3.0, 8.0).effectivePercent)
    }

    @Test
    fun `nothing watched is unknown and not nought percent`() {
        assertNull(bar(0.0, 0.0).effectivePercent)
    }

    @Test
    fun `but watched and not worked really is nought percent`() {
        assertEquals(0, bar(0.0, 7.0).effectivePercent)
    }

    @Test
    fun `the backdrop stands above the bar and below the ceiling`() {
        val chart = history(2.0 to 9.0)
        val only = chart.bars.first()
        assertTrue(only.watchedHeight(chart.scaleMs) > only.height(chart.scaleMs))
        assertTrue(only.watchedHeight(chart.scaleMs) < 1.0)
        assertTrue(only.watchedHeight(chart.scaleMs) > 0.85)
    }

    @Test
    fun `the scale makes room for the tallest backdrop`() {
        assertEquals(9 * hour, history(2.0 to 9.0).busiestMs)
    }

    @Test
    fun `a window adds its gaps day by day`() {
        assertEquals(8 * hour, history(2.0 to 9.0, 3.0 to 4.0, 0.0 to 0.0).idleMs)
    }

    @Test
    fun `one impossible day cannot pay for another's idling`() {
        assertEquals(7 * hour, history(9.0 to 2.0, 1.0 to 8.0).idleMs)
    }

    @Test
    fun `the words lead with the share and follow with the waste`() {
        assertEquals(
            "22% effective · 7 h idle in focus blocks",
            history(2.0 to 9.0).describeEffort(),
        )
    }

    @Test
    fun `nothing wasted does not say nought seconds idle`() {
        assertEquals("100% effective", history(5.0 to 5.0).describeEffort())
    }

    @Test
    fun `nothing watched says so rather than claiming nought percent`() {
        assertEquals("Nothing watched yet", history(0.0 to 0.0).describeEffort())
    }
}
