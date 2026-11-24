"""
The tracker: take a reading, add it up, write it down.

Where the numbers live. Not beside the session in /etc/focus, because that
file is root owned so that you cannot end a session without a password, and
none of that applies here: how long you worked is yours, it is nobody's
business but yours, and writing it must never need a password. So it goes in
your own state directory, readable only by you.

Exactly one process may run a Tracker, or two of them would credit the same
second twice. The floating timer is that process: it is autostarted at login,
it already reads the session once a second, and it is already single instanced
by a lock it claims before it draws anything. The main window and focusctl
only ever read this file. If the timer is closed the tracking stops, and the
gap shows up as unwatched time rather than as time you did not work, which is
the honest reading of "nothing was looking".

All the arithmetic is in core/activity.py and all of it is pure. This file
reads a clock, reads a bus and writes a file, and decides nothing.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
from typing import Callable

from .core.activity import (
    IDLE_THRESHOLD_MS,
    Live,
    Record,
    Sample,
    clamp_threshold,
    credit_ms,
    decode_records,
    encode_records,
    is_working,
    record_for,
    studied_for,
    worked_since,
)
from .core.plan import Session, elapsed_ms
from .idle import IdleUnavailable
from .store import write_atomically

# How often the running total reaches the disk. In memory it is exact to the
# sample; this only bounds how much a kill loses, and a few seconds of a
# session is not worth a write a second for the whole time you are logged in.
FLUSH_MS = 5_000


def state_dir() -> pathlib.Path:
    """Where this machine keeps per user state, by the XDG convention."""
    base = os.environ.get("XDG_STATE_HOME")
    root = pathlib.Path(base) if base else pathlib.Path.home() / ".local" / "state"
    return root / "focus"


def activity_path() -> pathlib.Path:
    return state_dir() / "activity.json"


def day_start_wall_ms(now_wall_ms: int) -> int:
    """
    Local midnight before a moment, on the wall clock.

    A session begun at half past eleven and finished at one counts towards the
    day it started, which is how anyone describes a night's work.
    """
    moment = datetime.datetime.fromtimestamp(now_wall_ms / 1000)
    midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(midnight.timestamp() * 1000)


class ActivityStore:
    """The history file. Same shape as SessionStore, and as forgiving."""

    def __init__(self, path: pathlib.Path | str | None = None):
        self.path = pathlib.Path(path) if path is not None else activity_path()

    def load(self) -> tuple[Record, ...]:
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return ()
        return decode_records(raw)

    def save(self, records) -> None:
        # 0600: this is a record of your own hours, and nothing else on the
        # machine has any reason to read it.
        write_atomically(
            self.path,
            json.dumps(encode_records(records), indent=2, sort_keys=True) + "\n",
            0o600,
        )


class Tracker:
    """
    Turns readings into a Record, one sample at a time.

    The world comes in through two callables, so the whole thing can be walked
    through a session in milliseconds by a test with no bus and no clock.
    """

    def __init__(
        self,
        store: ActivityStore | None = None,
        idle: Callable[[], int] | None = None,
        threshold_ms: int = IDLE_THRESHOLD_MS,
        flush_ms: int = FLUSH_MS,
    ):
        self.store = store or ActivityStore()
        if idle is None:
            from .idle import gnome_idle_ms

            idle = gnome_idle_ms
        self.idle = idle
        self.threshold_ms = clamp_threshold(threshold_ms)
        self.flush_ms = flush_ms
        self.records: dict[int, Record] = {
            record.start_wall_ms: record for record in self.store.load()
        }
        self._previous: Sample | None = None
        self._dirty = False
        self._last_flush_ms = 0
        self._note = ""

    def sample(
        self,
        session: Session | None,
        now_wall_ms: int,
        now_boot_ms: int,
        task: str = "",
    ) -> Live:
        """
        One reading. Call it about once a second from whatever is already
        ticking; calling it more often costs a bus round trip and changes no
        answer, because the credit is worked out from the clock rather than
        from how many samples there were.
        """
        try:
            idle_ms: int | None = self.idle()
            self._note = ""
        except IdleUnavailable as error:
            idle_ms = None
            self._note = str(error)

        # None when there was no reading, and that is load bearing. Every path
        # below ends by remembering this as the previous sample, so a stretch
        # with no reading leaves nothing to measure a span against, and the
        # time across it is dropped rather than credited from the reading on
        # the far side of it. An earlier version also set _previous to None in
        # the handler above, which was the same thing said twice: no test
        # could tell the two apart, because one of them did nothing.
        current = Sample(now_wall_ms, idle_ms) if idle_ms is not None else None
        snapshot = session.snapshot(now_wall_ms, now_boot_ms) if session else None

        if session is None or snapshot is None:
            # Nothing running. Write out whatever the last session earned
            # before it is forgotten: the session file is cleared the moment a
            # plan finishes, so there is no later chance to notice.
            self._flush(now_wall_ms, force=True)
            self._previous = current
            return Live(
                tracking=current is not None,
                working=current is not None and is_working(current.idle_ms, self.threshold_ms),
                studied=None,
                worked_today_ms=worked_since(
                    self.records.values(), day_start_wall_ms(now_wall_ms)
                ),
                note=self._note,
            )

        key = int(session.start.wall_ms)
        record = self.records.get(key) or Record(start_wall_ms=key, task=task)
        if task and record.task != task:
            record = Record(
                start_wall_ms=key,
                task=task,
                worked_ms=record.worked_ms,
                watched_ms=record.watched_ms,
            )
            self._dirty = True

        if current is not None and self._previous is not None and snapshot.kind.is_focus:
            # A span is attributed to the phase it ends in. At one sample a
            # second that misplaces at most a second either side of a phase
            # change, which is smaller than the thing being measured.
            worked, watched = credit_ms(self._previous, current, self.threshold_ms)
            if watched:
                record = record.plus(worked, watched)
                self._dirty = True

        self.records[key] = record
        self._previous = current
        self._flush(now_wall_ms)

        return Live(
            tracking=current is not None,
            working=current is not None and is_working(current.idle_ms, self.threshold_ms),
            studied=studied_for(
                record,
                session.settings.build_plan(),
                elapsed_ms(session.start, now_wall_ms, now_boot_ms),
            ),
            worked_today_ms=worked_since(
                self.records.values(), day_start_wall_ms(now_wall_ms)
            ),
            note=self._note,
        )

    def _flush(self, now_wall_ms: int, force: bool = False) -> None:
        if not self._dirty:
            return
        if not force and abs(now_wall_ms - self._last_flush_ms) < self.flush_ms:
            return
        try:
            self.store.save(self.records.values())
        except OSError as error:
            # Tracking is not the job. A full disk or a read only home must
            # not stop the timer that is holding your apps.
            self._note = f"Could not save the tracked time: {error}"
            return
        self._dirty = False
        self._last_flush_ms = now_wall_ms


def read_only_live(
    store: ActivityStore,
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
) -> Live:
    """
    The same answer as a Tracker, for a process that must not write.

    The main window and focusctl use this. Only one process may add up the
    time, and it is the floating timer, so everything else reads the file it
    keeps. Nothing here can double count because nothing here counts.
    """
    records = store.load()
    worked_today = worked_since(records, day_start_wall_ms(now_wall_ms))
    if session is None:
        return Live(tracking=False, working=False, studied=None, worked_today_ms=worked_today)
    record = record_for(records, int(session.start.wall_ms))
    return Live(
        tracking=record is not None,
        working=False,
        studied=studied_for(
            record,
            session.settings.build_plan(),
            elapsed_ms(session.start, now_wall_ms, now_boot_ms),
        ),
        worked_today_ms=worked_today,
    )
