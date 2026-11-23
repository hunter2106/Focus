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
import dev.rakshit.focuslock.core.PhaseKind
import dev.rakshit.focuslock.core.PhaseSnapshot
import dev.rakshit.focuslock.core.SessionStart
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.data.FocusStore
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Owns the running session. It never ticks once per second: the phase is a
 * function of the start time, so the only thing that has to happen on a
 * schedule is waking up at the next phase boundary. One exact alarm per phase,
 * and a notification the system counts down on its own, which matters on a
 * Motorola where background loops get killed.
 */
class FocusService : Service() {

    companion object {
        private const val CHANNEL_SESSION = "focus_session"
        private const val CHANNEL_EVENTS = "focus_events"
        private const val ID_SESSION = 1
        private const val ID_COMPLETE = 2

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

    private suspend fun beginSession() {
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
        val elapsed = elapsedMs(
            start = session.start,
            nowWallMs = System.currentTimeMillis(),
            nowRealtimeMs = SystemClock.elapsedRealtime(),
        )
        val snapshot = plan.snapshotAt(elapsed)

        if (snapshot == null) {
            endSession(completed = true)
            return
        }

        notificationManager().notify(ID_SESSION, sessionNotification(snapshot))
        scheduleBoundaryAlarm(snapshot.remainingMs)
    }

    private suspend fun endSession(completed: Boolean) {
        store.clearSession()
        cancelBoundaryAlarm()
        if (completed) {
            notificationManager().notify(ID_COMPLETE, completionNotification())
        }
        stopEverything()
    }

    private fun stopEverything() {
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
                getString(R.string.notification_phase_of, snapshot.humanIndex, snapshot.totalPhases),
            )
            // The system counts this down by itself, so the service does not
            // have to wake up every second to redraw a timer.
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setWhen(System.currentTimeMillis() + snapshot.remainingMs)
            .setShowWhen(true)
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
