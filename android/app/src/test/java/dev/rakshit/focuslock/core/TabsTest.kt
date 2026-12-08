package dev.rakshit.focuslock.core

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Tests for the tabs the laptop offers and this phone will open.
 *
 * This is the third place the same url is refused, after the extension and
 * the daemon, and the three are not redundant: this one is the last line
 * against whatever actually came off the socket. A phone that opens whatever
 * it is handed is a phone that can be made to open anything.
 */
class TabsTest {

    private val now = 1_700_000_000_000L

    private fun payload(vararg rows: Pair<String, String>, seen: Long = now): String {
        val tabs = rows.joinToString(",") { (title, url) ->
            """{"title": ${JSONObject.quote(title)}, "url": ${JSONObject.quote(url)}}"""
        }
        return """{"protocol": $SYNC_PROTOCOL, "session": null, "tabs": {"tabs": [$tabs], "seen_wall_ms": $seen}}"""
    }

    // -- what this phone will open -------------------------------------

    @Test
    fun `an ordinary page arrives intact`() {
        val tabs = parseOpenTabs(payload("Claude" to "https://claude.ai/new"))!!
        assertEquals(1, tabs.size)
        assertEquals("Claude", tabs.tabs[0].title)
        assertEquals("https://claude.ai/new", tabs.tabs[0].url)
    }

    @Test
    fun `anything that is not http or https is refused here too`() {
        // Even though the extension and the daemon both refuse these. This
        // is what came off a socket, and an intent built from it would
        // launch whatever the url names.
        val tabs = parseOpenTabs(
            payload(
                "a" to "file:///etc/passwd",
                "b" to "chrome://settings",
                "c" to "intent://evil#Intent;scheme=x;end",
                "d" to "javascript:alert(1)",
                "e" to "content://media/external/images/1",
            ),
        )!!
        assertEquals(0, tabs.size)
    }

    @Test
    fun `a scheme that would only pass after truncation is refused`() {
        val long = "javascript:" + "a".repeat(TAB_URL_LIMIT * 2)
        assertEquals(0, parseOpenTabs(payload("x" to long))!!.size)
    }

    @Test
    fun `a page with no title shows its url instead`() {
        val tab = parseOpenTabs(payload("" to "https://example.com/page"))!!.tabs[0]
        assertEquals("https://example.com/page", tab.shown)
    }

    @Test
    fun `a titled page shows its title`() {
        val tab = parseOpenTabs(payload("Claude" to "https://claude.ai"))!!.tabs[0]
        assertEquals("Claude", tab.shown)
    }

    @Test
    fun `a long title is cut and a messy one is flattened`() {
        val tabs = parseOpenTabs(
            payload("T".repeat(500) to "https://a.test", "  a\n\tb " to "https://b.test"),
        )!!
        assertEquals(TAB_TITLE_LIMIT, tabs.tabs[0].title.length)
        assertEquals("a b", tabs.tabs[1].title)
    }

    @Test
    fun `the same page twice is one page`() {
        val tabs = parseOpenTabs(
            payload("Claude" to "https://claude.ai", "Claude (2)" to "https://claude.ai"),
        )!!
        assertEquals(1, tabs.size)
    }

    @Test
    fun `the list is capped`() {
        val rows = (0 until 300).map { "t$it" to "https://x.test/$it" }.toTypedArray()
        assertEquals(MAX_TABS, parseOpenTabs(payload(*rows))!!.size)
    }

    // -- reading the payload -------------------------------------------

    @Test
    fun `tabs are read even with no session running`() {
        // The case they exist for: the laptop idle with an article open.
        // parseSessionPayload gives up here, so these cannot live inside it.
        val body = payload("Claude" to "https://claude.ai")
        assertNull(parseSessionPayload(body))
        assertEquals(1, parseOpenTabs(body)!!.size)
    }

    @Test
    fun `tabs are read with a session running too`() {
        val body = """
            {"protocol": $SYNC_PROTOCOL,
             "session": {"settings": {"focus_minutes": 25}, "start_wall_ms": $now},
             "tabs": {"tabs": [{"title": "Claude", "url": "https://claude.ai"}],
                      "seen_wall_ms": $now}}
        """.trimIndent()
        assertNotNull(parseSessionPayload(body))
        assertEquals(1, parseOpenTabs(body)!!.size)
    }

    @Test
    fun `a laptop that said nothing about tabs is nothing to offer`() {
        assertNull(parseOpenTabs("""{"protocol": $SYNC_PROTOCOL, "session": null, "tabs": null}"""))
        assertNull(parseOpenTabs("""{"protocol": $SYNC_PROTOCOL, "session": null}"""))
        assertNull(parseOpenTabs("not json"))
        assertNull(parseOpenTabs(""))
    }

