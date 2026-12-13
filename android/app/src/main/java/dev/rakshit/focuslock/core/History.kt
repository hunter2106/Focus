package dev.rakshit.focuslock.core

/**
 * What the last few weeks of work add up to, as one bar per day.
 *
 * This is a deliberate mirror of desktop/focus/core/history.py. Both devices
 * draw the same chart from the same records, so the arithmetic is written
 * twice and tested once: tools/write_history.py generates history.json from
 * the Python, and HistoryTest reads it back here. If you change the numbers in
 * one place, change them in the other in the same commit and regenerate, or
 * the two devices will disagree about how long your week was.
 *
 * Everything here is pure. Nothing asks what day it is.
 *
 * That is what keeps the fixture honest. Bucketing a timestamp into a day
 * needs a timezone, the phone is in IST and CI runs in UTC, so a fixture built
 * from local midnights would pass on one machine and fail on the other for no
 * visible reason. The day boundaries are an argument, handed in by the caller
 * that already knows the zone.
 *
 * The goal is one number. The chart wants a line at six hours and three
 * colours whose edges are six hours and three, and three is not a second
 * setting: it is half the first. Written down twice, a changed budget would
 * move the line without moving the colour under it and nothing would complain.
 * So the scale derives from dailyMinutes, which already exists and already
 * defaults to 360.
 */

/** One day, in milliseconds. */
const val DAY_MS = 86_400_000L

/**
 * The share of the goal separating a day worth calling partial from one that
 * got away. Half, which is where the asked-for three hours falls out of a six
 * hour goal, rather than a second number to keep in step with the first.
 */
const val PARTIAL_SHARE = 0.5

/** The default window, and the longer view behind it. */
const val WEEK_DAYS = 7
const val MONTH_DAYS = 30

/**
 * How one day went against the goal.
 *
 * Three states rather than a number, because the colour is a conclusion and
 * the UI should not be the thing that draws it. Each device maps these to its
 * own palette, which is the only part allowed to differ.
 */
enum class DayState(val wire: String) {
    MET("met"),
    PARTIAL("partial"),
    MISSED("missed"),
    ;

    companion object {
        fun from(wire: String): DayState =
            entries.firstOrNull { it.wire == wire } ?: MISSED
    }
}

/**
 * Which state a day's work falls in.
 *
 * A goal of zero or less would make every day met by division, so it is read
 * as "no goal set" and nothing is ever met: a chart claiming you hit a target
 * you never set is worse than one that says nothing.
 */
fun stateFor(
    workedMs: Long,
    goalMs: Long,
    partialShare: Double = PARTIAL_SHARE,
): DayState {
    if (goalMs <= 0L) return DayState.MISSED
    if (workedMs >= goalMs) return DayState.MET
    if (workedMs >= goalMs * partialShare) return DayState.PARTIAL
    return DayState.MISSED
}

/**
 * One day's bar.
 *
 * workedMs is the part of the day your last input was under fifteen seconds
 * ago. watchedMs is the part something was actually looking, which is not
 * the same as the part of the day that passed: a focus block the tracker
 * never saw is neither worked nor watched, because nothing was there to have
 * an opinion.
 *
 * The gap between them is the day's sitting without working, and it is the
 * one figure the chart could not show before: a bar could say you did three
 * hours and not whether that took three hours or eight.
 */
