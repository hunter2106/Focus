package dev.rakshit.focuslock.ui

import android.os.Bundle
import android.view.MotionEvent
import androidx.activity.ComponentActivity
import dev.rakshit.focuslock.service.InputWatch
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.compose.runtime.LaunchedEffect
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.GATE
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {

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
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        applyEdgeToEdge()
        setContent {
            FocusTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background,
                ) {
                    FocusApp()
                }
            }
        }
    }
}

/**
 * How often to ask the PC while the app is open.
 *
 * The PC's timer reports its figures every fifteen seconds and the daemon
 * keeps them for two minutes, so asking faster than this would mostly fetch
 * the same numbers. Slower and the two devices stop feeling like one thing,
 * which is the whole point of asking at all.
 */
private const val REFRESH_EVERY_MS = 10_000L

private enum class Tab(val labelRes: Int, val iconRes: Int) {
    TIMER(R.string.tab_timer, R.drawable.ic_timer),
    APPS(R.string.tab_apps, R.drawable.ic_apps),
    PC(R.string.tab_pc, R.drawable.ic_pc),
    SETUP(R.string.tab_setup, R.drawable.ic_setup),
}

@Composable
private fun FocusApp() {
    var tab by rememberSaveable { mutableStateOf(Tab.TIMER) }
    val tabs = remember { Tab.entries }

    // Asking the PC on a timer, here rather than inside the PC tab, because
    // the bars live on the Timer tab now and a refresh that only ran while
    // you were looking at the other tab would be the one place you never
    // look. Tied to the lifecycle, so a phone in your pocket asks nothing.
    val model: PcViewModel = viewModel()
    val lifecycleOwner = LocalLifecycleOwner.current
    LaunchedEffect(lifecycleOwner) {
        lifecycleOwner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                model.poll()
                delay(REFRESH_EVERY_MS)
            }
        }
    }

    // The door. Nothing is shown until the stored account has actually
    // been read, or somebody already signed in watches the sign in
    // screen flash past on every launch.
    val state by model.state.collectAsStateWithLifecycle()
    if (!state.accountRead) {
        Surface(modifier = Modifier.fillMaxSize()) {}
        return
    }
    // The door is only in the way when it is switched on. Off, a signed
    // out phone opens straight onto the normal screen, and the one
    // thing that still needs an account, the relay, says so itself
    // rather than being guessed at from here.
    if (GATE && state.account == null) {
        Surface(modifier = Modifier.fillMaxSize()) { SignInScreen(model) }
        return
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.app_name)) },
                // The corner every app keeps an account in, so nobody has
                // to go looking. It is not a door: everything but the
                // relay works without one.
                actions = { AccountBadge(model) },
            )
        },
        bottomBar = {
            NavigationBar {
                tabs.forEach { entry ->
                    NavigationBarItem(
                        selected = tab == entry,
                        onClick = { tab = entry },
                        icon = {
                            Icon(
                                painter = painterResource(entry.iconRes),
                                contentDescription = null,
                            )
                        },
                        label = { Text(stringResource(entry.labelRes)) },
                    )
                }
            }
        },
    ) { insets ->
        Column(modifier = Modifier.padding(insets)) {
            when (tab) {
                Tab.TIMER -> TimerScreen()
                Tab.APPS -> BlockedAppsScreen()
                Tab.PC -> PcScreen()
                Tab.SETUP -> SetupScreen()
            }
        }
    }
}
