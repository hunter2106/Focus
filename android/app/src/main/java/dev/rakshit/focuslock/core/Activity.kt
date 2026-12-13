package dev.rakshit.focuslock.core

import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/**
 * How much of a focus phase you were actually here for.
 *
 * A session says you worked for 55 minutes. That is a promise the plan makes,
 * not a fact about you: the timer runs just as happily while the phone is face
 * down on the table. This file is the fact.
 *
 * Everything here is a function over values. Nothing reads a clock, a store or
 * a session of its own, and the one piece of arithmetic that matters,
 * [creditMs], is four lines. There is no running total kept anywhere else that
 * could disagree with it.
 *
 * The rule, stated once: you are here at an instant when your last input was
 * less than the threshold ago. Nothing else counts, and that definition is the
 * only place the threshold appears.
 *
 * This is a mirror of desktop/focus/core/activity.py, line for line, and both
 * are tested against android/app/src/test/resources/activity.json, which the
 * Python generates. The laptop and the phone learn that you are here from
 * completely different places, GNOME's idle counter against taps and scrolls,
 * and that is the whole of the difference: from the reading onwards the two
 * devices do identical arithmetic, or the same hours would add up to two
 * different days.
 */

/**
 * How long a stillness has to last before it stops counting.
 *
 * Fifteen seconds, and the same fifteen everywhere: it is also how long the
 * clock may stand still before the timer says so, in QUIET_MS. Two numbers
 * for one pause meant nothing on screen agreed about when a pause had become
 * an absence.
 *
 * It is the forgiving end of what was asked for, and still short enough to
 * be honest: reading a page without touching the screen will be scored as
 * not working, and that is a real limit of measuring attention through a
 * touchscreen rather than a bug to be tuned away.
 */
const val IDLE_THRESHOLD_MS = 15_000L
val THRESHOLD_RANGE = 5_000L..120_000L

/**
 * A span longer than this is not credited at all, in either direction.
 *
 * The phone samples every few seconds while a focus phase runs, so a span
 * this long means something stopped watching: the service was killed, the
 * phone was in a deep doze. That is not evidence that you were working and
 * not evidence that you were not, so the span is recorded as unwatched
 * rather than guessed at. This is what makes watched and worked two numbers.
 */
const val MAX_GAP_MS = 30_000L

fun clampThreshold(ms: Long): Long = ms.coerceIn(THRESHOLD_RANGE)

/** Whether this instant counts, which is the whole definition. */
fun isWorking(idleMs: Long, thresholdMs: Long = IDLE_THRESHOLD_MS): Boolean =
    idleMs in 0 until thresholdMs

/** One reading: the clock, and how long since the last input. */
data class Sample(val nowMs: Long, val idleMs: Long) {
    /** When the last input happened, on the same clock. */
    val lastInputMs: Long get() = nowMs - maxOf(0L, idleMs)
}

/** What a span between two readings earned. */
data class Credit(val workedMs: Long, val watchedMs: Long)

/**
 * Worked and watched milliseconds to add for the span between two readings.
 *
 * Watched is the whole span. Worked is the part of it where the last input was
 * less than the threshold ago, and that part can be worked out exactly rather
 * than estimated, because between two readings the idle time only ever grows
 * or resets to zero. So the instants that count are those before
 * lastInput + threshold, and the credit is where that moment falls:
 *
 *     past the end of the span   the whole span counts, you were here for it
 *     inside the span            the part up to it counts, you stopped partway
 *     before the span began      none of it counts, you were already away
 *
 * All three are the same clamp, which is why this is one expression rather
 * than three branches with three chances to be wrong.
 */
fun creditMs(
    previous: Sample,
    current: Sample,
    thresholdMs: Long = IDLE_THRESHOLD_MS,
    maxGapMs: Long = MAX_GAP_MS,
): Credit {
    val span = current.nowMs - previous.nowMs
    if (span <= 0L || span > maxGapMs) {
        // Backwards clocks, repeated readings and unwatched gaps all credit
        // nothing, including nothing watched. A span this code did not see is
        // not a span it gets to have an opinion about.
        return Credit(0L, 0L)
    }
    val worked = minOf(
        span,
        maxOf(0L, current.lastInputMs + thresholdMs - previous.nowMs),
    )
    return Credit(worked, span)
}

