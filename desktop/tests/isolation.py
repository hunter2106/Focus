"""
Keeping a test out of the developer's own home directory.

Most of this suite is functions over values and needs none of this. The
exceptions are the tests that call cli.main or build the overlay window,
because both of those go and read the task list and the chosen task out of
whoever's home they are running in.

That is not a theoretical problem. Three tests here asserted that starting a
session got as far as the root check, and they passed for days because the
machine running them happened to have a task chosen. At midnight the choice
expired, as it is designed to, the task gate started refusing first, and three
tests went red without a line of code changing. A test whose result depends on
what day it is has not been testing what it claimed to.

So: an empty home, made fresh for the test and thrown away after it.

The same file also holds quiet_senders(), which keeps a test window off the
network and out of threads, for reasons of the same kind.
"""

from __future__ import annotations

import os
import pathlib
import tempfile
from unittest import mock


def have_display() -> bool:
    """Whether a window can be opened at all."""
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def have_gtk() -> bool:
    """
    Whether the toolkit is installed, which on a CI runner it is not.

    Here beside have_display because the two are asked together and were
    written out separately in three files already. A test that cannot run is
    not a failing test: unittest counts a skip and prints it, so a suite that
    skipped something is visibly different from one that passed everything,
    which is the property that makes skipping honest.

    What this does not fix: the window tests therefore do not run in CI at
    all. Installing PyGObject and a virtual display there would run them, and
    would also bring the toolkit abort that still takes about one suite run in
    twelve into a build that is supposed to gate a release. Running them in a
    process of their own is the answer to both, and it is not done.
    """
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True


def isolate_home(test_case) -> pathlib.Path:
    """
    Point HOME and the XDG directories at an empty temporary one.

    Returns the directory, so a test that wants a task list or a chosen task
    can write one and know it is the only thing there.

    SUDO_USER is removed rather than left alone. cli.invoking_home() prefers
    it and resolves it through pwd, deliberately, so that `sudo focusctl`
    reads your config rather than root's; left set, it would send the test
    back to a real account's home and HOME would be ignored.
    """
    directory = tempfile.TemporaryDirectory()
    test_case.addCleanup(directory.cleanup)
    root = pathlib.Path(directory.name)

    patcher = mock.patch.dict(
        os.environ,
        {
            "HOME": str(root),
            "XDG_CONFIG_HOME": str(root / ".config"),
            "XDG_STATE_HOME": str(root / ".local" / "state"),
        },
    )
    patcher.start()
    # Cleanups run last in first out, so the environment is restored before
    # the directory it points at is removed.
    test_case.addCleanup(patcher.stop)
    os.environ.pop("SUDO_USER", None)
    return root


def quiet_senders(window) -> list:
    """
    Stop a test window from threading or touching the network.

    Returns the list the progress payloads land in, so a test can read what
    would have been sent.

    Two separate reasons, and either alone would be enough.

    A tick posts the day's figures. Left alone, every overlay test on a
    developer's machine posts into the daemon actually running there, and the
    figures it posts come from the empty temporary home above: a test suite
    that quietly overwrites what the running daemon believes about your day.

    And a background send is a thread beside a GTK window on X11, which
    aborts the process. Xlib says so itself:

        [xcb] Most likely this is a multi-threaded client and XInitThreads
              has not been called

    The suite did that about one run in four, which is a suite that cannot
    gate a release. focus/x11.py takes the lock the library asked for, which
    helped and did not end it, so the tests stop creating the race rather
    than hoping to survive it. Nothing is lost: what a window does with a
    reporter is tested by handing it a reporter, and a thread adds nothing to
    that but timing.
    """
    from focus.reporting import HistoryReporter, ProgressReporter

    sent: list = []
    window.reporter = ProgressReporter(
        send=lambda url, payload: sent.append(payload), in_background=False
    )
    window.history = HistoryReporter(
        send=lambda url, payload: None, in_background=False
    )
    return sent
