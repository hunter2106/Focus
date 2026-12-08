package dev.rakshit.focuslock.service

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.ActivityLedger
import dev.rakshit.focuslock.core.LocalSession
import dev.rakshit.focuslock.core.PhaseKind
import dev.rakshit.focuslock.core.PhaseSnapshot
import dev.rakshit.focuslock.core.SessionStart
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.choiceState
import dev.rakshit.focuslock.core.chosenTask
import dev.rakshit.focuslock.core.dayStartWallMs
import dev.rakshit.focuslock.core.Effort
import dev.rakshit.focuslock.core.formatSpan
import dev.rakshit.focuslock.core.mayStart
import dev.rakshit.focuslock.data.FocusStore
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.endOnPc
import dev.rakshit.focuslock.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Owns the running session, and measures how much of it you were here for.
 *
 * The session itself needs no ticking: the phase is a function of the start
 * time, so the only thing that has to happen on a schedule is waking up at the
 * next phase boundary. One exact alarm per phase, and a notification the system
 * counts down on its own, which matters on a Motorola where background loops
 * get killed.
 *
 * The tracking does need a tick, and that is a real cost rather than an
 * oversight. "You stopped touching the phone ten seconds ago" cannot be
 * computed from a start time; it has to be looked at while nothing is
 * happening, because the absence of input is the whole measurement. So a
 * sampling loop runs for the length of a session and only for its length, at
 * [SAMPLE_MS] rather than the laptop's one second, since the laptop was already
 * ticking for its clock and this is a phone. The arithmetic is unchanged by the
 * interval: the credit comes from the clock, not from how many samples there
 * were, and a wider interval only locates the moment you stopped less
 * precisely, by at most one interval.
 */
class FocusService : Service() {