/**
 * How much focus time the plan has spent so far, breaks excluded.
 *
 * The denominator for everything else here: worked minutes are only ever
 * compared against focus minutes, never against wall clock time, or a long
 * break would read as an hour of failure.
 */
fun focusElapsedMs(plan: FocusPlan, elapsedMs: Long): Long {
    val elapsed = maxOf(0L, elapsedMs)
    var spent = 0L
    var consumed = 0L
    for (phase in plan.phases) {
        if (elapsed <= consumed) break
        val used = minOf(phase.durationMs, elapsed - consumed)
        if (phase.kind == PhaseKind.FOCUS) spent += used
        consumed += phase.durationMs
    }
    return spent
}

/**
 * What one session added up to.
 *
 * Keyed by the session's start on the wall clock, which is the one identity a
 * session has that both devices agree on and that survives the session being
 * cleared when it ends.
 */
data class ActivityRecord(
    val startWallMs: Long,
    val task: String = "",
    val workedMs: Long = 0L,
    val watchedMs: Long = 0L,

    /**
     * Worked milliseconds split by which task was in front of you, sorted by
     * name so one record always encodes to the same bytes.
     */
    val byTask: List<Pair<String, Long>> = emptyList(),
) {
    val taskTimes: Map<String, Long> get() = byTask.toMap()

    val attributedMs: Long get() = byTask.sumOf { it.second }

    /**
     * Worked time that belonged to no task.
     *
     * Never negative, and that is structural rather than clamped: the only
     * way to add task time is the same call that adds worked time, so task
     * time cannot outgrow the total it is part of. See [plus].
     */
    val unattributedMs: Long get() = maxOf(0L, workedMs - attributedMs)

    /**
     * Add a span, optionally crediting it to one of the day's tasks.
     *
     * The task share is added in the same call as the total on purpose. Two
     * separate methods would allow a record whose per task figures add up to
     * more than the time worked, and nothing downstream could detect it
     * because each number would be plausible on its own. With one call there
     * is no sequence of operations that can write that record down.
     */
    fun plus(workedMs: Long, watchedMs: Long, task: String = ""): ActivityRecord {
        val worked = maxOf(0L, workedMs)
        val updated = copy(
            workedMs = this.workedMs + worked,
            watchedMs = this.watchedMs + maxOf(0L, watchedMs),
        )
        if (task.isEmpty() || worked <= 0L) return updated
        val times = byTask.toMap().toMutableMap()
        times[task] = (times[task] ?: 0L) + worked
        return updated.copy(byTask = times.toList().sortedBy { it.first })
    }
}

/** The records of sessions that began at or after a moment, totalled. */
fun workedSince(records: Collection<ActivityRecord>, sinceWallMs: Long): Long =
    records.filter { it.startWallMs >= sinceWallMs }.sumOf { it.workedMs }

/**
 * Today's worked milliseconds per task name, across every session in it.
 *
 * Summed over sessions rather than read off one, because the day is worked in
 * several sittings and a bar that reset at each one would measure the sitting
 * rather than the day.
 */
fun workedByTaskSince(
    records: Collection<ActivityRecord>,
    sinceWallMs: Long,
): Map<String, Long> {
    val totals = mutableMapOf<String, Long>()
    for (record in records) {
        if (record.startWallMs < sinceWallMs) continue
        for ((name, ms) in record.byTask) {
            totals[name] = (totals[name] ?: 0L) + ms
        }
    }
    return totals
}

fun recordFor(records: Collection<ActivityRecord>, startWallMs: Long): ActivityRecord? =
    records.firstOrNull { it.startWallMs == startWallMs }

