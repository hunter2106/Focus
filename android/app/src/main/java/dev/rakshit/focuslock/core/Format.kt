package dev.rakshit.focuslock.core

/**
 * Pure formatting, so the countdown on the screen, the countdown on the block
 * screen and the one in a test all read the same way.
 */

/** Milliseconds as a countdown: 9:05, or 1:02:30 once there is an hour to show. */
fun formatClock(ms: Long): String {
    val totalSeconds = (ms.coerceAtLeast(0L) + 999L) / 1000L
    val hours = totalSeconds / 3600L
    val minutes = (totalSeconds % 3600L) / 60L
    val seconds = totalSeconds % 60L
    return if (hours > 0L) {
        "%d:%02d:%02d".format(hours, minutes, seconds)
    } else {
        "%d:%02d".format(minutes, seconds)
    }
}

/**
 * A measured amount of time, on a clock: 0:09, or 12:30, or 2:15:09.
 *
 * The rule both screens follow is that a plan length is written in words and
 * a measured total is written as a clock. A plan length is a decision, it
 * never moves, and "25 min" is how you would say it out loud. A measured
 * total is being watched while it moves, and a figure that moves has to show
 * the second it is on or it reads as stuck.
 *
 * Floors, where [formatClock] rounds up: a second you have not finished
 * working is not a second you have worked.
 *
 * Mirrors format_live in desktop/focus/core/format.py.
 */
fun formatLive(ms: Long): String {
    val totalSeconds = ms.coerceAtLeast(0L) / 1000L
    val hours = totalSeconds / 3600L
    val minutes = (totalSeconds % 3600L) / 60L
    val seconds = totalSeconds % 60L
    return if (hours > 0L) {
        "%d:%02d:%02d".format(hours, minutes, seconds)
    } else {
        "%d:%02d".format(minutes, seconds)
    }
}

/** A plan length in words: 25 min, or 1 h 55 min. */
fun formatSpan(ms: Long): String {
    val totalMinutes = ms / MINUTE_MS
    val hours = totalMinutes / 60L
    val minutes = totalMinutes % 60L
    return when {
        hours > 0L && minutes > 0L -> "$hours h $minutes min"
        hours > 0L -> "$hours h"
        else -> "$minutes min"
    }
}

/**
 * Like [formatSpan], but says something during the first minute.
 *
 * formatSpan floors to whole minutes, which is right for a plan length and
 * wrong for a total that starts at zero and is being watched: a figure that
 * reads "0 min" for the first minute of every session looks broken.
 *
 * Mirrors format_worked in desktop/focus/core/activity.py.
 */
fun formatWorked(ms: Long): String {
    val safe = ms.coerceAtLeast(0L)
    return if (safe < MINUTE_MS) "${safe / 1000L}s" else formatSpan(safe)
}


/**
 * A wall clock time, as 24 hour HH:MM, in whatever zone the phone is in.
 *
 * Mirrors format_time_of_day in desktop/focus/core/format.py. Takes the
 * milliseconds rather than reading a clock, so this file stays a function over
 * values and a test can pin a time without pretending to be in a particular
 * minute of a particular day.
 *
 * The zone is a parameter for the same reason: a test should not depend on
 * where the phone running it happens to be.
 */
fun formatTimeOfDay(
    wallMs: Long,
    zone: java.time.ZoneId = java.time.ZoneId.systemDefault(),
): String = java.time.Instant.ofEpochMilli(maxOf(0L, wallMs))
    .atZone(zone)
    .let { "%02d:%02d".format(it.hour, it.minute) }
