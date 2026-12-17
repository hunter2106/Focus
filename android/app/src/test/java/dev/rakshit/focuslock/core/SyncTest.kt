package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for deciding what to do about the PC's session.
 *
 * The awkward cases are the point: a PC mid break, a session that has
 * finished but not been cleared, both devices running different sessions, and
 * a PC that cannot be reached at all. Each of those is a value here rather
 * than something to find out on a train.
 */
class SyncTest {

    private val start = SessionStart(wallMs = 1_700_000_000_000L, realtimeMs = 500_000L)
    private val local = LocalSession(start, FocusSettings())

    private fun remote(
        startWallMs: Long = start.wallMs,
        kind: PhaseKind? = PhaseKind.FOCUS,
        settings: FocusSettings = FocusSettings(),
    ) = RemoteSession(
        settings = settings,
        startWallMs = startWallMs,
        task = "DSA",
        blocking = listOf("discord"),
        phaseKind = kind,
        phaseIndex = 1,
        totalPhases = 7,
        remainingMs = 24 * MINUTE_MS,
    )

    private fun action(
        localSession: LocalSession?,
        remoteState: RemoteState,
        elapsed: Long = 60_000L,
    ) = syncAction(
        local = localSession,
        remote = remoteState,
        // Whether a session is running here is now decided by the effort
        // banked, and these cases were written when it was the time since it
        // began. The same number keeps them saying what they said.
        localEffectiveMs = elapsed,
    )

    private fun running(session: RemoteSession = remote()) = RemoteState.Running(session)

    @Test
    fun `a session nobody has worked is still running here`() {
        // The consequence of deriving this from the effort rather than the
        // clock, and it is the whole point. A session begun this morning and
        // sat beside all day has banked nothing, so it is at its first phase
        // and still running: there is nothing to adopt from the PC and nothing
        // to replace. Reading the wall clock instead would have called it
        // finished and taken the PC's session in its place, which is a focus
        // block ending because time passed.
        val local = LocalSession(start, FocusSettings())
        // In sync rather than adopt, and that is the assertion: adopt is
        // what comes back when nothing is running here.
        assertEquals(SyncAction.IN_SYNC, action(local, running(), elapsed = 0L))
        assertEquals(SyncAction.IN_SYNC, action(local, running(), elapsed = 1_000L))
        // Against a different session on the PC it is a conflict, which is
        // again two running sessions rather than one.
        val elsewhere = running(remote(startWallMs = start.wallMs + 10_000L))
        assertEquals(SyncAction.CONFLICT, action(local, elsewhere, elapsed = 0L))
    }

    @Test
    fun `and one that has been worked through is not`() {
        val local = LocalSession(start, FocusSettings())
        val over = FocusSettings().buildPlan().totalMs + MINUTE_MS
        assertEquals(SyncAction.ADOPT, action(local, running(), elapsed = over))
    }

    @Test
    fun `nothing anywhere means nothing to do`() {
        assertEquals(SyncAction.NOTHING, action(null, RemoteState.Idle))
    }

    @Test
    fun `a pc that cannot be reached is not a conflict`() {
        // A phone with no wifi still enforces its own session. Treating an
        // unreachable PC as a disagreement would have it changing state
        // because the network dropped.
        assertEquals(SyncAction.NOTHING, action(local, RemoteState.Unknown))
        assertEquals(SyncAction.NOTHING, action(null, RemoteState.Unknown))
    }

    @Test
    fun `an idle pc is not the same as an unreachable one`() {
        // The distinction this whole type exists for. A PC that answered and
        // has nothing is a reason to offer this phone's session; a PC that
        // did not answer is a reason to do nothing. Conflating them reported
        // a request that returned 200 as a failure.
        assertEquals(SyncAction.PUSH, action(local, RemoteState.Idle))
        assertEquals(SyncAction.NOTHING, action(local, RemoteState.Unknown))
    }

    @Test
    fun `a session on the pc and none here is adopted`() {
        assertEquals(SyncAction.ADOPT, action(null, running()))
    }

    @Test
    fun `a break on the pc is still a session worth adopting`() {
        assertEquals(SyncAction.ADOPT, action(null, running(remote(kind = PhaseKind.SHORT_BREAK))))
        assertEquals(SyncAction.ADOPT, action(null, running(remote(kind = PhaseKind.LONG_BREAK))))
    }

    @Test
    fun `a session here and none there is offered`() {
        assertEquals(SyncAction.PUSH, action(local, RemoteState.Idle))
    }

    @Test
    fun `the same session on both sides is in sync`() {
        assertEquals(SyncAction.IN_SYNC, action(local, running()))
    }

    @Test
    fun `different sessions on both sides is a conflict`() {
        assertEquals(
            SyncAction.CONFLICT,
            action(local, running(remote(startWallMs = start.wallMs - 99_000L))),
        )
    }

    @Test
    fun `a finished session here is not a session`() {
        // It should be replaced by the PC's rather than fought over.
        val over = FocusSettings().buildPlan().totalMs + 1_000L
        assertEquals(SyncAction.ADOPT, action(local, running(), elapsed = over))
    }

    @Test
    fun `a finished session on the pc counts as idle`() {
        // The daemon clears it on its next tick, but until then there is
        // nothing to adopt, so this phone's session is the one worth having.
        assertEquals(RemoteState.Idle, remoteStateOf(ApiResult.Ok(remote(kind = null))))
        assertEquals(SyncAction.PUSH, action(local, remoteStateOf(ApiResult.Ok(remote(kind = null)))))
    }

    @Test
    fun `sessions are the same only if they started at the same instant`() {
        assertTrue(isSameSession(local, remote()))
        assertFalse(isSameSession(local, remote(startWallMs = start.wallMs + 1)))
    }

    @Test
    fun `an identical plan started at a different time is a different session`() {
        // Compared by start time rather than by shape, because two sessions
        // with the same settings are still two sessions.
        assertFalse(isSameSession(local, remote(startWallMs = start.wallMs + 60_000L)))
    }
}

/**
 * Tests for reading the PC's reply.
 *
 * Fed the real shapes the desktop produces, including the ones that are
 * valid and empty, because the parser has to tell "no session" from "I could
 * not read that" and they arrive looking similar.
 */
class SyncParsingTest {

    private val full = """
        {
          "protocol": $SYNC_PROTOCOL,
          "session": {
            "settings": {
              "focus_minutes": 50, "short_break_minutes": 7, "long_break_minutes": 20,
              "focus_blocks_per_set": 3, "sets": 2
            },
            "start_wall_ms": 1700000000000
          },
          "allowlist": {
            "task": "DSA: segment trees",
            "sites": {"domains": ["leetcode.com"], "urls": []},
            "freeze": ["discord", "telegram-desktop"]
          },
          "phase": {"kind": "focus", "index": 2, "total": 11, "remaining_ms": 1234567, "is_focus": true}
        }
    """.trimIndent()

