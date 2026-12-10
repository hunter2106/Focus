package dev.rakshit.focuslock.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.rakshit.focuslock.core.BarBoard
import dev.rakshit.focuslock.core.BarRow
import dev.rakshit.focuslock.core.BarState

/**
 * Drawing the day's bars. Decides nothing.
 *
 * Every string here comes from core/Bars.kt, which is tested against the same
 * fixture the PC is, so the two devices cannot word one figure two ways. That
 * is also why none of this text goes through stringResource: it is not the
 * phone's wording to choose, it is a shared fact, and a translation applied on
 * one device and not the other would quietly break the thing the fixture
 * exists to protect. Task names are the user's own and are never translated
 * either.
 */

@Composable
private fun barColour(state: BarState): Color = when (state) {
    // Named states in the core, colours here, so the palette stays with the
    // theme and the meaning stays with the arithmetic.
    BarState.DAY -> MaterialTheme.colorScheme.primary
    BarState.CURRENT -> MaterialTheme.colorScheme.tertiary
    BarState.DONE -> MaterialTheme.colorScheme.primary
    BarState.NEXT -> MaterialTheme.colorScheme.secondary
    BarState.OPEN -> MaterialTheme.colorScheme.outline
    // Washed out, so an unknown figure can never be mistaken for a real zero.
    BarState.UNKNOWN -> MaterialTheme.colorScheme.outlineVariant
    // Never drawn, because a starved row has no bar. Here so that the when
    // stays exhaustive and a future state cannot be added without a colour.
    BarState.STARVED -> MaterialTheme.colorScheme.error
}

@Composable
fun TaskBar(row: BarRow, modifier: Modifier = Modifier) {
    Column(modifier = modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = row.label,
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = true),
            )
            Text(
                text = row.detail,
                style = MaterialTheme.typography.bodySmall,
                color = if (row.state == BarState.STARVED) {
                    MaterialTheme.colorScheme.error
                } else {
                    Color.Unspecified
                },
                modifier = Modifier.padding(start = 8.dp),
            )
        }

        // No bar and no percentages for a task with no time in the day:
        // nothing divided by nothing. An empty trough reads as "none of it
        // done" when the truth is "there was never any of it to do".
        if (row.showsPercent) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(top = 3.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = row.donePercent,
                    style = MaterialTheme.typography.labelSmall,
                    modifier = Modifier.width(56.dp),
                )
                LinearProgressIndicator(
                    progress = { row.fraction.toFloat() },
                    color = barColour(row.state),
                    modifier = Modifier.weight(1f, fill = true),
                )
                Text(
                    text = row.leftPercent,
                    style = MaterialTheme.typography.labelSmall,
                    modifier = Modifier.width(56.dp),
                )
            }
        }

        if (row.remaining.isNotBlank()) {
            Text(
                text = row.remaining,
                style = MaterialTheme.typography.labelSmall,
                modifier = Modifier.fillMaxWidth().padding(top = 1.dp),
            )
        }
    }
}

@Composable
fun TaskBars(board: BarBoard, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        TaskBar(board.day)
        board.tasks.forEach { TaskBar(it) }
        if (board.note.isNotBlank()) {
            Text(text = board.note, style = MaterialTheme.typography.labelSmall)
        }
    }
}
