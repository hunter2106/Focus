package dev.rakshit.focuslock.ui

import android.os.SystemClock
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import dev.rakshit.focuslock.core.ActivityRecord
import dev.rakshit.focuslock.core.LiveActivity
import dev.rakshit.focuslock.core.readOnlyLive
import dev.rakshit.focuslock.service.InputWatch
import dev.rakshit.focuslock.core.LocalSession
import dev.rakshit.focuslock.core.PhaseSnapshot
import dev.rakshit.focuslock.core.SegmentBoard
import dev.rakshit.focuslock.core.EffortClock
import dev.rakshit.focuslock.core.TimerFace
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.dayStartWallMs
import dev.rakshit.focuslock.core.effortToDraw
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.core.segmentsFor
import dev.rakshit.focuslock.core.timerFace
import dev.rakshit.focuslock.data.ActiveSession
import kotlinx.coroutines.delay

/**
 * The phase this session is in right now.
 *
 * A pure function of the plan and the effort banked into it, which is why
 * the effort has to be handed in: it is measured by whatever can see your
 * hands and kept by the laptop, and a screen cannot work it out from a
 * clock reading the way it used to.
 *
 * Zero is the honest answer when nothing has been reported, and it is the
 * safe one: the beginning of the plan, which is a focus phase, which is
 * blocked.
 */
fun ActiveSession.snapshotNow(effectiveMs: Long): PhaseSnapshot? =
    settings.buildPlan().snapshotAt(effectiveMs)

/**
 * One reading of the two moving things, four times a second.
 *
 * Everything the timer screen draws comes from this and is derived
 * synchronously, which is a change of shape rather than of detail. There
 * used to be three loops here, one per thing drawn, each taking its own clock
 * reading: the ring, the block strip and the finishing time could be computed
 * up to a second apart and disagree about the same instant. One tick cannot.
 *
 * The effort is [effortToDraw] rather than the figure the service last wrote,
 * because the service samples every five seconds and a countdown that moves
 * in five second steps reads as broken. The wall clock comes along because
 * the "earliest" in the face is a clock reading and moves whether or not the
 * effort does.
 *
 * Seeded synchronously, for the reason the old comment here gave and which
 * still holds: a holder that starts empty and fills in on the producer's
 * first run reads a freshly loaded session as a finished one for one frame,
 * and that one frame once closed the block screen over an app that was
 * already on top.
 */
data class DrawnNow(val effortMs: Long, val nowWallMs: Long)

@Composable
fun rememberDrawnNow(session: ActiveSession?, clock: EffortClock?): State<DrawnNow> {
    val drawn = remember(session, clock) { mutableStateOf(drawnNow(session, clock)) }
    LaunchedEffect(session, clock) {
        if (session == null) return@LaunchedEffect
        while (true) {
            delay(250)
            drawn.value = drawnNow(session, clock)
        }
    }
    return drawn
}

private fun drawnNow(session: ActiveSession?, clock: EffortClock?): DrawnNow {
    val nowWallMs = System.currentTimeMillis()
    if (session == null) return DrawnNow(effortMs = 0L, nowWallMs = nowWallMs)
    // A clock from another session says nothing about this one. The store
    // keeps only one, and a session that has just been adopted can be ahead
    // of the clock that arrives with it.
    val mine = clock?.takeIf { it.belongsTo(session.start.wallMs) }
    return DrawnNow(
        effortMs = effortToDraw(
            clock = mine,
            plan = session.settings.buildPlan(),
            nowWallMs = nowWallMs,
            nowRealtimeMs = SystemClock.elapsedRealtime(),
            idleMs = InputWatch.idleMs(),
        ),
        nowWallMs = nowWallMs,
    )
}

/**
 * The phase at the drawn instant, derived rather than ticked.
 *
 * A null snapshot always means the plan is over, and never means "not
 * computed yet", which is why this is a plain derivation of state that is
 * already correct on the first frame.
 */
@Composable
fun phaseSnapshotAt(session: ActiveSession?, drawn: DrawnNow): PhaseSnapshot? =
    remember(session, drawn.effortMs) { session?.snapshotNow(drawn.effortMs) }

