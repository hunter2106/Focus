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
import dev.rakshit.focuslock.core.TimerFace
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.dayStartWallMs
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
 * Derives the current phase for the screen, recomputed a few times a second
 * while the screen is actually on. The service does not do this, because it
 * does not need to: only something being looked at needs a smooth countdown.
 *
 * A null snapshot always means the plan is over, and never means "not computed
 * yet". That is why the holder is rebuilt by [remember] whenever the session
 * changes, seeded synchronously from the new session, rather than being a
 * produceState: produceState keeps its previous value when its key changes and
 * only overwrites it once the producer runs, so a freshly loaded session read
 * as a finished one for one frame, and the block screen closed itself on a
 * blocked app that was already on screen.
 */
@Composable
fun rememberPhaseSnapshot(
    session: ActiveSession?,
    effectiveMs: Long,
): State<PhaseSnapshot?> {
    val snapshot = remember(session, effectiveMs) {
        mutableStateOf(session?.snapshotNow(effectiveMs))
    }
    LaunchedEffect(session, effectiveMs) {
        if (session == null) return@LaunchedEffect
        while (true) {
            delay(250)
            snapshot.value = session.snapshotNow(effectiveMs)
        }
    }
    return snapshot
}

/** The two facts core/ needs, without core/ having to know about storage. */
fun ActiveSession.asLocal(): LocalSession = LocalSession(start, settings)

/**
 * The plan as boxes, recomputed while the screen is on.
 *
 * Same shape as [rememberPhaseSnapshot] and for the same reason: seeded
 * synchronously from the session so the first frame is right, rather than
 * showing an empty strip for a frame and then filling it in.
 *
 * A quarter of a second, like the countdown, because the box you are in is
 * filling up and a box that moved once a second would visibly step.
 */
@Composable
fun rememberSegments(session: ActiveSession?, effectiveMs: Long): State<SegmentBoard> {
    val board = remember(session, effectiveMs) {
        mutableStateOf(session.segmentsNow(effectiveMs))
    }
    LaunchedEffect(session, effectiveMs) {
        if (session == null) return@LaunchedEffect
        while (true) {
            delay(250)
            board.value = session.segmentsNow(effectiveMs)
        }
    }
    return board
}

/**
 * When the whole plan ends, recomputed once a second.
 *
 * Once a second rather than four times, because the only things in it are a
 * span in whole minutes and a wall clock time in whole minutes. Four times a
 * second would be three reads out of four that could not change anything.
 */
@Composable
fun rememberTimerFace(session: ActiveSession?, effectiveMs: Long): State<TimerFace> {
    val face = remember(session, effectiveMs) {
        mutableStateOf(session.faceNow(effectiveMs))
    }
    LaunchedEffect(session, effectiveMs) {
        if (session == null) return@LaunchedEffect
        while (true) {
            // Still a tick, though the effort between reports does not move:
            // the earliest finishing time in it is a wall clock reading, and
            // that one does. When this phone keeps its own clock the rest of
            // the face starts moving again too.
            delay(1_000)
            face.value = session.faceNow(effectiveMs)
        }
    }
    return face
}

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

private fun ActiveSession?.faceNow(effectiveMs: Long): TimerFace = timerFace(
    session = this?.asLocal(),
    effectiveMs = effectiveMs,
    nowWallMs = System.currentTimeMillis(),
)

/**
 * What the tracking says right now, re-read every second.
 *
 * Read only: the foreground service owns the measuring, and a second thing
 * adding up the same spans would be a second answer. This turns what it has
 * written down into the line on the screen, and adds the one fact that is not
 * in the store, whether the phone was touched in the last ten seconds.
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
