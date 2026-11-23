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

import errno
import os
import pathlib
from dataclasses import dataclass

from .core.freezer import Scope, freeze_targets, refusal_reason
from .core.holding import (
    DEFAULT_HOLDER,
    HoldDecision,
    Process,
    decide_hold,
    holder_refusal,
    is_system_holder,
)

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


def walk_dirs(base: pathlib.Path):
    """
    Every directory at or below base, tolerating ones that vanish mid walk.

    cgroupfs is not a stable tree. systemd creates a scope for every
    application launched and removes it the moment the last process leaves,
    so a directory listed an instant ago may be gone before it is opened.
    pathlib.rglob raises in that case and takes the whole walk down with it.

    This was found as an intermittent test failure on an ordinary desktop in
    normal use, roughly one run in four, and it was not a test problem: the
    daemon walks the tree at startup to thaw what an earlier run left frozen,
    and the unit's ExecStopPost walks it to release everything. A crash in
    either is a daemon that will not start, or apps left frozen with nothing
    running that knows how to thaw them.
    """
    stack = [base]
    while stack:
        current = stack.pop()
        yield current
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(pathlib.Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue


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
    for directory in walk_dirs(base):
        pids.extend(_read(directory / PROCS_FILE).split())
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
    for directory in walk_dirs(base):
        for pid in _read(directory / PROCS_FILE).split():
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
    for directory in walk_dirs(base):
        if _read(directory / FREEZE_FILE) == "1":
            found.append("/" + str(directory.relative_to(CGROUP_ROOT)))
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


@dataclass(frozen=True)
class HoldReport:
    """What a hold actually did, so a refusal is never silent."""

    holder: str
    system_holder: bool
    moved: tuple[int, ...] = ()
    moved_names: tuple[str, ...] = ()
    kept: tuple[tuple[int, str], ...] = ()
    vanished: tuple[int, ...] = ()
    failed: tuple[tuple[int, str], ...] = ()
    scopes_refused: tuple[tuple[str, str], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.failed


class HolderUnavailable(RuntimeError):
    pass


def ensure_holder(holder: str = DEFAULT_HOLDER, protected_paths: tuple[str, ...] = ()) -> bool:
    """
    Create the holder if it is missing, and report whether it had to.

    Validated before it is created, because mkdir with a bad path here would
    make a cgroup that later gets frozen directly, outside every guard that
    protects the rest of the hierarchy.
    """
    reason = holder_refusal(holder, protected_paths=protected_paths)
    if reason is not None:
        raise HolderUnavailable(f"{holder} cannot be a holder: {reason}.")
    path = _abs(holder)
    if path.is_dir():
        return False
    try:
        path.mkdir(parents=True)
    except PermissionError as error:
        raise HolderUnavailable(
            f"Cannot create {path}. The holder lives outside the delegated subtree, "
            "which is the point of it, so creating it needs root."
        ) from error
    return True


def set_holder_frozen(
    holder: str = DEFAULT_HOLDER,
    frozen: bool = True,
    protected_paths: tuple[str, ...] = (),
) -> None:
    """
    Freeze or thaw the holder itself.

    The holder is the one cgroup this project freezes directly, so it does not
    go through set_frozen() and its app.slice location constraint. It gets its
    own narrower guard instead: the path must be a holder and nothing else.
    """
    reason = holder_refusal(holder, protected_paths=protected_paths)
    if reason is not None:
        raise RefusedFreeze(f"Refusing to freeze {holder}: {reason}.")
    (_abs(holder) / FREEZE_FILE).write_text("1" if frozen else "0")


def holder_processes(holder: str = DEFAULT_HOLDER) -> tuple[Process, ...]:
    """Everything currently held, by both of its names."""
    out = []
    for pid in _pids_in(holder):
        comm = _read(pathlib.Path(f"/proc/{pid}/comm"))
        if comm:
            out.append(Process(pid=int(pid), comm=comm, exe=_exe_of(pid)))
    return tuple(out)


def _processes_of(rel: str) -> tuple[Process, ...]:
    out = []
    for pid in _pids_in(rel):
        comm = _read(pathlib.Path(f"/proc/{pid}/comm"))
        if comm:
            out.append(Process(pid=int(pid), comm=comm, exe=_exe_of(pid)))
    return tuple(out)


def _within(path: str, ancestor: str) -> bool:
    """True if path is ancestor or sits beneath it."""
    a = ancestor.rstrip("/") or "/"
    p = path.rstrip("/") or "/"
    return p == a or p.startswith(a + "/")


def _move_pid(pid: int, holder: str) -> str | None:
    """
    Move one process into the holder. Returns None on success, else why not.

    One pid per write: cgroup.procs takes a single pid, and a process that
    has exited between being listed and being moved is the ordinary case
    rather than an error.
    """
    try:
        (_abs(holder) / PROCS_FILE).write_text(str(pid))
        return None
    except ProcessLookupError:
        return "gone"
    except PermissionError:
        return "permission denied, which means this is not running as root"
    except OSError as error:
        # ESRCH arrives as a bare OSError from a write to cgroup.procs rather
        # than as ProcessLookupError, so both spellings of "it exited" are
        # treated the same.
        if error.errno == errno.ESRCH:
            return "gone"
        return f"{error.__class__.__name__}: {error}"


def hold(
    blocked: tuple[str, ...],
    holder: str = DEFAULT_HOLDER,
    protected_paths: tuple[str, ...] | None = None,
) -> HoldReport:
    """
    Move every blocked app into the frozen holder.

    The order is the safety property. The holder is created and frozen while
    it is still empty, and only then are processes moved in, so each one
    arrives already frozen. Measured on this machine: migrating into a frozen
    cgroup leaves it reporting "populated 1 frozen 1", with no window in which
    the app runs free inside the holder.
    """
    protected = (self_cgroup(),) if protected_paths is None else protected_paths
    ensure_holder(holder, protected_paths=protected)
    set_holder_frozen(holder, True, protected_paths=protected)

    # The holder is excluded from its own candidates. A sandbox holder sits
    # under app.slice and therefore satisfies the location constraint, so
    # without this it gets chosen as a scope to hold and its own contents are
    # moved into itself. That is harmless, but it would mean the real holder
    # is only safe because /focus.slice happens to fail the location test,
    # and a guarantee that rests on a coincidence is not one.
    scopes = tuple(
        scope for scope in candidate_scopes(blocked)
        if not _within(scope.path, holder)
    )
    chosen = freeze_targets(scopes, blocked, protected_paths=protected)
    refused = tuple(
        (scope.path, reason)
        for scope in scopes
        if scope.path not in chosen
        and (reason := refusal_reason(scope, protected_paths=protected)) is not None
    )

    moved: list[int] = []
    names: list[str] = []
    kept: list[tuple[int, str]] = []
    vanished: list[int] = []
    failed: list[tuple[int, str]] = []
    own = os.getpid()

    for path in chosen:
        processes = _processes_of(path)
        by_pid = {process.pid: process.comm for process in processes}
        decision: HoldDecision = decide_hold(processes, own_pid=own)
        kept.extend(decision.keep)
        for pid in decision.move:
            problem = _move_pid(pid, holder)
            if problem is None:
                moved.append(pid)
                names.append(by_pid.get(pid, "?"))
            elif problem == "gone":
                vanished.append(pid)
            else:
                failed.append((pid, problem))

    return HoldReport(
        holder=holder,
        system_holder=is_system_holder(holder),
        moved=tuple(moved),
        moved_names=tuple(dict.fromkeys(names)),
        kept=tuple(kept),
        vanished=tuple(vanished),
        failed=tuple(failed),
        scopes_refused=refused,
    )


def release(holder: str = DEFAULT_HOLDER, protected_paths: tuple[str, ...] = ()) -> int:
    """
    Thaw the holder, and report how many processes this call released.

    Zero when the holder was already thawed, which is the normal case on every
    tick of a break after the first. The count is how many were just released,
    not how many are in there, so a caller can log a transition without
    logging the same line twice a second for five minutes. That distinction
    was a real bug: the first boundary run printed "released 1 processes" on
    every poll.

    The held processes stay where they are. Their original scopes were garbage
    collected by systemd the moment they emptied, measured here, so there is
    nothing to put them back into, and moving them again would be a second
    migration for no gain. They run normally from this point.
    """
    if not _abs(holder).is_dir():
        return 0
    if not is_frozen(holder):
        return 0
    held = len(_pids_in(holder))
    set_holder_frozen(holder, False, protected_paths=protected_paths)
    return held


def running_as_root() -> bool:
    return os.geteuid() == 0
