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

from .core.plan import Session, elapsed_ms
from .store import EffectiveStore


def effective_now(
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    clocks: EffectiveStore | None = None,
) -> int:
    """Effort banked for this session, or wall elapsed if nobody has said."""
    if session is None:
        return 0
    store = clocks if clocks is not None else EffectiveStore()
    clock = store.for_session(session.start.wall_ms)
    if clock is None:
        return elapsed_ms(session.start, now_wall_ms, now_boot_ms)
    return clock.effective_ms