    @Test
    fun `an empty list is an answer rather than no answer`() {
        // "The browser is here and has nothing open" has to be able to clear
        // what the phone was offering, so it must not read as null.
        val tabs = parseOpenTabs(payload())
        assertNotNull(tabs)
        assertEquals(0, tabs!!.size)
    }

    @Test
    fun `a list with no time on it is not trusted`() {
        // Without a stamp there is no way to tell a browser that is open
        // from one that was shut last week.
        assertNull(parseOpenTabs("""{"protocol": $SYNC_PROTOCOL, "tabs": {"tabs": []}}"""))
    }

    // -- how long it is offered for ------------------------------------

    @Test
    fun `a fresh list is offered`() {
        val tabs = parseOpenTabs(payload("Claude" to "https://claude.ai"))
        assertEquals(1, tabsToOffer(tabs, now).size)
        assertEquals(1, tabsToOffer(tabs, now + TABS_STALE_MS).size)
    }

    @Test
    fun `a shut laptop stops being offered`() {
        // The rule that matters. Offering to reopen what a closed browser
        // had is offering a guess as a fact.
        val tabs = parseOpenTabs(payload("Claude" to "https://claude.ai"))
        assertEquals(0, tabsToOffer(tabs, now + TABS_STALE_MS + 1).size)
        assertEquals(0, tabsToOffer(tabs, now + 60 * 60_000).size)
    }

    @Test
    fun `a list from the future is not offered`() {
        val tabs = parseOpenTabs(payload("Claude" to "https://claude.ai", seen = now + 60_000))
        assertFalse(tabs!!.fresh(now))
        assertEquals(0, tabsToOffer(tabs, now).size)
    }

    @Test
    fun `nothing known is nothing offered`() {
        assertEquals(0, tabsToOffer(null, now).size)
    }

    @Test
    fun `the body the daemon really sends parses here`() {
        // Captured from a running SessionServer over a real socket rather
        // than typed by hand, with five tabs published and two refused by
        // the daemon before it ever reached the wire. The middle dot in the
        // title is there on purpose: it arrives as an escape and has to come
        // out as the character.
        val real = """
            {"protocol": $SYNC_PROTOCOL, "session": null, "phase": null,
             "tabs": {"tabs": [
               {"title": "Claude", "url": "https://claude.ai/new"},
               {"title": "Interview questions \u00b7 Glassdoor", "url": "https://glassdoor.com/q"}],
              "seen_wall_ms": 1796200000000}}
        """.trimIndent()
        val tabs = parseOpenTabs(real)!!
        assertEquals(2, tabs.size)
        assertEquals("Claude", tabs.tabs[0].title)
        assertEquals("Interview questions \u00b7 Glassdoor", tabs.tabs[1].title)
        assertEquals("glassdoor.com", tabs.tabs[1].url.removePrefix("https://").substringBefore("/"))
        // And the session really is absent, which is the case that used to
        // throw the whole payload away.
        assertNull(parseSessionPayload(real))
    }

    // -- following the laptop -------------------------------------------

    private fun withActive(active: String, seen: Long = now) = OpenTabs(
        tabs = listOf(OpenTab("Claude", "https://claude.ai")),
        seenWallMs = seen,
        active = active,
    )

    @Test
    fun `the active tab is carried and gated like the rest`() {
        val body = """
            {"protocol": $SYNC_PROTOCOL, "session": null,
             "tabs": {"tabs": [], "seen_wall_ms": $now, "active": "https://claude.ai/x"}}
        """.trimIndent()
        assertEquals("https://claude.ai/x", parseOpenTabs(body)!!.active)

        val bad = """
            {"protocol": $SYNC_PROTOCOL, "session": null,
             "tabs": {"tabs": [], "seen_wall_ms": $now, "active": "file:///etc/passwd"}}
        """.trimIndent()
        assertEquals("", parseOpenTabs(bad)!!.active)
    }

    @Test
    fun `with everything true it opens the page the laptop is on`() {
        assertEquals(
            "https://claude.ai/x",
            urlToOpen(withActive("https://claude.ai/x"), "", true, true, true, now),
        )
    }

    @Test
    fun `off by default means nothing opens`() {
        // The single most important of these. This feature takes over the
        // screen, and it does nothing at all until it is switched on.
        assertNull(urlToOpen(withActive("https://claude.ai/x"), "", false, true, true, now))
    }

    @Test
    fun `nothing opens while the screen is off`() {
        // A browser launched into a dark screen is a page nobody sees and a
        // radio nobody asked for.
        assertNull(urlToOpen(withActive("https://claude.ai/x"), "", true, false, true, now))
    }

