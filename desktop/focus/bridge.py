"""
Running adb, so the phone can reach this machine down the cable.

The deciding is in core/bridge.py and has tests. This file is the part that
shells out, and it is deliberately small and deliberately silent: a failure
here costs one of several ways to reach the PC, and the others are being
raced at the same time.

Nothing is retried hard. The forward is checked on a slow tick, because a
phone is plugged in at human speed and asking adb every second would be a
subprocess a second for a cable that has not moved.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

from .core.bridge import (
    DEFAULT_PORT,
    adb_candidates,
    devices_command,
    needs_reverse,
    parse_devices,
    parse_reverse_list,
    reverse_command,
)

#: How long to let adb take. It is talking to a cable, not a network.
TIMEOUT_SECONDS = 4.0

#: How often to look. A cable is plugged in at human speed.
CHECK_EVERY_MS = 30_000


def find_adb() -> str | None:
    """
    adb on PATH, or where Android Studio puts it, or nothing.

    Nothing is a normal answer rather than an error. A machine without the
    Android SDK simply has no cable path, and the race has one fewer address.
    """
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    for candidate in adb_candidates():
        if os.access(candidate, os.X_OK) and pathlib.Path(candidate).is_file():
            return candidate
    return None


def _run(command: list[str]) -> str:
    """stdout, or empty for anything that went wrong. Never raises."""
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout or ""


class CableBridge:
    """
    Keeps a port forwarded to whatever phone is plugged in.

    Stateless apart from the throttle and the last thing that happened. The
    forward itself lives in adb, which already knows whether it is set up, so
    asking it is cheaper and more honest than remembering here and being
    wrong after a replug.
    """

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        every_ms: int = CHECK_EVERY_MS,
        adb: str | None = None,
        run=_run,
    ):
        self.port = port
        self.every_ms = every_ms
        self._adb = adb
        self._run = run
        self._last_checked_ms = 0
        #: What is plugged in, as of the last look.
        self.serials: tuple[str, ...] = ()
        #: The last thing that went wrong, for a window to show if it likes.
        self.note = ""

    @property
    def adb(self) -> str | None:
        if self._adb is None:
            self._adb = find_adb() or ""
        return self._adb or None

    def due(self, now_wall_ms: int) -> bool:
        if now_wall_ms < self._last_checked_ms:
            # A clock that jumped backwards should not stop this for hours.
            return True
        return now_wall_ms - self._last_checked_ms >= self.every_ms

    def check(self, now_wall_ms: int, force: bool = False) -> tuple[str, ...]:
        """
        Make sure the port is forwarded, if a phone is there. Returns the
        serials seen, which is also what the caller shows.
        """
        if not force and not self.due(now_wall_ms):
            return self.serials
        self._last_checked_ms = now_wall_ms

        adb = self.adb
        if adb is None:
            self.note = "adb not installed, so there is no cable path"
            self.serials = ()
            return self.serials

        self.serials = parse_devices(self._run(devices_command(adb)))
        if not self.serials:
            self.note = ""
            return self.serials

        for serial in self.serials:
            listed = parse_reverse_list(
                self._run([adb, "-s", serial, "reverse", "--list"])
            )
            if needs_reverse(listed, self.port):
                self._run(reverse_command(adb, serial, self.port))
        self.note = ""
        return self.serials
