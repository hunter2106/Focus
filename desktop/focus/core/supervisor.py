"""
What the daemon should be doing right now, as a pure function.

The loop around this does three things: read the clock, call tick(), act. It
holds no state of its own and remembers nothing between iterations, so there
is no cached phase to go stale, no "am I currently holding" flag to disagree
with reality, and nothing to reconcile after a restart. A daemon that crashes
mid session and comes back computes exactly the same answer as one that never
stopped.

That is the same property the phone has, for the same reason: a session is one
immutable fact and everything else is derived from it.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from .plan import PhaseKind, Session

# How often to look for newly launched apps during a focus phase. An app
# started mid phase is not in the holder yet, so this is the longest it can
# run before being held. Reading /proc for matching names is cheap enough that
# a second is not worth optimising.
POLL_MS = 1_000

# A floor on the sleep, so the last millisecond of a phase cannot turn into a
# spin. remaining_ms is always at least 1 inside a phase, since the boundary
# itself belongs to the next one.
MIN_SLEEP_MS = 50


class Enforcement(enum.Enum):
    """What should be true of the blocked apps at this instant."""

    RELEASE = "release"
    HOLD = "hold"


@dataclass(frozen=True)
class Tick:
    enforcement: Enforcement
    phase: PhaseKind | None
    remaining_ms: int
    session_over: bool
    sleep_ms: int
    reason: str

    @property
    def should_hold(self) -> bool:
        return self.enforcement is Enforcement.HOLD


def tick(
    session: Session | None,
    effective_ms: int,
    poll_ms: int = POLL_MS,
) -> Tick:
    """
    The whole decision.

    effective_ms is effort banked, not time since the start, and it arrives
    as a value because this function reads no clocks. The caller owns the
    accumulation; this owns what to do about it.

    There is no fallback for a missing clock and there must not be. A daemon
    that reverted to wall elapsed when nothing was reporting would hand back
    the old behaviour to anyone who stopped the thing that reports, which is
    the one escape this design exists to close. No clock means no effort,
    which means the session is at its beginning and a focus phase is held.

    session_over distinguishes "the plan has finished, so clear it" from
    "there is no session", because the daemon has to release apps and then
    forget the session in the first case and do nothing in the second. Folding
    the two together is the same mistake that cost the Android side two
    attempts, where null meant both "no session" and "not loaded yet".
    """
    if session is None:
        return Tick(
            enforcement=Enforcement.RELEASE,
            phase=None,
            remaining_ms=0,
            session_over=False,
            sleep_ms=poll_ms,
            reason="no session is running",
        )

    snapshot = session.snapshot(effective_ms)
    if snapshot is None:
        return Tick(
            enforcement=Enforcement.RELEASE,
            phase=None,
            remaining_ms=0,
            session_over=True,
            sleep_ms=poll_ms,
            reason="the plan has finished",
        )

    # Wake at the boundary rather than up to a poll interval after it, where
    # the boundary can be known. Late on a focus boundary means a window where
    # nothing is held; late on a break boundary means apps stay frozen past
    # the point the break began, which is the more annoying of the two.
    #
    # During focus the boundary cannot be known, because when it arrives
    # depends on work not yet done, and remaining_ms is now effort remaining
    # rather than time remaining. Sleeping that long would be sleeping
    # through the phase. So focus keeps the poll it already had for catching
    # newly launched apps, and only a break can still sleep to its boundary.
    if snapshot.kind.is_focus:
        sleep_ms = poll_ms
    else:
        sleep_ms = max(MIN_SLEEP_MS, min(poll_ms, snapshot.remaining_ms))

    if snapshot.kind.is_focus:
        return Tick(
            enforcement=Enforcement.HOLD,
            phase=snapshot.kind,
            remaining_ms=snapshot.remaining_ms,
            session_over=False,
            sleep_ms=sleep_ms,
            reason=f"focus phase {snapshot.human_index} of {snapshot.total_phases}",
        )

    return Tick(
        enforcement=Enforcement.RELEASE,
        phase=snapshot.kind,
        remaining_ms=snapshot.remaining_ms,
        session_over=False,
        sleep_ms=sleep_ms,
        reason=f"{snapshot.kind.value} {snapshot.human_index} of {snapshot.total_phases}",
    )