    @Test
    fun `a full payload reads back completely`() {
        val parsed = parseSessionPayload(full)
        assertNotNull(parsed)
        parsed!!
        assertEquals(1_700_000_000_000L, parsed.startWallMs)
        assertEquals(50, parsed.settings.focusMinutes)
        assertEquals(2, parsed.settings.sets)
        assertEquals("DSA: segment trees", parsed.task)
        assertEquals(listOf("discord", "telegram-desktop"), parsed.blocking)
        assertEquals(PhaseKind.FOCUS, parsed.phaseKind)
        assertEquals(2, parsed.phaseIndex)
        assertEquals(11, parsed.totalPhases)
        assertEquals(1_234_567L, parsed.remainingMs)
        assertTrue(parsed.isRunning)
    }

    @Test
    fun `no session on the pc reads as nothing to parse`() {
        assertNull(parseSessionPayload("""{"protocol": $SYNC_PROTOCOL, "session": null, "phase": null}"""))
    }

    @Test
    fun `a session with no phase has finished and is not running`() {
        val payload = """
            {"protocol": $SYNC_PROTOCOL,
             "session": {"settings": {}, "start_wall_ms": 1700000000000},
             "phase": null}
        """.trimIndent()
        val parsed = parseSessionPayload(payload)
        assertNotNull(parsed)
        assertFalse(parsed!!.isRunning)
        assertNull(parsed.phaseKind)
    }

    @Test
    fun `the protocol this build speaks is the one the daemon speaks`() {
        // The one place the number is written out, and it has to be written
        // out somewhere.
        //
        // Every payload in these tests interpolates SYNC_PROTOCOL, which is
        // right: a literal copied into thirty fixtures is thirty copies of a
        // fact that lives in one place, and bumping it broke all of them at
        // once. But it also means the tests agree with the constant whatever
        // the constant says, so reverting the bump would pass. This is the
        // assertion that does not: two since the effort clock, and there is a
        // test on the daemon's side saying the same of PROTOCOL in core/api.py.
        assertEquals(2, SYNC_PROTOCOL)
    }

    @Test
    fun `a protocol this build does not speak is refused`() {
        // Every number that is not this build's. The point of the list is
        // that one of them used to be this build's: a payload from the
        // release before the effort clock calls itself protocol 1, and
        // reading it would mean reading effort remaining as time remaining
        // and unblocking early.
        for (protocol in listOf("0", "1", "99")) {
            val payload = """{"protocol": $protocol, "session": {"settings": {}, "start_wall_ms": 1}}"""
            assertNull("protocol $protocol should be refused", parseSessionPayload(payload))
        }
    }

    @Test
    fun `a protocol of the wrong type is refused rather than coerced`() {
        // org.json's optInt would read the string "1" as the number 1. This
        // parser promises the whole payload or nothing, so a field of the
        // wrong type is nothing.
        for (protocol in listOf("\"1\"", "true", "null", "[1]", "1.5")) {
            val payload = """{"protocol": $protocol, "session": {"settings": {}, "start_wall_ms": 1}}"""
            assertNull("protocol $protocol should be refused", parseSessionPayload(payload))
        }
    }

    @Test
    fun `a start time of the wrong type is refused rather than coerced`() {
        for (start in listOf("\"1700000000000\"", "true", "null", "{}")) {
            val payload = """{"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": $start}}"""
            assertNull("start $start should be refused", parseSessionPayload(payload))
        }
    }

    @Test
    fun `a missing protocol is refused`() {
        assertNull(parseSessionPayload("""{"session": {"settings": {}, "start_wall_ms": 1}}"""))
    }

    @Test
    fun `nonsense is refused rather than throwing`() {
        for (text in listOf("", "   ", "not json", "[]", "null", "123", "\"a string\"")) {
            assertNull("should refuse: $text", parseSessionPayload(text))
        }
    }

    @Test
    fun `a session with no start time is refused`() {
        assertNull(parseSessionPayload("""{"protocol": $SYNC_PROTOCOL, "session": {"settings": {}}}"""))
        assertNull(
            parseSessionPayload("""{"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": -5}}"""),
        )
    }

    @Test
    fun `a session with no settings is refused`() {
        assertNull(parseSessionPayload("""{"protocol": $SYNC_PROTOCOL, "session": {"start_wall_ms": 1}}"""))
    }

    @Test
    fun `missing settings fields fall back to the defaults`() {
        val payload = """
            {"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": 1}, "phase": null}
        """.trimIndent()
        assertEquals(FocusSettings(), parseSessionPayload(payload)!!.settings)
    }

    @Test
    fun `settings out of range are clamped rather than refused`() {
        val payload = """
            {"protocol": $SYNC_PROTOCOL,
             "session": {"settings": {"focus_minutes": 9999}, "start_wall_ms": 1},
             "phase": null}
        """.trimIndent()
        assertEquals(180, parseSessionPayload(payload)!!.settings.focusMinutes)
    }

    @Test
    fun `an absent allowlist is not a failure`() {
        val payload = """
            {"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": 1}, "phase": null}
        """.trimIndent()
        val parsed = parseSessionPayload(payload)!!
        assertEquals("", parsed.task)
        assertEquals(emptyList<String>(), parsed.blocking)
    }

    @Test
    fun `blank entries in the freeze list are dropped`() {
        val payload = """
            {"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": 1},
             "allowlist": {"freeze": ["discord", "", "  ", "vlc"]}, "phase": null}
        """.trimIndent()
        assertEquals(listOf("discord", "vlc"), parseSessionPayload(payload)!!.blocking)
    }

    @Test
    fun `a phase name this build does not know reads as no phase`() {
        // A newer PC inventing a phase must not be taken for focus, which
        // would hold apps for a reason this phone cannot explain.
        val payload = """
            {"protocol": $SYNC_PROTOCOL, "session": {"settings": {}, "start_wall_ms": 1},
             "phase": {"kind": "meditation", "index": 1, "total": 2, "remaining_ms": 5}}
        """.trimIndent()
        val parsed = parseSessionPayload(payload)!!
        assertNull(parsed.phaseKind)
        assertFalse(parsed.isRunning)
    }

    @Test
    fun `every phase name the desktop sends is understood`() {
        assertEquals(PhaseKind.FOCUS, phaseKindOf("focus"))
        assertEquals(PhaseKind.SHORT_BREAK, phaseKindOf("short_break"))
        assertEquals(PhaseKind.LONG_BREAK, phaseKindOf("long_break"))
        assertNull(phaseKindOf(null))
        assertNull(phaseKindOf(""))
    }

