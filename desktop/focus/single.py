"""
Letting only one copy of something run.

An abstract Unix socket rather than a lock file, which is a Linux specific
trick and the right one here: the name lives in the kernel's socket namespace
rather than on disk, so it is released the moment the process dies, however it
dies. A lock file left behind by a crash has to be detected and cleaned up,
and the usual way of doing that, checking whether the recorded pid is alive,
is wrong the moment that pid is reused.

No gi import here on purpose. The overlay forces GDK_BACKEND=x11 at import
time, so anything that imports the overlay inherits that, and this module is
imported by focusctl, which has no business starting a display connection.
"""

from __future__ import annotations

import os
import socket

# Kept at module scope for the life of the process. A socket that goes out of
# scope is closed by the garbage collector, which releases the name and lets a
# second copy start, so this reference is the lock rather than a convenience.
_held: socket.socket | None = None

#: The name the floating timer claims.
OVERLAY_INSTANCE = "overlay"


def instance_name(name: str, uid: int | None = None) -> str:
    """
    The abstract socket name for one program and one user.

    The uid is part of it so two people logged into the same machine each get
    their own timer, rather than the second one silently refusing to start
    because the first already has the name.
    """
    return f"focus-{name}-{os.getuid() if uid is None else uid}"


def claim(name: str) -> bool:
    """
    True if this process now owns the name, False if something else does.

    Binding is the whole of the exclusion: the kernel refuses a second bind
    to the same abstract name. It also listens, which is not part of the
    exclusion and is what makes the name useful for one more thing. A second
    launch can knock, and the copy that holds the name can answer by showing
    itself, so launching the timer again from the drawer brings back a window
    that is hidden rather than reporting that it is already running and
    leaving you looking at nothing.

    Non blocking, because the owner watches this socket from a GLib main loop
    and an accept() that blocked there would freeze the countdown.
    """
    global _held
    if _held is not None:
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind("\0" + instance_name(name))
    except OSError:
        sock.close()
        return False
    sock.listen(1)
    sock.setblocking(False)
    _held = sock
    return True


def held_socket() -> socket.socket | None:
    """
    The socket this process holds, for whoever wants to watch it.

    Handed out rather than watched here, because watching means a main loop
    and this module deliberately imports no toolkit: focusctl imports it, and
    focusctl has no business opening a display connection.
    """
    return _held


def answer_knocks(limit: int = 8) -> int:
    """
    Accept and drop whatever is waiting, and say how many there were.

    The connection carries nothing. Arriving is the message, and the meaning
    is fixed: another launch happened, so the window should be on screen. A
    payload would be a small protocol with a version to get wrong, for the
    one thing it could ever say.

    Bounded, so a loop of launches cannot keep the main loop in here.
    """
    if _held is None:
        return 0
    answered = 0
    while answered < limit:
        try:
            connection, _ = _held.accept()
        except (BlockingIOError, OSError):
            break
        connection.close()
        answered += 1
    return answered


def knock(name: str) -> bool:
    """
    Tell the copy that holds the name that it is wanted. True if one heard.

    False means nothing was listening, which covers both "nothing is running"
    and "what is running is an older build that only bound the name". Neither
    is worth telling apart: in both cases there is nothing to show.
    """
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(1.0)
        probe.connect("\0" + instance_name(name))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def release() -> None:
    """Give up the name. Only needed by tests; a process exit does it too."""
    global _held
    if _held is not None:
        _held.close()
        _held = None


def is_running(name: str) -> bool:
    """
    Whether something already holds the name.

    Checked by binding and immediately letting go, so this answers for another
    process rather than for the caller. There is a race between asking and
    acting on the answer, which is why the program being guarded claims the
    name itself: this is for telling someone what is going on, not for
    deciding whether it is safe to start.
    """
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.bind("\0" + instance_name(name))
    except OSError:
        return True
    finally:
        probe.close()
    return False
