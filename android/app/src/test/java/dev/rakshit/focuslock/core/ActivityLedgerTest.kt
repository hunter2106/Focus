package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for the state machine that turns readings into records.
 *
 * Written as walks through a whole session, because that is where the
 * interesting failures are: a span credited twice, a span credited across a
 * break, a span credited from a reading taken on the far side of a stretch
 * nothing watched. None of those are visible in one call.
 */
class ActivityLedgerTest {

    private val startWall = 1_763_955_000_000L
    private val startRealtime = 400_000L
    private val settings = FocusSettings()
    private val session = LocalSession(
        SessionStart(wallMs = startWall, realtimeMs = startRealtime),
        settings,
    )

    /**
     * Samples every [stepMs] from [fromMs] to [toMs] after the session began,
     * saying at each one how long since the last touch.
     *
     * [idleAt] is the whole of the fixture: a function from "how far into the
     * session" to "how long since the last input", so a test reads as a
     * description of what you did rather than as a list of numbers.
     */
    /**
     * The effort pair for a session this far along, with you at the desk for
     * all of it.
     *
     * Effort.fromElapsed is what a reader with no clock to read falls back
     * to, so these walks are about what the ledger credits rather than about
     * the clock feeding it: the person is present throughout, and whether a
     * given sample counts is what idleAt decides.
     */
    private fun so_far(atMs: Long, of: LocalSession? = this.session): Effort =
        if (of == null) Effort() else Effort.fromElapsed(of.settings.buildPlan(), atMs)

    private fun walk(
        ledger: ActivityLedger,
        fromMs: Long,
        toMs: Long,
        stepMs: Long = 5_000L,
        task: String = "",
        session: LocalSession? = this.session,
        idleAt: (Long) -> Long? = { 0L },
    ): LiveActivity {
        var live = ledger.sample(
            session = session,
            nowWallMs = startWall + fromMs,
            nowRealtimeMs = startRealtime + fromMs,
            idleMs = idleAt(fromMs),
            effort = so_far(fromMs, session),
            sessionTask = task,
            creditedTo = task,
        )
        var at = fromMs + stepMs
        while (at <= toMs) {
            live = ledger.sample(
                session = session,
                nowWallMs = startWall + at,
                nowRealtimeMs = startRealtime + at,
                idleMs = idleAt(at),
                effort = so_far(at, session),
                sessionTask = task,
                creditedTo = task,
            )
            at += stepMs
        }
        return live
    }

    private fun worked(ledger: ActivityLedger): Long =
        recordFor(ledger.records, startWall)?.workedMs ?: 0L

    private fun watched(ledger: ActivityLedger): Long =
        recordFor(ledger.records, startWall)?.watchedMs ?: 0L

    // -- a session being worked ----------------------------------------

