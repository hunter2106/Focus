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