    @Test
    fun `the wire names round trip`() {
        // So a push says the same words the PC uses.
        for (kind in PhaseKind.entries) {
            assertEquals(kind, phaseKindOf(kind.wireName))
        }
    }
}

/**
 * Tests for reading an HTTP reply into a result.
 *
 * The distinction that matters: "the PC has no session" and "I could not read
 * the reply" are different facts. A 200 whose body is unreadable must not be
 * mistaken for an empty session, or the phone adopts nothing and reports
 * success.
 */
class SyncResponseTest {

    private val emptyBody = """{"protocol": $SYNC_PROTOCOL, "session": null, "phase": null}"""
    private val fullBody = """
        {"protocol": $SYNC_PROTOCOL,
         "session": {"settings": {}, "start_wall_ms": 1700000000000},
         "allowlist": {"task": "DSA", "freeze": ["discord"]},
         "phase": {"kind": "focus", "index": 1, "total": 7, "remaining_ms": 60000}}
    """.trimIndent()

    @Test
    fun `a session comes back as a session`() {
        val result = readSessionResponse(200, fullBody)
        assertTrue(result is ApiResult.Ok)
        val session = (result as ApiResult.Ok).session
        assertNotNull(session)
        assertEquals("DSA", session!!.task)
        assertTrue(session.isRunning)
    }

    @Test
    fun `no session on the pc comes back as no session rather than a failure`() {
        val result = readSessionResponse(200, emptyBody)
        assertTrue(result is ApiResult.Ok)
        assertNull((result as ApiResult.Ok).session)
    }

    @Test
    fun `an unreadable two hundred is a failure and not an empty session`() {
        for (body in listOf("", "not json", "[]", """{"protocol": 9, "session": null}""",
                            """{"session": null}""")) {
            val result = readSessionResponse(200, body)
            assertTrue("should fail on: $body", result is ApiResult.Failed)
        }
    }

    @Test
    fun `a bad token is reported as needing pairing again`() {
        assertEquals(ApiResult.Unauthorised, readSessionResponse(401, ""))
        assertEquals(ApiResult.Unauthorised, readSessionResponse(403, ""))
    }

    @Test
    fun `a conflict carries the session that won`() {
        val result = readSessionResponse(409, fullBody)
        assertTrue(result is ApiResult.Conflict)
        assertEquals("DSA", (result as ApiResult.Conflict).session!!.task)
    }

    @Test
    fun `a conflict with an unreadable body is still a conflict`() {
        val result = readSessionResponse(409, "nonsense")
        assertTrue(result is ApiResult.Conflict)
        assertNull((result as ApiResult.Conflict).session)
    }

    @Test
    fun `a method the pc does not allow explains itself`() {
        val result = readSessionResponse(405, "")
        assertTrue(result is ApiResult.Failed)
        assertTrue((result as ApiResult.Failed).reason.contains("needs root"))
    }

    @Test
    fun `a session the pc says had already finished is a failure that says so`() {
        // Only reachable after a long gap between the two devices, now that
        // the start time travels with the offer. The PC refuses it rather
        // than writing a finished session to disk, and the phone's own copy
        // is about to end for the same reason.
        val result = readSessionResponse(410, """{"error": "that session had already finished"}""")
        assertTrue(result is ApiResult.Failed)
        assertTrue((result as ApiResult.Failed).reason.contains("already finished"))
    }

    @Test
    fun `a session the pc refused as finished is not read as a conflict`() {
        // The negative control. Read as a conflict it would put the phone in
        // front of a button asking which session it meant, when the answer
        // is that neither is running.
        val result = readSessionResponse(410, """{"error": "that session had already finished"}""")
        assertFalse(result is ApiResult.Conflict)
        assertFalse(result is ApiResult.Ok)
    }

    @Test
    fun `server errors and anything unexpected are failures`() {
        assertTrue(readSessionResponse(500, "") is ApiResult.Failed)
        assertTrue(readSessionResponse(503, "") is ApiResult.Failed)
        assertTrue(readSessionResponse(418, "") is ApiResult.Failed)
        assertTrue(readSessionResponse(302, "") is ApiResult.Failed)
    }

    @Test
    fun `an empty session is recognised positively rather than by failing to parse`() {
        assertTrue(looksLikeNoSession(emptyBody))
        assertFalse(looksLikeNoSession("not json"))
        assertFalse(looksLikeNoSession("""{"session": null}"""))
        // A protocol that is not this build's, written as one so that
        // bumping SYNC_PROTOCOL cannot quietly turn this case into the
        // opposite of what it was written to check.
        assertFalse(looksLikeNoSession("""{"protocol": ${SYNC_PROTOCOL + 1}, "session": null}"""))
        assertFalse(looksLikeNoSession("""{"protocol": $SYNC_PROTOCOL}"""))
        assertFalse(looksLikeNoSession(fullBody))
    }
}

/**
 * Tests for the body the phone sends when offering its session.
 *
 * Checked by parsing it back with the same parser the PC's payload goes
 * through, so the two directions cannot drift into different spellings.
 */
class StartRequestTest {

    /** A session that began four minutes before it was offered. */
    private val BEGAN = 1_763_955_000_000L


    @Test
    fun `it carries the settings the pc expects`() {
        val body = startRequestBody(
            FocusSettings(focusMinutes = 50, sets = 2), BEGAN, "writing", listOf("slack", "discord"),
        )
        val json = JSONObject(body)
        val settings = json.getJSONObject("settings")
        assertEquals(50, settings.getInt("focus_minutes"))
        assertEquals(2, settings.getInt("sets"))
        assertEquals(5, settings.getInt("short_break_minutes"))
    }

