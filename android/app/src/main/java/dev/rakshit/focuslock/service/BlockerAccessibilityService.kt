package dev.rakshit.focuslock.service

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import dev.rakshit.focuslock.core.FocusPlan
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.core.shouldBlock
import dev.rakshit.focuslock.data.ActiveSession
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.neverBlockPackages
import dev.rakshit.focuslock.ui.BlockActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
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

    @Volatile
    private var blocked: Set<String> = emptySet()

    @Volatile
    private var neverBlock: Set<String> = emptySet()

    private var lastBlockedPackage: String? = null
    private var lastBlockAtMs = 0L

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

        val elapsed = elapsedMs(
            start = activeSession.start,
            nowWallMs = System.currentTimeMillis(),
            nowRealtimeMs = SystemClock.elapsedRealtime(),
        )
        val phase = activePlan.snapshotAt(elapsed)?.kind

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
    }
}
