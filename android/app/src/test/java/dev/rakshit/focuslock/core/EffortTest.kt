package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for the arithmetic that decides when a focus block ends.
 *
 * Almost all of it is a contract with desktop/focus/core/effort.py rather
 * than an opinion of its own, and this is the worst place in the project for
 * the two devices to disagree. A phone that advanced faster than the laptop
 * would unblock your apps while the laptop still held them; a phone that
 * advanced slower would hold them after the laptop let go. So the numbers
 * come out of effort.json and neither language gets to be nearly right.
 */
class EffortTest {

    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("effort.json")
        assertNotNull(
            "effort.json is missing. Generate it with tools/write_effort.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    private fun plan(): FocusPlan {
        val raw = fixture().getJSONObject("settings")
        return FocusSettings(
            focusMinutes = raw.getInt("focus_minutes"),
            shortBreakMinutes = raw.getInt("short_break_minutes"),
            longBreakMinutes = raw.getInt("long_break_minutes"),
            focusBlocksPerSet = raw.getInt("focus_blocks_per_set"),
            sets = raw.getInt("sets"),
        ).buildPlan()
    }

    // -- the fixture both devices work by ------------------------------

    @Test
    fun `the bank and the stale window are the same numbers on both devices`() {
        val fixture = fixture()
        assertEquals(fixture.getLong("claim_bank_ms"), CLAIM_BANK_MS)
        assertEquals(fixture.getLong("claim_stale_ms"), CLAIM_STALE_MS)
    }

