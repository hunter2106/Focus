package dev.rakshit.focuslock.ui

import android.os.SystemClock
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.produceState
import dev.rakshit.focuslock.core.PhaseSnapshot
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.elapsedMs
import dev.rakshit.focuslock.data.ActiveSession
import kotlinx.coroutines.delay

/**
 * Derives the current phase for the screen, recomputed a few times a second
 * while the screen is actually on. The service does not do this, because it
 * does not need to: only something being looked at needs a smooth countdown.
 */
@Composable
fun rememberPhaseSnapshot(session: ActiveSession?): State<PhaseSnapshot?> =
    produceState<PhaseSnapshot?>(initialValue = null, key1 = session) {
        if (session == null) {
            value = null
            return@produceState
        }
        val plan = session.settings.buildPlan()
        while (true) {
            val elapsed = elapsedMs(
                start = session.start,
                nowWallMs = System.currentTimeMillis(),
                nowRealtimeMs = SystemClock.elapsedRealtime(),
            )
            value = plan.snapshotAt(elapsed)
            delay(250)
        }
    }
