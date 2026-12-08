"""
The clock that only runs while you are working, as pure functions.

A focus phase used to advance because time passed. It now advances because
you worked: a twenty-five minute block is twenty-five minutes of hands
moving, and a block you sat through without touching anything does not end.
The break is bought rather than waited for.

What changes is the *input* to the phase calculation and nothing else.
plan.snapshot_at() is untouched, and so is every fixture that pins what it
answers. Where the rest of the project passes "milliseconds since the session
started", it will pass E, the milliseconds of effort banked into this session.
Phase, remaining, fraction and whether apps are held are still pure functions
of that one number, computed on demand and never stored beside each other, so
they still cannot drift apart.

The cost, stated plainly because the README used to promise otherwise: E is
not a pure function of (plan, start, now). It is the integral of a signal
nobody kept, so it has to be accumulated and written down. One number, one
writer, and the thing the original design was guarding against, a stored
"seconds remaining" ticking down beside an "is focus active" flag, is still
impossible to express.

## Why this file does not measure anything

It is handed spans and activity and returns arithmetic. The measuring is done
by whatever can see a keyboard, which on this machine is the floating timer
reading GNOME's idle monitor, and on the phone is the accessibility service.
Those run as the user. This file, and the daemon that will call it, run as
root and believe nothing they are told beyond what they can bound themselves.

## The floor, which is the whole security argument

A reporter can lie, because it is the only witness to "a human is present"
and a lying witness is indistinguishable from an honest one. So the daemon
does not trust the claim; it bounds it. Every credit is clamped to a span the
daemon timed on its own monotonic clock, E only ever increases, and E starts
at zero. From those three:

    No claim, however forged, can make a focus phase end sooner than it does
    today. The best a liar achieves is "I was here the whole time", which is
    exactly the wall clock behaviour that came before.

That is a commitment device rather than a security boundary, and it is the
best available: the alternative is for root to read the user's own session
bus, which the user also owns. Holding the apps frozen is unaffected, stays
kernel enforced, and is not part of this.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .activity import REPORT_STALE_MS, focus_elapsed_ms, format_worked
from .plan import FocusPlan

VERSION = 1

#: The most unwitnessed advance one claim can buy, in milliseconds.
#:
#: A claim is cumulative, so a reporter that has been quiet for a while
#: arrives with a backlog and the daemon would otherwise run the clock at
#: wall rate until the backlog was spent, with nobody necessarily present.
#: Thirty seconds is room for a fifteen second reporter plus a slow tick, and
#: small enough that the worst a forged total buys is half a minute.
CLAIM_BANK_MS = 30_000

#: How old a claim may be and still count. The same two minutes a progress
#: report gets, and for the same reason: longer than any sane reporting
#: interval, short enough that a dead reporter stops moving the clock.
CLAIM_STALE_MS = REPORT_STALE_MS

#: How long the clock may stand still before it is worth saying out loud.
#:
#: A reporter speaks every five seconds and calls you present if your last
#: input was under ten seconds ago, so fifteen seconds of nothing credited is
#: the first moment that cannot be sampling slack. Below it, saying "waiting
#: on you" would blink on every pause for thought.
QUIET_MS = 15_000


@dataclass(frozen=True)
class Effort:
    """
    What a reader needs to know about the clock: the effort, and its cost.

    The two travel together because they are a fraction. effective_ms is the
    numerator of "how far through the plan", focus_wall_ms is the denominator
    of "and how long that took", and a caller handed only the first would
    have to guess the second. The old guess was focus_elapsed_ms(plan, E),
    which after this change reads one hundred per cent for every session for
    ever: E advances by exactly the effort credited, so comparing effort
    against itself can only ever be total.
    """

    effective_ms: int = 0
    focus_wall_ms: int = 0

    @staticmethod
    def from_elapsed(plan: FocusPlan, elapsed_ms: int) -> "Effort":
        """
        The pair as it reads when nothing is keeping a clock: elapsed time as
        the effort, and the focus part of that elapsed time as its cost.

        This is the behaviour the whole project had before the clock, and it
        is here rather than written out at each caller because it is the
        fallback in effortread.py and the starting point of most of the
        tests, and those two agreeing is what makes the tests about anything.
        """
        elapsed = max(0, int(elapsed_ms))
        return Effort(
            effective_ms=elapsed, focus_wall_ms=focus_elapsed_ms(plan, elapsed)
        )


@dataclass(frozen=True)
class Claim:
    """
    One reporter's cumulative account of a session, as received.

    Cumulative, not per window, and that is load bearing. The daemon advances
    about once a second and a reporter speaks every few seconds, so a figure
    meaning "active milliseconds since I last spoke" would be clamped to the
    one tick it happened to land on and almost all of it would vanish. A
    running total is idempotent instead: it survives a dropped report, a
    duplicated one and an out of order one, and it is the number both
    trackers already keep.

    session_start_wall_ms makes a claim about a session that has since ended
    worthless rather than dangerous.
    """

    session_start_wall_ms: int
    worked_ms: int
    received_wall_ms: int

    def fresh(self, now_wall_ms: int, stale_ms: int = CLAIM_STALE_MS) -> bool:
        age = now_wall_ms - self.received_wall_ms
        # A claim from the future is not fresh, it is a broken clock.
        return 0 <= age <= stale_ms


def combine(
    claims: Iterable[Claim],
    session_start_wall_ms: int,
    now_wall_ms: int,
    stale_ms: int = CLAIM_STALE_MS,
) -> int:
    """
    What the sources together say this session has earned, in total.

    The largest fresh claim, never the sum. Two devices watching one person
    are overlapping observations of the same minutes, and adding them would
    let a laptop and a phone on the same desk earn a block twice as fast as
    either alone. The maximum is the honest reading of "either device counts":
    whichever saw more of you is believed, and neither is doubled.

    Stale and mismatched claims are dropped rather than being treated as
    zero, which matters because this is a maximum: one dead reporter must not
    be able to hold the figure down, and one live one must not be able to
    raise it on behalf of a session that is over.
    """
    best = 0
    for claim in claims:
        if claim.session_start_wall_ms != session_start_wall_ms:
            continue
        if not claim.fresh(now_wall_ms, stale_ms):
            continue
        best = max(best, max(0, claim.worked_ms))
    return best


def creditable(
    total_claimed_ms: int,
    credited_total_ms: int,
    span_ms: int,
    bank_ms: int = CLAIM_BANK_MS,
) -> int:
    """
    How many milliseconds of a claim may be spent on this span.

    Three clamps, and each one is load bearing:

    the span     a claim of an hour arriving inside a one second tick buys
                 one second. This is the floor the whole design rests on.
    the backlog  you cannot spend what has already been spent, which is what
                 makes a cumulative claim safe to replay.
    the bank     and you cannot spend an unbounded backlog all at once, so a
                 reporter that was quiet for an hour, or lied about one, moves
                 the clock by at most the bank before it has to speak again.

    A backlog that has gone backwards credits nothing rather than going
    negative: a phone reinstalled mid session arrives claiming less than it
    already spent, and the answer to that is to stall, not to rewind.
    """
    span = max(0, int(span_ms))
    backlog = max(0, int(total_claimed_ms) - int(credited_total_ms))
    return min(span, backlog, max(0, int(bank_ms)))


def advance(
    effective_ms: int,
    plan: FocusPlan,
    span_ms: int,
    active_ms: int,
) -> tuple[int, int]:
    """
    Move the clock through one span, and say how much of it was focus.

    Returns (effective_ms, focus_wall_added_ms).

    A loop rather than a branch, because a span can cross a boundary and the
    rule on each side of it is different. Inside a focus phase the clock moves
    by the active part of the span only, so stillness stalls it. Inside a
    break it moves by the whole span, because a break is rest and rest is
    measured in time passing.

    Two judgements worth stating, since both are choices and both are the
    conservative one:

    Activity is spent on the earliest part of the span. A span straddling a
    focus to break boundary therefore misplaces at most one sampling interval,
    which is the same tolerance the activity tracker already documents for
    crediting a span to the phase it ends in.

    A break consumes the activity budget. Typing through your break does not
    bank credit for the focus phase after it, which it otherwise would, and a
    five minute break would start the next block already a third finished.

    focus_wall_added_ms is wall time spent inside a focus phase, idle included,
    and it is not the same as the effort banked. It is the denominator for
    "twenty-five minutes of work took forty-eight minutes of clock". Deriving
    that from the plan and E instead would read one hundred per cent for every
    session forever, because E advances by exactly the amount credited.
    """
    effective = max(0, int(effective_ms))
    real = max(0, int(span_ms))
    # Activity cannot exceed the span it was observed in. A reporter claiming
    # otherwise is clamped here rather than believed.
    active = min(max(0, int(active_ms)), real)
    focus_wall = 0

    while real > 0:
        snapshot = plan.snapshot_at(effective)
        if snapshot is None:
            # Past the end of the plan. The rest of the span belongs to no
            # phase, so it is neither earned nor counted as focus.
            break

        if snapshot.kind.is_focus:
            step = min(snapshot.remaining_ms, active)
            if step <= 0:
                # Nothing left to earn with. Everything still to come in this
                # span passed inside a focus phase without moving the clock,
                # which is the stall, and all of it counts as focus wall time
                # because that is exactly what the denominator is for.
                focus_wall += real
                break
            effective += step
            active -= step
            real -= step
            focus_wall += step
        else:
            # remaining_ms is at least one inside a phase, because a boundary
            # belongs to the phase after it, so this always makes progress.
            step = min(snapshot.remaining_ms, real)
            effective += step
            real -= step
            active = max(0, active - step)

    return effective, focus_wall


@dataclass(frozen=True)
class EffectiveClock:
    """
    The one mutable fact a session now has, and who it belongs to.

    session_start_wall_ms is identity, not decoration. A clock whose session
    does not match the running one is worthless and is treated as no clock at
    all, which is what stops a leftover file giving a fresh session a head
    start.

    boot_id is read from /proc/sys/kernel/random/boot_id by the caller. It
    tells a reboot from a long suspend honestly, where comparing boot clocks
    only infers it.
    """

    session_start_wall_ms: int
    effective_ms: int = 0
    credited_total_ms: int = 0
    focus_wall_ms: int = 0
    updated_wall_ms: int = 0
    updated_boot_ms: int = 0
    boot_id: str = ""

    #: When the clock last actually moved, as opposed to when it was last
    #: looked at. updated_wall_ms is refreshed on every tick whether anything
    #: was credited or not, so the two together are the only way to tell
    #: "the daemon is running and you are not working" from "nothing is
    #: running at all". Those need different words and one of them is a bug
    #: report, so they must not share a number.
    moved_wall_ms: int = 0

    def belongs_to(self, session_start_wall_ms: int) -> bool:
        return self.session_start_wall_ms == session_start_wall_ms

    @property
    def effort(self) -> Effort:
        """The pair a reader wants, so neither half can be read alone."""
        return Effort(
            effective_ms=self.effective_ms, focus_wall_ms=self.focus_wall_ms
        )

    def quiet_for_ms(self, now_wall_ms: int) -> int:
        """
        How long since the clock last moved. Zero if it never has.

        Never has is zero rather than "since 1970", for the same reason
        span_since guards its stamp: an unset field is not a long silence, it
        is no information, and a figure of fifty years would be shown.
        """
        if self.moved_wall_ms <= 0:
            return 0
        return max(0, now_wall_ms - self.moved_wall_ms)

    def span_since(self, now_wall_ms: int, now_boot_ms: int, boot_id: str) -> int:
        """
        How long since this clock was last moved, measured honestly.

        The boot clock while the machine has not rebooted, because it counts
        a suspend and cannot be wound. The wall clock across a reboot, because
        the boot clock restarted and the difference is meaningless, clamped at
        zero so a backwards wall clock credits nothing rather than rewinding.

        A clock that was never stamped has no span. Zero is how the dataclass
        says "never stamped", which is safe here only because a real stamp is
        an epoch millisecond and cannot be zero, started() always sets one,
        and decode() refuses a file without the field. Without the guard a
        hand built clock would be handed every millisecond since 1970 as a
        span to credit.
        """
        if self.updated_wall_ms <= 0:
            return 0
        if boot_id and self.boot_id and boot_id != self.boot_id:
            return max(0, now_wall_ms - self.updated_wall_ms)
        return max(0, now_boot_ms - self.updated_boot_ms)

    def advanced(
        self,
        plan: FocusPlan,
        now_wall_ms: int,
        now_boot_ms: int,
        boot_id: str,
        total_claimed_ms: int,
        bank_ms: int = CLAIM_BANK_MS,
    ) -> "EffectiveClock":
        """
        This clock, moved through the span since it was last moved.

        Every path out of here either leaves the clock where it was or moves
        it forward. There is no input, no claim and no clock reading that
        makes effective_ms smaller, which is the invariant the phase index
        never going backwards rests on.
        """
        span = self.span_since(now_wall_ms, now_boot_ms, boot_id)
        credited = creditable(total_claimed_ms, self.credited_total_ms, span, bank_ms)
        effective, focus_wall = advance(self.effective_ms, plan, span, credited)
        return EffectiveClock(
            session_start_wall_ms=self.session_start_wall_ms,
            effective_ms=effective,
            credited_total_ms=self.credited_total_ms + credited,
            focus_wall_ms=self.focus_wall_ms + focus_wall,
            updated_wall_ms=now_wall_ms,
            updated_boot_ms=now_boot_ms,
            boot_id=boot_id or self.boot_id,
            # Moved when the clock moved, which during a break is every tick
            # and during a focus phase is only while you are there. Compared
            # against effective rather than against the credit, so a break
            # does not read as a stall and a credit spent past the end of the
            # plan does not read as progress.
            moved_wall_ms=(
                now_wall_ms if effective != self.effective_ms else self.moved_wall_ms
            ),
        )

    def stalled(self, plan: FocusPlan) -> bool:
        """
        Whether the clock is sitting still because a focus phase is waiting
        on you. False during a break and false once the plan is over, where
        standing still is not stalling, it is finishing.
        """
        snapshot = plan.snapshot_at(self.effective_ms)
        return snapshot is not None and snapshot.kind.is_focus


def started(session_start_wall_ms: int, now_wall_ms: int, now_boot_ms: int, boot_id: str) -> EffectiveClock:
    """A fresh clock for a session, at zero. Every session begins here."""
    return EffectiveClock(
        session_start_wall_ms=int(session_start_wall_ms),
        updated_wall_ms=int(now_wall_ms),
        updated_boot_ms=int(now_boot_ms),
        boot_id=boot_id,
        # Stamped now, though nothing has moved yet. A session one second old
        # has not been sat through, and starting the quiet count at zero
        # would have every session open by announcing that it is waiting for
        # you.
        moved_wall_ms=int(now_wall_ms),
    )


def encode(clock: EffectiveClock) -> dict:
    return {
        "version": VERSION,
        "session_start_wall_ms": int(clock.session_start_wall_ms),
        "effective_ms": max(0, int(clock.effective_ms)),
        "credited_total_ms": max(0, int(clock.credited_total_ms)),
        "focus_wall_ms": max(0, int(clock.focus_wall_ms)),
        "updated_wall_ms": int(clock.updated_wall_ms),
        "updated_boot_ms": int(clock.updated_boot_ms),
        "boot_id": str(clock.boot_id),
        "moved_wall_ms": int(clock.moved_wall_ms),
    }


def decode(raw: Any) -> EffectiveClock | None:
    """
    A clock from disk, or None.

    None for anything not understood in full, like every other decoder here,
    and the consequence of None is the safe one: no clock means E is zero,
    which means the session is at its beginning and a focus phase is held.
    A half read clock that defaulted its fields would be a focus phase
    skipped.
    """
    if not isinstance(raw, Mapping):
        return None
    if raw.get("version") != VERSION:
        return None
    try:
        return EffectiveClock(
            session_start_wall_ms=int(raw["session_start_wall_ms"]),
            effective_ms=max(0, int(raw["effective_ms"])),
            credited_total_ms=max(0, int(raw["credited_total_ms"])),
            focus_wall_ms=max(0, int(raw["focus_wall_ms"])),
            updated_wall_ms=int(raw["updated_wall_ms"]),
            updated_boot_ms=int(raw["updated_boot_ms"]),
            boot_id=str(raw.get("boot_id", "")),
            # Optional, unlike the fields above, and defaulted to the tick
            # stamp rather than refused. A clock written by the build before
            # this field existed is a running session, and refusing it would
            # restart that session's plan from zero. Reading it as "it moved
            # when it was last written" is wrong by at most one quiet spell
            # and only affects a line of text.
            moved_wall_ms=int(raw.get("moved_wall_ms", raw["updated_wall_ms"])),
        )
    except (KeyError, TypeError, ValueError):
        return None


def describe_clock(
    clock: EffectiveClock | None,
    plan: FocusPlan,
    now_wall_ms: int,
    stale_ms: int = CLAIM_STALE_MS,
    quiet_ms: int = QUIET_MS,
) -> str:
    """
    One line on what the clock is doing, in the five cases that differ.

    The distinction this exists for is the middle one. "You are not working"
    and "nothing is measuring whether you are working" look identical from a
    stopped countdown, they are the two things to check when a block will not
    end, and one of them is a bug report. Telling them apart needs both
    stamps: when the clock was last looked at, and when it last moved.
    """
    if clock is None:
        return "Nothing is keeping the effort clock, so this is wall time"
    age = now_wall_ms - clock.updated_wall_ms
    if clock.updated_wall_ms <= 0 or age > stale_ms or age < 0:
        return (
            "The effort clock stopped "
            f"{format_worked(max(0, age))} ago, so nothing is measuring"
        )
    snapshot = plan.snapshot_at(clock.effective_ms)
    if snapshot is None:
        return "The plan is finished"
    if not snapshot.kind.is_focus:
        return "Resting, on the ordinary clock"
    quiet = clock.quiet_for_ms(now_wall_ms)
    if quiet > quiet_ms:
        return f"Waiting on you · nothing counted for {format_worked(quiet)}"
    return "Counting while you work"
