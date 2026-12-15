package dev.rakshit.focuslock.service

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.content.pm.PackageManager
import android.os.PowerManager
import android.provider.Browser
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import androidx.core.net.toUri
import dev.rakshit.focuslock.core.ApiResult
import dev.rakshit.focuslock.core.FocusPlan
import dev.rakshit.focuslock.core.browserPackage
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.core.LocalSession
import dev.rakshit.focuslock.core.inFocusBlock
import dev.rakshit.focuslock.core.raceToReach
import dev.rakshit.focuslock.core.shouldBlock
import dev.rakshit.focuslock.core.urlToOpen
import dev.rakshit.focuslock.data.ActiveSession
import dev.rakshit.focuslock.data.FocusApi
import dev.rakshit.focuslock.data.adoptRelay
import dev.rakshit.focuslock.data.FocusStore
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.endpoints
import dev.rakshit.focuslock.data.neverBlockPackages
import dev.rakshit.focuslock.ui.BlockActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/**
 * Watches which app comes to the foreground and bounces the blocked ones while
 * a focus phase is running, and notices that the phone is being used.
 *
 * It never reads window content, so it cannot see what is on screen. What
 * arrives is the package name of a window that changed, or the bare fact that
 * something was tapped or scrolled. The blocking uses the first; the tracking
 * uses only the fact that an event happened at all, and throws everything else
 * about it away.
 *
 * Only window changes drive the blocking, exactly as before. A tap inside an
 * app that is already open cannot make the block screen appear, so adding the
 * other two event types changed nothing about what gets held.
 *
 * There is no polling loop here. The session and the plan are cached, and the
 * phase is computed from them at the moment an event arrives, which is the
 * only moment the answer matters.
 */