    @Test
    fun `it carries the task and the blocklist`() {
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "writing", listOf("slack")))
        val allowlist = json.getJSONObject("allowlist")
        assertEquals("writing", allowlist.getString("task"))
        assertEquals("slack", allowlist.getJSONArray("freeze").getString(0))
    }

    @Test
    fun `settings out of range are clamped before being sent`() {
        val json = JSONObject(startRequestBody(FocusSettings(focusMinutes = 9999), BEGAN, "", emptyList()))
        assertEquals(180, json.getJSONObject("settings").getInt("focus_minutes"))
    }

    @Test
    fun `an empty blocklist is sent as an empty list rather than omitted`() {
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList()))
        assertEquals(0, json.getJSONObject("allowlist").getJSONArray("freeze").length())
    }

    @Test
    fun `it carries the day's tasks and total`() {
        // The PC's daemon runs as root and cannot read the task list out of
        // your home, so a session started from the phone has to bring it.
        // Without this the bars on both devices read "no tasks set" until
        // the next session started from the PC.
        val day = Day(
            tasks = listOf(Task("Fullstack interview prep"), Task("Javascript guide")),
            dailyMinutes = 360,
        )
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList(), day))
        val sent = parseDay(json.getJSONObject("day"))
        assertEquals(listOf("Fullstack interview prep", "Javascript guide"),
                     sent.tasks.map { it.name })
        assertEquals(360, sent.dailyMinutes)
    }

    @Test
    fun `the day survives the round trip through the pc's own parser`() {
        // The same parser that reads the PC's payload, so the two directions
        // cannot drift into different spellings of the same thing.
        val day = Day(tasks = listOf(Task("DSA", domains = listOf("leetcode.com"))))
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList(), day))
        val sent = parseDay(json.getJSONObject("day"))
        assertEquals(listOf("leetcode.com"), sent.tasks.first().domains)
    }

    @Test
    fun `it carries the time the session began`() {
        // The bug this closes: without it the PC stamped its own clock on an
        // arriving session, so the seconds the push takes were thrown away,
        // the plan began again from zero and the phone, adopting the reply,
        // restarted with it.
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList()))
        assertEquals(BEGAN, json.getLong("start_wall_ms"))
    }

    @Test
    fun `the start time is sent as a number rather than text`() {
        // It is compared for exact equality against the PC's copy, and "123"
        // is not 123 on the other side of the wire.
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList()))
        assertTrue(json.get("start_wall_ms") is Number)
    }

    @Test
    fun `a day is always present even when there are no tasks`() {
        // One shape rather than two. A caller reading the body never has to
        // ask whether the field is there.
        val json = JSONObject(startRequestBody(FocusSettings(), BEGAN, "", emptyList()))
        assertEquals(0, parseDay(json.getJSONObject("day")).tasks.size)
    }
}

/**
 * Tests for making sense of a pasted address.
 *
 * `focusctl pair` prints the address, the port and a curl command containing
 * both, so any of them could plausibly be what arrives. Refusing all but a
 * bare host would be defensible and annoying.
 */
class AddressParsingTest {

    private val default = 46337

    @Test
    fun `a bare ipv4 address gets the default port`() {
        assertEquals(AddressParts("192.168.1.28", default), parseAddress("192.168.1.28"))
    }

    @Test
    fun `a host and port are both taken`() {
        assertEquals(AddressParts("192.168.1.28", 1234), parseAddress("192.168.1.28:1234"))
    }

    @Test
    fun `a url is reduced to its host and port`() {
        assertEquals(
            AddressParts("192.168.1.28", 46337),
            parseAddress("http://192.168.1.28:46337/session"),
        )
        assertEquals(AddressParts("192.168.1.28", default), parseAddress("http://192.168.1.28/"))
    }

    @Test
    fun `a bracketed ipv6 literal works with and without a port`() {
        assertEquals(AddressParts("fe80::1", 46337), parseAddress("[fe80::1]:46337"))
        assertEquals(AddressParts("fe80::1", default), parseAddress("[fe80::1]"))
        assertEquals(
            AddressParts("2401:4900:88ca:19fb::1", 46337),
            parseAddress("http://[2401:4900:88ca:19fb::1]:46337/session"),
        )
    }

    @Test
    fun `a bare ipv6 literal is treated as a host`() {
        // Unbracketed, a trailing colon and port cannot be told apart from
        // part of the address, so the whole thing is the host.
        assertEquals(
            AddressParts("2401:4900:88ca:19fb::1", default),
            parseAddress("2401:4900:88ca:19fb::1"),
        )
    }

    @Test
    fun `a hostname works too`() {
        assertEquals(AddressParts("hunter2106.local", default), parseAddress("hunter2106.local"))
    }

    @Test
    fun `surrounding whitespace and quotes are not part of it`() {
        assertEquals(AddressParts("192.168.1.28", 46337), parseAddress("  '192.168.1.28:46337' "))
    }

    @Test
    fun `nothing usable reads as nothing`() {
        for (text in listOf("", "   ", "://", "http://", "/session", ":", "\"\"")) {
            assertNull("should refuse: '$text'", parseAddress(text))
        }
    }

    @Test
    fun `a port that is not a number is refused rather than ignored`() {
        // Silently falling back to the default would connect to the wrong
        // place and report it as unreachable.
        assertNull(parseAddress("192.168.1.28:abc"))
        assertNull(parseAddress("[fe80::1]:abc"))
    }

    @Test
    fun `a port outside the range is refused`() {
        assertNull(parseAddress("192.168.1.28:0"))
        assertNull(parseAddress("192.168.1.28:70000"))
        assertNull(parseAddress("192.168.1.28:-1"))
    }

    @Test
    fun `the default port can be overridden`() {
        assertEquals(AddressParts("10.0.0.5", 9), parseAddress("10.0.0.5", defaultPort = 9))
    }
}

class TokenCleaningTest {

    @Test
    fun `whitespace and quotes from a paste are removed`() {
        assertEquals("abc123", cleanToken("  abc123\n"))
        assertEquals("abc123", cleanToken("'abc123'"))
        assertEquals("abc123", cleanToken("\"abc123\""))
        assertEquals("abc123", cleanToken("  \"abc123\"  "))
    }

    @Test
    fun `a token with nothing in it stays empty`() {
        assertEquals("", cleanToken("   "))
        assertEquals("", cleanToken(""))
    }

    @Test
    fun `the token itself is not altered`() {
        val real = "BLAN8Nti8hNQx59sDYGWuwTwH8lMhzSdpUs0CHedeKk"
        assertEquals(real, cleanToken(real))
    }
}

/**
 * Tests for choosing which of a service's addresses to try.
 *
 * Written after the phone resolved the PC's IPv6 address first and then could
 * not connect to it, which looked from the outside like discovery failing.
 */
class AddressPreferenceTest {

    private val ipv4 = AddressCandidate("192.168.1.28", isIpv4 = true)
    private val ipv6 = AddressCandidate("2401:4900:88ca:19fb::1", isIpv4 = false)
    private val loopback4 = AddressCandidate("127.0.0.1", isIpv4 = true, isLoopback = true)
    private val loopback6 = AddressCandidate("::1", isIpv4 = false, isLoopback = true)
    private val linkLocal = AddressCandidate("fe80::1", isIpv4 = false, isLinkLocal = true)
    private val wildcard = AddressCandidate("0.0.0.0", isIpv4 = true, isAnyLocal = true)

    @Test
    fun `ipv4 is preferred when both are offered`() {
        assertEquals("192.168.1.28", preferredAddress(listOf(ipv6, ipv4)))
        assertEquals("192.168.1.28", preferredAddress(listOf(ipv4, ipv6)))
    }

    @Test
    fun `ipv6 is used when it is all there is`() {
        assertEquals("2401:4900:88ca:19fb::1", preferredAddress(listOf(ipv6)))
    }

