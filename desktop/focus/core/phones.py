"""
What the window says about the phones it has let in.

Pure: figures in, the line under a name out. Here rather than in the
window because it is the part with judgement in it, and because a rule
about what "just now" means should be answerable without a display.
"""

from __future__ import annotations

MINUTE_MS = 60_000
HOUR_MS = 60 * MINUTE_MS
DAY_MS = 24 * HOUR_MS

#: Under this, a phone is here rather than last seen at a time. The daemon
#: hears from a paired phone every few seconds while anything is running,
#: so a gap shorter than this is a phone that is plainly present.
NOW_MS = 90_000


def describe_seen(last_seen_wall_ms: int, now_wall_ms: int, reach: str = "") -> str:
    """
    When a phone was last heard from, and how, as one line.

    Never heard from reads as "not since it was added" rather than as a
    length of time, because zero is not a time and "56 years ago" is what
    happens when it is treated as one.

    A clock that has gone backwards, which happens when the laptop wakes
    with a stale clock or the phone's and this one's disagree, reads as
    now. The alternative is a negative age printed as a huge positive one.
    """
    where = f" {reach}" if reach else ""
    if last_seen_wall_ms <= 0:
        return "not seen since it was added"
    gap = max(0, now_wall_ms - last_seen_wall_ms)
    if gap < NOW_MS:
        return f"here now{where}"
    if gap < HOUR_MS:
        return f"{gap // MINUTE_MS} min ago{where}"
    if gap < DAY_MS:
        hours = gap // HOUR_MS
        return f"{hours} hour{'s' if hours != 1 else ''} ago{where}"
    days = gap // DAY_MS
    return f"{days} day{'s' if days != 1 else ''} ago{where}"


def code_line(code: str, left_ms: int) -> str:
    """
    The code and how long it has, or empty once it has none.

    Empty rather than "expired", because the window hides the row: a code
    that cannot be used is not information, it is a thing to clear away.
    """
    if not code or left_ms <= 0:
        return ""
    seconds = (left_ms + 999) // 1000
    return f"{code}   {seconds // 60}:{seconds % 60:02d} left"


def summary(count: int) -> str:
    """The heading, which says the number so an empty list is not a blank."""
    if count == 0:
        return "No phones yet"
    return "1 phone" if count == 1 else f"{count} phones"
