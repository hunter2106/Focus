package dev.rakshit.focuslock.core

/**
 * The plan as a row of boxes, as pure values.
 *
 * A mirror of the segment half of desktop/focus/core/display.py. The strip is
 * the one thing on both screens that is a picture of the same plan: the same
 * boxes, the same widths, the same line of credit underneath. Two pictures of
 * one plan that disagree would be worse than one picture, so neither side
 * works this out for itself: both are tested against
 * app/src/test/resources/segments.json, generated from the Python.
 *
 * Why boxes at all, rather than the one bar that was here before: a single bar
 * creeping from one edge of the screen to the other says almost nothing about
 * a two hour session. Four blocks with three breaks between them is what the
 * plan actually is, and seeing the third box fill while two sit finished
 * behind it is the difference between a timer you endure and a thing you are
 * getting through.
 */

/** What one block is doing, named rather than coloured, so the theme owns the palette. */
enum class SegmentState { DONE, CURRENT, TODO }

/** One phase of the plan, as something to draw a box for. */
data class Segment(
    val kind: PhaseKind,
    val state: SegmentState,
    /** How much of this block is done: 0 for a future one, 1 for a past one. */
    val fraction: Double,
    val durationMs: Long,
    /** Its position in the plan, from zero, matching FocusPlan.phases. */
    val index: Int,
) {
    val isFocus: Boolean get() = kind.isFocus
}

/** The plan as boxes, plus the count that makes it feel like progress. */
data class SegmentBoard(
    val segments: List<Segment> = emptyList(),
    /**
     * Focus blocks finished, and how many there are.
     *
     * Breaks are not counted: nobody is proud of having had a break, and a
     * figure that went up for resting would cheapen the one that goes up for
     * working.
     */
    val blocksDone: Int = 0,
    val blocksTotal: Int = 0,
    /** Which focus block is running, from one, or zero during a break. */
    val blockNow: Int = 0,
) {
    val any: Boolean get() = segments.isNotEmpty()

    /**
     * One line of credit, phrased for the state it is in.
     *
     * Four phrasings because they are four different moments, and one generic
     * sentence would be wrong in three of them. The finished case is the point
     * of the whole strip: it is the only line in this app that exists purely to
     * feel good.
     */
    val caption: String
        get() = when {
            segments.isEmpty() -> ""
            blocksDone >= blocksTotal -> "All $blocksTotal blocks done"
            blockNow > 0 -> "Block $blockNow of $blocksTotal · $blocksDone done"
            blocksDone > 0 -> "$blocksDone of $blocksTotal done · on a break"
            else -> "$blocksTotal blocks to go"
        }
}

/**
 * The plan as a row of boxes at this instant.
 *
 * An empty board when nothing is running, rather than a row of empty boxes.
 * Before a session starts the plan is still being chosen, so drawing one would
 * be showing a shape that is about to change.
 *
 * A finished but uncleared session reports every block done, which is the
 * honest reading: the work happened, nothing has tidied up yet.
 */
fun segmentsFor(
    session: LocalSession?,
    nowWallMs: Long,
    nowRealtimeMs: Long,
): SegmentBoard {
    if (session == null) return SegmentBoard()

    val plan = session.settings.buildPlan()
    val focusTotal = plan.phases.count { it.kind.isFocus }
    val snapshot = plan.snapshotAt(
        elapsedMs(session.start, nowWallMs = nowWallMs, nowRealtimeMs = nowRealtimeMs),
    )

    if (snapshot == null) {
        return SegmentBoard(
            segments = plan.phases.mapIndexed { index, phase ->
                Segment(phase.kind, SegmentState.DONE, 1.0, phase.durationMs, index)
            },
            blocksDone = focusTotal,
            blocksTotal = focusTotal,
        )
    }

    val segments = mutableListOf<Segment>()
    var blocksDone = 0
    var blockNow = 0
    plan.phases.forEachIndexed { index, phase ->
        val state: SegmentState
        val fraction: Double
        when {
            index < snapshot.index -> {
                state = SegmentState.DONE
                fraction = 1.0
                if (phase.kind.isFocus) blocksDone += 1
            }
            index == snapshot.index -> {
                state = SegmentState.CURRENT
                fraction = snapshot.fraction
                if (phase.kind.isFocus) blockNow = blocksDone + 1
            }
            else -> {
                state = SegmentState.TODO
                fraction = 0.0
            }
        }
        segments.add(Segment(phase.kind, state, fraction, phase.durationMs, index))
    }

    return SegmentBoard(
        segments = segments,
        blocksDone = blocksDone,
        blocksTotal = focusTotal,
        blockNow = blockNow,
    )
}

/**
 * Narrowest a block may be drawn, in dp.
 *
 * Matches SEGMENT_MIN_WIDTH in display.py. A five minute break beside a fifty
 * minute block is a twentieth of the row, which at any sane width is a line
 * rather than a box. The minimum is what keeps it a box, at the cost of the
 * row no longer being exactly to scale. That trade is deliberate: the strip is
 * there to be counted, and a block you cannot see cannot be counted.
 */
const val SEGMENT_MIN_WIDTH = 5.0

/**
 * How wide to draw each block, given the room left after the gaps.
 *
 * Proportional to the durations, then floored at [minimum], then the overshoot
 * that floor created taken back off whatever is widest. Scaling everything down
 * instead would undo the floor that was just applied, which is the obvious
 * implementation and is wrong.
 *
 * [usable] is the width already net of the gaps between blocks, because the
 * gaps are a drawing decision and this is not a drawing function.
 *
 * The result sums to [usable] or less, and never gives a block less than
 * [minimum], unless [usable] itself cannot pay for the minimums. In that last
 * case every block gets the minimum and the row is wider than the screen: a
 * clipped row still reads as a count, which an empty one does not.
 */
fun segmentWidths(
    durationsMs: List<Long>,
    usable: Double,
    minimum: Double = SEGMENT_MIN_WIDTH,
): List<Double> {
    val count = durationsMs.size
    if (count == 0) return emptyList()
    val room = maxOf(1.0, usable)
    // A zero or negative duration cannot arrive through Phase, which refuses
    // one, but this takes a plain list so it does not get to assume that.
    val safe = durationsMs.map { maxOf(1L, it) }
    val total = safe.sum()
    val widths = safe.map { maxOf(minimum, room * it / total) }.toMutableList()

    var overshoot = widths.sum() - room
    while (overshoot > 0.5) {
        val widest = widths.indices.maxByOrNull { widths[it] } ?: break
        val take = minOf(overshoot, widths[widest] - minimum)
        // Every block is already at the minimum, so there is nothing left to
        // give back. The row overflows, which is the honest outcome.
        if (take <= 0.0) break
        widths[widest] = widths[widest] - take
        overshoot -= take
    }
    return widths
}