    @Test
    fun `loopback is never chosen`() {
        // avahi advertises on lo as well, and 127.0.0.1 found over the
        // network means this phone, not the PC.
        assertNull(preferredAddress(listOf(loopback4, loopback6)))
        assertEquals("192.168.1.28", preferredAddress(listOf(loopback4, ipv4)))
    }

    @Test
    fun `a link local ipv6 address is never chosen`() {
        // It needs a scope id to be usable at all.
        assertNull(preferredAddress(listOf(linkLocal)))
        assertEquals("192.168.1.28", preferredAddress(listOf(linkLocal, ipv4)))
    }

    @Test
    fun `a wildcard address is never chosen`() {
        assertNull(preferredAddress(listOf(wildcard)))
    }

    @Test
    fun `nothing usable reads as nothing`() {
        assertNull(preferredAddress(emptyList()))
        assertNull(preferredAddress(listOf(loopback4, linkLocal, wildcard)))
        assertNull(preferredAddress(listOf(AddressCandidate("", isIpv4 = true))))
    }

    @Test
    fun `the order given is kept within a family`() {
        val first = AddressCandidate("192.168.1.28", isIpv4 = true)
        val second = AddressCandidate("10.0.0.5", isIpv4 = true)
        assertEquals("192.168.1.28", preferredAddress(listOf(first, second)))
        assertEquals("10.0.0.5", preferredAddress(listOf(second, first)))
    }

    @Test
    fun `the real set this phone resolved picks the one that answers`() {
        // What the device actually reported: an IPv6 address, the routable
        // IPv4 one, and loopback, in that order.
        val real = listOf(
            AddressCandidate("2401:4900:88ca:19fb:78ad:59c7:de51:fd84", isIpv4 = false),
            AddressCandidate("192.168.1.28", isIpv4 = true),
            AddressCandidate("127.0.0.1", isIpv4 = true, isLoopback = true),
        )
        assertEquals("192.168.1.28", preferredAddress(real))
    }
}


/**
 * Tests for turning an HTTP result into what is known about the PC.
 *
 * The one distinction that matters: a PC that answered and has nothing is not
 * the same as a PC that could not be asked. Getting that wrong reported a
 * request which returned 200 as a failure, and it is the third time this
 * project has made that mistake with a nullable.
 */
class RemoteStateTest {

    private fun session(kind: PhaseKind? = PhaseKind.FOCUS) = RemoteSession(
        settings = FocusSettings(),
        startWallMs = 1_700_000_000_000L,
        task = "DSA",
        blocking = listOf("discord"),
        phaseKind = kind,
        phaseIndex = 1,
        totalPhases = 7,
        remainingMs = 60_000L,
    )

    @Test
    fun `an answer with no session is idle, not unknown`() {
        assertEquals(RemoteState.Idle, remoteStateOf(ApiResult.Ok(null)))
    }

    @Test
    fun `an answer with a running session is running`() {
        val state = remoteStateOf(ApiResult.Ok(session()))
        assertTrue(state is RemoteState.Running)
        assertEquals("DSA", (state as RemoteState.Running).session.task)
    }

    @Test
    fun `an answer with a finished session is idle`() {
        assertEquals(RemoteState.Idle, remoteStateOf(ApiResult.Ok(session(kind = null))))
    }

    @Test
    fun `a conflict carries the session that won`() {
        val state = remoteStateOf(ApiResult.Conflict(session()))
        assertTrue(state is RemoteState.Running)
    }

    @Test
    fun `a failure is unknown rather than idle`() {
        assertEquals(RemoteState.Unknown, remoteStateOf(ApiResult.Failed("no route")))
    }

    @Test
    fun `a refused token is unknown rather than idle`() {
        // The PC may well have a session; this phone is not allowed to see
        // it. Reading that as "nothing there" would have the phone offering
        // to replace a session it cannot read.
        assertEquals(RemoteState.Unknown, remoteStateOf(ApiResult.Unauthorised))
    }
}

/**
 * The day crossing the wire.
 *
 * The rule here is the opposite of the one for the session, and on purpose:
 * a session that cannot be read in full is refused outright, because it
 * decides whether apps are frozen. A day that cannot be read costs the bars
 * and nothing else, so it degrades to no tasks rather than rejecting a
 * session the phone still has to enforce.
 */
class SyncDayTest {

    private fun payload(day: String?): String {
        val dayPart = if (day == null) "" else ""","day":$day"""
        return """
            {"protocol":$SYNC_PROTOCOL,
             "session":{"settings":{"focus_minutes":25},"start_wall_ms":1000},
             "allowlist":{"task":"x","sites":{"domains":[],"urls":[]},"freeze":[]},
             "phase":{"kind":"focus","index":0,"total":7,"remaining_ms":1000}
             $dayPart}
        """.trimIndent()
    }

    @Test
    fun `the tasks arrive in priority order`() {
        val remote = parseSessionPayload(payload(
            """{"daily_minutes":360,"tasks":[{"name":"prep"},{"name":"guide"},{"name":"ref"}]}"""
        ))
        assertEquals(listOf("prep", "guide", "ref"), remote?.day?.tasks?.map { it.name })
    }

    @Test
    fun `the allocations are worked out here, not sent`() {
        val remote = parseSessionPayload(payload(
            """{"daily_minutes":360,"tasks":[{"name":"a"},{"name":"b"},{"name":"c"}]}"""
        ))
        assertEquals(
            listOf(3L * 60 * MINUTE_MS, 2L * 60 * MINUTE_MS, 1L * 60 * MINUTE_MS),
            remote?.day?.allocations(),
        )
    }

    @Test
    fun `a task brings its sites with it`() {
        val remote = parseSessionPayload(payload(
            """{"daily_minutes":360,"tasks":[{"name":"a","sites":{"domains":["x.com"],"urls":["https://y.com/z"]}}]}"""
        ))
        val task = remote?.day?.tasks?.first()
        assertEquals(listOf("x.com"), task?.domains)
        assertEquals(listOf("https://y.com/z"), task?.urls)
    }

    @Test
    fun `an older pc that sends no day is still a session`() {
        val remote = parseSessionPayload(payload(null))
        assertNotNull(remote)
        assertEquals(emptyList<Task>(), remote?.day?.tasks)
        assertTrue(remote!!.isRunning)
    }

    @Test
    fun `a day that cannot be read costs the bars and not the session`() {
        for (junk in listOf("5", "\"text\"", "[]", """{"tasks":"no"}""", """{"tasks":[1,2]}""")) {
            val remote = parseSessionPayload(payload(junk))
            assertNotNull("junk day rejected the whole session: $junk", remote)
            assertEquals(emptyList<Task>(), remote?.day?.tasks)
        }
    }

    @Test
    fun `unnamed tasks are dropped rather than shown blank`() {
        val remote = parseSessionPayload(payload(
            """{"daily_minutes":360,"tasks":[{"name":"a"},{"name":"  "},{}]}"""
        ))
        assertEquals(listOf("a"), remote?.day?.tasks?.map { it.name })
    }

