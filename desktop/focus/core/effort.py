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
from typing import Any, Mapping

from .activity import (
    MAX_GAP_MS,
    REPORT_STALE_MS,
    focus_elapsed_ms,
    format_worked,
)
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
#: input was under fifteen seconds ago, so fifteen seconds with nothing
#: credited is three reporting intervals of silence and cannot be sampling
#: slack. Below it, saying "waiting on you" would blink on every pause for
#: thought. The same fifteen as IDLE_THRESHOLD_MS, deliberately: one pause,
#: one number, and the timer stops counting and starts saying so in step.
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


def counts(
    claim: Claim,
    session_start_wall_ms: int,
    now_wall_ms: int,
    stale_ms: int = CLAIM_STALE_MS,
) -> bool:
    """
    Whether a claim is about this session and recent enough to believe.

    Stale and mismatched claims are dropped rather than counted as zero. One
    dead reporter must not hold the figure down, and one live reporter must
    not raise it on behalf of a session that is over.
    """
    if claim.session_start_wall_ms != session_start_wall_ms:
        return False
    return claim.fresh(now_wall_ms, stale_ms)


def unspent(claimed_ms: int, spent_ms: int) -> int:
    """
    How much of one source's cumulative claim has not been paid out yet.

    Never negative. A reinstalled phone arrives claiming less than it has
    already been paid for, and the answer to that is to stall rather than to
    rewind.
    """
    return max(0, int(claimed_ms) - int(spent_ms))


def baseline(
    source: str,
    claim: Claim,
    spent: Mapping[str, int],
    paid_total_ms: int,
) -> int:
    """
    How much of this source's cumulative total has already been funded.

    Its own spent figure once it has one. Before that, whatever this session
    has already paid out in total, capped at what the source claims.

    That default is the only honest reading of a reporter arriving part way
    through. A phone that joins a session an hour in, or a laptop whose
    daemon restarted, hands over a total covering work that was very likely
    credited already, and nothing in the claim says which part. Assuming all
    of it was is the conservative answer: it costs nothing at the start of a
    session, where nothing has been paid out and the whole total is new, and
    it stops a restart mid session from buying the session over again.
    """
    if source in spent:
        return spent[source]
    return min(max(0, int(claim.worked_ms)), max(0, int(paid_total_ms)))


def outstanding(
    claims: Mapping[str, Claim],
    spent: Mapping[str, int],
    paid_total_ms: int,
    session_start_wall_ms: int,
    now_wall_ms: int,
    stale_ms: int = CLAIM_STALE_MS,
) -> int:
    """
    The largest unpaid backlog among the sources worth believing.

    Each source is netted against **its own** baseline, and the maximum is
    taken over those differences rather than over the totals themselves.
    That distinction is the whole of this function and it was got wrong once,
    in a way no test caught and a live session found in twenty minutes.

    The totals cannot be compared with each other. Two devices watching one
    person see overlapping minutes, so the sum would let a laptop and a phone
    on one desk earn a block twice as fast as either alone; that is why the
    maximum is right. But the totals are also *not* the same quantity: the
    phone saw five minutes of a session the laptop saw two of, and the union
    of those is neither five nor seven. A maximum over totals quietly assumes
    the larger total contains the smaller one, and the moment it does not,
    the smaller witness becomes dead weight for the rest of the session: its
    total sits below everything already paid out, so nothing it ever reports
    can be worth anything again.

    Read out of the real session that broke it: work five minutes on the
    phone, then sit down at the laptop, and the laptop's own reporter cannot
    move the clock until its own total passes the phone's. The block does not
    end. There is no amount of work at the laptop that ends it sooner than
    working the phone's whole total over again.

    Netting per source fixes it because an increment is the same quantity
    wherever it comes from. Two sources both watching you grow by the span,
    so the maximum of their increments is one span and nothing is doubled.
    One source watching you while the other sleeps grows alone, so its
    increment is the span and the work counts. The clamps that bound forgery
    are untouched: a credit is still capped by the span the daemon timed
    itself and by the bank.
    """
    best = 0
    for source, claim in claims.items():
        if not counts(claim, session_start_wall_ms, now_wall_ms, stale_ms):
            continue
        best = max(
            best,
            unspent(claim.worked_ms, baseline(source, claim, spent, paid_total_ms)),
        )
    return best


def spend(
    claims: Mapping[str, Claim],
    spent: Mapping[str, int],
    paid_total_ms: int,
    credited_ms: int,
    session_start_wall_ms: int,
    now_wall_ms: int,
    stale_ms: int = CLAIM_STALE_MS,
) -> dict[str, int]:
    """
    The baselines after paying out `credited_ms` against every live source.

    Advanced by the credit rather than up to the claim, which is what keeps a
    cumulative claim from being thrown away on an interval mismatch. The
    daemon ticks once a second and a reporter speaks every five or fifteen,
    so a baseline that jumped to the claim would spend one tick of each
    report and discard the rest; this spends it a tick at a time until it is
    gone.

    Capped at the claim, so a source that has stopped growing stops paying,
    and so a source that funded nothing this tick is not left owing. That cap
    is what lets the quiet witness come back: its baseline cannot run past
    its own total while somebody else is paying, so the moment it sees you
    work again, the growth is worth something.

    And never lowered, which the cap alone does not give. A reporter claiming
    less than it did before would otherwise have its baseline pulled down to
    the smaller total and could earn that work a second time, by restarting
    or by oscillating on purpose. An existing test caught that, which is the
    only reason this line is here. Holding the baseline is the same answer
    the clock gives a claim that goes backwards: stall, do not rewind.

    Every live source pays, not only the one whose backlog decided the
    credit. They are watching the same person, so leaving the others
    untouched would let two reporters take turns funding the same second.
    """
    credit = max(0, int(credited_ms))
    after = dict(spent)
    for source, claim in claims.items():
        if not counts(claim, session_start_wall_ms, now_wall_ms, stale_ms):
            continue
        total = max(0, int(claim.worked_ms))
        was = baseline(source, claim, spent, paid_total_ms)
        after[source] = max(was, min(total, was + credit))
    return after