/** What to show about one session's tracking, as numbers and as words. */
data class Studied(
    val workedMs: Long,
    val watchedMs: Long,
    /**
     * Wall clock time spent inside focus blocks, idle included.
     *
     * It kept its name through the change that altered what it means. It was
     * the focus part of the elapsed time, which while a block advanced with
     * the clock was the same quantity; now a block advances with the work,
     * the two have come apart, and this is the wall clock one, because that
     * is the only one worth comparing the work against.
     */
    val focusElapsedMs: Long,
) {
    /** Worked over the clock those blocks took, as a fraction, zero before any. */
    val share: Double
        get() = if (focusElapsedMs <= 0L) 0.0
        else (workedMs.toDouble() / focusElapsedMs.toDouble()).coerceIn(0.0, 1.0)

    val percent: Int get() = Math.round(share * 100).toInt()

    /**
     * Focus time that passed with nothing watching: the service killed, or
     * the phone in a doze deep enough to stop the sampling. Reported rather
     * than assumed either way.
     */
    val unwatchedMs: Long get() = maxOf(0L, focusElapsedMs - watchedMs)

    fun describe(): String {
        if (focusElapsedMs <= 0L) return "Not in a focus block yet"
        // formatWorked for both figures, because both are being watched and
        // both start at zero. Neither is a plan length: the second is the
        // wall clock time the focus blocks have taken, which grows with the
        // first and, since a block is earned rather than waited out, grows
        // faster than it.
        var text = "Worked ${formatWorked(workedMs)} of " +
            "${formatWorked(focusElapsedMs)} in focus blocks, $percent%"
        // A minute of slop is sampling noise rather than a gap worth naming.
        if (unwatchedMs >= MINUTE_MS) text += " (${formatSpan(unwatchedMs)} not watched)"
        return text
    }
}

/**
 * The badge, from the record and the wall time the focus blocks have taken.
 *
 * The denominator is handed in rather than derived from the plan and the
 * effort, and that is the whole of this function's history. Deriving it was
 * right while a focus phase advanced because time passed: focus time spent
 * was a function of the plan and the elapsed time, and nothing else could
 * say it. Now a focus phase advances because you worked, so the same
 * derivation compares the effort against itself and reads one hundred per
 * cent for every session for ever. The number that cannot be derived is kept
 * by the clock, which is the only thing that watches the wall and the work at
 * once. See advance() in core/Effort.kt.
 */
fun studiedFor(record: ActivityRecord?, focusWallMs: Long): Studied = Studied(
    workedMs = record?.workedMs ?: 0L,
    watchedMs = record?.watchedMs ?: 0L,
    focusElapsedMs = focusWallMs.coerceAtLeast(0L),
)

/**
 * Everything that can be said about the tracking right now.
 *
 * [studied] is null when no session is running, and that is distinct from a
 * session with nothing worked yet. [tracking] is false when there is no
 * reading to be had at all, which is distinct again: it means the number is
 * absent rather than zero.
 */
data class LiveActivity(
    val tracking: Boolean,
    val working: Boolean,
    val studied: Studied?,
    val workedTodayMs: Long,
    val note: String = "",
    val todayByTask: List<Pair<String, Long>> = emptyList(),
    val chosen: String = "",
) {
    val taskTimes: Map<String, Long> get() = todayByTask.toMap()
}

// -- storing the history ------------------------------------------------

const val ACTIVITY_VERSION = 1

/**
 * Enough to cover several weeks of sessions, and bounded so the stored
 * history cannot grow for ever on a phone nobody prunes.
 */
const val KEEP_RECORDS = 200

/**
 * The history as JSON, in the same shape desktop/focus/core/activity.py
 * writes to ~/.local/state/focus.
 *
 * The two files are not exchanged today: each device keeps its own hours and
 * neither reads the other's file. The shape is shared anyway because it costs
 * nothing to agree, and because a relay that ever does carry them should not
 * have to translate. It is a convenience rather than a contract, which is why
 * the fixture pins the arithmetic and not this.
 */
fun encodeRecords(records: Collection<ActivityRecord>): String {
    val ordered = records.sortedBy { it.startWallMs }.takeLast(KEEP_RECORDS)
    val rows = JSONArray()
    for (record in ordered) {
        val row = JSONObject()
            .put("start_wall_ms", record.startWallMs)
            .put("task", record.task)
            .put("worked_ms", record.workedMs)
            .put("watched_ms", record.watchedMs)
        // Left out entirely when empty, so a row written before tasks
        // existed and one written now with nothing attributed are the same
        // bytes.
        if (record.byTask.isNotEmpty()) {
            val byTask = JSONObject()
            for ((name, ms) in record.byTask) byTask.put(name, ms)
            row.put("by_task", byTask)
        }
        rows.put(row)
    }
    return JSONObject().put("version", ACTIVITY_VERSION).put("records", rows).toString()
}

