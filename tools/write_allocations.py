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
from focus.core.tasks import DAILY_RANGE, MAX_TASKS, allocations_ms  # noqa: E402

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
    }


def main() -> int:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(build(), indent=1) + "\n")
    print(f"wrote {len(build()['cases'])} cases to {FIXTURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
