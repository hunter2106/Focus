package dev.rakshit.focuslock.ui

import android.os.Bundle
import androidx.activity.ComponentActivity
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
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.compose.runtime.LaunchedEffect
import dev.rakshit.focuslock.R
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {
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

    Scaffold(
        topBar = {
            TopAppBar(title = { Text(stringResource(R.string.app_name)) })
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