/**
 * The stored history, or nothing.
 *
 * Unreadable means empty rather than an error, same as the session. A tracker
 * that refused to start because last month's history is malformed would be a
 * tracker that stops tracking, and the history is the less important of the
 * two.
 */
fun decodeRecords(text: String?): List<ActivityRecord> {
    if (text.isNullOrBlank()) return emptyList()
    val root = try {
        JSONObject(text)
    } catch (error: JSONException) {
        return emptyList()
    }
    if (root.optInt("version", -1) != ACTIVITY_VERSION) return emptyList()
    val rows = root.optJSONArray("records") ?: return emptyList()
    val found = mutableListOf<ActivityRecord>()
    for (i in 0 until rows.length()) {
        val row = rows.optJSONObject(i) ?: continue
        if (!row.has("start_wall_ms")) continue
        val worked = maxOf(0L, row.optLong("worked_ms", 0L))
        found.add(
            ActivityRecord(
                startWallMs = row.optLong("start_wall_ms"),
                task = row.optString("task", "").trim(),
                workedMs = worked,
                watchedMs = maxOf(0L, row.optLong("watched_ms", 0L)),
                byTask = decodeByTask(row.optJSONObject("by_task"), worked),
            ),
        )
    }
    return found.sortedBy { it.startWallMs }
}

/**
 * Per task figures from a stored row, dropping anything that cannot be true.
 *
 * A row claiming more task time than time worked is refused rather than
 * scaled, because there is no honest way to guess which of the two numbers is
 * the wrong one. It is kept as unattributed time instead, which reads as
 * "worked, task unknown" rather than as a confident lie.
 */
private fun decodeByTask(raw: JSONObject?, workedMs: Long): List<Pair<String, Long>> {
    if (raw == null) return emptyList()
    val found = mutableMapOf<String, Long>()
    for (name in raw.keys()) {
        val text = name.trim()
        if (text.isEmpty()) continue
        val ms = raw.optLong(name, 0L)
        if (ms > 0L) found[text] = ms
    }
    if (found.values.sum() > workedMs) return emptyList()
    return found.toList().sortedBy { it.first }
}

// -- what the badge says ------------------------------------------------

const val BADGE_WORKING = "working"
const val BADGE_RESTING = "resting"
const val BADGE_OFF = "off"

/**
 * A filled circle when you are counted as being here, hollow when you are
 * not. Two glyphs of the same width, so the badge does not jump as it changes.
 */
const val DOT_WORKING = "●"
const val DOT_RESTING = "○"

/** The one line of tracking, as text and as a state the screen colours by. */
data class Badge(val text: String, val state: String)

/**
 * What the timer should say about the time you have actually worked.
 *
 * Mirrors studied_badge in desktop/focus/core/display.py, and pinned to it by
 * the fixture, because this is the line you glance at rather than read and two
 * devices wording it differently would be two devices disagreeing in the one
 * place it is easiest to notice.
 *
 * Four cases, and they are genuinely four rather than one with edge cases: no
 * session but something done today, no session and nothing done, a session
 * with no reading available, and a session being tracked. The third is the one
 * worth keeping separate: it has to read as absent rather than as zero,
 * because zero would be a claim about you and absent is a claim about the
 * tracker.
 */
fun studiedBadge(live: LiveActivity): Badge {
    val studied = live.studied
    if (studied == null) {
        if (live.workedTodayMs <= 0L) return Badge("", BADGE_OFF)
        return Badge("${formatLive(live.workedTodayMs)} today", BADGE_OFF)
    }
    if (!live.tracking) return Badge("not tracked", BADGE_OFF)
    val dot = if (live.working) DOT_WORKING else DOT_RESTING
    return Badge(
        "$dot ${formatLive(studied.workedMs)}",
        if (live.working) BADGE_WORKING else BADGE_RESTING,
    )
}
