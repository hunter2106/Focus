package dev.rakshit.focuslock.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.unit.dp
import dev.rakshit.focuslock.core.SEGMENT_MIN_WIDTH
import dev.rakshit.focuslock.core.Segment
import dev.rakshit.focuslock.core.SegmentBoard
import dev.rakshit.focuslock.core.SegmentState
import dev.rakshit.focuslock.core.segmentWidths

/**
 * The plan as a row of boxes, and the line of credit under it.
 *
 * The same picture the laptop draws, from the same arithmetic in
 * core/Segments.kt. Nothing here decides anything: the boxes, their states and
 * the caption all arrive worked out, and this file turns them into a drawing.
 *
 * The colours are roles rather than the laptop's hex. The phone takes its
 * palette from the wallpaper, so copying the laptop's orange would be the one
 * thing on screen that ignored the theme. What is copied is the reading: focus
 * blocks one colour, breaks another, and a block not yet reached barely there,
 * which is what makes a finished one feel like something.
 */

/** How tall the boxes are, and the gap between them. */
private val STRIP_HEIGHT = 20.dp
private val STRIP_GAP = 4.dp
private val STRIP_RADIUS = 4.dp

@Composable
fun BlockStrip(board: SegmentBoard, modifier: Modifier = Modifier) {
    if (!board.any) return

    val focusColour = MaterialTheme.colorScheme.primary
    val breakColour = MaterialTheme.colorScheme.tertiary
    val trackColour = MaterialTheme.colorScheme.surfaceVariant
    val ringColour = MaterialTheme.colorScheme.onSurface

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(STRIP_HEIGHT),
        ) {
            val gap = STRIP_GAP.toPx()
            val radius = CornerRadius(STRIP_RADIUS.toPx())
            val gaps = gap * (board.segments.size - 1)
            val widths = segmentWidths(
                durationsMs = board.segments.map { it.durationMs },
                usable = (size.width - gaps).toDouble(),
                minimum = SEGMENT_MIN_WIDTH.dp.toPx().toDouble(),
            )

            var x = 0f
            board.segments.forEachIndexed { index, segment ->
                val width = widths[index].toFloat()
                val fill = if (segment.isFocus) focusColour else breakColour

                // The track first, in the unreached colour, then the done part
                // of it over the top. A current block is then readable as
                // both: how far in you are, and how much of it is still to
                // come.
                drawRoundRect(
                    color = trackColour,
                    topLeft = Offset(x, 0f),
                    size = Size(width, size.height),
                    cornerRadius = radius,
                )

                if (segment.state != SegmentState.TODO) {
                    val done = (width * segment.fraction.toFloat()).coerceIn(0f, width)
                    if (done > 0.5f) {
                        // Clipped rather than drawn as its own rounded box, so
                        // a block half full has a square inner edge and a
                        // rounded outer one, which is what makes it read as a
                        // box filling up rather than as two boxes.
                        clipRect(left = x, top = 0f, right = x + done, bottom = size.height) {
                            drawRoundRect(
                                color = fill.copy(alpha = alphaFor(segment)),
                                topLeft = Offset(x, 0f),
                                size = Size(width, size.height),
                                cornerRadius = radius,
                            )
                        }
                    }
                }

                if (segment.state == SegmentState.CURRENT) {
                    // A ring around the block you are in, so it is findable at
                    // a glance without reading the caption underneath.
                    val inset = 1f
                    drawRoundRect(
                        color = ringColour.copy(alpha = 0.55f),
                        topLeft = Offset(x + inset, inset),
                        size = Size(width - inset * 2, size.height - inset * 2),
                        cornerRadius = radius,
                        style = Stroke(width = 1.5f),
                    )
                }

                x += width + gap
            }
        }

        if (board.caption.isNotBlank()) {
            Text(
                text = board.caption,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/**
 * A finished block is slightly softer than the one you are in.
 *
 * The laptop does this with two colours per kind. One colour and two alphas
 * says the same thing with a palette that is not ours to pick from, and keeps
 * the current block the brightest thing in the row.
 */
private fun alphaFor(segment: Segment): Float =
    if (segment.state == SegmentState.CURRENT) 1f else 0.78f
