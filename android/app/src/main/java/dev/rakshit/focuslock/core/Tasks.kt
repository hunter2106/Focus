package dev.rakshit.focuslock.core

/**
 * The day's tasks, in priority order, and how the day's hours divide between
 * them.
 *
 * A mirror of desktop/focus/core/tasks.py, the same way FocusPlan.kt mirrors
 * plan.py. Everything here is pure: no Android imports, no clock reads, no
 * I/O, so a whole day can be checked without a device.
 *
 * The one rule worth stating outright, because the rest is consequences:
 *
 *     the hours are set once, for the day, and every per task figure is
 *     derived from that total and the order of the list.
 *
 * Nothing stores "task two gets two hours". Storing it would let the total and
 * the parts disagree with nothing able to notice, because both would be
 * internally consistent. Change the total or reorder the list and every
 * allocation follows, because there is only ever one number written down.
 *
 * Two implementations of one calculation drift. Neither side can call the
 * other, so both are tested against app/src/test/resources/allocations.json,
 * which is generated from the Python. A change on either side turns one of
 * those tests red.
 */

/** How many tasks a day may hold. Matches MAX_TASKS in tasks.py. */
const val MAX_TASKS = 6

/** What the day's total may be, in minutes. Matches DAILY_RANGE. */
val DAILY_RANGE = 30..960

/** The default when nothing has been set. Matches DEFAULT_DAILY_MINUTES. */
const val DEFAULT_DAILY_MINUTES = 360

/** The day's total, forced into [DAILY_RANGE]. */
fun clampDailyMinutes(minutes: Int): Int = minutes.coerceIn(DAILY_RANGE)

/**
 * One thing to study, and the sites it is studied on.
 *
 * The sites travel with it because the PC decides blocking from them, and the
 * phone shows which of them are allowed. The phone does not enforce the site
 * list itself; that is the browser extension's job on the PC.
 */
data class Task(
    val name: String,
    val domains: List<String> = emptyList(),
    val urls: List<String> = emptyList(),
)

/**
 * The share each priority gets, highest first.
 *
 * Three tasks are 3:2:1, which is where this came from: six hours over three
 * tasks is three, two and one. A straight descent rather than anything
 * cleverer because it is the only split that can be explained in a sentence
 * to the person it is rationing, and a split nobody can predict is a split
 * nobody will trust.
 */
fun weightsFor(count: Int): List<Int> =
    if (count <= 0) emptyList() else (count downTo 1).toList()

/**
 * Milliseconds for each priority, highest first, summing to exactly the day.
 *
 * Largest remainder, not rounding. The leftover goes to the largest
 * remainders, ties broken towards the higher priority.
 *
 * That tie break is unreachable today, measured rather than assumed: across
 * every legal total and task count no remainder tie straddles the cut. It
 * stays for the same reason the Python one does, and for the same reason
 * both use largest remainder when rounding would currently agree: correct by
 * construction survives a change to the units or the task limit, and correct
 * by coincidence does not.
 *
 * Long arithmetic throughout. Sixteen hours is 57,600,000 ms and the weighted
 * numerator for six tasks reaches six times that, which still fits an Int,
 * but only just, and a day limit raised later would overflow it silently.
 */
fun allocationsMs(count: Int, dailyMinutes: Int): List<Long> {
    if (count <= 0) return emptyList()
    val total = clampDailyMinutes(dailyMinutes).toLong() * MINUTE_MS
    val weights = weightsFor(count)
    val divisor = weights.sum().toLong()

    val shares = weights.map { total * it / divisor }.toMutableList()
    val remainders = weights.map { (total * it) % divisor }

    val leftover = (total - shares.sum()).toInt()
    // Highest remainder first, then highest priority, so the result is stable.
    val order = (0 until count).sortedWith(
        compareByDescending<Int> { remainders[it] }.thenBy { it }
    )
    for (i in order.take(leftover)) {
        shares[i] = shares[i] + 1
    }
    return shares
}

/**
 * What you mean to do today: the tasks in order, and the hours in total.
 *
 * The allocations are a function rather than a field. That is the whole design
 * in one line: there is no way to write down a day whose parts disagree with
 * its total, because the parts are not written down at all.
 */
data class Day(
    val tasks: List<Task> = emptyList(),
    val dailyMinutes: Int = DEFAULT_DAILY_MINUTES,
) {
    val totalMs: Long get() = clampDailyMinutes(dailyMinutes).toLong() * MINUTE_MS

    fun allocations(): List<Long> = allocationsMs(tasks.size, dailyMinutes)

    /** Milliseconds meant for one task by name, or zero if it is not in the day. */
    fun allocationFor(name: String): Long {
        val index = tasks.indexOfFirst { it.name == name }
        return if (index < 0) 0L else allocations()[index]
    }

    fun taskNamed(name: String): Task? = tasks.firstOrNull { it.name == name.trim() }

    /**
     * The task at a one based priority position, or null.
     *
     * One based because the bars are numbered that way on screen. Zero is
     * refused rather than treated as the first, since a zero can only be a
     * mistake and quietly accepting it would credit the wrong task.
     */
    fun taskAt(position: Int): Task? =
        if (position < 1 || position > tasks.size) null else tasks[position - 1]

    /**
     * A day that can be stored: named tasks only, no duplicates, capped.
     *
     * Names are the key everything else uses to find a task's hours, so two
     * tasks with one name would make "how long on this" ambiguous, and an
     * unnamed task could never be reported at all.
     */
    fun sanitized(): Day {
        val seen = mutableSetOf<String>()
        val kept = mutableListOf<Task>()
        for (task in tasks) {
            val name = task.name.trim()
            if (name.isEmpty() || !seen.add(name)) continue
            kept.add(task.copy(name = name))
            if (kept.size >= MAX_TASKS) break
        }
        return Day(kept, clampDailyMinutes(dailyMinutes))
    }
}

