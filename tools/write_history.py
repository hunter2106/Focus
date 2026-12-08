#!/usr/bin/env python3
"""
Write the shared fixture for the day by day chart.

The same records have to produce the same chart on the laptop and on the
phone: the same bar heights, the same three states, the same streak and the
same words beside it. This file is the contract, as allocations.json is for
the task arithmetic and bars.json is for the progress bars.

Every case states its own day boundaries as plain numbers. That is the whole
reason this fixture can be trusted: bucketing a timestamp into a day needs a
timezone, the developer is in IST and CI runs in UTC, so a fixture built from
local midnights would pass on one machine and fail on the other for no visible
reason. The days are an input here, so neither side has to agree about zones
to agree about the chart.

Run from the repository root:

    python3 tools/write_history.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.activity import Record  # noqa: E402
from focus.core.history import history_for, window  # noqa: E402

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "history.json"

MINUTE = 60_000
HOUR = 60 * MINUTE

#: A fixed midnight, so nothing in the fixture depends on when it was built.
#: The value is a real local midnight rather than a round number, because a
#: round number would hide an implementation that happened to work only on
#: multiples of a day.
ANCHOR = 1796169600000

GOAL = 360


def hours(*values: float) -> list[float]:
    return list(values)


#: (name, hours worked per day oldest first, daily minutes)
#:
#: The cases worth having are the ones where a reasonable implementation and
#: a correct one disagree:
#:
#:   the gap          a zero day in the middle, which must be a bar and must
#:                    break the streak.
#:   today in flight  a run of met days with an unfinished today after it.
#:   the edges        exactly the goal, one millisecond under, exactly half.
#:   a moved goal     the same hours against four and ten hour goals, where
#:                    an implementation with three hours written into it
#:                    gives different answers.
#:   a fortnight      so the previous week is comparable at all.
#:   over the goal    a twelve hour day, whose bar is full and whose figure
#:                    is still twelve hours.
SCENARIOS = [
    ("nothing at all", hours(0, 0, 0, 0, 0, 0, 0), GOAL),
    ("one good day", hours(0, 0, 0, 0, 0, 0, 6), GOAL),
    ("a gap in the middle", hours(6, 6, 0, 6, 6, 6, 6), GOAL),
    ("today in flight after a run", hours(6, 6, 6, 6, 6, 6, 1), GOAL),
    ("today finishes the run", hours(6, 6, 6, 6, 6, 6, 6), GOAL),
    ("all orange", hours(3, 3, 3, 3, 3, 3, 3), GOAL),
    ("a run broken by one orange day", hours(6, 6, 6, 3, 6, 6, 6), GOAL),
    ("mixed week", hours(7, 4, 0, 1, 0, 0, 6), GOAL),
    ("one very long day", hours(12, 0, 0, 0, 0, 0, 0), GOAL),
    ("a four hour goal", hours(6, 4, 2, 1.9, 0, 3, 2), 240),
    ("a ten hour goal", hours(10, 6, 5, 4.9, 3, 0, 9), 600),
    ("a fortnight, better second week", hours(*([1] * 7 + [3] * 7)), GOAL),
    ("a fortnight, worse second week", hours(*([3] * 7 + [1] * 7)), GOAL),
    ("a single day over the goal", hours(8), GOAL),
    ("a single unfinished day", hours(2), GOAL),
    ("thirty days", hours(*([2] * 16 + [1] * 7 + [4] * 7)), GOAL),
]

#: Cases that state watching separately from working, for the gap between
#: sitting at the desk and getting something done. The scenarios above all
#: watch a minute more than they work, which exercises that the two numbers
#: are carried separately and nothing else: every one of them is 99%
#: effective, so none of them would notice a chart that drew the backdrop
#: from the wrong figure.
#:
#: Each line is (name, worked hours a day, watched hours a day, goal).
SITTING = [
    ("a long sit for a short day", hours(2), hours(9), GOAL),
    ("sat all week, worked half of it", hours(*[3] * 7), hours(*[8] * 7), GOAL),
    ("every minute counted", hours(5), hours(5), GOAL),
    ("watched all day, worked none of it", hours(0), hours(7), GOAL),
    (
        "some days watched, some not seen at all",
        hours(6, 0, 6, 0, 6, 0, 6),
        hours(7, 0, 9, 0, 7, 0, 7),
        GOAL,
    ),
    (
        "a long sit under a small goal",
        hours(*[1] * 7),
        hours(*[10] * 7),
        120,
    ),
]

#: Cases built from exact millisecond figures rather than hours, for the
#: boundaries. Hours cannot express "one millisecond under the goal".
EXACT = [
    ("exactly the goal", [GOAL * MINUTE], GOAL),
    ("one millisecond under the goal", [GOAL * MINUTE - 1], GOAL),
    ("exactly half the goal", [GOAL * MINUTE // 2], GOAL),
    ("one millisecond under half", [GOAL * MINUTE // 2 - 1], GOAL),
    ("a single millisecond", [1], GOAL),
]


def records_for(day_starts, worked_ms_per_day, watched_ms_per_day=None):
    """
    One record per day that had work or was watched, an hour into the day.

    An hour in rather than at midnight so the fixture also pins that a record
    is bucketed by the day it falls in and not by being equal to a boundary.

    Watched defaults to worked plus a minute, so the two are never the same
    number and a side that read one for the other would show it. A day with
    no work gets no record at all under that default, which is what the
    scenarios built before the gap was drawn expect, and changing it would
    quietly move every figure in them.

    A case may state watched itself, and that is how the sitting scenarios
    say "nine hours at the desk, two of them working". Watched is floored at
    worked: a table typo claiming less watching than working would otherwise
    write a record whose gap is negative, and the clamp in DayBar would hide
    it rather than the fixture catching it.
    """
    watched_per_day = watched_ms_per_day or [
        (int(worked) + MINUTE if worked > 0 else 0) for worked in worked_ms_per_day
    ]
    out = []
    for start, worked, watched in zip(day_starts, worked_ms_per_day, watched_per_day):
        worked = int(worked)
        watched = max(int(watched), worked)
        if worked <= 0 and watched <= 0:
            continue
        out.append(
            Record(
                start_wall_ms=start + HOUR,
                worked_ms=worked,
                watched_ms=watched,
            )
        )
    return out


def case(name, worked_ms_per_day, goal_minutes, watched_ms_per_day=None):
    day_starts = window(ANCHOR, len(worked_ms_per_day))
    records = records_for(day_starts, worked_ms_per_day, watched_ms_per_day)
    history = history_for(records, day_starts, goal_minutes)
    return {
        "name": name,
        "day_starts": list(day_starts),
        "daily_minutes": goal_minutes,
        "records": [r.to_dict() for r in records],
        "goal_ms": history.goal_ms,
        "scale_ms": history.scale_ms,
        "goal_height_percent": round(history.goal_height * 100),
        "bars": [
            {
                "day_start_wall_ms": b.day_start_wall_ms,
                "worked_ms": b.worked_ms,
                "watched_ms": b.watched_ms,
                "state": b.state.value,
                # Rounded, because a float written by Python and parsed by
                # Kotlin is not reliably the same bits, and the bar is drawn
                # to the nearest pixel anyway.
                "share_percent": round(b.share * 100),
                # The drawn height, which is not the share: a day over the
                # goal is taller than one that just met it, and both devices
                # have to agree by how much.
                "height_percent": round(b.height(history.scale_ms) * 100),
                # The backdrop, on the same scale, and the gap it shows.
                "watched_height_percent": round(b.watched_height(history.scale_ms) * 100),
                "idle_ms": b.idle_ms,
                # Null, not zero, on a day nothing was watching. The two mean
                # different things and the fixture has to carry the
                # difference or the phone is free to invent one.
                "effective_percent": b.effective_percent,
                "worked": b.worked,
            }
            for b in history.bars
        ],
        "days": history.days,
        "total_ms": history.total_ms,
        "watched_ms": history.watched_ms,
        "average_ms": history.average_ms,
        "weekly_average_ms": history.weekly_average_ms,
        "week_ms": history.week_ms,
        "previous_week_ms": history.previous_week_ms,
        "week_change_ms": history.week_change_ms,
        "days_met": history.days_met,
        "best_ms": history.best_ms,
        "busiest_ms": history.busiest_ms,
        "idle_ms": history.idle_ms,
        "effective_percent": history.effective_percent,
        "streak": history.streak,
        "best_streak": history.best_streak,
        "describe_total": history.describe_total(),
        "describe_average": history.describe_average(),
        "describe_goal": history.describe_goal(),
        "describe_streak": history.describe_streak(),
        "describe_week": history.describe_week(),
        "describe_effort": history.describe_effort(),
    }


def build() -> dict:
    cases = [case(name, [h * HOUR for h in hrs], goal) for name, hrs, goal in SCENARIOS]
    cases += [case(name, ms, goal) for name, ms, goal in EXACT]
    cases += [
        case(
            name,
            [h * HOUR for h in worked],
            goal,
            [h * HOUR for h in watched],
        )
        for name, worked, watched, goal in SITTING
    ]

    # Two cases that differ only in their name test one thing twice and read
    # as two. This caught "a single day" and "exactly the goal" being the
    # same six hours, which is the sort of thing that accumulates quietly as
    # scenarios are added.
    names = [c["name"] for c in cases]
    if len(names) != len(set(names)):
        raise SystemExit("two scenarios share a name")
    seen: dict[str, str] = {}
    for entry in cases:
        signature = json.dumps(
            {key: value for key, value in entry.items() if key != "name"},
            sort_keys=True,
        )
        if signature in seen:
            raise SystemExit(
                f"{entry['name']!r} and {seen[signature]!r} are the same case"
            )
        seen[signature] = entry["name"]

    return {
        "note": (
            "Generated from desktop/focus/core/history.py. The phone's "
            "historyFor is tested against it so the two devices cannot draw "
            "the same records differently. Day boundaries are stated per case "
            "so the fixture does not depend on a timezone. Regenerate with "
            "tools/write_history.py."
        ),
        "anchor_day_start_wall_ms": ANCHOR,
        "cases": cases,
    }


def main() -> int:
    built = build()
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(built, indent=1) + "\n")
    print(f"wrote {len(built['cases'])} cases to {FIXTURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
