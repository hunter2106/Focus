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

from .core.freezer import Scope, freeze_targets, is_protected, is_refused

CGROUP_ROOT = pathlib.Path("/sys/fs/cgroup")
FREEZE_FILE = "cgroup.freeze"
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
    return tuple(Scope(path=rel, processes=processes_in(rel)) for rel in seen)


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
        if is_refused(rel):
            raise RefusedFreeze(
                f"Refusing to freeze {rel}: it holds the desktop session or everything under it."
            )
        if is_protected(rel, protected):
            raise RefusedFreeze(
                f"Refusing to freeze {rel}: it contains or is contained by {protected}, "
                "which includes whatever is doing the freezing."
            )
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


def running_as_root() -> bool:
    return os.geteuid() == 0
