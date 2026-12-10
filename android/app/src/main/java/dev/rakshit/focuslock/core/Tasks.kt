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
 *     the day has one total, and what each task gets is worked out from that
 *     total, the order of the list, and whatever has been asked for by hand.
 *
 * A task may ask for a number of minutes. What stops the total and the parts
 * disagreeing is that nothing hands out more than there is: the asks are
 * granted in priority order out of one pool, an ask that does not fit is cut
 * to what is left, and the tasks that asked for nothing share the remainder.
 * A day nobody has adjusted divides exactly as it always did.
 *
 * The laptop owns the file this comes from and is the only thing that writes
 * it. This side reads, divides and draws.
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

    /**
     * Minutes asked for by hand, or null to take a share of what is left.
     *
     * Null rather than zero, because zero is a different thing you might
     * mean: a task kept in the list with no time on it today. Mirrors
     * Task.minutes in tasks.py, where the same distinction is the reason
     * junk in the file reads as null and not as none of the day.
     */
    val minutes: Int? = null,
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
fun allocationsMs(count: Int, dailyMinutes: Int): List<Long> =
    splitMs(count, clampDailyMinutes(dailyMinutes).toLong() * MINUTE_MS)

/**
 * Largest remainder over a pool of milliseconds, highest priority first.
 *
 * Separate from [allocationsMs] because what the descent divides is no longer
 * always the whole day: the tasks that asked for nothing share whatever the
 * asks left, and that pool can be smaller than the day's own lower bound.
 * Mirrors split_ms in tasks.py, which had to be separated for the same
 * reason: passing a ten minute remainder through the day's clamp turned it
 * into half an hour of time that did not exist.
 */
