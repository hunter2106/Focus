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
by a lock it claims before it draws anything. focusctl only ever reads this
file. If the timer is closed the tracking stops, and the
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
from dataclasses import dataclass, replace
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
    worked_by_task_since,
    worked_since,
)
from .core.effort import Effort
from .core.plan import Session
from .core.tasks import Chosen, Day, chosen_task, day_from_config
from .idle import IdleUnavailable
from .store import write_atomically

# How often the running total reaches the disk. In memory it is exact to the
# sample; this only bounds how much a kill loses, and a few seconds of a
# session is not worth a write a second for the whole time you are logged in.
FLUSH_MS = 5_000

#: Where the browser's current tab is published. On tmpfs, because what is on
#: screen right now has no meaning after a reboot and should not survive one.
#: Written by the daemon, which is the only process the extension can reach,
#: and read by the floating timer, which is the only one that counts.
ACTIVE_PATH = pathlib.Path("/run/focus/active.json")

#: How long a published tab stays believable. Past this it reads as unknown
#: rather than as still being on that page, so a browser that was closed or
#: an extension that stopped reporting ends attribution instead of silently
#: crediting the last thing it saw for hours.
ACTIVE_STALE_MS = 15_000


@dataclass(frozen=True)
class ActiveTab:
    """The page in front of you, as last published, with when it was seen."""

    url: str
    seen_wall_ms: int

    def fresh(self, now_wall_ms: int, stale_ms: int = ACTIVE_STALE_MS) -> bool:
        age = now_wall_ms - self.seen_wall_ms
        # A reading from the future is a clock that moved, not a fresh tab.
        return 0 <= age <= stale_ms


class ActiveStore:
    """
    Reads the published tab. Never writes, never raises.

    Unreadable, missing, malformed and stale are all one answer to a caller:
    nothing is known about the tab. They are deliberately not told apart,
    because every one of them means the same thing for accounting, which is
    that this second cannot be credited to a task.
    """

    def __init__(self, path: pathlib.Path | str | None = None):
        self.path = pathlib.Path(path) if path is not None else ACTIVE_PATH

    def load(self) -> ActiveTab | None:
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        url = str(raw.get("url") or "").strip()
        if not url:
            return None
        try:
            seen = int(raw.get("seen_wall_ms"))
        except (TypeError, ValueError):
            return None
        return ActiveTab(url=url, seen_wall_ms=seen)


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


def config_path() -> pathlib.Path:
    """
    The file the user keeps their tasks in.

    The same path the command line reads, derived here rather than imported
    from cli.py, because the floating timer must not depend on the command
    line module to know where your own config lives.
    """
    home = os.environ.get("XDG_CONFIG_HOME")
    base = pathlib.Path(home) if home else pathlib.Path.home() / ".config"
    return base / "focus" / "allowlist.json"


