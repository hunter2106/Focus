"""
Holding blocked apps in a cgroup you cannot reach.

Freezing an app in its own scope is not enough on this machine. systemd
delegates everything from user@<uid>.service downwards to the logged in user,
so the user owns cgroup.freeze on their own app scopes and can thaw a blocked
app by hand, without sudo, in one write. Read out of /sys rather than assumed:
cgroup.procs is root owned at /, /user.slice and /user-<uid>.slice, and owned
by the user from user@<uid>.service down.

So a held app is moved instead. The holder lives outside the delegated subtree,
root owned and never chowned, and two separate kernel rules then stand between
the user and their Discord:

  * cgroup.freeze in the holder is root owned, so it cannot be thawed by hand.
  * Migrating a process out needs write access to the destination's
    cgroup.procs and to the cgroup.procs of the common ancestor of source and
    destination. For the holder and anything of the user's, that ancestor is
    the root cgroup, which is root owned. Writing a pid into a root owned
    cgroup.procs was measured here and fails with EACCES.

Everything in this file is pure. It decides which processes may be moved; the
moving itself is in cgroups.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .freezer import NEVER_FREEZE, _norm, is_protected, is_refused, name_matches

# The holder's home. A top level cgroup rather than something under the
# daemon's own service, and that is deliberate: a cgroup inside
# focus-daemon.service would be torn down with the daemon, and systemd would
# kill whatever was still inside it. Stopping the daemon must never kill the
# apps it was holding.
HOLDER_ROOT = "/focus.slice"
DEFAULT_HOLDER = HOLDER_ROOT + "/held"

# A holder under the user's own app.slice, used only to prove the mechanism
# without root. It gives none of the guarantees above, which is exactly why it
# is recognisable by name: a sandbox must never be mistaken for the real thing.
SANDBOX_HOLDER = re.compile(
    r"^/user\.slice/user-\d+\.slice/user@\d+\.service/app\.slice/focus-held[\w.-]*$"
)

SYSTEM_HOLDER = re.compile(r"^" + re.escape(HOLDER_ROOT) + r"/[\w.-]+$")


def is_system_holder(path: str) -> bool:
    """True for the real holder: one level under HOLDER_ROOT, root owned."""
    return bool(SYSTEM_HOLDER.search(_norm(path)))


def is_sandbox_holder(path: str) -> bool:
    """True for a test holder, which proves the mechanism and guarantees nothing."""
    return bool(SANDBOX_HOLDER.search(_norm(path)))


def is_valid_holder(path: str) -> bool:
    """
    Whether a path may be used as a holder at all.

    Deliberately narrow. The holder is the one cgroup this project freezes
    directly, so it does not go through the app.slice location constraint that
    guards everything else, and that exemption has to be impossible to widen
    by accident.
    """
    normalised = _norm(path)
    if is_refused(normalised):
        return False
    return is_system_holder(normalised) or is_sandbox_holder(normalised)


def holder_refusal(path: str, protected_paths: tuple[str, ...] = ()) -> str | None:
    """Why a path may not be a holder, or None if it may."""
    normalised = _norm(path)
    if is_refused(normalised):
        return "it holds the desktop session, or everything under it"
    if is_protected(normalised, protected_paths):
        return "it contains, or is contained by, whatever is doing the holding"
    if not is_valid_holder(normalised):
        return (
            f"a holder must be one level under {HOLDER_ROOT}, "
            "or a sandbox named focus-held under the user's app.slice"
        )
    return None


@dataclass(frozen=True)
class Process:
    """One process, by both of the names it can be known by."""

    pid: int
    comm: str
    exe: str = ""

    @property
    def identities(self) -> tuple[str, ...]:
        return tuple(name for name in (self.comm, self.exe) if name)


@dataclass(frozen=True)
class HoldDecision:
    move: tuple[int, ...]
    keep: tuple[tuple[int, str], ...]

    @property
    def kept_reasons(self) -> dict[int, str]:
        return dict(self.keep)


def decide_hold(
    processes: tuple[Process, ...],
    never_freeze=NEVER_FREEZE,
    own_pid: int | None = None,
) -> HoldDecision:
    """
    Which processes may be moved into the holder, one at a time.

    This repeats the protection check at the granularity migration actually
    works at. freeze_targets() refuses a whole scope that holds anything
    protected, which is the right answer for freezing in place, but moving
    happens pid by pid, so the question has to be asked pid by pid too. A
    scope that passed as a whole can still contain one process that must not
    be touched, and moving it is not undone by leaving the others behind.
    """
    move: list[int] = []
    keep: list[tuple[int, str]] = []
    for process in processes:
        reason = _hold_refusal(process, never_freeze, own_pid)
        if reason is None:
            move.append(process.pid)
        else:
            keep.append((process.pid, reason))
    return HoldDecision(move=tuple(move), keep=tuple(keep))


def _hold_refusal(process: Process, never_freeze, own_pid: int | None) -> str | None:
    if process.pid <= 1:
        return "it is init, or not a real pid"
    if own_pid is not None and process.pid == own_pid:
        return "it is the process doing the holding"
    for name in process.identities:
        for protected in never_freeze:
            if name_matches(name, protected):
                return f"it is {name}, which has to keep running"
    return None
