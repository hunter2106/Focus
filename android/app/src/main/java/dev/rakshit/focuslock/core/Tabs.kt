package dev.rakshit.focuslock.core

import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/**
 * The tabs open on the laptop, as this phone understands them.
 *
 * Mirrors desktop/focus/core/tabs.py, and refuses the same things again. That
 * is three checks on one url, in the extension, in the daemon and here, which
 * is deliberate rather than careless: each one is the last line for a
 * different failure. The extension's stops a url leaving the browser, the
 * daemon's does not trust a sender, and this one does not trust what came off
 * a socket. A phone that will open whatever it is handed is a phone that can
 * be made to open anything.
 *
 * Read separately from the session, and that is the point. The payload parser
 * gives up when no session is running, which is exactly the moment these
 * matter most: you put the laptop down in the middle of an article and picked
 * the phone up. Tabs are a fact about the browser, not about the session.
 */

/** Matches MAX_TABS in desktop/focus/core/tabs.py. */
const val MAX_TABS = 40

/** Matches TITLE_LIMIT there. */
const val TAB_TITLE_LIMIT = 120

/** Matches URL_LIMIT there. */
const val TAB_URL_LIMIT = 2_000

/** Matches TABS_STALE_MS there. */
const val TABS_STALE_MS = 120_000L

private val ALLOWED_SCHEMES = listOf("http://", "https://")

/** One page: what it calls itself, and where it is. */
data class OpenTab(val title: String, val url: String) {
    /** The title if it has one, otherwise the url. Never empty. */
    val shown: String get() = title.ifEmpty { url }
}

/** What was open when the laptop last said, and when that was. */
data class OpenTabs(
    val tabs: List<OpenTab> = emptyList(),
    val seenWallMs: Long = 0L,

    /**
     * The url of the tab in front of you on the laptop, or empty.
     *
     * Separate from the list because the phone asks a different question of
     * it: the list answers "where was I", this answers "where am I", and it
     * is the second that mirroring follows.
     */
    val active: String = "",
) {
    val size: Int get() = tabs.size

    /**
     * Whether this is still worth offering.
     *
     * A list from the future reads as not fresh: that is a machine whose
     * clock moved, not a browser that is unusually up to date.
     */
    fun fresh(nowWallMs: Long, staleMs: Long = TABS_STALE_MS): Boolean =
        (nowWallMs - seenWallMs) in 0..staleMs
}

/**
 * One tab from whatever arrived, or null.
 *
 * The scheme is checked on the trimmed url and before the length cap, so a
 * url that would only be allowed after being cut short cannot get through.
 */
fun cleanTab(raw: JSONObject?): OpenTab? {
    if (raw == null) return null
    val url = raw.optString("url", "").trim()
    if (ALLOWED_SCHEMES.none { url.lowercase().startsWith(it) }) return null
    val title = raw.optString("title", "").split(Regex("\\s+")).filter { it.isNotEmpty() }
        .joinToString(" ")
    return OpenTab(title = title.take(TAB_TITLE_LIMIT), url = url.take(TAB_URL_LIMIT))
}

/** The tabs worth keeping, in order, without repeats, capped. */
fun cleanTabs(raw: JSONArray?): List<OpenTab> {
    if (raw == null) return emptyList()
    val found = mutableListOf<OpenTab>()
    val seen = mutableSetOf<String>()
    for (i in 0 until raw.length()) {
        val tab = cleanTab(raw.optJSONObject(i)) ?: continue
        if (!seen.add(tab.url)) continue
        found.add(tab)
        if (found.size >= MAX_TABS) break
    }
    return found
}

/**
 * The open tabs from a session payload, or null.
 *
 * Null covers both "this build cannot read it" and "the laptop said nothing
 * about tabs", which are the same thing to a caller: nothing to offer. An
 * empty list is different and is not null: the browser is there and has
 * nothing open worth carrying, and the phone should stop offering what it was
 * told last rather than keep it.
 */