    @Test
    fun `a silly daily total is clamped rather than believed`() {
        val remote = parseSessionPayload(payload(
            """{"daily_minutes":99999,"tasks":[{"name":"a"}]}"""
        ))
        assertEquals(DAILY_RANGE.last, remote?.day?.dailyMinutes)
    }

    @Test
    fun `a missing total falls back to the default`() {
        val remote = parseSessionPayload(payload("""{"tasks":[{"name":"a"}]}"""))
        assertEquals(DEFAULT_DAILY_MINUTES, remote?.day?.dailyMinutes)
    }

    @Test
    fun `more tasks than a day may hold are capped`() {
        val many = (1..20).joinToString(",") { """{"name":"t$it"}""" }
        val remote = parseSessionPayload(payload("""{"daily_minutes":360,"tasks":[$many]}"""))
        assertEquals(MAX_TASKS, remote?.day?.tasks?.size)
    }
}

/**
 * Today's figures crossing the wire.
 *
 * Unknown and zero are different claims throughout. A report that cannot be
 * read is null rather than a map of zeroes, because a zero is a statement
 * about the person reading it and null is a statement about the report.
 */
class SyncProgressTest {

    private fun payload(progress: String?): String {
        val part = if (progress == null) "" else ""","progress":$progress"""
        return """
            {"protocol":$SYNC_PROTOCOL,
             "session":{"settings":{"focus_minutes":25},"start_wall_ms":1000},
             "allowlist":{"task":"x","sites":{"domains":[],"urls":[]},"freeze":[]},
             "day":{"daily_minutes":360,"tasks":[{"name":"prep"},{"name":"guide"}]},
             "phase":{"kind":"focus","index":0,"total":7,"remaining_ms":1000}
             $part}
        """.trimIndent()
    }

    private val good =
        """{"day_start_wall_ms":500,"worked_ms":90000,
            "by_task":{"prep":60000,"guide":30000},"reported_wall_ms":10000}"""

    @Test
    fun `the figures arrive`() {
        val progress = parseSessionPayload(payload(good))?.progress
        assertEquals(90_000L, progress?.workedMs)
        assertEquals(mapOf("prep" to 60_000L, "guide" to 30_000L), progress?.byTask)
        assertEquals(500L, progress?.dayStartWallMs)
    }

    @Test
    fun `they drive the bars`() {
        val remote = parseSessionPayload(payload(good))!!
        val bars = progressFor(remote.day, remote.progress!!.byTask)
        assertEquals(listOf(60_000L, 30_000L), bars.map { it.workedMs })
        assertEquals(listOf(4L * 60 * MINUTE_MS, 2L * 60 * MINUTE_MS), bars.map { it.allocatedMs })
    }

    @Test
    fun `a pc that sent none is not an error`() {
        val remote = parseSessionPayload(payload(null))
        assertNotNull(remote)
        assertNull(remote?.progress)
    }

    @Test
    fun `an explicit null is the same as none`() {
        assertNull(parseSessionPayload(payload("null"))?.progress)
    }

    @Test
    fun `an unreadable report is unknown rather than zero`() {
        for (junk in listOf("5", "[]", """{"worked_ms":1}""",
                            """{"day_start_wall_ms":500}""",
                            """{"day_start_wall_ms":"soon","worked_ms":1,"reported_wall_ms":1}""")) {
            val remote = parseSessionPayload(payload(junk))
            assertNotNull("a bad report rejected the session: $junk", remote)
            assertNull("junk read as a figure: $junk", remote?.progress)
        }
    }

    @Test
    fun `a report claiming more task time than worked time is refused whole`() {
        val lie = """{"day_start_wall_ms":500,"worked_ms":1000,
                      "by_task":{"prep":999999},"reported_wall_ms":10000}"""
        assertNull(parseSessionPayload(payload(lie))?.progress)
    }

    @Test
    fun `tasks with no time are left out rather than drawn at zero`() {
        val some = """{"day_start_wall_ms":500,"worked_ms":60000,
                       "by_task":{"prep":60000,"guide":0},"reported_wall_ms":10000}"""
        val progress = parseSessionPayload(payload(some))?.progress
        assertEquals(setOf("prep"), progress?.byTask?.keys)
    }

    @Test
    fun `freshness is a window, not a moment`() {
        val progress = parseSessionPayload(payload(good))!!.progress!!
        assertTrue(progress.fresh(10_000))
        assertTrue(progress.fresh(10_000 + REPORT_STALE_MS))
        assertFalse(progress.fresh(10_000 + REPORT_STALE_MS + 1))
        assertFalse("a report from the future is a moved clock", progress.fresh(9_000))
    }

    @Test
    fun `the day boundary lets the phone tell today from yesterday`() {
        val progress = parseSessionPayload(payload(good))!!.progress!!
        assertTrue(progress.covers(500))
        assertFalse(progress.covers(86_400_500))
    }
}

/**
 * Keeping what the PC said, so the bars survive it sleeping.
 *
 * The round trip goes through the same parser the wire uses, which is the
 * point: one reader for both means a stored day and a received day cannot
 * drift into meaning different things.
 */
class StoredDayTest {

    private val day = Day(
        tasks = listOf(
            Task("prep", domains = listOf("leetcode.com"), urls = listOf("https://claude.ai/chat/a")),
            Task("guide"),
        ),
        dailyMinutes = 420,
    )

    @Test
    fun `a day survives being written and read`() {
        val again = dayFromJson(dayToJson(day))
        assertEquals(day.tasks.map { it.name }, again.tasks.map { it.name })
        assertEquals(listOf("leetcode.com"), again.tasks.first().domains)
        assertEquals(listOf("https://claude.ai/chat/a"), again.tasks.first().urls)
        assertEquals(420, again.dailyMinutes)
    }

    @Test
    fun `the allocations survive by being derived rather than written`() {
        assertEquals(day.allocations(), dayFromJson(dayToJson(day)).allocations())
        assertFalse("an allocation was written down", dayToJson(day).contains("allocation"))
    }

    @Test
    fun `an empty day round trips as empty`() {
        assertEquals(emptyList<Task>(), dayFromJson(dayToJson(Day())).tasks)
    }

    @Test
    fun `nothing stored is an empty day rather than a crash`() {
        for (text in listOf(null, "", "   ", "{not json", "[]", "5")) {
            assertEquals(emptyList<Task>(), dayFromJson(text).tasks)
        }
    }

    @Test
    fun `todays figures survive the round trip`() {
        val progress = ReportedProgress(
            dayStartWallMs = 500,
            workedMs = 90_000,
            byTask = mapOf("prep" to 60_000L, "guide" to 30_000L),
            reportedWallMs = 10_000,
        )
        val again = progressFromJson(progressToJson(progress))
        assertEquals(progress, again)
    }

