package dev.rakshit.focuslock.core

/**
 * How the timer screen arranges itself for the space it actually has.
 *
 * [STACKED] is the phone-upright case: ring above, controls below.
 * [SIDE_BY_SIDE] is for a short, wide content area, where stacking puts the
 * ring in all of the height and leaves the width empty.
 */
enum class TimerLayout { STACKED, SIDE_BY_SIDE }

data class TimerMetrics(val layout: TimerLayout, val ringDp: Int)

/** Widest the phase ring is ever drawn, in dp. */
const val RING_MAX_DP = 260

/** Narrowest it is allowed to shrink to before the screen just scrolls. */
const val RING_MIN_DP = 120

/**
 * Sizes are in dp and describe the content area, not the whole screen: the
 * status bar, the title and the bottom bar are already taken out by the time
 * this is asked.
 *
 * On a Motorola Edge 60 Pro that is roughly 434 x 790 upright and 964 x 264 on
 * its side, which is where the thresholds come from.
 */
fun timerMetrics(widthDp: Int, heightDp: Int): TimerMetrics {
    val short = heightDp < SHORT_HEIGHT_DP
    val layout = if (widthDp > heightDp && short) {
        TimerLayout.SIDE_BY_SIDE
    } else {
        TimerLayout.STACKED
    }

    val room = when (layout) {
        // Half the width for the ring, the rest for the controls.
        TimerLayout.SIDE_BY_SIDE -> minOf(widthDp / 2 - SIDE_GUTTER_DP, heightDp - SIDE_GUTTER_DP)
        // Leave most of the height for the button and the plan below it.
        TimerLayout.STACKED -> minOf(widthDp - STACKED_GUTTER_DP, heightDp * RING_HEIGHT_PERCENT / 100)
    }

    return TimerMetrics(layout, room.coerceIn(RING_MIN_DP, RING_MAX_DP))
}

private const val SHORT_HEIGHT_DP = 400
private const val SIDE_GUTTER_DP = 48
private const val STACKED_GUTTER_DP = 40
private const val RING_HEIGHT_PERCENT = 45
