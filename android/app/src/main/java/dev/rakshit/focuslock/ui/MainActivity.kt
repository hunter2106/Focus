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
import dev.rakshit.focuslock.R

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