    @Test
    fun `when it was said survives, so a stale figure can be known to be stale`() {
        val progress = ReportedProgress(500, 1000, emptyMap(), 123_456)
        assertEquals(123_456L, progressFromJson(progressToJson(progress))?.reportedWallMs)
    }

    @Test
    fun `nothing stored is no figures rather than zeroes`() {
        for (text in listOf(null, "", "{not json", "[]")) {
            assertNull(progressFromJson(text))
        }
    }

    @Test
    fun `a stored lie is refused on the way back in too`() {
        val lie = """{"day_start_wall_ms":1,"worked_ms":100,
                      "by_task":{"prep":99999},"reported_wall_ms":1}"""
        assertNull(progressFromJson(lie))
    }

    @Test
    fun `what is written is what the wire parser reads`() {
        /**
         * One reader for both. If these ever diverge, a day that arrives
         * fine would fail to come back out of storage, which is the sort of
         * bug that only shows up after the laptop goes to sleep.
         */
        val fromStorage = dayFromJson(dayToJson(day))
        val fromWire = parseDay(JSONObject(dayToJson(day)))
        assertEquals(fromWire, fromStorage)
    }
}

/**
 * Which decisions the app may act on without being asked.
 *
 * The original design said nothing happens automatically, which is right for
 * a tool that freezes your applications and wrong for two devices meant to
 * be one: a session you have to adopt by hand is a session the phone is not
 * in, and the phone not being in it is the hole the feature exists to close.
 */
class AutomaticActionsTest {

    @Test
    fun `adopting is automatic, because it ends with one session`() {
        assertTrue(SyncAction.ADOPT.isAutomatic)
    }

    @Test
    fun `offering is automatic too, so starting on either device works`() {
        assertTrue(SyncAction.PUSH.isAutomatic)
    }

    @Test
    fun `a conflict is never automatic`() {
        // Two different sessions are running and agreeing means throwing one
        // away. Nothing here knows which one was meant, and guessing would end
        // somebody's focus block without being asked.
        assertFalse(SyncAction.CONFLICT.isAutomatic)
    }

    @Test
    fun `being in sync is not an action`() {
        assertFalse(SyncAction.IN_SYNC.isAutomatic)
    }

    @Test
    fun `having nothing to do is not an action`() {
        assertFalse(SyncAction.NOTHING.isAutomatic)
    }

    @Test
    fun `ending is automatic too, because the plan is already over elsewhere`() {
        assertTrue(SyncAction.END.isAutomatic)
    }

    @Test
    fun `exactly these are automatic, and nothing else quietly becomes so`() {
        // The set rather than the count. The count version of this said "two
        // of the five" and went red the moment a sixth action existed, which
        // told me the number had changed and nothing about whether the right
        // ones were automatic.
        assertEquals(
            setOf(SyncAction.ADOPT, SyncAction.PUSH, SyncAction.END),
            SyncAction.values().filter { it.isAutomatic }.toSet(),
        )
    }
}

/**
 * Stopping has to stick.
 *
 * The bug this is written against: stopping a session on one device started
 * it again on both. The phone saw no session on the PC, still had its own
 * copy, concluded the PC was missing out, and offered it back. The evidence
 * on the machine was a session reading "no task named", because a pushed
 * session carries no task list while one started with focusctl does.
 *
 * Absence was never the fact. Having shared a session and then not finding
 * it is the fact, and it means ended.
 */
class StoppingSticksTest {

    private val settings = FocusSettings(focusMinutes = 25, focusBlocksPerSet = 2)
    private val startedAt = 1_000_000L
    private val local = LocalSession(SessionStart(startedAt, 0), settings)
    private val midSession = startedAt + 60_000L

    private fun action(remote: RemoteState, shared: Long?) = syncAction(
        local = local,
        remote = remote,
        localEffectiveMs = 60_000L,
        lastSharedStartWallMs = shared,
    )

    @Test
    fun `a session the two were sharing, now gone from the pc, is ended here`() {
        assertEquals(SyncAction.END, action(RemoteState.Idle, shared = startedAt))
    }

    @Test
    fun `and it is never offered back`() {
        assertTrue(action(RemoteState.Idle, shared = startedAt) != SyncAction.PUSH)
    }

    @Test
    fun `a session this phone started alone is still offered`() {
        assertEquals(SyncAction.PUSH, action(RemoteState.Idle, shared = null))
    }

    @Test
    fun `a different session having been shared does not end this one`() {
        // The marker is the identity of the shared session, not a flag. An
        // earlier session that ended must not silently end the next one.
        assertEquals(SyncAction.PUSH, action(RemoteState.Idle, shared = 999_999L))
    }

    @Test
    fun `an unreachable pc ends nothing`() {
        // Silence is not an ending. A phone that cannot reach the PC still
        // enforces its own session, and treating a timeout as "the PC stopped"
        // would unblock everything the moment wifi hiccuped.
        assertEquals(SyncAction.NOTHING, action(RemoteState.Unknown, shared = startedAt))
    }

    @Test
    fun `still running there means in sync, not ended`() {
        val remote = RemoteState.Running(
            RemoteSession(
                settings = settings,
                startWallMs = startedAt,
                task = "",
                blocking = emptyList(),
                phaseKind = PhaseKind.FOCUS,
                phaseIndex = 0,
                totalPhases = 3,
                remainingMs = 60_000,
            )
        )
        assertEquals(SyncAction.IN_SYNC, action(remote, shared = startedAt))
    }

    @Test
    fun `with no session here there is nothing to end`() {
        assertEquals(
            SyncAction.NOTHING,
            syncAction(null, RemoteState.Idle, 60_000L, startedAt),
        )
    }

    @Test
    fun `ending is automatic, because the plan is already over elsewhere`() {
        assertTrue(SyncAction.END.isAutomatic)
    }
}



/**
 * The chosen task crossing the wire with the figures.
 *
 * It cannot travel with the session: the PC's daemon runs as root from boot
 * and the choice is a file in the user's home, so the only thing that can say
 * it is the PC's floating timer, which is already saying the figures.
 */
class ProgressChosenTest {

    private fun payload(body: String) = parseProgress(org.json.JSONObject(body))

    @Test
    fun `the chosen task is read off a report`() {
        val report = payload(
            """{"day_start_wall_ms":0,"worked_ms":60000,"reported_wall_ms":1,"chosen":"DSA"}""",
        )
        assertEquals("DSA", report!!.chosen)
    }

    @Test
    fun `a report from an older pc has none and still reads`() {
        // The timer and the daemon are updated separately, and refusing a
        // report without this field would lose the bars entirely.
        val report = payload(
            """{"day_start_wall_ms":0,"worked_ms":60000,"reported_wall_ms":1}""",
        )
        assertEquals("", report!!.chosen)
    }

