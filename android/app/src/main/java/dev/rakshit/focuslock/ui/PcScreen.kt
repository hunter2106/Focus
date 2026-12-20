package dev.rakshit.focuslock.ui

import android.content.Intent
import android.provider.Settings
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
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.TextButton
import androidx.compose.ui.text.input.KeyboardType
import dev.rakshit.focuslock.core.CODE_DIGITS
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.net.toUri
import androidx.compose.ui.text.style.TextOverflow
import dev.rakshit.focuslock.core.tabsToOffer
import dev.rakshit.focuslock.data.Graph
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import dev.rakshit.focuslock.core.describeBilling
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.RadioButton
import dev.rakshit.focuslock.core.money
import dev.rakshit.focuslock.core.per
import dev.rakshit.focuslock.core.saving
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.SyncAction
import dev.rakshit.focuslock.core.barsFor
import dev.rakshit.focuslock.core.describeReach
import dev.rakshit.focuslock.core.formatClock
import dev.rakshit.focuslock.service.Permissions

/**
 * The PC tab: pair with the machine, see what it is doing, and agree on one
 * session.
 *
 * Deliberately manual. Nothing here polls, and adopting or offering a session
 * is a button rather than something that happens while you are not looking,
 * because a session appearing on your phone unannounced is the kind of
 * surprise that gets an app uninstalled.
 */
