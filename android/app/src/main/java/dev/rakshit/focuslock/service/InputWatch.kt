package dev.rakshit.focuslock.service

import android.content.Context
import android.os.PowerManager
import android.os.SystemClock

/**
 * When this phone was last touched, which is the one thing the tracker cannot
 * work out for itself.
 *
 * The laptop asks GNOME how long since the last key or mouse movement. Android
 * has no such question: no app may watch input it did not receive, which is
 * the right decision and is what makes a global key logger impossible for a
 * program like this one. So this is assembled from the three things the phone
 * will tell an app that has been given permission to know them:
 *
 *   taps and scrolls anywhere      from the accessibility service you granted
 *   taps inside this app           from the activity itself
 *   whether the screen is on       from the power manager
 *
 * None of those carry what is on the screen. What arrives here is a moment in
 * time and nothing else, and what is kept is the latest one.
 *
 * In memory on purpose, and lost if the process is killed. A restarted process
 * has no idea when you last touched the phone, and saying so is the honest
 * answer: that reads as no reading at all, which the arithmetic already treats
 * as a stretch it did not see rather than a stretch you were away for.
 *
 * The clock is [SystemClock.elapsedRealtime], monotonic and counting through
 * sleep, because every use of it here is a span. Winding the wall clock cannot
 * make the phone look busier than it was.
 */
object InputWatch {

    /** Zero means nothing has been seen since this process started. */
    @Volatile
    private var lastInputMs: Long = 0L

    /**
     * Records an input, unless the screen is off.
     *
     * The screen is the guard rather than a filter on event types. A phone in
     * a pocket still produces window changes, a notification arriving is one,
     * and crediting those as work would quietly make every figure flattering.
     * Nothing you do with the screen off is you being at the desk.
     */
    fun noticed(context: Context, nowRealtimeMs: Long = SystemClock.elapsedRealtime()) =
        record(nowRealtimeMs, screenOn = isScreenOn(context))

    /**
     * The whole of the rule, with the phone taken out of it so it can be
     * tested: an input counts when the screen is on, and only the latest one
     * is kept.
     */
    internal fun record(nowRealtimeMs: Long, screenOn: Boolean) {
        if (!screenOn) return
        if (nowRealtimeMs > lastInputMs) lastInputMs = nowRealtimeMs
    }

    /**
     * How long since the last input, or null when there has been none.
     *
     * Null is not zero and not infinity. It means this process has no reading
     * to give, which happens for the first few seconds after a restart, and
     * the tracker drops those spans rather than guessing at them.
     */
    fun idleMs(nowRealtimeMs: Long = SystemClock.elapsedRealtime()): Long? {
        val last = lastInputMs
        if (last <= 0L) return null
        return maxOf(0L, nowRealtimeMs - last)
    }

    private fun isScreenOn(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java)?.isInteractive ?: true

    /** For tests, and for nothing else. */
    fun forget() {
        lastInputMs = 0L
    }
}
