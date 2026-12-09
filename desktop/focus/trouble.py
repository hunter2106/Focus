"""
The timer's own account of what went wrong, written where it can be read.

This exists because of a specific afternoon. The floating timer stopped
reporting, which with the effort clock means a focus phase that no amount of
work can finish, and the only diagnosis available afterwards was "the process
is alive and says nothing". Its output went to /dev/null: the autostart entry
discards stdout, and a GNOME autostarted process has no journal of its own. So
the one component whose silence breaks enforcement was the one component with
nowhere to speak.

Three rules, each from that afternoon rather than from taste.

Said once, not every tick. The timer wakes four times a second. A problem that
repeats on every tick would write a hundred thousand identical lines an hour,
which is the same as writing none: the file becomes unreadable and the disk
fills. The same message is repeated only after REPEAT_MS, so a problem that
lasts an hour leaves a handful of lines with timestamps that show it lasted an
hour.

Capped, and the newest kept. An unbounded log in a home directory is a
promise to fill the disk eventually. When the file passes the cap the oldest
half goes, because the interesting line is almost always the last one.

Never raised. A logger that can throw turns a small problem into a crash, and
this is called from the handler of last resort. Every failure in here is
swallowed, including the failure to write the log itself. There is no third
place to report that to.
"""

from __future__ import annotations

import os
import pathlib
import time
from typing import Callable

#: How long before the same message is worth repeating.
REPEAT_MS = 10 * 60_000

#: How large the file may get before the oldest half is dropped.
MAX_BYTES = 64 * 1024

#: The smallest gap between any two lines, whatever they say.
#:
#: The dedupe above is by message, which is no defence against a message that
#: varies: an exception whose text carries an address or a millisecond is a
#: different string every time, and the timer wakes four times a second. This
#: is the floor under all of them together.
FLOOR_MS = 1_000

#: How many distinct messages to remember for the dedupe.
#:
#: Bounded for the same reason. A varying message would otherwise grow the
#: table by four entries a second for as long as the process lived.
REMEMBER = 64


def worth_saying(
    said_ms: int | None,
    now_wall_ms: int,
    repeat_ms: int = REPEAT_MS,
) -> bool:
    """
    Whether a message already said at said_ms is worth saying again now.

    None means it has never been said, which is always worth saying. A clock
    that has gone backwards counts as worth saying: the alternative is a
    timer that went quiet until the clock caught up, which on a laptop
    resumed in another timezone is hours.
    """
    if said_ms is None:
        return True
    waited = now_wall_ms - said_ms
    return waited < 0 or waited >= repeat_ms


class Troubles:
    """
    A log of problems, deduplicated, capped, and incapable of raising.

    The writer is injectable so the tests do not touch a disk, and because
    the window may want to show the last line one day.
    """

    def __init__(
        self,
        path: pathlib.Path | None = None,
        write: Callable[[str], None] | None = None,
        clock: Callable[[], int] | None = None,
        repeat_ms: int = REPEAT_MS,
        max_bytes: int = MAX_BYTES,
        floor_ms: int = FLOOR_MS,
        remember: int = REMEMBER,
    ):
        self.path = path
        self._write = write
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.repeat_ms = repeat_ms
        self.max_bytes = max_bytes
        self.floor_ms = floor_ms
        self.remember = remember
        self._said: dict[str, int] = {}
        self._last_ms: int | None = None
        #: The last thing said, for anything that wants to show it.
        self.last = ""

    def say(self, message: str) -> bool:
        """
        Record a problem. Returns whether it was written, for tests.

        False means it was said too recently to be worth repeating, not that
        anything failed.
        """
        text = str(message).strip()
        if not text:
            return False
        now = self.clock()
        if not worth_saying(self._said.get(text), now, self.repeat_ms):
            return False
        if not worth_saying(self._last_ms, now, self.floor_ms):
            # A different message, but too soon after the last one. Dropped
            # rather than queued: this is a log, and the next tick will have
            # the same complaint if it is still true.
            return False
        self._said[text] = now
        self._last_ms = now
        while len(self._said) > self.remember:
            self._said.pop(next(iter(self._said)))
        self.last = text
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now / 1000))
        line = f"{stamp} {text}\n"
        try:
            if self._write is not None:
                self._write(line)
            else:
                self._append(line)
        except Exception:
            # Deliberately everything. This is called from the handler of
            # last resort and there is no fourth place to complain to.
            pass
        return True

    def _append(self, line: str) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._trim()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def _trim(self) -> None:
        """Drop the oldest half once the file is over the cap."""
        try:
            if self.path.stat().st_size <= self.max_bytes:
                return
        except OSError:
            return
        kept = self.path.read_bytes()[-(self.max_bytes // 2):]
        # A rename rather than a truncate in place, so a reader never sees a
        # half written file, and os.replace is atomic on the same filesystem.
        spare = self.path.with_suffix(self.path.suffix + ".trimmed")
        spare.write_bytes(kept)
        os.replace(spare, self.path)
