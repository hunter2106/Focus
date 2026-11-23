package dev.rakshit.focuslock.ui

import android.os.SystemClock
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import dev.rakshit.focuslock.core.PhaseSnapshot
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.data.ActiveSession
import kotlinx.coroutines.delay

/**
 * The phase this session is in right now.
 *
 * A session is a plan plus a start, so the phase is a pure function of it and
 * needs no tick to be known.
 */
fun ActiveSession.snapshotNow(): PhaseSnapshot? =
    settings.buildPlan().snapshotAt(
        elapsedMs(
            start = start,
            nowWallMs = System.currentTimeMillis(),
            nowRealtimeMs = SystemClock.elapsedRealtime(),
        ),
    )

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
fun rememberPhaseSnapshot(session: ActiveSession?): State<PhaseSnapshot?> {
    val snapshot = remember(session) { mutableStateOf(session?.snapshotNow()) }
    LaunchedEffect(session) {
        if (session == null) return@LaunchedEffect
        while (true) {
            delay(250)
            snapshot.value = session.snapshotNow()
        }
    }
    return snapshot
}
