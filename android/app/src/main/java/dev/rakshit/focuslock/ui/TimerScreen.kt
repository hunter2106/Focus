package dev.rakshit.focuslock.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.Chosen
import dev.rakshit.focuslock.core.FocusSettings
import dev.rakshit.focuslock.core.barsFor
import dev.rakshit.focuslock.core.choiceState
import dev.rakshit.focuslock.core.Day
import dev.rakshit.focuslock.core.PhaseKind
import dev.rakshit.focuslock.core.TimerLayout
import dev.rakshit.focuslock.core.mayStart
import dev.rakshit.focuslock.core.timerMetrics
import dev.rakshit.focuslock.core.buildPlan
import dev.rakshit.focuslock.core.chosenTask
import dev.rakshit.focuslock.core.formatClock
import dev.rakshit.focuslock.core.formatSpan
import dev.rakshit.focuslock.core.whyNotStart
import dev.rakshit.focuslock.core.BADGE_RESTING
import dev.rakshit.focuslock.core.BADGE_WORKING
import dev.rakshit.focuslock.core.figuresToDraw
import dev.rakshit.focuslock.core.ownProgress
import dev.rakshit.focuslock.core.studiedBadge
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.service.FocusService
import dev.rakshit.focuslock.service.Permissions
import kotlinx.coroutines.launch

/**
 * The Timer tab, arranged in the same order as the laptop's window.
 *
 * Top to bottom: what this is, how long it has left, what you can do about it,
 * how far through the plan you are, the day's figures, what the next hour is
 * going for, and the plan itself. The two screens were laid out independently
 * and read differently as a result, which for one session on two devices is a
 * cost with nothing on the other side of it.
 */
