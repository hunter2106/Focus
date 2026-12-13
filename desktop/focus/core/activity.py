"""
How much of a focus phase you were actually at the desk for.

A session says you worked for 55 minutes. That is a promise the plan makes,
not a fact about you: the timer runs just as happily while you are in the
kitchen. This file is the fact. It turns a stream of "how long since the last
key or mouse movement" readings into minutes actually worked.

Everything here is pure. Time is passed in, the idle reading is passed in, and
nothing reads a clock, a file or a session of its own. The one piece of
arithmetic that matters, credit_ms, is four lines, and every judgement the
tracker makes is that function. There is no running total kept anywhere else
that could disagree with it.

The rule, stated once: you are working at an instant when your last input was
less than the threshold ago. Nothing else counts, and that definition is the
only place the threshold appears.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from .format import format_span
from .plan import MINUTE_MS, FocusPlan, PhaseKind

# How long a stillness has to last before it stops counting as work. Below
# this you are reading a line or thinking; above it you have left.
#
# Fifteen seconds, and the same fifteen everywhere: it is also how long the
# clock may stand still before the timer says so, in QUIET_MS. Two numbers
# for one pause meant the dot went hollow at ten while the line underneath
# still counted the silence from fifteen, and nothing on screen agreed about
# when a pause had become an absence.
#
# It is the forgiving end of what was asked for, and still short enough to be
# honest: reading a page of a book without touching anything will be scored
# as not working, and that is a real limit of measuring attention through a
# keyboard rather than a bug to be tuned away.
IDLE_THRESHOLD_MS = 15_000
THRESHOLD_RANGE = (5_000, 120_000)

# A span longer than this is not credited at all, in either direction. The
# tracker samples about once a second, so a thirty second gap means something
# stopped watching: the machine suspended, the timer was closed, the process
# was starved. None of those are evidence that you were working, and none are
# evidence that you were not, so the span is recorded as unwatched instead of
# being guessed at. This is what makes "watched" and "worked" separate numbers.
MAX_GAP_MS = 30_000


def clamp_threshold(ms: int) -> int:
    low, high = THRESHOLD_RANGE
    return max(low, min(high, int(ms)))


def is_working(idle_ms: int, threshold_ms: int = IDLE_THRESHOLD_MS) -> bool:
    """Whether this instant counts, which is the whole definition."""
    return 0 <= int(idle_ms) < threshold_ms


@dataclass(frozen=True)
class Sample:
    """One reading: the wall clock, and how long since the last input."""

    now_ms: int
    idle_ms: int

    @property
    def last_input_ms(self) -> int:
        """When the last key or movement happened, on the same clock."""
        return self.now_ms - max(0, self.idle_ms)


def credit_ms(
    previous: Sample,
    current: Sample,
    threshold_ms: int = IDLE_THRESHOLD_MS,
    max_gap_ms: int = MAX_GAP_MS,
) -> tuple[int, int]:
    """
    (worked, watched) milliseconds to add for the span between two readings.

    Watched is the whole span. Worked is the part of it where the last input
    was less than the threshold ago, and that part can be worked out exactly
    rather than estimated, because between two readings the idle time only
    ever grows or resets to zero. So the instants that count are those before
    last_input + threshold, and the credit is where that moment falls:

      past the end of the span   the whole span counts, you were active in it
      inside the span            the part up to it counts, you stopped partway
      before the span began      none of it counts, you were already away

    All three are the same clamp, which is why this is one expression rather
    than three branches with three chances to be wrong.
    """
    span = current.now_ms - previous.now_ms
    if span <= 0 or span > max_gap_ms:
        # Backwards clocks, repeated readings and unwatched gaps all credit
        # nothing, including nothing watched. A span this code did not see is
        # not a span it gets to have an opinion about.
        return (0, 0)
    worked = min(span, max(0, current.last_input_ms + threshold_ms - previous.now_ms))
    return (worked, span)


def focus_elapsed_ms(plan: FocusPlan, elapsed_ms: int) -> int:
    """
    How much focus time the plan has spent so far, breaks excluded.

    The denominator for everything else here: worked minutes are only ever
    compared against focus minutes, never against wall clock time, or a long
    break would read as an hour of failure.
    """
    elapsed = max(0, int(elapsed_ms))
    spent = 0
    consumed = 0
    for phase in plan.phases:
        if elapsed <= consumed:
            break
        used = min(phase.duration_ms, elapsed - consumed)
        if phase.kind is PhaseKind.FOCUS:
            spent += used
        consumed += phase.duration_ms
    return spent


@dataclass(frozen=True)
class Record:
    """
    What one session added up to.

    Keyed by the session's start on the wall clock, which is the one identity
    a session has that both devices agree on and that survives the session
    file being cleared when it ends.
    """

    start_wall_ms: int
    task: str = ""
    worked_ms: int = 0
    watched_ms: int = 0

    #: Worked milliseconds split by which of the day's tasks was in front of
    #: you, as sorted pairs rather than a mapping so the value stays hashable
    #: and encodes the same way every time.
    #:
    #: A tuple of pairs rather than a dict is not fussiness. A dict here would
    #: make the record unhashable, and would let two records that mean the
    #: same thing encode to different bytes depending on insertion order,
    #: which is the sort of difference that shows up as a spurious diff months
    #: later and takes an afternoon to explain.
    by_task: tuple[tuple[str, int], ...] = ()

    @property
    def task_times(self) -> dict[str, int]:
        """The per task figures as a mapping, for the progress bars to read."""
        return {name: ms for name, ms in self.by_task}

    @property
    def attributed_ms(self) -> int:
        return sum(ms for _, ms in self.by_task)

    @property
    def unattributed_ms(self) -> int:
        """
        Worked time that belonged to no task.

        Never negative, and that is structural rather than clamped: the only
        way to add task time is the same call that adds worked time, so task
        time cannot outgrow the total it is part of. See plus().
        """
        return max(0, self.worked_ms - self.attributed_ms)

    def plus(self, worked_ms: int, watched_ms: int, task: str = "") -> "Record":
        """
        Add a span, optionally crediting it to one of the day's tasks.

        The task share is added in the same call as the total on purpose. Two
        separate methods would allow a record whose per task figures add up to
        more than the time worked, and nothing downstream could detect it
        because each number would be plausible on its own. With one call there
        is no sequence of operations that can write that record down.
        """
        worked = max(0, worked_ms)
        updated = replace(
            self,
            worked_ms=self.worked_ms + worked,
            watched_ms=self.watched_ms + max(0, watched_ms),
        )
        if not task or worked <= 0:
            return updated

        times = dict(self.by_task)
        times[task] = times.get(task, 0) + worked
        return replace(updated, by_task=tuple(sorted(times.items())))

    def to_dict(self) -> dict:
        encoded = {
            "start_wall_ms": int(self.start_wall_ms),
            "task": self.task,
            "worked_ms": int(self.worked_ms),
            "watched_ms": int(self.watched_ms),
        }
        # Left out entirely when empty, so a file written before tasks existed
        # and one written now with nothing attributed are the same bytes.
        if self.by_task:
            encoded["by_task"] = {name: int(ms) for name, ms in self.by_task}
        return encoded

    @staticmethod
    def from_dict(raw: Mapping) -> "Record":
        return Record(
            start_wall_ms=int(raw["start_wall_ms"]),
            task=str(raw.get("task", "")),
            worked_ms=max(0, int(raw.get("worked_ms", 0))),
            watched_ms=max(0, int(raw.get("watched_ms", 0))),
            by_task=_decode_by_task(raw.get("by_task"), max(0, int(raw.get("worked_ms", 0)))),
        )


def _decode_by_task(raw: Any, worked_ms: int) -> tuple[tuple[str, int], ...]:
    """
    Per task figures from a stored row, dropping anything that cannot be true.

    A row claiming more task time than time worked is refused rather than
    scaled, because there is no honest way to guess which of the two numbers
    is the wrong one. It is kept as unattributed time instead, which reads as
    "worked, task unknown" rather than as a confident lie.

    No version bump guards this. The key is absent in every file written
    before it existed and optional in every file written since, so an old
    reader ignores it and a new reader defaults it, which is what a version
    bump would have bought at the cost of refusing to read your history.
    """
    if not isinstance(raw, Mapping):
        return ()
    found: dict[str, int] = {}
    for name, value in raw.items():
        text = str(name).strip()
        if not text:
            continue
        try:
            ms = int(value)
        except (TypeError, ValueError):
            continue
        if ms > 0:
            found[text] = ms
    if sum(found.values()) > worked_ms:
        return ()
    return tuple(sorted(found.items()))


#: How long a report of today's figures stays believable, in milliseconds.
#: The timer sends one every fifteen seconds, so two minutes is eight missed
#: sends: comfortably past a slow tick and well short of looking current an
#: hour after the laptop was shut.
REPORT_STALE_MS = 120_000


@dataclass(frozen=True)
class ReportedProgress:
    """
    Today's figures as one device told another, with when it said so.

    The hours live in a file in the user's home, which the daemon runs as
    root and has no business reading, and which the phone cannot reach at
    all. So the process that owns them, the floating timer, says them out
    loud and the daemon repeats them.

    The timestamp and the day boundary both travel, because a figure is only
    an answer to "how much today" if the receiver can tell it is still today
    and still recent. Neither can be worked out from the numbers themselves.
    """

    day_start_wall_ms: int
    worked_ms: int
    by_task: tuple[tuple[str, int], ...] = ()
    reported_wall_ms: int = 0

    #: The task the sender says it is on, or empty.
    #:
    #: It travels here rather than with the session because the daemon cannot
    #: know it. The choice is a file in the user's home; the daemon runs as
    #: root from boot and has no business reading there, and the phone cannot
    #: reach it at all. The floating timer owns the file, so it is the only
    #: thing that can say this, and it is already saying the figures.
    #:
    #: Empty covers both "nothing chosen" and "chose none" on purpose. The
    #: receiver draws a bar with it, and both of those mean no bar is the
    #: current one, which is the only question the receiver asks.
    chosen: str = ""

    @property
    def task_times(self) -> dict[str, int]:
        return {name: ms for name, ms in self.by_task}

    def fresh(self, now_wall_ms: int, stale_ms: int = REPORT_STALE_MS) -> bool:
        """
        Whether this is still worth showing.

        Stale and from-the-future both read as not fresh. A report from ahead
        of the clock is a machine whose time moved, not a very recent one.
        """
        age = now_wall_ms - self.reported_wall_ms
        return 0 <= age <= stale_ms

    def covers(self, day_start_wall_ms: int) -> bool:
        """Whether it is about the day the receiver is currently in."""
        return self.day_start_wall_ms == day_start_wall_ms

    def to_dict(self) -> dict:
        return {
            "day_start_wall_ms": int(self.day_start_wall_ms),
            "worked_ms": int(self.worked_ms),
            "by_task": {name: int(ms) for name, ms in self.by_task},
            "reported_wall_ms": int(self.reported_wall_ms),
            "chosen": self.chosen,
        }

    @staticmethod
    def from_dict(raw: Any) -> "ReportedProgress | None":
        """Never raises. Anything unreadable is no report at all."""
        if not isinstance(raw, Mapping):
            return None
        try:
            day_start = int(raw["day_start_wall_ms"])
            worked = max(0, int(raw.get("worked_ms", 0)))
            reported = int(raw.get("reported_wall_ms", 0))
        except (KeyError, TypeError, ValueError):
            return None
        return ReportedProgress(
            day_start_wall_ms=day_start,
            worked_ms=worked,
            by_task=_decode_by_task(raw.get("by_task"), worked),
            reported_wall_ms=reported,
            chosen=str(raw.get("chosen") or "").strip(),
        )


VERSION = 1

# Enough to cover several weeks of sessions, and bounded so the file cannot
# grow for ever on a machine nobody prunes.
KEEP_RECORDS = 200


def encode_records(records: Iterable[Record]) -> dict:
    ordered = sorted(records, key=lambda record: record.start_wall_ms)
    return {
        "version": VERSION,
        "records": [record.to_dict() for record in ordered[-KEEP_RECORDS:]],
    }


def decode_records(raw: Any) -> tuple[Record, ...]:
    """
    The stored history, or nothing.

    Unreadable means empty rather than an error, same as the session store.
    A tracker that refused to start because last month's history is malformed
    would be a tracker that stops tracking, and the history is the less
    important of the two.
    """
    if not isinstance(raw, Mapping) or raw.get("version") != VERSION:
        return ()
    rows = raw.get("records")
    if not isinstance(rows, list):
        return ()
    found = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        try:
            found.append(Record.from_dict(row))
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(sorted(found, key=lambda record: record.start_wall_ms))


def record_for(records: Iterable[Record], start_wall_ms: int) -> Record | None:
    for record in records:
        if record.start_wall_ms == start_wall_ms:
            return record
    return None


def worked_by_task_since(
    records: Iterable[Record], since_wall_ms: int
) -> dict[str, int]:
    """
    Today's worked milliseconds per task name, across every session in it.

    Summed over sessions rather than read off one, because the day is worked
    in several sittings and a bar that reset at each one would measure the
    sitting rather than the day.
    """
    totals: dict[str, int] = {}
    for record in records:
        if record.start_wall_ms < since_wall_ms:
            continue
        for name, ms in record.by_task:
            totals[name] = totals.get(name, 0) + ms
    return totals


def worked_since(records: Iterable[Record], since_wall_ms: int) -> int:
    """Total worked time in sessions that began at or after a moment."""
    return sum(
        record.worked_ms for record in records if record.start_wall_ms >= since_wall_ms
    )


@dataclass(frozen=True)
class Studied:
    """What to show about one session's tracking, as numbers and as words."""

    worked_ms: int
    watched_ms: int

    #: Wall clock time spent inside focus blocks, idle included.
    #:
    #: It kept its name through the change that altered what it means. It was
    #: the focus part of the elapsed time, which while a block advanced with
    #: the clock was the same quantity; now a block advances with the work,
    #: the two have come apart, and this is the wall clock one, because that
    #: is the only one worth comparing the work against. The clock in
    #: core/effort.py is what measures it.
    focus_elapsed_ms: int

    @property
    def share(self) -> float:
        """Worked over focus time so far, as a fraction, zero before any."""
        if self.focus_elapsed_ms <= 0:
            return 0.0
        return min(1.0, max(0.0, self.worked_ms / self.focus_elapsed_ms))

    @property
    def percent(self) -> int:
        return round(self.share * 100)

    @property
    def unwatched_ms(self) -> int:
        """
        Focus time that passed with nothing watching: the timer closed, or
        the machine asleep. Reported rather than assumed either way.
        """
        return max(0, self.focus_elapsed_ms - self.watched_ms)

    def describe(self) -> str:
        if self.focus_elapsed_ms <= 0:
            return "Not in a focus block yet"
        # format_worked for both figures, because both are being watched and
        # both start at zero. Neither is a plan length: the second one is the
        # focus time spent so far, which grows with the first. Fixing only
        # the first left the opening sentence of every session reading
        # "Worked 12s of 0 min focus so far, 60%", which is the same broken
        # number one place to the right.
        text = (
            f"Worked {format_worked(self.worked_ms)} of "
            f"{format_worked(self.focus_elapsed_ms)} in focus blocks, "
            f"{self.percent}%"
        )
        # A minute of slop is sampling noise rather than a gap worth naming.
        if self.unwatched_ms >= 60_000:
            text += f" ({format_span(self.unwatched_ms)} not watched)"
        return text


