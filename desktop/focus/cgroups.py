"""
Reading and writing the cgroup v2 freezer.

This is the only file on the PC side that touches /sys and /proc. The decision
about what may be frozen lives in core/freezer.py and is pure; this gathers the
facts that decision needs and then carries it out.

Freezing is not killing. A frozen app keeps its memory, its sockets and its
window: a chat sits mid conversation and resumes exactly there when the break
starts. That is why this is the PC equivalent of the phone's block screen
rather than something harsher, and it is also why an Electron app is the easy
case, since a whole process tree lives in one scope.
"""

from __future__ import annotations

import os
import pathlib

from .core.freezer import Scope, freeze_targets, refusal_reason

CGROUP_ROOT = pathlib.Path("/sys/fs/cgroup")
FREEZE_FILE = "cgroup.freeze"
KILL_FILE = "cgroup.kill"
PROCS_FILE = "cgroup.procs"


class CgroupsUnavailable(RuntimeError):
    pass


class RefusedFreeze(RuntimeError):
    """Raised when a caller asks to freeze something that must keep running."""


def check_available() -> None:
    """Fail early and clearly rather than at the first write."""
    if not CGROUP_ROOT.is_dir():
        raise CgroupsUnavailable(f"{CGROUP_ROOT} is not a directory")
    if not (CGROUP_ROOT / "cgroup.controllers").is_file():
        raise CgroupsUnavailable(
            f"{CGROUP_ROOT} is not a cgroup v2 mount, so there is no freezer to use"
        )


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def cgroup_of(pid: int | str) -> str:
    """
    The cgroup v2 path of a process, as it appears under CGROUP_ROOT.

    /proc/PID/cgroup holds lines of hierarchy:controllers:path, and the v2
    entry is the one with an empty controller field. Names are escaped there
    the same way they are on disk, so the string is used as read rather than
    unescaped and re-escaped.
    """
    for line in _read(pathlib.Path(f"/proc/{pid}/cgroup")).splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[0] == "0" and parts[1] == "":
            return parts[2]
    return ""


def self_cgroup() -> str:
    return cgroup_of("self")


def _abs(rel: str) -> pathlib.Path:
    return CGROUP_ROOT / rel.strip("/")


def _pids_in(rel: str) -> tuple[str, ...]:
    """Every pid in a cgroup and everything below it."""
    base = _abs(rel)
    if not base.is_dir():
        return ()
    pids: list[str] = []
    for procs in [base / PROCS_FILE, *base.rglob(PROCS_FILE)]:
        pids.extend(_read(procs).split())
    return tuple(dict.fromkeys(pids))


def _exe_of(pid: str) -> str:
    """
    The basename of a process's executable, or "" if it cannot be read.

    Read as well as comm because comm is writable by the process itself
    through prctl, so a check that trusts only comm trusts the thing it is
    checking. The exe link is maintained by the kernel. Reading it for another
    user's process needs privilege and simply fails, which is why this never
    raises: a missing answer must not stop the protection that does come back.
    """
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return ""


def scope_now(rel: str) -> Scope:
    """The cgroup's contents as they are at this instant, by both names."""
    pids = _pids_in(rel)
    comms = [_read(pathlib.Path(f"/proc/{pid}/comm")) for pid in pids]
    exes = [_exe_of(pid) for pid in pids]
    return Scope(
        path=rel,
        processes=tuple(dict.fromkeys(name for name in comms if name)),
        executables=tuple(dict.fromkeys(name for name in exes if name)),
    )


def processes_in(rel: str) -> tuple[str, ...]:
    """
    Every process name in a cgroup and everything below it.

    Recursive on purpose. cgroup.procs lists only the processes attached
    directly, so a slice holding the compositor in a child reads as empty,
    and freezing a cgroup freezes its whole subtree regardless.
    """
    base = _abs(rel)
    if not base.is_dir():
        return ()
    names: list[str] = []
    for procs in [base / PROCS_FILE, *base.rglob(PROCS_FILE)]:
        for pid in _read(procs).split():
            comm = _read(pathlib.Path(f"/proc/{pid}/comm"))
            if comm:
                names.append(comm)
    return tuple(dict.fromkeys(names))