class BlockerAccessibilityService : AccessibilityService() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @Volatile
    private var session: ActiveSession? = null

    @Volatile
    private var plan: FocusPlan? = null

    /**
     * The effort banked in the running session, as last reported.
     *
     * Cached rather than read on each event, because this runs on every
     * window change on the phone and a storage read there would be a read
     * per app switch. Collected like the session beside it.
     *
     * This service no longer derives anything from a clock. It reads a
     * number, which is the whole point: it needs no network, no idea what
     * time it is and no reasoning about suspend. It can only be behind,
     * never ahead, so at a boundary it over-blocks for a moment rather than
     * letting an app through early.
     */
    @Volatile
    private var effectiveMs: Long = 0L

    /**
     * When the clock this service is reading was last moved.
     *
     * Kept so this service can notice that nothing is moving it. The clock is
     * advanced by the foreground service, and Android kills foreground
     * services: if that happens mid session the figure here freezes, and a
     * frozen figure inside a focus phase means the phone blocks for ever with
     * no amount of work able to end it. So a stamp that has gone stale is
     * taken as a sign to wake the thing that keeps it.
     */
    @Volatile
    private var clockStampMs: Long = 0L

    /** When this service last asked for the clock to be kept, so it does not ask on every event. */
    @Volatile
    private var lastNudgeMs: Long = 0L

    @Volatile
    private var blocked: Set<String> = emptySet()

    @Volatile
    private var neverBlock: Set<String> = emptySet()

    private var lastBlockedPackage: String? = null
    private var lastBlockAtMs = 0L

    /**
     * Following the laptop's active tab, while that is switched on.
     *
     * It lives here because this is the only part of the app that is awake
     * when the app is not: the timer's service runs for the length of a
     * session and mirroring is wanted outside one too. It is also the
     * honest place for it, since mirroring is only useful on a phone that
     * has been set up for blocking anyway.
     *
     * The loop exists only while the setting is on. Off, there is no timer,
     * no socket and no wakeup.
     */
    private var mirroring: Job? = null

    /** The last url opened, so the same page is not relaunched every poll. */
    @Volatile
    private var lastOpened: String = ""

    override fun onServiceConnected() {
        super.onServiceConnected()

        // Computed once from the system, not from storage, so settings can
        // never widen it.
        neverBlock = neverBlockPackages(this)

        val store = Graph.store(this)
        scope.launch {
            store.blockedPackages.collectLatest { blocked = it }
        }
        scope.launch {
            store.activeSession.collectLatest { active ->
                session = active
                plan = active?.settings?.buildPlan()
            }
        }
        scope.launch {
            // Zero when there is nothing to read, which is the start of the
            // plan: a focus phase, so blocked. The unsafe default would be
            // elapsed time, and it is not available here by construction.
            store.effort.collectLatest {
                effectiveMs = it?.effectiveMs ?: 0L
                clockStampMs = it?.updatedWallMs ?: 0L
            }
        }
        scope.launch {
            store.mirroring.collectLatest { on ->
                mirroring?.cancel()
                mirroring = if (on) scope.launch { followTheLaptop(store) } else null
            }
        }
    }

    /**
     * Wakes the foreground service if nothing has moved the clock lately.
     *
     * The failure this exists for: Android kills the foreground service mid
     * session, so the clock stops being advanced, so a focus phase can never
     * be finished and every blocked app stays blocked until the password. It
     * is the one way the effort clock can make the phone worse than the old
     * build, and it is worth a cheap check on a path that already runs.
     *
     * Only inside a session, only when the stamp is genuinely old, and at
     * most once a minute, because this runs on every window change on the
     * phone and starting a service on each one would be its own problem.
     */
    private fun nudgeIfTheClockHasStopped() {
        val now = System.currentTimeMillis()
        if (clockStampMs > 0L && now - clockStampMs < CLOCK_STALE_MS) return
        if (now - lastNudgeMs < CLOCK_STALE_MS) return
        lastNudgeMs = now
        FocusService.refresh(this)
    }

    /**
     * Asks the laptop what it is looking at, and opens it here.
     *
     * Every five seconds, which is the cost of the word "live" in the
     * request: slower and switching tabs on the laptop would feel broken,
     * faster and this is a radio on a phone in your pocket.
     *
     * Nothing happens while the screen is off. There is no point opening a
     * browser into a dark screen, and it is what keeps this from running the
     * battery down while the phone is away.
     *
     * What to open is decided by urlToOpen in core, not here. A behaviour
     * that takes over the screen belongs somewhere a test can reach.
     */
    private suspend fun followTheLaptop(store: FocusStore) {
        while (currentCoroutineContext().isActive) {
            delay(MIRROR_EVERY_MS)
            val screenOn = getSystemService(PowerManager::class.java)?.isInteractive ?: false
            if (!screenOn) continue

            // Checked before the network call rather than after it. Outside
            // a focus block there is nothing to mirror, so there is nothing
            // worth waking the radio for either, and this is what keeps the
            // switch from costing battery all day.
            val here = store.activeSessionNow()
            val inFocus = inFocusBlock(
                session = here?.let { LocalSession(it.start, it.settings) },
                // Read rather than worked out. Nothing in this process
                // measures effort, and nothing in it is allowed to guess at
                // it: the figure comes from the laptop through the store, and
                // not knowing it reads as the start of the plan.
                effectiveMs = store.effectiveNow(),
            )
            if (!inFocus) continue

            val pairing = store.pairingNow()
            if (!pairing.isPaired) continue
            val reached = raceToReach(pairing.endpoints()) { endpoint ->
                FocusApi(endpoint.baseUrl, pairing.token).session()
            }
            adoptRelay(store, pairing, reached?.result)
            val tabs = (reached?.result as? ApiResult.Ok)?.tabs ?: continue
            store.rememberOpenTabs(tabs)

            val url = urlToOpen(
                tabs = tabs,
                lastOpened = lastOpened,
                mirroring = true,
                screenOn = true,
                inFocus = true,
                nowWallMs = System.currentTimeMillis(),
            ) ?: continue

            lastOpened = url
            // The background start Android allows only because
            // SYSTEM_ALERT_WINDOW is granted. Without it this is refused and
            // nothing happens, which is why the setup screen asks for it
            // beside the switch rather than somewhere else.
            runCatching {
                val intent = Intent(Intent.ACTION_VIEW, url.toUri())
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    // Reuse the tab this app opened last time instead of
                    // adding one. A browser handed EXTRA_APPLICATION_ID
                    // keeps one tab per app and navigates it; without this,
                    // following the laptop for an afternoon leaves a hundred
                    // tabs on the phone, which is its own kind of mess.
                    .putExtra(Browser.EXTRA_APPLICATION_ID, packageName)
                // A browser rather than whatever claims the link. Android
                // hands https://claude.ai to the Claude app, because it is a
                // verified app link and that is app links working as
                // designed: right for a link you tapped, wrong for "put the
                // laptop's page on my phone", where the page is a page.
                browserPackage { candidate ->
                    packageManager.resolveActivity(
                        Intent(intent).setPackage(candidate),
                        PackageManager.MATCH_DEFAULT_ONLY,
                    ) != null
                }?.let { intent.setPackage(it) }
                startActivity(intent)
            }
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null) return

        // Noticed first, and whether or not a session is running. The reading
        // is "when was this phone last touched", which is true of the phone
        // rather than of the session, and the tracker is the only thing that
        // decides whether a given moment counts for anything.
        //
        // Our own windows are left out. The block screen appears because this
        // app launched it, so counting that would be the app noticing itself;
        // a real tap on it arrives through the activity instead.
        val type = event.eventType
        val windowChange = type == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
        val fromThisApp = event.packageName?.toString() == applicationContext.packageName
        if (!(windowChange && fromThisApp)) InputWatch.noticed(this)

        // Blocking is driven by window changes only, as it always was.
        if (!windowChange) return

        val packageName = event.packageName?.toString() ?: return
        val activeSession = session ?: return
        val activePlan = plan ?: return

        nudgeIfTheClockHasStopped()

        val phase = activePlan.snapshotAt(effectiveMs)?.kind

        if (!shouldBlock(packageName, phase, blocked, neverBlock)) return

        // An app can fire several window events while opening. Relaunching the
        // block screen for each one makes it flicker and can trap the back
        // gesture, so the same package is only acted on once per interval.
        val now = SystemClock.elapsedRealtime()
        if (packageName == lastBlockedPackage && now - lastBlockAtMs < DEBOUNCE_MS) return
        lastBlockedPackage = packageName
        lastBlockAtMs = now

        startActivity(
            BlockActivity.intent(this, packageName).addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or
                    Intent.FLAG_ACTIVITY_CLEAR_TASK or
                    Intent.FLAG_ACTIVITY_NO_ANIMATION,
            ),
        )
    }

    override fun onInterrupt() = Unit

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private companion object {
        const val DEBOUNCE_MS = 800L

        /**
         * How old the clock's stamp has to be before this service assumes
         * nothing is keeping it.
         *
         * The foreground service moves it every five seconds while the
         * screen is on, so a minute is twelve missed samples: comfortably
         * past a slow phone and well short of letting a dead keeper go
         * unnoticed for long. It is also the interval between nudges, which
         * is why one constant does both jobs.
         */
        const val CLOCK_STALE_MS = 60_000L

        /**
         * How often to ask the laptop what it is looking at, while
         * mirroring is on and the screen is awake. Five seconds is the cost
         * of the word "live": slower feels broken, faster is a radio on a
         * phone in your pocket.
         */
        const val MIRROR_EVERY_MS = 5_000L
    }
}
