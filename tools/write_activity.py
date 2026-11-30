#!/usr/bin/env python3
"""
Write the shared fixture for the activity arithmetic.

This is the number that says whether the hours were real, so it is the worst
possible place for the two devices to disagree. The laptop reads how long
since the last key or mouse movement from GNOME; the phone counts taps,
scrolls and app switches. Different sources of the same fact, and from there
on identical arithmetic: desktop/focus/core/activity.py and
android/.../core/Activity.kt are tested against this file, so a judgement
changed in one language and not the other fails rather than drifting.

Four kinds of case, because there are four separate calculations:

    credit     worked and watched milliseconds for the span between two
               readings, which is the whole of the measurement
    focus      how much focus time a plan has spent, breaks excluded, which
               is the only thing worked time is ever compared against
    records    adding spans to a session's record, including the per task
               split that must never outgrow the total it is part of
    studied    the share and the sentence shown on both screens

Run from the repository root:

    python3 tools/write_activity.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.activity import (  # noqa: E402
    IDLE_THRESHOLD_MS,
    MAX_GAP_MS,
    Record,
    Sample,
    Studied,
    clamp_threshold,
    credit_ms,
    focus_elapsed_ms,
    is_working,
    studied_for,
    worked_by_task_since,
    worked_since,
)
from focus.core.display import studied_badge  # noqa: E402
from focus.core.plan import FocusSettings  # noqa: E402

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "activity.json"

SECOND = 1_000
MINUTE = 60_000

#: (previous now, previous idle, current now, current idle, threshold)
#:
#: Chosen to land on every branch of credit_ms rather than to look realistic.
#: The three that matter are the three positions the end of the working
#: interval can fall in relative to the span: past it, inside it, and before
#: it began. The rest are the ways a span can be refused outright.
CREDIT_CASES = [
    # Typing throughout: the whole span counts.
    (10_000, 0, 11_000, 0, IDLE_THRESHOLD_MS),
    # Still typing, read a moment later. Idle under the threshold, so still
    # working, and the whole span counts.
    (10_000, 500, 11_000, 1_500, IDLE_THRESHOLD_MS),
    # Stopped partway. The last input was at 400 on this clock, so the
    # working interval ends 400ms into a span that began at 10_000: the
    # middle branch, and the only one a reading cannot be eyeballed from.
    (10_000, 0, 11_000, 10_600, IDLE_THRESHOLD_MS),
    # The far edge of that branch: the working interval ends exactly where
    # the span does, so the whole span still counts.
    (10_000, 0, 11_000, 10_000, IDLE_THRESHOLD_MS),
    # The near edge: it ends exactly where the span began, so none of it
    # counts, and this is the boundary the clamp has to get right.
    (10_000, 0, 11_000, 11_000, IDLE_THRESHOLD_MS),
    # Just inside each side of that boundary.
    (10_000, 0, 11_000, 10_999, IDLE_THRESHOLD_MS),
    # Stopped with 9.5s showing, which still reads as working throughout:
    # the last input was recent enough that the interval outlasts the span.
    (10_000, 0, 11_000, 9_500, IDLE_THRESHOLD_MS),
    # Already away before the span began.
    (10_000, 20_000, 11_000, 21_000, IDLE_THRESHOLD_MS),
    # Away for exactly the threshold at the first reading: the instant itself
    # does not count, so neither does the span after it.
    (10_000, IDLE_THRESHOLD_MS, 11_000, IDLE_THRESHOLD_MS + 1_000, IDLE_THRESHOLD_MS),
    # Came back during the span: the input is more recent than the span is
    # long, so all of it counts.
    (10_000, 25_000, 11_000, 0, IDLE_THRESHOLD_MS),
    # Came back near the end of a long span.
    (10_000, 25_000, 25_000, 100, IDLE_THRESHOLD_MS),
    # A gap longer than max_gap: nothing is credited, not even watched.
    (10_000, 0, 60_000, 0, IDLE_THRESHOLD_MS),
    # Exactly max_gap is still watched.
    (10_000, 0, 10_000 + MAX_GAP_MS, 0, IDLE_THRESHOLD_MS),
    # One millisecond past it is not.
    (10_000, 0, 10_000 + MAX_GAP_MS + 1, 0, IDLE_THRESHOLD_MS),
    # The same reading twice, and a clock that went backwards.
    (10_000, 0, 10_000, 0, IDLE_THRESHOLD_MS),
    (10_000, 0, 9_000, 0, IDLE_THRESHOLD_MS),
    # A negative idle reading, which no clock should produce.
    (10_000, -5_000, 11_000, -5_000, IDLE_THRESHOLD_MS),
    # Thresholds other than the default, including out of range ones that
    # both sides have to clamp the same way.
    (10_000, 0, 11_000, 3_000, 5_000),
    (10_000, 0, 11_000, 3_000, 2_000),
    (10_000, 0, 11_000, 30_000, 600_000),
    # A five second sampling interval, which is what the phone uses: the
    # credit comes from the clock, not from how many samples there were.
    (10_000, 0, 15_000, 5_000, IDLE_THRESHOLD_MS),
    (10_000, 0, 15_000, 2_000, IDLE_THRESHOLD_MS),
]

#: (focus, short break, long break, blocks per set, sets, elapsed)
FOCUS_CASES = [
    (25, 5, 15, 4, 2, 0),
    (25, 5, 15, 4, 2, 10 * MINUTE),
    (25, 5, 15, 4, 2, 25 * MINUTE),
    (25, 5, 15, 4, 2, 27 * MINUTE),
    (25, 5, 15, 4, 2, 30 * MINUTE),
    (25, 5, 15, 4, 2, 60 * MINUTE),
    (25, 5, 15, 4, 2, 10 * 60 * MINUTE),
    (25, 5, 15, 4, 2, -5 * MINUTE),
    (50, 10, 20, 1, 1, 30 * MINUTE),
]

#: (worked, watched, task) spans applied in order to one record.
RECORD_CASES = [
    [],
    [(1_000, 1_000, "")],
    [(1_000, 1_000, "DSA")],
    [(1_000, 1_000, "DSA"), (2_000, 2_000, "DSA")],
    [(1_000, 1_000, "DSA"), (2_000, 2_000, "Javascript guide")],
    # Watched without working, which is the ordinary case of sitting still.
    [(0, 1_000, "DSA")],
    # A task named on a span that credited nothing must not create a zero row.
    [(0, 5_000, "DSA"), (3_000, 3_000, "")],
    # Negative spans are clamped rather than subtracted.
    [(-5_000, -5_000, "DSA"), (1_000, 1_000, "DSA")],
]

#: (worked, watched, focus elapsed)
STUDIED_CASES = [
    (0, 0, 0),
    (0, 0, 10 * MINUTE),
    (5 * MINUTE, 10 * MINUTE, 10 * MINUTE),
    (10 * MINUTE, 10 * MINUTE, 10 * MINUTE),
    # More worked than focus spent, which sampling slop can produce. The
    # share is capped rather than reported above one.
    (11 * MINUTE, 11 * MINUTE, 10 * MINUTE),
    # A stretch nothing was watching, which is named once it passes a minute.
    (5 * MINUTE, 6 * MINUTE, 25 * MINUTE),
    (5 * MINUTE, 25 * MINUTE - 30 * SECOND, 25 * MINUTE),
    (30 * SECOND, 60 * SECOND, 60 * SECOND),
    # The opening seconds of a session, where both figures are under a
    # minute. This is what every session starts by saying.
    (12 * SECOND, 20 * SECOND, 20 * SECOND),
    (0, 5 * SECOND, 5 * SECOND),
]

#: (tracking, working, worked, watched, focus elapsed, worked today)
#:
#: studied is None when there is no session, which is the row with a null
#: focus elapsed below. The four cases the badge distinguishes are all here,
#: including the one that has to read as absent rather than as zero.
BADGE_CASES = [
    (False, False, None, None, None, 0),
    (False, False, None, None, None, 20 * MINUTE),
    (False, False, None, None, None, 30 * SECOND),
    (False, False, 5 * MINUTE, 5 * MINUTE, 10 * MINUTE, 5 * MINUTE),
    (True, True, 5 * MINUTE, 5 * MINUTE, 10 * MINUTE, 5 * MINUTE),
    (True, False, 5 * MINUTE, 5 * MINUTE, 10 * MINUTE, 5 * MINUTE),
    (True, True, 30 * SECOND, 30 * SECOND, 60 * SECOND, 30 * SECOND),
    (True, True, 0, 0, 10 * MINUTE, 0),
]

#: Sessions in a day, as (start offset from the day's start, worked, by task).
DAY_CASES = [
    [],
    [(9 * 60 * MINUTE, 20 * MINUTE, {"DSA": 20 * MINUTE})],
    [
        (9 * 60 * MINUTE, 20 * MINUTE, {"DSA": 20 * MINUTE}),
        (11 * 60 * MINUTE, 35 * MINUTE, {"DSA": 15 * MINUTE, "Javascript guide": 20 * MINUTE}),
    ],
    # One from yesterday, which must not be counted, and one from today.
    [
        (-3 * 60 * MINUTE, 99 * MINUTE, {"DSA": 99 * MINUTE}),
        (60 * MINUTE, 20 * MINUTE, {"DSA": 20 * MINUTE}),
    ],
    # A session that began exactly at the day's start belongs to the day.
    [(0, 10 * MINUTE, {"DSA": 10 * MINUTE})],
]

DAY_START = 1_700_000_000_000


def credit_payload():
    cases = []
    for prev_now, prev_idle, now, idle, threshold in CREDIT_CASES:
        previous = Sample(now_ms=prev_now, idle_ms=prev_idle)
        current = Sample(now_ms=now, idle_ms=idle)
        worked, watched = credit_ms(previous, current, clamp_threshold(threshold))
        cases.append({
            "previous": {"now_ms": prev_now, "idle_ms": prev_idle},
            "current": {"now_ms": now, "idle_ms": idle},
            "threshold_ms": threshold,
            "clamped_threshold_ms": clamp_threshold(threshold),
            "worked_ms": worked,
            "watched_ms": watched,
            "previous_working": is_working(prev_idle, clamp_threshold(threshold)),
            "current_working": is_working(idle, clamp_threshold(threshold)),
        })
    return cases


def focus_payload():
    cases = []
    for focus, short, long, blocks, sets, elapsed in FOCUS_CASES:
        settings = FocusSettings(
            focus_minutes=focus,
            short_break_minutes=short,
            long_break_minutes=long,
            focus_blocks_per_set=blocks,
            sets=sets,
        )
        cases.append({
            "settings": settings.to_dict(),
            "elapsed_ms": elapsed,
            "focus_elapsed_ms": focus_elapsed_ms(settings.build_plan(), elapsed),
        })
    return cases


def record_payload():
    cases = []
    for spans in RECORD_CASES:
        record = Record(start_wall_ms=DAY_START, task="DSA")
        for worked, watched, task in spans:
            record = record.plus(worked, watched, task=task)
        cases.append({
            "spans": [
                {"worked_ms": worked, "watched_ms": watched, "task": task}
                for worked, watched, task in spans
            ],
            "worked_ms": record.worked_ms,
            "watched_ms": record.watched_ms,
            "by_task": {name: ms for name, ms in record.by_task},
            "attributed_ms": record.attributed_ms,
            "unattributed_ms": record.unattributed_ms,
        })
    return cases


def studied_payload():
    cases = []
    for worked, watched, focus in STUDIED_CASES:
        studied = Studied(worked_ms=worked, watched_ms=watched, focus_elapsed_ms=focus)
        cases.append({
            "worked_ms": worked,
            "watched_ms": watched,
            "focus_elapsed_ms": focus,
            "percent": studied.percent,
            "unwatched_ms": studied.unwatched_ms,
            "describe": studied.describe(),
        })
    return cases


def badge_payload():
    from focus.core.activity import Live

    cases = []
    for tracking, working, worked, watched, focus, today in BADGE_CASES:
        studied = (
            None
            if focus is None
            else Studied(worked_ms=worked, watched_ms=watched, focus_elapsed_ms=focus)
        )
        live = Live(
            tracking=tracking,
            working=working,
            studied=studied,
            worked_today_ms=today,
        )
        badge = studied_badge(live)
        cases.append({
            "tracking": tracking,
            "working": working,
            "studied": None if studied is None else {
                "worked_ms": worked,
                "watched_ms": watched,
                "focus_elapsed_ms": focus,
            },
            "worked_today_ms": today,
            "text": badge.text,
            "state": badge.state,
        })
    return cases


def day_payload():
    cases = []
    for sessions in DAY_CASES:
        records = [
            Record(
                start_wall_ms=DAY_START + offset,
                worked_ms=worked,
                watched_ms=worked,
                by_task=tuple(sorted(by_task.items())),
            )
            for offset, worked, by_task in sessions
        ]
        cases.append({
            "day_start_wall_ms": DAY_START,
            "sessions": [
                {"start_wall_ms": DAY_START + offset, "worked_ms": worked, "by_task": by_task}
                for offset, worked, by_task in sessions
            ],
            "worked_today_ms": worked_since(records, DAY_START),
            "today_by_task": worked_by_task_since(records, DAY_START),
        })
    return cases


def main() -> int:
    payload = {
        "note": "Generated by tools/write_activity.py. Do not edit by hand.",
        "idle_threshold_ms": IDLE_THRESHOLD_MS,
        "max_gap_ms": MAX_GAP_MS,
        "credit": credit_payload(),
        "focus": focus_payload(),
        "records": record_payload(),
        "studied": studied_payload(),
        "badges": badge_payload(),
        "days": day_payload(),
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(f"wrote {FIXTURE.relative_to(ROOT)}")
    for name in ("credit", "focus", "records", "studied", "badges", "days"):
        print(f"  {len(payload[name])} {name} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
