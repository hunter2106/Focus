"""
Which boot this is.

One line of code with two readers, which is the only reason it is a module
of its own. The daemon needs it to know whether the boot clock in a stored
file can be compared with the boot clock now; the floating timer needs the
same answer to draw a countdown from that file. Written down twice it would
eventually be two answers, and the one that disagreed would be the one
drawing a number on the screen.
"""

from __future__ import annotations

#: Where the kernel says which boot this is. A new value means the machine
#: restarted, which is a different thing from a long suspend and has to be
#: told apart from one: the boot clock restarts across the first and keeps
#: counting across the second.
BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"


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