data class DayBar(
    val dayStartWallMs: Long,
    val workedMs: Long = 0L,
    val watchedMs: Long = 0L,
    val goalMs: Long = 0L,
) {
    val state: DayState get() = stateFor(workedMs, goalMs)

    /**
     * Worked over the goal, clamped into zero to one, for a bar's height.
     *
     * Clamped because a ten hour day against a six hour goal is a full bar and
     * not one that overflows the chart. The figure itself is still in workedMs
     * for anyone who wants to say "ten hours".
     */
    val share: Double
        get() = if (goalMs <= 0L) 0.0 else (workedMs.toDouble() / goalMs).coerceIn(0.0, 1.0)

    val met: Boolean get() = state == DayState.MET

    /**
     * How tall to draw this bar, as a fraction of the plot, against a scale
     * the whole chart shares.
     *
     * Separate from share, which is worked over the goal and is clamped,
     * because the two answer different questions. share is "how much of the
     * goal is done" and a twelve hour day is all of it. This is "how tall on
     * this chart", and a twelve hour day has to be visibly taller than a six
     * hour one or the target line is decoration: the first drawing capped
     * every bar at the goal and an eight hour day was indistinguishable from
     * a six hour one.
     */
    fun height(scaleMs: Long): Double {
        if (scaleMs <= 0L) return 0.0
        return (workedMs.toDouble() / scaleMs).coerceIn(0.0, 1.0)
    }

    /**
     * Watched and not working: sat in a focus block, doing nothing.
     *
     * Clamped at zero rather than allowed to go negative. The two figures are
     * credited from the same span so worked can never exceed watched by
     * arithmetic, but they survive a round trip through a file and a wire,
     * and a negative gap drawn on a chart is a bar growing downwards.
     */
    val idleMs: Long get() = maxOf(0L, watchedMs - workedMs)

    /**
     * What share of the watched time was worked, as a whole percent.
     *
     * Null, not zero, when nothing was watched. A day the tracker never saw
     * is not a day you idled through, and the two have to look different or
     * a week with the timer closed reads as a week of sitting still.
     *
     * A percent rather than a fraction, and rounded here rather than at each
     * chart, because this figure is read out in words that both devices have
     * to word identically. Half up, written out, because Python rounds half
     * to even and Java rounds half up, and a figure that differs by one
     * between the two devices on exactly the days it lands on a half is the
     * worst kind of bug to go looking for.
     */
    val effectivePercent: Int?
        get() {
            if (watchedMs <= 0L) return null
            val share = (workedMs.toDouble() / watchedMs).coerceIn(0.0, 1.0)
            return (share * 100 + 0.5).toInt()
        }

    /**
     * How tall to draw the backdrop, on the same scale as the bar itself.
     *
     * Same clamp as height() because it is the same question asked of the
     * other figure, and it has to share the scale or the backdrop and the bar
     * in front of it would be two charts drawn on top of each other.
     */
    fun watchedHeight(scaleMs: Long): Double {
        if (scaleMs <= 0L) return 0.0
        return (watchedMs.toDouble() / scaleMs).coerceIn(0.0, 1.0)
    }

    val worked: String get() = formatWorked(workedMs)
}

/**
 * The day starts the chart covers, oldest first, ending on the newest.
 *
 * Stepping by a fixed day is correct wherever the clocks do not move, which is
 * true of IST and of every zone this project runs in. It is written here
 * rather than left to the caller so both devices step identically: a phone
 * building its sequence from a calendar and a laptop subtracting a day would
 * disagree twice a year, and the disagreement would look like lost work rather
 * than like a timezone.
 */
fun window(newestDayStartMs: Long, days: Int): List<Long> {
    val count = maxOf(1, days)
    return (0 until count).map { index -> newestDayStartMs - (count - 1 - index) * DAY_MS }
}

/**
 * One bar per day in dayStarts, in that order.
 *
 * A day with no work gets a bar of zero rather than being left out. Skipping
 * it would close the gap, so a week with Tuesday missing would read as six
 * consecutive days and the streak counted from it would be a lie. The gap is
 * the information.
 */
