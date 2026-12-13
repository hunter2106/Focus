"""
Reading the effort clock, for the processes that do not own it.

The daemon keeps the clock. Everything else here is a reader: the floating
timer drawing a countdown, focusctl printing a status, the tracker deciding
whether this second counts as focus. None of them enforce anything, and that
is what lets them do something the daemon must never do.

They fall back to wall elapsed when there is no clock for this session. On a
machine where the daemon is not running, a timer showing 0:00 for ever would
be worse than one telling you about time rather than effort, and a developer
running the overlay out of a checkout has no daemon at all.

The daemon does not get that fallback, deliberately. For the daemon a missing
clock is the difference between holding your apps and releasing them, and
guessing wall elapsed there would be the escape hatch this whole design
exists to close: stop the thing that keeps the clock, get the old behaviour
back. For a reader the worst case is a countdown that is about the wrong
thing for a moment, which is visible and harmless.
"""

from __future__ import annotations

from .core.effort import EffectiveClock, Effort, effort_to_draw
from .core.plan import Session, elapsed_ms
from .store import EffectiveStore


def clock_now(
    session: Session | None,
    clocks: EffectiveStore | None = None,
) -> EffectiveClock | None:
    """The clock for this session, or None. No fallback and no guessing: this
    is for the callers that need to say whether there is one at all."""
    if session is None:
        return None
    store = clocks if clocks is not None else EffectiveStore()
    return store.for_session(session.start.wall_ms)


def effort_from(
    clock: EffectiveClock | None,
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
) -> Effort:
    """
    The effort banked for this session and the wall time it took, or the
    wall clock answer to both if nobody has said.

    Takes the clock rather than fetching one, for the callers that need more
    than one answer out of the same reading. The floating timer is the case:
    it draws a countdown and feeds a tracker in the same tick, and reading
    the file twice there is how the two came to disagree about which second
    it was.

    The fallback is the old behaviour exactly: elapsed time as the effort,
    and the focus part of that elapsed time as its cost, which is what the
    badge compared against before a clock existed. So a checkout with no
    daemon shows the same figures it always did.
    """
    if session is None:
        return Effort()
    if clock is None:
        return Effort.from_elapsed(
            session.settings.build_plan(),
            elapsed_ms(session.start, now_wall_ms, now_boot_ms),
        )
    return clock.effort


def effort_now(
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    clocks: EffectiveStore | None = None,
) -> Effort:
    """The same answer for a caller that has no clock in hand."""
    return effort_from(clock_now(session, clocks), session, now_wall_ms, now_boot_ms)


def drawn_from(
    clock: EffectiveClock | None,
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    boot_id: str,
    worked_ms: int,
) -> int:
    """
    The effort to put on the screen, which is ahead of the banked figure by
    whatever this machine has measured and not yet been paid for.

    worked_ms is this session's worked total as the tracker has it, which is
    the same figure the dot draws and the same one the claim carries.

    For drawing. Nothing that holds an app may read this, and the daemon
    never sees it: see effort_to_draw, which does the arithmetic and carries
    the argument.

    With no clock there is nothing to predict. The fallback is wall elapsed,
    which is already live to the millisecond, so a checkout with no daemon
    draws exactly what it drew before.
    """
    if session is None:
        return 0
    if clock is None:
        return effort_from(None, session, now_wall_ms, now_boot_ms).effective_ms
    return effort_to_draw(
        clock,
        session.settings.build_plan(),
        now_wall_ms,
        now_boot_ms,
        boot_id,
        worked_ms,
    )


def effective_now(
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    clocks: EffectiveStore | None = None,
) -> int:
    """Just the effort, for the callers that derive a phase and nothing else."""
    return effort_now(session, now_wall_ms, now_boot_ms, clocks).effective_ms