    @Test
    fun `surrounding space is taken off, because the name is a key`() {
        val report = payload(
            """{"day_start_wall_ms":0,"worked_ms":1,"reported_wall_ms":1,"chosen":"  a  "}""",
        )
        assertEquals("a", report!!.chosen)
    }

    @Test
    fun `it survives being kept on this phone and read back`() {
        // The bars are drawn from storage so they work with the laptop
        // asleep, so the current task has to survive the same trip.
        val kept = ReportedProgress(
            dayStartWallMs = 0L, workedMs = 60_000L,
            byTask = mapOf("a" to 60_000L), reportedWallMs = 1L, chosen = "a",
        )
        assertEquals(kept, progressFromJson(progressToJson(kept)))
    }
}

/**
 * When this phone tells the laptop what it has watched you do.
 *
 * Small arithmetic with two failures that would never be reported. Sending
 * too often costs the radio and nothing says so. Sending an unchanged total
 * keeps this phone's claim fresh, which holds up the laptop's maximum on
 * behalf of a phone lying face down on the desk, and nothing says that
 * either: the laptop would simply go on earning a focus block from a device
 * that had stopped watching.
 */
class ClaimingTest {

    private val start = 1_700_000_000_000L

    private fun fresh() = Claiming().forSession(start)

    @Test
    fun `the first claim of a session goes at once`() {
        // Including at zero, which is a real total rather than nothing: a
        // session that begins paired says so on its first sample instead of
        // waiting to have earned something.
        assertTrue(fresh().worthSending(witnessedMs = 0L, nowRealtimeMs = 1_000L))
    }

    @Test
    fun `an unchanged total is not sent again`() {
        val told = fresh().attempted(1_000L).took(60_000L)
        assertFalse(told.worthSending(60_000L, 1_000L + CLAIM_EVERY_MS))
    }

    @Test
    fun `a smaller total is not sent either`() {
        // A ledger that lost a day's records and started again. The laptop
        // would drop it anyway, since the clock there never goes backwards,
        // so there is nothing to spend a request on.
        val told = fresh().attempted(1_000L).took(60_000L)
        assertFalse(told.worthSending(10_000L, 1_000L + CLAIM_EVERY_MS))
    }

    @Test
    fun `a grown total waits for the interval`() {
        val told = fresh().attempted(1_000L).took(60_000L)
        assertFalse(told.worthSending(90_000L, 1_000L + CLAIM_EVERY_MS - 1))
        assertTrue(told.worthSending(90_000L, 1_000L + CLAIM_EVERY_MS))
    }

    @Test
    fun `an attempt that failed still costs the interval`() {
        // Recorded before the request rather than after it. A laptop that is
        // switched off is asked again at the interval rather than on every
        // sample, and the claim being cumulative is what makes that free.
        val tried = fresh().attempted(1_000L)
        assertFalse(tried.worthSending(90_000L, 1_000L + CLAIM_EVERY_MS - 1))
        assertTrue(tried.worthSending(90_000L, 1_000L + CLAIM_EVERY_MS))
    }

    @Test
    fun `a new session starts over`() {
        // Without this a long first session would hold the next one back
        // until it had earned more than the last one did.
        val told = fresh().attempted(1_000L).took(2 * 60 * 60_000L)
        val next = told.forSession(start + 3 * 60 * 60_000L)
        assertTrue(next.worthSending(0L, 1_000L))
    }

    @Test
    fun `the same session is not reset by being asked about`() {
        val told = fresh().attempted(1_000L).took(60_000L)
        assertEquals(told, told.forSession(start))
    }

    @Test
    fun `being told cannot lower what the laptop has`() {
        // Two claims in flight at once is not supposed to happen, and this
        // is what it would cost if it did: nothing. The later word is the
        // larger one rather than whichever reply arrived last.
        val told = fresh().took(90_000L).took(60_000L)
        assertFalse(told.worthSending(90_000L, 10_000_000L))
    }

    @Test
    fun `the interval is a few samples rather than every one`() {
        // Pinned because the cost of getting it wrong is a radio wake every
        // five seconds for the length of a session, which is invisible in a
        // test and obvious on a battery.
        assertTrue(CLAIM_EVERY_MS >= 10_000L)
        assertTrue(CLAIM_EVERY_MS < CLAIM_STALE_MS)
    }

    @Test
    fun `the relay is read off the reply whether or not a session is running`() {
        // Beside the session rather than inside it, for the reason the tabs
        // are: it is a fact about that machine and arrives either way.
        val idle = """{"protocol":2,"session":null,"relay":"https://r.example.com/relay/pc"}"""
        assertEquals("https://r.example.com/relay/pc", parseRelay(idle))
        val ok = readSessionResponse(200, idle) as ApiResult.Ok
        assertEquals("https://r.example.com/relay/pc", ok.relay)
        assertEquals(null, ok.session)
    }

    @Test
    fun `a reply that never mentions a relay is not one saying there is none`() {
        // The difference a build older than the relay turns on: null leaves
        // what the phone has alone, empty clears it.
        assertEquals(null, parseRelay("""{"protocol":2,"session":null}"""))
        assertEquals("", parseRelay("""{"protocol":2,"session":null,"relay":""}"""))
        assertEquals(null, parseRelay("not json at all"))
    }

    @Test
    fun `a code that is accepted comes back as the token`() {
        val said = readPairResponse(200, """{"token":"a-long-secret"}""")
        assertEquals(PairResult.Ok("a-long-secret"), said)
    }

    @Test
    fun `a refusal keeps the pc's own words`() {
        // Which refusal it was is the whole of the help: nobody opened a
        // window, the code expired, that is not the code. The status is the
        // same for all three on purpose, so the words are all there is.
        val said = readPairResponse(403, """{"error":"that code has expired"}""")
        assertEquals(PairResult.Refused("that code has expired"), said)
    }

    @Test
    fun `a refusal with no words still says something`() {
        assertEquals(PairResult.Refused("that code was not accepted"), readPairResponse(403, "{}"))
    }

    @Test
    fun `a pc that has never heard of pairing says so as a failure`() {
        // Not a refusal: nothing was judged. It sends somebody to update
        // the PC rather than to retype the code.
        assertEquals(
            PairResult.Failed("that PC is too old to pair with a code"),
            readPairResponse(404, ""),
        )
    }

    @Test
    fun `an answer with no token in it is not a success`() {
        assertEquals(
            PairResult.Failed("the PC's answer could not be read"),
            readPairResponse(200, """{"ok":true}"""),
        )
        assertEquals(
            PairResult.Failed("the PC's answer could not be read"),
            readPairResponse(200, "not json"),
        )
    }
}
