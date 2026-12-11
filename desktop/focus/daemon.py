"""
The daemon: read the clock, ask what should be true, make it so, sleep.

It keeps no state between iterations. There is no cached phase to go stale and
no "am I holding" flag that can disagree with the kernel, so a daemon that
crashes mid session and comes back computes the same answer as one that never
stopped. The session on disk is the only state, and it is one immutable fact.

Releasing is wired into every exit path, and that is the most important thing
in this file. A frozen app cannot be rescued conveniently: SIGKILL kills it but
it stays a zombie until a parent that is frozen beside it reaps it, so the
escape is always the thaw. If this process goes away with apps held and nothing
thaws them, they stay held until a reboot destroys the cgroups.
"""

from __future__ import annotations

import signal
import sys
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from . import cgroups
from .claims import ClaimBox
from .core.holding import DEFAULT_HOLDER
from .core.effort import (
    CLAIM_BANK_MS,
    CLAIM_STALE_MS,
    EffectiveClock,
    counts,
    outstanding,
    spend,
    started,
)
from .core.supervisor import POLL_MS, Tick, tick
from .store import EffectiveStore, SessionStore, TokenStore, UnlockStore


def now_wall_ms() -> int:
    return int(time.time() * 1000)


#: Where the kernel says which boot this is. A new value means the machine
#: restarted, which is a different thing from a long suspend and has to be
#: told apart from one: the boot clock restarts across the first and keeps
#: counting across the second.
BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"

#: How often the effort clock reaches the disk while it is moving.
#:
#: The clock moves every tick and is kept in memory; this bounds how much a
#: kill loses and how stale the figure every other process reads can be.
#:
#: One second, because this is the rate the floating timer counts down at.
#: Nothing outside the daemon can see the clock move except by reading this
#: file, so at five seconds the countdown sat still for five seconds and then
#: jumped five, which is not a timer. A number that matters to nobody between
#: one second and the next turned out to matter to the one thing the whole
#: app is looked at for.
#:
#: The write is a temporary file, an fsync and a rename, so it is not free.
#: What keeps the cost where it was is CLOCK_HEARTBEAT_MS below: a session
#: spent away from the desk earns nothing, so the clock does not move, so
#: there is nothing to write.
CLOCK_FLUSH_MS = 1_000

#: How often it reaches the disk when it is not moving.
#:
#: A stalled clock still has to be written now and then, because the phone's
#: blocker reads the stamp to tell "the clock says focus" from "nothing has
#: written a clock for a minute, so refresh before blocking anything". Stop
#: writing a stalled clock altogether and that stamp ages, which is the one
#: thing the phone treats as a fault.
CLOCK_HEARTBEAT_MS = 5_000

#: How often to repeat "nothing is reporting" while it goes on being true.
#:
#: The condition can last an afternoon. Said once it reads as a moment that
#: passed; said every tick it is the noise that made the journal useless. Five
#: minutes leaves a handful of lines whose timestamps show how long it lasted.
QUIET_REPEAT_MS = 5 * 60_000


def boot_id() -> str:
    """
    This boot's identifier, or an empty string if it cannot be read.

    Empty is handled rather than fatal. A clock that cannot tell whether the
    machine rebooted falls back to the boot clock, which after a reboot is
    smaller than it was and therefore measures no span, so the failure costs
    a stalled clock rather than a wrong one.
    """
    try:
        with open(BOOT_ID_PATH, "r") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def now_boot_ms() -> int:
    """
    Milliseconds since boot, counting time spent suspended.

    CLOCK_BOOTTIME rather than CLOCK_MONOTONIC, because a laptop shut and
    reopened an hour later has genuinely spent that hour in the session, and
    this is the same clock the phone reads as elapsedRealtime().
    """
    return int(time.clock_gettime(time.CLOCK_BOOTTIME) * 1000)


