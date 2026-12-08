package dev.rakshit.focuslock.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.rakshit.focuslock.R
import dev.rakshit.focuslock.core.Day
import dev.rakshit.focuslock.core.DayBar
import dev.rakshit.focuslock.core.DayState
import dev.rakshit.focuslock.core.HistoryReport
import dev.rakshit.focuslock.core.MONTH_DAYS
import dev.rakshit.focuslock.core.StudyHistory
import dev.rakshit.focuslock.core.WEEK_DAYS
import dev.rakshit.focuslock.core.chartToDraw
import dev.rakshit.focuslock.core.formatWorked
import dev.rakshit.focuslock.core.window
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.historyFromPc
import java.time.Instant
import java.time.ZoneId
import java.time.format.TextStyle
import java.util.Locale
import kotlin.math.max
import kotlin.math.min

/**
 * The screen behind "more details": a bar a day, and the figures.
 *
 * Nothing here decides anything. How tall a bar is and what colour it should
 * be are both answered in core/History.kt, which is pure, tested, and tested
 * against the laptop through a fixture so the two devices cannot draw the
 * same records differently. What is left here is pixels, which is the one
 * part that is allowed to differ between a cairo context and a Compose
 * canvas.
 *
 * The day labels are the exception and are built here rather than in core. A
 * label needs to know what weekday a timestamp falls on, which needs a
 * timezone, and keeping core free of that is what lets the fixture be trusted
 * on a phone in IST and in CI in UTC.
 *
 * The bars come from the laptop when it answers, because the laptop is where
 * the hours are measured; from this phone's own records when it does not,
 * because a chart that goes blank the moment the laptop sleeps is a chart you
 * stop opening. Which one you are looking at is said on the screen: the two
 * are not the same number and pretending otherwise would be the dishonest
 * part.
 */

/**
 * Green, orange and red, fixed rather than taken from the theme.
 *
 * The rest of the app is Material You and follows the wallpaper, and that is
 * right for chrome. It is wrong here. These three colours are the meaning of
 * the chart, the same three the laptop draws, and a wallpaper that turned
 * "met the goal" pink would not be a theme, it would be a lie. The numbers
 * are the laptop's, to the byte.
 */
object DayColours {
    val MET = Color(0xFF4ADE80)
    val PARTIAL = Color(0xFFFA913D)
    val MISSED = Color(0xFFF77070)

    fun of(state: DayState): Color = when (state) {
        DayState.MET -> MET
        DayState.PARTIAL -> PARTIAL
        DayState.MISSED -> MISSED
    }
}

/**
 * The backdrop: time inside a focus block that something was watching, which
 * the solid bar in front of it is the worked part of. Grey rather than a
 * paler green, because it is not a weaker version of having met the goal, it
 * is a different fact.
 */
private val BACKDROP = Color(0x22FFFFFF)

/** The smallest bar a day with any work at all gets, in dp. */
private val MIN_VISIBLE = 2.dp

/** The chart's own height. Tall enough that a tenth of the goal is visible. */
private val CHART_HEIGHT = 170.dp

/**
 * Two letters for the weekday.
 *
 * Two rather than one. A single letter gives T for Tuesday and Thursday and S
 * for Saturday and Sunday, so four of the seven labels on a week's chart are
 * ambiguous, which is most of them.
 */
fun weekdayLabel(dayStartWallMs: Long): String =
    Instant.ofEpochMilli(dayStartWallMs)
        .atZone(ZoneId.systemDefault())
        .dayOfWeek
        .getDisplayName(TextStyle.SHORT, Locale.getDefault())
        .take(2)

/** The day of the month. */
fun dateLabel(dayStartWallMs: Long): String =
    Instant.ofEpochMilli(dayStartWallMs)
        .atZone(ZoneId.systemDefault())
        .dayOfMonth
        .toString()

/**
 * A label under each bar for a week, three for a month.
 *
 * Thirty labels across a phone is about eleven dp each, which is not a label,
 * it is a smear. The first, the middle and today are enough to place a bar:
 * the bars are in order and one day apart, so the rest can be counted.
 */
fun chartLabels(bars: List<DayBar>): List<String> {
    if (bars.isEmpty()) return emptyList()
    if (bars.size <= WEEK_DAYS) return bars.map { weekdayLabel(it.dayStartWallMs) }
    val shown = setOf(0, bars.size / 2, bars.size - 1)
    return bars.mapIndexed { index, bar ->
        if (index in shown) dateLabel(bar.dayStartWallMs) else ""
    }
}

/** The whole thing as a dialog, which is how the Timer tab opens it. */
@Composable
fun HistoryDialog(onClose: () -> Unit) {
    Dialog(
        onDismissRequest = onClose,
        // The default caps a dialog at a width that leaves thirty bars in a
        // column an inch wide. This is a screen, not a prompt.
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(modifier = Modifier.fillMaxSize()) { HistoryScreen(onClose = onClose) }
    }
}

