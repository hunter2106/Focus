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
        return """{"protocol": 1, "session": null, "tabs": {"tabs": [$tabs], "seen_wall_ms": $seen}}"""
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
            {"protocol": 1,
             "session": {"settings": {"focus_minutes": 25}, "start_wall_ms": $now},
             "tabs": {"tabs": [{"title": "Claude", "url": "https://claude.ai"}],
                      "seen_wall_ms": $now}}
        """.trimIndent()
        assertNotNull(parseSessionPayload(body))
        assertEquals(1, parseOpenTabs(body)!!.size)
    }

    @Test
    fun `a laptop that said nothing about tabs is nothing to offer`() {
        assertNull(parseOpenTabs("""{"protocol": 1, "session": null, "tabs": null}"""))
        assertNull(parseOpenTabs("""{"protocol": 1, "session": null}"""))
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
        assertNull(parseOpenTabs("""{"protocol": 1, "tabs": {"tabs": []}}"""))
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
            {"protocol": 1, "session": null, "phase": null,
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
        val body = """{"protocol": 1, "session": null}"""
        val result = readSessionResponse(200, body)
        assertTrue(result is ApiResult.Ok)
        assertNull((result as ApiResult.Ok).tabs)
    }
}
