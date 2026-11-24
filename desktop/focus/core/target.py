"""
Turning "I want to work for two hours" into a plan.

A session is a number of focus blocks separated by short breaks, grouped into
sets separated by long breaks, ending on focus. Given a target length, this
picks how many blocks and sets come closest, leaving the durations alone.

The durations are left alone on purpose. Twenty five minutes of focus is the
thing being asked for; stretching it to 27 so the arithmetic lands exactly on
the hour would be solving the wrong problem. A plan that is five minutes short
of two hours is a two hour session.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .format import format_span
from .plan import BLOCKS_RANGE, MINUTE_MS, SETS_RANGE, FocusSettings

#: The targets offered as one click, in minutes.
PRESET_MINUTES = (60, 120, 240)

#: What a custom target may be, in minutes. The upper bound is what the
#: longest possible plan can actually fill.
CUSTOM_RANGE = (15, 600)


@dataclass(frozen=True)
class TargetPlan:
    settings: FocusSettings
    target_ms: int

    @property
    def total_ms(self) -> int:
        return self.settings.build_plan().total_ms

    @property
    def focus_ms(self) -> int:
        return self.settings.build_plan().focus_ms

    @property
    def difference_ms(self) -> int:
        """Signed: negative is short of the target, positive is over it."""
        return self.total_ms - self.target_ms

    def describe(self) -> str:
        """
        One line for a button or a label.

        The single block per set case is spelled out rather than left as
        "2 sets of 1 x 50 min", which is arithmetic rather than English.
        """
        s = self.settings
        if s.sets == 1:
            shape = f"{s.focus_blocks_per_set} x {s.focus_minutes} min"
        elif s.focus_blocks_per_set == 1:
            shape = f"{s.sets} x {s.focus_minutes} min, long breaks between"
        else:
            shape = f"{s.sets} sets of {s.focus_blocks_per_set} x {s.focus_minutes} min"
        return f"{shape}, {format_span(self.total_ms)} with breaks"


def plan_for_target(target_minutes: int, base: FocusSettings | None = None) -> TargetPlan:
    """
    The plan closest to a target length.

    Searches every shape the settings allow and takes the nearest total. Two
    shapes often land the same distance away, and the tie is broken towards
    the number of blocks per set already configured, which defaults to four.
    That matters more than it sounds: for four hours, eight blocks straight
    through and two sets of four are both five minutes off, and only one of
    them gives you a long break in the middle.

    A second tie break on fewer sets keeps the answer stable rather than
    depending on which order the search happened to run in.
    """
    settings = (base or FocusSettings()).sanitized()
    target_ms = max(0, int(target_minutes)) * MINUTE_MS
    preferred_blocks = settings.focus_blocks_per_set

    best: TargetPlan | None = None
    best_key: tuple[int, int, int] | None = None

    for sets in range(SETS_RANGE[0], SETS_RANGE[1] + 1):
        for blocks in range(BLOCKS_RANGE[0], BLOCKS_RANGE[1] + 1):
            candidate = replace(settings, focus_blocks_per_set=blocks, sets=sets)
            plan = TargetPlan(settings=candidate, target_ms=target_ms)
            key = (abs(plan.difference_ms), abs(blocks - preferred_blocks), sets)
            if best_key is None or key < best_key:
                best, best_key = plan, key

    # The ranges guarantee at least one candidate, so this cannot be None.
    assert best is not None
    return best


def preset_label(minutes: int) -> str:
    """The text on a preset button."""
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hr" if hours == 1 else f"{hours} hrs"
    return f"{minutes} min"