fun splitMs(count: Int, totalMs: Long): List<Long> {
    if (count <= 0) return emptyList()
    val total = maxOf(0L, totalMs)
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
data class Grant(
    val task: Task,
    val allocatedMs: Long,
    /** What was asked for, in milliseconds, or null for a task taking a share. */
    val askedMs: Long? = null,
) {
    val automatic: Boolean get() = askedMs == null

    /** How much of the ask did not fit. Zero for a task taking a share. */
    val shortMs: Long get() = if (askedMs == null) 0L else maxOf(0L, askedMs - allocatedMs)

    /**
     * Given nothing, while not having asked for nothing.
     *
     * A task set to zero is doing what it was told. A task that got zero
     * because the day was already handed out is the screen's to explain.
     */
    val starved: Boolean get() = allocatedMs <= 0L && askedMs != 0L
}

/** The day, divided. Mirrors Division in tasks.py, including describe(). */
data class Division(
    val grants: List<Grant> = emptyList(),
    val totalMs: Long = 0L,
) {
    val allocatedMs: Long get() = grants.sumOf { it.allocatedMs }

    val unallocatedMs: Long get() = maxOf(0L, totalMs - allocatedMs)

    val overAskedMs: Long get() = grants.sumOf { it.shortMs }

    val starved: List<String> get() = grants.filter { it.starved }.map { it.task.name }

    val full: Boolean get() = unallocatedMs <= 0L && grants.none { it.automatic }

    /**
     * One line for the screen, in order of what to fix first. The wording is
     * the laptop's, down to the punctuation: change one and change the other
     * in the same commit.
     */
    fun describe(): String {
        if (grants.isEmpty()) return "no tasks, so all ${formatSpan(totalMs)} is unassigned"
        if (overAskedMs > 0L) {
            return "asked for ${formatSpan(overAskedMs)} more than the day holds, " +
                "so the lower priorities were cut"
        }
        if (starved.isNotEmpty()) {
            return "all of the day is allotted, so ${starved.joinToString(", ")} gets " +
                "nothing: take time off another task to make room"
        }
        if (unallocatedMs > 0L) return "${formatSpan(unallocatedMs)} of the day is unassigned"
        return "every minute of the day is accounted for"
    }
}

data class Day(
    val tasks: List<Task> = emptyList(),
    val dailyMinutes: Int = DEFAULT_DAILY_MINUTES,
) {
    val totalMs: Long get() = clampDailyMinutes(dailyMinutes).toLong() * MINUTE_MS

    /**
     * Hand the day out: the asks first, in priority order, then the rest.
     *
     * Mirrors Day.divide() in tasks.py. Minutes on the way in, milliseconds
     * everywhere after: the ask is typed in minutes because that is what a
     * person says, and mixing the two is how a two hour ask became two
     * minutes on the other side until a test caught it.
     */
    fun divide(): Division {
        val total = totalMs
        val asks = tasks.map { task ->
            task.minutes?.let { maxOf(0, it).toLong() * MINUTE_MS }
        }
        val granted = arrayOfNulls<Long>(tasks.size)
        var left = total
        asks.forEachIndexed { index, ask ->
            if (ask != null) {
                val give = maxOf(0L, minOf(ask, left))
                granted[index] = give
                left -= give
            }
        }
        val automatic = asks.indices.filter { asks[it] == null }
        automatic.zip(splitMs(automatic.size, left)).forEach { (index, share) ->
            granted[index] = share
        }
        return Division(
            grants = tasks.mapIndexed { index, task ->
                Grant(
                    task = task,
                    allocatedMs = granted[index] ?: 0L,
                    askedMs = asks[index],
                )
            },
            totalMs = total,
        )
    }

    fun allocations(): List<Long> = divide().grants.map { it.allocatedMs }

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
data class Chosen(
    /**
     * The task's name, or empty for a deliberate "not a task" session.
     *
     * Empty is a real answer here, and that is the whole reason this type is
     * not just a string. There are three states, not two: nothing chosen,
     * chosen to be nothing, and a task. A session may not start in the first,
     * because starting with no task is how a day of focus turns into a day of
     * sitting at a timer. The second is a choice and is allowed, which is why
     * it has to be storable.
     */
    val name: String,
    val setWallMs: Long,
) {
    /** Whether this is a deliberate choice of no task. */
    val isNone: Boolean get() = name.isEmpty()

    companion object {
        /** A deliberate choice of no task, made now. */
        fun noneAt(nowWallMs: Long) = Chosen(name = "", setWallMs = nowWallMs)
    }
}

/**
 * What a stored choice amounts to right now.
 *
 * Three states rather than two, because "I have not said" and "I have said
 * none" lead to opposite behaviour: the first refuses to start a session, the
 * second starts one that claims no time. Mirrors CHOICE_NOTHING, CHOICE_NONE
 * and CHOICE_TASK in tasks.py.
 */
enum class Choice { NOTHING, NONE, TASK }

/**
 * Which of the three states the stored choice is in.
 *
 * A choice naming a task that has since left the day reads as nothing chosen
 * rather than as a task. That is deliberate: the safe failure is being asked
 * to choose again, and the unsafe one is crediting hours to a task the day no
 * longer contains.
 *
 * Yesterday's choice expires, "none" included. A standing choice should
 * survive a break and a walk to the kitchen, but not a night's sleep: the
 * point of requiring one is that you decide what today is for.
 */
fun choiceState(day: Day, chosen: Chosen?, dayStartWallMs: Long): Choice = when {
    chosen == null || chosen.setWallMs < dayStartWallMs -> Choice.NOTHING
    chosen.isNone -> Choice.NONE
    day.taskNamed(chosen.name) != null -> Choice.TASK
    else -> Choice.NOTHING
}

/**
 * Whether a session may begin, given what has been chosen.
 *
 * A day with no tasks in it may always start. There is nothing to choose, so
 * refusing would leave the app unusable before the PC has sent a task list,
 * and the bars already say the list is empty.
 */
fun mayStart(day: Day, choice: Choice): Boolean =
    if (day.tasks.isEmpty()) true else choice != Choice.NOTHING

/** The reason, in words, or empty when it may start. */
fun whyNotStart(day: Day, choice: Choice): String =
    if (mayStart(day, choice)) ""
    else "Pick a task first, or choose None for a session that claims no time."

/**
 * The choice a session arriving from the other device should leave behind.
 *
 * Mirrors adopt_choice in tasks.py, and is the other half of the same rule:
 * each device refuses to start without a task and sends the name with the
 * session, so each device takes the other's name as its own standing choice.
 * Without it a session pushed across was tracked against nothing.
 *
 * Null means leave the choice alone, and there are three ways to get it. An
 * unnamed session says nothing about what you are working on. A name this day
 * does not contain is not a task here, and inventing one would credit hours to
 * something not in the list. And a choice made after this session began
 * outranks the session, because overwriting the later act with the earlier one
 * would be the app arguing with you.
 */
fun adoptChoice(
    day: Day,
    chosen: Chosen?,
    taskName: String,
    sessionStartWallMs: Long,
): Chosen? {
    val name = taskName.trim()
    val task = day.taskNamed(name)
    if (name.isEmpty() || task == null) return null
    if (chosen != null && chosen.setWallMs >= sessionStartWallMs) return null
    if (chosen != null && chosen.name == task.name) return null
    return Chosen(name = task.name, setWallMs = sessionStartWallMs)
}

/**
 * Local midnight before a moment, on the wall clock.
 *
 * Mirrors day_start_wall_ms in desktop/focus/tracking.py. A session begun at
 * half past eleven and finished at one counts towards the day it started,
 * which is how anyone describes a night's work.
 *
 * The zone is a parameter so a test can pin one. Reading the device's zone
 * inside would make this the one thing in core that depends on where the phone
 * is, and a test would have to pretend to be in a particular country.
 */
fun dayStartWallMs(
    nowWallMs: Long,
    zone: java.time.ZoneId = java.time.ZoneId.systemDefault(),
): Long = java.time.Instant.ofEpochMilli(maxOf(0L, nowWallMs))
    .atZone(zone)
    .toLocalDate()
    .atStartOfDay(zone)
    .toInstant()
    .toEpochMilli()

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
     * No time in the day at all, because the tasks above used it up.
     *
     * Distinct from [done], and from a task that has simply not been started.
     * A bar drawn for this read "0s / 0s, 0.00%, 0s left", which says there is
     * nothing left to do when what is true is that there was never anything to
     * do: the task was crowded out. Those are opposite facts and the same four
     * figures were being used for both.
     */
    val starved: Boolean get() = allocatedMs <= 0L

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
    /**
     * The task the sender says it is on, or empty.
     *
     * It travels with the figures rather than with the session because the
     * daemon cannot know it: the choice is a file in the user's home, the
     * daemon runs as root from boot, and this phone cannot reach the file at
     * all. The PC's floating timer owns it and is already saying the figures
     * out loud, so it says this too.
     *
     * Empty covers both "nothing chosen" and "chose none", on purpose. Both
     * mean no bar is the current one, which is the only question asked of it.
     */
    val chosen: String = "",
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