class Enforcer(Protocol):
    """What the loop needs of the world, so the loop can be tested without it."""

    def hold(self, blocked: tuple[str, ...]) -> cgroups.HoldReport: ...

    def release(self) -> int: ...

    def thaw_strays(self) -> tuple[str, ...]: ...


@dataclass
class CgroupEnforcer:
    holder: str = DEFAULT_HOLDER

    def hold(self, blocked: tuple[str, ...]) -> cgroups.HoldReport:
        return cgroups.hold(blocked, holder=self.holder)

    def release(self) -> int:
        return cgroups.release(self.holder)

    def thaw_strays(self) -> tuple[str, ...]:
        """
        Thaw anything frozen that is not the holder.

        Startup housekeeping for whatever an earlier build or an earlier crash
        left behind. The holder itself is left alone on purpose: if a focus
        phase is running, this tick is about to hold apps anyway, and thawing
        first would open a window for no reason.
        """
        strays = tuple(
            path for path in cgroups.frozen_under("/")
            if path.rstrip("/") != self.holder.rstrip("/")
        )
        for path in strays:
            cgroups.set_frozen(path, False)
        return strays


class Loop:
    """
    The daemon's body, with the clock, the sleep and the world injected.

    Everything that makes a daemon hard to test is a parameter here, so the
    tests walk a whole session in milliseconds and assert which phases held.
    """

    def __init__(
        self,
        store: SessionStore,
        enforcer: Enforcer,
        wall: Callable[[], int] = now_wall_ms,
        boot: Callable[[], int] = now_boot_ms,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] | None = None,
        poll_ms: int = POLL_MS,
        clocks: EffectiveStore | None = None,
        boot_id_of: Callable[[], str] = boot_id,
        claims: ClaimBox | None = None,
    ):
        self.store = store
        self.enforcer = enforcer
        self.wall = wall
        self.boot = boot
        self.sleep = sleep
        self.log = log or (lambda message: print(message, flush=True))
        self.poll_ms = poll_ms
        self.clocks = clocks if clocks is not None else EffectiveStore()
        self.boot_id_of = boot_id_of
        # None means no reporter can reach this daemon, which is a different
        # thing from a reporter that has nothing to say. See keep_the_clock.
        self.claims = claims
        self.stopping = False
        self._last_reason: str | None = None
        self._clock_problem: str | None = None
        #: The clock as it stands, which is the authority between flushes.
        #:
        #: Not for arithmetic: each clock carries the stamps the span is
        #: measured from, so reading a copy four seconds old and crediting
        #: four seconds reaches the same place as four one second ticks.
        #: That was tried as a negative control and stayed green, which is
        #: the cumulative scheme being idempotent rather than a test being
        #: weak.
        #:
        #: It is for the write failing. A full disk or a read only root
        #: leaves the file where it was for ever, and a daemon that read it
        #: back would start every tick from the same figure and never get
        #: past one span: the session would freeze, holding your apps, with
        #: nothing able to release them. In memory it goes on exactly as
        #: before and only the copy other processes read is stale.
        self._clock: EffectiveClock | None = None

        #: How much of each reporter's cumulative claim has been paid out,
        #: keyed by source. In memory only, and that is the safe direction: a
        #: restart forgets the baselines, the first claim from each source
        #: then buys nothing, and the session loses one reporting interval
        #: rather than being handed its whole total over again.
        #:
        #: Not one figure for all of them. The clock's credited_total_ms used
        #: to serve as the baseline for every source at once, which is sound
        #: with one reporter and silently wrong with two: see
        #: core/effort.outstanding.
        self._spent: dict[str, int] = {}

        #: When the silence was last mentioned, on the boot clock, or zero
        #: while at least one reporter is talking.
        #:
        #: A focus phase advances on nothing but a claim, so a session with
        #: no live reporter cannot end, whatever the person does. That is the
        #: deadlock an afternoon was lost to, and the daemon could see it the
        #: whole time and said nothing. One line when it starts and one when
        #: it clears is the whole alarm.
        self._quiet_said_boot_ms = 0
        self._flushed_boot_ms = 0
        self._flushed_phase: tuple[str, int] | None = None
        #: The moving parts of the clock as last written, so a clock that has
        #: not moved is not written at one hertz for nothing.
        self._flushed_figures: tuple[int, int, int] | None = None

    def request_stop(self, *_: object) -> None:
        self.stopping = True

    @property
    def clock(self) -> EffectiveClock | None:
        """
        The clock as this daemon has it, whether or not it has been written.

        The file is up to CLOCK_FLUSH_MS behind on purpose, so anything that
        wants to know what the daemon is enforcing asks the daemon. Readers
        in other processes have no choice but the file, and being a second
        behind costs them nothing: they draw a countdown, they do not decide
        anything.
        """
        return self._clock

    def keep_the_clock(self, state) -> EffectiveClock | None:
        """
        Move the effort clock on by the span since it last moved, and write
        it down. Returns it, or None when no session is running.

        What the clock believes depends on whether anything can speak to it
        at all, and the two cases are deliberately not the same:

        With a claim box, the clock advances by what the reporters claim,
        clamped to the span this daemon timed itself. Nobody claiming means
        nobody is at the desk, so a focus phase stands still. That is the
        whole feature.

        With no claim box, the clock advances by the whole span, which is
        exactly the wall clock behaviour that came before. This is the
        --no-api daemon and the daemon whose port was taken: there is no
        channel a claim could arrive on, so treating silence as absence would
        hold your apps until a password, with no action available that could
        ever release them. Enforcement with no network is a supported way to
        run this, and it has to mean something.
        """
        if state is None:
            # Not cleared here. The clock is keyed by its session, so a
            # leftover file is already worthless, and clearing on every idle
            # tick would be a write per second for nothing.
            self._clock = None
            # The baselines do not survive the session, because a baseline
            # belongs to one source *and* one session. A figure left over
            # from the last session would sit above everything the next one
            # claims and quietly refuse to credit any of it.
            self._spent = {}
            return None

        now_wall = self.wall()
        now_boot = self.boot()
        this_boot = self.boot_id_of()
        start = state.session.start.wall_ms
        plan = state.session.settings.build_plan()

        # In memory first, and the file only when there is nothing in memory
        # for this session: a daemon just started, or a session just
        # replaced. See _clock.
        clock = self._clock if (
            self._clock is not None and self._clock.belongs_to(start)
        ) else self.clocks.for_session(start)
        if clock is None:
            clock = started(start, now_wall, now_boot, this_boot)
            self.log(f"effort clock started for the session begun at {start}")
            self._clock = clock
            # A new session, so the baselines start over here too. Reaching
            # this with one left over from the previous session would hold
            # the new one's credit down to nothing.
            self._spent = {}
            self._flush_clock(clock, plan, now_boot, force=True)
            return clock

        span = clock.span_since(now_wall, now_boot, this_boot)
        if self.claims is None:
            # Attendance, because nothing can report effort here. The whole
            # span is outstanding, and the bank is widened to the span so a
            # daemon that was stopped for an hour credits the hour rather
            # than thirty seconds of it: the clamp that bank exists to apply
            # is about unwitnessed claims, and in this mode there are none.
            backlog = span
            bank = max(span, CLAIM_BANK_MS)
            claims = {}
        else:
            claims = self.claims.by_source()
            backlog = outstanding(
                claims, self._spent, clock.credited_total_ms, start, now_wall
            )
            bank = CLAIM_BANK_MS
        moved = clock.advanced(
            plan,
            now_wall,
            now_boot,
            this_boot,
            unspent_ms=backlog,
            bank_ms=bank,
        )
        self._notice_the_silence(moved, plan, claims, start, now_wall, now_boot)
        # Spent against every live source, by what was actually credited.
        # Only the largest backlog decided the credit, but all of them are
        # watching the same person, so all of them pay for it: leaving the
        # smaller ones untouched would let two reporters take turns funding
        # the same second twice.
        if claims:
            self._spent = spend(
                claims,
                self._spent,
                clock.credited_total_ms,
                moved.credited_total_ms - clock.credited_total_ms,
                start,
                now_wall,
            )
        self._clock = moved
        self._flush_clock(moved, plan, now_boot)
        return moved

    def _notice_the_silence(
        self, clock, plan, claims, start: int, now_wall_ms: int, now_boot_ms: int
    ) -> None:
        """
        Say out loud when a focus phase is being held with nobody reporting.

        Not an inference about what is wrong, because the daemon cannot tell
        a closed timer from a crashed one from somebody who walked away with
        the lid open. What it can tell exactly is that no claim from anybody
        is fresh, and during a focus phase that means the clock cannot move
        and the apps stay frozen until something reports or a password is
        typed.

        Two conditions, not one, and the second was missing until the first
        live session found it one second in: no claim is fresh, *and* the
        clock has actually stood still that long. Nothing having reported
        yet is not the same fact as everybody having gone quiet, and at the
        start of a session it is the ordinary one, because the timer claims
        every five seconds and the first of those has not arrived. The
        freshness test cannot tell the two apart; the clock can, since
        started() stamps it as moved at the session's beginning for exactly
        this reason.

        The wait costs nothing in the case this exists for. A reporter that
        dies stops moving the clock at the same moment it stops claiming, so
        the two spans run together and the warning still lands as the claim
        goes stale rather than two minutes behind it.

        Edge triggered, like the enforcement reasons beside it: once when it
        starts, once more every QUIET_REPEAT_MS while it lasts so a line
        shows it is still going, and once when it ends. A line per tick is
        how the journal became unreadable before.

        In attendance mode there are no reporters by construction and the
        clock advances by the whole span anyway, so there is nothing here to
        notice.
        """
        if self.claims is None:
            return
        if not clock.stalled(plan):
            self._quiet_said_boot_ms = 0
            return
        live = any(
            counts(claim, start, now_wall_ms) for claim in claims.values()
        )
        if live:
            if self._quiet_said_boot_ms:
                self.log("something is reporting again; the clock can move")
            self._quiet_said_boot_ms = 0
            return
        quiet_ms = clock.quiet_for_ms(now_wall_ms)
        if quiet_ms < CLAIM_STALE_MS:
            return
        said = self._quiet_said_boot_ms
        if said and now_boot_ms - said < QUIET_REPEAT_MS:
            return
        # No floor on the figure. The gate above means the silence is at
        # least CLAIM_STALE_MS by the time this line is written, so a
        # max(1, ...) could never change the number and would only hide the
        # one thing worth reading here.
        minutes = quiet_ms // 60_000
        self.log(
            f"nothing has reported effort for {minutes} min: this focus "
            "phase cannot advance until something does, or sudo focusctl stop"
        )
        # Stamped with now rather than with when the silence began, because
        # this field is "when it was last said". One that remembered the
        # start would either repeat every tick or never repeat at all.
        self._quiet_said_boot_ms = max(1, now_boot_ms)

    def _flush_clock(self, clock, plan, now_boot_ms: int, force: bool = False) -> None:
        """
        Write the clock down, if it is time or if the phase just changed.

        A phase change is never throttled. It is the one edge something else
        acts on: the phone's blocker reads a stored number rather than
        deriving one, so a break that reached the disk five seconds late
        would be five seconds of a break spent blocked.

        A clock that has not moved since the last write is on the slower
        heartbeat. The two rates together are what make a one second
        countdown cost one write a second only while there is a second of
        work to write down.
        """
        snapshot = plan.snapshot_at(clock.effective_ms)
        phase = (
            (snapshot.kind.value, snapshot.human_index)
            if snapshot is not None
            else ("over", 0)
        )
        figures = (clock.effective_ms, clock.credited_total_ms, clock.focus_wall_ms)
        moved = figures != self._flushed_figures
        waited = abs(now_boot_ms - self._flushed_boot_ms)
        due = waited >= (CLOCK_FLUSH_MS if moved else CLOCK_HEARTBEAT_MS)
        if not (force or due or phase != self._flushed_phase):
            return
        self._write_clock(clock)
        self._flushed_boot_ms = now_boot_ms
        self._flushed_phase = phase
        self._flushed_figures = figures

    def _write_clock(self, clock: EffectiveClock) -> None:
        """
        Write it down, and carry on if that fails.

        Not fatal, for the same reason an unreadable session file is not:
        a daemon that exits because it could not write a file is a daemon
        that has stopped enforcing, and the apps it was holding are the
        thing that matters. A clock that cannot be written stays where it
        was, which makes the phase last longer rather than shorter.

        Said once rather than every second, because the cause is nearly
        always permanent and a wedged disk should not also fill the journal.
        """
        try:
            self.clocks.save(clock)
            self._clock_problem = None
        except OSError as problem:
            if self._clock_problem != str(problem):
                self.log(f"could not write the effort clock: {problem}")
                self._clock_problem = str(problem)

    def run_once(self) -> Tick:
        """One iteration: decide, act, report anything worth reporting."""
        state = self.store.load()
        clock = self.keep_the_clock(state)
        decision = tick(
            session=state.session if state else None,
            # No clock means no effort banked, which means the session is at
            # its beginning. Never wall elapsed: see tick's docstring.
            effective_ms=clock.effective_ms if clock else 0,
            poll_ms=self.poll_ms,
        )

        if decision.reason != self._last_reason:
            self.log(f"{decision.enforcement.value}: {decision.reason}")
            self._last_reason = decision.reason

        if decision.should_hold:
            blocked = state.allowlist.freeze if state else ()
            report = self.enforcer.hold(blocked)
            if report.moved:
                self.log(
                    f"held {len(report.moved)} processes: "
                    + ", ".join(report.moved_names)
                )
            for pid, reason in report.kept:
                self.log(f"left {pid} alone: {reason}")
            for path, reason in report.scopes_refused:
                self.log(f"refused {path}: {reason}")
            for pid, problem in report.failed:
                self.log(f"FAILED to hold {pid}: {problem}")
        else:
            released = self.enforcer.release()
            if released:
                self.log(f"released {released} processes")

        if decision.session_over:
            self.log("session finished, clearing it")
            self.store.clear()
            # The clock goes with the session it belonged to. Leaving it
            # would leave a file claiming a finished session is part way
            # through, which is exactly what the identity check is there to
            # survive, but there is no reason to rely on that here.
            try:
                self.clocks.clear()
            except OSError:
                pass
            if self.claims is not None:
                self.claims.clear()
            self._spent = {}
            self._clock = None
            self._flushed_phase = None
            self._flushed_figures = None
            self._last_reason = None

        return decision

    def run(self) -> int:
        """
        Loop until asked to stop, then release whatever is held.

        The finally is the safety net rather than tidiness. systemd also runs
        a release in ExecStopPost, so even a SIGKILL that skips this leaves
        nothing held.
        """
        strays = self.enforcer.thaw_strays()
        if strays:
            self.log(f"thawed {len(strays)} cgroups left frozen by an earlier run")
        try:
            while not self.stopping:
                decision = self.run_once()
                if self.stopping:
                    break
                self.sleep(decision.sleep_ms / 1000)
        finally:
            # Before releasing, because the release is the slow part and this
            # is the last chance to keep the seconds since the last flush. A
            # clock that lost them would restart the phase a little behind,
            # which is the safe direction but is still a few seconds of work
            # the user did and does not get.
            if self._clock is not None:
                self._write_clock(self._clock)
            released = self.enforcer.release()
            self.log(f"stopping, released {released} processes")
        return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    from .mdns import Advertiser
    from .server import DEFAULT_HOST, DEFAULT_PORT, SessionServer

    parser = argparse.ArgumentParser(prog="focus-daemon", description="Enforce a focus session")
    parser.add_argument("--holder", default=DEFAULT_HOLDER)
    parser.add_argument("--session", default=str(SessionStore().path))
    parser.add_argument("--token", default=str(TokenStore().path))
    parser.add_argument("--unlock", default=str(UnlockStore().path),
                        help="where the unlocked browser window is recorded")
    parser.add_argument("--poll-ms", type=int, default=POLL_MS)
    parser.add_argument("--once", action="store_true", help="run one iteration and exit")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help="port for the session API, or 0 to pick a free one")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help="address to serve the API on; :: serves both families")
    parser.add_argument("--no-api", action="store_true",
                        help="enforce only, with no network API and no mDNS")
    args = parser.parse_args(argv)

    if not cgroups.running_as_root():
        print(
            "focus-daemon has to run as root. The holder lives outside the subtree\n"
            "systemd delegates to you, which is what stops a held app being thawed\n"
            "by hand.",
            file=sys.stderr,
        )
        return 1

    try:
        cgroups.check_available()
    except cgroups.CgroupsUnavailable as error:
        print(str(error), file=sys.stderr)
        return 1

    session_store = SessionStore(args.session)
    loop = Loop(
        store=session_store,
        enforcer=CgroupEnforcer(args.holder),
        poll_ms=args.poll_ms,
        # A box only when there is an API to fill it. --no-api is enforcement
        # with nothing able to speak to it, and in that mode the clock runs
        # on attendance: see Loop.keep_the_clock.
        claims=None if args.no_api else ClaimBox(),
    )
    for received in (signal.SIGTERM, signal.SIGINT):
        signal.signal(received, loop.request_stop)

    if args.once:
        loop.run_once()
        return 0

    # The API and the advertisement are started around the loop rather than
    # inside it, so a failure to bind a port is loud and immediate instead of
    # being discovered on the first request. Enforcement is the job, though,
    # so neither of them failing stops the daemon: a session still holds apps
    # on this machine with no network at all.
    server: SessionServer | None = None
    advertiser: Advertiser | None = None
    if not args.no_api:
        token_store = TokenStore(args.token)
        try:
            token_store.ensure()
            server = SessionServer(
                session_store=session_store,
                token_store=token_store,
                host=args.host,
                port=args.port,
                log=loop.log,
                # The same store the loop writes, so the API answers with
                # the clock this daemon is keeping rather than opening a
                # second one at the default path.
                clocks=loop.clocks,
                # And the same box the loop reads, which is the whole of how
                # a claim gets from a socket to the clock.
                claims=loop.claims,
                # Read on every answer and cleared by /lock. The daemon
                # never writes it: a grant is written by a root command a
                # person authenticated, and this process being root is
                # exactly why it must not be the one that decides.
                unlocks=UnlockStore(args.unlock),
            )
            port = server.start()
            advertiser = Advertiser(port=port, log=loop.log)
            advertiser.start()
        except OSError as error:
            loop.log(f"api: not serving ({error}). Enforcement carries on regardless.")
            server = None
            # And the clock goes back to attendance, because the channel a
            # claim would have arrived on does not exist. Without this, a
            # port already in use would mean a focus phase that nothing
            # could ever end: no reporter could be heard, so nothing would
            # be credited, so your apps would stay held until a password.
            loop.claims = None
            loop.log("effort: no reporter can reach this daemon, so the clock "
                     "will run on time rather than on work")

    try:
        return loop.run()
    finally:
        if advertiser is not None:
            advertiser.stop()
        if server is not None:
            server.stop()


if __name__ == "__main__":
    sys.exit(main())
