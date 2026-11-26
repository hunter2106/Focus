"""
Turning a session into bytes and back, as pure functions.

What is stored is the whole session: the plan, when it started, and the
allowlist as it was at that moment. The allowlist is part of the session
rather than something read from a file each time, which is what makes "decided
once, at the start" literal instead of a convention someone could forget. A
file the daemon re-read every tick would be a file you could edit mid session.

decode() never raises and never guesses. Anything it cannot read in full
becomes None, because a half understood session is worse than no session: it
would hold the wrong apps, or hold them at the wrong time, and look like the
daemon working.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .allowlist import Allowlist
from .tasks import Day
from .plan import FocusSettings, Session, SessionStart

VERSION = 1


@dataclass(frozen=True)
class StoredState:
    session: Session
    allowlist: Allowlist

    #: The day's tasks as they were when the session started, so the phone
    #: and the timer agree about them without either re-reading a file the
    #: user can edit mid session. The same reasoning the allowlist already
    #: follows: decided once, at the start, literally rather than by
    #: convention.
    day: Day = field(default_factory=Day)


def encode(state: StoredState) -> dict:
    return {
        "version": VERSION,
        "settings": state.session.settings.to_dict(),
        "start": {
            "wall_ms": int(state.session.start.wall_ms),
            "boot_ms": int(state.session.start.boot_ms),
        },
        "allowlist": state.allowlist.to_dict(),
        "day": state.day.to_dict(),
    }


def decode(raw: Any) -> StoredState | None:
    """The stored session, or None if it cannot be read in full."""
    if not isinstance(raw, Mapping):
        return None
    if raw.get("version") != VERSION:
        return None

    start = raw.get("start")
    if not isinstance(start, Mapping):
        return None
    try:
        wall_ms = int(start["wall_ms"])
        boot_ms = int(start["boot_ms"])
    except (KeyError, TypeError, ValueError):
        return None

    settings_raw = raw.get("settings")
    if not isinstance(settings_raw, Mapping):
        return None
    try:
        settings = FocusSettings.from_dict(settings_raw)
    except (TypeError, ValueError):
        return None

    allowlist_raw = raw.get("allowlist")
    if not isinstance(allowlist_raw, Mapping):
        return None
    try:
        allowlist = Allowlist.from_dict(allowlist_raw)
    except (TypeError, ValueError):
        return None

    # Absent in every file written before the day existed, and Day.from_dict
    # never raises, so an older session reads as a session with no tasks
    # rather than as no session at all. That is why there is no version bump:
    # refusing to read yesterday's session would stop the daemon enforcing it.
    return StoredState(
        session=Session(settings=settings, start=SessionStart(wall_ms=wall_ms, boot_ms=boot_ms)),
        allowlist=allowlist,
        day=Day.from_dict(raw.get("day")),
    )