fun barsFor(
    records: Iterable<ActivityRecord>,
    dayStarts: List<Long>,
    goalMs: Long,
): List<DayBar> {
    if (dayStarts.isEmpty()) return emptyList()
    val worked = LongArray(dayStarts.size)
    val watched = LongArray(dayStarts.size)
    val oldest = dayStarts.first()
    // The last day runs to the end of its own day, not to the next start in
    // the sequence, so today's work counts on a sequence ending today.
    val newestEnd = dayStarts.last() + DAY_MS

    for (record in records) {
        val at = record.startWallMs
        if (at < oldest || at >= newestEnd) continue
        // Integer arithmetic rather than a search: the sequence is contiguous
        // and a day apart, which window() guarantees and a caller passing its
        // own calendar days also satisfies.
        val index = ((at - oldest) / DAY_MS).toInt()
        if (index < 0 || index >= dayStarts.size) continue
        worked[index] += maxOf(0L, record.workedMs)
        watched[index] += maxOf(0L, record.watchedMs)
    }

    return dayStarts.mapIndexed { index, start ->
        DayBar(
            dayStartWallMs = start,
            workedMs = worked[index],
            watchedMs = watched[index],
            goalMs = goalMs,
        )
    }
}

/**
 * How many days up to now have met the goal, counting back.
 *
 * The last bar is the day in progress, and a day in progress has almost never
 * met the goal yet. Counting it as a miss would show a streak of zero every
 * morning and reset a run of good days at midnight, which is the opposite of
 * what a streak is for. So an unmet last day is passed over and the count
 * starts from the day before it.
 *
 * Passed over, not forgiven: a day before the last one that did not meet the
 * goal ends the streak, and once the last day does meet it, it joins.
 */
fun currentStreak(bars: List<DayBar>): Int {
    if (bars.isEmpty()) return 0
    var index = bars.size - 1
    if (!bars[index].met) index -= 1
    var count = 0
    while (index >= 0 && bars[index].met) {
        count += 1
        index -= 1
    }
    return count
}

/** The longest run of days that met the goal anywhere in the window. */
fun longestStreak(bars: List<DayBar>): Int {
    var best = 0
    var run = 0
    for (bar in bars) {
        run = if (bar.met) run + 1 else 0
        best = maxOf(best, run)
    }
    return best
}

/**
 * The whole chart: the bars, and the figures beside them.
 *
 * Every figure is derived rather than stored, for the same reason the phase is
 * derived from the plan in FocusPlan.kt: two devices each keeping their own
 * copy of a total will eventually disagree, and nothing can say which is right.
 */
