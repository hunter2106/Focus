package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SegmentsTest {

    private val start = SessionStart(wallMs = 1_700_000_000_000L, realtimeMs = 400_000L)

    private fun boardAt(
        elapsedMs: Long,
        settings: FocusSettings = FocusSettings(),
    ): SegmentBoard = segmentsFor(
        session = LocalSession(start, settings),
        // The strip is drawn from the effort banked, and these cases were
        // written when that was the time since the session began. Handing
        // the same number in keeps every one of them meaning what it did.
        effectiveMs = elapsedMs,
    )

    // -- the fixture both devices draw from ----------------------------

    /**
     * The contract with desktop/focus/core/display.py.
     *
     * The strip is a picture of the same plan on both screens, so the boxes,
     * their states, the widths and the caption all come from one place. The
     * Python generates this file and tests itself against it, this tests
     * against it too, so a change on either side turns one of them red.
     */
    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("segments.json")
        assertNotNull(
            "segments.json is missing. Generate it with tools/write_segments.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    @Test
    fun `every block case matches what the pc draws`() {
        val cases = fixture().getJSONArray("blocks")
        assertTrue("the fixture is suspiciously small", cases.length() > 8)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val raw = case.getJSONObject("settings")
            val settings = FocusSettings(
                focusMinutes = raw.getInt("focus_minutes"),
                shortBreakMinutes = raw.getInt("short_break_minutes"),
                longBreakMinutes = raw.getInt("long_break_minutes"),
                focusBlocksPerSet = raw.getInt("focus_blocks_per_set"),
                sets = raw.getInt("sets"),
            )
            val board = boardAt(case.getLong("elapsed_ms"), settings)

            assertEquals("case $i caption", case.getString("caption"), board.caption)
            assertEquals("case $i done", case.getInt("blocks_done"), board.blocksDone)
            assertEquals("case $i total", case.getInt("blocks_total"), board.blocksTotal)
            assertEquals("case $i now", case.getInt("block_now"), board.blockNow)

            val wanted = case.getJSONArray("segments")
            assertEquals("case $i box count", wanted.length(), board.segments.size)
            for (s in 0 until wanted.length()) {
                val box = wanted.getJSONObject(s)
                val got = board.segments[s]
                assertEquals("case $i box $s index", box.getInt("index"), got.index)
                assertEquals("case $i box $s focus", box.getBoolean("focus"), got.isFocus)
                assertEquals(
                    "case $i box $s state",
                    box.getString("state"),
                    got.state.name.lowercase(),
                )
                assertEquals(
                    "case $i box $s duration",
                    box.getLong("duration_ms"),
                    got.durationMs,
                )
                assertEquals(
                    "case $i box $s fraction",
                    box.getDouble("fraction"),
                    got.fraction,
                    1e-12,
                )
            }
        }
    }

    @Test
    fun `every width case matches what the pc draws`() {
        val cases = fixture().getJSONArray("widths")
        assertTrue("the fixture is suspiciously small", cases.length() > 5)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val raw = case.getJSONArray("durations_ms")
            val durations = (0 until raw.length()).map { raw.getLong(it) }
            val wanted = case.getJSONArray("widths")
            val widths = segmentWidths(durations, case.getDouble("usable"))
            assertEquals("case $i count", wanted.length(), widths.size)
            for (w in 0 until wanted.length()) {
                assertEquals("case $i width $w", wanted.getDouble(w), widths[w], 1e-9)
            }
        }
    }

    // -- the boxes -----------------------------------------------------

    @Test
    fun `nothing running is no strip at all`() {
        // Rather than a row of empty boxes. Before a session starts the plan
        // is still being chosen, so drawing one would show a shape that is
        // about to change.
        val board = segmentsFor(null, effectiveMs = 1L)
        assertTrue(board.segments.isEmpty())
        assertTrue(!board.any)
        assertEquals("", board.caption)
    }

    @Test
    fun `the default plan is four blocks and three breaks`() {
        val board = boardAt(0L)
        assertEquals(7, board.segments.size)
        assertEquals(4, board.blocksTotal)
        assertEquals(listOf(0, 1, 2, 3, 4, 5, 6), board.segments.map { it.index })
    }

    @Test
    fun `the first box is the current one at the first instant`() {
        val board = boardAt(0L)
        assertEquals(SegmentState.CURRENT, board.segments[0].state)
        assertEquals(0.0, board.segments[0].fraction, 1e-12)
        assertTrue(board.segments.drop(1).all { it.state == SegmentState.TODO })
    }

    @Test
    fun `a passed box is full and a future one is empty`() {
        val board = boardAt(27 * MINUTE_MS)
        assertEquals(SegmentState.DONE, board.segments[0].state)
        assertEquals(1.0, board.segments[0].fraction, 1e-12)
        assertEquals(SegmentState.CURRENT, board.segments[1].state)
        assertEquals(0.0, board.segments[2].fraction, 1e-12)
    }

    @Test
    fun `the widths are the real durations`() {
        // The strip draws boxes in proportion to these, so a five minute
        // break has to arrive as five minutes rather than as "a break".
        val board = boardAt(0L)
        assertEquals(25 * MINUTE_MS, board.segments[0].durationMs)
        assertEquals(5 * MINUTE_MS, board.segments[1].durationMs)
    }

    @Test
    fun `a finished session reports every block done`() {
        // The honest reading: the work happened, nothing has tidied up yet.
        val board = boardAt(999 * MINUTE_MS)
        assertEquals(4, board.blocksDone)
        assertEquals(4, board.blocksTotal)
        assertEquals(0, board.blockNow)
        assertTrue(board.segments.all { it.state == SegmentState.DONE })
        assertEquals("All 4 blocks done", board.caption)
    }

    // -- the count that makes it feel like progress --------------------

    @Test
    fun `breaks are never counted as blocks done`() {
        // Nobody is proud of having had a break, and a figure that went up
        // for resting would cheapen the one that goes up for working.
        val board = boardAt(27 * MINUTE_MS)
        assertEquals(1, board.blocksDone)
        assertEquals(0, board.blockNow)
        assertEquals("1 of 4 done · on a break", board.caption)
    }

    @Test
    fun `mid block it says which block and how many are behind it`() {
        val board = boardAt(35 * MINUTE_MS)
        assertEquals("Block 2 of 4 · 1 done", board.caption)
        assertEquals(2, board.blockNow)
    }

    @Test
    fun `nothing done yet counts up rather than reporting a zero`() {
        // Built here rather than from a plan, because no plan reaches it: a
        // session has a focus block running from its first instant, so
        // "nothing done and nothing running" would need a plan that opens
        // with a break. It stays for the same reason the unreachable tie
        // break in allocationsMs stays, and is pinned so a plan that one day
        // does open with a break reads sensibly rather than saying "Block 0".
        val board = SegmentBoard(
            segments = boardAt(0L).segments,
            blocksDone = 0,
            blocksTotal = 4,
            blockNow = 0,
        )
        assertEquals("4 blocks to go", board.caption)
    }

    @Test
    fun `a single block plan has one box and no breaks`() {
        val board = boardAt(0L, FocusSettings(focusBlocksPerSet = 1))
        assertEquals(1, board.segments.size)
        assertEquals(1, board.blocksTotal)
        assertEquals("Block 1 of 1 · 0 done", board.caption)
    }

    @Test
    fun `two sets are joined by a long break`() {
        // Focus, short, focus, long, focus, short, focus. The long one closes
        // a set, and the plan ends on a block rather than on a break, so
        // finishing it always means the work is done.
        val board = boardAt(0L, FocusSettings(focusBlocksPerSet = 2, sets = 2))
        assertEquals(
            listOf(
                PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.FOCUS,
                PhaseKind.LONG_BREAK,
                PhaseKind.FOCUS, PhaseKind.SHORT_BREAK, PhaseKind.FOCUS,
            ),
            board.segments.map { it.kind },
        )
        assertEquals(4, board.blocksTotal)
    }

    // -- the widths ----------------------------------------------------

    @Test
    fun `one block takes the whole row`() {
        assertEquals(listOf(250.0), segmentWidths(listOf(25 * MINUTE_MS), 250.0))
    }

    @Test
    fun `equal blocks get equal widths`() {
        val widths = segmentWidths(listOf(25 * MINUTE_MS, 25 * MINUTE_MS), 250.0)
        assertEquals(listOf(125.0, 125.0), widths)
    }

    @Test
    fun `the widths fill the row exactly`() {
        val plan = FocusSettings().buildPlan()
        val widths = segmentWidths(plan.phases.map { it.durationMs }, 250.0)
        assertEquals(250.0, widths.sum(), 1e-9)
    }

    @Test
    fun `nothing to draw is no widths`() {
        assertEquals(emptyList<Double>(), segmentWidths(emptyList(), 250.0))
    }

    @Test
    fun `a short break is still a visible box`() {
        // Its honest share of a 40 wide row is 3.6, which is a line rather
        // than a box. The minimum is the whole reason this is not one
        // division.
        val widths = segmentWidths(listOf(5 * MINUTE_MS, 50 * MINUTE_MS), 40.0)
        assertEquals(5.0, widths[0], 1e-9)
    }

    @Test
    fun `the minimum is paid for by the widest`() {
        // Not by scaling everything down, which would undo the minimum that
        // was just applied.
        val widths = segmentWidths(listOf(5 * MINUTE_MS, 50 * MINUTE_MS), 40.0)
        assertEquals(35.0, widths[1], 1e-9)
        assertEquals(40.0, widths.sum(), 1e-9)
    }

    @Test
    fun `a block wide enough already is left alone`() {
        val widths = segmentWidths(listOf(5 * MINUTE_MS, 50 * MINUTE_MS), 220.0)
        assertEquals(20.0, widths[0], 1e-9)
        assertEquals(200.0, widths[1], 1e-9)
    }

    @Test
    fun `a row too narrow for its minimums overflows rather than vanishing`() {
        // A clipped row still reads as a count; an empty one does not.
        val widths = segmentWidths(List(12) { 5 * MINUTE_MS }, 30.0)
        assertEquals(List(12) { 5.0 }, widths)
    }

    @Test
    fun `no room at all still returns one width per block`() {
        val widths = segmentWidths(List(3) { 25 * MINUTE_MS }, 0.0)
        assertEquals(3, widths.size)
        assertTrue(widths.all { it >= 5.0 })
    }

    @Test
    fun `a zero duration is treated as the smallest real one`() {
        // Phase refuses a zero length, so this cannot arrive through a plan.
        // segmentWidths takes a plain list, so it does not get to assume it.
        val widths = segmentWidths(listOf(0L, 60_000L), 200.0)
        assertEquals(2, widths.size)
        assertTrue(widths[0] < widths[1])
    }
}