/**
 * The phase at the figure both devices have agreed on.
 *
 * Separate from [phaseSnapshotAt] on purpose, and the separation is the
 * safety argument rather than tidiness. This one is what the block screen
 * asks, and it must never be handed a prediction: a screen that let an app
 * through because the drawing had run ahead would be the one failure this
 * project cannot have. A test walks the sources to keep the two apart.
 */
@Composable
fun phaseSnapshotBanked(session: ActiveSession?, clock: EffortClock?): PhaseSnapshot? {
    val banked = clock?.takeIf { session != null && it.belongsTo(session.start.wallMs) }
        ?.effectiveMs ?: 0L
    return remember(session, banked) { session?.snapshotNow(banked) }
}

/** The two facts core/ needs, without core/ having to know about storage. */
fun ActiveSession.asLocal(): LocalSession = LocalSession(start, settings)

/**
 * The plan as boxes at the drawn instant.
 *
 * A quarter of a second is where the tick rate came from and still belongs:
 * the box you are in is filling up, and one that moved once a second would
 * visibly step.
 */
@Composable
fun segmentsAt(session: ActiveSession?, drawn: DrawnNow): SegmentBoard =
    remember(session, drawn.effortMs) { session.segmentsNow(drawn.effortMs) }

/**
 * When the whole plan ends, at the drawn instant.
 *
 * Computed four times a second now rather than once, because it shares the
 * one tick. Three of those four produce a value equal to the last, which
 * Compose drops without redrawing anything: cheaper than the loop it
 * replaced, and it can no longer disagree with the ring about what time it
 * is.
 */
@Composable
fun timerFaceAt(session: ActiveSession?, drawn: DrawnNow): TimerFace =
    remember(session, drawn) { session.faceNow(drawn.effortMs, drawn.nowWallMs) }

/**
 * Local midnight before now, re-read every minute.
 *
 * It decides whether yesterday's choice still counts, so an app left open
 * overnight has to notice the boundary go past. Every minute is enough: the
 * worst case is being allowed to start a session on yesterday's choice for
 * under a minute after midnight.
 */
@Composable
fun rememberDayStart(): State<Long> {
    val start = remember { mutableStateOf(dayStartWallMs(System.currentTimeMillis())) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(60_000)
            start.value = dayStartWallMs(System.currentTimeMillis())
        }
    }
    return start
}

private fun ActiveSession?.segmentsNow(effectiveMs: Long): SegmentBoard = segmentsFor(
    session = this?.asLocal(),
    effectiveMs = effectiveMs,
)

private fun ActiveSession?.faceNow(effectiveMs: Long, nowWallMs: Long): TimerFace =
    timerFace(
        session = this?.asLocal(),
        effectiveMs = effectiveMs,
        nowWallMs = nowWallMs,
    )

/**
 * What the tracking says right now, re-read every second.
 *
 * Read only: the foreground service owns the measuring, and a second thing
 * adding up the same spans would be a second answer. This turns what it has
 * written down into the line on the screen, and adds the one fact that is not
 * in the store, whether the phone was touched in the last fifteen seconds.
 *
 * Every second rather than every five, because the service's sampling interval
 * is about what it costs to wake a sleeping phone and this is about a screen
 * you are already looking at. The dot would otherwise take up to five seconds
 * to notice your thumb.
 */
@Composable
fun rememberOwnActivity(
    session: ActiveSession?,
    records: List<ActivityRecord>,
    chosen: String,
): State<LiveActivity> {
    val live = remember(session, records, chosen) {
        mutableStateOf(liveNow(session, records, chosen))
    }
    LaunchedEffect(session, records, chosen) {
        while (true) {
            delay(1_000)
            live.value = liveNow(session, records, chosen)
        }
    }
    return live
}

private fun liveNow(
    session: ActiveSession?,
    records: List<ActivityRecord>,
    chosen: String,
): LiveActivity = readOnlyLive(
    records = records,
    session = session?.asLocal(),
    nowWallMs = System.currentTimeMillis(),
    nowRealtimeMs = SystemClock.elapsedRealtime(),
    idleMs = InputWatch.idleMs(),
    chosen = chosen,
)