    companion object {
        private const val CHANNEL_SESSION = "focus_session"
        private const val CHANNEL_EVENTS = "focus_events"
        private const val ID_SESSION = 1
        private const val ID_COMPLETE = 2
        private const val ID_NOT_ENDED = 3

        /**
         * How often to look at whether the phone is being touched.
         *
         * Five seconds, against the laptop's one. The laptop redraws a clock
         * every second anyway, so sampling there is free; here every wakeup is
         * a wakeup that would not otherwise happen. The cost of the wider
         * interval is stated in ActivityTest: someone who stops the instant
         * after a reading is credited the rest of that interval and no more.
         */
        private const val SAMPLE_MS = 5_000L

        /**
         * How often the measured hours are written down.
         *
         * Every sample would write the whole preferences file twelve times a
         * minute for hours. Every two minutes would lose two minutes of
         * tracking whenever Android kills the process. Ten seconds is the
         * laptop's five, doubled, for a store that costs more to write.
         */
        private const val FLUSH_MS = 10_000L

        const val ACTION_START = "dev.rakshit.focuslock.action.START"
        const val ACTION_END = "dev.rakshit.focuslock.action.END"
        const val ACTION_REFRESH = "dev.rakshit.focuslock.action.REFRESH"

        fun startSession(context: Context) = send(context, ACTION_START)

        fun endSession(context: Context) = send(context, ACTION_END)

        fun refresh(context: Context) = send(context, ACTION_REFRESH)

        private fun send(context: Context, action: String) {
            val intent = Intent(context, FocusService::class.java).setAction(action)
            context.startForegroundService(intent)
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var store: FocusStore

    /**
     * The sampling loop, while a session is running. One at a time: a second
     * one would hand the same spans to the ledger twice.
     */
    private var tracking: Job? = null

    override fun onCreate() {
        super.onCreate()
        store = Graph.store(this)
        createChannels()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Foreground first, before any suspending work. A foreground service
        // that reaches for storage before calling startForeground gets killed.
        startForeground(ID_SESSION, waitingNotification())

        when (intent?.action) {
            ACTION_START -> scope.launch { beginSession() }
            ACTION_END -> scope.launch { endSession(completed = false) }
            else -> scope.launch { refreshState() }
        }
        return START_STICKY
    }

    /**
     * Starts a session, unless no task has been chosen.
     *
     * The button on the Timer tab is already greyed out with the reason beside
     * it, so this is the backstop rather than the message: a start can also
     * arrive from a notification action or an intent, and the rule is about
     * the session rather than about the button. The same guard is in
     * focusctl start on the laptop, for the same reason.
     *
     * A session with no task attached counts hours against nothing, so the
     * bars that are supposed to tell you whether the day went where you meant
     * it to stay empty and the app quietly becomes a clock. Choosing None is
     * still allowed, and is a different act from not choosing.
     */
    private suspend fun beginSession() {
        val day = store.dayNow()
        val choice = choiceState(
            day = day,
            chosen = store.chosenNow(),
            dayStartWallMs = dayStartWallMs(System.currentTimeMillis()),
        )
        if (!mayStart(day, choice)) {
            stopEverything()
            return
        }
        store.startSession(
            SessionStart(
                wallMs = System.currentTimeMillis(),
                realtimeMs = SystemClock.elapsedRealtime(),
            ),
        )
        refreshState()
    }

    /**
     * Reads the one stored fact, derives everything else, and leaves the
     * notification and the next alarm agreeing with it. Safe to call at any
     * time, from an alarm, from boot, or from the UI.
     */
    private suspend fun refreshState() {
        val session = store.activeSessionNow()
        if (session == null) {
            stopEverything()
            return
        }

        val plan = session.settings.buildPlan()
        // The effort banked, read from what the laptop last said. Nothing in
        // this process measures it, and nothing in it may guess: a session
        // this phone cannot hear about stands still rather than running on,
        // which keeps a block blocked instead of ending it early.
        val snapshot = plan.snapshotAt(store.effectiveNow())

        if (snapshot == null) {
            endSession(completed = true)
            return
        }

        notificationManager().notify(ID_SESSION, sessionNotification(snapshot))
        scheduleBoundaryAlarm(snapshot.remainingMs)
        startTracking()
    }

    /**
     * Measures how much of the session you were here for, until it ends.
     *
     * Started from refreshState rather than from beginSession, so a session
     * adopted from the laptop, or one found again after Android killed this
     * process, is measured too. Idempotent: a loop already running is left
     * alone, because two would credit every span twice.
     */
    private fun startTracking() {
        if (tracking?.isActive == true) return
        tracking = scope.launch {
            val ledger = ActivityLedger(store.activityRecordsNow())
            var lastFlushMs = 0L
            try {
                while (isActive) {
                    val session = store.activeSessionNow()
                    val nowWallMs = System.currentTimeMillis()
                    val nowRealtimeMs = SystemClock.elapsedRealtime()
                    val task = creditedTo(nowWallMs)
                    // Read once per sample and used for both the phase and
                    // the badge's denominator, so the two cannot disagree
                    // about where in the session this span landed.
                    val effort = store.effortNow()?.pair ?: Effort()
                    ledger.sample(
                        session = session?.let { LocalSession(it.start, it.settings) },
                        nowWallMs = nowWallMs,
                        nowRealtimeMs = nowRealtimeMs,
                        // Null when this process has never seen a touch, which
                        // is a third answer distinct from zero and from a long
                        // time: the span is dropped rather than guessed at.
                        idleMs = InputWatch.idleMs(nowRealtimeMs),
                        effort = effort,
                        sessionTask = task,
                        creditedTo = task,
                    )
                    val over = session == null || session.settings.buildPlan()
                        .snapshotAt(effort.effectiveMs) == null
                    if (over) break
                    if (ledger.dirty && nowRealtimeMs - lastFlushMs >= FLUSH_MS) {
                        store.saveActivityRecords(ledger.records)
                        ledger.saved()
                        lastFlushMs = nowRealtimeMs
                    }
                    delay(SAMPLE_MS)
                }
            } finally {
                // Every way out of that loop ends here: the plan finishing,
                // the session being ended from the laptop, the service being
                // stopped. NonCancellable because the usual way out is a
                // cancellation, and a suspending save in a cancelled coroutine
                // does nothing at all. Without it this was a comment claiming
                // the hours were written down while they were dropped.
                if (ledger.dirty) {
                    withContext(NonCancellable) { store.saveActivityRecords(ledger.records) }
                }
            }
        }
    }

    /**
     * Which of the day's tasks this moment counts towards, or nothing.
     *
     * Your own choice, and only that. The laptop also lets a published browser
     * tab override it, because it can see which page is in front of you; this
     * phone cannot see inside other apps and is not going to ask to. A session
     * with no choice counts the time as worked and claims it for no task,
     * which reads as "you were here, on something" rather than as a guess.
     */
    private suspend fun creditedTo(nowWallMs: Long): String {
        val day = store.dayNow()
        if (day.tasks.isEmpty()) return ""
        return chosenTask(
            day = day,
            chosen = store.chosenNow(),
            dayStartWallMs = dayStartWallMs(nowWallMs),
        )?.name.orEmpty()
    }

    /**
     * Ends the session here, and on the PC when you asked for it to end.
     *
     * The two cases are genuinely different. A plan that has run out ends
     * itself on both devices without anyone being told, because both are
     * running the same plan from the same start time and both reach the end
     * of it. Tapping End is a decision, and a decision made on one device
     * has to travel, or it is not a decision about the session at all: the
     * phone used to end its own copy, the PC would carry on, and ten seconds
     * later the phone adopted the still running session straight back.
     *
     * The shared marker goes either way. It records that these two devices
     * were in one session, and once that session is over it is a fact about
     * nothing.
     */
    private suspend fun endSession(completed: Boolean) {
        store.clearSession()
        store.forgetSharedSession()
        // The PC's blocklist goes with the session that brought it. Keeping
        // it would have a session started here tomorrow, with the laptop
        // shut, enforcing whatever the laptop held last week.
        store.forgetRemoteFreeze()
        cancelBoundaryAlarm()
        if (completed) {
            notificationManager().notify(ID_COMPLETE, completionNotification())
        } else {
            val pairing = store.pairingNow()
            // Only when there is a PC to tell. An unpaired phone ending its
            // own session is not half of anything.
            if (pairing.isPaired && !endOnPc(pairing)) {
                // Said out loud rather than swallowed. The session is still
                // running on the PC, so the next poll will adopt it back,
                // and a button that silently undoes itself is the thing
                // this whole change exists to stop.
                notificationManager().notify(ID_NOT_ENDED, notEndedNotification())
            }
        }
        stopEverything()
    }

    private fun stopEverything() {
        // Cancelled rather than left to notice: the loop writes out whatever
        // it has on its way down, and a loop still running after stopSelf
        // would be measuring a session that no longer exists.
        tracking?.cancel()
        tracking = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun notificationManager() = getSystemService(NotificationManager::class.java)

    private fun createChannels() {
        val manager = notificationManager()
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_SESSION,
                getString(R.string.channel_session),
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = getString(R.string.channel_session_description)
                setShowBadge(false)
            },
        )
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_EVENTS,
                getString(R.string.channel_events),
                NotificationManager.IMPORTANCE_DEFAULT,
            ).apply {
                description = getString(R.string.channel_events_description)
            },
        )
    }

    private fun openAppIntent(): PendingIntent = PendingIntent.getActivity(
        this,
        0,
        Intent(this, MainActivity::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    private fun waitingNotification(): Notification =
        NotificationCompat.Builder(this, CHANNEL_SESSION)
            .setSmallIcon(R.drawable.ic_stat_focus)
            .setContentTitle(getString(R.string.notification_starting))
            .setOngoing(true)
            .setContentIntent(openAppIntent())
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()

    private fun sessionNotification(snapshot: PhaseSnapshot): Notification {
        val title = when (snapshot.kind) {
            PhaseKind.FOCUS -> getString(R.string.phase_focus)
            PhaseKind.SHORT_BREAK -> getString(R.string.phase_short_break)
            PhaseKind.LONG_BREAK -> getString(R.string.phase_long_break)
        }

        val builder = NotificationCompat.Builder(this, CHANNEL_SESSION)
            .setSmallIcon(R.drawable.ic_stat_focus)
            .setContentTitle(title)
            .setContentText(
                getString(
                    if (snapshot.kind.isFocus) R.string.notification_work_left
                    else R.string.notification_break_left,
                    snapshot.humanIndex,
                    snapshot.totalPhases,
                    formatSpan(snapshot.remainingMs),
                ),
            )
            // No chronometer. It counted down to a moment, and a focus block
            // no longer has one: it ends when the work is done, which may be
            // in twenty-five minutes or never. The countdown would reach zero
            // while the block was still running and then count upwards into
            // the negative, which is a notification lying on your lock screen
            // about the one number the app exists to be trusted on.
            //
            // A break still ends at a time, and the line says how long is
            // left in it, refreshed at the boundary alarm like everything
            // else here. Minute precision, because the service does not wake
            // once a second to redraw a notification nobody is watching.
            .setShowWhen(false)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setContentIntent(openAppIntent())
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)

        // During a break, ending the session from the shade is harmless. During
        // focus it is exactly the impulse the app exists to resist, so the
        // shortcut is left out and ending has to be done in the app.
        if (snapshot.kind.isBreak) {
            val endIntent = PendingIntent.getService(
                this,
                1,
                Intent(this, FocusService::class.java).setAction(ACTION_END),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            builder.addAction(0, getString(R.string.action_end_session), endIntent)
        }

        return builder.build()
    }

    private fun completionNotification(): Notification =
        NotificationCompat.Builder(this, CHANNEL_EVENTS)
            .setSmallIcon(R.drawable.ic_stat_focus)
            .setContentTitle(getString(R.string.notification_complete_title))
            .setContentText(getString(R.string.notification_complete_text))
            .setAutoCancel(true)
            .setContentIntent(openAppIntent())
            .build()

    private fun notEndedNotification(): Notification =
        NotificationCompat.Builder(this, CHANNEL_EVENTS)
            .setSmallIcon(R.drawable.ic_stat_focus)
            .setContentTitle(getString(R.string.notification_not_ended_title))
            .setContentText(getString(R.string.notification_not_ended_text))
            .setStyle(
                NotificationCompat.BigTextStyle()
                    .bigText(getString(R.string.notification_not_ended_text)),
            )
            .setAutoCancel(true)
            .setContentIntent(openAppIntent())
            .build()

    private fun boundaryAlarmIntent(): PendingIntent = PendingIntent.getBroadcast(
        this,
        0,
        Intent(this, PhaseAlarmReceiver::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    private fun scheduleBoundaryAlarm(remainingMs: Long) {
        val manager = getSystemService(AlarmManager::class.java)
        val triggerAt = SystemClock.elapsedRealtime() + remainingMs.coerceAtLeast(1_000L)
        val pending = boundaryAlarmIntent()
        // Elapsed realtime, to match how session time is measured, so a clock
        // change cannot move a phase boundary.
        val exact = runCatching {
            manager.setExactAndAllowWhileIdle(
                AlarmManager.ELAPSED_REALTIME_WAKEUP,
                triggerAt,
                pending,
            )
        }
        if (exact.isFailure) {
            // Exact alarms can be refused. An inexact alarm is late, not wrong,
            // and the next refresh recomputes from the start time anyway.
            manager.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending)
        }
    }

    private fun cancelBoundaryAlarm() {
        getSystemService(AlarmManager::class.java).cancel(boundaryAlarmIntent())
    }
}
