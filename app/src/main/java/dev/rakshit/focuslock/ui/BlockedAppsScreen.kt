package dev.rakshit.focuslock.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.Image
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.unit.dp
import androidx.core.graphics.drawable.toBitmap
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.InstalledApp
import dev.rakshit.focuslock.data.loadBlockableApps
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun BlockedAppsScreen() {
    val context = LocalContext.current
    val store = remember { Graph.store(context) }
    val scope = rememberCoroutineScope()
    val blocked by store.blockedPackages.collectAsStateWithLifecycle(emptySet())

    // Reading every installed app and its icon is slow enough to show, so it
    // happens off the main thread.
    val apps by produceState(initialValue = emptyList<InstalledApp>()) {
        value = withContext(Dispatchers.IO) { loadBlockableApps(context) }
    }

    LazyColumn(modifier = Modifier.fillMaxSize()) {
        item {
            Text(
                text = pluralStringResource(R.plurals.apps_header, blocked.size, blocked.size),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 12.dp),
            )
        }
        items(apps, key = { it.packageName }) { app ->
            AppRow(
                app = app,
                checked = app.packageName in blocked,
                onCheck = { on ->
                    val next = if (on) blocked + app.packageName else blocked - app.packageName
                    scope.launch { store.setBlockedPackages(next) }
                },
            )
        }
    }
}

@Composable
private fun AppRow(app: InstalledApp, checked: Boolean, onCheck: (Boolean) -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 20.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        val icon = remember(app.packageName) {
            app.icon?.let { runCatching { it.toBitmap(96, 96).asImageBitmap() }.getOrNull() }
        }
        if (icon != null) {
            Image(bitmap = icon, contentDescription = null, modifier = Modifier.size(40.dp))
        } else {
            Spacer(modifier = Modifier.size(40.dp))
        }
        Spacer(modifier = Modifier.width(8.dp))
        Text(
            text = app.label,
            modifier = Modifier.weight(1f),
            style = MaterialTheme.typography.bodyLarge,
        )
        Switch(checked = checked, onCheckedChange = onCheck)
    }
}