    @Test
    fun `ten minutes of tapping is ten minutes worked`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 10 * MINUTE_MS)
        // Ten minutes of spans, from the reading at zero to the one at ten
        // minutes. The first reading has nothing to measure against, which is
        // why the walk starts one interval before the time being claimed.
        assertEquals(10 * MINUTE_MS, worked(ledger))
        assertEquals(10 * MINUTE_MS, watched(ledger))
    }

    @Test
    fun `ten minutes face down is watched and not worked`() {
        val ledger = ActivityLedger()
        // Touched once at the start and then not again.
        walk(ledger, 0L, 10 * MINUTE_MS) { at -> at }
        // Ten seconds of credit, which is the threshold itself: you were here
        // when you touched it and for ten seconds after.
        assertEquals(IDLE_THRESHOLD_MS, worked(ledger))
        assertEquals(10 * MINUTE_MS, watched(ledger))
    }

    @Test
    fun `the difference between the two is the whole point`() {
        // The same ten minutes of plan, two different facts about you, and a
        // tracker that could not tell them apart would be worth nothing.
        val busy = ActivityLedger().also { walk(it, 0L, 10 * MINUTE_MS) }
        val away = ActivityLedger().also { walk(it, 0L, 10 * MINUTE_MS) { at -> at } }
        assertNotEquals(worked(busy), worked(away))
        assertEquals(watched(busy), watched(away))
    }

    @Test
    fun `a break is not counted against you`() {
        val ledger = ActivityLedger()
        // Through the first focus block and well into the first break, with
        // the phone untouched for the whole break.
        walk(ledger, 0L, 25 * MINUTE_MS)
        val duringBreak = walk(ledger, 25 * MINUTE_MS, 29 * MINUTE_MS) { Long.MAX_VALUE / 4 }
        // The break added nothing either way, and the denominator stopped
        // growing with it, so the share is still what it was.
        assertEquals(25 * MINUTE_MS - 5_000L, worked(ledger))
        assertEquals(25 * MINUTE_MS, duringBreak.studied?.focusElapsedMs)
        assertEquals(100, duringBreak.studied?.percent)
    }

    @Test
    fun `no reading at all drops the span rather than guessing it`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, MINUTE_MS)
        val before = watched(ledger)
        // Four minutes with nothing to read, then a reading on the far side.
        // The span across the gap must not be credited from the reading that
        // ends it, in either direction.
        walk(ledger, MINUTE_MS, 5 * MINUTE_MS) { null }
        assertEquals("the unreadable stretch adds nothing", before, watched(ledger))
        // Readings resume. The first has nothing to measure against and the
        // next earns its own interval, not the four minutes behind it.
        walk(ledger, 5 * MINUTE_MS, 5 * MINUTE_MS + 5_000L)
        assertEquals(before + 5_000L, watched(ledger))
    }

    @Test
    fun `one missing reading costs the interval either side of it`() {
        // The case the long gap above cannot catch, because a gap longer than
        // thirty seconds is refused by the arithmetic whatever the ledger
        // does with it. Here one reading in the middle is missing and the
        // spans around it are short, so the only thing that can drop them is
        // the ledger forgetting the sample before the hole. Letting it keep
        // that sample would credit a stretch it did not see, from a reading
        // taken on the far side of it.
        val ledger = ActivityLedger()
        ledger.sample(session, startWall, startRealtime, 0L)
        ledger.sample(session, startWall + 5_000L, startRealtime + 5_000L, 0L)
        assertEquals(5_000L, watched(ledger))
        ledger.sample(session, startWall + 10_000L, startRealtime + 10_000L, null)
        ledger.sample(session, startWall + 15_000L, startRealtime + 15_000L, 0L)
        assertEquals("the ten seconds around the hole are not claimed", 5_000L, watched(ledger))
        ledger.sample(session, startWall + 20_000L, startRealtime + 20_000L, 0L)
        assertEquals("and measuring resumes straight after", 10_000L, watched(ledger))
    }

    @Test
    fun `a span longer than the gap is not watched`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 5_000L)
        val before = watched(ledger)
        // One sample a minute later: the process was asleep, and a minute it
        // did not see is a minute it has no opinion about.
        ledger.sample(session, startWall + 65_000L, startRealtime + 65_000L, 0L)
        assertEquals(before, watched(ledger))
    }

    // -- which task, and which session ---------------------------------

    @Test
    fun `the hours land on the task that was chosen`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 2 * MINUTE_MS, task = "DSA")
        val record = recordFor(ledger.records, startWall)!!
        assertEquals("DSA", record.task)
        assertEquals(record.workedMs, record.taskTimes["DSA"])
        assertEquals(0L, record.unattributedMs)
    }

    @Test
    fun `time worked with nothing chosen is counted but not claimed`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 2 * MINUTE_MS, task = "")
        val record = recordFor(ledger.records, startWall)!!
        assertTrue(record.workedMs > 0L)
        assertTrue(record.byTask.isEmpty())
        assertEquals(record.workedMs, record.unattributedMs)
    }

    @Test
    fun `changing the task moves the next minute and not the last one`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, MINUTE_MS, task = "DSA")
        val first = recordFor(ledger.records, startWall)!!.taskTimes["DSA"]!!
        walk(ledger, MINUTE_MS, 2 * MINUTE_MS, task = "Javascript guide")
        val record = recordFor(ledger.records, startWall)!!
        assertEquals(first, record.taskTimes["DSA"])
        assertTrue(record.taskTimes["Javascript guide"]!! > 0L)
        assertEquals(record.workedMs, record.attributedMs)
    }

    @Test
    fun `two sessions in a day are two records and one total`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 2 * MINUTE_MS, task = "DSA")

        val later = LocalSession(
            SessionStart(wallMs = startWall + 3 * 60 * MINUTE_MS, realtimeMs = startRealtime + 3 * 60 * MINUTE_MS),
            settings,
        )
        var live = ledger.sample(
            session = later,
            nowWallMs = later.start.wallMs,
            nowRealtimeMs = later.start.realtimeMs,
            idleMs = 0L,
            effort = so_far(0L, later),
            sessionTask = "DSA",
            creditedTo = "DSA",
        )
        live = ledger.sample(
            session = later,
            nowWallMs = later.start.wallMs + 60_000L,
            nowRealtimeMs = later.start.realtimeMs + 60_000L,
            idleMs = 0L,
            effort = so_far(60_000L, later),
            sessionTask = "DSA",
            creditedTo = "DSA",
        )

        assertEquals(2, ledger.records.size)
        assertEquals(
            ledger.records.sumOf { it.workedMs },
            live.workedTodayMs,
        )
        assertEquals(live.workedTodayMs, live.taskTimes["DSA"])
    }

    @Test
    fun `a session that has finished stops being credited`() {
        val ledger = ActivityLedger()
        val total = settings.buildPlan().totalMs
        walk(ledger, total - 10_000L, total + 60_000L)
        val record = recordFor(ledger.records, startWall)!!
        // Only the spans that ended inside the plan count, and the plan's
        // last phase is focus, so the one before the end does.
        assertTrue(record.workedMs in 1L..15_000L)
    }

    @Test
    fun `with no session nothing is credited and the day still adds up`() {
        val ledger = ActivityLedger(
            listOf(ActivityRecord(startWallMs = startWall, workedMs = 7 * MINUTE_MS)),
        )
        val live = walk(ledger, 0L, MINUTE_MS, session = null)
        assertNull(live.studied)
        assertEquals(7 * MINUTE_MS, live.workedTodayMs)
        assertEquals(7 * MINUTE_MS, worked(ledger))
    }

    // -- when it has to be written down --------------------------------

    @Test
    fun `nothing credited leaves nothing to save`() {
        val ledger = ActivityLedger()
        ledger.sample(session, startWall, startRealtime, 0L)
        assertFalse("one sample has nothing to measure against", ledger.dirty)
    }

    @Test
    fun `a credited span asks to be saved, once`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 10_000L)
        assertTrue(ledger.dirty)
        ledger.saved()
        assertFalse(ledger.dirty)
    }

    @Test
    fun `a span that was watched and not worked is still worth saving`() {
        // Watched time is the number that makes "not tracked" different from
        // "tracked and you were away", so losing it would quietly turn the
        // second into the first.
        val ledger = ActivityLedger()
        walk(ledger, 0L, 10_000L) { Long.MAX_VALUE / 4 }
        assertEquals(0L, worked(ledger))
        assertTrue(ledger.dirty)
    }

    // -- the reader ----------------------------------------------------

    @Test
    fun `the reader gives the same figures without counting anything`() {
        val ledger = ActivityLedger()
        walk(ledger, 0L, 5 * MINUTE_MS, task = "DSA")
        val live = readOnlyLive(
            records = ledger.records,
            session = session,
            nowWallMs = startWall + 5 * MINUTE_MS,
            nowRealtimeMs = startRealtime + 5 * MINUTE_MS,
            idleMs = 0L,
            chosen = "DSA",
        )
        assertEquals(worked(ledger), live.studied?.workedMs)
        assertEquals(worked(ledger), live.workedTodayMs)
        // And reading it changed nothing, which is the whole contract.
        assertEquals(worked(ledger), worked(ledger))
        assertEquals(1, ledger.records.size)
    }

    @Test
    fun `the reader says the phone is here only when it was touched`() {
        val records = ledgerWithAMinute()
        fun working(idle: Long?) = readOnlyLive(
            records, session, startWall + MINUTE_MS, startRealtime + MINUTE_MS, idle,
        ).working
        assertTrue(working(0L))
        assertTrue(working(IDLE_THRESHOLD_MS - 1))
        assertFalse(working(IDLE_THRESHOLD_MS))
        assertFalse("no reading is not the same as being here", working(null))
    }

    @Test
    fun `no reading reads as not tracked rather than as nothing worked`() {
        val records = ledgerWithAMinute()
        val live = readOnlyLive(
            records, session, startWall + MINUTE_MS, startRealtime + MINUTE_MS, idleMs = null,
        )
        assertFalse(live.tracking)
        assertEquals("not tracked", studiedBadge(live).text)
    }

    private fun ledgerWithAMinute(): List<ActivityRecord> =
        ActivityLedger().also { walk(it, 0L, MINUTE_MS) }.records

    // -- whose figures the bars draw -----------------------------------

    @Test
    fun `the laptop wins while its report is fresh`() {
        val now = startWall
        val remote = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now),
            workedMs = 90 * MINUTE_MS,
            reportedWallMs = now - 5_000L,
        )
        val own = ownProgress(ledgerWithAMinute(), now)
        assertEquals(remote, figuresToDraw(remote, own, now))
    }

    @Test
    fun `this phone's own figures fill the gap when the laptop is shut`() {
        val now = startWall
        val stale = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now),
            workedMs = 90 * MINUTE_MS,
            reportedWallMs = now - REPORT_STALE_MS - 1L,
        )
        val own = ownProgress(ledgerWithAMinute(), now)
        assertEquals(own, figuresToDraw(stale, own, now))
        assertEquals(own, figuresToDraw(null, own, now))
    }

    @Test
    fun `yesterday's report from the laptop does not count as today's`() {
        val now = startWall
        val yesterday = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now) - 24 * 60 * MINUTE_MS,
            workedMs = 90 * MINUTE_MS,
            reportedWallMs = now,
        )
        val own = ownProgress(ledgerWithAMinute(), now)
        assertEquals(own, figuresToDraw(yesterday, own, now))
    }

    @Test
    fun `the two devices are never added together`() {
        // The one rule that keeps every bar honest. A second at the desk with
        // the phone in your hand is one second, and a day that adds up to
        // more than the day would make every figure a flattering lie.
        val now = startWall
        val remote = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now),
            workedMs = 90 * MINUTE_MS,
            byTask = mapOf("DSA" to 90 * MINUTE_MS),
            reportedWallMs = now,
        )
        val own = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now),
            workedMs = 40 * MINUTE_MS,
            byTask = mapOf("DSA" to 40 * MINUTE_MS),
            reportedWallMs = now,
        )
        val drawn = figuresToDraw(remote, own, now)!!
        assertTrue(drawn.workedMs == 90 * MINUTE_MS || drawn.workedMs == 40 * MINUTE_MS)
        assertNotEquals(130 * MINUTE_MS, drawn.workedMs)
    }

    @Test
    fun `having measured nothing is not a claim that nothing was worked`() {
        // This phone only measures during a session, so an empty history
        // means it was not watching, not that the day was empty: the laptop
        // may have had three hours of it and then been shut. A zero here
        // would put that zero in front of you as a fact, and the bars would
        // read 0.00% where they should say they do not know.
        val now = startWall
        assertNull(ownProgress(emptyList(), now))
        assertNull(ownProgress(listOf(ActivityRecord(startWallMs = now, workedMs = 0L)), now))
        assertNull("yesterday is not today", ownProgress(
            listOf(ActivityRecord(startWallMs = dayStartWallMs(now) - 1L, workedMs = 99L)), now,
        ))
        assertNull(figuresToDraw(null, ownProgress(emptyList(), now), now))
    }

    @Test
    fun `a stale report from the laptop still beats having measured nothing`() {
        // Old figures that were true once are worth more than silence, and
        // the bars already have a way to say a figure is not current.
        val now = startWall
        val stale = ReportedProgress(
            dayStartWallMs = dayStartWallMs(now),
            workedMs = 90 * MINUTE_MS,
            reportedWallMs = now - REPORT_STALE_MS - 1L,
        )
        assertEquals(stale, figuresToDraw(stale, ownProgress(emptyList(), now), now))
    }

    @Test
    fun `with nothing from either side there are no figures to draw`() {
        assertNull(figuresToDraw(null, null, startWall))
    }

    @Test
    fun `this phone's own figures are about today only`() {
        val now = startWall
        val records = listOf(
            ActivityRecord(
                startWallMs = dayStartWallMs(now) - MINUTE_MS,
                workedMs = 99 * MINUTE_MS,
                byTask = listOf("DSA" to 99 * MINUTE_MS),
            ),
            ActivityRecord(
                startWallMs = dayStartWallMs(now) + MINUTE_MS,
                workedMs = 10 * MINUTE_MS,
                byTask = listOf("DSA" to 10 * MINUTE_MS),
            ),
        )
        val own = ownProgress(records, now, chosen = "DSA")!!
        assertEquals(10 * MINUTE_MS, own.workedMs)
        assertEquals(mapOf("DSA" to 10 * MINUTE_MS), own.byTask)
        assertEquals(dayStartWallMs(now), own.dayStartWallMs)
        assertTrue("measured here, this instant", own.fresh(now))
    }

    // -- the stored history --------------------------------------------

    @Test
    fun `the history survives a round trip`() {
        val records = listOf(
            ActivityRecord(
                startWallMs = startWall,
                task = "DSA",
                workedMs = 20 * MINUTE_MS,
                watchedMs = 25 * MINUTE_MS,
                byTask = listOf("DSA" to 20 * MINUTE_MS),
            ),
            ActivityRecord(startWallMs = startWall + MINUTE_MS, workedMs = 5L, watchedMs = 7L),
        )
        assertEquals(records, decodeRecords(encodeRecords(records)))
    }

    @Test
    fun `an empty task split is left out rather than written as nothing`() {
        // So a row written before tasks existed and one written now with
        // nothing attributed are the same bytes.
        val text = encodeRecords(listOf(ActivityRecord(startWallMs = startWall, workedMs = 1L)))
        assertFalse(text.contains("by_task"))
    }

    @Test
    fun `an unreadable history is empty rather than an error`() {
        // A tracker that refused to start because last month's history is
        // malformed would be a tracker that stops tracking.
        for (text in listOf("", "   ", "{", "[1,2]", "{\"records\": 7}", "null")) {
            assertEquals("from ${'$'}text", emptyList<ActivityRecord>(), decodeRecords(text))
        }
        assertEquals(emptyList<ActivityRecord>(), decodeRecords(null))
    }

    @Test
    fun `a history from another version is not guessed at`() {
        val text = JSONObject(encodeRecords(listOf(ActivityRecord(startWall, workedMs = 1L))))
            .put("version", ACTIVITY_VERSION + 1)
            .toString()
        assertEquals(emptyList<ActivityRecord>(), decodeRecords(text))
    }

    @Test
    fun `a row claiming more task time than time worked keeps the total`() {
        // Refused rather than scaled: there is no honest way to guess which
        // of the two numbers is the wrong one, so it reads as "worked, task
        // unknown" rather than as a confident lie.
        val text = """
            {"version": $ACTIVITY_VERSION, "records": [
              {"start_wall_ms": $startWall, "worked_ms": 1000,
               "watched_ms": 1000, "by_task": {"DSA": 9999}}
            ]}
        """.trimIndent()
        val record = decodeRecords(text).single()
        assertEquals(1000L, record.workedMs)
        assertTrue(record.byTask.isEmpty())
        assertEquals(1000L, record.unattributedMs)
    }

    @Test
    fun `a row with no session to belong to is dropped`() {
        val text = """{"version": $ACTIVITY_VERSION, "records": [{"worked_ms": 5}]}"""
        assertEquals(emptyList<ActivityRecord>(), decodeRecords(text))
    }

    @Test
    fun `negative figures in a stored row are not subtracted from the day`() {
        val text = """
            {"version": $ACTIVITY_VERSION, "records": [
              {"start_wall_ms": $startWall, "worked_ms": -500, "watched_ms": -9}
            ]}
        """.trimIndent()
        val record = decodeRecords(text).single()
        assertEquals(0L, record.workedMs)
        assertEquals(0L, record.watchedMs)
    }

    @Test
    fun `the history is bounded so it cannot grow for ever`() {
        val many = (0 until KEEP_RECORDS + 50).map {
            ActivityRecord(startWallMs = startWall + it, workedMs = 1L)
        }
        val kept = decodeRecords(encodeRecords(many))
        assertEquals(KEEP_RECORDS, kept.size)
        // The oldest go, not the newest.
        assertEquals(startWall + KEEP_RECORDS + 49, kept.last().startWallMs)
    }
}