@Composable
fun PcScreen() {
    val model: PcViewModel = viewModel()
    val state by model.state.collectAsStateWithLifecycle()

    var token by rememberSaveable { mutableStateOf("") }
    val context = LocalContext.current
    var address by rememberSaveable { mutableStateOf("") }
    var code by rememberSaveable { mutableStateOf("") }
    var byToken by rememberSaveable { mutableStateOf(false) }
    // Shown from the store, and kept in step with it, because the PC is
    // allowed to change this underneath: it says where its own rendezvous
    // is on every poll and the phone takes its word for it. A box that
    // seeded once would then sit there showing an address that is no
    // longer the one being used.
    //
    // Only while it is untouched, though. `shown` is what the store last
    // put in the box, so anything else in it was typed by a person, and
    // the one thing worse than a stale box is one that rewrites itself
    // under somebody's cursor.
    var relay by rememberSaveable { mutableStateOf("") }
    var shown by rememberSaveable { mutableStateOf("") }
    val savedRelay = state.pairing?.relay
    LaunchedEffect(savedRelay) {
        if (savedRelay != null && relay == shown) {
            relay = savedRelay
            shown = savedRelay
        }
    }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { model.refreshPermission() }

    val requestPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { model.refreshPermission() }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = stringResource(R.string.pc_intro),
            style = MaterialTheme.typography.bodyMedium,
        )

        if (!state.hasPermission) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = stringResource(R.string.pc_permission_title),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = stringResource(R.string.pc_permission_body),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Button(onClick = { requestPermission.launch(Permissions.LOCAL_NETWORK_PERMISSION) }) {
                        Text(stringResource(R.string.pc_permission_action))
                    }
                }
            }
        }

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    text = stringResource(R.string.pc_pairing_title),
                    style = MaterialTheme.typography.titleMedium,
                )
                Text(
                    text = stringResource(R.string.pc_pairing_body),
                    style = MaterialTheme.typography.bodySmall,
                )

                // Bound once, because the state is a delegated property and
                // Kotlin will not smart cast through one. Null here means the
                // store has not answered yet, which lasts a moment and reads
                // as unpaired, and that is the one place where the two
                // genuinely are the same thing.
                val paired = state.pairing
                if (paired != null && paired.isPaired) {
                    Text(
                        text = if (paired.hasAddress) {
                            stringResource(
                                R.string.pc_paired_with,
                                paired.host,
                                paired.port,
                            )
                        } else {
                            stringResource(R.string.pc_paired_no_address)
                        },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }

                // Six digits, which is the way in now. The token is still
                // here underneath, because a PC too old to show a code or
                // one that is not answering leaves somebody with nothing
                // otherwise, but it is folded away: it is the exception.
                OutlinedTextField(
                    value = code,
                    onValueChange = { code = it.filter(Char::isDigit).take(CODE_DIGITS) },
                    label = { Text(stringResource(R.string.pc_code_label)) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = { model.pairWithCode(code) },
                        enabled = !state.busy,
                    ) { Text(stringResource(R.string.pc_code_action)) }
                    OutlinedButton(
                        onClick = { model.discover() },
                        enabled = !state.busy && state.hasPermission,
                    ) { Text(stringResource(R.string.pc_find)) }
                }

                TextButton(onClick = { byToken = !byToken }) {
                    Text(stringResource(R.string.pc_token_advanced))
                }
                if (byToken) {
                    Text(
                        text = stringResource(R.string.pc_token_advanced_body),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    OutlinedTextField(
                        value = token,
                        onValueChange = { token = it },
                        label = { Text(stringResource(R.string.pc_token_label)) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = address,
                        onValueChange = { address = it },
                        label = { Text(stringResource(R.string.pc_address_label)) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = { model.save(token, address) },
                        enabled = !state.busy,
                    ) { Text(stringResource(R.string.pc_save)) }
                }
                if (state.pairing?.isPaired == true) {
                    OutlinedButton(onClick = { model.forget() }, enabled = !state.busy) {
                        Text(stringResource(R.string.pc_forget))
                    }
                }
            }
        }

        // Only once there is a PC to reach. A relay with no pairing is an
        // address for nobody, and offering it before pairing would put the
        // least used way in front of the two that work out of the box.
        if (state.pairing?.isPaired == true) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = stringResource(R.string.relay_title),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = stringResource(R.string.relay_body),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Text(
                        text = stringResource(
                            if (state.pairing?.relay.isNullOrBlank()) R.string.relay_off
                            else R.string.relay_on,
                        ),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    OutlinedTextField(
                        value = relay,
                        onValueChange = { relay = it },
                        label = { Text(stringResource(R.string.relay_label)) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Text(
                        text = stringResource(R.string.relay_clear_hint),
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Button(
                        onClick = {
                            // Saving makes the box the saved state, so what
                            // is in it stops counting as somebody's unsaved
                            // typing. Without this, emptying the box and
                            // saving would leave it looking edited for ever
                            // and the PC's own address would never appear
                            // in it again.
                            shown = relay
                            model.saveRelay(relay)
                        },
                        enabled = !state.busy,
                    ) { Text(stringResource(R.string.pc_save)) }

                    // The state, not a second copy of the control. The
                    // control is the badge in the bar, where people look
                    // for it; repeating it here would be two things to
                    // keep in step for one decision. This says what the
                    // account is for, which the bar has no room to.
                    HorizontalDivider()
                    Text(
                        text = stringResource(R.string.account_title),
                        style = MaterialTheme.typography.titleSmall,
                    )
                    val account = state.account
                    Text(
                        text = if (account == null) {
                            stringResource(R.string.account_body)
                        } else {
                            stringResource(
                                R.string.account_as,
                                account.email.ifBlank { stringResource(R.string.account_unnamed) },
                            )
                        },
                        style = MaterialTheme.typography.bodySmall,
                    )
                    // Billing, under the account it belongs to.
                    //
                    // Every word of state here is the database's
                    // answer, fetched once and shown; the phone has no
                    // opinion about whether somebody is paid up.
                    // Subscribing leaves for the processor's own page,
                    // because a card number should never touch this
                    // app, and the cheapest way to stay out of scope
                    // for that is to never be in the path. Cancelling
                    // does not: the processor publishes no page for it,
                    // so the relay does it with our own keys.
                    if (account != null) {
                        val billing = state.billing
                        val shown = remember(billing) {
                            describeBilling(billing) { at ->
                                java.text.DateFormat
                                    .getDateInstance(java.text.DateFormat.LONG)
                                    .format(java.util.Date(at))
                            }
                        }
                        Spacer(Modifier.height(2.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = stringResource(R.string.billing_label),
                                style = MaterialTheme.typography.labelSmall,
                                modifier = Modifier.padding(end = 8.dp),
                            )
                            Text(
                                text = if (state.confirming) {
                                    stringResource(R.string.billing_confirming_head)
                                } else {
                                    shown.head
                                },
                                style = MaterialTheme.typography.bodyMedium,
                            )
                        }
                        Text(
                            text = when {
                                state.confirming -> stringResource(R.string.billing_confirming)
                                // Unreachable is not unsubscribed.
                                billing == null -> stringResource(R.string.billing_unknown)
                                else -> shown.line
                            },
                            style = MaterialTheme.typography.bodySmall,
                        )
                        // Asked before cancelling: it is the one thing on
                        // this screen the processor will not undo, in its
                        // own words, "Once cancelled, you cannot renew or
                        // reactivate it."
                        var asking by remember { mutableStateOf(false) }
                        if (asking) {
                            val ends = billing?.currentPeriodEnd?.let { at ->
                                java.text.DateFormat
                                    .getDateInstance(java.text.DateFormat.LONG)
                                    .format(java.util.Date(at))
                            }
                            AlertDialog(
                                onDismissRequest = { asking = false },
                                title = { Text(stringResource(R.string.billing_stop_title)) },
                                text = {
                                    Text(
                                        if (ends != null) {
                                            stringResource(R.string.billing_stop_until, ends)
                                        } else {
                                            stringResource(R.string.billing_stop_plain)
                                        },
                                    )
                                },
                                confirmButton = {
                                    TextButton(onClick = {
                                        asking = false
                                        model.stopSubscription()
                                    }) {
                                        Text(stringResource(R.string.billing_stop_yes))
                                    }
                                },
                                dismissButton = {
                                    TextButton(onClick = { asking = false }) {
                                        Text(stringResource(R.string.billing_stop_no))
                                    }
                                },
                            )
                        }
                        if (billing != null && !state.confirming) {
                            if (shown.showPrice) {
                                // One row per term, with the saving worked
                                // out from the two prices rather than
                                // written beside them.
                                state.plans.forEach { plan ->
                                    val saves = saving(plan, state.plans)
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                                        modifier = Modifier.selectable(
                                            selected = plan.code == state.chosen,
                                            onClick = { model.chooseplan(plan.code) },
                                        ),
                                    ) {
                                        RadioButton(
                                            selected = plan.code == state.chosen,
                                            onClick = { model.chooseplan(plan.code) },
                                        )
                                        Text(
                                            text = money(plan.minorUnits, plan.currency) +
                                                "  " + per(plan.period),
                                            style = MaterialTheme.typography.titleMedium,
                                        )
                                        if (saves > 0) {
                                            Text(
                                                text = stringResource(
                                                    R.string.billing_saving, saves,
                                                ),
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.primary,
                                            )
                                        }
                                    }
                                }
                            }
                            if (shown.canSubscribe) {
                                Button(
                                    onClick = { model.openCheckout(context) },
                                    enabled = !state.starting,
                                ) {
                                    Text(
                                        if (state.starting) {
                                            stringResource(R.string.billing_starting)
                                        } else {
                                            stringResource(R.string.billing_subscribe)
                                        },
                                    )
                                }
                            }
                            if (shown.canStop) {
                                OutlinedButton(
                                    onClick = { asking = true },
                                    enabled = !state.stopping,
                                ) {
                                    Text(stringResource(R.string.billing_manage))
                                }
                            }
                        }
                    }

                    Text(
                        text = stringResource(R.string.account_free),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }

        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = stringResource(R.string.pc_status_title),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    if (state.busy) {
                        CircularProgressIndicator(modifier = Modifier.padding(2.dp))
                    }
                }

                val remote = state.remoteSession
                if (remote != null) {
                    Text(
                        text = stringResource(
                            R.string.pc_remote_running,
                            remote.task.ifBlank { stringResource(R.string.pc_no_task) },
                            remote.phaseIndex,
                            remote.totalPhases,
                            formatClock(remote.remainingMs),
                        ),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    if (remote.blocking.isNotEmpty()) {
                        Text(
                            text = stringResource(
                                R.string.pc_remote_blocking,
                                remote.blocking.joinToString(", "),
                            ),
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    if (remote.day.tasks.isNotEmpty() || remote.progress != null) {
                        // Only once there is something to divide. A day with
                        // no tasks and nothing reported would draw a row of
                        // bars that all said the same nothing.
                        TaskBars(barsFor(remote.day, remote.progress))
                    }
                }

                if (state.message.isNotBlank()) {
                    val how = state.reachedBy
                    Text(
                        text = if (how == null) state.message
                        else "${state.message} (${describeReach(how)})",
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { model.check() }, enabled = !state.busy && state.canAsk) {
                        Text(stringResource(R.string.pc_check))
                    }
                    when (state.action) {
                        SyncAction.ADOPT, SyncAction.CONFLICT ->
                            Button(onClick = { model.adoptRemote() }, enabled = !state.busy) {
                                Text(stringResource(R.string.pc_adopt))
                            }
                        SyncAction.PUSH ->
                            Button(onClick = { model.pushLocal() }, enabled = !state.busy) {
                                Text(stringResource(R.string.pc_push))
                            }
                        // END needs no button either: by the time this is
                        // drawn it has already happened.
                        SyncAction.IN_SYNC, SyncAction.NOTHING, SyncAction.END -> Unit
                    }
                }

                if (state.action == SyncAction.CONFLICT) {
                    Text(
                        text = stringResource(R.string.pc_conflict_note),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }

        OpenTabsCard()
    }
}

/**
 * What is open in the laptop's browser, with one tap to open it here.
 *
 * It offers rather than opens. Android has restricted background activity
 * starts since Android 10 and a foreground service is not one of the
 * documented exemptions, so an app in the background cannot put a browser in
 * front of you; the one route that is allowed is an activity started from a
 * PendingIntent the system sent, such as a notification tap. A list you tap
 * is the honest version of "it opens on the phone too", and it is also the
 * one that does not hijack the phone every time a tab opens on the laptop.
 *
 * Absent entirely when there is nothing fresh to show, rather than an empty
 * card saying so. A browser that was closed has no open tabs, and the card
 * reappears the moment the laptop says otherwise.
 */
@Composable
private fun OpenTabsCard() {
    val context = LocalContext.current
    val store = remember { Graph.store(context) }
    val stored by store.openTabs.collectAsStateWithLifecycle(null)
    val now by rememberTabClock()
    val tabs = tabsToOffer(stored, now)
    if (tabs.isEmpty()) return

    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            MirrorSwitch()
            Text(
                text = stringResource(R.string.tabs_title),
                style = MaterialTheme.typography.titleMedium,
            )
            Text(
                text = stringResource(R.string.tabs_body),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            for (tab in tabs) {
                OutlinedButton(
                    onClick = {
                        // From a tap in our own foreground window, which is
                        // a start Android allows without argument.
                        // No activity to open a link is a phone without a
                        // browser, and there is nothing to say about it that
                        // the empty screen does not already say.
                        try {
                            context.startActivity(
                                Intent(Intent.ACTION_VIEW, tab.url.toUri())
                                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                            )
                        } catch (noBrowser: android.content.ActivityNotFoundException) {
                            // Nothing on this phone opens links.
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(modifier = Modifier.fillMaxWidth()) {
                        Text(
                            text = tab.shown,
                            style = MaterialTheme.typography.bodyMedium,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        // The host under the title, so you can tell two
                        // pages with the same name apart before tapping.
                        Text(
                            text = runCatching { tab.url.toUri().host }.getOrNull()
                                ?: tab.url,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}

/**
 * The switch that lets the laptop put pages in front of you.
 *
 * Beside the list rather than on the Setup tab, because it is the same
 * feature: the list is what you get without it, and this is what you get
 * with it. Turning it on with the overlay permission missing would be a
 * switch that silently does nothing, so the ask appears under it instead.
 */
@Composable
private fun MirrorSwitch() {
    val context = LocalContext.current
    val store = remember { Graph.store(context) }
    val scope = rememberCoroutineScope()
    val on by store.mirroring.collectAsStateWithLifecycle(false)
    var allowed by remember { mutableStateOf(Settings.canDrawOverlays(context)) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        allowed = Settings.canDrawOverlays(context)
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = stringResource(R.string.mirror_title),
                style = MaterialTheme.typography.titleMedium,
            )
            Text(
                text = stringResource(R.string.mirror_body),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Switch(
            checked = on,
            onCheckedChange = { wanted -> scope.launch { store.setMirroring(wanted) } },
            enabled = allowed,
        )
    }

    if (!allowed) {
        Text(
            text = stringResource(R.string.mirror_needs_overlay),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.error,
        )
        OutlinedButton(onClick = {
            context.startActivity(
                Intent(
                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    "package:${'$'}{context.packageName}".toUri(),
                ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        }) {
            Text(stringResource(R.string.mirror_grant))
        }
    }
}

/**
 * Now, re-read every fifteen seconds.
 *
 * The list goes stale two minutes after the laptop last spoke, and without a
 * clock of its own this card would keep offering a shut laptop's tabs until
 * something else happened to recompose it.
 */
@Composable
private fun rememberTabClock(): State<Long> {
    val now = remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(15_000)
            now.longValue = System.currentTimeMillis()
        }
    }
    return now
}