    @Test
    fun `the same page is not opened twice`() {
        // Without this, every poll relaunches the browser on top of whatever
        // you were doing, twelve times a minute.
        val tabs = withActive("https://claude.ai/x")
        assertNull(urlToOpen(tabs, "https://claude.ai/x", true, true, true, now))
    }

    @Test
    fun `switching tabs on the laptop opens the new one`() {
        val tabs = withActive("https://leetcode.com/problemset/")
        assertEquals(
            "https://leetcode.com/problemset/",
            urlToOpen(tabs, "https://claude.ai/x", true, true, true, now),
        )
    }

    @Test
    fun `a laptop that has gone quiet stops moving the phone`() {
        // Two minutes without a word and what it last said is not where it
        // is now. Opening it would be acting on a guess.
        val tabs = withActive("https://claude.ai/x")
        assertNull(urlToOpen(tabs, "", true, true, true, now + TABS_STALE_MS + 1))
    }

    @Test
    fun `nothing opens outside a focus block`() {
        // This is a focus tool before it is a mirror. Outside a block
        // nobody asked the laptop to drag the phone anywhere, and during a
        // break the phone should be yours.
        val tabs = withActive("https://claude.ai/x")
        assertNull(urlToOpen(tabs, "", true, true, false, now))
    }

    @Test
    fun `a focus block is running only when one actually is`() {
        val start = SessionStart(wallMs = now, realtimeMs = 0L)
        val session = LocalSession(start, FocusSettings())
        // Five minutes in: the first focus block.
        assertTrue(inFocusBlock(session, 5 * MINUTE_MS))
        // Twenty seven minutes in: the first short break.
        assertFalse(inFocusBlock(session, 27 * MINUTE_MS))
        // Past the end of the plan.
        val over = FocusSettings().buildPlan().totalMs + MINUTE_MS
        assertFalse(inFocusBlock(session, over))
        // No session at all.
        assertFalse(inFocusBlock(null, 0L))
    }

    @Test
    fun `no active tab is nothing to open`() {
        assertNull(urlToOpen(withActive(""), "", true, true, true, now))
        assertNull(urlToOpen(null, "", true, true, true, now))
    }

    @Test
    fun `the active url survives the stored round trip`() {
        val tabs = withActive("https://claude.ai/x")
        assertEquals("https://claude.ai/x", parseOpenTabs(openTabsToJson(tabs))!!.active)
    }

    // -- which app opens it ---------------------------------------------

    @Test
    fun `chrome is preferred when it is there`() {
        // Android hands https://claude.ai to the Claude app, because it is
        // a verified app link. Right for a link you tapped, wrong for "put
        // the laptop's page on my phone", where the page is a page.
        assertEquals("com.android.chrome", browserPackage { it == "com.android.chrome" })
    }

    @Test
    fun `a chrome channel is used when the stable one is absent`() {
        assertEquals("com.chrome.beta", browserPackage { it == "com.chrome.beta" })
    }

    @Test
    fun `the first preference wins when several are present`() {
        assertEquals("com.android.chrome", browserPackage { true })
    }

    @Test
    fun `with no browser it lets android choose rather than opening nothing`() {
        // Refusing to open because Chrome is missing would be choosing
        // nothing over something.
        assertNull(browserPackage { false })
    }

    // -- the stored copy ------------------------------------------------

    @Test
    fun `the stored list survives a round trip`() {
        val tabs = parseOpenTabs(
            payload("Claude" to "https://claude.ai", "" to "https://b.test/x"),
        )!!
        val again = parseOpenTabs(openTabsToJson(tabs))!!
        assertEquals(tabs, again)
    }

    @Test
    fun `an empty stored list round trips as empty rather than as nothing`() {
        val again = parseOpenTabs(openTabsToJson(OpenTabs(emptyList(), now)))
        assertNotNull(again)
        assertEquals(0, again!!.size)
        assertEquals(now, again.seenWallMs)
    }

    // -- the reply carries them ----------------------------------------

    @Test
    fun `the api result carries the tabs beside the session`() {
        val body = payload("Claude" to "https://claude.ai")
        val result = readSessionResponse(200, body)
        assertTrue(result is ApiResult.Ok)
        assertNull((result as ApiResult.Ok).session)
        assertEquals(1, result.tabs?.size)
    }

    @Test
    fun `a reply with no tabs in it is not a failure`() {
        // An older daemon, which knows nothing about tabs. Everything else
        // it says still works.
        val body = """{"protocol": $SYNC_PROTOCOL, "session": null}"""
        val result = readSessionResponse(200, body)
        assertTrue(result is ApiResult.Ok)
        assertNull((result as ApiResult.Ok).tabs)
    }
}