@Composable
fun TimerScreen() {
    val context = LocalContext.current
    val store = remember { Graph.store(context) }
    val scope = rememberCoroutineScope()

    val settings by store.settings.collectAsStateWithLifecycle(FocusSettings())
    val session by store.activeSession.collectAsStateWithLifecycle(null)
    val blocked by store.blockedPackages.collectAsStateWithLifecycle(emptySet())
    val day by store.day.collectAsStateWithLifecycle(Day())
    val progress by store.progress.collectAsStateWithLifecycle(null)
    val chosen by store.chosen.collectAsStateWithLifecycle(null)
    val records by store.activityRecords.collectAsStateWithLifecycle(emptyList())
    // The effort banked, which every phase on this screen is derived from.
    // Null until the laptop has said, and null reads as the beginning of the
    // plan rather than as elapsed time: a phone out of wifi shows a block
    // that has not moved, which is the truth as far as it knows it.
    val effort by store.effort.collectAsStateWithLifecycle(null)
    // One tick, and the ring, the strip and the finishing time all derived
    // from it, so they cannot disagree about which instant they are drawing.
    // The effort in it is what the seconds since the last report have earned,
    // which is why the countdown moves rather than stepping every five
    // seconds. Nothing here decides whether an app is held.
    val drawn by rememberDrawnNow(session, effort)
    val effectiveMs = drawn.effortMs
    val snapshot = phaseSnapshotAt(session, drawn)
    val board = segmentsAt(session, drawn)
    val face = timerFaceAt(session, drawn)
    val dayStart by rememberDayStart()

    var readiness by remember { mutableStateOf(Readiness.unknown()) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        readiness = Readiness.read(context)
    }

    var confirmEnd by remember { mutableStateOf(false) }
    var planOpen by remember { mutableStateOf(true) }
    var historyOpen by remember { mutableStateOf(false) }

    val plan = remember(settings) { settings.buildPlan() }
    val running = session != null && snapshot != null

    val choice = choiceState(day, chosen, dayStart)
    val chosenName = chosenTask(day, chosen, dayStart)?.name.orEmpty()
    // The task gate and the accessibility grant are both reasons start is
    // refused, and they are answered in different places, so they are reported
    // separately rather than as one disabled button.
    val taskReason = whyNotStart(day, choice)
    val canStart = readiness.canStart && mayStart(day, choice)

    // This phone's own measurement of the hours, and the badge that says so.
    val live by rememberOwnActivity(session, records, chosenName)
    val badge = studiedBadge(live)
    // The laptop's figures while they are fresh, this phone's own when they
    // are not. Never both and never the sum: one second at the desk with the
    // phone in your hand is one second, and adding the two devices up would
    // make the day longer than the day.
    val figures = figuresToDraw(
        remote = progress,
        own = ownProgress(records, System.currentTimeMillis(), chosenName),
        nowWallMs = System.currentTimeMillis(),
    )

    val ring: @Composable (Int) -> Unit = { ringDp ->
        PhaseRing(
            fraction = snapshot?.fractionDone ?: 0f,
            label = when (snapshot?.kind) {
                PhaseKind.FOCUS -> stringResource(R.string.phase_focus)
                PhaseKind.SHORT_BREAK -> stringResource(R.string.phase_short_break)
                PhaseKind.LONG_BREAK -> stringResource(R.string.phase_long_break)
                null -> stringResource(R.string.phase_ready)
            },
            time = formatClock(snapshot?.remainingMs ?: (settings.focusMinutes * 60_000L)),
            // The phase, then the whole session. Two figures because they
            // answer different questions: the clock above says how long this
            // block has left, and the line below says when the plan is over,
            // breaks included. Worded exactly as the laptop words it.
            sub = face.phaseOf.ifEmpty { formatSpan(plan.totalMs) },
            diameterDp = ringDp,
        )
    }

    val controls: @Composable ColumnScope.() -> Unit = {
        if (face.remainder.isNotEmpty()) {
            Text(
                text = face.remainder,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        // How much of it you were actually here for, in the laptop's words and
        // the laptop's two glyphs. The timer runs just as happily while the
        // phone is face down on the table, so this is the line that says
        // whether the session was real.
        if (badge.text.isNotEmpty()) {
            Text(
                text = badge.text,
                style = MaterialTheme.typography.bodyMedium,
                color = when (badge.state) {
                    BADGE_WORKING -> MaterialTheme.colorScheme.primary
                    BADGE_RESTING -> MaterialTheme.colorScheme.onSurfaceVariant
                    else -> MaterialTheme.colorScheme.outline
                },
            )
        }
        live.studied?.let { studied ->
            if (studied.focusElapsedMs > 0L) {
                Text(
                    text = studied.describe(),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        if (running) {
            OutlinedButton(onClick = { confirmEnd = true }, modifier = Modifier.fillMaxWidth()) {
                Text(stringResource(R.string.action_end_session))
            }
        } else {
            Button(
                onClick = { FocusService.startSession(context) },
                modifier = Modifier.fillMaxWidth(),
                enabled = canStart,
            ) {
                Text(stringResource(R.string.action_start_session))
            }
        }

        // Why start is refused, in words, under the button. A greyed button
        // with no reason beside it is the app refusing to say what it wants.
        if (!running && taskReason.isNotEmpty()) {
            Text(
                text = taskReason,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }

        if (!readiness.canStart) {
            // With a button on it. The blocker being off is the one thing that
            // makes this app do nothing at all, and the old card said so and
            // then left you to find the right page of Settings yourself.
            WarningCard(
                message = stringResource(R.string.warning_setup_incomplete),
                actionLabel = stringResource(R.string.warning_turn_it_on),
                onAction = { context.startActivity(Permissions.accessibilitySettingsIntent()) },
            )
        } else if (blocked.isEmpty()) {
            WarningCard(stringResource(R.string.warning_no_apps_blocked))
        }

        // How far through the whole plan, then the plan as blocks. The bar and
        // the strip show different numbers on purpose: the bar is the session
        // including breaks, the strip is each block on its own.
        if (board.any) {
            LinearProgressIndicator(
                progress = { face.sessionFraction.toFloat() },
                modifier = Modifier.fillMaxWidth(),
            )
            BlockStrip(board)
        }

        // The day's bars and the picker, here rather than on a tab of their
        // own. They are the same facts whichever device you are holding, and a
        // session you have to go and look at on another screen is one you do
        // not look at. Drawn from what the PC last said, so they survive it
        // sleeping.
        if (day.tasks.isNotEmpty() || figures != null) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    TaskBars(barsFor(day, figures, chosenName))
                    TaskPicker(
                        day = day,
                        choice = choice,
                        chosenName = chosenName,
                        // Locked once a session is under way, like the plan
                        // below. Moving the hours mid session would move them
                        // on this device only, and the laptop would carry on
                        // crediting the task the session was started with.
                        enabled = !running,
                        onPick = { name ->
                            scope.launch {
                                store.setChoice(
                                    Chosen(name = name, setWallMs = System.currentTimeMillis()),
                                )
                            }
                        },
                    )
                }
            }
        }

        // The way into the last few weeks. Outside the day's card rather than
        // in it, because the card only appears once there is a task or a
        // figure to show and the history is worth reaching on a day with
        // neither.
        FilledTonalButton(
            onClick = { historyOpen = true },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(stringResource(R.string.action_more_details))
        }

        PlanCard(
            settings = settings,
            enabled = !running,
            open = planOpen,
            onToggle = { planOpen = !planOpen },
        ) { change ->
            scope.launch { store.updateSettings(change) }
        }
    }

    BoxWithConstraints(modifier = Modifier.fillMaxSize()) {
        val metrics = timerMetrics(
            widthDp = maxWidth.value.toInt(),
            heightDp = maxHeight.value.toInt(),
        )

        when (metrics.layout) {
            TimerLayout.STACKED -> Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 20.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
                content = {
                    ring(metrics.ringDp)
                    controls()
                },
            )

            // Short and wide. Stacking here puts the ring in all of the height
            // and leaves the width empty, so the start button ends up below the
            // fold and has to be scrolled to.
            TimerLayout.SIDE_BY_SIDE -> Row(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(horizontal = 20.dp),
                horizontalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight(),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    ring(metrics.ringDp)
                }
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                    content = { controls() },
                )
            }
        }
    }

    if (historyOpen) {
        HistoryDialog(onClose = { historyOpen = false })
    }

    if (confirmEnd) {
        AlertDialog(
            onDismissRequest = { confirmEnd = false },
            title = { Text(stringResource(R.string.end_dialog_title)) },
            text = { Text(stringResource(R.string.end_dialog_text)) },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirmEnd = false
                        FocusService.endSession(context)
                    },
                ) {
                    Text(stringResource(R.string.end_dialog_confirm))
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmEnd = false }) {
                    Text(stringResource(R.string.end_dialog_keep_going))
                }
            },
        )
    }
}