    @Test
    fun `every span lands where the pc says it lands`() {
        val plan = plan()
        val cases = fixture().getJSONArray("advance")
        assertTrue("the fixture is suspiciously small", cases.length() > 15)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val moved = advance(
                effectiveMs = case.getLong("effective_ms"),
                plan = plan,
                spanMs = case.getLong("span_ms"),
                activeMs = case.getLong("active_ms"),
            )
            val label = "case $i: $case"
            assertEquals(label, case.getLong("moved_ms"), moved.effectiveMs)
            assertEquals(
                label,
                case.getLong("focus_wall_added_ms"),
                moved.focusWallAddedMs,
            )
        }
    }

    @Test
    fun `and in the phase the pc says it lands in`() {
        // The number agreeing is not quite enough. What every reader
        // actually asks for is the phase, so the fixture pins that too: two
        // devices could agree on E and still disagree about which block it
        // puts you in if one of them read the plan differently.
        val plan = plan()
        val cases = fixture().getJSONArray("advance")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val moved = advance(
                effectiveMs = case.getLong("effective_ms"),
                plan = plan,
                spanMs = case.getLong("span_ms"),
                activeMs = case.getLong("active_ms"),
            )
            val snapshot = plan.snapshotAt(moved.effectiveMs)
            val label = "case $i: $case"
            if (case.isNull("phase_kind")) {
                assertNull(label, snapshot)
                continue
            }
            assertNotNull(label, snapshot)
            assertEquals(
                label,
                case.getString("phase_kind"),
                when (snapshot!!.kind) {
                    PhaseKind.FOCUS -> "focus"
                    PhaseKind.SHORT_BREAK -> "short_break"
                    PhaseKind.LONG_BREAK -> "long_break"
                },
            )
            assertEquals(label, case.getInt("phase_index"), snapshot.humanIndex)
            assertEquals(
                label,
                case.getLong("phase_remaining_ms"),
                snapshot.remainingMs,
            )
        }
    }

    @Test
    fun `every claim buys what the pc would let it buy`() {
        val cases = fixture().getJSONArray("credit")
        assertTrue("the fixture is suspiciously small", cases.length() > 10)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            assertEquals(
                "case $i: $case",
                case.getLong("creditable_ms"),
                creditable(
                    totalClaimedMs = case.getLong("total_claimed_ms"),
                    creditedTotalMs = case.getLong("credited_total_ms"),
                    spanMs = case.getLong("span_ms"),
                    bankMs = case.getLong("bank_ms"),
                ),
            )
        }
    }

    @Test
    fun `several reporters combine the way the pc combines them`() {
        val cases = fixture().getJSONArray("combine")
        assertTrue("the fixture is suspiciously small", cases.length() > 8)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val raw = case.getJSONArray("claims")
            val claims = (0 until raw.length()).map { index ->
                val claim = raw.getJSONObject(index)
                Claim(
                    sessionStartWallMs = claim.getLong("session_start_wall_ms"),
                    workedMs = claim.getLong("worked_ms"),
                    receivedWallMs = claim.getLong("received_wall_ms"),
                )
            }
            val now = case.getLong("now_wall_ms")
            val label = "case $i: $case"
            assertEquals(
                label,
                case.getLong("combined_ms"),
                combine(claims, case.getLong("session_start_wall_ms"), now),
            )
            for (index in 0 until raw.length()) {
                val claim = raw.getJSONObject(index)
                assertEquals(
                    "$label claim $index",
                    claim.getBoolean("fresh"),
                    Claim(
                        sessionStartWallMs = claim.getLong("session_start_wall_ms"),
                        workedMs = claim.getLong("worked_ms"),
                        receivedWallMs = claim.getLong("received_wall_ms"),
                    ).fresh(now),
                )
            }
        }
    }

    @Test
    fun `the fallback with no clock to read is the same on both devices`() {
        val plan = plan()
        val cases = fixture().getJSONArray("elapsed_fallback")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val pair = Effort.fromElapsed(plan, case.getLong("elapsed_ms"))
            val label = "case $i: $case"
            assertEquals(label, case.getLong("effective_ms"), pair.effectiveMs)
            assertEquals(label, case.getLong("focus_wall_ms"), pair.focusWallMs)
        }
    }

    // -- what this side has to be able to say for itself ---------------

    @Test
    fun `sitting still does not move the clock`() {
        val moved = advance(0L, plan(), spanMs = 10 * 60_000L, activeMs = 0L)
        assertEquals(0L, moved.effectiveMs)
    }

    @Test
    fun `but the time it cost is still counted`() {
        val moved = advance(0L, plan(), spanMs = 10 * 60_000L, activeMs = 0L)
        assertEquals(10 * 60_000L, moved.focusWallAddedMs)
    }

    @Test
    fun `no claim can move it further than the span it was seen in`() {
        // The floor, stated here as well as in the fixture, because it is the
        // whole reason the laptop is allowed to believe anything this phone
        // says about whether a human is present.
        for (claimed in listOf(60_000L, 3_600_000L, Long.MAX_VALUE / 4)) {
            val moved = advance(0L, plan(), spanMs = 1_000L, activeMs = claimed)
            assertEquals(1_000L, moved.effectiveMs)
        }
    }

    @Test
    fun `the clock never goes backwards whatever arrives`() {
        val plan = plan()
        var effective = 5 * 60_000L
        for (span in listOf(0L, -1_000L, 1L, -60_000L, 500L)) {
            for (active in listOf(0L, -1_000L, 60_000L)) {
                val moved = advance(effective, plan, span, active)
                assertTrue(
                    "span=$span active=$active went backwards",
                    moved.effectiveMs >= effective,
                )
                effective = moved.effectiveMs
            }
        }
    }

    @Test
    fun `a break runs on the ordinary clock`() {
        val plan = plan()
        val focus = 25 * 60_000L
        val moved = advance(focus, plan, spanMs = 2 * 60_000L, activeMs = 0L)
        assertEquals(focus + 2 * 60_000L, moved.effectiveMs)
        assertEquals(0L, moved.focusWallAddedMs)
    }

    @Test
    fun `typing through a break does not bank it for the next block`() {
        val plan = plan()
        val focus = 25 * 60_000L
        val breakMs = 5 * 60_000L
        val moved = advance(focus, plan, spanMs = breakMs, activeMs = breakMs)
        assertEquals(focus + breakMs, moved.effectiveMs)
        // The next block starts at zero, not a fifth of the way through.
        assertEquals(0L, plan.snapshotAt(moved.effectiveMs)!!.elapsedInPhaseMs)
    }
}

/**
 * Tests for the effort clock arriving over the wire.
 *
 * The phone derives every phase from this number now, so the cases that
 * matter are the ones where it could come out wrong in the dangerous
 * direction. There is only one dangerous direction: reading "I have not been
 * told" as zero would be reading it as the beginning of the plan, which for
 * a session the laptop is nearly through would restart it here. Blocking for
 * too long is the safe failure; releasing early is not.
 */
class RemoteEffortTest {

