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

    private fun longsOf(raw: JSONObject): Map<String, Long> =
        raw.keys().asSequence().associateWith { raw.getLong(it) }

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
                    unspentMs = unspent(
                        case.getLong("total_claimed_ms"),
                        case.getLong("credited_total_ms"),
                    ),
                    spanMs = case.getLong("span_ms"),
                    bankMs = case.getLong("bank_ms"),
                ),
            )
        }
    }

    @Test
    fun `several reporters are owed what the pc says they are owed`() {
        val cases = fixture().getJSONArray("witness")
        assertTrue("the fixture is suspiciously small", cases.length() > 12)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val label = "case $i: $case"
            val raw = case.getJSONObject("claims")
            val claims = raw.keys().asSequence().associateWith { source ->
                val claim = raw.getJSONObject(source)
                Claim(
                    sessionStartWallMs = claim.getLong("session_start_wall_ms"),
                    workedMs = claim.getLong("worked_ms"),
                    receivedWallMs = claim.getLong("received_wall_ms"),
                )
            }
            val spent = longsOf(case.getJSONObject("spent"))
            val now = case.getLong("now_wall_ms")
            val start = case.getLong("session_start_wall_ms")
            val paid = case.getLong("paid_total_ms")

            assertEquals(
                label,
                case.getLong("outstanding_ms"),
                outstanding(claims, spent, paid, start, now),
            )
            assertEquals(
                "$label after spending",
                longsOf(case.getJSONObject("spent_after")),
                spend(claims, spent, paid, case.getLong("credited_ms"), start, now),
            )
            for ((source, claim) in claims) {
                assertEquals(
                    "$label claim $source",
                    raw.getJSONObject(source).getBoolean("fresh"),
                    claim.fresh(now),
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

/**
 * Tests for this phone keeping its own effort clock.
 *
 * The arithmetic is the fixture's and is tested above. What is only true on
 * this side is the clock around it: which span it measures, what a reboot
 * does to it, and that nothing can make it go backwards. The last of those
 * is the whole reason the phone is allowed to advance anything at all.
 */
class TheClockThisPhoneKeeps {

    private val plan = FocusSettings(
        focusMinutes = 25,
        shortBreakMinutes = 5,
        focusBlocksPerSet = 4,
        sets = 1,
    ).buildPlan()

    private val focusMs = 25 * 60_000L
    private val start = 1_700_000_000_000L
    private val bootUptimeMs = 400_000L

    private fun fresh(atWallMs: Long = start, atRealtimeMs: Long = bootUptimeMs) =
        startedClock(start, atWallMs, atRealtimeMs)

    @Test
    fun `a fresh clock has banked nothing and is stamped now`() {
        val clock = fresh()
        assertEquals(0L, clock.effectiveMs)
        assertEquals(0L, clock.focusWallMs)
        assertEquals(start, clock.updatedWallMs)
        assertEquals(bootUptimeMs, clock.updatedRealtimeMs)
        // Stamped as having just moved, or every session would open by
        // announcing that it is waiting for you.
        assertEquals(0L, clock.quietForMs(start))
    }

    @Test
    fun `the span is measured on the clock that counts sleep`() {
        val clock = fresh()
        assertEquals(10_000L, clock.spanSince(start + 999_999L, bootUptimeMs + 10_000L))
    }

    @Test
    fun `a wound wall clock cannot buy a single millisecond`() {
        // The reason the span is not measured on the wall at all while the
        // phone is up: the wall clock is something a user can set.
        val clock = fresh()
        assertEquals(0L, clock.spanSince(start + 10 * 60_000L, bootUptimeMs))
    }

    @Test
    fun `a restart falls back to the wall clock`() {
        // elapsedRealtime restarts near zero, so a reading smaller than the
        // stamp is the phone having rebooted. The wall difference is the only
        // honest measure of the gap.
        val clock = fresh()
        assertEquals(
            3 * 60_000L,
            clock.spanSince(start + 3 * 60_000L, 5_000L),
        )
    }

    @Test
    fun `and a backwards wall clock across a restart credits nothing`() {
        assertEquals(0L, fresh().spanSince(start - 60_000L, 5_000L))
    }

    @Test
    fun `a clock that was never stamped has no span`() {
        // Zero is how the defaults say "never stamped". Without the guard a
        // hand built clock would be handed every millisecond since 1970.
        assertEquals(0L, EffortClock(start).spanSince(start, bootUptimeMs))
    }

    /**
     * The clock advanced on a cumulative total, netted the way the service
     * nets it.
     *
     * advanced() takes a backlog rather than a total, because the laptop has
     * several reporters and nets each against a baseline of its own. This
     * phone has one witness, so its baseline is the clock's own paid out
     * figure, and this is that one line.
     */
    private fun EffortClock.onTotal(
        plan: FocusPlan,
        nowWallMs: Long,
        nowRealtimeMs: Long,
        totalMs: Long,
    ): EffortClock = advanced(
        plan = plan,
        nowWallMs = nowWallMs,
        nowRealtimeMs = nowRealtimeMs,
        unspentMs = unspent(totalMs, creditedTotalMs),
    )

    @Test
    fun `working moves it by the work and not by the span`() {
        val clock = fresh().onTotal(
            plan = plan,
            nowWallMs = start + 20_000L,
            nowRealtimeMs = bootUptimeMs + 20_000L,
            totalMs = 5_000L,
        )
        assertEquals(5_000L, clock.effectiveMs)
        // And the whole span is wall clock time inside the block, which is
        // the denominator the worked share is drawn against.
        assertEquals(20_000L, clock.focusWallMs)
        assertEquals(5_000L, clock.creditedTotalMs)
    }

    @Test
    fun `sitting through a span moves nothing but the cost`() {
        val clock = fresh().onTotal(plan, start + 60_000L, bootUptimeMs + 60_000L, 0L)
        assertEquals(0L, clock.effectiveMs)
        assertEquals(60_000L, clock.focusWallMs)
        assertTrue(clock.stalled(plan))
    }

    @Test
    fun `a cumulative claim is not spent twice`() {
        // The property that makes the figure safe to replay: the ledger's
        // total is restated every sample, and only what is new is credited.
        var clock = fresh()
        clock = clock.onTotal(plan, start + 5_000L, bootUptimeMs + 5_000L, 5_000L)
        clock = clock.onTotal(plan, start + 10_000L, bootUptimeMs + 10_000L, 5_000L)
        clock = clock.onTotal(plan, start + 15_000L, bootUptimeMs + 15_000L, 5_000L)
        assertEquals(5_000L, clock.effectiveMs)
    }

    @Test
    fun `and a claim that went backwards stalls rather than rewinds`() {
        var clock = fresh().onTotal(plan, start + 5_000L, bootUptimeMs + 5_000L, 5_000L)
        clock = clock.onTotal(plan, start + 10_000L, bootUptimeMs + 10_000L, 0L)
        assertEquals(5_000L, clock.effectiveMs)
    }

    @Test
    fun `a quiet spell is measured from when it last moved`() {
        var clock = fresh().onTotal(plan, start + 5_000L, bootUptimeMs + 5_000L, 5_000L)
        assertEquals(0L, clock.quietForMs(start + 5_000L))
        clock = clock.onTotal(plan, start + 65_000L, bootUptimeMs + 65_000L, 5_000L)
        assertEquals(60_000L, clock.quietForMs(start + 65_000L))
    }

    @Test
    fun `a break advances with nobody touching the phone`() {
        val resting = fresh().copy(effectiveMs = focusMs)
        val clock = resting.onTotal(plan, start + 60_000L, bootUptimeMs + 60_000L, 0L)
        assertEquals(focusMs + 60_000L, clock.effectiveMs)
        assertEquals(0L, clock.focusWallMs)
        assertFalse(clock.stalled(plan))
    }

    @Test
    fun `a screen off stretch is caught up in one span`() {
        // The whole reason the sampling loop may stop while the screen is
        // off: catching up is the same arithmetic as keeping up. Six hours
        // asleep mid break spends the break and no more.
        val resting = fresh().copy(effectiveMs = focusMs)
        val sixHours = 6 * 60 * 60_000L
        val clock = resting.onTotal(plan, start + sixHours, bootUptimeMs + sixHours, 0L)
        assertEquals(focusMs + 5 * 60_000L, clock.effectiveMs)
        // Landing exactly on the boundary puts you at the start of the phase
        // after it, which is the second focus block: the break is spent, and
        // the six hours beyond it bought nothing.
        assertEquals(3, plan.snapshotAt(clock.effectiveMs)!!.humanIndex)
        assertTrue(plan.snapshotAt(clock.effectiveMs)!!.kind.isFocus)
    }

    @Test
    fun `and a focus block slept through is exactly where it was`() {
        val sixHours = 6 * 60 * 60_000L
        val clock = fresh().onTotal(plan, start + sixHours, bootUptimeMs + sixHours, 0L)
        assertEquals(0L, clock.effectiveMs)
    }

    @Test
    fun `the laptop's larger figure raises this one`() {
        val mine = fresh().onTotal(plan, start + 5_000L, bootUptimeMs + 5_000L, 5_000L)
        val theirs = RemoteEffort(
            effectiveMs = 10 * 60_000L,
            focusWallMs = 20 * 60_000L,
            stalled = false,
            updatedWallMs = start + 60_000L,
            movedWallMs = start + 60_000L,
        )
        val raised = mine.raisedTo(theirs, start + 60_000L, bootUptimeMs + 60_000L)
        assertEquals(10 * 60_000L, raised.effectiveMs)
        assertEquals(20 * 60_000L, raised.focusWallMs)
    }

    @Test
    fun `and a smaller one leaves it alone`() {
        // The laptop not having heard about work done here is not evidence
        // that it did not happen. Lowering would move the phase backwards.
        val mine = fresh().copy(effectiveMs = 10 * 60_000L, focusWallMs = 12 * 60_000L)
        val behind = RemoteEffort(
            effectiveMs = 60_000L,
            focusWallMs = 60_000L,
            stalled = true,
            updatedWallMs = start + 60_000L,
            movedWallMs = start + 60_000L,
        )
        val after = mine.raisedTo(behind, start + 60_000L, bootUptimeMs + 60_000L)
        assertEquals(10 * 60_000L, after.effectiveMs)
        assertEquals(12 * 60_000L, after.focusWallMs)
    }

    @Test
    fun `each half is raised on its own`() {
        // The case the early return does not cover, and the one the maximum is
        // actually there for: the laptop has seen more wall clock time inside
        // the blocks than this phone has, because it sat watching the block
        // while the work was happening on the phone, but it has banked less
        // effort because it did not see that work.
        //
        // Taking its figures as a pair would lower the effort to raise the
        // cost, which moves the phase backwards, which is the one thing no
        // input is allowed to do.
        val mine = fresh().copy(effectiveMs = 10 * 60_000L, focusWallMs = 60_000L)
        val theirs = RemoteEffort(
            effectiveMs = 60_000L,
            focusWallMs = 40 * 60_000L,
            stalled = true,
            updatedWallMs = start + 60_000L,
            movedWallMs = start + 60_000L,
        )
        val after = mine.raisedTo(theirs, start + 60_000L, bootUptimeMs + 60_000L)
        assertEquals(10 * 60_000L, after.effectiveMs)
        assertEquals(40 * 60_000L, after.focusWallMs)
    }

    @Test
    fun `being raised moves the stamps with the figure`() {
        // Without this the next span would be measured from a moment the
        // clock never advanced in, and the gap would be credited twice.
        val mine = fresh()
        val theirs = RemoteEffort(60_000L, 60_000L, false, start + 30_000L, start + 30_000L)
        val raised = mine.raisedTo(theirs, start + 30_000L, bootUptimeMs + 30_000L)
        assertEquals(start + 30_000L, raised.updatedWallMs)
        assertEquals(bootUptimeMs + 30_000L, raised.updatedRealtimeMs)
        assertEquals(0L, raised.spanSince(start + 30_000L, bootUptimeMs + 30_000L))
    }

    @Test
    fun `nothing in any order makes it go backwards`() {
        var clock = fresh()
        var highest = 0L
        val spans = listOf(0L, 5_000L, -1_000L, 60_000L, 1L)
        val claims = listOf(0L, 5_000L, -5_000L, 10 * 60_000L, 1L)
        var at = 0L
        for (span in spans) {
            for (claim in claims) {
                at += span
                clock = clock.onTotal(plan, start + at, bootUptimeMs + at, claim)
                assertTrue("went backwards on span=$span claim=$claim", clock.effectiveMs >= highest)
                highest = clock.effectiveMs
                val behind = RemoteEffort(claim, claim, false, start + at, start + at)
                clock = clock.raisedTo(behind, start + at, bootUptimeMs + at)
                assertTrue("raising lowered it", clock.effectiveMs >= highest)
                highest = clock.effectiveMs
            }
        }
    }

    @Test
    fun `it belongs to one session and disowns every other`() {
        assertTrue(fresh().belongsTo(start))
        assertFalse(fresh().belongsTo(start + 1))
    }

    @Test
    fun `it survives being written down and read back`() {
        val clock = fresh().onTotal(plan, start + 5_000L, bootUptimeMs + 5_000L, 4_000L)
        assertEquals(clock, parseClock(clockToJson(clock)))
    }

    @Test
    fun `half a stored clock is no clock at all`() {
        // Defaulting the credited total would re-credit everything already
        // spent the next time it was read.
        val whole = clockToJson(fresh())
        for (missing in listOf(
            "session_start_wall_ms", "effective_ms", "focus_wall_ms",
            "credited_total_ms", "updated_wall_ms", "updated_realtime_ms",
        )) {
            val json = JSONObject(whole)
            json.remove(missing)
            assertNull("accepted a clock with no $missing", parseClock(json.toString()))
        }
    }

    @Test
    fun `rubbish is refused rather than guessed at`() {
        for (raw in listOf(null, "", "   ", "not json", "[]", "7", "{}")) {
            assertNull(parseClock(raw))
        }
    }

    @Test
    fun `a negative figure on disk is refused, because there is no honest reading`() {
        val json = JSONObject(clockToJson(fresh()))
        json.put("effective_ms", -1)
        assertNull(parseClock(json.toString()))
    }
}

/**
 * The request body a claim travels in.
 *
 * Two field names and a clamp, which sounds too small to test until you ask
 * what happens when one of them is misspelled: the daemon reads no effort
 * block, answers the phone a refusal it does not look at, and the phone goes
 * on working while the laptop credits nothing. Nothing crashes and nothing
 * says anything. So the spelling comes out of effort.json, where it was
 * written by the daemon's own parser reading the daemon's own route.
 */
class TheClaimOnTheWire {

    private fun fixture(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("effort.json")
        assertNotNull(
            "effort.json is missing. Generate it with tools/write_effort.py",
            stream,
        )
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    @Test
    fun `the daemon reads out of this phone's body what it reads out of its own`() {
        val cases = fixture().getJSONArray("claim_wire")
        assertTrue("the fixture is suspiciously small", cases.length() > 4)
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val mine = JSONObject(
                effortClaimBody(
                    sessionStartWallMs = case.getLong("session_start_wall_ms"),
                    workedMs = case.getLong("worked_ms"),
                ),
            ).getJSONObject("effort")
            assertEquals(
                "session start, case $i",
                case.getLong("read_session_start_wall_ms"),
                mine.getLong("session_start_wall_ms"),
            )
            assertEquals(
                "worked, case $i",
                case.getLong("read_worked_ms"),
                mine.getLong("worked_ms"),
            )
        }
    }

    @Test
    fun `it carries the effort block and nothing else`() {
        // The route also takes the day's figures, and the daemon refuses
        // those from anything but its own machine. Sending them would be
        // sending something certain to be thrown away, and a phone that sent
        // them would be refused outright rather than partly believed.
        val body = JSONObject(effortClaimBody(1_700_000_000_000L, 60_000L))
        assertEquals(setOf("effort"), body.keys().asSequence().toSet())
        assertEquals(
            setOf("session_start_wall_ms", "worked_ms"),
            body.getJSONObject("effort").keys().asSequence().toSet(),
        )
    }

    @Test
    fun `a negative total is zero rather than a smaller claim`() {
        val body = JSONObject(effortClaimBody(1_000L, -90_000L))
        assertEquals(0L, body.getJSONObject("effort").getLong("worked_ms"))
    }

    @Test
    fun `the session it is about is sent as given, whatever it is`() {
        // Not clamped and not checked. Whether a claim is about the running
        // session is the daemon's question, and it has the session start and
        // the time to answer it with; this phone would only be guessing.
        for (start in listOf(0L, 1L, -5L, 1_700_000_000_000L)) {
            assertEquals(
                start,
                JSONObject(effortClaimBody(start, 1_000L))
                    .getJSONObject("effort").getLong("session_start_wall_ms"),
            )
        }
    }
}