@Composable
private fun PhaseRing(
    fraction: Float,
    label: String,
    time: String,
    sub: String,
    diameterDp: Int,
) {
    val progressColor = MaterialTheme.colorScheme.primary
    val trackColor = MaterialTheme.colorScheme.surfaceVariant

    Box(
        modifier = Modifier.padding(top = 12.dp),
        contentAlignment = Alignment.Center,
    ) {
        Canvas(modifier = Modifier.size(diameterDp.dp)) {
            val strokeWidth = 20.dp.toPx()
            val inset = strokeWidth / 2f
            val arcSize = Size(size.width - strokeWidth, size.height - strokeWidth)
            drawArc(
                color = trackColor,
                startAngle = 0f,
                sweepAngle = 360f,
                useCenter = false,
                topLeft = Offset(inset, inset),
                size = arcSize,
                style = Stroke(width = strokeWidth, cap = StrokeCap.Round),
            )
            drawArc(
                color = progressColor,
                startAngle = -90f,
                sweepAngle = 360f * fraction,
                useCenter = false,
                topLeft = Offset(inset, inset),
                size = arcSize,
                style = Stroke(width = strokeWidth, cap = StrokeCap.Round),
            )
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = label.uppercase(),
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(text = time, style = MaterialTheme.typography.displayMedium)
            Text(
                text = sub,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun WarningCard(
    message: String,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.errorContainer,
            contentColor = MaterialTheme.colorScheme.onErrorContainer,
        ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = message,
                style = MaterialTheme.typography.bodyMedium,
                textAlign = TextAlign.Start,
            )
            if (actionLabel != null && onAction != null) {
                Button(onClick = onAction, modifier = Modifier.fillMaxWidth()) {
                    Text(actionLabel)
                }
            }
        }
    }
}

/**
 * The plan, open by default and foldable away.
 *
 * Open by default because the laptop's is: a panel behind a button is a panel
 * nobody opens, and the five numbers in here are the ones worth checking
 * before a two hour session. Foldable because once they are right they are
 * right for weeks, and the bars above are what you actually come back for.
 */
@Composable
private fun PlanCard(
    settings: FocusSettings,
    enabled: Boolean,
    open: Boolean,
    onToggle: () -> Unit,
    onChange: ((FocusSettings) -> FocusSettings) -> Unit,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            TextButton(onClick = onToggle, modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = if (open) "▾" else "▸",
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.padding(end = 8.dp),
                )
                Text(
                    text = stringResource(R.string.plan_title),
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f, fill = true),
                )
                Text(
                    text = formatSpan(settings.buildPlan().totalMs),
                    style = MaterialTheme.typography.labelMedium,
                )
            }

            if (!open) return@Column

            if (!enabled) {
                Text(
                    text = stringResource(R.string.plan_locked),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Stepper(
                label = stringResource(R.string.setting_focus),
                value = settings.focusMinutes,
                suffix = stringResource(R.string.unit_minutes),
                range = FocusSettings.FOCUS_RANGE,
                step = 5,
                enabled = enabled,
            ) { next -> onChange { it.copy(focusMinutes = next) } }

            Stepper(
                label = stringResource(R.string.setting_short_break),
                value = settings.shortBreakMinutes,
                suffix = stringResource(R.string.unit_minutes),
                range = FocusSettings.SHORT_BREAK_RANGE,
                step = 1,
                enabled = enabled,
            ) { next -> onChange { it.copy(shortBreakMinutes = next) } }

            Stepper(
                label = stringResource(R.string.setting_long_break),
                value = settings.longBreakMinutes,
                suffix = stringResource(R.string.unit_minutes),
                range = FocusSettings.LONG_BREAK_RANGE,
                step = 5,
                enabled = enabled,
            ) { next -> onChange { it.copy(longBreakMinutes = next) } }

            Stepper(
                label = stringResource(R.string.setting_blocks),
                value = settings.focusBlocksPerSet,
                suffix = "",
                range = FocusSettings.BLOCKS_RANGE,
                step = 1,
                enabled = enabled,
            ) { next -> onChange { it.copy(focusBlocksPerSet = next) } }

            Stepper(
                label = stringResource(R.string.setting_sets),
                value = settings.sets,
                suffix = "",
                range = FocusSettings.SETS_RANGE,
                step = 1,
                enabled = enabled,
            ) { next -> onChange { it.copy(sets = next) } }

            val plan = settings.buildPlan()
            Text(
                text = stringResource(
                    R.string.plan_summary,
                    formatSpan(plan.totalMs),
                    formatSpan(plan.focusMs),
                ),
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = 8.dp),
            )
        }
    }
}