data class StudyHistory(
    val bars: List<DayBar>,
    val goalMs: Long,
) {
    val days: Int get() = bars.size

    val totalMs: Long get() = bars.sumOf { it.workedMs }

    val watchedMs: Long get() = bars.sumOf { it.watchedMs }

    /**
     * Worked per day across the window, counting the days you did nothing.
     *
     * Counting them is the point. An average over only the days you worked
     * answers "how long is a working day", which flatters a week with four
     * days off in it; this answers "how much am I getting done", which is what
     * a six hour goal is about.
     */
    /**
     * Sitting without working, summed day by day rather than in total.
     *
     * Day by day because each day's gap is clamped at zero on its own. A
     * total of totals would let one day where worked somehow exceeded
     * watched quietly pay for another day's idling.
     */
    val idleMs: Long get() = bars.sumOf { it.idleMs }

    /** The longest watched day, which is what the backdrop has to fit. */
    val busiestMs: Long get() = bars.maxOfOrNull { it.watchedMs } ?: 0L

    /** The window's worked share of its watched time. See DayBar's. */
    val effectivePercent: Int?
        get() {
            if (watchedMs <= 0L) return null
            val share = (totalMs.toDouble() / watchedMs).coerceIn(0.0, 1.0)
            return (share * 100 + 0.5).toInt()
        }

    val averageMs: Long get() = if (bars.isEmpty()) 0L else totalMs / days

    /**
     * The same rate stated per week, which is what "average weekly" means.
     *
     * Scaled from the total rather than from the daily average, which is not
     * the same sum once the division rounds. Seven times a floored daily
     * figure reported "17 h 59 min a week" beside a total of "18 h" for a
     * window of exactly seven days, and two figures that must be equal
     * differing by a minute gets looked at for an hour before anyone believes
     * it is rounding.
     */
    val weeklyAverageMs: Long
        get() = if (bars.isEmpty()) 0L else totalMs * WEEK_DAYS / days

    /** The last seven days of the window, or all of it if it is shorter. */
    val weekMs: Long get() = bars.takeLast(WEEK_DAYS).sumOf { it.workedMs }

    /**
     * The seven days before those, or zero when the window does not hold them.
     * Zero rather than a short sum: comparing this week against four days of
     * last week reports a fall that did not happen.
     */
    val previousWeekMs: Long
        get() {
            if (days < 2 * WEEK_DAYS) return 0L
            return bars.subList(days - 2 * WEEK_DAYS, days - WEEK_DAYS).sumOf { it.workedMs }
        }

    /** This week against last, positive for better. Zero when unknown. */
    val weekChangeMs: Long
        get() = if (previousWeekMs <= 0L) 0L else weekMs - previousWeekMs

    /**
     * What the top of the chart is worth.
     *
     * The goal, or the best day if you beat it, plus a tenth so the tallest
     * bar does not touch the ceiling. Decided here rather than in each chart
     * because two devices scaling the same records differently would draw the
     * same fortnight as two different shapes, which is the thing this file
     * exists to prevent.
     *
     * Never zero: a chart with no goal and no work still has to divide by
     * something, and every bar in it is zero anyway.
     *
     * The busiest watched day counts towards the top as well as the best
     * worked one, because the backdrop is drawn on this scale too and a
     * backdrop taller than the ceiling is clipped flat, which reads as a
     * short day rather than as a long one.
     */
    val scaleMs: Long
        get() {
            val top = maxOf(goalMs, bestMs, busiestMs)
            if (top <= 0L) return 1L
            return top + top / 10
        }

    /** Where the dotted line sits, as a fraction of the plot. */
    val goalHeight: Double
        get() = if (scaleMs <= 0L) 0.0 else (goalMs.toDouble() / scaleMs).coerceIn(0.0, 1.0)

    val daysMet: Int get() = bars.count { it.met }

    val bestMs: Long get() = bars.maxOfOrNull { it.workedMs } ?: 0L

    val streak: Int get() = currentStreak(bars)

    val bestStreak: Int get() = longestStreak(bars)

    fun describeTotal(): String {
        if (bars.isEmpty()) return "Nothing tracked yet"
        return "${formatWorked(totalMs)} over $days days"
    }

    fun describeAverage(): String =
        "${formatWorked(averageMs)} a day · ${formatWorked(weeklyAverageMs)} a week"

    /**
     * How often the goal was met, worded so one day is not "1 days".
     *
     * The goal is named rather than assumed, because the reader is being told
     * how they did against a number they set and may have changed since.
     */
    fun describeGoal(): String {
        if (bars.isEmpty()) {
            return if (goalMs <= 0L) "No goal set" else "Goal ${formatWorked(goalMs)}"
        }
        val dayWord = if (daysMet == 1) "day" else "days"
        return "Goal met $daysMet of $days $dayWord"
    }

    fun describeStreak(): String {
        if (streak <= 0) {
            if (bestStreak <= 0) return "No streak yet"
            return "No streak · best $bestStreak"
        }
        val dayWord = if (streak == 1) "day" else "days"
        if (bestStreak > streak) return "$streak $dayWord running · best $bestStreak"
        return "$streak $dayWord running"
    }

    /**
     * This week against last, or just this week when there is no last.
     *
     * Said in words rather than as a signed number, because a bare "-2h 10m"
     * beside a figure is read as the figure being negative about a third of
     * the time, which is a bug report waiting to happen.
     */
    /**
     * The sitting against the working, which is the point of the backdrop.
     *
     * Worded as the share first and the waste second, because the share is
     * the figure you watch move and the waste is the one that stings. Says
     * "in focus blocks" rather than "today", and that qualifier is load
     * bearing: watched time is only ever credited inside a focus phase, so
     * this is not a claim about the hours of your day, it is a claim about
     * the hours you told the timer you were working.
     */
    fun describeEffort(): String {
        val percent = effectivePercent ?: return "Nothing watched yet"
        // "0s idle" is a true sentence nobody wants to read.
        if (idleMs <= 0L) return "$percent% effective"
        return "$percent% effective · ${formatWorked(idleMs)} idle in focus blocks"
    }

    fun describeWeek(): String {
        val thisWeek = formatWorked(weekMs)
        val change = weekChangeMs
        if (change == 0L) return "$thisWeek this week"
        val direction = if (change > 0L) "up" else "down"
        return "$thisWeek this week · $direction ${formatWorked(kotlin.math.abs(change))}"
    }
}

