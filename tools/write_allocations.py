#!/usr/bin/env python3
"""
Write the shared allocation fixture that both implementations are tested on.

The day's hours are divided by the same rule in two languages, and two
implementations of one calculation drift. This file is the contract between
them: Python's test asserts the fixture matches what Python computes, Kotlin's
asserts it matches what Kotlin computes, so a change on either side turns one
of them red until the fixture is regenerated and both agree again.

Run from the repository root:

    python3 tools/write_allocations.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.plan import MINUTE_MS  # noqa: E402
from focus.core.tasks import (  # noqa: E402
    DAILY_RANGE,
    MAX_TASKS,
    Day,
    Task,
    allocations_ms,
)

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "allocations.json"

NOTE = (
    "Generated from desktop/focus/core/tasks.py. Both implementations are "
    "tested against this file, so neither can drift without a test going red. "
    "Regenerate with tools/write_allocations.py."
)


def sample_minutes() -> list[int]:
    """
    Every minute at the small end, then every half hour.

    The small end is where the remainders are, because the divisor for six
    tasks is 21 and sixty thousand milliseconds does not divide by it. A
    sample taken only at round hours would miss every case where largest
    remainder does anything at all.
    """
    low, high = DAILY_RANGE
    return sorted(set(
        list(range(low, 61))
        + list(range(60, high + 1, 30))
        + [360, high - 1, high]
    ))


#: Days where somebody has asked for hours by hand, which the share rule
#: alone cannot describe.
#:
#: Each is (daily_minutes, asks), where an ask is a number of minutes or None
#: for a task taking a share. The cases are chosen to cover every branch of
#: the division and every sentence describe() can produce: nothing asked for,
#: one ask, every task asking, asks that exactly fill the day, asks that
#: overflow it, a zero ask, and a day small enough that the remainder falls
#: below the day's own lower bound.
ASKED_CASES = [
    (360, [None, None, None]),
    (360, [120, None, None]),
    (360, [120, 120, 120]),
    (360, [60, 60, 60]),
    (360, [300, 60, None]),
    (360, [300, 120, 120]),
    (360, [None, None, 0]),
    (360, [360, None, None]),
    (30, [120, None]),
    (30, [10, None, None]),
    (45, [None, 40]),
    (960, [1, None, None, None, None, None]),
    (377, [100, None, 200, None]),
    (120, [0, 0, 0]),
    (120, [None]),
    (120, []),
]


def divisions() -> list[dict]:
    """
    The whole division for each asked case, not only the shares.

    Everything a screen says about a day is in here, because every one of
    those is a place the two languages could disagree: what each task was
    given, what it asked for, what did not fit, who was left with nothing,
    and the sentence that explains it.
    """
    cases = []
    for minutes, asks in ASKED_CASES:
        day = Day(
            tasks=tuple(
                Task(name=f"task {index + 1}", minutes=ask)
                for index, ask in enumerate(asks)
            ),
            daily_minutes=minutes,
        )
        division = day.divide()
        cases.append({
            "minutes": minutes,
            "asks": list(asks),
            "allocated": [grant.allocated_ms for grant in division.grants],
            "asked": [grant.asked_ms for grant in division.grants],
            "short": [grant.short_ms for grant in division.grants],
            "starved": list(division.starved),
            "unallocated_ms": division.unallocated_ms,
            "over_asked_ms": division.over_asked_ms,
            "full": division.full,
            "describe": division.describe(),
        })
    return cases


def build() -> dict:
    return {
        "note": NOTE,
        "minute_ms": MINUTE_MS,
        "cases": [
            {"count": count, "minutes": minutes,
             "shares": list(allocations_ms(count, minutes))}
            for count in range(1, MAX_TASKS + 1)
            for minutes in sample_minutes()
        ],
        "divisions": divisions(),
    }


def main() -> int:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(build(), indent=1) + "\n")
    made = build()
    print(f"wrote {len(made['cases'])} share cases and "
          f"{len(made['divisions'])} divisions to {FIXTURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
