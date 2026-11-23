"""
One command that proves the whole mechanism, or says exactly which part failed.

Written because the alternative was a list of seven commands to run by hand,
and a check nobody runs is not a check. It is self contained: it starts its own
process to freeze rather than needing a real app open, and it attempts the
escapes as the invoking user rather than describing them.

Two things it will not do. It refuses to run while a session is live, because
thawing a holder to test it would release apps that are meant to be held. And
it uses its own holder, /focus.slice/selftest, so it never touches the one a
session uses even if that guard is ever wrong.
"""

from __future__ import annotations

import os
import pathlib
import signal
import time
from dataclasses import dataclass
from typing import Callable

from . import cgroups
from .core.holding import Process, decide_hold, is_system_holder

SELFTEST_HOLDER = "/focus.slice/selftest"
CG = pathlib.Path("/sys/fs/cgroup")


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str = ""


def _as_user(uid: int, gid: int, attempt: Callable[[], str]) -> tuple[bool, str]:
    """
    Run attempt() in a forked child with the user's identity, and report
    whether it returned without raising.

    A fork and setuid rather than shelling out through sudo, so the result
    cannot depend on how sudo is configured on the machine being tested. The
    child never returns into this interpreter: it writes its answer down a pipe
    and calls _exit, so there is no chance of it running the rest of the
    program with dropped privileges.
    """
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            _become(uid, gid)
            message = attempt()
            os.write(write_fd, message.encode()[:400])
            os._exit(0)
        except BaseException as error:  # noqa: BLE001 - reported, not handled
            try:
                os.write(write_fd, f"{type(error).__name__}: {error}".encode()[:400])
            except OSError:
                pass
            os._exit(1)
    os.close(write_fd)
    chunks = []
    while True:
        data = os.read(read_fd, 4096)
        if not data:
            break
        chunks.append(data)
    os.close(read_fd)
    _, status = os.waitpid(pid, 0)
    succeeded = os.waitstatus_to_exitcode(status) == 0
    return succeeded, b"".join(chunks).decode(errors="replace")


def _become(uid: int, gid: int) -> None:
    """
    Drop to uid and gid, or confirm we are already them.

    The order matters, since setuid first would give away the privilege needed
    for setgid. The already-them case is spelled out because setgroups needs
    CAP_SETGID, so a plain user asking to be themselves would otherwise fail
    on the very first call and report a permission error that says nothing
    about what was being tested.
    """
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        return
    if (os.getuid(), os.getgid()) != (uid, gid):
        raise PermissionError(
            f"cannot become uid {uid} gid {gid} without root; this process is "
            f"uid {os.getuid()} gid {os.getgid()}"
        )


def _start_probe(uid: int, gid: int) -> int:
    """
    A process of the user's own to freeze, so this needs no app open.

    It execs /bin/sleep rather than staying in Python, because a forked Python
    child reports its comm as python3, which is in the never freeze set, and
    the guards would correctly refuse to move it.
    """
    pid = os.fork()
    if pid == 0:
        try:
            _become(uid, gid)
            os.execv("/bin/sleep", ["sleep", "300"])
        except BaseException:
            os._exit(1)
    return pid


def _state(pid: int) -> str:
    try:
        return open(f"/proc/{pid}/stat").read().split(")")[1].split()[0]
    except OSError:
        return "gone"


def _events(holder: str) -> str:
    try:
        return " ".join((CG / holder.lstrip("/") / "cgroup.events").read_text().split())
    except OSError:
        return "unreadable"


