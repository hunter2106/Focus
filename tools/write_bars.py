#!/usr/bin/env python3
"""
Write the shared fixture for what a progress bar says.

The wording is meant to be identical on both devices: a figure that reads one
way on the laptop and another on the phone is two facts, not one. This file is
the contract, the same way allocations.json is for the arithmetic.

Only the comparable part is recorded. The phone has no tracking of its own, so
the PC's "at the desk" row has no counterpart there, and the note under the
bars is deliberately different because the two devices word the way out
differently. What must match is every figure: the labels, the two percentages,
the part over whole, and the time left.

The selected task is in the fixture now. It used to be the thing the phone did
not know, so the "current" row had no counterpart there; the PC says which task
it is on in its progress report, and the current bar is the one you actually
look at mid session, so it is the last row that should have differed.

Run from the repository root:

    python3 tools/write_bars.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.activity import Live  # noqa: E402
from focus.core.display import bars_for  # noqa: E402
from focus.core.tasks import Day, Task  # noqa: E402

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "bars.json"

MINUTE = 60_000
HOUR = 60 * MINUTE

#: (names, daily minutes, worked today, worked per task, chosen)
#:
#: The chosen name is deliberately exercised four ways: nothing chosen, the
#: first task, a middle one, and a task already finished. The last is the one
#: worth having, because "current" has to beat "done": a bar you are still on
#: after filling it should say how much you have, not just the word done.
SCENARIOS = [
    (["prep"], 360, 0, {}, ""),
    (["prep"], 360, 45 * MINUTE, {}, ""),
    (["prep"], 360, 45 * MINUTE, {"prep": 45 * MINUTE}, ""),
    (["prep"], 360, 45 * MINUTE, {"prep": 45 * MINUTE}, "prep"),
    (["prep", "guide"], 360, 2 * HOUR, {"prep": 90 * MINUTE, "guide": 30 * MINUTE}, ""),
    (["prep", "guide"], 360, 2 * HOUR,
     {"prep": 90 * MINUTE, "guide": 30 * MINUTE}, "guide"),
    (["prep", "guide", "ref"], 360, 3 * HOUR,
     {"prep": 100 * MINUTE, "guide": 60 * MINUTE}, ""),
    (["prep", "guide", "ref"], 360, 3 * HOUR,
     {"prep": 100 * MINUTE, "guide": 60 * MINUTE}, "prep"),
    (["prep", "guide", "ref"], 360, 6 * HOUR,
     {"prep": 3 * HOUR, "guide": 2 * HOUR, "ref": 1 * HOUR}, ""),
    (["prep", "guide", "ref"], 360, 6 * HOUR,
     {"prep": 3 * HOUR, "guide": 2 * HOUR, "ref": 1 * HOUR}, "prep"),
    (["prep", "guide", "ref"], 360, 7 * HOUR, {"prep": 4 * HOUR}, ""),
    (["a", "b", "c", "d"], 480, 90 * MINUTE,
     {"a": 50 * MINUTE, "b": 40 * MINUTE}, "c"),
    (["only"], 30, 29 * MINUTE, {"only": 29 * MINUTE}, ""),
    (["only"], 30, 31 * MINUTE, {"only": 31 * MINUTE}, "only"),
    (["x"], 360, 30_000, {"x": 30_000}, ""),
]


def row(bar) -> dict:
    return {
        "label": bar.label,
        "detail": bar.detail,
        "remaining": bar.remaining,
        "done_percent": bar.done_percent,
        "left_percent": bar.left_percent,
        "measured": bar.measured,
    }


def build() -> dict:
    cases = []
    for names, minutes, worked, by_task, chosen in SCENARIOS:
        day = Day(tasks=tuple(Task(n) for n in names), daily_minutes=minutes)
        live = Live(
            tracking=True, working=True, studied=None,
            worked_today_ms=worked,
            today_by_task=tuple(sorted(by_task.items())),
            chosen=chosen,
        )
        board = bars_for(day, live)
        cases.append({
            "tasks": names,
            "daily_minutes": minutes,
            "worked_ms": worked,
            "by_task": by_task,
            "chosen": chosen,
            "day": row(board.day),
            "rows": [row(b) for b in board.tasks],
        })
    return {
        "note": ("Generated from desktop/focus/core/display.py. The phone's "
                 "barsFor is tested against it so the two devices cannot word "
                 "the same figure differently. Regenerate with "
                 "tools/write_bars.py."),
        "cases": cases,
    }


def main() -> int:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(build(), indent=1) + "\n")
    print(f"wrote {len(build()['cases'])} cases to {FIXTURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
