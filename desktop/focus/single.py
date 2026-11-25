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

    The socket is never listened on or connected to. Binding is the whole
    mechanism: the kernel refuses a second bind to the same abstract name.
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
    _held = sock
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
