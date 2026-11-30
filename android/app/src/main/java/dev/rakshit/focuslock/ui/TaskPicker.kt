package dev.rakshit.focuslock.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import dev.rakshit.focuslock.core.Choice
import dev.rakshit.focuslock.core.Day
import dev.rakshit.focuslock.core.formatSpan

/**
 * Which task the next hour is going to, picked here as well as on the laptop.
 *
 * Selecting is here; adding is not. A task is a name and a list of sites, and
 * the sites are the blocking rule the PC enforces, so the list is the PC's to
 * own and this is a picker rather than an editor. The hint says so instead of
 * pretending otherwise.
 *
 * Deliberately the same rows as the laptop's: the priority number, the name,
 * and the hours that priority earns, with None last and labelled as a choice
 * rather than drawn as the default. Reading the same two lines on both screens
 * is the whole point of the phone looking like this.
 */
@Composable
fun TaskPicker(
    day: Day,
    choice: Choice,
    chosenName: String,
    enabled: Boolean,
    onPick: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(
            text = "Working on",
            style = MaterialTheme.typography.titleSmall,
        )

        if (day.tasks.isEmpty()) {
            Text(
                text = "No tasks yet. Add them on your PC, in ~/.config/focus/allowlist.json",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            return@Column
        }

        val allocations = day.allocations()
        day.tasks.forEachIndexed { index, task ->
            PickRow(
                lead = "${index + 1}.",
                title = task.name,
                trail = formatSpan(allocations[index]),
                selected = choice == Choice.TASK && chosenName == task.name,
                enabled = enabled,
                onClick = { onPick(task.name) },
            )
        }
        PickRow(
            // No marker, because None has no priority. The empty column keeps
            // the name aligned with the tasks above it and says the right
            // thing: a row like the others, unnumbered because it is not one
            // of them.
            lead = "",
            title = "None",
            trail = "claims no time",
            // On only when None was actually chosen. Having it on whenever no
            // task was made "no task" look like a selection, and let a session
            // start without anyone having decided anything.
            selected = choice == Choice.NONE,
            enabled = enabled,
            onClick = { onPick("") },
        )
    }
}

/**
 * One row, selected or not.
 *
 * A filled button for the chosen one and an outlined one for the rest, rather
 * than a radio list, because the row is also the thing you tap and a target
 * the width of the card is easier to hit than a circle.
 */
@Composable
private fun PickRow(
    lead: String,
    title: String,
    trail: String,
    selected: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val content: @Composable () -> Unit = {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = lead,
                style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.width(28.dp),
            )
            Text(
                text = title,
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = true),
            )
            Text(
                text = trail,
                style = MaterialTheme.typography.labelMedium,
                modifier = Modifier.padding(start = 8.dp),
            )
        }
    }

    if (selected) {
        FilledTonalButton(
            onClick = onClick,
            enabled = enabled,
            modifier = Modifier.fillMaxWidth(),
            content = { content() },
        )
    } else {
        OutlinedButton(
            onClick = onClick,
            enabled = enabled,
            modifier = Modifier.fillMaxWidth(),
            content = { content() },
        )
    }
}
