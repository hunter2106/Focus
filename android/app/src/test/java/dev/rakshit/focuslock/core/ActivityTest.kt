package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for the one number that says whether the hours were real.
 *
 * Most of this is a contract with desktop/focus/core/activity.py rather than
 * an opinion of its own. The laptop learns that you are here from GNOME's
 * idle counter and the phone from taps and scrolls, and that is the whole of
 * the difference: from the reading onwards both devices have to do identical
 * arithmetic, or one day's work would add up to two different days.
 */
class ActivityTest {

    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("activity.json")
        assertNotNull(
            "activity.json is missing. Generate it with tools/write_activity.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    private fun settingsFrom(raw: JSONObject) = FocusSettings(
        focusMinutes = raw.getInt("focus_minutes"),
        shortBreakMinutes = raw.getInt("short_break_minutes"),
        longBreakMinutes = raw.getInt("long_break_minutes"),
        focusBlocksPerSet = raw.getInt("focus_blocks_per_set"),
        sets = raw.getInt("sets"),
    )

    // -- the fixture both devices measure by ---------------------------

    @Test
    fun `the threshold and the gap are the same numbers on both devices`() {
        val fixture = fixture()
        assertEquals(fixture.getLong("idle_threshold_ms"), IDLE_THRESHOLD_MS)
        assertEquals(fixture.getLong("max_gap_ms"), MAX_GAP_MS)
    }

