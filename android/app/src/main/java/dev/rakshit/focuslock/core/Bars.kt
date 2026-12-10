package dev.rakshit.focuslock.core

/**
 * What the progress bars should say, as pure values.
 *
 * A mirror of the bar half of desktop/focus/core/display.py, for the same
 * reason the rest of core/ exists: deciding what to show needs no toolkit, no
 * screen and no clock, so it is a function over values with a test, and the
 * only thing left in the Compose file is drawing.
 *
 * It also means the two devices cannot disagree about what a bar means. The
 * wording is deliberately identical, because a figure that reads one way on
 * the laptop and another on the phone is two facts, not one.
 */

/** What a bar is doing, named rather than coloured, so the theme owns the palette. */
enum class BarState { DAY, CURRENT, DONE, NEXT, OPEN, UNKNOWN, STARVED }

/** One progress bar: a name, the figures around it, and how full it is. */
data class BarRow(
    val label: String,
    val detail: String,
    val fraction: Double,
    val state: BarState,
    /** "5 h 59 min left", or empty when there is nothing left to say. */
    val remaining: String = "",
    /**
     * False when nothing reported, so the percentages read "?" rather than
     * 0.00%. Zero and unknown are different claims and a bar showing 0.00%
     * for both would be making the wrong one.
     */
    val measured: Boolean = true,
) {
    val donePercent: String
        get() = if (measured) "%.2f%%".format(fraction * 100) else "?"

    val leftPercent: String
        get() = if (measured) "%.2f%%".format((1 - fraction) * 100) else "?"

    /**
     * False for a task with no time in the day, which has no percentage.
     *
     * Not the same as [measured]. Unknown means a figure exists and nothing
     * reported it, so "?" is the honest mark. This means there is no figure
     * to report: nothing divided by nothing is not a percentage, and the
     * screen should draw the space rather than fill it with a number.
     */
    val showsPercent: Boolean get() = state != BarState.STARVED
}

/**
 * The day's bar and one per task, plus why the task bars may be empty.
 *
 * The note is the point of this type. Task bars at zero have two completely
 * different causes, and a board that could not tell them apart would make the
 * honest one look like the broken one.
 */
data class BarBoard(
    val day: BarRow,
    val tasks: List<BarRow> = emptyList(),
    val note: String = "",
)

/**
 * Every bar to draw, from the day and whatever the PC last reported.
 *
 * The day bar counts all the time worked, whether or not a task claimed it,
 * because the question it answers is "have I done my six hours" and time at
 * the desk on something unrecognised was still time at the desk. The task
 * bars count only time a task claimed. That is a deliberate inconsistency and
 * the reason the two can disagree.
 *
 * [progress] is null when the PC sent nothing, sent something unreadable, or
 * sent something too old to believe. All three mean the figure is unknown,
 * which is why they are one argument and not three.
 *
 * [chosen] is the task the hours are currently going to, which marks one bar
 * as live. It defaults to whatever the report carried, so a PC that is tracking
 * marks the same bar here as it does on its own screen, and this phone's own
 * choice overrides it when it has made one.
 */
fun barsFor(
    day: Day,
    progress: ReportedProgress?,
    chosen: String = progress?.chosen.orEmpty(),
): BarBoard {
    val workedToday = (progress?.workedMs ?: 0L).coerceAtLeast(0L)
    val times = progress?.byTask ?: emptyMap()
    val known = progress != null

    if (day.tasks.isEmpty()) {
        return BarBoard(
            day = BarRow(
                label = "Today",
                detail = formatWorked(workedToday),
                fraction = 0.0,
                state = BarState.UNKNOWN,
                measured = false,
            ),
            note = "No tasks set, so there is nothing to divide the day into.",
        )
    }

    val total = day.totalMs
    val dayLeft = (total - workedToday).coerceAtLeast(0L)
    val dayRow = BarRow(
        label = "Today",
        detail = "${formatWorked(workedToday)} / ${formatWorked(total)}",
        fraction = if (total > 0L) minOf(1.0, workedToday.toDouble() / total) else 0.0,
        state = if (known) BarState.DAY else BarState.UNKNOWN,
        remaining = if (dayLeft > 0L) "${formatWorked(dayLeft)} left" else "done",
        measured = known,
    )

    val rows = progressFor(day, times)
    val nextUp = behind(rows)
    val attributed = times.values.sumOf { maxOf(0L, it) }

    val live = chosen.trim()
    val bars = rows.map { row ->
        when {
            !known -> BarRow(
                label = row.name,
                detail = "? / ${formatWorked(row.allocatedMs)}",
                fraction = 0.0,
                state = BarState.UNKNOWN,
                measured = false,
            )
            // Crowded out by the tasks above it, and tested before everything
            // else that the PC's report could colour. A task with no time in
            // the day is not finished and not in progress, and the blue "this
            // is where the next second goes" beside "0s / 0s" was the exact
            // nonsense this is here to stop. It sits below the unknown branch
            // only because that branch means the report itself is missing,
            // which the laptop's mirror of this has no equivalent of.
            row.starved -> BarRow(
                label = row.name,
                detail = if (row.workedMs <= 0L) {
                    "no time in the day"
                } else {
                    "${formatWorked(row.workedMs)}, not in the day"
                },
                fraction = 0.0,
                state = BarState.STARVED,
            )
            // Where the next second is going. It beats both "done" and the
            // suggestion, because what is actually happening is more use than
            // what was planned, and seeing it is how you catch having left the
            // choice on the wrong task.
            row.name == live -> BarRow(
                label = row.name,
                detail = "${formatWorked(row.workedMs)} / ${formatWorked(row.allocatedMs)}",
                fraction = row.fraction,
                state = BarState.CURRENT,
                remaining = if (row.done) "done" else "${formatWorked(row.remainingMs)} left",
            )
            // Worked, and nothing says on what. Drawn as unknown rather than as
            // nothing done, because the first is a setup problem and the second
            // would be an accusation. Only when nothing is selected: a task
            // picked a minute ago has earned nothing yet and that is an honest
            // zero, not an unknown.
            live.isEmpty() && attributed <= 0L && workedToday > 0L -> BarRow(
                label = row.name,
                detail = "? / ${formatWorked(row.allocatedMs)}",
                fraction = 0.0,
                state = BarState.UNKNOWN,
                measured = false,
            )
            row.done -> BarRow(
                label = row.name,
                detail = "done",
                fraction = row.fraction,
                state = BarState.DONE,
                remaining = "done",
            )
            else -> BarRow(
                label = row.name,
                detail = "${formatWorked(row.workedMs)} / ${formatWorked(row.allocatedMs)}",
                fraction = row.fraction,
                state = if (nextUp?.name == row.name) BarState.NEXT else BarState.OPEN,
                remaining = "${formatWorked(row.remainingMs)} left",
            )
        }
    }

    val note = when {
        !known -> "The PC has not reported any hours yet."
        live.isEmpty() && attributed <= 0L && workedToday > 0L ->
            "No task is selected, so the time is counted but not claimed. Pick one below."
        attributed <= 0L && workedToday > 0L ->
            "Nothing claimed any time yet. The day bar above is real."
        workedToday > attributed && attributed > 0L ->
            "${formatWorked(workedToday - attributed)} worked on nothing recognised."
        else -> ""
    }

    return BarBoard(day = dayRow, tasks = bars, note = note)
}