@Composable
private fun Stepper(
    label: String,
    value: Int,
    suffix: String,
    range: IntRange,
    step: Int,
    enabled: Boolean,
    onValue: (Int) -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text = label, modifier = Modifier.weight(1f))
        FilledTonalButton(
            onClick = { onValue((value - step).coerceIn(range)) },
            enabled = enabled && value > range.first,
        ) {
            Text("-")
        }
        Text(
            text = if (suffix.isEmpty()) "$value" else "$value $suffix",
            modifier = Modifier.padding(horizontal = 12.dp),
            style = MaterialTheme.typography.bodyLarge,
        )
        FilledTonalButton(
            onClick = { onValue((value + step).coerceIn(range)) },
            enabled = enabled && value < range.last,
        ) {
            Text("+")
        }
    }
}

/** The four grants this app cannot work without, read together. */
data class Readiness(
    val accessibility: Boolean,
    val deviceAdmin: Boolean,
    val batteryExempt: Boolean,
    val notifications: Boolean,
) {
    /**
     * Only accessibility is genuinely required to block anything. The others
     * make it reliable, so they are reported but do not stop a session.
     */
    val canStart: Boolean get() = accessibility

    companion object {
        fun unknown() = Readiness(
            accessibility = true,
            deviceAdmin = false,
            batteryExempt = false,
            notifications = false,
        )

        fun read(context: android.content.Context) = Readiness(
            accessibility = Permissions.isAccessibilityEnabled(context),
            deviceAdmin = Permissions.isDeviceAdminActive(context),
            batteryExempt = Permissions.isIgnoringBatteryOptimizations(context),
            notifications = Permissions.canPostNotifications(context),
        )
    }
}