    @Test
    fun `every credit case matches what the pc credits`() {
        val cases = fixture().getJSONArray("credit")
        assertTrue("the fixture is suspiciously small", cases.length() > 15)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val previous = Sample(
                nowMs = case.getJSONObject("previous").getLong("now_ms"),
                idleMs = case.getJSONObject("previous").getLong("idle_ms"),
            )
            val current = Sample(
                nowMs = case.getJSONObject("current").getLong("now_ms"),
                idleMs = case.getJSONObject("current").getLong("idle_ms"),
            )
            val threshold = case.getLong("threshold_ms")

            assertEquals(
                "case $i clamped threshold",
                case.getLong("clamped_threshold_ms"),
                clampThreshold(threshold),
            )
            val credit = creditMs(previous, current, clampThreshold(threshold))
            assertEquals("case $i worked", case.getLong("worked_ms"), credit.workedMs)
            assertEquals("case $i watched", case.getLong("watched_ms"), credit.watchedMs)
            assertEquals(
                "case $i previous working",
                case.getBoolean("previous_working"),
                isWorking(previous.idleMs, clampThreshold(threshold)),
            )
            assertEquals(
                "case $i current working",
                case.getBoolean("current_working"),
                isWorking(current.idleMs, clampThreshold(threshold)),
            )
        }
    }

    @Test
    fun `every focus elapsed case matches the pc`() {
        val cases = fixture().getJSONArray("focus")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val plan = settingsFrom(case.getJSONObject("settings")).buildPlan()
            assertEquals(
                "case $i",
                case.getLong("focus_elapsed_ms"),
                focusElapsedMs(plan, case.getLong("elapsed_ms")),
            )
        }
    }

    @Test
    fun `every record case adds up the way the pc adds it up`() {
        val cases = fixture().getJSONArray("records")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            var record = ActivityRecord(startWallMs = 1_700_000_000_000L, task = "DSA")
            val spans = case.getJSONArray("spans")
            for (j in 0 until spans.length()) {
                val span = spans.getJSONObject(j)
                record = record.plus(
                    workedMs = span.getLong("worked_ms"),
                    watchedMs = span.getLong("watched_ms"),
                    task = span.getString("task"),
                )
            }
            assertEquals("case $i worked", case.getLong("worked_ms"), record.workedMs)
            assertEquals("case $i watched", case.getLong("watched_ms"), record.watchedMs)
            assertEquals(
                "case $i attributed",
                case.getLong("attributed_ms"),
                record.attributedMs,
            )
            assertEquals(
                "case $i unattributed",
                case.getLong("unattributed_ms"),
                record.unattributedMs,
            )
            val expected = case.getJSONObject("by_task")
            assertEquals("case $i task count", expected.length(), record.byTask.size)
            for (name in expected.keys()) {
                assertEquals(
                    "case $i task $name",
                    expected.getLong(name),
                    record.taskTimes[name],
                )
            }
        }
    }

    @Test
    fun `every studied case reads the same sentence as the pc`() {
        val cases = fixture().getJSONArray("studied")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val studied = Studied(
                workedMs = case.getLong("worked_ms"),
                watchedMs = case.getLong("watched_ms"),
                focusElapsedMs = case.getLong("focus_elapsed_ms"),
            )
            assertEquals("case $i percent", case.getInt("percent"), studied.percent)
            assertEquals(
                "case $i unwatched",
                case.getLong("unwatched_ms"),
                studied.unwatchedMs,
            )
            assertEquals("case $i words", case.getString("describe"), studied.describe())
        }
    }

    @Test
    fun `every day case totals the same way the pc totals it`() {
        val cases = fixture().getJSONArray("days")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val dayStart = case.getLong("day_start_wall_ms")
            val sessions = case.getJSONArray("sessions")
            val records = (0 until sessions.length()).map { j ->
                val raw = sessions.getJSONObject(j)
                val byTask = raw.getJSONObject("by_task")
                ActivityRecord(
                    startWallMs = raw.getLong("start_wall_ms"),
                    workedMs = raw.getLong("worked_ms"),
                    watchedMs = raw.getLong("worked_ms"),
                    byTask = byTask.keys().asSequence()
                        .map { name -> name to byTask.getLong(name) }
                        .sortedBy { it.first }
                        .toList(),
                )
            }
            assertEquals(
                "case $i today",
                case.getLong("worked_today_ms"),
                workedSince(records, dayStart),
            )
            val expected = case.getJSONObject("today_by_task")
            val found = workedByTaskSince(records, dayStart)
            assertEquals("case $i task count", expected.length(), found.size)
            for (name in expected.keys()) {
                assertEquals("case $i task $name", expected.getLong(name), found[name])
            }
        }
    }

    @Test
    fun `every badge reads exactly as the laptop's badge reads`() {
        // The line you glance at rather than read. Two devices wording this
        // differently would be two devices disagreeing in the one place it is
        // easiest to notice.
        val cases = fixture().getJSONArray("badges")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val raw = case.optJSONObject("studied")
            val live = LiveActivity(
                tracking = case.getBoolean("tracking"),
                working = case.getBoolean("working"),
                studied = raw?.let {
                    Studied(
                        workedMs = it.getLong("worked_ms"),
                        watchedMs = it.getLong("watched_ms"),
                        focusElapsedMs = it.getLong("focus_elapsed_ms"),
                    )
                },
                workedTodayMs = case.getLong("worked_today_ms"),
            )
            val badge = studiedBadge(live)
            assertEquals("case $i text", case.getString("text"), badge.text)
            assertEquals("case $i state", case.getString("state"), badge.state)
        }
    }

    // -- the rule itself -----------------------------------------------

    @Test
    fun `the instant the threshold is reached does not count`() {
        // Strictly less than, so fifteen seconds of stillness is already away.
        // Off by one here would quietly add a second to every stop.
        assertTrue(isWorking(IDLE_THRESHOLD_MS - 1))
        assertFalse(isWorking(IDLE_THRESHOLD_MS))
    }

    @Test
    fun `a negative idle reading is not treated as working`() {
        // No clock should produce one, and a reading that cannot be true is
        // not evidence that you are here.
        assertFalse(isWorking(-1))
        assertFalse(isWorking(-IDLE_THRESHOLD_MS))
    }

    @Test
    fun `the threshold is clamped rather than refused`() {
        assertEquals(5_000L, clampThreshold(0L))
        assertEquals(5_000L, clampThreshold(-1_000L))
        assertEquals(120_000L, clampThreshold(600_000L))
        assertEquals(10_000L, clampThreshold(10_000L))
    }

    @Test
    fun `a span with nothing watching credits nothing at all`() {
        // Not zero worked out of a minute watched, which would read as a
        // minute of sitting still. The difference is the whole point of
        // keeping two numbers.
        val credit = creditMs(Sample(0L, 0L), Sample(60_000L, 0L))
        assertEquals(0L, credit.workedMs)
        assertEquals(0L, credit.watchedMs)
    }

    @Test
    fun `worked time can never exceed watched time`() {
        // The property that keeps every share honest. Checked across the
        // whole grid rather than at a few points, because a clamp that is
        // wrong in one direction is easy to miss by example.
        for (idle in 0L..40_000L step 250L) {
            for (span in 1L..MAX_GAP_MS step 500L) {
                val credit = creditMs(Sample(100_000L, 0L), Sample(100_000L + span, idle))
                assertTrue(
                    "idle $idle span $span credited ${credit.workedMs} of ${credit.watchedMs}",
                    credit.workedMs <= credit.watchedMs,
                )
                assertTrue("idle $idle span $span went negative", credit.workedMs >= 0L)
            }
        }
    }

    @Test
    fun `sampling more often does not change the answer`() {
        // The credit comes from the clock, not from how many readings there
        // were, which is what lets the phone sample every five seconds while
        // the laptop samples every one. Someone tapping throughout earns the
        // same thirty seconds either way.
        val coarse = creditMs(Sample(0L, 0L), Sample(5_000L, 0L)).workedMs * 6
        var fine = 0L
        for (step in 0 until 30) {
            fine += creditMs(Sample(step * 1_000L, 0L), Sample((step + 1) * 1_000L, 0L)).workedMs
        }
        assertEquals(30_000L, coarse)
        assertEquals(30_000L, fine)
    }

    @Test
    fun `a stop is located to within one sampling interval`() {
        // The cost of sampling every five seconds rather than every second,
        // stated as a number rather than left as a feeling. Someone who
        // stops the instant after a reading is credited the rest of that
        // interval, and no more.
        val credit = creditMs(Sample(0L, 0L), Sample(5_000L, 5_000L))
        assertEquals(5_000L, credit.workedMs)
        assertEquals(5_000L, credit.watchedMs)
    }

    // -- the record ----------------------------------------------------

    @Test
    fun `task time cannot outgrow the time worked`() {
        // Structural rather than clamped: plus() is the only way to add
        // either number and it adds them together, so there is no sequence
        // of calls that writes down a record claiming otherwise.
        var record = ActivityRecord(startWallMs = 1L)
        record = record.plus(1_000L, 1_000L, task = "DSA")
        record = record.plus(0L, 4_000L, task = "DSA")
        record = record.plus(2_000L, 2_000L, task = "Javascript guide")
        assertEquals(3_000L, record.workedMs)
        assertEquals(7_000L, record.watchedMs)
        assertEquals(3_000L, record.attributedMs)
        assertTrue(record.attributedMs <= record.workedMs)
        assertEquals(0L, record.unattributedMs)
    }

    @Test
    fun `a span with no task is worked time that no bar claims`() {
        // The honest answer when the phone was in use but nothing was
        // chosen. Guessing a task here is the one failure that would make
        // every bar untrustworthy.
        val record = ActivityRecord(startWallMs = 1L).plus(5_000L, 5_000L)
        assertEquals(5_000L, record.workedMs)
        assertEquals(0L, record.attributedMs)
        assertEquals(5_000L, record.unattributedMs)
        assertTrue(record.byTask.isEmpty())
    }

    @Test
    fun `the per task figures are sorted so one record is one encoding`() {
        val record = ActivityRecord(startWallMs = 1L)
            .plus(1_000L, 1_000L, task = "zebra")
            .plus(1_000L, 1_000L, task = "apple")
            .plus(1_000L, 1_000L, task = "melon")
        assertEquals(listOf("apple", "melon", "zebra"), record.byTask.map { it.first })
    }

    @Test
    fun `a record is found by the session it belongs to`() {
        val records = listOf(
            ActivityRecord(startWallMs = 100L, workedMs = 1L),
            ActivityRecord(startWallMs = 200L, workedMs = 2L),
        )
        assertEquals(2L, recordFor(records, 200L)?.workedMs)
        assertNull(recordFor(records, 300L))
    }

    @Test
    fun `yesterday's sessions are not part of today`() {
        val dayStart = 1_700_000_000_000L
        val records = listOf(
            ActivityRecord(startWallMs = dayStart - 1L, workedMs = 99L, byTask = listOf("DSA" to 99L)),
            ActivityRecord(startWallMs = dayStart, workedMs = 10L, byTask = listOf("DSA" to 10L)),
        )
        assertEquals(10L, workedSince(records, dayStart))
        assertEquals(mapOf("DSA" to 10L), workedByTaskSince(records, dayStart))
    }

    // -- what the screen says ------------------------------------------

    @Test
    fun `nothing worked yet is a zero rather than an absence`() {
        // Ten minutes into a focus block with nothing credited is a real
        // zero, and the screen says so. Before any focus time there is no
        // question to answer yet, and it says that instead.
        val studied = studiedFor(null, 10 * MINUTE_MS)
        assertEquals(0L, studied.workedMs)
        assertEquals(10 * MINUTE_MS, studied.focusElapsedMs)
        assertEquals(0, studied.percent)
        assertEquals("Not in a focus block yet", studiedFor(null, 0L).describe())
    }

    @Test
    fun `a share over one is clamped rather than reported`() {
        // Cannot come from creditMs, which never credits more than it
        // watched, but a stored row must not be able to produce 140%.
        val studied = Studied(workedMs = 99L, watchedMs = 99L, focusElapsedMs = 10L)
        assertEquals(100, studied.percent)
        assertEquals(1.0, studied.share, 0.0)
    }

    @Test
    fun `a break does not count against the time worked`() {
        // The denominator is focus time, never the clock. Without this a
        // long break would read as fifteen minutes of failure.
        val plan = FocusSettings().buildPlan()
        val throughFirstBreak = 30 * MINUTE_MS
        assertEquals(25 * MINUTE_MS, focusElapsedMs(plan, throughFirstBreak))
        val studied = studiedFor(
            ActivityRecord(startWallMs = 1L, workedMs = 25 * MINUTE_MS, watchedMs = 25 * MINUTE_MS),
            // The wall clock time the blocks took, which is what the clock
            // keeps. focusElapsedMs is still the right answer to it while
            // nothing has stalled, and is still the fallback with no clock.
            focusElapsedMs(plan, throughFirstBreak),
        )
        assertEquals(100, studied.percent)
    }
}