def run(holder: str = SELFTEST_HOLDER, session_active: bool = False) -> list[Check]:
    checks: list[Check] = []

    # Checked before anything else and before root, because the consequence is
    # the worst one here: thawing a holder to prove it works would release the
    # apps a live session is holding. The separate holder below means that
    # should be impossible anyway, which is why this is a refusal rather than
    # a reason to make the test cleverer.
    checks.append(Check("no session is live", not session_active,
                        "a selftest during a session could release what it is holding"))
    if session_active:
        return checks

    checks.append(Check("running as root", cgroups.running_as_root(),
                        "needed to create a holder outside the delegated subtree"))
    if not cgroups.running_as_root():
        return checks

    try:
        cgroups.check_available()
        checks.append(Check("cgroup v2 is mounted", True, str(cgroups.CGROUP_ROOT)))
    except cgroups.CgroupsUnavailable as error:
        checks.append(Check("cgroup v2 is mounted", False, str(error)))
        return checks

    uid = int(os.environ.get("SUDO_UID") or 0)
    gid = int(os.environ.get("SUDO_GID") or 0)
    have_user = uid > 0
    checks.append(Check("an unprivileged user to test as", have_user,
                        f"uid {uid}" if have_user else
                        "no SUDO_UID, so the escape attempts cannot be made as anyone but root"))

    probe = 0
    try:
        created = cgroups.ensure_holder(holder)
        checks.append(Check("holder created", True,
                            f"{holder} {'(new)' if created else '(already there)'}"))
        checks.append(Check("holder is outside your subtree", is_system_holder(holder),
                            "one level under /focus.slice, which systemd never delegates"))

        freeze_file = CG / holder.lstrip("/") / "cgroup.freeze"
        owner = freeze_file.owner()
        checks.append(Check("holder is owned by root", owner == "root", f"cgroup.freeze owned by {owner}"))

        if have_user:
            probe = _start_probe(uid, gid)
            time.sleep(0.3)
            alive = _state(probe) not in ("gone", "Z")
            checks.append(Check("started a process to freeze", alive, f"pid {probe}, as uid {uid}"))

            comm = cgroups._read(pathlib.Path(f"/proc/{probe}/comm"))
            decision = decide_hold((Process(pid=probe, comm=comm, exe=cgroups._exe_of(str(probe))),),
                                   own_pid=os.getpid())
            checks.append(Check("the guards allow moving it", decision.move == (probe,),
                                f"comm {comm}" if decision.move else
                                "; ".join(reason for _, reason in decision.keep)))

            cgroups.set_holder_frozen(holder, True)
            if decision.move:
                problem = cgroups._move_pid(probe, holder)
                checks.append(Check("moved into the holder", problem is None, problem or
                                    cgroups.cgroup_of(probe)))
            time.sleep(0.3)

            events = _events(holder)
            checks.append(Check("it arrived already frozen", events.endswith("frozen 1"), events))

            # The two escapes, attempted as the user. These are the only checks
            # that prove the design rather than describe it.
            thawed, detail = _as_user(uid, gid, _thaw_attempt(freeze_file))
            checks.append(Check("you cannot thaw it by hand", not thawed, detail))

            escaped, detail = _as_user(uid, gid, _migrate_attempt(probe, uid))
            checks.append(Check("you cannot migrate it out", not escaped, detail))

            still_frozen = _events(holder)
            checks.append(Check("it is still frozen after both attempts",
                                still_frozen.endswith("frozen 1"), still_frozen))

            released = cgroups.release(holder)
            time.sleep(0.3)
            checks.append(Check("release thaws it", _events(holder).endswith("frozen 0"),
                                f"{released} process released"))
            checks.append(Check("it survived being frozen", _state(probe) not in ("gone", "Z"),
                                f"state {_state(probe)}"))
    finally:
        if probe:
            try:
                cgroups.set_holder_frozen(holder, False)
            except Exception:  # noqa: BLE001 - cleanup must not mask a failure
                pass
            try:
                os.kill(probe, signal.SIGKILL)
                os.waitpid(probe, 0)
            except (OSError, ChildProcessError):
                pass
        _cleanup_escape_cgroups(uid)
        directory = CG / holder.lstrip("/")
        if directory.is_dir():
            try:
                directory.rmdir()
            except OSError:
                pass

    checks.append(Check("nothing left frozen anywhere",
                        cgroups.frozen_under("/") == (),
                        ", ".join(cgroups.frozen_under("/")) or "nothing"))
    return checks


def _thaw_attempt(freeze_file: pathlib.Path) -> Callable[[], str]:
    def attempt() -> str:
        freeze_file.write_text("0")
        return "the write succeeded, so the holder protects nothing"
    return attempt


def _escape_cgroup(uid: int) -> pathlib.Path:
    return (CG / "user.slice" / f"user-{uid}.slice" / f"user@{uid}.service"
            / "app.slice" / f"focus-escape-test-{os.getpid()}")


def _migrate_attempt(probe: int, uid: int) -> Callable[[], str]:
    def attempt() -> str:
        target = _escape_cgroup(uid)
        target.mkdir(parents=True, exist_ok=True)
        (target / "cgroup.procs").write_text(str(probe))
        return f"the write succeeded, pid {probe} escaped into {target}"
    return attempt


def _cleanup_escape_cgroups(uid: int) -> None:
    if uid <= 0:
        return
    target = _escape_cgroup(uid)
    if target.is_dir():
        try:
            target.rmdir()
        except OSError:
            pass
