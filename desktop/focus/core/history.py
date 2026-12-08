"""
What the last few weeks of work add up to, as one bar per day.

This is a deliberate mirror of android/app/src/main/java/dev/rakshit/focuslock/
core/History.kt. Both devices draw the same chart from the same records, so
the arithmetic lives here, is generated into a fixture by tools/write_history.py
and is tested on both sides against that fixture. A figure that reads one way
on the laptop and another on the phone is two facts, not one.

Everything in this file is pure. Nothing here asks what day it is.

That last point is not tidiness, it is what keeps the fixture honest. Bucketing
a timestamp into a day needs a timezone, the developer is in IST and CI runs in
UTC, so a fixture built from local midnights would pass on one machine and fail
on the other for no reason anyone could see. The day boundaries are therefore
an argument: the caller, which already knows the machine's zone, hands them in,
and every case in the fixture states its own. See window() for the one piece of
calendar arithmetic that remains and why it is safe here.

The goal is one number. The chart asks for a dotted line at six hours and three
colours whose edges are six hours and three, and three is not a second setting:
it is half the first. Writing it down twice would let a budget change move the
line without moving the colour under it, and nothing would complain. So the
whole scale derives from daily_minutes, which already exists in your config and
already defaults to 360.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Iterable, Sequence

from .activity import Record, format_worked
from .plan import MINUTE_MS
from .tasks import clamp_daily_minutes

#: One day, in milliseconds.
DAY_MS = 86_400_000

#: The share of the goal that separates a day worth calling partial from a day
#: that got away. Half, which is where the asked-for three hours falls out of a
#: six hour goal, rather than a second number to keep in step with the first.
PARTIAL_SHARE = 0.5

#: How many days the chart shows by default, and the longer view behind it.
#: Seven fits a phone's width with room for a label under every bar; thirty is
#: the shortest window in which a weekly average means anything.
WEEK_DAYS = 7
MONTH_DAYS = 30


class DayState(enum.Enum):
    """
    How one day went, against the goal.

    Three states rather than a number because the colour is a conclusion and
    the UI should not be the thing that draws it. Both devices map these to
    their own palette, which is the only part that is allowed to differ.
    """

    MET = "met"
    PARTIAL = "partial"
    MISSED = "missed"


def state_for(worked_ms: int, goal_ms: int, partial_share: float = PARTIAL_SHARE) -> DayState:
    """
    Which state a day's work falls in.

    A goal of zero or less would make every day met by division, so it is
    treated as "no goal set" and nothing is ever met: a chart that says you
    hit a target you never set is worse than one that says nothing.
    """
    if goal_ms <= 0:
        return DayState.MISSED
    if worked_ms >= goal_ms:
        return DayState.MET
    if worked_ms >= goal_ms * partial_share:
        return DayState.PARTIAL
    return DayState.MISSED


@dataclass(frozen=True)
class DayBar:
    """
    One day's bar.

    worked_ms is the part of the day your last key or mouse move was under
    ten seconds ago. watched_ms is the part something was actually looking,
    which is not the same as the part of the day that passed: a focus block
    with the timer closed is neither worked nor watched, because nothing was
    there to have an opinion.

    The gap between them is the day's sitting without working, and it is the
    one figure the chart could not show before: a bar could say you did three
    hours and not whether that took three hours or eight.
    """

    day_start_wall_ms: int
    worked_ms: int = 0
    watched_ms: int = 0
    goal_ms: int = 0

    @property
    def state(self) -> DayState:
        return state_for(self.worked_ms, self.goal_ms)

    @property
    def share(self) -> float:
        """
        Worked over the goal, clamped into zero to one, for a bar's height.

        Clamped because a ten hour day against a six hour goal is a full bar
        and not one that overflows the chart. The figure itself is still there
        in worked_ms for anyone who wants to say "ten hours".
        """
        if self.goal_ms <= 0:
            return 0.0
        return min(1.0, max(0.0, self.worked_ms / self.goal_ms))

    @property
    def met(self) -> bool:
        return self.state is DayState.MET

    def height(self, scale_ms: int) -> float:
        """
        How tall to draw this bar, as a fraction of the plot, against a scale
        the whole chart shares.

        Separate from share, which is worked over the goal and is clamped,
        because the two answer different questions. share is "how much of the
        goal is done" and a twelve hour day is all of it. This is "how tall on
        this chart", and a twelve hour day has to be visibly taller than a six
        hour one or the target line is decoration: the first drawing capped
        every bar at the goal and an eight hour day was indistinguishable from
        a six hour one.
        """
        if scale_ms <= 0:
            return 0.0
        return min(1.0, max(0.0, self.worked_ms / scale_ms))

    @property
    def idle_ms(self) -> int:
        """
        Watched and not working: sat in a focus block, doing nothing.

        Clamped at zero rather than allowed to go negative. The two figures
        are credited from the same span so worked can never exceed watched by
        arithmetic, but they survive a round trip through a file and a wire,
        and a negative gap drawn on a chart is a bar growing downwards.
        """
        return max(0, self.watched_ms - self.worked_ms)

    @property
    def effective_percent(self) -> int | None:
        """
        What share of the watched time was worked, as a whole percent.

        None, not zero, when nothing was watched. A day the tracker never saw
        is not a day you idled through, and the two have to look different or
        a week with the timer closed reads as a week of sitting still.

        A percent rather than a fraction, and rounded here rather than at each
        chart, because this figure is read out in words that both devices have
        to word identically. Half up, written out, because Python rounds half
        to even and Java rounds half up, and a figure that differs by one
        between the two devices on exactly the days it lands on a half is the
        worst kind of bug to go looking for.
        """
        if self.watched_ms <= 0:
            return None
        share = min(1.0, max(0.0, self.worked_ms / self.watched_ms))
        return int(share * 100 + 0.5)

    def watched_height(self, scale_ms: int) -> float:
        """
        How tall to draw the backdrop, on the same scale as the bar itself.

        Same clamp as height() because it is the same question asked of the
        other figure, and it has to share the scale or the backdrop and the
        bar in front of it would be two charts drawn on top of each other.
        """
        if scale_ms <= 0:
            return 0.0
        return min(1.0, max(0.0, self.watched_ms / scale_ms))

    @property
    def worked(self) -> str:
        return format_worked(self.worked_ms)


def window(newest_day_start_ms: int, days: int) -> tuple[int, ...]:
    """
    The day starts the chart covers, oldest first, ending on the newest.

    Stepping by a fixed day is correct wherever the clocks do not move, which
    is true of IST and of every zone this project runs in. It is written here
    rather than left to the caller so that both devices step identically: a
    phone that built its own sequence with calendar arithmetic and a laptop
    that subtracted a day would disagree twice a year, and the disagreement
    would look like lost work rather than like a timezone.

    A caller in a zone with daylight saving should build the sequence from its
    own calendar and pass it to history_for, which takes the days as given.
    """
    count = max(1, int(days))
    newest = int(newest_day_start_ms)
    return tuple(newest - (count - 1 - index) * DAY_MS for index in range(count))


def bars_for(
    records: Iterable[Record],
    day_starts: Sequence[int],
    goal_ms: int,
) -> tuple[DayBar, ...]:
    """
    One bar per day in day_starts, in that order.

    A day with no work gets a bar of zero rather than being left out. Skipping
    it would close the gap in the chart, so a week with Tuesday missing would
    read as six consecutive days, and the streak counted from it would be a
    lie. The gap is the information.

    Records older than the window, or newer than its last day, are ignored
    rather than folded into the nearest bar.
    """
    if not day_starts:
        return ()
    starts = [int(value) for value in day_starts]
    worked = {start: 0 for start in starts}
    watched = {start: 0 for start in starts}
    oldest = starts[0]
    # The last day runs to the end of its own day, not to the next start in
    # the sequence, so today's work counts on a sequence that ends today.
    newest_end = starts[-1] + DAY_MS

    for record in records:
        at = int(record.start_wall_ms)
        if at < oldest or at >= newest_end:
            continue
        # Integer arithmetic rather than a search: the sequence is contiguous
        # and a day apart, which window() guarantees and a caller passing its
        # own calendar days also satisfies.
        index = (at - oldest) // DAY_MS
        if index < 0 or index >= len(starts):
            continue
        start = starts[index]
        worked[start] += max(0, int(record.worked_ms))
        watched[start] += max(0, int(record.watched_ms))

    return tuple(
        DayBar(
            day_start_wall_ms=start,
            worked_ms=worked[start],
            watched_ms=watched[start],
            goal_ms=goal_ms,
        )
        for start in starts
    )


def current_streak(bars: Sequence[DayBar]) -> int:
    """
    How many days up to now have met the goal, counting back.

    The last bar is the day in progress, and a day in progress has almost
    never met the goal yet. Counting it as a miss would show a streak of zero
    every morning and reset a run of good days at midnight, which is the
    opposite of what a streak is for. So an unmet last day is passed over and
    the count starts from the day before it.

    Passed over, not forgiven: a day before the last one that did not meet the
    goal ends the streak, and once the last day does meet it, it joins.
    """
    if not bars:
        return 0
    index = len(bars) - 1
    if not bars[index].met:
        index -= 1
    count = 0
    while index >= 0 and bars[index].met:
        count += 1
        index -= 1
    return count


def longest_streak(bars: Sequence[DayBar]) -> int:
    """The longest run of days that met the goal anywhere in the window."""
    best = 0
    run = 0
    for bar in bars:
        run = run + 1 if bar.met else 0
        best = max(best, run)
    return best


@dataclass(frozen=True)
class History:
    """
    The whole chart: the bars, and the figures that go beside them.

    Every figure is derived rather than stored, for the same reason the phase
    is derived from the plan in plan.py: two devices that each keep their own
    copy of a total will eventually disagree, and there is no way to tell
    which one is right.
    """

    bars: tuple[DayBar, ...]
    goal_ms: int

    @property
    def days(self) -> int:
        return len(self.bars)

    @property
    def total_ms(self) -> int:
        return sum(bar.worked_ms for bar in self.bars)

    @property
    def watched_ms(self) -> int:
        return sum(bar.watched_ms for bar in self.bars)

    @property
    def idle_ms(self) -> int:
        """
        Sitting without working, summed day by day rather than in total.

        Day by day because each day's gap is clamped at zero on its own. A
        total of totals would let one day where worked somehow exceeded
        watched quietly pay for another day's idling.
        """
        return sum(bar.idle_ms for bar in self.bars)

    @property
    def busiest_ms(self) -> int:
        """The longest watched day, which is what the backdrop has to fit."""
        return max((bar.watched_ms for bar in self.bars), default=0)

    @property
    def effective_percent(self) -> int | None:
        """The window's worked share of its watched time. See DayBar's."""
        if self.watched_ms <= 0:
            return None
        share = min(1.0, max(0.0, self.total_ms / self.watched_ms))
        return int(share * 100 + 0.5)

    @property
    def average_ms(self) -> int:
        """
        Worked per day across the window, counting the days you did nothing.

        Counting them is the point. An average over only the days you worked
        answers "how long is a working day", which flatters a week with four
        days off in it; this answers "how much am I getting done", which is
        what a six hour goal is about.
        """
        if not self.bars:
            return 0
        return self.total_ms // self.days

    @property
    def weekly_average_ms(self) -> int:
        """
        The same rate, stated per week, which is what "average weekly" means.

        Scaled from the total rather than from the daily average, which is not
        the same sum once the division rounds. Seven times a floored daily
        figure reported "17 h 59 min a week" beside a total of "18 h" for a
        window of exactly seven days, and two figures that must be equal
        differing by a minute is the kind of thing that gets looked at for an
        hour before anyone believes it is rounding.

        Defined for a window of any length, and it does not jump when the
        window crosses a seventh day.
        """
        if not self.bars:
            return 0
        return self.total_ms * WEEK_DAYS // self.days

    @property
    def week_ms(self) -> int:
        """The last seven days of the window, or all of it if it is shorter."""
        return sum(bar.worked_ms for bar in self.bars[-WEEK_DAYS:])

    @property
    def previous_week_ms(self) -> int:
        """
        The seven days before those, or zero when the window does not hold
        them. Zero rather than a short sum: comparing this week against four
        days of last week reports a fall that did not happen.
        """
        if self.days < 2 * WEEK_DAYS:
            return 0
        return sum(bar.worked_ms for bar in self.bars[-2 * WEEK_DAYS:-WEEK_DAYS])

    @property
    def week_change_ms(self) -> int:
        """This week against last, positive for better. Zero when unknown."""
        if self.previous_week_ms <= 0:
            return 0
        return self.week_ms - self.previous_week_ms

    @property
    def scale_ms(self) -> int:
        """
        What the top of the chart is worth.

        The goal, or the best day if you beat it, plus a tenth so the tallest
        bar does not touch the ceiling. Decided here rather than in each chart
        because two devices scaling the same records differently would draw
        the same fortnight as two different shapes, which is the thing this
        module exists to prevent.

        Never zero: a chart with no goal and no work still has to divide by
        something, and every bar in it is zero anyway.

        The busiest watched day counts towards the top as well as the best
        worked one, because the backdrop is drawn on this scale too and a
        backdrop taller than the ceiling is clipped flat, which reads as a
        short day rather than as a long one.
        """
        top = max(self.goal_ms, self.best_ms, self.busiest_ms)
        if top <= 0:
            return 1
        return top + top // 10

    @property
    def goal_height(self) -> float:
        """Where the dotted line sits, as a fraction of the plot."""
        if self.scale_ms <= 0:
            return 0.0
        return min(1.0, max(0.0, self.goal_ms / self.scale_ms))

    @property
    def days_met(self) -> int:
        return sum(1 for bar in self.bars if bar.met)

    @property
    def best_ms(self) -> int:
        return max((bar.worked_ms for bar in self.bars), default=0)

    @property
    def streak(self) -> int:
        return current_streak(self.bars)

    @property
    def best_streak(self) -> int:
        return longest_streak(self.bars)

    def describe_total(self) -> str:
        if not self.bars:
            return "Nothing tracked yet"
        return f"{format_worked(self.total_ms)} over {self.days} days"

    def describe_average(self) -> str:
        return f"{format_worked(self.average_ms)} a day · {format_worked(self.weekly_average_ms)} a week"

    def describe_goal(self) -> str:
        """
        How often the goal was met, worded so that one day is not "1 days".

        The goal itself is named rather than assumed, because the reader is
        being told how they did against a number they set and may have
        changed since.
        """
        if not self.bars:
            return "No goal set" if self.goal_ms <= 0 else f"Goal {format_worked(self.goal_ms)}"
        day_word = "day" if self.days_met == 1 else "days"
        return f"Goal met {self.days_met} of {self.days} {day_word}"

    def describe_streak(self) -> str:
        if self.streak <= 0:
            if self.best_streak <= 0:
                return "No streak yet"
            return f"No streak · best {self.best_streak}"
        day_word = "day" if self.streak == 1 else "days"
        if self.best_streak > self.streak:
            return f"{self.streak} {day_word} running · best {self.best_streak}"
        return f"{self.streak} {day_word} running"

    def describe_effort(self) -> str:
        """
        The sitting against the working, which is the point of the backdrop.

        Worded as the share first and the waste second, because the share is
        the figure you watch move and the waste is the one that stings. Says
        "in focus blocks" rather than "today", and that qualifier is load
        bearing: watched time is only ever credited inside a focus phase, so
        this is not a claim about the hours of your day, it is a claim about
        the hours you told the timer you were working.
        """
        percent = self.effective_percent
        if percent is None:
            return "Nothing watched yet"
        if self.idle_ms <= 0:
            # "0s idle" is a true sentence nobody wants to read.
            return f"{percent}% effective"
        return f"{percent}% effective · {format_worked(self.idle_ms)} idle in focus blocks"

    def describe_week(self) -> str:
        """
        This week against last, or just this week when there is no last.

        Said in words rather than as a signed number because a bare "-2h 10m"
        beside a figure is read as the figure being negative about a third of
        the time, which is a bug report waiting to happen.
        """
        this_week = format_worked(self.week_ms)
        change = self.week_change_ms
        if change == 0:
            return f"{this_week} this week"
        direction = "up" if change > 0 else "down"
        return f"{this_week} this week · {direction} {format_worked(abs(change))}"


def history_for(
    records: Iterable[Record],
    day_starts: Sequence[int],
    daily_minutes: int,
) -> History:
    """
    The chart for a window of days.

    daily_minutes is taken through the same clamp the rest of the project
    uses, so a goal edited to nonsense in a config file cannot produce a
    chart whose colours mean nothing.
    """
    goal_ms = clamp_daily_minutes(daily_minutes) * MINUTE_MS
    return History(
        bars=bars_for(records, day_starts, goal_ms),
        goal_ms=goal_ms,
    )


@dataclass(frozen=True)
class DayTotal:
    """
    One day's figures as one device tells another.

    The chart is drawn from records, but records are sessions and there can be
    two hundred of them. A day total is the same information at the resolution
    the chart actually uses, which is thirty rows rather than two hundred, and
    it carries no task breakdown because the chart does not draw one.

    The goal is deliberately not here. It travels once, in the day's settings,
    so there is one number to be wrong about rather than one per bar.
    """

    day_start_wall_ms: int
    worked_ms: int = 0
    watched_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "day_start_wall_ms": int(self.day_start_wall_ms),
            "worked_ms": int(self.worked_ms),
            "watched_ms": int(self.watched_ms),
        }

    @staticmethod
    def from_dict(raw: object) -> "DayTotal | None":
        """Never raises. Anything unreadable is not a day."""
        if not isinstance(raw, dict):
            return None
        try:
            day_start = int(raw["day_start_wall_ms"])
        except (KeyError, TypeError, ValueError):
            return None
        try:
            worked = max(0, int(raw.get("worked_ms", 0)))
            watched = max(0, int(raw.get("watched_ms", 0)))
        except (TypeError, ValueError):
            return None
        return DayTotal(day_start_wall_ms=day_start, worked_ms=worked, watched_ms=watched)


def totals_for(records: Iterable[Record], day_starts: Sequence[int]) -> tuple[DayTotal, ...]:
    """
    The window as day totals, ready to send.

    Built from bars_for rather than from its own loop over the records, so
    there is one piece of bucketing arithmetic in this file and not two that
    could drift. The goal is passed as zero because a total has no state and
    nothing here reads one.
    """
    return tuple(
        DayTotal(
            day_start_wall_ms=bar.day_start_wall_ms,
            worked_ms=bar.worked_ms,
            watched_ms=bar.watched_ms,
        )
        for bar in bars_for(records, day_starts, 0)
    )


def encode_totals(totals: Iterable[DayTotal]) -> list[dict]:
    return [total.to_dict() for total in totals]


def parse_totals(raw: object) -> tuple[DayTotal, ...]:
    """
    Day totals off the wire, oldest first, or nothing.

    Unreadable rows are dropped rather than failing the whole list, for the
    same reason the tab list drops a bad tab: a chart missing a day is worth
    more than no chart, and an older or newer build sending a row this one
    cannot read should cost that row and nothing else.

    Sorted here rather than trusted, because every figure downstream assumes
    oldest first and nothing on the wire enforces it.
    """
    if not isinstance(raw, list):
        return ()
    found = []
    for row in raw[:MONTH_DAYS * 2]:
        total = DayTotal.from_dict(row)
        if total is not None:
            found.append(total)
    return tuple(sorted(found, key=lambda total: total.day_start_wall_ms))


def bars_from_totals(
    totals: Iterable[DayTotal],
    day_starts: Sequence[int],
    goal_ms: int,
) -> tuple[DayBar, ...]:
    """
    The same bars, from day totals instead of records.

    A receiver has totals and a sender has records, and both have to draw the
    identical chart. That invariant is tested rather than assumed: see
    test_history.py, which asserts the two routes agree for every case in the
    fixture's own scenarios.

    A total for a day outside the window is ignored, exactly as a record for
    such a day is.
    """
    if not day_starts:
        return ()
    starts = [int(value) for value in day_starts]
    by_day = {start: (0, 0) for start in starts}
    for total in totals:
        key = int(total.day_start_wall_ms)
        if key not in by_day:
            continue
        worked, watched = by_day[key]
        by_day[key] = (
            worked + max(0, int(total.worked_ms)),
            watched + max(0, int(total.watched_ms)),
        )
    return tuple(
        DayBar(
            day_start_wall_ms=start,
            worked_ms=by_day[start][0],
            watched_ms=by_day[start][1],
            goal_ms=goal_ms,
        )
        for start in starts
    )


def history_from_totals(
    totals: Iterable[DayTotal],
    day_starts: Sequence[int],
    daily_minutes: int,
) -> History:
    """The chart a receiver draws, from what the sender said."""
    goal_ms = clamp_daily_minutes(daily_minutes) * MINUTE_MS
    return History(bars=bars_from_totals(totals, day_starts, goal_ms), goal_ms=goal_ms)


#: How long a sent chart stays worth drawing, in milliseconds.
#:
#: Much longer than a progress report's two minutes, and deliberately. That
#: one is a figure for today which is wrong the moment it is stale; this is a
#: chart of whole days, which does not go wrong in ten minutes. The only thing
#: on the other side of the test is the phone's own records, which cover less,
#: so preferring a slightly old laptop answer is preferring the better one.
HISTORY_STALE_MS = 600_000


@dataclass(frozen=True)
class HistoryReport:
    """
    The chart as one device tells another: the days, and the goal to judge
    them against.

    The goal travels with the days rather than being looked up separately, so
    the details screen is one request and cannot draw bars against a goal
    from a different moment than the bars themselves.
    """

    days: tuple[DayTotal, ...] = ()
    daily_minutes: int = 0
    reported_wall_ms: int = 0

    def fresh(self, now_wall_ms: int, stale_ms: int = HISTORY_STALE_MS) -> bool:
        """
        Whether this is still worth drawing.

        Stale and from-the-future both read as not fresh, as everywhere else
        in this project: a report from ahead of the clock is a machine whose
        time moved, not a very recent one.
        """
        age = now_wall_ms - self.reported_wall_ms
        return 0 <= age <= stale_ms

    def to_dict(self) -> dict:
        return {
            "days": encode_totals(self.days),
            "daily_minutes": int(self.daily_minutes),
            "reported_wall_ms": int(self.reported_wall_ms),
        }

    @staticmethod
    def from_dict(raw: object, now_wall_ms: int) -> "HistoryReport | None":
        """
        Never raises. Anything without a readable day is no report at all.

        now_wall_ms stands in for a missing or unusable timestamp, the same
        way parse_report treats one, so a sender that forgot to stamp its
        message is treated as having just spoken rather than as having spoken
        in 1970 and being instantly stale.
        """
        if not isinstance(raw, dict):
            return None
        days = parse_totals(raw.get("days"))
        if not days:
            return None
        try:
            minutes = int(raw.get("daily_minutes", 0))
        except (TypeError, ValueError):
            minutes = 0
        stamp = raw.get("reported_wall_ms")
        try:
            reported = int(stamp)
        except (TypeError, ValueError):
            reported = int(now_wall_ms)
        if reported <= 0:
            reported = int(now_wall_ms)
        return HistoryReport(
            days=days,
            daily_minutes=clamp_daily_minutes(minutes),
            reported_wall_ms=reported,
        )

    def chart(self, day_starts: Sequence[int]) -> History:
        """The chart this report draws, over the days the receiver asks for."""
        return history_from_totals(self.days, day_starts, self.daily_minutes)