/**
 * The chart for a window of days.
 *
 * dailyMinutes goes through the same clamp the rest of the project uses, so a
 * goal edited to nonsense cannot produce a chart whose colours mean nothing.
 */
fun historyFor(
    records: Iterable<ActivityRecord>,
    dayStarts: List<Long>,
    dailyMinutes: Int,
): StudyHistory {
    val goalMs = clampDailyMinutes(dailyMinutes) * MINUTE_MS
    return StudyHistory(
        bars = barsFor(records, dayStarts, goalMs),
        goalMs = goalMs,
    )
}

/**
 * One day's figures as one device tells another.
 *
 * Mirrors DayTotal in desktop/focus/core/history.py. The chart is drawn from
 * records, but records are sessions and there can be two hundred of them. A
 * day total is the same information at the resolution the chart uses, and it
 * carries no task breakdown because the chart does not draw one.
 */
data class DayTotal(
    val dayStartWallMs: Long,
    val workedMs: Long = 0L,
    val watchedMs: Long = 0L,
)

/**
 * How long a sent chart stays worth drawing.
 *
 * Much longer than a progress report's two minutes, and deliberately. That one
 * is a figure for today which is wrong the moment it is stale; this is a chart
 * of whole days, which does not go wrong in ten minutes. The only thing on the
 * other side of the test is this phone's own records, which cover less, so
 * preferring a slightly old laptop answer is preferring the better one.
 */
const val HISTORY_STALE_MS = 600_000L

/**
 * The chart as the laptop sent it: the days, and the goal to judge them by.
 *
 * The goal travels with the days so the details screen is one request and
 * cannot draw bars against a goal read at a different moment than the bars.
 */
data class HistoryReport(
    val days: List<DayTotal> = emptyList(),
    val dailyMinutes: Int = 0,
    val receivedWallMs: Long = 0L,
) {
    /** Whether this is still worth drawing. From the future counts as not. */
    fun fresh(nowWallMs: Long, staleMs: Long = HISTORY_STALE_MS): Boolean {
        val age = nowWallMs - receivedWallMs
        return age in 0..staleMs
    }

    /** The chart this report draws, over the days the screen asks for. */
    fun chart(dayStarts: List<Long>): StudyHistory =
        historyFromTotals(days, dayStarts, dailyMinutes)
}

/**
 * Day totals off the wire, oldest first, or nothing.
 *
 * Unreadable rows are dropped rather than failing the whole list, for the same
 * reason the tab list drops a bad tab: a chart missing a day is worth more
 * than no chart, and an older or newer build sending a row this one cannot
 * read should cost that row and nothing else.
 *
 * Sorted here rather than trusted, because every figure downstream assumes
 * oldest first and nothing on the wire enforces it.
 */
fun parseDayTotals(raw: org.json.JSONArray?): List<DayTotal> {
    if (raw == null) return emptyList()
    val found = mutableListOf<DayTotal>()
    for (i in 0 until minOf(raw.length(), MONTH_DAYS * 2)) {
        val row = raw.optJSONObject(i) ?: continue
        if (!row.has("day_start_wall_ms")) continue
        found.add(
            DayTotal(
                dayStartWallMs = row.optLong("day_start_wall_ms"),
                workedMs = maxOf(0L, row.optLong("worked_ms", 0L)),
                watchedMs = maxOf(0L, row.optLong("watched_ms", 0L)),
            ),
        )
    }
    return found.sortedBy { it.dayStartWallMs }
}

