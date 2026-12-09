#!/usr/bin/env python3
"""
Write the shared fixture for the effort clock.

This is the arithmetic that decides when a focus block ends, so it is the
worst place in the project for the two devices to disagree: a phone that
advanced faster than the laptop would unblock your apps while the laptop
still held them, and a phone that advanced slower would block them after the
laptop let go. desktop/focus/core/effort.py and android/.../core/Effort.kt
are both tested against this file, so a judgement changed in one language and
not the other fails rather than drifting.

Three kinds of case, because there are three separate calculations:

    advance    where one span leaves E, and how much of that span was wall
               clock time inside a focus phase, which is the only pair the
               worked share can be drawn from
    credit     how much of a cumulative claim may be spent on one span, which
               is the clamp the whole security argument rests on
    witness    what several reporters together are owed, which is a maximum
               over each one's unpaid backlog and never over their totals, and
               what each of them has spent once a credit is paid
    claim_wire the request body a claim travels in, read by the daemon's own
               parser, so the phone's spelling of those two fields is pinned
               to the spelling the daemon accepts rather than to a comment

The clock that carries the figures is not here, and both devices keep one.
EffectiveClock's stamps and its reboot handling are tested in each language
on its own, because the inputs are platform clocks rather than values: the
laptop reads CLOCK_BOOTTIME and a boot_id out of /proc, and the phone has no
boot_id at all and infers a reboot from elapsedRealtime restarting. What the
two have to agree about to the millisecond is the arithmetic above, and that
is what this file pins.

Run from the repository root:

    python3 tools/write_effort.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from focus.core.activity import MAX_GAP_MS  # noqa: E402
from focus.core.api import parse_claim  # noqa: E402
from focus.core.effort import (  # noqa: E402
    CLAIM_BANK_MS,
    CLAIM_STALE_MS,
    Claim,
    Effort,
    advance,
    creditable,
    outstanding,
    spend,
    unspent,
)
from focus.core.plan import FocusSettings  # noqa: E402

FIXTURE = ROOT / "android" / "app" / "src" / "test" / "resources" / "effort.json"

SECOND = 1_000
MINUTE = 60_000
HOUR = 60 * MINUTE

#: The plan every advance case runs against: twenty-five on, five off, four
#: times. The default, so the numbers here are the numbers a real session has.
SETTINGS = FocusSettings(
    focus_minutes=25,
    short_break_minutes=5,
    long_break_minutes=15,
    focus_blocks_per_set=4,
    sets=1,
)
PLAN = SETTINGS.build_plan()
FOCUS_MS = 25 * MINUTE
BREAK_MS = 5 * MINUTE

#: (effective, span, active)
#:
#: Chosen to land on every branch of advance rather than to look realistic.
#: The ones that matter are the stall, the boundary crossings, and the two
#: ways a span can be refused.
ADVANCE_CASES = [
    # Working throughout: the clock moves by the whole span.
    (0, 10 * MINUTE, 10 * MINUTE),
    # Working part of it: it moves by that part, and the rest of the span is
    # still wall clock time inside the block.
    (0, 10 * MINUTE, 4 * MINUTE),
    # Sitting through it: the stall, which is the whole feature.
    (0, 10 * MINUTE, 0),
    # One millisecond either side of nothing, since zero is a branch.
    (0, 10 * MINUTE, 1),
    (0, 1, 1),
    # Claiming more than the span: clamped to the span, never believed.
    (0, MINUTE, HOUR),
    # Nothing to measure.
    (0, 0, 0),
    (0, -SECOND, 10 * MINUTE),
    (0, 10 * MINUTE, -SECOND),
    # A break: it advances whether or not anybody touched anything, and none
    # of it counts as focus wall time.
    (FOCUS_MS, 2 * MINUTE, 0),
    (FOCUS_MS, 2 * MINUTE, 2 * MINUTE),
    # Typing through a break must not bank credit for the block after it, or
    # a five minute break would start the next block a third finished.
    (FOCUS_MS, BREAK_MS + MINUTE, BREAK_MS + MINUTE),
    # A span that crosses out of focus: the activity is spent on the earliest
    # part, so the focus side takes what it needs and the break takes time.
    (FOCUS_MS - MINUTE, 3 * MINUTE, 3 * MINUTE),
    (FOCUS_MS - MINUTE, 3 * MINUTE, 30 * SECOND),
    # Several boundaries in one span, which is why this is a loop.
    (FOCUS_MS - MINUTE, 40 * MINUTE, 40 * MINUTE),
    # A span longer than the tracker will ever credit, which the clock still
    # has to answer for: nothing samples this far apart, and the answer must
    # not be special-cased in one language only.
    (0, MAX_GAP_MS + SECOND, MAX_GAP_MS + SECOND),
    # Past the end of the plan: neither earned nor counted.
    (PLAN.total_ms, 10 * MINUTE, 10 * MINUTE),
    (PLAN.total_ms - MINUTE, 10 * MINUTE, 10 * MINUTE),
    # Deep in the plan, in the last focus block.
    (3 * (FOCUS_MS + BREAK_MS), 10 * MINUTE, 5 * MINUTE),
]

#: (total claimed, credited total, span, bank)
CREDIT_CASES = [
    # An hour claimed inside a one second tick buys one second. The floor.
    (HOUR, 0, SECOND, CLAIM_BANK_MS),
    # The honest case: a reporter five seconds behind, spending five seconds.
    (5 * SECOND, 0, 5 * SECOND, CLAIM_BANK_MS),
    # You cannot spend what has already been spent.
    (5 * SECOND, 5 * SECOND, MINUTE, CLAIM_BANK_MS),
    # A backlog is spendable up to the bank, and no further.
    (10 * MINUTE, 0, MINUTE, CLAIM_BANK_MS),
    (HOUR, 0, HOUR, CLAIM_BANK_MS),
    # Both edges of the bank exactly.
    (CLAIM_BANK_MS, 0, CLAIM_BANK_MS, CLAIM_BANK_MS),
    (CLAIM_BANK_MS + 1, 0, CLAIM_BANK_MS + 1, CLAIM_BANK_MS),
    (CLAIM_BANK_MS - 1, 0, CLAIM_BANK_MS - 1, CLAIM_BANK_MS),
    # A claim that went backwards credits nothing rather than rewinding.
    (SECOND, 10 * SECOND, MINUTE, CLAIM_BANK_MS),
    (0, 10 * SECOND, MINUTE, CLAIM_BANK_MS),
    # Negative and zero spans.
    (HOUR, 0, 0, CLAIM_BANK_MS),
    (HOUR, 0, -SECOND, CLAIM_BANK_MS),
    # A zero bank buys nothing, whatever is claimed.
    (HOUR, 0, MINUTE, 0),
    # A bank wider than the span, which is the attendance mode the daemon
    # falls into when nothing can report to it at all.
    (HOUR, 0, 10 * MINUTE, HOUR),
]

#: (now, paid out so far, baselines, [(source, session start, worked, received)])
#:
#: Against a session begun at START. The baselines are the point of these:
#: the arithmetic used to take a maximum over the claimed totals, which is
#: right only while every reporter has seen the same amount of the session,
#: and silently freezes the clock for good the moment they have not.
START = 1_700_000_000_000
NOW = START + 10 * MINUTE
WITNESS_CASES = [
    # Nothing at all.
    (NOW, 0, {}, []),
    # One reporter, seen before, with five minutes nobody has paid for.
    (NOW, 0, {"a": 0}, [("a", START, 5 * MINUTE, NOW)]),
    # Two that saw the same minutes: the larger backlog wins, they are not
    # added together.
    (NOW, 0, {"a": 0, "b": 0},
     [("a", START, 5 * MINUTE, NOW), ("b", START, 5 * MINUTE, NOW)]),
    (NOW, 0, {"a": 0, "b": 0},
     [("a", START, 3 * MINUTE, NOW), ("b", START, 9 * MINUTE, NOW)]),
    # The case the whole rewrite is for. The phone saw five minutes and has
    # been paid for all of it; the laptop saw two and a half and has been paid
    # for two. A maximum over totals says nothing is owed, for the rest of the
    # session. A maximum over backlogs says thirty seconds.
    (NOW, 5 * MINUTE, {"phone": 5 * MINUTE, "laptop": 2 * MINUTE},
     [("phone", START, 5 * MINUTE, NOW),
      ("laptop", START, 2 * MINUTE + 30 * SECOND, NOW)]),
    # The same the other way round. Nothing here is about phones.
    (NOW, 9 * MINUTE, {"phone": 0, "laptop": 9 * MINUTE},
     [("phone", START, 30 * SECOND, NOW), ("laptop", START, 9 * MINUTE, NOW)]),
    # A reporter seen for the first time part way through a session, which is
    # a phone just paired or a daemon just restarted. Its total is assumed to
    # have been paid for already, up to what has actually been paid out.
    (NOW, 45 * MINUTE, {}, [("new", START, 20 * MINUTE, NOW)]),
    # And the same at the start of a session, where nothing has been paid out
    # and the whole of a first claim is new. This must cost nothing: it
    # happens every time a session begins.
    (NOW, 0, {}, [("new", START, 5 * SECOND, NOW)]),
    # A claim about another session is ignored.
    (NOW, 0, {"a": 0, "b": 0},
     [("a", START, MINUTE, NOW), ("b", START + 1, HOUR, NOW)]),
    # A stale claim is ignored, and a dead reporter cannot hold the figure
    # down either, because it is dropped rather than counted as zero.
    (NOW, 0, {"a": 0, "b": 0},
     [("a", START, MINUTE, NOW), ("b", START, HOUR, NOW - CLAIM_STALE_MS - 1)]),
    (NOW, 0, {"a": 0, "b": 0},
     [("a", START, 0, NOW - CLAIM_STALE_MS - 1), ("b", START, 9 * MINUTE, NOW)]),
    # Exactly at the edge of fresh, and one millisecond past it.
    (NOW, 0, {"a": 0}, [("a", START, HOUR, NOW - CLAIM_STALE_MS)]),
    (NOW, 0, {"a": 0}, [("a", START, HOUR, NOW - CLAIM_STALE_MS - 1)]),
    # A claim from the future is a broken clock, not a very recent one.
    (NOW, 0, {"a": 0}, [("a", START, HOUR, NOW + MINUTE)]),
    # A negative claim cannot pull the figure below zero.
    (NOW, 0, {"a": 0}, [("a", START, -HOUR, NOW)]),
    # A reporter claiming less than it has spent stalls rather than rewinding,
    # and its baseline is held rather than pulled down, or it could earn that
    # work a second time.
    (NOW, MINUTE, {"a": MINUTE}, [("a", START, 0, NOW)]),
    # A source that has stopped growing stops paying: the credit cannot push
    # its baseline past its own total.
    (NOW, 5 * SECOND, {"a": 4 * SECOND}, [("a", START, 5 * SECOND, NOW)]),
]

#: What a case pays out before the baselines are read back. A second, which is
#: the daemon's tick, so the baselines move the way they do in production.
CREDITED = SECOND

#: (elapsed) for the pair a reader falls back to with no clock to read.
ELAPSED_CASES = [0, -5 * MINUTE, 10 * MINUTE, FOCUS_MS, 28 * MINUTE, 40 * MINUTE,
                 PLAN.total_ms, PLAN.total_ms + HOUR]


def advance_payload():
    cases = []
    for effective, span, active in ADVANCE_CASES:
        moved, focus_wall = advance(effective, PLAN, span, active)
        snapshot = PLAN.snapshot_at(moved)
        cases.append({
            "effective_ms": effective,
            "span_ms": span,
            "active_ms": active,
            "moved_ms": moved,
            "focus_wall_added_ms": focus_wall,
            # The phase the clock lands in, because that is what every
            # reader actually asks for and it is worth pinning that the two
            # languages agree about it and not only about the number.
            "phase_kind": snapshot.kind.value if snapshot is not None else None,
            "phase_index": snapshot.human_index if snapshot is not None else 0,
            "phase_remaining_ms": snapshot.remaining_ms if snapshot is not None else 0,
        })
    return cases


def credit_payload():
    return [
        {
            "total_claimed_ms": claimed,
            "credited_total_ms": credited,
            "unspent_ms": unspent(claimed, credited),
            "span_ms": span,
            "bank_ms": bank,
            "creditable_ms": creditable(unspent(claimed, credited), span, bank),
        }
        for claimed, credited, span, bank in CREDIT_CASES
    ]


def witness_payload():
    cases = []
    for now, paid, spent, claims in WITNESS_CASES:
        built = {
            source: Claim(
                session_start_wall_ms=start,
                worked_ms=worked,
                received_wall_ms=received,
            )
            for source, start, worked, received in claims
        }
        cases.append({
            "session_start_wall_ms": START,
            "now_wall_ms": now,
            "paid_total_ms": paid,
            "spent": dict(spent),
            "claims": {
                source: {
                    "session_start_wall_ms": claim.session_start_wall_ms,
                    "worked_ms": claim.worked_ms,
                    "received_wall_ms": claim.received_wall_ms,
                    "fresh": claim.fresh(now),
                }
                for source, claim in built.items()
            },
            "outstanding_ms": outstanding(built, spent, paid, START, now),
            "credited_ms": CREDITED,
            "spent_after": spend(built, spent, paid, CREDITED, START, now),
        })
    return cases


def elapsed_payload():
    return [
        {
            "elapsed_ms": elapsed,
            "effective_ms": Effort.from_elapsed(PLAN, elapsed).effective_ms,
            "focus_wall_ms": Effort.from_elapsed(PLAN, elapsed).focus_wall_ms,
        }
        for elapsed in ELAPSED_CASES
    ]


#: (session_start_wall_ms, worked_ms) for a claim on the wire.
#:
#: The negative one is the case worth having: both senders clamp it and the
#: daemon clamps it again, so what this pins is that all three agree a
#: negative total is zero rather than a smaller claim.
CLAIM_WIRE_CASES = [
    (1_700_000_000_000, 0),
    (1_700_000_000_000, 42 * SECOND),
    (1_700_000_000_000, 25 * MINUTE),
    (1_700_000_000_000, 3 * HOUR + 17 * MINUTE),
    (1_700_000_000_000, -90 * SECOND),
    (1, 1),
]

#: When the daemon stamped the claims below. Any value; it is not on the wire.
RECEIVED = 1_700_000_600_000


def claim_wire_payload():
    cases = []
    for start, worked in CLAIM_WIRE_CASES:
        body = json.dumps(
            {"effort": {"session_start_wall_ms": start, "worked_ms": worked}}
        )
        claim = parse_claim(body.encode(), RECEIVED)
        assert claim is not None, body
        cases.append({
            "session_start_wall_ms": start,
            "worked_ms": worked,
            "body": body,
            "read_session_start_wall_ms": claim.session_start_wall_ms,
            "read_worked_ms": claim.worked_ms,
        })
    return cases


def main() -> int:
    payload = {
        "note": "Generated by tools/write_effort.py. Do not edit by hand.",
        "claim_bank_ms": CLAIM_BANK_MS,
        "claim_stale_ms": CLAIM_STALE_MS,
        "settings": SETTINGS.to_dict(),
        "advance": advance_payload(),
        "credit": credit_payload(),
        "witness": witness_payload(),
        "elapsed_fallback": elapsed_payload(),
        "claim_wire": claim_wire_payload(),
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(f"wrote {FIXTURE.relative_to(ROOT)}")
    for name in ("advance", "credit", "witness", "elapsed_fallback", "claim_wire"):
        print(f"  {len(payload[name])} {name} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