@Composable
fun HistoryScreen(onClose: () -> Unit) {
    val context = LocalContext.current
    val store = remember { Graph.store(context) }
    val day by store.day.collectAsStateWithLifecycle(Day())
    val records by store.activityRecords.collectAsStateWithLifecycle(emptyList())
    val dayStart by rememberDayStart()

    var daysShown by remember { mutableStateOf(WEEK_DAYS) }
    var remote by remember { mutableStateOf<HistoryReport?>(null) }
    var asking by remember { mutableStateOf(true) }

    // Once, when the screen opens. Not on a poll: the chart changes once a
    // day, and the screen is open for a few seconds.
    LaunchedEffect(Unit) {
        remote = historyFromPc(store.pairingNow(), System.currentTimeMillis())
        asking = false
    }

    val starts = remember(dayStart, daysShown) { window(dayStart, daysShown) }
    val history = remember(remote, records, starts, day.dailyMinutes) {
        chartToDraw(
            remote = remote,
            ownRecords = records,
            dayStarts = starts,
            ownDailyMinutes = day.dailyMinutes,
            nowWallMs = System.currentTimeMillis(),
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = history.describeTotal(),
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = onClose) {
                Text(stringResource(R.string.history_close))
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = daysShown == WEEK_DAYS,
                onClick = { daysShown = WEEK_DAYS },
                label = { Text(stringResource(R.string.history_range_week)) },
            )
            FilterChip(
                selected = daysShown == MONTH_DAYS,
                onClick = { daysShown = MONTH_DAYS },
                label = { Text(stringResource(R.string.history_range_month)) },
            )
        }

        if (history.goalMs <= 0L) {
            Text(
                text = stringResource(R.string.history_no_goal),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            HistoryChart(
                history = history,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(CHART_HEIGHT),
            )
            ChartLabels(history.bars)
            Text(
                text = stringResource(R.string.history_goal_line, formatWorked(history.goalMs)),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            // A bar means two things now, so one line says which is which.
            Text(
                text = stringResource(R.string.history_backdrop_line),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.outline,
            )
        }

        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            for (line in listOf(
                stringResource(R.string.history_best_day, formatWorked(history.bestMs)),
                history.describeAverage(),
                history.describeGoal(),
                history.describeStreak(),
                history.describeWeek(),
                history.describeEffort(),
            )) {
                Text(
                    text = line,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        // Which device these hours were counted on. Said plainly, because the
        // laptop's figure and this phone's are different numbers and a chart
        // that does not say which one it drew is a chart you cannot act on.
        Text(
            text = when {
                asking -> stringResource(R.string.history_asking)
                remote != null -> stringResource(R.string.history_from_pc)
                else -> stringResource(R.string.history_from_phone)
            },
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.outline,
        )
    }
}

@Composable
private fun HistoryChart(history: StudyHistory, modifier: Modifier = Modifier) {
    val baseline = MaterialTheme.colorScheme.outlineVariant
    val goalLine = MaterialTheme.colorScheme.onSurfaceVariant
    Canvas(modifier = modifier) {
        val count = history.bars.size
        if (count == 0 || history.goalMs <= 0L) return@Canvas

        val floor = size.height
        val slot = size.width / count
        val barWidth = max(2f, slot * 0.7f)
        val minVisible = MIN_VISIBLE.toPx()

        drawLine(
            color = baseline,
            start = Offset(0f, floor),
            end = Offset(size.width, floor),
            strokeWidth = 1f,
        )

        history.bars.forEachIndexed { index, bar ->
            val left = slot * index + (slot - barWidth) / 2f
            val corner = CornerRadius(min(3f, barWidth / 2f))

            // The backdrop first, so the worked bar sits in front of it and
            // the part that shows above is exactly the part you sat through
            // without working.
            var sat = (floor * bar.watchedHeight(history.scaleMs)).toFloat()
            if (bar.watchedMs > 0L) sat = max(sat, minVisible)
            if (sat > 0f) {
                drawRoundRect(
                    color = BACKDROP,
                    topLeft = Offset(left, floor - sat),
                    size = Size(barWidth, sat),
                    cornerRadius = corner,
                )
            }

            // height, not share: share is worked over the goal and caps at
            // the goal, which would draw an eight hour day and a six hour one
            // at the same height and make the target line decoration.
            var tall = (floor * bar.height(history.scaleMs)).toFloat()
            if (bar.workedMs > 0L) tall = max(tall, minVisible)
            if (tall <= 0f) return@forEachIndexed
            drawRoundRect(
                color = DayColours.of(bar.state),
                topLeft = Offset(left, floor - tall),
                size = Size(barWidth, tall),
                cornerRadius = corner,
            )
        }

        // Last, so it sits over the bars: the line is the thing being compared
        // against and a bar drawn on top of it hides exactly the comparison.
        val goalY = floor - floor * history.goalHeight.toFloat()
        val dash = 4.dp.toPx()
        drawLine(
            color = goalLine,
            start = Offset(0f, goalY),
            end = Offset(size.width, goalY),
            strokeWidth = 1.dp.toPx(),
            pathEffect = PathEffect.dashPathEffect(floatArrayOf(dash, dash), 0f),
        )
    }
}

@Composable
private fun ChartLabels(bars: List<DayBar>) {
    val labels = remember(bars) { chartLabels(bars) }
    Row(modifier = Modifier.fillMaxWidth()) {
        for (label in labels) {
            Box(modifier = Modifier.weight(1f)) {
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.outline,
                    textAlign = TextAlign.Center,
                    maxLines = 1,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}
