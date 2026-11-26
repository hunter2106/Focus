"""
Pure formatting, mirroring android/.../core/Format.kt.

The two sides show the same session, so they should read the same way. This is
a deliberate mirror: if you change one, change the other in the same commit.

The rounding is the part worth copying rather than reinventing. A countdown
rounds up to the next second, so a phase that has just begun shows its full
length instead of one second less. Rounding down means a 25 minute phase reads
24:59 for its first second, which looks like a bug to anyone watching it start.
"""

from __future__ import annotations

from .plan import MINUTE_MS


def format_clock(ms: int) -> str:
    """Milliseconds as a countdown: 9:05, or 1:02:30 once there is an hour."""
    total_seconds = (max(0, int(ms)) + 999) // 1000
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_span(ms: int) -> str:
    """A plan length in words: 25 min, or 1 h 55 min."""
    total_minutes = max(0, int(ms)) // MINUTE_MS
    hours = total_minutes // 60
    minutes = total_minutes % 60
    if hours > 0 and minutes > 0:
        return f"{hours} h {minutes} min"
    if hours > 0:
        return f"{hours} h"
    return f"{minutes} min"


def format_time_of_day(wall_ms: int) -> str:
    """
    A wall clock time, as 24 hour HH:MM, in whatever zone the machine is in.

    Takes the milliseconds rather than reading a clock, so this file stays a
    function over values and a test can pin a time without pretending to be
    in a particular minute of a particular day.
    """
    import datetime

    return datetime.datetime.fromtimestamp(max(0, int(wall_ms)) / 1000).strftime("%H:%M")