def creditable(
    unspent_ms: int,
    span_ms: int,
    bank_ms: int = CLAIM_BANK_MS,
) -> int:
    """
    How many milliseconds of a backlog may be spent on this span.

    Three clamps, and each one is load bearing:

    the span     a claim of an hour arriving inside a one second tick buys
                 one second. This is the floor the whole design rests on.
    the backlog  you cannot spend what has already been spent, which is what
                 makes a cumulative claim safe to replay. Netting the claim
                 against a baseline happens before this, in unspent(),
                 because which baseline is the right one depends on how many
                 witnesses there are: see outstanding().
    the bank     and you cannot spend an unbounded backlog all at once, so a
                 reporter that was quiet for an hour, or lied about one, moves
                 the clock by at most the bank before it has to speak again.
    """
    span = max(0, int(span_ms))
    return min(span, max(0, int(unspent_ms)), max(0, int(bank_ms)))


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

    #: Everything that has been paid out of a claim, ever, for this session.
    #:
    #: On a device with one witness this is that witness's baseline: its
    #: cumulative total minus this is exactly what it has left to spend. On a
    #: device with several, the baselines are per source and live beside the
    #: claims, and this is the sum of what they bought. It is never the
    #: baseline of a particular source there, and reading it as one is the
    #: bug outstanding() describes.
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
        unspent_ms: int,
        bank_ms: int = CLAIM_BANK_MS,
    ) -> "EffectiveClock":
        """
        This clock, moved through the span since it was last moved.

        unspent_ms is a backlog, already netted against whatever baseline the
        caller keeps: credited_total_ms where there is one witness, a
        per-source baseline where there are several. The netting is the
        caller's because the right baseline depends on how many witnesses
        there are, and getting that wrong is the bug outstanding() describes.

        Every path out of here either leaves the clock where it was or moves
        it forward. There is no input, no claim and no clock reading that
        makes effective_ms smaller, which is the invariant the phase index
        never going backwards rests on.
        """
        span = self.span_since(now_wall_ms, now_boot_ms, boot_id)
        credited = creditable(unspent_ms, span, bank_ms)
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


def effort_to_draw(
    clock: EffectiveClock | None,
    plan: FocusPlan,
    now_wall_ms: int,
    now_boot_ms: int,
    boot_id: str,
    worked_ms: int,
    max_gap_ms: int = MAX_GAP_MS,
) -> int:
    """
    The effort to draw at this instant: what is banked, plus the part of
    this machine's own measurement the daemon has not paid for yet.

    For drawing, and for nothing else. Every decision that holds an app
    reads the banked figure, because this one is ahead of what the daemon
    has agreed to, and a block released on a prediction is the one failure
    this project cannot have.

    Why it exists, and why it is this arithmetic rather than the phone's.
    The timer claims a cumulative worked total every five seconds, and the
    daemon pays a backlog out at no more than the span it timed itself, once
    a second: see creditable, where that clamp is the floor the whole design
    rests on. Five seconds of work arriving every five seconds is therefore
    paid off at one second per second, so the debt never shrinks while you
    are working. Measured on a live session it stood at 5.8 seconds. The dot
    beside the countdown is this machine's own measurement and has no such
    debt, so the two sat seconds apart on screen all session.

    banked + (worked - credited_total) is that debt added back, and it is
    the same number the dot draws. It cannot be corrected downwards, which
    is the rule a drawn figure lives by: the two terms move in opposite
    directions by the same amount as the daemon pays, so the sum stands
    still, and it stops the instant the ledger stops crediting, because it
    is the ledger's own figure.

    credited_total_ms rather than effective_ms as the baseline, because
    effective also moves through breaks on the ordinary clock while
    credited_total counts only work paid for. With a second witness
    reporting, credited_total includes what it funded, so the difference
    shrinks or reaches zero and the prediction quietly stops. Understating
    is the safe direction and is the one this takes.

    The phone does the same job with different arithmetic, in effortToDraw:
    its ledger funds its own clock with no claim in between, so what it has
    to run forward is the span since its last sample, read against its idle
    figure. Same rule, same clamp, different debt.
    """
    if clock is None:
        return 0
    banked = clock.effective_ms
    # Over means over. There is no phase left to fill, and the only honest
    # reading of a finished plan is the figure that finished it.
    snapshot = plan.snapshot_at(banked)
    if snapshot is None:
        return banked
    span = clock.span_since(now_wall_ms, now_boot_ms, boot_id)
    # A clock nobody has stamped lately is a daemon that stopped, a machine
    # that suspended, or a session nothing is watching. A frozen countdown
    # is the honest answer there and the one that shows something is wrong,
    # so nothing is added however much this machine has measured.
    if span <= 0 or span > max_gap_ms:
        return banked
    if not snapshot.kind.is_focus:
        # A break runs on the ordinary clock, so every millisecond of the
        # span counts and no measurement of your hands is involved.
        earned = span
    else:
        earned = max(0, int(worked_ms) - clock.credited_total_ms)
    # The clamp is the whole safety argument, and it stops one millisecond
    # short of the boundary rather than on it. Landing exactly on a boundary
    # is landing in the next phase with nothing elapsed in it, so a
    # prediction that reached it would flip the window to a break while the
    # banked figure, which is what holds the apps, still said focus.
    return banked + min(earned, max(0, snapshot.remaining_ms - 1))
