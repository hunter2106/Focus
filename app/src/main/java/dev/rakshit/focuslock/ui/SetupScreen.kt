package dev.rakshit.focuslock.ui

import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.service.Permissions

@Composable
fun SetupScreen() {
    val context = LocalContext.current
    var readiness by remember { mutableStateOf(Readiness.read(context)) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        readiness = Readiness.read(context)
    }

    val notificationLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { readiness = Readiness.read(context) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = stringResource(R.string.setup_intro),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 12.dp),
        )

        SetupRow(
            title = stringResource(R.string.setup_accessibility_title),
            body = stringResource(R.string.setup_accessibility_body),
            done = readiness.accessibility,
            action = stringResource(R.string.setup_open_settings),
        ) {
            context.startActivity(Permissions.accessibilitySettingsIntent())
        }

        SetupRow(
            title = stringResource(R.string.setup_admin_title),
            body = stringResource(R.string.setup_admin_body),
            done = readiness.deviceAdmin,
            action = stringResource(R.string.setup_activate),
        ) {
            context.startActivity(Permissions.addDeviceAdminIntent(context))
        }

        SetupRow(
            title = stringResource(R.string.setup_battery_title),
            body = stringResource(R.string.setup_battery_body),
            done = readiness.batteryExempt,
            action = stringResource(R.string.setup_allow),
        ) {
            context.startActivity(Permissions.batteryOptimizationIntent(context))
        }

        SetupRow(
            title = stringResource(R.string.setup_notifications_title),
            body = stringResource(R.string.setup_notifications_body),
            done = readiness.notifications,
            action = stringResource(R.string.setup_allow),
        ) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            } else {
                // The runtime permission does not exist before API 33, so the
                // only way to turn notifications on there is the settings screen.
                context.startActivity(Permissions.appNotificationSettingsIntent(context))
            }
        }

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text(
                    text = stringResource(R.string.setup_escape_title),
                    style = MaterialTheme.typography.titleMedium,
                )
                Text(
                    text = stringResource(R.string.setup_escape_body),
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(top = 8.dp),
                )
            }
        }
    }
}

@Composable
private fun SetupRow(
    title: String,
    body: String,
    done: Boolean,
    action: String,
    onAction: () -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = if (done) stringResource(R.string.status_done) else stringResource(R.string.status_needed),
                    style = MaterialTheme.typography.labelLarge,
                    color = if (done) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.error
                    },
                )
            }
            Text(
                text = title,
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.padding(top = 4.dp),
            )
            Text(
                text = body,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 4.dp),
            )
            if (!done) {
                FilledTonalButton(
                    onClick = onAction,
                    modifier = Modifier.padding(top = 12.dp),
                ) {
                    Text(action)
                }
            }
        }
    }
}
