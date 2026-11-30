#!/usr/bin/env python3
"""
Write the shared fixture for the block strip.

The strip is the one thing on both screens that is a picture of the same
plan: the same boxes, the same widths, the same line of credit underneath.
Two pictures of one plan that disagree would be worse than one picture, so
the arithmetic lives in desktop/focus/core/display.py, the phone has a copy
in android/.../core/Segments.kt, and both are tested against this file.

Two kinds of case, because there are two separate calculations:

    blocks   what each box is doing at a given moment, and the caption
    widths   how wide to draw each box in the room available

The widths are kept separate because they are the part with no clock in
them at all. They are also the part most likely to drift: the minimum width
and the overshoot it creates are a judgement, and a judgement copied by hand
into a second language is a judgement that will eventually be made twice.

Run from the repository root:

    python3 tools/write_segments.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.display import segment_widths, segments_for  # noqa: E402
from focus.core.plan import FocusSettings, Session, SessionStart  # noqa: E402

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "segments.json"

MINUTE = 60_000

#: (focus, short break, long break, blocks per set, sets, elapsed ms)
#:
#: The elapsed times are chosen to land in each kind of place a plan has: the
#: first instant, inside a focus block, inside a short break, inside a long
#: break, inside the last block, and past the end.
BLOCK_SCENARIOS = [
    (25, 5, 15, 4, 1, 0),
    (25, 5, 15, 4, 1, 10 * MINUTE),
    (25, 5, 15, 4, 1, 27 * MINUTE),
    (25, 5, 15, 4, 1, 61 * MINUTE),
    (25, 5, 15, 4, 1, 100 * MINUTE),
    (25, 5, 15, 4, 1, 999 * MINUTE),
    (25, 5, 15, 1, 1, 0),
    (25, 5, 15, 1, 1, 24 * MINUTE),
    (25, 5, 15, 2, 2, 0),
    (25, 5, 15, 2, 2, 56 * MINUTE),
    (25, 5, 15, 2, 2, 70 * MINUTE),
    (50, 10, 30, 3, 2, 125 * MINUTE),
    # Out of range on every field, to pin that the fixture is generated from
    # the sanitised settings rather than the ones handed in.
    (1, 0, 1, 0, 0, 3 * MINUTE),
    (999, 999, 999, 99, 99, 0),
]

#: (durations in minutes, usable width)
#:
#: The last three are the cases the minimum width exists for: a five minute
#: break beside a fifty minute block, a row too narrow to pay for its own
#: minimums, and a width of zero.
WIDTH_SCENARIOS = [
    ([25], 250.0),
    ([25, 5, 25], 250.0),
    ([25, 5, 25, 5, 25, 5, 25], 250.0),
    ([25, 5, 25, 5, 25, 5, 25], 420.0),
    ([50, 10, 50, 30, 50], 300.0),
    ([5, 50], 100.0),
    ([25, 5, 25, 5, 25, 5, 25], 60.0),
    ([5] * 12, 30.0),
    ([25, 5, 25], 0.0),
]


def block_case(focus, short, long, blocks, sets, elapsed):
    settings = FocusSettings(
        focus_minutes=focus,
        short_break_minutes=short,
        long_break_minutes=long,
        focus_blocks_per_set=blocks,
        sets=sets,
    )
    session = Session(settings=settings, start=SessionStart(wall_ms=0, boot_ms=0))
    board = segments_for(session, elapsed, elapsed)
    return {
        "settings": settings.to_dict(),
        "elapsed_ms": elapsed,
        "caption": board.caption,
        "blocks_done": board.blocks_done,
        "blocks_total": board.blocks_total,
        "block_now": board.block_now,
        "segments": [
            {
                "index": segment.index,
                "focus": segment.is_focus,
                "state": segment.state,
                "fraction": segment.fraction,
                "duration_ms": segment.duration_ms,
            }
            for segment in board.segments
        ],
    }


def width_case(minutes, usable):
    durations = [m * MINUTE for m in minutes]
    return {
        "durations_ms": durations,
        "usable": usable,
        "widths": list(segment_widths(durations, usable)),
    }


def build() -> dict:
    return {
        "note": ("Generated from desktop/focus/core/display.py. The phone's "
                 "segmentsFor and segmentWidths are tested against it so the "
                 "two devices cannot draw one plan two ways. Regenerate with "
                 "tools/write_segments.py."),
        "blocks": [block_case(*case) for case in BLOCK_SCENARIOS],
        "widths": [width_case(*case) for case in WIDTH_SCENARIOS],
    }


def main() -> int:
    data = build()
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(data, indent=1) + "\n")
    print(f"wrote {len(data['blocks'])} block cases and "
          f"{len(data['widths'])} width cases to {FIXTURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
