"""
What the timer should say, as a pure function.

The window code renders this and decides nothing. That split is the same one
the Android side uses for its ring: deciding what to show needs no toolkit, no
screen and no clock of its own, so it is a function over values with a test,
and the only thing left in the GTK file is drawing.

It also means the window and `focusctl` cannot disagree about the time
remaining, because neither of them works it out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .activity import Live, format_worked
from .tasks import Day, behind, may_start, progress_for, why_not_start
from .format import format_clock, format_span, format_time_of_day
from .plan import PhaseKind, Session

PHASE_LABELS = {
    PhaseKind.FOCUS: "Focus",
    PhaseKind.SHORT_BREAK: "Break",
    PhaseKind.LONG_BREAK: "Long break",
}

# Named roles rather than hex, so the window file owns the palette and this
# file stays free of anything to do with rendering.
ACCENT_FOCUS = "focus"
ACCENT_BREAK = "break"
ACCENT_IDLE = "idle"

# How often the overlay reads the session. It is autostarted at login and
# spends most of its life hidden with no session running, so it costs a file
# read a second then, and four a second only while there is a countdown on
# screen to keep smooth.
TICK_VISIBLE_MS = 250
TICK_HIDDEN_MS = 1_000


def tick_interval(visible: bool) -> int:
    return TICK_VISIBLE_MS if visible else TICK_HIDDEN_MS


@dataclass(frozen=True)
class OverlayState:
    """Everything on the floating timer, and whether it should be there."""

    visible: bool
    label: str
    clock: str
    detail: str
    accent: str
    progress: float
    blocking: tuple[str, ...] = ()

    #: Milliseconds until the last phase of the plan ends, breaks included.
    #: The clock counts down this block; this is the one that answers "how
    #: much work is left", which is a different question and the one you ask
    #: when deciding whether to start something else.
    #:
    #: Work, not time. It falls only while something can see you working, so
    #: the wall clock will always take at least this long and usually longer.
    session_remaining_ms: int = 0

    #: The soonest that could be, as a wall clock time, "07:42".
    #:
    #: The soonest, not the time. It assumes you work every second from here,
    #: which is the one assumption that makes a time computable at all. A
    #: duration answers how long and a time answers when, and the second is
    #: the one you compare against the rest of your day without arithmetic,
    #: so it is worth keeping even as a lower bound.
    finish_at: str = ""

    #: How far through the whole plan you are, breaks included.
    #:
    #: Separate from `progress`, which is this block only. The top bar draws
    #: this and the block strip draws the other, because two bars showing the
    #: same number is one bar's worth of information taking two bars of room.
    session_fraction: float = 0.0

    #: What is being held right now, in words, or "nothing".
    holding: str = "nothing"

    @property
    def tooltip(self) -> str:
        """
        The hover text, deliberately without the countdown.

        The clock is already on screen an inch away, and putting it here as
        well meant the text changed every second. A tooltip whose text is
        reset while it is showing never times out, so it sat on screen
        permanently and looked like a notification that would not go away.
        Without the clock this changes only when the phase does.
        """
        if not self.visible:
            return "No focus session is running"
        held = ", ".join(self.blocking) if self.blocking else "nothing"
        return f"{self.label}. Holding: {held}"


def overlay_state(
    session: Session | None,
    effective_ms: int,
    now_wall_ms: int,
    blocking: tuple[str, ...] = (),
) -> OverlayState:
    """
    The timer's contents at this instant.

    An absent session and a finished one both read as not visible, which is
    right here because the question is only what to draw. Everywhere a caller
    has to tell them apart, as the daemon must, the distinction is kept.
    """
    if session is None:
        return OverlayState(False, "Idle", "", "No session", ACCENT_IDLE, 0.0)

    snapshot = session.snapshot(effective_ms)
    if snapshot is None:
        return OverlayState(False, "Done", "", "Session finished", ACCENT_IDLE, 0.0)

    accent = ACCENT_FOCUS if snapshot.kind.is_focus else ACCENT_BREAK
    plan = session.settings.build_plan()
    done_ms = plan.start_of_phase_ms(snapshot.index) + snapshot.elapsed_in_phase_ms
    session_remaining_ms = max(0, plan.total_ms - done_ms)
    return OverlayState(
        visible=True,
        label=PHASE_LABELS[snapshot.kind],
        clock=format_clock(snapshot.remaining_ms),
        # The phase, then the whole session. Two numbers because they answer
        # different questions: the clock above says how much of this block
        # is left, and this says how much of the plan is, breaks included.
        #
        # Both are now amounts of work rather than amounts of time, so the
        # finish time is the earliest it could be and is labelled as such.
        # Saying "ends 19:42" of a figure that only moves while you type
        # would be the window making a promise the clock cannot keep.
        detail=(
            f"{snapshot.human_index} of {snapshot.total_phases}"
            f" \u00b7 {format_span(session_remaining_ms)} of work left"
            f" \u00b7 {format_time_of_day(now_wall_ms + session_remaining_ms)} earliest"
        ),
        accent=accent,
        progress=snapshot.fraction_done,
        blocking=blocking if snapshot.kind.is_focus else (),
        session_fraction=(
            min(1.0, max(0.0, done_ms / plan.total_ms)) if plan.total_ms > 0 else 0.0
        ),
        session_remaining_ms=session_remaining_ms,
        finish_at=format_time_of_day(now_wall_ms + session_remaining_ms),
        holding=", ".join(blocking) if (blocking and snapshot.kind.is_focus) else "nothing",
    )


# What the tracking badge is doing, as named states rather than colours, so
# the palette stays in the window files with the rest of the CSS.
BADGE_WORKING = "working"
BADGE_RESTING = "resting"
BADGE_OFF = "off"

# A filled circle when you are counted as working, hollow when you are not.
# Two glyphs of the same width, so the badge does not jump as it changes.
DOT_WORKING = "\u25cf"
DOT_RESTING = "\u25cb"


@dataclass(frozen=True)
class Badge:
    """The one line of tracking on the floating timer."""

    text: str
    state: str


def studied_badge(live: Live) -> Badge:
    """
    What the timer should say about the time you have actually worked.

    Four cases, and they are genuinely four rather than one with edge cases:
    no session but something done today, no session and nothing done, a
    session with no reading available, and a session being tracked. The third
    is the one worth keeping separate: it has to read as absent rather than as
    zero, because zero would be a claim about you and absent is a claim about
    the tracker.
    """
    if live.studied is None:
        if live.worked_today_ms <= 0:
            return Badge("", BADGE_OFF)
        return Badge(f"{format_worked(live.worked_today_ms)} today", BADGE_OFF)
    if not live.tracking:
        return Badge("not tracked", BADGE_OFF)
    dot = DOT_WORKING if live.working else DOT_RESTING
    return Badge(f"{dot} {format_worked(live.studied.worked_ms)}",
                 BADGE_WORKING if live.working else BADGE_RESTING)


# What a bar is doing, as named states so the palette stays in the window
# files with the rest of the CSS.
BAR_DAY = "day"
BAR_DESK = "desk"
BAR_DONE = "done"
BAR_CURRENT = "current"
BAR_NEXT = "next"
BAR_OPEN = "open"
BAR_UNKNOWN = "unknown"
BAR_STARVED = "starved"


@dataclass(frozen=True)
class BarRow:
    """One progress bar: a name, the figures around it, and how full it is."""

    label: str
    detail: str
    fraction: float
    state: str

    #: "5 h 59 min left", or empty when there is nothing left to say.
    remaining: str = ""

    #: False when nothing reported, so the percentages read "?" rather than
    #: 0.00%. Zero and unknown are different claims and a bar that showed
    #: 0.00% for both would be making the wrong one.
    measured: bool = True

    @property
    def shows_percent(self) -> bool:
        """
        False for a task with no time in the day, which has no percentage.

        Not the same as measured. Unknown means a figure exists and nothing
        reported it, so "?" is the honest mark. This means there is no figure
        to report: nothing divided by nothing is not a percentage, and the
        window should draw the space rather than fill it with a number.
        """
        return self.state != BAR_STARVED

    @property
    def done_percent(self) -> str:
        """
        Derived from the fraction, never stored beside it.

        Two decimals because that is what was asked for, and because on a six
        hour day one percent is three and a half minutes: a whole number would
        sit still for minutes at a time and look stuck.
        """
        return f"{self.fraction * 100:.2f}%" if self.measured else "?"

    @property
    def left_percent(self) -> str:
        return f"{(1 - self.fraction) * 100:.2f}%" if self.measured else "?"


@dataclass(frozen=True)
class BarBoard:
    """
    The day's bar and one per task, plus why the task bars may be empty.

    The note is the point of this type. Task bars at zero have two completely
    different causes, and a board that could not tell them apart would make
    the honest one look like the broken one.
    """

    day: BarRow
    tasks: tuple[BarRow, ...] = ()
    note: str = ""

    #: How much of this session's focus time you were actually at the desk,
    #: or None outside a focus block. A separate row rather than a line of
    #: prose, because it is the same shape of fact as the others: a part, a
    #: whole and a bar between them.
    desk: BarRow | None = None

    @property
    def any_tasks(self) -> bool:
        return bool(self.tasks)


def desk_row(live: Live) -> BarRow | None:
    """
    How much of this session's focus time you were really here for.

    None before any focus time has passed, because "0 of 0, 0%" is not a
    fact about you, it is a fact about the session having just started.
    """
    studied = live.studied
    if studied is None or studied.focus_elapsed_ms <= 0:
        return None
    return BarRow(
        label="At the desk",
        detail=f"{format_worked(studied.worked_ms)} / {format_worked(studied.focus_elapsed_ms)}",
        fraction=studied.share,
        state=BAR_DESK,
        # Only worth saying once it is a minute or more. Below that it is the
        # sampling interval rather than you having gone anywhere.
        remaining=(
            f"{format_worked(studied.unwatched_ms)} not watched"
            if studied.unwatched_ms >= 60_000
            else ""
        ),
    )


def bars_for(day: Day, live: Live) -> BarBoard:
    """
    Every bar to draw, from the configured day and the live figures.

    The day bar counts all the time you worked, whether or not a task claimed
    it, because the question it answers is "have I done my six hours" and time
    at the desk on something unrecognised was still time at the desk. The task
    bars count only time a task claimed, because that is their whole purpose.
    That is a deliberate inconsistency and the reason the two can disagree:
    six hours on the day bar with four across the task bars means two hours
    went somewhere nothing recognised.
    """
    worked_today = max(0, live.worked_today_ms)
    times = live.task_times

    if not day.tasks:
        return BarBoard(
            day=BarRow(
                label="Today",
                detail=format_worked(worked_today),
                fraction=0.0,
                state=BAR_UNKNOWN,
                measured=False,
            ),
            note="No tasks set, so there is nothing to divide the day into.",
            desk=desk_row(live),
        )

    total = day.total_ms
    day_left = max(0, total - worked_today)
    day_row = BarRow(
        label="Today",
        detail=f"{format_worked(worked_today)} / {format_worked(total)}",
        fraction=min(1.0, worked_today / total) if total > 0 else 0.0,
        state=BAR_DAY,
        remaining=f"{format_worked(day_left)} left" if day_left else "done",
    )

    rows = progress_for(day, times)
    next_up = behind(rows)
    attributed = sum(max(0, ms) for ms in times.values())

    bars = []
    for row in rows:
        if row.starved:
            # Crowded out by the tasks above it, and tested before everything
            # else including the current task. A task with no time in the day
            # is not finished and not in progress, and the blue "this is where
            # the next second goes" beside "0s / 0s" was the exact nonsense
            # this is here to stop. If the task you are on has no time in the
            # day, that is the thing worth seeing, not the highlight.
            state = BAR_STARVED
            detail = (
                "no time in the day"
                if row.worked_ms <= 0
                else f"{format_worked(row.worked_ms)}, not in the day"
            )
        elif row.name == live.chosen:
            # Where the next second is going. It beats both "done" and the
            # suggestion, because what is actually happening is more use than
            # what was planned, and seeing it is how you catch having left the
            # choice on the wrong task.
            # No "now" and no "of": the name has its own column beside this
            # one and the bar is already blue. Three ways of saying the same
            # thing in a strip 250 pixels wide left no room for the name,
            # which is the part you actually need to read.
            state = BAR_CURRENT
            detail = f"{format_worked(row.worked_ms)} / {format_worked(row.allocated_ms)}"
        elif not live.chosen and attributed <= 0 and worked_today > 0:
            # Worked, and nothing says on what. Drawn as unknown rather than
            # as nothing done, because the first is a setup problem and the
            # second would be an accusation.
            #
            # Only when nothing is selected. A task picked a minute ago has
            # earned nothing yet and that is an honest zero, not an unknown:
            # drawing it washed out told you the app had not noticed your
            # choice, which was the opposite of true.
            state = BAR_UNKNOWN
            detail = f"? / {format_worked(row.allocated_ms)}"
        elif row.done:
            state = BAR_DONE
            detail = "done"
        else:
            state = BAR_NEXT if next_up is not None and next_up.name == row.name else BAR_OPEN
            detail = f"{format_worked(row.worked_ms)} / {format_worked(row.allocated_ms)}"
        bars.append(
            BarRow(
                label=row.name,
                detail=detail,
                fraction=0.0 if state == BAR_STARVED else row.fraction,
                state=state,
                remaining=(
                    ""
                    if state in (BAR_UNKNOWN, BAR_STARVED)
                    else ("done" if row.done else f"{format_worked(row.remaining_ms)} left")
                ),
                measured=state != BAR_UNKNOWN,
            )
        )

    note = ""
    if not live.chosen and attributed <= 0 and worked_today > 0:
        note = (
            "No task is selected, so the time is counted but not claimed. "
            "Pick one with focusctl on 1."
        )
    elif attributed <= 0 and worked_today > 0:
        note = (
            "Nothing claimed any time yet. The day bar above is real."
        )
    elif worked_today > attributed and attributed > 0:
        note = f"{format_worked(worked_today - attributed)} worked on nothing recognised."

    return BarBoard(day=day_row, tasks=tuple(bars), note=note, desk=desk_row(live))


# What one block of the plan is doing, as named states so the palette stays
# in the window files with the rest of the CSS.
SEGMENT_DONE = "done"
SEGMENT_CURRENT = "current"
SEGMENT_TODO = "todo"


@dataclass(frozen=True)
class Segment:
    """
    One phase of the plan, as something to draw a box for.

    This exists because a single bar creeping from one edge of a window to
    the other says almost nothing about a two hour session. Four blocks with
    three breaks between them is what the plan actually is, and seeing the
    third box fill while two sit finished behind it is the difference
    between a timer you endure and a thing you are getting through.
    """

    kind: PhaseKind
    state: str
    #: How much of this block is done, 0 for a future one and 1 for a past one.
    fraction: float
    duration_ms: int
    #: The phase's position in the plan, from zero, matching FocusPlan.phases.
    index: int

    @property
    def is_focus(self) -> bool:
        return self.kind.is_focus


@dataclass(frozen=True)
class SegmentBoard:
    """The plan as boxes, plus the count that makes it feel like progress."""

    segments: tuple[Segment, ...] = ()

    #: Focus blocks finished, and how many there are. Breaks are not counted:
    #: nobody is proud of having had a break, and a figure that goes up for
    #: resting would cheapen the one that goes up for working.
    blocks_done: int = 0
    blocks_total: int = 0

    #: Which focus block is running, from one, or zero during a break.
    block_now: int = 0

    @property
    def any(self) -> bool:
        return bool(self.segments)

    @property
    def caption(self) -> str:
        """
        One line of credit, phrased for the state it is in.

        Four phrasings because they are four different moments, and one
        generic sentence would be wrong in three of them. The finished case
        is the point of the whole strip: it is the only line in this app that
        exists purely to feel good.
        """
        if not self.segments:
            return ""
        if self.blocks_done >= self.blocks_total:
            return f"All {self.blocks_total} blocks done"
        if self.block_now:
            return f"Block {self.block_now} of {self.blocks_total} \u00b7 {self.blocks_done} done"
        if self.blocks_done:
            return f"{self.blocks_done} of {self.blocks_total} done \u00b7 on a break"
        return f"{self.blocks_total} blocks to go"


def segments_for(session: Session | None, effective_ms: int) -> SegmentBoard:
    """
    The plan as a row of boxes at this instant.

    An empty board when nothing is running, rather than a row of empty
    boxes. Before a session starts the plan is still being chosen, so
    drawing one would be showing you a shape that is about to change.

    A finished but uncleared session reports every block done, which is the
    honest reading: the work happened, the daemon simply has not tidied up.
    """
    if session is None:
        return SegmentBoard()

    plan = session.settings.build_plan()
    focus_total = sum(1 for phase in plan.phases if phase.kind.is_focus)
    snapshot = session.snapshot(effective_ms)

    if snapshot is None:
        return SegmentBoard(
            segments=tuple(
                Segment(phase.kind, SEGMENT_DONE, 1.0, phase.duration_ms, index)
                for index, phase in enumerate(plan.phases)
            ),
            blocks_done=focus_total,
            blocks_total=focus_total,
        )

    segments = []
    blocks_done = 0
    block_now = 0
    for index, phase in enumerate(plan.phases):
        if index < snapshot.index:
            state, fraction = SEGMENT_DONE, 1.0
            if phase.kind.is_focus:
                blocks_done += 1
        elif index == snapshot.index:
            state, fraction = SEGMENT_CURRENT, snapshot.fraction_done
            if phase.kind.is_focus:
                block_now = blocks_done + 1
        else:
            state, fraction = SEGMENT_TODO, 0.0
        segments.append(Segment(phase.kind, state, fraction, phase.duration_ms, index))

    return SegmentBoard(
        segments=tuple(segments),
        blocks_done=blocks_done,
        blocks_total=focus_total,
        block_now=block_now,
    )


#: Narrowest a block may be drawn, in pixels or dp.
#:
#: A five minute break beside a fifty minute block is a twentieth of the row,
#: which at any sane window width is a line rather than a box. The minimum is
#: what keeps it a box, at the cost of the row no longer being exactly to
#: scale. That trade is deliberate: the strip is there to be counted, and a
#: block you cannot see cannot be counted.
SEGMENT_MIN_WIDTH = 5.0


def segment_widths(
    durations_ms: Sequence[int],
    usable: float,
    minimum: float = SEGMENT_MIN_WIDTH,
) -> tuple[float, ...]:
    """
    How wide to draw each block, given the room left after the gaps.

    Proportional to the durations, then floored at `minimum`, then the
    overshoot that floor created taken back off whatever is widest. Scaling
    everything down instead would undo the floor that was just applied, which
    is the obvious implementation and is wrong.

    `usable` is the width already net of the gaps between blocks, because the
    gaps are a drawing decision and this is not a drawing function. Pure
    arithmetic, so the laptop and the phone can share it rather than each
    rounding a two hour plan its own way: the strip is the one thing on both
    screens that is a picture of the same plan, and two pictures that disagree
    would be worse than one.

    The result always sums to `usable` or less, and never gives a block less
    than `minimum`, unless `usable` itself cannot pay for the minimums. In
    that last case every block gets the minimum and the row is wider than the
    window: a clipped row still reads as a count, which an empty one does not.
    """
    count = len(durations_ms)
    if count == 0:
        return ()
    room = max(1.0, float(usable))
    # A zero or negative duration cannot happen through Phase, which refuses
    # one, but this takes a plain sequence so it does not get to assume that.
    safe = [max(1, int(ms)) for ms in durations_ms]
    total = sum(safe)
    widths = [max(minimum, room * ms / total) for ms in safe]

    overshoot = sum(widths) - room
    while overshoot > 0.5:
        widest = max(range(count), key=lambda i: widths[i])
        take = min(overshoot, widths[widest] - minimum)
        if take <= 0:
            # Every block is already at the minimum, so there is nothing left
            # to give back. The row overflows, which is the honest outcome.
            break
        widths[widest] -= take
        overshoot -= take
    return tuple(widths)


@dataclass(frozen=True)
class Controls:
    """
    What the timer's hover controls should offer at this instant.

    Which buttons exist never changes, only whether they can be used. A row
    that gains and loses buttons would resize the window under the pointer,
    and a control that vanishes as you reach for it is worse than one that is
    there and greyed.
    """

    shown: bool
    can_start: bool
    can_stop: bool
    start_tooltip: str
    stop_tooltip: str

    #: Why start is refused, in words, or empty. Shown in the window rather
    #: than only as a tooltip: a greyed button with no reason beside it is
    #: the app refusing to say what it wants.
    blocked_reason: str = ""

    #: Whether the close button closes the timer or only hides it, and the
    #: words for whichever it is.
    #:
    #: Mid session it hides, because this window is the only thing on this
    #: machine that watches whether you are working and a focus phase now
    #: advances by nothing else. A timer that quit would leave a block that
    #: no amount of typing could finish, which is the one failure worth
    #: designing a button around.
    closes: bool = True
    close_tooltip: str = "Close the timer"


def controls_for(session: Session | None, effective_ms: int,
                 hovered: bool, day: Day | None = None,
                 choice: str = "") -> Controls:
    """
    Start is offered only when nothing is running and a task has been
    chosen; stop only when something is. Both need root, which is the point
    rather than an inconvenience.

    The task requirement is not a formality. A session with no task attached
    counts hours against nothing, so the bars that are supposed to tell you
    whether the day went where you meant it to stay empty, and the app
    quietly becomes a clock. Choosing None is still allowed, and is a
    different act from not choosing: you said it.

    There is no pause. A pause reachable without a password is a way to end a
    focus phase without one, and ending a focus phase without one is the
    single thing this project exists to prevent.
    """
    running = session is not None and session.snapshot(effective_ms) is not None
    allowed = may_start(day, choice) if day is not None else True
    reason = why_not_start(day, choice) if day is not None else ""
    if running:
        start_tooltip = "A session is already running"
    elif not allowed:
        start_tooltip = reason
    else:
        start_tooltip = "Start a focus session (asks for your password)"
    return Controls(
        shown=hovered,
        can_start=not running and allowed,
        can_stop=running,
        start_tooltip=start_tooltip,
        stop_tooltip=(
            "End this session early (asks for your password)" if running else "Nothing to stop"
        ),
        blocked_reason="" if running or allowed else reason,
        closes=not running,
        close_tooltip=(
            "Hide the timer · it keeps counting, because the session "
            "cannot go on without it"
            if running
            else "Close the timer"
        ),
    )