/**
 * The task you said you are on, and when you said it.
 *
 * Manual because nothing on a desktop running Wayland can see inside another
 * application: not the window title, not the active window, not a screenshot.
 * The phone has the same problem for its own reasons, and the same answer.
 */
data class Chosen(val name: String, val setWallMs: Long)

/**
 * The task a manual choice points at, if it still counts.
 *
 * Three ways it does not: no choice, a choice naming a task no longer in the
 * day, and a choice made before today began. All three mean the same thing to
 * a caller, which is that nothing has been chosen.
 */
fun chosenTask(day: Day, chosen: Chosen?, dayStartWallMs: Long): Task? {
    if (chosen == null || chosen.setWallMs < dayStartWallMs) return null
    return day.taskNamed(chosen.name)
}

/** One bar: what was meant, what happened. */
data class Progress(
    val name: String,
    val allocatedMs: Long,
    val workedMs: Long,
) {
    /** Clamped to one, so a bar cannot draw past its own end. */
    val fraction: Double
        get() = when {
            allocatedMs <= 0L -> if (workedMs > 0L) 1.0 else 0.0
            else -> minOf(1.0, workedMs.toDouble() / allocatedMs.toDouble())
        }

    val remainingMs: Long get() = maxOf(0L, allocatedMs - workedMs)

    val done: Boolean get() = allocatedMs > 0L && workedMs >= allocatedMs

    /**
     * Time past the allocation, kept rather than clipped.
     *
     * The bar stops at full, but the figure does not, because four hours on
     * the first task when three were planned is the thing worth telling you
     * about and discarding it would hide it.
     */
    val overrunMs: Long get() = maxOf(0L, workedMs - allocatedMs)
}

/** One bar per task, in priority order. */
fun progressFor(day: Day, workedByName: Map<String, Long>): List<Progress> =
    day.tasks.zip(day.allocations()) { task, allocated ->
        Progress(task.name, allocated, maxOf(0L, workedByName[task.name] ?: 0L))
    }

/**
 * The one bar across the whole day.
 *
 * Counts only time on the day's tasks. Time on something else was either
 * blocked or was not a task, and either way it is not progress towards this.
 */
fun dayProgress(day: Day, workedByName: Map<String, Long>): Progress =
    Progress(
        name = "Today",
        allocatedMs = day.totalMs,
        workedMs = day.tasks.sumOf { maxOf(0L, workedByName[it.name] ?: 0L) },
    )

/**
 * Which task is furthest behind, and so the one to be on now.
 *
 * By fraction of its own allocation rather than by minutes left, because the
 * allocations differ: twenty minutes short of a one hour task is further
 * behind than twenty minutes short of a three hour one, and the point is to
 * finish the day evenly rather than to finish the biggest thing first.
 *
 * Ties go to the higher priority, which is what the input order already is,
 * so the comparison is strict.
 */
fun behind(progresses: List<Progress>): Progress? {
    var best: Progress? = null
    for (progress in progresses) {
        if (progress.done) continue
        if (best == null || progress.fraction < best.fraction) best = progress
    }
    return best
}


/**
 * Today's figures as the PC reported them, with when it said so.
 *
 * Mirrors ReportedProgress in desktop/focus/core/activity.py. The PC already
 * refuses to send one that is stale, but the phone checks again: a payload
 * can sit in a variable here long after it arrived, and a bar drawn from an
 * hour ago with no way to tell is worse than no bar.
 */
data class ReportedProgress(
    val dayStartWallMs: Long,
    val workedMs: Long,
    val byTask: Map<String, Long> = emptyMap(),
    val reportedWallMs: Long = 0L,
) {
    /**
     * Whether this is still worth drawing.
     *
     * Stale and from-the-future both read as not fresh. A report from ahead
     * of the clock is a machine whose time moved, not a very recent one.
     */
    fun fresh(nowWallMs: Long, staleMs: Long = REPORT_STALE_MS): Boolean {
        val age = nowWallMs - reportedWallMs
        return age in 0..staleMs
    }

    /** Whether it is about the day this phone is currently in. */
    fun covers(dayStartWallMs: Long): Boolean = this.dayStartWallMs == dayStartWallMs
}

/** Matches REPORT_STALE_MS in activity.py. */
const val REPORT_STALE_MS = 120_000L