fun parseOpenTabs(json: String): OpenTabs? {
    val root = try {
        JSONObject(json)
    } catch (error: JSONException) {
        return null
    }
    val tabs = root.optJSONObject("tabs") ?: return null
    val seen = tabs.optLong("seen_wall_ms", -1L)
    if (seen < 0L) return null
    // Through the same gate as the rest of the list. This is the one the
    // phone may be told to open by itself, so if anything it needs the check
    // more than the others do.
    val active = cleanTab(JSONObject().put("url", tabs.optString("active", "")))
    return OpenTabs(
        tabs = cleanTabs(tabs.optJSONArray("tabs")),
        seenWallMs = seen,
        active = active?.url.orEmpty(),
    )
}

/** The same shape again, for the one stored on this phone. */
fun openTabsToJson(tabs: OpenTabs): String {
    val rows = JSONArray()
    for (tab in tabs.tabs) {
        rows.put(JSONObject().put("title", tab.title).put("url", tab.url))
    }
    return JSONObject()
        .put(
            "tabs",
            JSONObject()
                .put("tabs", rows)
                .put("seen_wall_ms", tabs.seenWallMs)
                .put("active", tabs.active),
        )
        .toString()
}

/**
 * Which tabs to put in front of you, or an empty list.
 *
 * Stale means none rather than the last ones known. A browser closed an hour
 * ago has no open tabs, and offering to reopen what it had is offering a
 * guess as a fact.
 */
fun tabsToOffer(tabs: OpenTabs?, nowWallMs: Long): List<OpenTab> =
    if (tabs != null && tabs.fresh(nowWallMs)) tabs.tabs else emptyList()


// -- following the laptop ----------------------------------------------

/**
 * Which page to open on this phone, or null for none.
 *
 * The whole of mirroring, as one function over values, so that a behaviour
 * which takes over your phone is decided somewhere a test can reach rather
 * than inside a service.
 *
 * Every one of these is a reason not to open something, and each is here
 * because the alternative is a phone that misbehaves:
 *
 *   mirroring off      the default. This is opt in, and it stays opt in.
 *   screen off         opening a browser into a dark screen wakes nothing
 *                      useful and costs battery for a page nobody sees.
 *   not a focus block  no session, or a break. This is a focus tool before
 *                      it is a mirror: outside a block nobody asked the
 *                      laptop to drag the phone anywhere, and during a
 *                      break the phone should be yours.
 *   nothing active     the laptop has no page in front, or sent one this
 *                      build refused.
 *   stale              the laptop has not spoken for two minutes, so what
 *                      it last said is not where it is now.
 *   already there      the same url again is the same page. Without this,
 *                      every poll would relaunch the browser on top of
 *                      whatever you were doing, four times a minute.
 */
fun inFocusBlock(session: LocalSession?, nowWallMs: Long, nowRealtimeMs: Long): Boolean {
    if (session == null) return false
    val elapsed = elapsedMs(session.start, nowWallMs, nowRealtimeMs)
    return session.settings.buildPlan().snapshotAt(elapsed)?.kind == PhaseKind.FOCUS
}

fun urlToOpen(
    tabs: OpenTabs?,
    lastOpened: String,
    mirroring: Boolean,
    screenOn: Boolean,
    inFocus: Boolean,
    nowWallMs: Long,
): String? {
    if (!mirroring || !screenOn || !inFocus) return null
    if (tabs == null || !tabs.fresh(nowWallMs)) return null
    val active = tabs.active
    if (active.isEmpty() || active == lastOpened) return null
    return active
}

// -- which app opens it ------------------------------------------------

/**
 * Browsers to prefer, in order, when opening a mirrored page.
 *
 * Chrome first because that is where the laptop's tabs are, so the page
 * arrives signed in and with the same history behind it.
 */
val PREFERRED_BROWSERS = listOf(
    "com.android.chrome",
    "com.chrome.beta",
    "com.chrome.dev",
)

/**
 * Which package to hand a mirrored page to, or null to let Android choose.
 *
 * Without this, Android gives https://claude.ai to the Claude app, because
 * the url is a verified app link and that is app links working exactly as
 * designed. It is the right default for a link you tapped and the wrong one
 * here: mirroring is "put the laptop's page on my phone", and the laptop's
 * page is a page.
 *
 * Null rather than insisting, when no preferred browser is installed or
 * visible. Refusing to open anything because Chrome is missing would be
 * choosing nothing over something.
 */
fun browserPackage(isAvailable: (String) -> Boolean): String? =
    PREFERRED_BROWSERS.firstOrNull(isAvailable)