def format_worked(ms: int) -> str:
    """
    Like format_span, but says something during the first minute.

    format_span floors to whole minutes, which is right for a plan length and
    wrong for a total that starts at zero and is being watched: a badge that
    reads "0 min" for the first minute of every session looks broken.
    """
    ms = max(0, int(ms))
    if ms < MINUTE_MS:
        return f"{ms // 1000}s"
    return format_span(ms)


@dataclass(frozen=True)
class Live:
    """
    Everything that can be said about the tracking right now.

    studied is None when no session is running, and that is distinct from a
    session with nothing worked yet. tracking is False when there is no idle
    reading to be had at all, which is distinct again: it means the number is
    absent rather than zero.
    """

    tracking: bool
    working: bool
    studied: "Studied | None"
    worked_today_ms: int
    note: str = ""

    #: Today's worked time per task name, across every session of the day.
    #: Sorted pairs for the same reason Record.by_task is: one encoding, and
    #: a value that can be compared.
    today_by_task: tuple[tuple[str, int], ...] = ()

    #: How long since the last key or mouse movement, or None when there was
    #: no reading at all. `working` is this figure against the threshold and
    #: is what the dot draws; the figure itself is here because the countdown
    #: needs more than the verdict. It has to know how much of the span since
    #: the last report was worked, and that is arithmetic on the reading.
    idle_ms: int | None = None

    #: The task time is being credited to right now, or empty. Carried here
    #: so the bars can show where the next second is going rather than making
    #: the window work it out again and risk disagreeing with the tracker.
    chosen: str = ""

    @property
    def task_times(self) -> dict[str, int]:
        return {name: ms for name, ms in self.today_by_task}


def studied_for(record: Record | None, focus_wall_ms: int) -> Studied:
    """
    The badge, from the record and the wall time the focus blocks have taken.

    The denominator is handed in rather than derived from the plan and the
    effort, and that is the whole of this function's history. Deriving it was
    right while a focus phase advanced because time passed: focus time spent
    was a function of the plan and the elapsed time, and nothing else could
    say it. Now a focus phase advances because you worked, so the same
    derivation compares the effort against itself and reads one hundred per
    cent for every session for ever. The number that cannot be derived is
    kept by the clock, which is the only thing that watches the wall and the
    work at once. See core/effort.advance.
    """
    return Studied(
        worked_ms=record.worked_ms if record else 0,
        watched_ms=record.watched_ms if record else 0,
        focus_elapsed_ms=max(0, int(focus_wall_ms)),
    )
