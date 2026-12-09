package dev.rakshit.focuslock.ui

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.MotionEvent
import androidx.activity.ComponentActivity
import dev.rakshit.focuslock.service.InputWatch
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.BlockDecision
import dev.rakshit.focuslock.core.blockDecision
import dev.rakshit.focuslock.core.formatClock
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.SessionState
import dev.rakshit.focuslock.data.appLabel

/**
 * What a blocked app looks like during focus. It states the time left rather
 * than scolding, and it is only ever shown, never used to take any power over
 * the phone: home, recents and Settings all still work from here.
 */
class BlockActivity : ComponentActivity() {

    /**
     * Every touch in this app is an input, counted the same as one anywhere
     * else on the phone.
     *
     * The accessibility service sees taps and scrolls across the system, but
     * what Compose reports to it is a semantics event rather than the touch
     * itself, so a drag on the clock or a scroll of this screen could pass
     * unseen. This is the certain reading for our own windows, and the two
     * agreeing twice about the same moment costs nothing: the latest one is
     * all that is kept.
     */
    override fun dispatchTouchEvent(event: MotionEvent?): Boolean {
        InputWatch.noticed(this)
        return super.dispatchTouchEvent(event)
    }

    companion object {
        private const val EXTRA_PACKAGE = "blocked_package"

        fun intent(context: Context, packageName: String): Intent =
            Intent(context, BlockActivity::class.java)
                .putExtra(EXTRA_PACKAGE, packageName)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        applyEdgeToEdge()
        val blockedPackage = intent.getStringExtra(EXTRA_PACKAGE)

        setContent {
            FocusTheme {
                val store = remember { Graph.store(this) }
                val state by store.sessionState
                    .collectAsStateWithLifecycle(SessionState.Loading)
                val session = (state as? SessionState.Loaded)?.session
                // Null effort reads as zero, the beginning of the plan,
                // which is a focus phase and stays blocked. That is the
                // direction this screen has to fail in: it is the thing
                // standing between you and the app.
                val effort by store.effort.collectAsStateWithLifecycle(null)
                // The banked figure, never the drawn one. The timer screen
                // runs the clock forward between reports so its countdown
                // moves; this screen is the thing standing between you and
                // the app, and letting it act on a figure that is ahead of
                // what both devices have agreed on would release a block
                // early. phaseSnapshotBanked exists to make that choice
                // visible at the call site, and a test keeps the predicted
                // figure out of this file by name.
                val snapshot = phaseSnapshotBanked(session, effort)

                val decision = blockDecision(
                    known = state is SessionState.Loaded,
                    phase = snapshot?.kind,
                )

                // Finishing is a side effect, so it does not belong in the body
                // of a composable. Calling it there once ran on the very first
                // frame, before anything had loaded, and closed this screen
                // before it drew.
                LaunchedEffect(decision) {
                    if (decision == BlockDecision.DISMISS) finish()
                }

                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.surface,
                ) {
                    // Blank while waiting, so a blocked app is covered from the
                    // first frame instead of showing through.
                    if (decision == BlockDecision.SHOW) {
                        BlockMessage(
                            remainingMs = snapshot?.remainingMs ?: 0L,
                            blockedPackage = blockedPackage,
                        )
                    }
                }
            }
        }
    }

    @Composable
    private fun BlockMessage(remainingMs: Long, blockedPackage: String?) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(32.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(
                text = stringResource(R.string.block_heading),
                style = MaterialTheme.typography.headlineMedium,
                textAlign = TextAlign.Center,
            )
            Text(
                text = formatClock(remainingMs),
                style = MaterialTheme.typography.displayLarge,
                modifier = Modifier.padding(vertical = 16.dp),
            )
            val label = blockedPackage?.let { appLabel(this@BlockActivity, it) }
            Text(
                text = if (label != null) {
                    stringResource(R.string.block_app_waits, label)
                } else {
                    stringResource(R.string.block_generic)
                },
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
        }
    }
}
