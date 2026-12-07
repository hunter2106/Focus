package dev.rakshit.focuslock.ui

import dev.rakshit.focuslock.core.DAY_MS
import dev.rakshit.focuslock.core.DayBar
import dev.rakshit.focuslock.core.MONTH_DAYS
import dev.rakshit.focuslock.core.WEEK_DAYS
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The labels under the bars.
 *
 * The one thing worth pinning here is which bars get a label on a month's
 * chart. Thirty labels across a phone is a smear, so three are drawn, and the
 * rule that picks them is exactly the kind that goes wrong by one and leaves
 * today unlabelled, which is the one bar anybody looks for.
 *
 * What a label says is not pinned, and deliberately: it is a date formatted
 * for whatever timezone and locale the phone is in, and asserting it would be
 * asserting that this machine is in IST.
 */
class HistoryLabelsTest {

    private fun bars(count: Int): List<DayBar> {
        // An arbitrary anchor. Nothing here reads the dates, only how many
        // there are and which ones are shown.
        val anchor = 1_796_169_600_000L
        return (0 until count).map { DayBar(dayStartWallMs = anchor + it * DAY_MS) }
    }

    @Test
    fun `a week gets a label on every bar`() {
        val labels = chartLabels(bars(WEEK_DAYS))
        assertEquals(WEEK_DAYS, labels.size)
        assertTrue(labels.none { it.isEmpty() })
    }

    @Test
    fun `and short, so a week of them fits across a phone`() {
        // Two letters in English, which is what the truncation is for: one
        // gives T for Tuesday and Thursday. Asserted as "at most two" rather
        // than "exactly two" because a locale whose short weekday is a single
        // character is not a bug.
        assertTrue(chartLabels(bars(WEEK_DAYS)).all { it.length in 1..2 })
    }

    @Test
    fun `a month gets one label for every bar all the same`() {
        assertEquals(MONTH_DAYS, chartLabels(bars(MONTH_DAYS)).size)
    }

    @Test
    fun `but only three of them say anything`() {
        val labels = chartLabels(bars(MONTH_DAYS))
        assertEquals(3, labels.count { it.isNotEmpty() })
    }

    @Test
    fun `the first, the middle and today`() {
        val labels = chartLabels(bars(MONTH_DAYS))
        val shown = labels.indices.filter { labels[it].isNotEmpty() }
        assertEquals(listOf(0, MONTH_DAYS / 2, MONTH_DAYS - 1), shown)
    }

    @Test
    fun `today is labelled whatever the count`() {
        // The off by one this exists to catch: a rule written against the
        // count rather than the last index leaves the newest bar blank, and
        // the newest bar is the one the chart is opened for.
        for (count in listOf(8, 9, 14, 21, MONTH_DAYS, 31)) {
            val labels = chartLabels(bars(count))
            assertFalse("count $count", labels.last().isEmpty())
        }
    }

    @Test
    fun `the last label is the last bar's date`() {
        val list = bars(MONTH_DAYS)
        assertEquals(
            dateLabel(list.last().dayStartWallMs),
            chartLabels(list).last(),
        )
    }

    @Test
    fun `a single day is a single label`() {
        assertEquals(1, chartLabels(bars(1)).size)
    }

    @Test
    fun `no bars, no labels`() {
        assertTrue(chartLabels(emptyList()).isEmpty())
    }
}
