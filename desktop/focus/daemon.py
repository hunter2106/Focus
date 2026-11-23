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
from .core.holding import DEFAULT_HOLDER
from .core.supervisor import POLL_MS, Tick, tick
from .store import SessionStore


def now_wall_ms() -> int:
    return int(time.time() * 1000)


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
    ):
        self.store = store
        self.enforcer = enforcer
        self.wall = wall
        self.boot = boot
        self.sleep = sleep
        self.log = log or (lambda message: print(message, flush=True))
        self.poll_ms = poll_ms
        self.stopping = False
        self._last_reason: str | None = None

    def request_stop(self, *_: object) -> None:
        self.stopping = True

    def run_once(self) -> Tick:
        """One iteration: decide, act, report anything worth reporting."""
        state = self.store.load()
        decision = tick(
            session=state.session if state else None,
            now_wall_ms=self.wall(),
            now_boot_ms=self.boot(),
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
            released = self.enforcer.release()
            self.log(f"stopping, released {released} processes")
        return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="focus-daemon", description="Enforce a focus session")
    parser.add_argument("--holder", default=DEFAULT_HOLDER)
    parser.add_argument("--session", default=str(SessionStore().path))
    parser.add_argument("--poll-ms", type=int, default=POLL_MS)
    parser.add_argument("--once", action="store_true", help="run one iteration and exit")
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

    loop = Loop(
        store=SessionStore(args.session),
        enforcer=CgroupEnforcer(args.holder),
        poll_ms=args.poll_ms,
    )
    for received in (signal.SIGTERM, signal.SIGINT):
        signal.signal(received, loop.request_stop)

    if args.once:
        loop.run_once()
        return 0
    return loop.run()


if __name__ == "__main__":
    sys.exit(main())
