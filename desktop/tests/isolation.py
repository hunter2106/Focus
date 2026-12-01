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
"""

from __future__ import annotations

import os
import pathlib
import tempfile
from unittest import mock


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
