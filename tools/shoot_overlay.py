#!/usr/bin/env python3
"""
Render the floating timer to a PNG, at whatever scale is asked for.

Why this exists rather than a screen capture: xwd grabs a rectangle of the
screen, so it also grabs whatever is on top of that rectangle. Every attempt
at capturing this window caught a tooltip following the pointer, and cropping
the tooltip off cut the figures off with it. It also only ever gives one
device pixel per logical pixel, which is a blurry image on any modern display.

This draws the real widget tree into a cairo surface at 2x instead. No
tooltip, no cursor, no compositor, nothing cropped, and text rendered at the
scale it is saved at rather than scaled up afterwards.

    python3 tools/shoot_overlay.py docs/img/laptop-timer.png --scale 2

The session it shows is built here rather than read from the machine, so the
picture is the same every time it is run and contains nobody's real figures
beyond the task names already in the repository's own example day.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

# Before anything imports gi: keep this out of the user's own state directory.
_HOME = tempfile.mkdtemp(prefix="focus-shot-")
os.environ["HOME"] = _HOME
os.environ["XDG_STATE_HOME"] = str(pathlib.Path(_HOME) / "state")
os.environ["XDG_CONFIG_HOME"] = str(pathlib.Path(_HOME) / "config")

import cairo  # noqa: E402

from focus import overlay as overlay_module  # noqa: E402
from focus.core.activity import Live, Studied  # noqa: E402
from focus.core.display import (  # noqa: E402
    bars_for,
    overlay_state,
    segments_for,
    studied_badge,
)
from focus.core.plan import FocusSettings, MINUTE_MS, Session, SessionStart  # noqa: E402
from focus.core.tasks import Chosen, Day, Task  # noqa: E402
from focus.store import SessionStore  # noqa: E402

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

START_WALL_MS = 1_700_000_000_000
BLOCKING = ("discord", "telegram-desktop", "slack", "vlc")


def example_day() -> Day:
    return Day(
        tasks=(
            Task(name="DSA: segment trees and range queries", minutes=180),
            Task(name="Study"),
            Task(name="Job"),
        ),
        daily_minutes=360,
    )


def build(window, effort_ms: int, focus_wall_ms: int, worked_ms: int,
          watched_ms: int, today_ms: int) -> None:
    """Put one believable instant of a session on the window."""
    session = Session(
        FocusSettings(focus_minutes=25, focus_blocks_per_set=4, sets=1),
        SessionStart(wall_ms=START_WALL_MS, boot_ms=1_000_000),
    )
    now = START_WALL_MS + focus_wall_ms
    day = example_day()
    live = Live(
        tracking=True,
        working=True,
        studied=Studied(
            worked_ms=worked_ms,
            watched_ms=watched_ms,
            # The wall clock the focus blocks have taken, which is what the
            # share is measured against now that a block is earned. It has to
            # be larger than worked_ms or the window draws a share above one
            # hundred per cent, which is the figure this whole change exists
            # to make impossible.
            focus_elapsed_ms=focus_wall_ms,
        ),
        worked_today_ms=today_ms,
        today_by_task=((day.tasks[0].name, today_ms),),
        chosen=day.tasks[0].name,
    )
    # The same order and the same calls the live tick makes, so what this
    # draws cannot drift from what the window really shows. See Overlay.tick.
    state = overlay_state(session, effort_ms, now, BLOCKING)
    board = bars_for(day, live)
    window.apply(state)
    window.apply_segments(segments_for(session, effort_ms))
    window.apply_badge(studied_badge(live))
    window.apply_day(board.day)
    window.apply_desk(board.desk)
    window.apply_tasks(board)
    window.apply_holding(state)
    window.apply_controls(session, now, 1_000_000 + focus_wall_ms)
    # The picker reads the day off disk, so write one into the temporary
    # config rather than letting it say there are no tasks under a window
    # that is full of task bars.
    config = pathlib.Path(window.days.path)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({
        "daily_minutes": day.daily_minutes,
        "freeze": list(BLOCKING),
        "tasks": [task.to_dict() for task in day.tasks],
    }, indent=2))
    window.choices.save(Chosen(name=day.tasks[0].name, set_wall_ms=START_WALL_MS))
    window.refresh_tasks()


def shoot(path: pathlib.Path, scale: int, collapsed: bool) -> None:
    store = SessionStore(pathlib.Path(_HOME) / "session.json")
    window = overlay_module.Overlay(store)
    # One believable instant: seven minutes of a twenty five minute block
    # earned, which took eleven minutes of clock, and a couple of hours on the
    # day so far.
    build(
        window,
        effort_ms=7 * MINUTE_MS + 12_000,
        focus_wall_ms=11 * MINUTE_MS + 20_000,
        worked_ms=8 * MINUTE_MS + 30_000,
        watched_ms=10 * MINUTE_MS + 40_000,
        today_ms=2 * 60 * MINUTE_MS + 14 * MINUTE_MS,
    )

    # Folded by default, which is how the timer sits while you work: the
    # clock, the blocks and the bars, with the settings and the task picker
    # put away. The expanded panel is twice the height and is the part you
    # touch once at the start of a session.
    window.set_collapsed(collapsed)
    while Gtk.events_pending():
        Gtk.main_iteration()

    child = window.get_child()
    window.remove(child)
    off = Gtk.OffscreenWindow()
    off.add(child)
    off.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()

    allocation = child.get_allocation()
    width, height = allocation.width, allocation.height
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * scale, height * scale)
    context = cairo.Context(surface)
    context.scale(scale, scale)
    child.draw(context)
    surface.write_to_png(str(path))
    print(f"wrote {path} at {width * scale}x{height * scale} ({scale}x)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=pathlib.Path)
    parser.add_argument("--scale", type=int, default=2)
    parser.add_argument(
        "--expanded", action="store_true",
        help="show the settings panel and the task picker as well",
    )
    args = parser.parse_args()
    args.path.parent.mkdir(parents=True, exist_ok=True)
    shoot(args.path, max(1, args.scale), collapsed=not args.expanded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