def load_config(path: pathlib.Path | str | None = None) -> dict:
    """
    The whole config as it sits on disk, or an empty one. Never raises.

    load_day below turns the same file into the day's tasks. This hands
    back the raw mapping, for the parts of the config that are not tasks:
    at present the mirror map, which says which application stands for
    which page.
    """
    target = pathlib.Path(path) if path is not None else config_path()
    try:
        raw = json.loads(target.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def load_day(path: pathlib.Path | str | None = None) -> Day:
    """The day's tasks, or an empty day. Never raises."""
    target = pathlib.Path(path) if path is not None else config_path()
    try:
        return day_from_config(json.loads(target.read_text()))
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return Day()


def save_day(day: Day, path: pathlib.Path | str | None = None) -> None:
    """
    Put the day back into the user's file, keeping everything else in it.

    The file is hand written and holds more than the day: the apps to freeze,
    the pages a task mirrors, and whatever shape it was in before the tasks
    list existed. So this is a read, two keys replaced, and an atomic write,
    rather than a dump of what this process happens to know. Anything else
    would mean the first edit silently dropped the freeze list, which is the
    failure day_from_config's docstring warns about.

    It lives here rather than in cli.py because there are two editors now, the
    command line and the floating timer, and a second copy of this would be a
    second answer to "what does an edit keep". One writer, one answer. It is
    not a store class because there is no state to hold: DayCache above is the
    reader, and it notices a write by the file's modification time, so an edit
    from either editor shows up in the other on the next tick with nothing
    told to anybody.

    Mode 0600, the same as everything else of the user's that this program
    writes, and atomic for the same reason the session file is: a process
    killed mid write must leave the old file rather than half a new one.

    Raises OSError if the file cannot be written. Callers decide what to say
    about that, because a command prints to stderr and a window cannot.
    """
    target = pathlib.Path(path) if path is not None else config_path()
    stored = day.sanitized()
    merged = dict(load_config(target))
    merged["daily_minutes"] = stored.daily_minutes
    merged["tasks"] = [task.to_dict() for task in stored.tasks]
    write_atomically(target, json.dumps(merged, indent=2) + "\n", 0o600)


def choice_path() -> pathlib.Path:
    """Where the task you picked is remembered, beside your hours."""
    return state_dir() / "current.json"


class ChoiceStore:
    """
    The task you said you are on.

    Writable by anything running as you, which is the point: the command line
    sets it and the timer reads it. It is a single small value rather than a
    counter, so two writers cannot corrupt a total the way they could with the
    hours, and the last write simply wins.
    """

    def __init__(self, path: pathlib.Path | str | None = None):
        self.path = pathlib.Path(path) if path is not None else choice_path()

    def load(self) -> Chosen | None:
        try:
            return Chosen.from_dict(json.loads(self.path.read_text()))
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None

    def save(self, chosen: Chosen) -> None:
        write_atomically(
            self.path, json.dumps(chosen.to_dict(), indent=2, sort_keys=True) + "\n", 0o600
        )

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


class DayCache:
    """
    The day's tasks, re-read only when the file actually changes.

    The timer ticks four times a second while visible, and parsing the config
    that often to get the same answer would be wasteful for no gain. Keyed on
    the modification time rather than a timer, so an edit is picked up on the
    next tick instead of up to some interval later, and an unchanged file
    costs one stat.
    """

    def __init__(self, path: pathlib.Path | str | None = None):
        self.path = pathlib.Path(path) if path is not None else config_path()
        self._stamp: tuple[int, int] | None = None
        self._day = Day()
        self._loaded = False

    def get(self) -> Day:
        try:
            info = self.path.stat()
            stamp = (info.st_mtime_ns, info.st_size)
        except OSError:
            # Gone or unreadable. An empty day rather than the last one read,
            # because a deleted config means no tasks, and keeping the old
            # list would attribute time to tasks that are no longer set.
            self._stamp, self._day, self._loaded = None, Day(), True
            return self._day
        if not self._loaded or stamp != self._stamp:
            self._day = load_day(self.path)
            self._stamp = stamp
            self._loaded = True
        return self._day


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

    def all_records(self) -> tuple[Record, ...]:
        """
        Every session this machine remembers, oldest first.

        An accessor rather than letting a caller read the dict, because the
        dict is keyed by session start and nothing outside here should have
        to know that. The day by day chart wants a sequence and does its own
        bucketing, so this hands one over and keeps the key an implementation
        detail.
        """
        return tuple(sorted(self.records.values(), key=lambda record: record.start_wall_ms))

    def sample(
        self,
        session: Session | None,
        now_wall_ms: int,
        now_boot_ms: int,
        effort: Effort = Effort(),
        task: str = "",
        day: Day | None = None,
        active: ActiveTab | None = None,
        chosen: Chosen | None = None,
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
        snapshot = session.snapshot(effort.effective_ms) if session else None

        if session is None or snapshot is None:
            # Nothing running. Write out whatever the last session earned
            # before it is forgotten: the session file is cleared the moment a
            # plan finishes, so there is no later chance to notice.
            self._flush(now_wall_ms, force=True)
            self._previous = current
            today = today_so_far(self.records.values(), now_wall_ms)
            return Live(
                tracking=current is not None,
                working=current is not None and is_working(current.idle_ms, self.threshold_ms),
                studied=None,
                worked_today_ms=today[0],
                note=self._note,
                today_by_task=today[1],
                idle_ms=idle_ms,
            )

        key = int(session.start.wall_ms)
        record = self.records.get(key) or Record(start_wall_ms=key, task=task)
        if task and record.task != task:
            # replace() rather than rebuilding field by field. The hand written
            # version silently dropped whatever field was added to Record next,
            # which is exactly what happened the first time: it listed four
            # fields and the per task figures were lost on every rename.
            record = replace(record, task=task)
            self._dirty = True

        credited_to = self._credited_to(day, active, chosen, now_wall_ms)
        if current is not None and self._previous is not None and snapshot.kind.is_focus:
            # A span is attributed to the phase it ends in. At one sample a
            # second that misplaces at most a second either side of a phase
            # change, which is smaller than the thing being measured.
            worked, watched = credit_ms(self._previous, current, self.threshold_ms)
            if watched:
                record = record.plus(worked, watched, task=credited_to)
                self._dirty = True

        self.records[key] = record
        self._previous = current
        self._flush(now_wall_ms)

        today = today_so_far(self.records.values(), now_wall_ms)
        return Live(
            tracking=current is not None,
            working=current is not None and is_working(current.idle_ms, self.threshold_ms),
            studied=studied_for(record, effort.focus_wall_ms),
            worked_today_ms=today[0],
            note=self._note,
            today_by_task=today[1],
            chosen=credited_to,
            idle_ms=idle_ms,
        )

    def _credited_to(
        self,
        day: Day | None,
        active: ActiveTab | None,
        chosen: Chosen | None,
        now_wall_ms: int,
    ) -> str:
        """
        Which of the day's tasks this span counts towards, or nothing.

        A published browser tab wins while it is fresh, because it is direct
        evidence of the page in front of you. Your own choice is the base,
        used for everything a browser cannot see, which on Wayland is every
        other application including the Claude desktop app.

        A fresh tab that matches no task returns nothing rather than falling
        back to the choice. The browser only publishes while it has focus, so
        a fresh tab means you are looking at the browser, and if that page is
        on nobody's list then whatever you chose earlier is not what you are
        doing now.

        The time is still counted as worked in every one of these cases,
        because you were at the desk. It is simply not claimed by a task.
        Guessing here would be the one failure that makes every bar
        untrustworthy.
        """
        if day is None or not day.tasks:
            return ""
        if active is not None and active.fresh(now_wall_ms):
            found = day.task_for(active.url)
            return found.name if found is not None else ""
        picked = chosen_task(day, chosen, day_start_wall_ms(now_wall_ms))
        return picked.name if picked is not None else ""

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


def today_so_far(
    records, now_wall_ms: int
) -> tuple[int, tuple[tuple[str, int], ...]]:
    """
    Today's total worked time and its per task split, as one answer.

    One function returning both rather than two returning one each, because
    there were three places asking for this and one of them asked for only
    the total. The per task figures came back empty there, so the bars
    reported that nothing was tracking tasks while the file in front of them
    held the numbers. Returning the pair together means a caller cannot get
    half of it.
    """
    since = day_start_wall_ms(now_wall_ms)
    return (
        worked_since(records, since),
        tuple(sorted(worked_by_task_since(records, since).items())),
    )


def read_only_live(
    store: ActivityStore,
    session: Session | None,
    now_wall_ms: int,
    effort: Effort = Effort(),
    day: Day | None = None,
    chosen: Chosen | None = None,
) -> Live:
    """
    The same answer as a Tracker, for a process that must not write.

    focusctl uses this. Only one process may add up the time, and it is the
    floating timer, so everything else reads the file it keeps. Nothing here can double count because nothing here counts.
    """
    records = store.load()
    worked_today, by_task = today_so_far(records, now_wall_ms)
    picked = chosen_task(day, chosen, day_start_wall_ms(now_wall_ms)) if day else None
    current = picked.name if picked is not None else ""
    if session is None:
        return Live(
            tracking=False, working=False, studied=None,
            worked_today_ms=worked_today, today_by_task=by_task, chosen=current,
        )
    record = record_for(records, int(session.start.wall_ms))
    return Live(
        tracking=record is not None,
        working=False,
        studied=studied_for(record, effort.focus_wall_ms),
        worked_today_ms=worked_today,
        today_by_task=by_task,
        chosen=current,
    )