    private fun payload(effort: String?): String {
        val part = if (effort == null) "" else ""","effort":$effort"""
        return """
            {"protocol":$SYNC_PROTOCOL,
             "session":{"settings":{"focus_minutes":25},"start_wall_ms":1000},
             "allowlist":{"task":"x","sites":{"domains":[],"urls":[]},"freeze":[]},
             "phase":{"kind":"focus","index":0,"total":7,"remaining_ms":1000}
             $part}
        """.trimIndent()
    }

    private val full =
        """{"effective_ms":120000,"focus_wall_ms":300000,"stalled":true,
            "updated_wall_ms":1700000000000,"moved_wall_ms":1699999940000}"""

    @Test
    fun `the clock arrives with the session`() {
        val remote = parseSessionPayload(payload(full))
        val effort = remote?.effort
        assertNotNull(effort)
        assertEquals(120_000L, effort!!.effectiveMs)
        assertEquals(300_000L, effort.focusWallMs)
        assertTrue(effort.stalled)
        assertEquals(1_700_000_000_000L, effort.updatedWallMs)
        assertEquals(1_699_999_940_000L, effort.movedWallMs)
    }

    @Test
    fun `and the pair the badge draws from comes out of it`() {
        val effort = parseSessionPayload(payload(full))!!.effort!!
        assertEquals(Effort(120_000L, 300_000L), effort.pair)
    }

    @Test
    fun `a pc that sent none is still a session`() {
        // An older daemon, or one whose session has not had a tick yet.
        val remote = parseSessionPayload(payload(null))
        assertNotNull(remote)
        assertNull(remote!!.effort)
    }

    @Test
    fun `a null clock is a null clock rather than a refused payload`() {
        val remote = parseSessionPayload(payload("null"))
        assertNotNull(remote)
        assertNull(remote!!.effort)
    }

    @Test
    fun `half a clock is no clock at all`() {
        // Defaulting the missing half to zero is the one answer that must
        // never come out of a parser here: it would restart the plan.
        for (broken in listOf(
            """{"focus_wall_ms":1,"updated_wall_ms":1}""",
            """{"effective_ms":1,"updated_wall_ms":1}""",
            """{"effective_ms":1,"focus_wall_ms":1}""",
            """{"effective_ms":"soon","focus_wall_ms":1,"updated_wall_ms":1}""",
            """{}""",
        )) {
            val remote = parseSessionPayload(payload(broken))
            assertNotNull("payload refused outright: $broken", remote)
            assertNull("half a clock was accepted: $broken", remote!!.effort)
        }
    }

    @Test
    fun `a negative figure is refused rather than clamped`() {
        // Clamping would invent a position in the plan. There is no honest
        // reading of a negative clock, so it reads as nothing said.
        val remote = parseSessionPayload(
            payload("""{"effective_ms":-1,"focus_wall_ms":1,"updated_wall_ms":1}""")
        )
        assertNull(remote!!.effort)
    }

    @Test
    fun `a build that sent no stall flag is not called stalled`() {
        val effort = parseSessionPayload(
            payload("""{"effective_ms":1,"focus_wall_ms":1,"updated_wall_ms":9}""")
        )!!.effort!!
        assertFalse(effort.stalled)
        // And the moved stamp falls back to the tick stamp rather than zero,
        // which would read as a clock that has never moved.
        assertEquals(9L, effort.movedWallMs)
    }

    @Test
    fun `it survives being written down and read back`() {
        val effort = parseSessionPayload(payload(full))!!.effort!!
        val restored = parseEffort(JSONObject(effortToJson(effort)))
        assertEquals(effort, restored)
    }

    @Test
    fun `freshness is about the laptop's last tick, not the session`() {
        val effort = parseSessionPayload(payload(full))!!.effort!!
        val tick = effort.updatedWallMs
        assertTrue(effort.fresh(tick))
        assertTrue(effort.fresh(tick + CLAIM_STALE_MS))
        assertFalse(effort.fresh(tick + CLAIM_STALE_MS + 1))
        // A stamp from the future is a clock that moved, not a fresh figure.
        assertFalse(effort.fresh(tick - 1))
    }

    @Test
    fun `a stale clock is still the best thing this phone knows`() {
        // Stale means the laptop stopped saying, not that the session ended,
        // and the phone goes on blocking from the last figure. What it must
        // not do is read stale as zero.
        val effort = parseSessionPayload(payload(full))!!.effort!!
        assertFalse(effort.fresh(effort.updatedWallMs + CLAIM_STALE_MS + 1))
        assertEquals(120_000L, effort.effectiveMs)
    }
}
