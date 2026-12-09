"""
Everything that has to happen before anything opens an X display.

Two settings, both of which are useless a moment too late, which is why they
live in a module of their own rather than at the top of whichever window
happened to be written first.

GDK_BACKEND, because Wayland gives a client no control over stacking and the
floating timer has to be above everything. See overlay.py for how that was
established rather than assumed.

XInitThreads, because this is an X11 client with threads in it and Xlib is not
thread safe unless asked. Xlib names the fault itself when it is not asked:

    [xcb] Unknown request in queue while dequeuing
    [xcb] Most likely this is a multi-threaded client and XInitThreads has
          not been called
    [xcb] Aborting, sorry about that.

## Why a module and not two lines

Both were two lines at the top of overlay.py, and both were right there and
useless. The test suite aborted about one run in four and went on aborting
after the lock was added, because details.py imports gi on its own and a test
that opens the history window imports details.py first. By the time
overlay.py set the backend and took the lock, the display was already open
with neither.

Production escaped it by luck of import order: the entry point is
`from focus.overlay import main`, and details.py is imported lazily when the
history button is pressed.

Importing a module is idempotent and happens before the importing module's
own body, so every path that can reach gi now goes through this one first,
whichever of them is reached first. That is the difference between a rule
written down and a rule that cannot be broken.
"""

from __future__ import annotations

import ctypes
import os


def pin_backend() -> str:
    """
    Ask GDK for X11, unless something has already chosen.

    setdefault rather than assignment, so GDK_BACKEND=wayland in the
    environment is still honoured by anyone who means it.
    """
    os.environ.setdefault("GDK_BACKEND", "x11")
    return os.environ["GDK_BACKEND"]


def x_threads() -> bool:
    """
    Make Xlib's locking work. Returns whether it was done.

    False only where there is no libX11 to ask: a headless machine or a pure
    Wayland build, where there is no X connection to protect either. Never
    raises, because failing to take a lock is not a reason to refuse to draw
    a window.
    """
    try:
        return bool(ctypes.CDLL("libX11.so.6").XInitThreads())
    except OSError:
        return False


pin_backend()
x_threads()