def candidate_scopes(blocked: tuple[str, ...]) -> tuple[Scope, ...]:
    """
    The cgroups worth asking about: the ones holding a process whose name is on
    the blocklist.

    Starting from the running processes rather than by walking the whole
    hierarchy keeps the recursive process read down to a handful of paths, and
    means an app that is not running produces no candidate at all.
    """
    from .core.freezer import name_matches

    seen: dict[str, None] = {}
    for entry in pathlib.Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        comm = _read(entry / "comm")
        if not comm:
            continue
        if not any(name_matches(comm, name) for name in blocked):
            continue
        rel = cgroup_of(entry.name)
        if rel:
            seen.setdefault(rel, None)
    return tuple(scope_now(rel) for rel in seen)


def plan_freeze(blocked: tuple[str, ...]) -> tuple[str, ...]:
    """What would be frozen right now, without freezing anything."""
    return freeze_targets(
        candidate_scopes(blocked),
        blocked,
        protected_paths=(self_cgroup(),),
    )


def is_frozen(rel: str) -> bool:
    return _read(_abs(rel) / FREEZE_FILE) == "1"


def set_frozen(rel: str, frozen: bool, protected_paths: tuple[str, ...] | None = None) -> None:
    """
    Write the freezer. Needs root, and raises if it cannot.

    Freezing re-checks the guards here, at the write, and not only in the pure
    policy that chose the path. That is not belt and braces, it is the lesson
    from freezing this machine's own session: freeze_targets() was correct and
    every one of its guards held, and it made no difference at all, because the
    call that did the damage went straight to this function with a path worked
    out by hand. A guard that lives only in the layer a caller can skip is not
    a guard. So no caller, including a future one, can freeze a refused slice
    or the cgroup it is itself running in.

    Thawing is never guarded. It cannot hurt anything, and it has to stay
    available when something has already gone wrong.

    A cgroup that has gone away since it was chosen is not an error: the app
    was closed, which is the outcome freezing was aiming at anyway.
    """
    if frozen:
        protected = (self_cgroup(),) if protected_paths is None else protected_paths
        # Read the cgroup's contents again, here, rather than trusting the
        # snapshot the decision was made from. Between choosing a scope and
        # writing to it, a protected process can join it: a browser helper, a
        # shell, a portal the desktop started on demand. The window cannot be
        # closed completely without a kernel interface that does not exist, but
        # re-reading at the write makes it microseconds wide instead of as wide
        # as a polling interval, and it removes the class of bug where a stale
        # snapshot is acted on long after it stopped being true.
        reason = refusal_reason(scope_now(rel), protected_paths=protected)
        if reason is not None:
            raise RefusedFreeze(f"Refusing to freeze {rel}: {reason}.")
    path = _abs(rel) / FREEZE_FILE
    try:
        path.write_text("1" if frozen else "0")
    except FileNotFoundError:
        return
    except PermissionError as error:
        raise PermissionError(
            f"Cannot write {path}. The daemon has to run as root to use the freezer."
        ) from error


def frozen_under(rel: str = "/user.slice") -> tuple[str, ...]:
    """
    Everything currently frozen beneath a path.

    Used to clear the slate at startup and at shutdown. Without it, a daemon
    killed while apps were frozen would leave them frozen with nothing left
    running that knew how to thaw them, which looks exactly like the apps
    having hung.
    """
    base = _abs(rel)
    if not base.is_dir():
        return ()
    found = []
    for freeze_file in base.rglob(FREEZE_FILE):
        if _read(freeze_file) == "1":
            found.append("/" + str(freeze_file.parent.relative_to(CGROUP_ROOT)))
    return tuple(found)


def thaw_all(rel: str = "/user.slice") -> tuple[str, ...]:
    """Thaw everything frozen beneath a path, and report what was thawed."""
    thawed = frozen_under(rel)
    for path in thawed:
        set_frozen(path, False)
    return thawed


def kill_cgroup(rel: str) -> bool:
    """
    Kill everything in a cgroup at once, and report whether the write landed.

    The escape hatch, not part of normal operation. Nothing in this project
    kills an app during a session: the whole point of freezing is that a chat
    resumes where it was. This exists for the case where something has gone
    wrong enough that an app has to go.

    Measured on this machine rather than assumed: a frozen process is still
    killable. SIGKILL terminates it immediately, though it stays as a zombie
    until its parent reaps it, and the parent is often frozen in the same
    cgroup, so the entry lingers until the thaw. That is why a freeze cannot
    turn into a permanent hang, and why thawing rather than killing is the
    first answer when anything looks stuck.
    """
    try:
        (_abs(rel) / KILL_FILE).write_text("1")
        return True
    except (FileNotFoundError, PermissionError, OSError):
        return False


def running_as_root() -> bool:
    return os.geteuid() == 0