/**
 * A chart off the wire, or null.
 *
 * receivedWallMs is this phone's clock at the moment of reading, not anything
 * the laptop said. The laptop stamps its own message for its own freshness
 * test, but two machines' clocks are not the same clock, and a laptop running
 * ten minutes fast would otherwise hand this phone a chart that looked stale
 * on arrival.
 */
fun parseHistoryReport(text: String?, nowWallMs: Long): HistoryReport? {
    if (text.isNullOrBlank()) return null
    val root = try {
        org.json.JSONObject(text)
    } catch (error: org.json.JSONException) {
        return null
    }
    val days = parseDayTotals(root.optJSONArray("days"))
    if (days.isEmpty()) return null
    return HistoryReport(
        days = days,
        dailyMinutes = clampDailyMinutes(root.optInt("daily_minutes", 0)),
        receivedWallMs = nowWallMs,
    )
}

/**
 * The same bars, from day totals instead of records.
 *
 * A receiver has totals and a sender has records, and both have to draw the
 * identical chart. That invariant is tested rather than assumed.
 */
fun barsFromTotals(
    totals: Iterable<DayTotal>,
    dayStarts: List<Long>,
    goalMs: Long,
): List<DayBar> {
    if (dayStarts.isEmpty()) return emptyList()
    val worked = HashMap<Long, Long>()
    val watched = HashMap<Long, Long>()
    for (start in dayStarts) {
        worked[start] = 0L
        watched[start] = 0L
    }
    for (total in totals) {
        val key = total.dayStartWallMs
        if (!worked.containsKey(key)) continue
        worked[key] = (worked[key] ?: 0L) + maxOf(0L, total.workedMs)
        watched[key] = (watched[key] ?: 0L) + maxOf(0L, total.watchedMs)
    }
    return dayStarts.map { start ->
        DayBar(
            dayStartWallMs = start,
            workedMs = worked[start] ?: 0L,
            watchedMs = watched[start] ?: 0L,
            goalMs = goalMs,
        )
    }
}

/** The chart a receiver draws, from what the sender said. */
fun historyFromTotals(
    totals: Iterable<DayTotal>,
    dayStarts: List<Long>,
    dailyMinutes: Int,
): StudyHistory {
    val goalMs = clampDailyMinutes(dailyMinutes) * MINUTE_MS
    return StudyHistory(bars = barsFromTotals(totals, dayStarts, goalMs), goalMs = goalMs)
}

/**
 * Which chart the details screen draws: the laptop's, or this phone's own.
 *
 * The same rule figuresToDraw uses for today's hours, applied to the days
 * behind it. The laptop wins while its answer is fresh, because it is where
 * the work happens and it has been tracking for longer; this phone's records
 * are the fallback, not a supplement.
 *
 * Never summed, and that is the whole point. Both devices measure the same
 * hours independently, so adding them would double every day you worked with
 * the phone beside you, and the chart would say you met a six hour goal on a
 * three hour day. One source or the other, chosen, never both.
 *
 * The goal follows the source. A chart drawn from the laptop's days is judged
 * against the laptop's goal, because that is the pair the laptop sent and
 * mixing them would draw the laptop's hours against a goal it never saw.
 */
fun chartToDraw(
    remote: HistoryReport?,
    ownRecords: Iterable<ActivityRecord>,
    dayStarts: List<Long>,
    ownDailyMinutes: Int,
    nowWallMs: Long,
): StudyHistory {
    if (remote != null && remote.fresh(nowWallMs) && remote.days.isNotEmpty()) {
        return remote.chart(dayStarts)
    }
    return historyFor(ownRecords, dayStarts, ownDailyMinutes)
}
