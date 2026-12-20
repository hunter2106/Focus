"""
The floating timer: a small window pinned above everything else.

Why it forces itself onto X11. Wayland deliberately gives applications no
control over stacking: there is no way for a client to ask to be on top, and
the protocol that would allow it, wlr-layer-shell, is a wlroots extension that
Mutter does not implement. An X11 client under XWayland can still set
_NET_WM_STATE_ABOVE, and Mutter honours it, which was checked on this machine
before any of this was written: the atom comes back in _NET_WM_STATE, and that
property is set by the window manager rather than by the client, so its
presence means the request was accepted rather than merely made.

That also pins the toolkit. GTK4 removed window stacking entirely, so
set_keep_above does not exist there, and this is GTK3.

The window decides nothing. What to show is core/display.py, which is pure and
tested, so the window and focusctl cannot disagree about the time remaining
because neither of them works it out.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import secrets
import threading
import time
import urllib.parse
import urllib.error

# Before gi, and before anything else of ours that might reach it. The two
# settings in there are useless a moment late, and both were two lines here
# until the suite proved that details.py can open a display first. See
# focus/x11.py.
from . import x11  # noqa: E402,F401

import gi  # noqa: E402

# Both namespaces have to be pinned. Requiring only Gtk lets the Gdk import
# resolve to the newest installed, which is 4.0 here, and the two cannot be
# loaded in one process.
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gdk, Gtk, Pango  # noqa: E402

from . import entry  # noqa: E402
from .core.display import (  # noqa: E402
    ACCENT_BREAK,
    ACCENT_FOCUS,
    BAR_UNKNOWN,
    SEGMENT_CURRENT,
    SEGMENT_DONE,
    SEGMENT_MIN_WIDTH,
    Badge,
    OverlayState,
    SegmentBoard,
    bars_for,
    controls_for,
    overlay_state,
    segment_widths,
    segments_for,
    studied_badge,
    tick_interval,
)
from .core.geometry import Drag, Rect, clamp_to_monitors  # noqa: E402
from .core.plan import MINUTE_MS, FocusSettings  # noqa: E402
from .core.tasks import (  # noqa: E402
    CHOICE_NONE,
    CHOICE_NOTHING,
    CHOICE_TASK,
    DAILY_RANGE,
    Chosen,
    adopt_choice,
    choice_state,
    chosen_task,
)
from .core.format import format_span  # noqa: E402
from .core.target import (  # noqa: E402
    CUSTOM_RANGE,
    PRESET_MINUTES,
    plan_for_target,
    preset_label,
)
from .bridge import CableBridge  # noqa: E402
from .core.mirror import read_mirror_map
from .core.pairing import DIGITS  # noqa: E402
from .core.phones import code_line, describe_seen, summary  # noqa: E402
from .reporting import (  # noqa: E402
    DEVICES_URL,
    LOCK_URL,
    PAIR_OPEN_URL,
    HistoryReporter,
    ProgressReporter,
    ask,
    post,
)
from .watching import FocusUnavailable, FocusWatcher  # noqa: E402
from .single import (  # noqa: E402
    OVERLAY_INSTANCE,
    answer_knocks,
    claim,
    held_socket,
    knock,
)
from .daemon import now_boot_ms, now_wall_ms  # noqa: E402
from .boot import boot_id  # noqa: E402
from .effortread import (  # noqa: E402
    clock_now,
    drawn_from,
    effective_now,
    effort_from,
    effort_now,
)
from .store import EffectiveStore, SessionStore  # noqa: E402
from .tracking import (  # noqa: E402
    ActiveStore,
    ActivityStore,
    ChoiceStore,
    DayCache,
    config_path,
    load_config,
    day_start_wall_ms,
    save_day,
    state_dir,
    Tracker,
    read_only_live,
)
from .trouble import Troubles  # noqa: E402

# Sets WM_CLASS, which is what everything else on the desktop uses to name a
# window. Without it the class is taken from the script and reads overlay.py.
GLib.set_prgname("focus-overlay")
GLib.set_application_name("Focus timer")
Gdk.set_program_class("Focus")

def position_path() -> pathlib.Path:
    """
    Where the window remembers how it was left, beside the task list.

    A function rather than a constant computed from Path.home() at import
    time. The constant was read once when the module loaded, so it ignored
    XDG_CONFIG_HOME and, worse, no test could point it anywhere else: a test
    asserting the panel starts open read the developer's own saved state and
    went red the day he folded the panel. That is the failure isolation.py
    was written about, and a module level constant is how it got back in.
    """
    return config_path().with_name("overlay.json")

#: The card's glow, as one pair of numbers.
#:
#: A box-shadow reaches blur + spread beyond the border box. If the window
#: does not leave at least that much room around the card, the compositor
#: clips the blur at a straight line and the soft glow gets four hard corners
#: and four hard edges, which is exactly what it is there not to look like.
#: The margin is derived from these rather than typed again beside them, so
#: the two cannot drift apart: that is how it broke, with an 18px glow inside
#: an 8px margin.
GLOW_BLUR = 16
GLOW_SPREAD = 2
GLOW_ROOM = GLOW_BLUR + GLOW_SPREAD

_STYLE = """
/*
 * Dark, but coloured by what is happening, so it reads at a glance from
 * across the room rather than needing to be looked at. The whole card takes
 * the phase's hue: a tinted background, a coloured border and a soft glow of
 * the same colour, with the digits brightest.
 *
 * Three palettes rather than one accent on a progress bar. A 3px bar is the
 * least visible part of a small window, and tinting only that meant the thing
 * looked identical whether it was holding your apps or not.
 */
.focus-overlay {
  border-radius: 14px;
  border: 2px solid rgba(255, 255, 255, 0.10);
  background-image: linear-gradient(to bottom, #232329, #16161a);
  /*
   * Padding, not margin. The margins on this widget push the card away from
   * the window edge, which is what leaves room for the glow; they do nothing
   * at all for the space between the border and the text inside it. Without
   * this every label sat hard against the 2px border, and the longest of
   * them pushed the card wider than the window and spilled out of the
   * bottom of it.
   */
  padding: 10px 14px 8px 14px;
}
.card-focus {
  border-color: rgba(249, 115, 22, 0.55);
  background-image: linear-gradient(to bottom, #2e1d10, #17151a);
  box-shadow: 0 0 @GLOW@ rgba(249, 115, 22, 0.22);
}
.card-break {
  border-color: rgba(34, 197, 94, 0.55);
  background-image: linear-gradient(to bottom, #11291b, #15181a);
  box-shadow: 0 0 @GLOW@ rgba(34, 197, 94, 0.20);
}
.card-idle {
  border-color: rgba(255, 255, 255, 0.14);
  background-image: linear-gradient(to bottom, #232329, #16161a);
}

.focus-clock {
  font-family: monospace;
  font-size: 34px;
  font-weight: bold;
  color: #fafafa;
}
.clock-focus { color: #fdba74; }
.clock-break { color: #86efac; }
.clock-idle  { color: rgba(250, 250, 250, 0.68); }

/* "Ready" is a word rather than a countdown, and at this size in monospace it
   is wider than the window. Shrinking only that case keeps the digits large,
   which is what the thing is for. */
.focus-idle { font-size: 15px; font-family: inherit; letter-spacing: 0.04em; }

.focus-label { font-size: 13px; font-weight: bold; letter-spacing: 0.08em; }
.label-focus { color: #fb923c; }
.label-break { color: #4ade80; }
.label-idle  { color: rgba(250, 250, 250, 0.45); }

.focus-detail { font-size: 11px; color: rgba(250, 250, 250, 0.40); }

/*
 * The tracked time, and whether it is counting right now. A filled dot while
 * your last input was recent enough to count, hollow once it was not, so the
 * one thing that is easy to get wrong about this feature, whether a pause is
 * being counted, is visible without hovering or opening anything.
 */
.focus-studied { font-size: 12px; font-weight: bold; letter-spacing: 0.04em; }
.studied-working { color: #4ade80; }
.studied-resting { color: rgba(250, 250, 250, 0.35); }
.studied-off     { color: rgba(250, 250, 250, 0.28); }

/*
 * The day's total, under the phase bar and thinner than it.
 *
 * Two bars on a timer this small needs justifying. They measure different
 * things and you want both at a glance: the thick one is how far through this
 * block you are, the thin one is how much of the day's hours you have done.
 * The thin one is the only figure here that does not reset when a session
 * ends, which is the whole point of a daily target.
 */
/* The day's strip is drawn by the same rules as a task's; only its state
   class differs, and that lives with the others above. */

/*
 * One bar per task, under the day's. Named states rather than colours in the
 * pure code, so this file owns the palette: blue for where the time is going
 * right now, green for finished, amber for the one you ought to be on, grey
 * for the rest, and washed out for a figure nothing is reporting, which must
 * never look like a real zero.
 */
.focus-task-label { font-size: 11px; color: rgba(250, 250, 250, 0.75); }
.focus-task-figure { font-size: 11px; color: rgba(250, 250, 250, 0.55); }
.focus-pct { font-size: 10px; color: rgba(250, 250, 250, 0.65); }
.focus-pct-left { font-size: 10px; color: rgba(250, 250, 250, 0.40); }
progressbar.focus-strip trough, progressbar.focus-strip progress { min-height: 7px; }
progressbar.bar-day progress     { background-color: #4ade80; }
progressbar.bar-desk progress    { background-color: #a78bfa; }
progressbar.bar-current progress { background-color: #38bdf8; }
progressbar.bar-done progress    { background-color: #22c55e; }
progressbar.bar-next progress    { background-color: #f59e0b; }
progressbar.bar-open progress    { background-color: rgba(250, 250, 250, 0.35); }
progressbar.bar-unknown progress { background-color: rgba(250, 250, 250, 0.15); }
progressbar.bar-starved progress { background-color: rgba(250, 250, 250, 0.08); }
.focus-task-starved { color: #f87171; }
button.focus-step {
  min-width: 20px; min-height: 18px; padding: 0 2px;
  color: rgba(250, 250, 250, 0.75);
}
button.focus-step:hover { color: #fafafa; }

.focus-holding { font-size: 10px; color: rgba(250, 250, 250, 0.45); }
/* An unlocked browser window is the one thing here that makes the
   blocking weaker, so it is the one line that is allowed to be loud. */
.focus-unlocked { font-size: 10px; color: #fbbf24; }
.focus-note { font-size: 10px; color: rgba(250, 250, 250, 0.55); }
.focus-settings-label { font-size: 11px; color: rgba(250, 250, 250, 0.8); }
/* The letter in a ring, the same shape the phone and the page use. */
.focus-initial { font-size: 11px; font-weight: 700; color: rgba(250, 250, 250, 0.92);
                 background: rgba(255, 255, 255, 0.12); border-radius: 999px;
                 padding: 3px 8px; }
/* The code is typed into a phone held in the other hand, so it is the one
   label here that is sized to be read rather than to fit. */
.focus-code { font-family: monospace; font-size: 20px; font-weight: bold;
              letter-spacing: 0.12em; color: #fafafa; }
.focus-phone-name { font-size: 11px; color: rgba(250, 250, 250, 0.85); }
.focus-phone-seen { font-size: 10px; color: rgba(250, 250, 250, 0.45); }
/* After the label rule, and more specific than it, or the label's own
   colour wins and the warning is drawn in the ordinary grey. */
label.focus-division-starved { color: #f87171; }
.focus-settings button { font-size: 11px; padding: 1px 6px; }
.focus-sep { background: rgba(255, 255, 255, 0.12); min-height: 1px; }
/* Between one task and the next, inside the section the stronger rule
   already fenced off. A third of the strength, because a divider as
   loud as the one around the group would say the tasks are five groups
   rather than five rows of one. */
.focus-sep-faint { background: rgba(255, 255, 255, 0.04); min-height: 1px; }

.focus-control {
  background: rgba(255, 255, 255, 0.08);
  border: none;
  border-radius: 8px;
  color: #fafafa;
  font-size: 13px;
  padding: 2px 6px;
  min-height: 22px;
  min-width: 30px;
}
.focus-control:hover { background: rgba(255, 255, 255, 0.18); }
.focus-control:disabled { color: rgba(250, 250, 250, 0.25); }

progressbar trough { min-height: 7px; background-color: rgba(255, 255, 255, 0.08); }
progressbar progress { min-height: 7px; border-radius: 2px; }
.accent-focus progress { background-color: #f97316; }
.accent-break progress { background-color: #22c55e; }
.accent-idle progress  { background-color: rgba(255, 255, 255, 0.18); }

/*
 * The block strip's caption, and the fold control under it. Both are quiet
 * on purpose: the blocks themselves are the thing to look at, and a caption
 * competing with them for attention would make the strip harder to read
 * rather than easier.
 */
.focus-segment-caption {
  font-size: 10px;
  color: rgba(250, 250, 250, 0.62);
  margin-top: 3px;
  letter-spacing: 0.3px;
}

.focus-fold {
  font-size: 10px;
  color: rgba(250, 250, 250, 0.55);
  padding: 2px 4px;
  margin-top: 4px;
  min-height: 0;
}
.focus-fold:hover { color: #fafafa; }

/*
 * Why the start button is refused. Amber rather than red: nothing is wrong,
 * the app is asking for something.
 */
.focus-blocked {
  font-size: 10px;
  color: #fcd34d;
  margin-top: 2px;
}

/*
 * The close button, in the top right corner like every other window's.
 *
 * Round, quiet until the pointer is on it, and no red: GNOME's own close
 * button does not turn red, and a timer that flashed a warning colour at
 * the one control you press when you are finished would be reading more
 * into it than there is.
 */
.focus-close {
  background: transparent;
  border: none;
  border-radius: 50%;
  padding: 0;
  margin: 0;
  min-width: 22px;
  min-height: 22px;
  color: rgba(250, 250, 250, 0.55);
}
.focus-close:hover {
  background: rgba(255, 255, 255, 0.16);
  color: #fafafa;
}
.focus-close:active { background: rgba(255, 255, 255, 0.26); }

/*
 * The task picker, one row each. Full width and left aligned, so it reads as
 * a list of things to choose rather than as a row of buttons; the selected
 * one is filled, because with a session refusing to start until one is
 * picked, "which is on" has to be answerable at a glance.
 */
.focus-task-pick {
  padding: 3px 6px;
  min-height: 0;
  border-radius: 6px;
}
.focus-task-pick:checked {
  background-image: none;
  background-color: rgba(249, 115, 22, 0.22);
}
.focus-pick-marker {
  font-size: 10px;
  color: rgba(250, 250, 250, 0.40);
  min-width: 14px;
}
.focus-task-pick:checked .focus-pick-marker { color: #fdba74; }
.focus-pick-name {
  font-size: 11px;
  color: rgba(250, 250, 250, 0.80);
}
.focus-task-pick:checked .focus-pick-name { color: #fafafa; }
.focus-pick-figure {
  font-size: 10px;
  color: rgba(250, 250, 250, 0.45);
}
"""

STYLE = _STYLE.replace("@GLOW@", f"{GLOW_BLUR}px {GLOW_SPREAD}px").encode()


def _load_layout() -> dict:
    """Whatever was saved about the window last time. Never raises."""
    try:
        raw = json.loads(position_path().read_text())
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _load_position() -> tuple[int, int] | None:
    raw = _load_layout()
    try:
        return int(raw["x"]), int(raw["y"])
    except (ValueError, KeyError, TypeError):
        return None


def _load_collapsed() -> bool:
    """Whether the settings panel was folded away when the window last closed."""
    return bool(_load_layout().get("collapsed", False))


def _save_layout(x: int, y: int, collapsed: bool) -> None:
    """
    Position and fold state together, in one file.

    One file and one write, because they are both "how the window was left"
    and saving them separately would mean two writers racing over the same
    path, with the loser silently dropping the other's field.
    """
    try:
        path = position_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"x": int(x), "y": int(y), "collapsed": bool(collapsed)}) + "\n"
        )
    except OSError:
        pass


#: How wide the card is, in pixels. Fixed so the window does not move under
#: the pointer when a figure gains a digit.
CARD_WIDTH = 320

#: How much text a wrapped label may claim before it wraps. In characters
#: because that is the unit GTK measures a label's natural width in.
#: The close button, square and the size of a titlebar one. The spacer on
#: the other side of the title matches it, so the title stays centred.
CLOSE_SIZE = 22

#: The desktop's own close icon, so this reads as a close button rather than
#: as a cross someone typed. Falls back to the character if the theme has
#: none, because a missing icon renders as a broken image.
CLOSE_ICON = "window-close-symbolic"

NOTE_WIDTH_CHARS = 38


BAR_CLASSES = ("bar-day", "bar-desk", "bar-current", "bar-done", "bar-next", "bar-open",
               "bar-unknown", "bar-starved")

#: How much one press of a task's plus or minus is worth.
#:
#: A quarter of an hour, because the figures it moves are hours. One minute a
#: press would mean ninety presses to give a task an hour and a half, and
#: nobody plans a day to the minute. Typing an exact figure is what focusctl
#: allot is for.
TASK_STEP_MINUTES = 15


def hairline(top: int = 6, bottom: int = 4, faint: bool = False) -> Gtk.Box:
    """
    A faint rule between two groups of figures.

    The window had five bars, a badge, a note and a held list stacked edge to
    edge with nothing saying where one idea stopped and the next began, which
    read as one block of numbers. The rule is barely there on purpose: it has
    to separate without becoming another thing to look at.

    faint is the one inside a group, between one task and the next. It has to
    be weaker than the rule around the group or the hierarchy inverts: equal
    rules everywhere would make the five tasks read as five sections and the
    three sections as nothing in particular.
    """
    line = Gtk.Box()
    line.get_style_context().add_class("focus-sep-faint" if faint else "focus-sep")
    line.set_margin_top(top)
    line.set_margin_bottom(bottom)
    return line


class BarStrip:
    """
    One task's label and bar, reused rather than rebuilt.

    Rebuilding the widgets every tick would flicker and would drop the
    pointer mid drag, so a strip is created when the task list changes and
    only its text, fraction and state class move after that.
    """

    def __init__(self):
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Three rows. The name and the figure ran together on one line once,
        # ellipsized into "DSA: segment trees and range queries of 6 h, not
        # re...", so the only part that changes was the part cut off. Now the
        # name shrinks and nothing else does.
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.label = Gtk.Label(xalign=0)
        self.label.get_style_context().add_class("focus-task-label")
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        # An ellipsized label still asks for its full natural width unless it
        # is capped, and the task names are long.
        self.label.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.figure = Gtk.Label(xalign=1)
        self.figure.get_style_context().add_class("focus-task-figure")
        top.pack_start(self.label, True, True, 0)
        top.pack_end(self.figure, False, False, 0)

        # The bar, with how much is done on its left and how long is left on
        # its right. Two lines a bar rather than three.
        #
        # The third line was the time remaining on its own, and the right
        # hand figure was the percentage remaining. Four figures for two
        # facts: "2 min / 6 h" and "0.81%" are one fact in two units, and
        # "99.19%" and "5 h 57 min left" are the other in two units. Five
        # bars at three lines each, with nothing between them, is what made
        # the window unreadable.
        #
        # The percentage remaining is the one that goes, because the bar
        # already draws it: the empty part of the trough is 99.19% of it. The
        # time remaining stays, because a figure of time left is what you
        # act on and no bar can show it.
        middle = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        middle.set_margin_top(2)
        self.done = Gtk.Label(xalign=0)
        self.done.get_style_context().add_class("focus-pct")
        # Fixed widths on both sides, so every bar starts and ends at the
        # same place however long its figures are. Bars of different lengths
        # cannot be compared at a glance, which is the only thing a column of
        # bars is for.
        self.done.set_width_chars(6)
        self.remaining = Gtk.Label(xalign=1)
        self.remaining.get_style_context().add_class("focus-pct-left")
        self.remaining.set_width_chars(13)
        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        self.bar.set_valign(Gtk.Align.CENTER)
        self.bar.get_style_context().add_class("focus-strip")
        middle.pack_start(self.done, False, False, 0)
        middle.pack_start(self.bar, True, True, 0)
        middle.pack_end(self.remaining, False, False, 0)
        # Kept, because a task with no time in the day has no percentage and
        # no bar to draw: nothing divided by nothing. The whole row goes
        # rather than drawing an empty trough, which reads as "none of it
        # done" when the truth is "there was never any of it to do".
        self.middle = middle

        self.box.pack_start(top, False, False, 0)
        self.box.pack_start(middle, False, False, 0)
        # Air under each bar. They were stacked edge to edge, so five of them
        # read as one block of figures rather than as five things.
        self.box.set_margin_bottom(5)
        self._state = ""

    def apply(self, row) -> None:
        self.label.set_text(row.label)
        self.label.set_tooltip_text(row.label)
        self.figure.set_text(row.detail)
        self.done.set_text(row.done_percent)
        self.remaining.set_text(row.remaining)
        self.bar.set_fraction(max(0.0, min(1.0, row.fraction)))
        self.middle.set_visible(row.shows_percent)
        self.middle.set_no_show_all(not row.shows_percent)
        figure_style = self.figure.get_style_context()
        if row.shows_percent:
            figure_style.remove_class("focus-task-starved")
        else:
            figure_style.add_class("focus-task-starved")
        wanted = f"bar-{row.state}"
        if wanted != self._state:
            # Swapped, not added. A bar that had been every state would
            # otherwise be wearing all of their colours at once.
            context = self.bar.get_style_context()
            for name in BAR_CLASSES:
                context.remove_class(name)
            context.add_class(wanted)
            self._state = wanted

    def show(self) -> None:
        self.box.show_all()


#: The colour of one block, by what it is and how far through it you are.
#:
#: Focus blocks carry the orange the rest of the card uses in a focus phase
#: and breaks carry the green, so the strip reads the same way as everything
#: above it. A block not yet reached is barely there, which is what makes a
#: finished one feel like something.
SEGMENT_COLOURS = {
    ("focus", SEGMENT_DONE): (0.98, 0.45, 0.09, 0.95),
    ("focus", SEGMENT_CURRENT): (0.99, 0.73, 0.45, 1.0),
    ("focus", "todo"): (1.0, 1.0, 1.0, 0.10),
    ("break", SEGMENT_DONE): (0.13, 0.77, 0.37, 0.75),
    ("break", SEGMENT_CURRENT): (0.53, 0.94, 0.68, 1.0),
    ("break", "todo"): (1.0, 1.0, 1.0, 0.07),
}

#: How tall the strip is, and the gap between blocks, in pixels.
SEGMENT_HEIGHT = 16
SEGMENT_GAP = 3
SEGMENT_RADIUS = 3.0


def _rounded(context, x: float, y: float, width: float, height: float, radius: float) -> None:
    """A rounded rectangle path. Degenerates to a plain one when too narrow."""
    import math

    radius = max(0.0, min(radius, width / 2, height / 2))
    if radius <= 0.5:
        context.rectangle(x, y, width, height)
        return
    context.new_sub_path()
    context.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    context.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    context.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    context.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
    context.close_path()


class SegmentStrip:
    """
    The plan drawn as blocks, widths proportional to their minutes.

    Drawn with cairo rather than assembled from widgets. Seven progress bars
    in a box would each bring their own padding and minimum size, and getting
    a five minute break to render as a thin sliver beside a twenty five
    minute block is a thing you can only ask for in pixels.

    What it decides: nothing. core/display.py works out which block is which
    and how far through the current one you are, and this paints it.
    """

    def __init__(self):
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(-1, SEGMENT_HEIGHT)
        self.area.connect("draw", self._on_draw)
        self.caption = Gtk.Label(xalign=0)
        self.caption.get_style_context().add_class("focus-segment-caption")
        self.box.set_margin_top(4)
        self.box.pack_start(self.area, False, False, 0)
        self.box.pack_start(self.caption, False, False, 0)
        self._board = SegmentBoard()

    def apply(self, board: SegmentBoard) -> None:
        self._board = board
        self.caption.set_text(board.caption)
        self.box.set_visible(board.any)
        self.caption.set_visible(bool(board.caption))
        if board.any:
            self.area.queue_draw()

    def show(self) -> None:
        self.box.show_all()

    def _on_draw(self, widget, context) -> bool:
        board = self._board
        if not board.any:
            return False

        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        count = len(board.segments)
        gaps = SEGMENT_GAP * (count - 1)
        usable = max(1.0, width - gaps)

        # The arithmetic is in core/display.py, with the phone's copy tested
        # against the same fixture. A strip that is a picture of the plan has
        # to be the same picture on both screens.
        widths = segment_widths(
            [segment.duration_ms for segment in board.segments],
            usable,
            SEGMENT_MIN_WIDTH,
        )

        x = 0.0
        for segment, segment_width in zip(board.segments, widths):
            kind = "focus" if segment.is_focus else "break"
            # The track first, in the unreached colour, then the done part of
            # it over the top. A current block is then readable as both: how
            # far in you are, and how much of this block is still to come.
            _rounded(context, x, 0, segment_width, height, SEGMENT_RADIUS)
            context.set_source_rgba(*SEGMENT_COLOURS[(kind, "todo")])
            context.fill()

            if segment.state in (SEGMENT_DONE, SEGMENT_CURRENT):
                filled = segment_width * max(0.0, min(1.0, segment.fraction))
                if filled > 0.5:
                    context.save()
                    _rounded(context, x, 0, segment_width, height, SEGMENT_RADIUS)
                    context.clip()
                    context.rectangle(x, 0, filled, height)
                    context.set_source_rgba(*SEGMENT_COLOURS[(kind, segment.state)])
                    context.fill()
                    context.restore()

            if segment.state == SEGMENT_CURRENT:
                # A ring around the block you are in, so it is findable at a
                # glance without reading the caption underneath.
                _rounded(context, x + 0.75, 0.75, segment_width - 1.5, height - 1.5,
                         SEGMENT_RADIUS)
                context.set_source_rgba(1.0, 1.0, 1.0, 0.55)
                context.set_line_width(1.5)
                context.stroke()

            x += segment_width + SEGMENT_GAP
        return False


class Overlay(Gtk.Window):
    def __init__(
        self,
        store: SessionStore,
        tracker: Tracker | None = None,
        clocks: EffectiveStore | None = None,
    ):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.store = store
        # Read only. The daemon owns the effort clock and is its only
        # writer; this window reads it to know how far through the session
        # it is, and falls back to wall elapsed when there is no daemon, so
        # a checkout with nothing installed still shows a timer.
        self.clocks = clocks if clocks is not None else EffectiveStore()
        # Read once, because the only thing that changes it is a reboot, and
        # a reboot takes this window with it. It says whether the boot clock
        # in the file can be compared with the boot clock now, which is what
        # turns a stamp into a span the countdown can run forward through.
        self._boot_id = boot_id()
        # This process is the one that counts the time, and it is the only one
        # that may: two of them would credit the same second twice. It is this
        # one because it is single instanced by the lock claimed in main()
        # before any window exists, and because it is already ticking anyway.
        # focusctl reads the file it keeps, and only reads it.
        self.tracker = tracker if tracker is not None else Tracker()
        # Both are read only. The timer is the single writer of your hours,
        # and these are the two inputs that say which task a second belongs
        # to: the list you configured, and the page the browser published.
        self.days = DayCache()
        self.active = ActiveStore()
        self.choices = ChoiceStore()
        # The timer is the only process that may add the hours up, so it is
        # also the only one that may say what they are. Anything else saying
        # so would be a second answer to one question.
        # Where this process says what went wrong, because it has nowhere
        # else: the autostart entry discards its output and a GNOME
        # autostarted process has no journal of its own.
        self.troubles = Troubles(path=state_dir() / "overlay.log")
        self.reporter = ProgressReporter()
        # The chart, on a throttle of its own. Thirty days of totals
        # once a minute rather than four times a second, because it
        # changes once a day.
        self.history = HistoryReporter()

        # Following an application rather than a browser tab, and only when
        # there is a map in your config saying which application means
        # which page. No map, no listener: registering one makes Chromium
        # and Electron applications build their full accessibility tree,
        # and that cost should be paid by people using the feature rather
        # than by everyone.
        self.watcher = None
        mirror_map = read_mirror_map(load_config(config_path()))
        if mirror_map:
            watcher = FocusWatcher(mirror_map, task_url=self._chosen_task_url)
            try:
                watcher.start()
                self.watcher = watcher
            except FocusUnavailable as error:
                # A desktop without an accessibility bus. Everything else
                # works; the phone simply follows the browser alone.
                print(f"not watching which app is in front: {error}", flush=True)
        # Keeps a port forwarded to whatever phone is on the cable, so the
        # phone has a way to reach this machine that needs no network at all.
        # Checked on a slow tick: a cable is plugged in at human speed.
        self.cable = CableBridge()
        self._badge_state = ""
        self._shown = False
        # Whether the close button quits or only hides, and whether it has
        # hidden. Both start where a timer with no session running is: the
        # button closes, and nothing has hidden anything.
        self._closes = True
        self._hidden = False
        self._accent_class = ""
        self._interval = 0
        self._drag: Drag | None = None
        self._placed = False
        self._hovered = False
        self._tooltip = ""
        self._natural_height = 0

        self.set_title("Focus timer")
        self.set_keep_above(True)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        # DOCK rather than UTILITY, and this was arrived at by trying it.
        # A UTILITY window maps unfocused, and Mutter responds by setting
        # _NET_WM_STATE_DEMANDS_ATTENTION, so a timer meant to sit quietly in
        # a corner starts asking to be noticed. set_urgency_hint(False) does
        # not help, because that controls the X urgency hint and not the EWMH
        # state the compositor set. A dock is panel furniture: it lives in the
        # layer above normal windows by default, is never focused, and is
        # never flagged for attention.
        #
        # It reserves no screen space, because that needs _NET_WM_STRUT and
        # GTK does not set one unasked.
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_focus_on_map(False)
        # A dock has no business taking the keyboard, and not asking for focus
        # is also the only remaining reason Mutter would have to flag it for
        # attention. Two attempts at clearing that flag directly failed, so
        # this is the last change made for it: it is correct for a dock on its
        # own merits, and the flag has no visible effect on a window that is
        # already skip-taskbar and skip-pager. The cost is that Escape cannot
        # close it, so right click is the way out.
        self.set_accept_focus(False)
        self.set_default_size(132, 74)
        self.set_app_paintable(True)

        # Rounded corners need an alpha channel. Mutter composites, so this
        # normally works; without it the window is simply opaque rather than
        # broken, which is why it is attempted rather than required.
        screen = Gdk.Screen.get_default()
        visual = screen.get_rgba_visual() if screen else None
        if visual is not None:
            self.set_visual(visual)

        provider = Gtk.CssProvider()
        provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # The room the glow needs, on every side, derived from the glow
        # itself. It was 8 above and below and 12 either side against an 18px
        # shadow, so the compositor cut the blur off at four straight lines
        # and the soft glow had corners.
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        box.set_margin_top(GLOW_ROOM)
        box.set_margin_bottom(GLOW_ROOM)
        box.set_margin_start(GLOW_ROOM)
        box.set_margin_end(GLOW_ROOM)
        box.get_style_context().add_class("focus-overlay")

        self.card = box
        # Asked for rather than derived from the text. A floating timer whose
        # width jumps about as the task names and figures change is a window
        # that will not stay where you put it, and the labels below are
        # ellipsized or wrapped to fit this rather than the other way round.
        box.set_size_request(CARD_WIDTH, -1)
        self.label = Gtk.Label(label="Focus")
        self.label.get_style_context().add_class("focus-label")
        # Built here because the title row below needs it. A close button
        # rather than a right click: there is no titlebar, so the way out
        # used to be a gesture, which is a thing you have to be told.
        self.close_button = self._close_control(self._on_close)
        self.clock = Gtk.Label(label="0:00")
        self.clock.get_style_context().add_class("focus-clock")
        self.detail = Gtk.Label(label="")
        self.detail.get_style_context().add_class("focus-detail")
        # Top left, in the header beside the title. It is a status light:
        # whether anything is counting your work right now. It sat in the
        # middle of the figures, where it read as one more of them.
        self.studied = Gtk.Label(label="", xalign=0)
        self.studied.get_style_context().add_class("focus-studied")

        # The whole session, not this block. The blocks have their own strip
        # below, so a second drawing of the same number would be clutter; what
        # was missing was how far through the plan you are, breaks included.
        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        self.bar.set_size_request(-1, 7)

        # The plan as blocks. The point of the whole app in one widget: not
        # "25 minutes left" but "two done, this is the third".
        self.segments = SegmentStrip()

        # The day gets the same strip as a task, rather than the bare 2px bar
        # it had. It was the one bar with no figures at all, which made it the
        # one you could not read, and it is the one that matters most: the
        # others reset with the session and this does not.
        self.day_strip = BarStrip()

        # Top down, in the order the questions are asked: what is this,
        # how long left, what can I do about it, how far through am I, and
        # only then the day's figures. The controls used to sit between the
        # day bar and the task bars, which split the one group of numbers
        # that belong together.
        # The title row, with the way out at the right of it. A close button
        # in the middle of a row of actions is not where anyone looks for
        # one: every other window on the desktop puts it in the top right
        # corner, and a floating window with no titlebar has to borrow that
        # convention rather than invent its own.
        #
        # set_center_widget rather than a spacer matching the close button.
        # The title is centred over the whole card whatever sits either side
        # of it, which a spacer could only manage while both sides were the
        # same width, and the badge is not: it says "8 min" or "1 h 12 min".
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        header.pack_start(self.studied, False, False, 0)
        header.set_center_widget(self.label)
        header.pack_end(self.close_button, False, False, 0)
        self.header = header

        for widget in (header, self.clock, self.detail):
            box.pack_start(widget, False, False, 0)

        # The controls row is always allocated, and only its opacity and
        # sensitivity change. Showing and hiding it would resize the window
        # under the pointer, which moves the thing you are reaching for and
        # can re-fire the enter and leave events that caused it.
        self.controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.controls.set_halign(Gtk.Align.CENTER)
        self.controls.set_margin_top(4)
        self.start_button = self._control("\u25b6", self._on_start)
        self.stop_button = self._control("\u25a0", self._on_stop)
        # The way to the chart. A bar glyph rather than the word "details",
        # because this row is three small buttons wide and a word in it would
        # set the width of the whole timer.
        self.details_button = self._control("\u25a5", self._on_details)
        for button in (self.start_button, self.stop_button, self.details_button):
            self.controls.pack_start(button, False, False, 0)
        box.pack_start(self.controls, False, False, 0)
        self.controls.set_margin_bottom(2)

        # Why start is refused, beside the greyed button rather than only in
        # its tooltip. A disabled control that will not say what it wants is
        # the app being unhelpful on purpose.
        self.blocked = Gtk.Label(label="", xalign=0, wrap=True)
        self.blocked.get_style_context().add_class("focus-blocked")
        self.blocked.set_no_show_all(True)
        self.blocked.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.blocked.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        box.pack_start(self.blocked, False, False, 0)

        # Progress, from coarse to fine: the whole plan, then its blocks,
        # then what the tracker made of your time.
        #
        # Three groups, ruled off from each other: this session, then today,
        # then the tasks today is divided into. They answer different
        # questions and used to run together into one column of figures.
        box.pack_start(self.bar, False, False, 0)
        box.pack_start(self.segments.box, False, False, 0)
        box.pack_start(hairline(), False, False, 0)
        box.pack_start(self.day_strip.box, False, False, 0)

        # One bar per task, under the day's, in the shrunk view. The point of
        # putting them here rather than behind the settings toggle is that the
        # thing you need at a glance is which task is starving, and a figure
        # you have to open something to see is a figure you will not look at.
        self.desk_strip = BarStrip()
        box.pack_start(self.desk_strip.box, False, False, 0)

        box.pack_start(hairline(), False, False, 0)

        self.task_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.task_strips: list[BarStrip] = []
        self._task_labels: tuple[str, ...] = ()
        box.pack_start(self.task_box, False, False, 0)

        self.note = Gtk.Label(label="", xalign=0, wrap=True)
        self.note.get_style_context().add_class("focus-note")
        self.note.set_no_show_all(True)
        # Without a maximum a wrapping label reports its whole string as its
        # natural width, so it widened the card past the window and the text
        # was drawn outside the border. Wrapping on characters as well as
        # words so a long url in a note cannot do the same thing again.
        self.note.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.note.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        box.pack_start(self.note, False, False, 0)

        # What is actually being held, in the window rather than only in the
        # tooltip. "Is it working" is the question this app exists to answer
        # and it was hidden behind a hover.
        box.pack_start(hairline(), False, False, 0)

        self.holding = Gtk.Label(label="", xalign=0)
        self.holding.get_style_context().add_class("focus-holding")
        self.holding.set_ellipsize(Pango.EllipsizeMode.END)
        self.holding.set_max_width_chars(NOTE_WIDTH_CHARS)
        box.pack_start(self.holding, False, False, 0)

        # The browser window that is exempt, or the browser asking to be.
        #
        # Here rather than behind the settings fold, and in the same part of
        # the window as the held list, because both answer the same question:
        # what is actually being enforced right now. An exemption that could
        # be left on for a week has to be somewhere you cannot help seeing.
        self.unlock_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.unlock_row.set_no_show_all(True)
        self.unlock_label = Gtk.Label(label="", xalign=0)
        self.unlock_label.get_style_context().add_class("focus-unlocked")
        self.unlock_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.unlock_row.pack_start(self.unlock_label, True, True, 0)
        self.unlock_yes = self._small_button("Allow", self._on_unlock_allow)
        self.unlock_no = self._small_button("No", self._on_unlock_dismiss)
        self.unlock_lock = self._small_button("Lock", self._on_lock)
        for button in (self.unlock_yes, self.unlock_no, self.unlock_lock):
            button.set_no_show_all(True)
            self.unlock_row.pack_end(button, False, False, 0)
        box.pack_start(self.unlock_row, False, False, 0)

        #: A key the person said no to, so the row does not come back every
        #: tick until the request times out. Forgotten when the key changes,
        #: because asking again is the browser's way of asking again.
        self._unlock_refused = ""
        #: The key the browser is asking about right now, or empty.
        self._unlock_asked = ""

        # The fold control, outside the panel so it is still there when the
        # panel is not. Settings are open by default now: a cog that has to
        # be found before a task can be picked made choosing a task feel
        # optional, and it is not.
        self.settings_toggle = Gtk.Button(label="")
        self.settings_toggle.get_style_context().add_class("focus-fold")
        self.settings_toggle.set_relief(Gtk.ReliefStyle.NONE)
        self.settings_toggle.connect("clicked", self._on_settings)
        box.pack_start(self.settings_toggle, False, False, 0)

        box.pack_start(self._settings_panel(), False, False, 0)
        self._collapsed = _load_collapsed()
        # Both, and from the start. Setting only the opacity leaves an
        # invisible row that still takes clicks, which is the exact trap this
        # was meant to avoid: a press lands on a button nobody can see
        # instead of starting a drag.
        # Visible and usable without hovering. They used to fade in on hover,
        # which suited a timer that was only ever a readout. This window is
        # now the whole app, so play, stop and the cog are the shrunk view
        # rather than something you have to discover.
        self.controls.set_opacity(1.0)
        self.controls.set_sensitive(True)

        # The door, in front of the window.
        #
        # A Gtk.Stack rather than showing and hiding the card, so the two
        # cannot both be up and the window keeps one size either way. It
        # gates the window and nothing else: the daemon is root owned,
        # runs on its own, and holds its cgroup whether or not anybody is
        # signed in or any window is open. This is a front door, not a
        # lock, and it should never be mistaken for one.
        self.gate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.gate.set_border_width(24)
        self.gate.get_style_context().add_class("focus-overlay")
        gate_title = Gtk.Label(label="Focus", xalign=0.5)
        gate_title.get_style_context().add_class("focus-task")
        self.gate.pack_start(gate_title, False, False, 0)
        gate_body = Gtk.Label(label="Sign in to open Focus.", xalign=0.5, wrap=True)
        gate_body.get_style_context().add_class("focus-settings-label")
        self.gate.pack_start(gate_body, False, False, 0)
        self.gate_button = Gtk.Button(label="Sign in with Google")
        self.gate_button.connect("clicked", self._on_account)
        self.gate.pack_start(self.gate_button, False, False, 0)
        gate_note = Gtk.Label(
            label="Blocking keeps running while you are signed out. This is "
                  "the window's front door, not the lock on your apps.",
            xalign=0.5, wrap=True,
        )
        gate_note.get_style_context().add_class("focus-note")
        gate_note.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.gate.pack_start(gate_note, False, False, 0)

        self.doors = Gtk.Stack()
        self.doors.add_named(box, "card")
        self.doors.add_named(self.gate, "gate")
        self.add(self.doors)
        # Which side of the door the window is on is settled right after
        # show_all, not here: a stack whose children are not visible yet
        # has no visible child to choose.

        # Moved by this window rather than by the compositor. The usual way,
        # begin_move_drag(), asks the window manager to run an interactive
        # move, and Mutter does not honour that for a dock, because a dock is
        # furniture it positions itself. So the drag is arithmetic here:
        # core/geometry.py holds the offset and the clamping, and this just
        # feeds it pointer positions.
        #
        # Dismissible matters more than movable. There is no titlebar and no
        # close button, and the window is pinned above everything, so without
        # a deliberate way out it would be something on screen that cannot be
        # removed. Right click closes it.
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)
        self.connect("button-press-event", self._on_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("button-release-event", self._on_release)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", self._on_close)

        # Filled now rather than on the first fold. The panel is open from
        # the start, so its contents have to exist from the start: a picker
        # that is on screen but empty until something toggles it is worse
        # than one that is hidden.
        self._refresh_fold_label()
        self.custom_row.set_visible(self.target_minutes is None)
        self._refresh_plan()
        self.refresh_tasks()

    def _monitors(self) -> tuple[Rect, ...]:
        """
        Every monitor's work area, which excludes the top bar and any dock.

        Work areas rather than full geometry, so the timer cannot be dragged
        underneath the GNOME panel and left half visible.
        """
        display = Gdk.Display.get_default()
        if display is None:
            return ()
        areas = []
        for index in range(display.get_n_monitors()):
            monitor = display.get_monitor(index)
            if monitor is None:
                continue
            area = monitor.get_workarea()
            areas.append(Rect(area.x, area.y, area.width, area.height))
        return tuple(areas)

    def _place(self) -> None:
        """
        Put the window where it was left, or in the top right corner.

        Done once the window has a real size rather than at construction. Its
        size comes from its contents, and the first version placed it a fixed
        160 pixels from the right edge while it was actually 178 wide, so it
        hung 18 pixels off the side of the screen. Clamping with the measured
        size is what makes that impossible rather than merely fixed.
        """
        width, height = self.get_size()
        monitors = self._monitors()
        saved = _load_position()
        if saved is None:
            primary = monitors[0] if monitors else Rect(0, 0, 1920, 1080)
            display = Gdk.Display.get_default()
            if display is not None:
                monitor = display.get_primary_monitor()
                if monitor is not None:
                    area = monitor.get_workarea()
                    primary = Rect(area.x, area.y, area.width, area.height)
            saved = (primary.right - width - 24, primary.y + 24)
        # Clamped even when restored, since the monitor layout may have
        # changed since it was saved, or a screen may have gone away.
        self.move(*clamp_to_monitors(Rect(saved[0], saved[1], width, height), monitors))

    def _on_press(self, _widget, event):
        if event.button == 1:
            self._drag = Drag.begin(
                int(event.x_root), int(event.y_root), *self.get_position()
            )
            return True
        # Nothing on the other buttons. Closing used to be a right click,
        # which meant the only way to dismiss the window was one you had to
        # be told about, and a stray right click near the corner of the
        # screen took it away with no warning. The cross in the controls row
        # does it now.
        return False

    def _on_motion(self, _widget, event):
        if self._drag is None:
            return False
        x, y = self._drag.position(int(event.x_root), int(event.y_root))
        width, height = self.get_size()
        self.move(*clamp_to_monitors(Rect(x, y, width, height), self._monitors()))
        return True

    def _on_release(self, _widget, event):
        if self._drag is None or event.button != 1:
            return False
        self._drag = None
        _save_layout(*self.get_position(), self._collapsed)
        return True

    def _settings_panel(self) -> Gtk.Box:
        """
        The same controls the separate window had, folded into this one.

        Hidden until the cog is pressed, and built once rather than on each
        toggle, so opening it cannot fail and cannot lose what you typed in
        it. There is no second window to keep in step any more, which is the
        point: two windows showing the same countdown could disagree about it,
        and one of them was always the one you had not opened.
        """
        self.settings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.settings.get_style_context().add_class("focus-settings")

        separator = Gtk.Box()
        separator.get_style_context().add_class("focus-sep")
        separator.set_margin_top(4)
        self.settings.pack_start(separator, False, False, 0)

        # How long to work for, as one click. The shape of the session, how
        # many blocks and whether they need a long break in the middle, is
        # derived from the target rather than configured, because nobody
        # thinks in blocks. They think "I have two hours".
        self.target_minutes = 120
        # Set while this code is toggling buttons itself, so the handler can
        # tell a real click from the echo of its own work. Without it,
        # deselecting the old button fired its handler, which refused to leave
        # nothing selected and turned itself straight back on.
        self._setting_target = False

        targets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        label = Gtk.Label(label="Work for")
        label.get_style_context().add_class("focus-settings-label")
        targets.pack_start(label, False, False, 0)
        self.target_buttons: dict[int | None, Gtk.ToggleButton] = {}
        for minutes in PRESET_MINUTES:
            button = Gtk.ToggleButton(label=preset_label(minutes))
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.connect("toggled", self._on_target, minutes)
            self.target_buttons[minutes] = button
            targets.pack_start(button, False, False, 0)
        custom = Gtk.ToggleButton(label="Custom")
        custom.set_relief(Gtk.ReliefStyle.NONE)
        custom.connect("toggled", self._on_target, None)
        self.target_buttons[None] = custom
        targets.pack_start(custom, False, False, 0)
        self.settings.pack_start(targets, False, False, 0)

        self.custom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.custom_minutes = Gtk.SpinButton.new_with_range(*CUSTOM_RANGE, 15)
        self.custom_minutes.set_value(180)
        self.custom_minutes.connect("value-changed", lambda _s: self._refresh_plan())
        minutes_label = Gtk.Label(label="minutes")
        minutes_label.get_style_context().add_class("focus-settings-label")
        self.custom_row.pack_start(self.custom_minutes, False, False, 0)
        self.custom_row.pack_start(minutes_label, False, False, 0)
        self.custom_row.set_no_show_all(True)
        self.settings.pack_start(self.custom_row, False, False, 0)

        blocks = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        blocks_label = Gtk.Label(label="Blocks of")
        blocks_label.get_style_context().add_class("focus-settings-label")
        blocks.pack_start(blocks_label, False, False, 0)
        self.block_minutes = Gtk.SpinButton.new_with_range(5, 180, 5)
        self.block_minutes.set_value(25)
        self.block_minutes.connect("value-changed", lambda _s: self._refresh_plan())
        blocks.pack_start(self.block_minutes, False, False, 0)
        min_label = Gtk.Label(label="min")
        min_label.get_style_context().add_class("focus-settings-label")
        blocks.pack_start(min_label, False, False, 0)
        self.settings.pack_start(blocks, False, False, 0)

        self.plan_label = Gtk.Label(label="", xalign=0, wrap=True)
        self.plan_label.get_style_context().add_class("focus-settings-label")
        self.settings.pack_start(self.plan_label, False, False, 0)

        # The day, which is a different thing from the session above it and
        # has to look like one. Everything above this line is "what am I
        # doing in the next two hours"; everything below it is "what does
        # today consist of", which outlives the session and lives in a file.
        day_sep = Gtk.Box()
        day_sep.get_style_context().add_class("focus-sep")
        day_sep.set_margin_top(4)
        self.settings.pack_start(day_sep, False, False, 0)

        # Set while this code is filling the control from the file, so the
        # handler can tell a real press from the echo of its own work. The
        # same trick the target buttons and the picker use, and for the same
        # reason: without it, refreshing the panel writes the file.
        self._setting_day = False

        day_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        day_caption = Gtk.Label(label="Today")
        day_caption.get_style_context().add_class("focus-settings-label")
        day_row.pack_start(day_caption, False, False, 0)
        self.daily_minutes = Gtk.SpinButton.new_with_range(
            DAILY_RANGE[0], DAILY_RANGE[1], TASK_STEP_MINUTES
        )
        self.daily_minutes.connect("value-changed", self._on_daily_minutes)
        day_row.pack_start(self.daily_minutes, False, False, 0)
        day_min = Gtk.Label(label="min")
        day_min.get_style_context().add_class("focus-settings-label")
        day_row.pack_start(day_min, False, False, 0)
        self.daily_span = Gtk.Label(label="", xalign=1)
        self.daily_span.get_style_context().add_class("focus-task-figure")
        day_row.pack_end(self.daily_span, False, False, 0)
        self.settings.pack_start(day_row, False, False, 0)

        # Which task you are on, one row each, named.
        #
        # They were numbered buttons in a horizontal strip, which fitted but
        # could not be read: "On 1 2 3 None" tells you nothing about what you
        # are choosing between, and the names were only in the tooltips. A
        # session may not start without a choice now, so the one control that
        # has to be understood was the one control that was a puzzle.
        self.task_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.task_buttons: dict[str, Gtk.ToggleButton] = {}
        self.none_button: Gtk.ToggleButton | None = None
        self._task_button_names: tuple[str, ...] = ()
        self._setting_task = False
        self.settings.pack_start(self.task_row, False, False, 0)

        # One more task, at the bottom because that is where it goes: a new
        # task is the lowest priority until you say otherwise.
        #
        # A name and nothing else. A task is a name and a list of sites, and
        # the sites are the blocking rule, so one added here starts with none
        # and unblocks nothing on its own. The row below says so rather than
        # letting you find out mid session, which is the worst possible
        # moment to find out.
        self.add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.add_entry = Gtk.Entry()
        self.add_entry.set_placeholder_text("One more task")
        self.add_entry.set_width_chars(10)
        self.add_entry.connect("activate", lambda _e: self._on_add_task())
        add_button = Gtk.Button(label="Add")
        add_button.set_relief(Gtk.ReliefStyle.NONE)
        add_button.get_style_context().add_class("focus-task-pick")
        add_button.connect("clicked", lambda _b: self._on_add_task())
        self.add_row.pack_start(self.add_entry, True, True, 0)
        self.add_row.pack_end(add_button, False, False, 0)
        self.settings.pack_start(self.add_row, False, False, 0)

        # What the division came to, in the window rather than only in the
        # terminal. This is the whole point of editing here: in focusctl you
        # see "all of the day is allotted, so Job gets nothing" after you
        # type a command, and here you watch Job fall to nothing as you press
        # the button that does it.
        self.division_label = Gtk.Label(label="", xalign=0, wrap=True)
        self.division_label.get_style_context().add_class("focus-settings-label")
        self.division_label.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.division_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.settings.pack_start(self.division_label, False, False, 0)

        self.task_hint = Gtk.Label(label="", xalign=0, wrap=True)
        self.task_hint.get_style_context().add_class("focus-settings-label")
        self.task_hint.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.task_hint.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.settings.pack_start(self.task_hint, False, False, 0)

        # ---- the phones, which is the only way they get paired now -------
        #
        # Here rather than in a terminal because that is what the thing was
        # missing: `focusctl pair` is a fine way to do it and a poor way to
        # find it. The button opens a window on the daemon, the code shows
        # under it, and the list below is what came through.
        phones_sep = Gtk.Box()
        phones_sep.get_style_context().add_class("focus-sep-faint")
        phones_sep.set_margin_top(4)
        self.settings.pack_start(phones_sep, False, False, 0)

        phones_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.phones_title = Gtk.Label(label=summary(0), xalign=0)
        self.phones_title.get_style_context().add_class("focus-settings-label")
        phones_head.pack_start(self.phones_title, True, True, 0)
        self.phones_connect = Gtk.Button(label="Connect a phone")
        self.phones_connect.set_relief(Gtk.ReliefStyle.NONE)
        self.phones_connect.connect("clicked", self._on_connect_phone)
        phones_head.pack_start(self.phones_connect, False, False, 0)
        self.settings.pack_start(phones_head, False, False, 0)

        self.phones_code = Gtk.Label(label="", xalign=0)
        self.phones_code.get_style_context().add_class("focus-code")
        self.settings.pack_start(self.phones_code, False, False, 0)

        self.phones_hint = Gtk.Label(label="", xalign=0, wrap=True)
        self.phones_hint.get_style_context().add_class("focus-settings-label")
        self.phones_hint.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.phones_hint.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.settings.pack_start(self.phones_hint, False, False, 0)

        self.phones_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.settings.pack_start(self.phones_list, False, False, 0)

        # The account, below the phones and above nothing else, because
        # the only thing it is for is the relay those phones use when they
        # cannot find this machine any other way. It is deliberately the
        # quietest row in the panel: a window that asks for a Google
        # account before it will run a timer is a window nobody should
        # trust, and the wording has to keep saying so.
        account_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings.pack_start(account_head, False, False, 0)
        self.account_title = Gtk.Label(label="Account  ·  not signed in", xalign=0)
        self.account_title.get_style_context().add_class("focus-settings-label")
        account_head.pack_start(self.account_title, True, True, 0)
        # Signed out it is a button, because there is nothing to show a
        # menu of and the click is the action. Signed in it is the letter
        # in a ring that every app puts in this corner, and the click
        # opens the address and the way out. Two shapes, one control.
        self.account_button = Gtk.Button(label="Sign in")
        self.account_button.set_relief(Gtk.ReliefStyle.NONE)
        self.account_button.connect("clicked", self._on_account)
        account_head.pack_start(self.account_button, False, False, 0)

        self.account_menu = Gtk.MenuButton()
        self.account_menu.set_relief(Gtk.ReliefStyle.NONE)
        self.account_initial = Gtk.Label(label="?")
        self.account_initial.get_style_context().add_class("focus-initial")
        self.account_menu.add(self.account_initial)
        self.account_popover = Gtk.Popover()
        self.account_popover.set_position(Gtk.PositionType.BOTTOM)
        popped = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        popped.set_border_width(12)
        self.account_who = Gtk.Label(label="", xalign=0)
        self.account_who.get_style_context().add_class("focus-settings-label")
        popped.pack_start(self.account_who, False, False, 0)
        self.account_out = Gtk.Button(label="Sign out")
        self.account_out.set_relief(Gtk.ReliefStyle.NONE)
        self.account_out.connect("clicked", self._on_account)
        popped.pack_start(self.account_out, False, False, 0)
        popped.show_all()
        self.account_popover.add(popped)
        self.account_menu.set_popover(self.account_popover)
        account_head.pack_start(self.account_menu, False, False, 0)

        self.account_hint = Gtk.Label(
            label="Only the relay needs an account. The cable and your own "
                  "network work without one.",
            xalign=0, wrap=True,
        )
        self.account_hint.get_style_context().add_class("focus-settings-label")
        self.account_hint.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.account_hint.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.settings.pack_start(self.account_hint, False, False, 0)

        # Billing, under the account it belongs to.
        #
        # Every word of state here is the database's answer, fetched on
        # a thread and shown; the window has no opinion about whether
        # somebody is paid up. The buttons leave for the processor's own
        # page, because a card number should never touch this machine,
        # and the cheapest way to be out of scope for all of that is to
        # never be in the path.
        self.billing_line = Gtk.Label(label="", xalign=0, wrap=True)
        self.billing_line.get_style_context().add_class("focus-settings-label")
        self.billing_line.set_max_width_chars(NOTE_WIDTH_CHARS)
        self.billing_line.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.settings.pack_start(self.billing_line, False, False, 0)

        billing_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings.pack_start(billing_row, False, False, 0)
        # The terms on sale, one toggle each, built when the plans
        # arrive. A radio group rather than a dropdown: with two choices
        # a dropdown hides one of them behind a click, and the one it
        # hides is the cheaper per month.
        self.billing_plans = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.settings.pack_start(self.billing_plans, False, False, 0)
        self._plan_buttons: dict = {}

        self.billing_price = Gtk.Label(label="", xalign=0)
        self.billing_price.get_style_context().add_class("focus-task")
        billing_row.pack_start(self.billing_price, True, True, 0)
        self.billing_buy = Gtk.Button(label="Subscribe")
        self.billing_buy.connect("clicked", self._on_checkout)
        billing_row.pack_start(self.billing_buy, False, False, 0)
        self.billing_manage = Gtk.Button(label="Cancel subscription")
        self.billing_manage.set_relief(Gtk.ReliefStyle.NONE)
        self.billing_manage.connect("clicked", self._on_portal)
        billing_row.pack_start(self.billing_manage, False, False, 0)

        #: What the row is showing, so it is rebuilt when it changes
        #: rather than every second.
        self._account_shown: tuple = ()
        #: The last billing answer, kept so an unreachable project
        #: leaves the screen as it was rather than claiming nothing is
        #: subscribed.
        self._billing = None
        self._plans: list = []
        self._chosen = ""
        self._billing_asked = 0.0
        #: The account id, which is what a payment is matched to.

        #: The code on show and when it runs out, or None. Kept here rather
        #: than asked of the daemon every tick: the daemon holds the window
        #: and this holds the only copy of the digits, which it was handed
        #: once and which nothing else can read back.
        self._code: tuple[str, int] | None = None
        #: The names on show, so the list is rebuilt when it changes rather
        #: than every second, which would take the pointer off a button
        #: halfway to clicking Forget.
        self._phones_shown: tuple = ()

        self.message = Gtk.Label(label="", xalign=0, wrap=True)
        self.message.get_style_context().add_class("focus-note")
        self.settings.pack_start(self.message, False, False, 0)

        self.target_buttons[120].set_active(True)
        return self.settings

    # ---- phones ----------------------------------------------------------

    def _on_connect_phone(self, _button) -> None:
        """
        Open a window on the daemon and show the code it comes back with.

        In a thread, like everything else that talks to the daemon from
        here: a wedged one would otherwise freeze the countdown for the
        length of the timeout, and the countdown is the thing somebody is
        watching.
        """
        threading.Thread(
            target=self._open_pairing, daemon=True, name="focus-pair"
        ).start()

    def _open_pairing(self) -> None:
        code = f"{secrets.randbelow(10 ** DIGITS):0{DIGITS}d}"
        try:
            said = ask(PAIR_OPEN_URL, "POST", {"code": code})
        except (urllib.error.URLError, OSError, ValueError) as error:
            # Said in the window rather than swallowed, for the reason the
            # Lock button says its failures: a button that quietly does
            # nothing leaves you waiting for a code that is not coming.
            #
            # Straight from this thread, like the Lock button's, because
            # troubles.say writes a line rather than touching a widget.
            self.troubles.say(f"could not start pairing: {error}")
            return
        shown = str(said.get("code") or code)
        left = int(said.get("left_ms") or 0)
        GLib.idle_add(self._show_code, shown, now_wall_ms() + left)

    def _show_code(self, code: str, until_wall_ms: int) -> bool:
        self._code = (code, until_wall_ms)
        self.phones_hint.set_text(
            "Type it into the phone's PC tab. It works once, on this network."
        )
        return False

    def _on_forget_phone(self, _button, device_id: str, name: str) -> None:
        threading.Thread(
            target=self._forget_phone, args=(device_id, name), daemon=True,
            name="focus-forget",
        ).start()

    def _forget_phone(self, device_id: str, name: str) -> None:
        try:
            ask(DEVICES_URL, "DELETE", {"id": device_id})
        except (urllib.error.URLError, OSError, ValueError) as error:
            self.troubles.say(f"could not forget {name}: {error}")
            return
        # Cleared so the next tick rebuilds rather than matching the list it
        # already drew and leaving the row on screen. An assignment, so it
        # needs no trip through the main loop; the rebuild itself happens
        # on the next tick, which is already there.
        self._phones_shown = ()

    def _on_account(self, _button) -> None:
        """
        Sign in, or sign out.

        Signing in opens a browser and waits, which would freeze the
        window, so it happens on a thread. The button says what it is
        doing in the meantime: a window that sits there looking finished
        while a browser tab waits for you is the failure to avoid.
        """
        from .account import AccountStore, email_of, sign_in, sign_out
        from .core.account import SIGNED_IN

        store = AccountStore()
        session, _ = store.load()

        if session is not None:
            self.account_popover.popdown()
            store.forget()
            self._account_shown = ()
            threading.Thread(
                target=sign_out, args=(session.access,), daemon=True,
            ).start()
            self.troubles.say("Signed out. Your phone pairings are untouched.")
            return

        self.account_button.set_sensitive(False)
        self.account_button.set_label("Check your browser")

        def run() -> None:
            got = sign_in()
            if got.what == SIGNED_IN:
                AccountStore().save(got.session, email_of(got.session.access))
            else:
                self.troubles.say(got.why or "That sign in did not finish.")
            self._account_shown = ()
            GLib.idle_add(self.account_button.set_sensitive, True)

        threading.Thread(target=run, daemon=True).start()

    def refresh_account(self) -> None:
        """
        Keeps the row and the door in step with the file.

        Which widget is up is decided on every call, not only when the
        account changed. show_all() on the panel re-shows everything it
        contains, including the half of this row that is meant to be
        hidden, so a cheap early return here left both the button and
        the badge on screen the moment somebody opened Settings. Only
        the labels are skipped when nothing has changed.
        """
        from .account import AccountStore

        from .core.account import GATE

        session, email = AccountStore().load()
        signed_in = session is not None
        # The door is only in the way when it is switched on. Off, a
        # signed out window opens straight onto the card, and the one
        # thing that still needs an account, the relay, says so itself
        # rather than being guessed at from here.
        self.doors.set_visible_child_name("card" if signed_in or not GATE else "gate")
        if signed_in:
            self.account_button.hide()
            self.account_menu.show()
        else:
            self.account_button.show()
            self.account_menu.hide()

        shown = (signed_in, email)
        if shown == self._account_shown:
            return
        self._account_shown = shown
        self.account_title.set_label("Account")
        if signed_in:
            self.account_initial.set_label((email[:1] or "?").upper())
            self.account_who.set_label(email or "signed in")
        else:
            self.account_button.set_label("Sign in")

    def _draw_plans(self) -> None:
        """
        One toggle per term, with the saving worked out from the prices.

        Rebuilt rather than updated: the set of plans comes from the
        database and can change under a running window, and a widget
        kept from the last set is a term that is no longer on sale.
        """
        from .core.billing import money, per, saving

        for child in self.billing_plans.get_children():
            self.billing_plans.remove(child)
        self._plan_buttons = {}

        first = None
        for plan in self._plans:
            label = f"{money(plan.minor_units, plan.currency)} {per(plan.period)}"
            saves = saving(plan, self._plans)
            if saves > 0:
                label += f"  (save {saves}%)"
            button = Gtk.RadioButton.new_with_label_from_widget(first, label)
            if first is None:
                first = button
            button.set_active(plan.code == self._chosen)
            button.connect("toggled", self._on_plan_chosen, plan.code)
            self.billing_plans.pack_start(button, False, False, 0)
            self._plan_buttons[plan.code] = button

    def _on_plan_chosen(self, button, code: str) -> None:
        if button.get_active():
            self._chosen = code

    def _on_checkout(self, _button) -> None:
        """
        Ask the relay to start a subscription, then open the link.

        The window never builds the payment URL itself. It asks, and the
        relay either returns a link or says why not; a window that
        assembles its own checkout address is a window that can send
        somebody to a page for the wrong plan.
        """
        if not self._chosen:
            self.troubles.say("Choose a plan first.")
            return
        self.billing_buy.set_sensitive(False)
        threading.Thread(target=self._ask_checkout, daemon=True).start()

    def _ask_checkout(self) -> None:
        from .account import AccountStore, fresh, start_checkout

        session, _ = fresh(AccountStore(), int(clock.time() * 1000))
        if session is None:
            GLib.idle_add(self._checkout_done, "", "Sign in first.")
            return
        url, trouble = start_checkout(session.access, self._chosen)
        GLib.idle_add(self._checkout_done, url, trouble)

    def _checkout_done(self, url: str, trouble: str) -> None:
        self.billing_buy.set_sensitive(True)
        if trouble:
            self.troubles.say(trouble)
            return
        self._open(url)

    def _on_portal(self, _button) -> None:
        """
        Cancel, after asking.

        Razorpay publishes no page a customer can be sent to, so this is
        ours to run rather than a link. It asks first: cancelling is the
        one thing on this screen the processor will not undo, in its own
        words, "Once cancelled, you cannot renew or reactivate it."
        """
        from .core.billing import describe

        shown = describe(self._billing, lambda at: time.strftime(
            "%-d %B %Y", time.localtime(at / 1000)))
        if not shown.can_stop:
            self.troubles.say("There is nothing to cancel.")
            return

        ends = ""
        if self._billing is not None and self._billing.current_period_end:
            ends = time.strftime(
                "%-d %B %Y", time.localtime(self._billing.current_period_end / 1000))
        ask = Gtk.MessageDialog(
            transient_for=self, modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Cancel this subscription?",
        )
        ask.format_secondary_text(
            (f"The relay keeps working until {ends}, which you have already paid for. "
             if ends else "You keep what you have already paid for. ")
            + "After that it stops, and it cannot be restarted: you would subscribe "
            + "again from the beginning."
        )
        ask.add_button("Keep it", Gtk.ResponseType.CANCEL)
        stop = ask.add_button("Cancel subscription", Gtk.ResponseType.OK)
        stop.get_style_context().add_class("destructive-action")
        # The safe answer is the one focused, so a stray return key does
        # not end somebody's subscription.
        ask.set_default_response(Gtk.ResponseType.CANCEL)
        answered = ask.run()
        ask.destroy()
        if answered != Gtk.ResponseType.OK:
            return

        self.billing_manage.set_sensitive(False)
        threading.Thread(target=self._ask_stop, daemon=True).start()

    def _ask_stop(self) -> None:
        from .account import AccountStore, fresh, stop_subscription

        session, _ = fresh(AccountStore(), int(clock.time() * 1000))
        if session is None:
            GLib.idle_add(self._stop_done, False, "Sign in first.")
            return
        stopped, trouble = stop_subscription(session.access)
        GLib.idle_add(self._stop_done, stopped, trouble)

    def _stop_done(self, stopped: bool, trouble: str) -> None:
        self.billing_manage.set_sensitive(True)
        if not stopped:
            self.troubles.say(trouble)
            return
        # The webhook writes the row, not this. Asking again is how the
        # screen catches up, and it is the same path every other refresh
        # takes rather than a second idea of what the row now says.
        self.refresh_billing()

    def _open(self, where: str) -> None:
        """
        Open a link the relay gave us, in the browser.

        No account id is appended any more. It is already inside the
        subscription the relay created, in the one field the processor
        sends back on every webhook, which is a better place for it than
        a query string somebody could edit on the way to paying.
        """
        if not where.strip():
            self.troubles.say("There was no link to open.")
            return
        Gtk.show_uri_on_window(self, where, Gdk.CURRENT_TIME)

    def refresh_billing(self) -> None:
        """
        Keeps the billing rows in step, without blocking the window.

        Asked for at most once a minute: it is a network call, the
        answer changes when a payment does and not between ticks, and a
        window that asks every second is a window that is rate limited
        at the worst moment.
        """
        from .account import AccountStore

        session, _ = AccountStore().load()
        if session is None:
            self.billing_line.hide()
            self.billing_plans.hide()
            self.billing_price.hide()
            self.billing_buy.hide()
            self.billing_manage.hide()
            return

        now = time.monotonic()
        if now - self._billing_asked > 60:
            self._billing_asked = now
            # The thread renews the token before asking. Reading the
            # store and using whatever is in it means every call after
            # the first hour is a 401, and the row sits on "could not
            # check your subscription" for ever while the account is
            # perfectly fine.
            threading.Thread(target=self._ask_billing, daemon=True).start()
        self._draw_billing()

    def _ask_billing(self) -> None:
        import time as clock

        from .account import AccountStore, billing, fresh, plans

        # fresh(), not load(): it renews a token that is near its end,
        # and signs out only when the project says the token is spent.
        session, _ = fresh(AccountStore(), int(clock.time() * 1000))
        if session is None:
            self._billing = None
            GLib.idle_add(self.refresh_account)
            return
        access = session.access

        said = billing(access)
        # None means it could not be asked, which is not the same as
        # having no subscription. Keeping the last answer beats telling
        # somebody their subscription vanished because wifi dropped.
        if said is not None:
            self._billing = said
        if not self._plans:
            self._plans = plans()
            if self._plans and not self._chosen:
                self._chosen = self._plans[0].code
        GLib.idle_add(self._draw_billing)

    def _draw_billing(self) -> None:
        from .core.billing import describe, money, per

        shown = describe(self._billing, lambda at: time.strftime(
            "%-d %B %Y", time.localtime(at / 1000)))
        if self._billing is None:
            self.billing_line.set_label(
                "Could not check your subscription just now. Nothing has changed.")
        else:
            self.billing_line.set_label(f"{shown.head} \u00b7 {shown.line}")
        self.billing_line.show()

        if shown.show_price and self._plans:
            self._draw_plans()
            self.billing_plans.show_all()
            self.billing_price.hide()
        else:
            self.billing_plans.hide()
            self.billing_price.hide()

        # A button nobody can act on is worse than no button: it is a
        # promise the screen cannot keep.
        if shown.can_subscribe and self._billing is not None:
            self.billing_buy.show()
        else:
            self.billing_buy.hide()
        if shown.can_stop and self._billing is not None:
            self.billing_manage.show()
        else:
            self.billing_manage.hide()

    def refresh_phones(self, now_wall_ms_: int) -> None:
        """
        The code, if one is live, and the phones that came through it.

        Read from the daemon rather than the file, because the file is root
        only: this window runs as you, and the one thing it must not be
        able to do is read every paired phone's key.
        """
        if self._code is not None:
            code, until = self._code
            line = code_line(code, until - now_wall_ms_)
            self.phones_code.set_text(line)
            if line:
                self.phones_code.show()
            else:
                self._code = None
                self.phones_code.hide()
                self.phones_hint.set_text("")
        else:
            self.phones_code.hide()

        try:
            said = ask(DEVICES_URL)
        except (urllib.error.URLError, OSError, ValueError):
            # Quiet. The daemon not answering is already said elsewhere, and
            # a list that cannot be read is not a thing to shout about once
            # a second.
            return
        rows = said.get("devices") or []
        self.phones_title.set_text(summary(len(rows)))
        shape = tuple((str(row.get("id")), str(row.get("name"))) for row in rows)
        if shape != self._phones_shown:
            self._phones_shown = shape
            for child in self.phones_list.get_children():
                self.phones_list.remove(child)
            for row in rows:
                self.phones_list.pack_start(self._phone_row(row), False, False, 0)
            self.phones_list.show_all()
        for row, widget in zip(rows, self.phones_list.get_children()):
            seen = getattr(widget, "seen_label", None)
            if seen is not None:
                seen.set_text(describe_seen(
                    int(row.get("last_seen_wall_ms") or 0),
                    now_wall_ms_,
                    str(row.get("last_reach") or ""),
                ))

    def _phone_row(self, row: dict) -> Gtk.Box:
        """One phone: what it is called, when it was here, and a way out."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name = Gtk.Label(label=str(row.get("name") or "A device"), xalign=0)
        name.get_style_context().add_class("focus-phone-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_max_width_chars(NOTE_WIDTH_CHARS)
        seen = Gtk.Label(label="", xalign=0)
        seen.get_style_context().add_class("focus-phone-seen")
        names.pack_start(name, False, False, 0)
        names.pack_start(seen, False, False, 0)
        box.pack_start(names, True, True, 0)
        forget_it = Gtk.Button(label="Forget")
        forget_it.set_relief(Gtk.ReliefStyle.NONE)
        forget_it.connect(
            "clicked", self._on_forget_phone,
            str(row.get("id") or ""), str(row.get("name") or "that device"),
        )
        box.pack_start(forget_it, False, False, 0)
        box.seen_label = seen
        return box

    def refresh_tasks(self) -> None:
        """
        The task picker, rebuilt only when the list of names changes.

        Selecting, adding, dropping and the hours each task gets. Not the
        sites: a task is a name and a list of domains, the domains are the
        blocking rule, and editing a list of urls in a window this size would
        be worse than editing the file. So a task added here has none, and
        says so, which is the honest half of the compromise.
        """
        day = self.days.get()
        names = tuple(task.name for task in day.tasks)

        if names != self._task_button_names:
            for child in self.task_row.get_children():
                self.task_row.remove(child)
            self.task_buttons = {}
            self.none_button = None

            if names:
                caption = Gtk.Label(label="Working on", xalign=0)
                caption.get_style_context().add_class("focus-settings-label")
                caption.set_margin_top(2)
                self.task_row.pack_start(caption, False, False, 0)
                grants = day.divide().grants
                for index, name in enumerate(names, start=1):
                    grant = grants[index - 1]
                    button = self._task_button(
                        name, f"{index}.", name, format_span(grant.allocated_ms)
                    )
                    self.task_buttons[name] = button
                    # The picker and the two steppers side by side, rather
                    # than steppers inside the toggle, or every press of plus
                    # would also change which task you are on.
                    line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=1)
                    line.pack_start(button, True, True, 0)
                    line.pack_end(self._step_button("+", name, 1), False, False, 0)
                    line.pack_end(self._step_button("\u2212", name, -1), False, False, 0)
                    self.task_row.pack_start(line, False, False, 0)
                # No marker, because None has no priority. A glyph in that
                # column was either an em dash, which the house style forbids
                # and which was only passing the check by being written as an
                # escape, or a middle dot, which at this size read as dirt on
                # the screen. An empty column says the right thing: this is a
                # row like the others, and it is not numbered because it is
                # not one of the tasks.
                self.none_button = self._task_button(
                    "", "", "None", "claims no time"
                )
                self.none_button.set_tooltip_text(
                    "A session that counts your hours but claims them for no "
                    "task. A deliberate choice, not the default."
                )
                self.task_row.pack_start(self.none_button, False, False, 0)

            self._task_button_names = names
            self.task_row.show_all()

        self.task_hint.set_text(
            "" if names
            else "No tasks yet. Name one below, or write the file by hand at "
                 f"{config_path()} to give it sites as well."
        )
        self.task_hint.set_visible(not names)

        self._refresh_day(day)

        stored = self.choices.load()
        day_start = day_start_wall_ms(now_wall_ms())
        current = chosen_task(day, stored, day_start)
        state = choice_state(day, stored, day_start)
        # Set while this code is toggling buttons itself, so the handler can
        # tell a real click from the echo of its own work.
        self._setting_task = True
        for name, button in self.task_buttons.items():
            button.set_active(state == CHOICE_TASK and current is not None
                              and current.name == name)
        if self.none_button is not None:
            # On only when None was actually chosen. It used to be on
            # whenever no task was, which made "no task" look like a
            # selection and let a session start without anyone deciding
            # anything. Nothing selected now means nothing selected, and the
            # start button says so.
            self.none_button.set_active(state == CHOICE_NONE)
        self._setting_task = False

    def _small_button(self, label: str, on_click) -> Gtk.Button:
        """One of the little buttons on the unlock row."""
        button = Gtk.Button(label=label)
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.get_style_context().add_class("focus-control")
        button.connect("clicked", on_click)
        return button

    def _on_unlock_allow(self, _button) -> None:
        """
        Let the browser window through, at the price of a password.

        Through pkexec like starting and stopping, and for the same reason:
        this is the one action in the window that makes the blocking weaker,
        and it should cost what ending a session costs.
        """
        nonce = self._unlock_asked
        if not nonce:
            return
        self._run_privileged(["unlock", nonce])

    def _on_unlock_dismiss(self, _button) -> None:
        # Remembered rather than sent anywhere. The request times out in the
        # daemon's memory on its own, and nothing is changed by saying no:
        # the window stays blocked, which is where it already was.
        self._unlock_refused = self._unlock_asked
        self.unlock_row.hide()

    def _on_lock(self, _button) -> None:
        """
        Take the exemption back.

        Over the socket rather than through pkexec, because locking is the
        one change to enforcement that needs no password: it can only ever
        block more. In a thread, because a wedged daemon would otherwise
        freeze the countdown for the length of the timeout.
        """
        threading.Thread(
            target=self._lock_now, daemon=True, name="focus-lock"
        ).start()

    def _lock_now(self) -> None:
        try:
            post(LOCK_URL, {})
        except (urllib.error.URLError, OSError, ValueError) as error:
            # Said in the window rather than swallowed. A Lock button that
            # quietly does nothing is worse than no button, because you
            # would walk away believing the window was blocked again.
            self.troubles.say(f"could not lock the browser window: {error}")

    def _apply_unlock(self, unlock) -> None:
        """
        The one row that says the blocking has been weakened.

        Three states and they are genuinely three: nothing to say, a browser
        asking, and a window that is through. The middle one is a question
        and the last one is a standing fact, which is why the last has no
        timeout and the first does.
        """
        if not isinstance(unlock, dict):
            unlock = {}
        granted = str(unlock.get("nonce") or "")
        asked = str(unlock.get("asked_nonce") or "") if unlock.get("asked") else ""
        self._unlock_asked = asked
        if asked and asked != self._unlock_refused:
            self.unlock_label.set_text("A browser window wants through")
            self.unlock_yes.show()
            self.unlock_no.show()
            self.unlock_lock.hide()
            self.unlock_row.show()
            return
        if not asked:
            # Forgotten once the browser stops asking, so saying no to one
            # request does not silence the next.
            self._unlock_refused = ""
        if granted:
            self.unlock_label.set_text("One browser window is unlocked")
            self.unlock_yes.hide()
            self.unlock_no.hide()
            self.unlock_lock.show()
            self.unlock_row.show()
            return
        self.unlock_row.hide()

    def _step_button(self, glyph: str, name: str, direction: int) -> Gtk.Button:
        """
        One nudge of a task's hours, a quarter of an hour at a time.

        It starts from what the task is getting, not from what it asked for,
        so the first press on a task that was taking a share turns that share
        into a figure a quarter of an hour either side of it. That is what
        anybody pressing it means: not "stop sharing and start from nothing",
        but "a bit more than it has now".
        """
        button = Gtk.Button(label=glyph)
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.get_style_context().add_class("focus-step")
        button.set_tooltip_text(
            f"{'More' if direction > 0 else 'Less'} time for this task. "
            "Right click the name for a share of the day, or to remove it."
        )
        button.connect("clicked", lambda _b: self._on_task_step(name, direction))
        return button

    def _apply_edit(self, edit) -> None:
        """
        Put an edit on disk and say what it did, or say why it could not.

        Every edit the panel makes goes through here, because every one of
        them has the same three parts: a sentence, a write that can fail, and
        a redraw. Day.with_* already decided whether anything changed and
        what to say about it, so this adds no rules of its own.
        """
        self.message.set_text(edit.note)
        self.message.set_visible(bool(edit.note))
        if not edit.changed:
            return
        try:
            save_day(edit.day)
        except OSError as error:
            # The note would otherwise say the edit happened when it did not,
            # which is the one thing a window must never do about a file.
            self.message.set_text(f"Could not save the day: {error}")
            return
        # The picker rebuilds only when the names change, and most of these
        # edits change the figures beside unchanged names. Forgetting the
        # names forces the rebuild, which is cheap because an edit is a
        # deliberate press rather than something that happens on a tick.
        self._task_button_names = ()
        self.refresh_tasks()

    def _refresh_day(self, day) -> None:
        """The day's own controls, filled from the file rather than from memory."""
        division = day.divide()
        # Guarded, because setting the value fires value-changed, and the
        # handler for that writes the file. Without this, drawing the panel
        # would be an edit.
        self._setting_day = True
        self.daily_minutes.set_value(day.daily_minutes)
        self._setting_day = False
        self.daily_span.set_text(format_span(day.total_ms))

        self.division_label.set_text(division.describe())
        self.division_label.set_visible(bool(day.tasks))
        style = self.division_label.get_style_context()
        # Red only when a task has been left with nothing, which is the one
        # outcome you would want to undo. "3 h unassigned" is a fact, not a
        # fault, and colouring it would cry wolf.
        if division.starved:
            style.add_class("focus-division-starved")
        else:
            style.remove_class("focus-division-starved")

    def _on_daily_minutes(self, spin) -> None:
        if self._setting_day:
            return
        self._apply_edit(self.days.get().with_total(int(spin.get_value())))

    def _on_task_step(self, name: str, direction: int) -> None:
        day = self.days.get()
        granted = {
            grant.task.name: grant.allocated_ms for grant in day.divide().grants
        }
        if name not in granted:
            return
        minutes = granted[name] // MINUTE_MS + direction * TASK_STEP_MINUTES
        self._apply_edit(day.with_allocation(name, max(0, minutes)))

    def _on_task_menu(self, _button, event, name: str) -> bool:
        """
        Right click on a task: hand it back to the share, or remove it.

        A menu rather than two more buttons on the row, because the row is
        already a name, a figure and two steppers in a window 344 pixels
        wide. It also stops a right click reaching the window underneath,
        which closes it: a menu where there used to be an accidental
        dismissal is a straight improvement whatever is on it.
        """
        if event.button != Gdk.BUTTON_SECONDARY:
            return False
        menu = Gtk.Menu()
        share = Gtk.MenuItem(label="Give it a share of the day")
        share.connect("activate", lambda _i: self.hand_back_task(name))
        menu.append(share)
        remove = Gtk.MenuItem(label=f"Remove {name}")
        remove.connect("activate", lambda _i: self.remove_task(name))
        menu.append(remove)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def hand_back_task(self, name: str) -> None:
        """Stop asking for a figure, and take a share of the day instead."""
        self._apply_edit(self.days.get().with_allocation(name, None))

    def remove_task(self, name: str) -> None:
        """
        Drop a task, and with it the bar it had.

        Hours already recorded against the name keep counting towards the
        day: they were worked. They simply stop having a bar of their own,
        which is what Day.without_task's note says.
        """
        self._apply_edit(self.days.get().without_task(name))

    def _on_add_task(self) -> None:
        name = self.add_entry.get_text().strip()
        if not name:
            # Not a refusal from the core, because the core never sees it.
            # An empty entry is the window's own business.
            self.message.set_text("Name the task first.")
            self.message.set_visible(True)
            return
        self.add_entry.set_text("")
        self._apply_edit(self.days.get().with_task(name))

    def _task_button(self, name: str, lead: str, title: str, trail: str):
        """
        One row of the picker: a marker, the name, and what it is worth.

        A ToggleButton with a box inside rather than a plain label, because
        the name has to shrink and the figure beside it must not. Built here
        rather than inline so the None row is the same shape as the others:
        it is a choice like any other and should not look like an afterthought.
        """
        button = Gtk.ToggleButton()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.get_style_context().add_class("focus-task-pick")

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        marker = Gtk.Label(label=lead, xalign=0)
        marker.get_style_context().add_class("focus-pick-marker")
        label = Gtk.Label(label=title, xalign=0)
        label.get_style_context().add_class("focus-pick-name")
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(NOTE_WIDTH_CHARS - 10)
        figure = Gtk.Label(label=trail, xalign=1)
        figure.get_style_context().add_class("focus-pick-figure")
        row.pack_start(marker, False, False, 0)
        row.pack_start(label, True, True, 0)
        row.pack_end(figure, False, False, 0)
        button.add(row)

        button.set_tooltip_text(title)
        button.connect("toggled", self._on_task, name)
        if name:
            # Only a real task. The None row is a choice, not a thing with
            # hours, so there is nothing to hand back and nothing to remove.
            button.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            button.connect("button-press-event", self._on_task_menu, name)
        return button

    def _on_task(self, button, name) -> None:
        """
        A click on a task, or on None.

        Both are saved. None used to delete the file, which is how "I have
        not chosen" and "I chose nothing" became the same state on disk; they
        are opposite answers to whether a session may start, so they are now
        two different files rather than one file and its absence.

        Clicking the live one again does nothing rather than clearing it.
        There is no way back to having chosen nothing, by design: that state
        exists at the start of a day and is meant to be left.
        """
        if self._setting_task:
            return
        if not button.get_active():
            self._setting_task = True
            button.set_active(True)
            self._setting_task = False
            return
        if name:
            self.choices.save(Chosen(name=name, set_wall_ms=now_wall_ms()))
        else:
            self.choices.save(Chosen.none_at(now_wall_ms()))
        self.refresh_tasks()

    def _on_target(self, button, minutes) -> None:
        if self._setting_target:
            return
        if not button.get_active():
            # Refusing to leave nothing selected: a target has to be
            # something, so clicking the live one again does nothing rather
            # than clearing it.
            self._setting_target = True
            button.set_active(True)
            self._setting_target = False
            return
        self._setting_target = True
        for key, other in self.target_buttons.items():
            if other is not button:
                other.set_active(False)
        self._setting_target = False
        self.target_minutes = minutes
        self.custom_row.set_visible(minutes is None)
        self._refresh_plan()

    def _chosen_target(self) -> int:
        if self.target_minutes is None:
            return int(self.custom_minutes.get_value())
        return int(self.target_minutes)

    def _refresh_plan(self) -> None:
        """What the chosen target would actually give you, before you press play."""
        base = FocusSettings(focus_minutes=int(self.block_minutes.get_value()))
        chosen = plan_for_target(self._chosen_target(), base)
        self.plan_label.set_text(chosen.describe())

    def _chosen_task_url(self) -> str:
        """
        Where the task you picked is worked, or empty.

        Read at the moment of a window switch rather than cached, because
        the choice changes through the day and a copy taken at startup
        would keep sending you to this morning's conversation.
        """
        day = self.days.get()
        picked = chosen_task(day, self.choices.load(), day_start_wall_ms(now_wall_ms()))
        return picked.mirror if picked is not None else ""

    def _on_details(self, _button) -> None:
        """
        Open the history window, or raise the one already open.

        Kept rather than rebuilt, so clicking twice does not leave two
        windows drawing the same chart. present() on an existing one is what
        a second click should do, and it also brings it back if it went
        behind the timer, which is always on top.
        """
        existing = getattr(self, "_details", None)
        if existing is not None:
            try:
                existing.refresh()
                existing.present()
                return
            except Exception:
                # The window was closed and destroyed. Fall through and
                # build a new one rather than holding a dead reference.
                self._details = None

        from .details import DetailsWindow

        window_ = DetailsWindow(store=self.tracker.store)
        window_.connect("destroy", self._on_details_closed)
        self._details = window_
        window_.show_all()

    def _on_details_closed(self, _window) -> None:
        self._details = None

    def _control(self, label: str, handler) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.get_style_context().add_class("focus-control")
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.connect("clicked", handler)
        return button

    def _close_control(self, handler) -> Gtk.Button:
        """
        The close button, built to look like every other one on the desktop.

        The icon comes from the system theme rather than being drawn as a
        character, so it is the same glyph at the same weight as the close
        button on every other window. A cross typed as text is recognisably
        not one: it sits on the text baseline, it takes the font's weight,
        and it is the detail that made this read as a third action in a row
        of actions rather than as the way out.

        It falls back to the character when the theme has no such icon,
        because a missing icon in GTK renders as a broken image, and a
        broken image where the close button should be is worse than a cross.
        """
        button = Gtk.Button()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_focus_on_click(False)
        theme = Gtk.IconTheme.get_default()
        if theme is not None and theme.has_icon(CLOSE_ICON):
            button.add(Gtk.Image.new_from_icon_name(CLOSE_ICON, Gtk.IconSize.MENU))
        else:
            button.add(Gtk.Label(label="\u2715"))
        button.get_style_context().add_class("focus-close")
        button.set_size_request(CLOSE_SIZE, CLOSE_SIZE)
        button.set_valign(Gtk.Align.CENTER)
        button.connect("clicked", handler)
        return button

    def _on_enter(self, _widget, _event):
        self._set_hovered(True)
        return False

    def _on_leave(self, _widget, event):
        # Moving the pointer onto a child widget fires a leave on the window
        # with detail INFERIOR. Treating that as leaving would make the row
        # fade out the moment you reached a button, which is the one time it
        # must not.
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self._set_hovered(False)
        return False

    def _set_hovered(self, hovered: bool) -> None:
        if hovered == self._hovered:
            return
        # Only remembered now. The row used to be made insensitive while it
        # was invisible, so an unseen button could not be clicked; it is never
        # invisible any more, so tying its sensitivity to the pointer would
        # just mean the buttons stop working whenever you move the mouse away
        # from the window to click them from elsewhere.
        #
        # The flag itself still matters: the drag code reads it, and so does
        # the test that moving onto a button is not leaving the window.
        self._hovered = hovered

    def _run_privileged(self, arguments: list[str]) -> None:
        """
        Starting and stopping both need root, and both go through pkexec.

        Popen rather than run, so the timer keeps counting while the password
        dialog is up. Nothing here reads the result: the next tick is 250ms
        away and will show whatever actually happened, which is a more honest
        report than anything this could print.
        """
        try:
            subprocess.Popen(
                ["pkexec"] + entry.focusctl() + arguments,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def _on_start(self, _button) -> None:
        self._run_privileged([
            "start",
            "--target", str(self._chosen_target()),
            "--focus", str(int(self.block_minutes.get_value())),
        ])

    def _on_stop(self, _button) -> None:
        self._run_privileged(["stop"])

    def _on_settings(self, _button) -> None:
        """
        Fold the settings away, or bring them back.

        Open is the default and this folds it, which is the reverse of what
        it used to be. The reason is that the task picker lives in there, a
        session may not start without a task, and a control you have to
        discover before you can start is a control that will be missed.

        The window is resized back down to its natural height on folding,
        because GTK keeps whatever size it was given and the card would
        otherwise stay as tall as the panel with nothing in the space.
        """
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        """Fold state, applied to the widgets and remembered for next time."""
        self._collapsed = bool(collapsed)
        if self._collapsed:
            self.settings.hide()
            self.settings.set_no_show_all(True)
            self.resize(1, 1)
        else:
            # no_show_all has to come off first. It does not merely stop the
            # window's show_all from reaching in here, it stops show_all on
            # this widget as well, so the panel became visible with every one
            # of its children still hidden: the window grew by a few pixels
            # and showed nothing at all.
            self.settings.set_no_show_all(False)
            self.settings.show_all()
            self.custom_row.set_visible(self.target_minutes is None)
            self._refresh_plan()
            self.refresh_tasks()
        self._refresh_fold_label()

    def _refresh_fold_label(self) -> None:
        caret = "\u25b8" if self._collapsed else "\u25be"
        self.settings_toggle.set_label(f"{caret}  Settings")
        self.settings_toggle.set_tooltip_text(
            "Show the task picker and the plan" if self._collapsed
            else "Fold the settings away"
        )

    def _on_key(self, _widget, event):
        # Kept for the case where something does give this window the
        # keyboard, though set_accept_focus(False) means normally nothing will.
        if event.keyval in (Gdk.KEY_Escape, Gdk.KEY_q):
            self._on_close()
            return True
        return False

    def _on_close(self, *_args):
        """
        Close, or hide if closing would strand the session.

        This window is the only thing on this machine that watches whether
        you are working, and since the effort clock a focus phase advances by
        nothing else. A timer that quit mid session would leave a block that
        no amount of typing could ever finish, and the only way out of it
        would be the password. So mid session the window goes away and the
        process does not: the countdown, the tracking and the claim carry on
        with nothing on screen.

        Launching the timer again brings it back, which is what the knock on
        the instance socket is for. Quitting outright is still available and
        still costs a password, by ending the session with focusctl stop.
        """
        _save_layout(*self.get_position(), self._collapsed)
        if self._closes:
            Gtk.main_quit()
            return True
        self._hidden = True
        self.hide()
        return True

    def reveal(self) -> bool:
        """
        Come back on screen. Returns True, so it can be a GLib callback.

        Called when another copy of the timer is launched and finds this one
        already holding the name. Showing the window that exists is the
        honest answer to "I want the timer": it is already running, and the
        thing the user wanted was to see it.
        """
        answer_knocks()
        self._hidden = False
        if self._shown:
            self.show()
            self.present()
        return True

    def apply(self, state: OverlayState) -> None:
        """
        Render a state. Called on a timer, and by tests directly.

        The window stays on screen with no session running, showing Ready,
        which is a change from hiding itself. It had to be: the play button
        lives here, and a button on a hidden window cannot be pressed. Right
        click still closes it.
        """
        if state.visible:
            self.label.set_text(state.label)
            self.clock.set_text(state.clock)
            self.detail.set_text(state.detail)
            self.bar.set_fraction(state.session_fraction)
        else:
            self.label.set_text("Focus")
            self.clock.set_text("Ready")
            self.detail.set_text(state.detail)
            self.bar.set_fraction(0.0)
        # An empty track with nothing running is a bar's worth of room
        # saying nothing. It is the session's progress, so it belongs to a
        # session.
        self.bar.set_visible(state.visible)

        idle = self.clock.get_style_context()
        if state.visible:
            idle.remove_class("focus-idle")
        else:
            idle.add_class("focus-idle")
        # Set only when it changes. Calling set_tooltip_text while a tooltip
        # is showing restarts it, so doing it on every tick kept it on screen
        # for good.
        tooltip = state.tooltip + "   (drag to move)"
        if tooltip != self._tooltip:
            self.set_tooltip_text(tooltip)
            self._tooltip = tooltip

        suffix = {ACCENT_FOCUS: "focus", ACCENT_BREAK: "break"}.get(state.accent, "idle")
        if suffix != self._accent_class:
            # Four widgets take the hue, not just the bar. Swapped rather than
            # recomputed, because adding a class that is already there is free
            # but removing one that is not logs a warning on every tick.
            for widget, prefix in (
                (self.card, "card"),
                (self.clock, "clock"),
                (self.label, "label"),
                (self.bar, "accent"),
            ):
                context = widget.get_style_context()
                if self._accent_class:
                    context.remove_class(f"{prefix}-{self._accent_class}")
                context.add_class(f"{prefix}-{suffix}")
            self._accent_class = suffix

        if self._hidden:
            # Hidden on purpose, mid session. Everything above still ran, so
            # the labels are current for the moment it comes back, and the
            # tick that calls this is still reporting the effort that keeps
            # the session moving.
            return

        if not self._shown:
            self.show_all()
            # After show_all, which would otherwise override the fold: the
            # panel is a normal child and show_all shows every child.
            self.set_collapsed(self._collapsed)
            # And the door, for the same reason and more sharply: show_all
            # makes both sides of the stack visible, so it settles on the
            # first one, which is the timer. Deciding before showing does
            # not survive this; deciding after it does.
            self.refresh_account()
        if self.settings.get_visible():
            self.refresh_billing()
            self._shown = True
            if not self._placed:
                # After showing, so get_size() reports what the contents
                # actually need rather than the requested default.
                self._place()
                self._placed = True

    def apply_tasks(self, board) -> None:
        """
        One strip per task, rebuilt only when the names change.

        The labels are compared rather than the whole board because the
        figures move four times a second and the task list almost never does.
        """
        labels = tuple(row.label for row in board.tasks)
        if labels != self._task_labels:
            # Every child, not just the strips: the rules between them are
            # children too, and removing only the strips would leave a stack
            # of orphaned lines behind every rename.
            for child in self.task_box.get_children():
                self.task_box.remove(child)
            self.task_strips = [BarStrip() for _ in labels]
            for index, strip in enumerate(self.task_strips):
                # Between, not under. A rule after the last task would be a
                # line with nothing below it, and the section already has a
                # stronger one there.
                if index:
                    self.task_box.pack_start(
                        hairline(top=0, bottom=5, faint=True), False, False, 0
                    )
                self.task_box.pack_start(strip.box, False, False, 0)
            self._task_labels = labels
            if self.task_strips:
                self.task_box.show_all()

        for strip, row in zip(self.task_strips, board.tasks):
            strip.apply(row)

        self.note.set_text(board.note)
        self.note.set_visible(bool(board.note))

    def apply_segments(self, board: SegmentBoard) -> None:
        """The plan as blocks, or nothing at all when none is running."""
        self.segments.apply(board)
        if board.any:
            self.segments.show()
            self.segments.caption.set_visible(bool(board.caption))
        else:
            self.segments.box.hide()

    def apply_desk(self, row) -> None:
        """
        How much of this session you were really here for, or nothing at all
        before any focus time has passed.
        """
        if row is None:
            self.desk_strip.box.hide()
            return
        self.desk_strip.apply(row)
        self.desk_strip.show()

    def apply_holding(self, state) -> None:
        self.holding.set_text(f"Holding {state.holding}" if state.visible else "")
        self.holding.set_tooltip_text(state.holding)
        self.holding.set_visible(state.visible)

    def apply_day(self, row) -> None:
        """The day's strip, drawn exactly like a task's."""
        self.day_strip.apply(row)
        self.day_strip.show()

    def apply_badge(self, badge: Badge) -> None:
        """Show the tracked time, and whether it is counting at this moment."""
        self.studied.set_text(badge.text)
        if badge.state != self._badge_state:
            context = self.studied.get_style_context()
            if self._badge_state:
                context.remove_class(f"studied-{self._badge_state}")
            context.add_class(f"studied-{badge.state}")
            self._badge_state = badge.state

    def apply_controls(self, session=None, wall_ms=None, boot_ms=None) -> None:
        """Enable what can be done right now, and say why not when it cannot."""
        if wall_ms is None:
            stored = self.store.load()
            session = stored.session if stored else None
            wall_ms, boot_ms = now_wall_ms(), now_boot_ms()
        day = self.days.get()
        controls = controls_for(
            session=session,
            effective_ms=effective_now(session, wall_ms, boot_ms, self.clocks),
            hovered=self._hovered,
            day=day,
            choice=choice_state(day, self.choices.load(), day_start_wall_ms(wall_ms)),
        )
        self.start_button.set_sensitive(controls.can_start)
        self.stop_button.set_sensitive(controls.can_stop)
        self.start_button.set_tooltip_text(controls.start_tooltip)
        self.stop_button.set_tooltip_text(controls.stop_tooltip)
        self._closes = controls.closes
        self.close_button.set_tooltip_text(controls.close_tooltip)
        self.details_button.set_tooltip_text("Show the last few weeks")
        self.blocked.set_text(controls.blocked_reason)
        self.blocked.set_visible(bool(controls.blocked_reason))

    def tick(self) -> bool:
        """
        One update, and the handler of last resort around it.

        Always keeps the timer alive. A GLib timeout whose Python callback
        raises is removed: PyGObject prints the traceback and the source is
        gone, so the window goes on existing while nothing ever ticks again.
        With the effort clock that is not a cosmetic fault. Nothing else on
        this machine reports effort, so a timer that has stopped ticking is a
        focus phase that no amount of work can finish, and the only way out
        is the password. It happened, and the traceback went to /dev/null.

        So one bad tick costs one tick. The problem is written where it can
        be read, and the next tick runs.
        """
        try:
            return self._tick()
        except Exception as problem:
            # Deliberately everything, including what should be impossible.
            # The alternative to catching a surprise here is a timer that
            # silently stops counting, which is strictly worse than any
            # wrong number it might draw on the next tick.
            self.troubles.say(f"the tick failed and was skipped: {problem!r}")
            return True

    def _tick(self) -> bool:
        """
        One update. Returns False when it has rescheduled itself at a new
        interval, which is how a GLib timeout changes period: the source has a
        fixed one, so a different rate means replacing it.

        The session and the clock are read once here and passed down, rather
        than read again by each of the three things that need them. Reading
        the clock twice in one tick is how the countdown and the tracked time
        would come to disagree about which second it is.
        """
        stored = self.store.load()
        session = stored.session if stored else None
        wall_ms, boot_ms = now_wall_ms(), now_boot_ms()
        # Read once here and passed down, like the clock beside it, so the
        # countdown, the strip and the tracker cannot disagree about how far
        # through the session they are within one tick.
        clock = clock_now(session, self.clocks)
        effort = effort_from(clock, session, wall_ms, boot_ms)
        # The phones, on the same tick as everything else. Only while the
        # panel is open: it is a request to the daemon, and a window folded
        # away is not a window anybody is reading a list in.
        if self.settings.get_visible():
            self.refresh_phones(wall_ms)
        # Not only while the panel is open: this decides which side of the
        # door the window is on, and a signed out window must not sit
        # there showing a timer until somebody happens to open Settings.
        # It reads one small file, so the cost is nothing.
        self.refresh_account()
        # A session that arrived from the phone brings the task the phone
        # insisted on before it would start. Taking it as the choice here is
        # what makes the two devices credit the same hours to the same thing;
        # without it a phone started session was tracked against nothing.
        # adopt_choice decides whether it counts and writes nothing when it
        # does not, so this is a no-op on every tick but the first.
        if stored is not None:
            adopted = adopt_choice(
                self.days.get(),
                self.choices.load(),
                stored.allowlist.task,
                stored.session.start.wall_ms,
            )
            if adopted is not None:
                self.choices.save(adopted)

        live = self.tracker.sample(
            session, wall_ms, boot_ms, effort,
            task=stored.allowlist.task if stored else "",
            day=self.days.get(),
            active=self.active.load(),
            chosen=self.choices.load(),
        )
        # Drawn after the tracker and not before it, because the countdown is
        # the banked figure plus the part of this machine's own measurement
        # the daemon has not paid for yet, and the tracker is what holds that
        # measurement. It is handed the banked figure in return: it decides
        # what to write down, and nothing decides anything on a prediction.
        drawn_ms = drawn_from(
            clock, session, wall_ms, boot_ms, self._boot_id,
            live.studied.worked_ms if live.studied else 0,
        )
        state = overlay_state(
            session=session,
            effective_ms=drawn_ms,
            now_wall_ms=wall_ms,
            blocking=stored.allowlist.freeze if stored else (),
        )
        self.apply(state)
        self.apply_segments(segments_for(session, drawn_ms))
        board = bars_for(self.days.get(), live)
        self.apply_badge(studied_badge(live))
        self.apply_day(board.day)
        self.apply_desk(board.desk)
        self.apply_tasks(board)
        self.apply_holding(state)
        # What the daemon said when the figures last went out. It is the
        # only channel that carries a browser's request, which lives in the
        # daemon's memory and is written nowhere.
        self._apply_unlock(self.reporter.answer.get("unlock"))
        self.reporter.report(
            now_wall_ms=wall_ms,
            day_start_wall_ms=day_start_wall_ms(wall_ms),
            worked_ms=live.worked_today_ms,
            by_task=live.today_by_task,
            chosen=live.chosen,
            # The claim, which is what moves the focus phase along. The
            # session's own worked total rather than the day's: the day spans
            # several sittings and the clock is about this one.
            session_start_wall_ms=session.start.wall_ms if session else 0,
            session_worked_ms=live.studied.worked_ms if live.studied else 0,
        )
        self.history.report(
            now_wall_ms=wall_ms,
            today_start_wall_ms=day_start_wall_ms(wall_ms),
            records=self.tracker.all_records(),
            daily_minutes=self.days.get().daily_minutes,
        )
        # Whatever the two reporters have to say about not getting through.
        # The note has existed since they were written and nothing has ever
        # read it, which is how a reporter that had stopped talking to the
        # daemon went unnoticed for an afternoon.
        for what, sender in (("figures", self.reporter), ("chart", self.history)):
            if sender.note:
                self.troubles.say(f"the {what} are not reaching the daemon: {sender.note}")
        self.cable.check(wall_ms)
        self.apply_controls(session, wall_ms, boot_ms)
        self._shrink_to_fit()
        wanted = tick_interval(state.visible)
        if wanted != self._interval:
            self.schedule(wanted)
            return False
        return True

    def _shrink_to_fit(self) -> None:
        """
        Pull the window back to the height its contents actually need.

        GTK keeps whatever size a window has been given, so a card that was
        once tall stays tall: hiding the block strip at the end of a session
        left an inch of empty space under the settings with nothing in it.
        Only when the natural height has moved, because resizing four times
        a second is a window that shimmers.
        """
        if not self._shown or self._hidden:
            return
        natural = self.get_preferred_height()[1]
        if natural != self._natural_height:
            self._natural_height = natural
            self.resize(1, 1)

    def schedule(self, interval_ms: int) -> None:
        self._interval = interval_ms
        GLib.timeout_add(interval_ms, self.tick)

    def current_state(self) -> OverlayState:
        stored = self.store.load()
        session = stored.session if stored else None
        wall_ms, boot_ms = now_wall_ms(), now_boot_ms()
        return overlay_state(
            session=session,
            effective_ms=effective_now(session, wall_ms, boot_ms, self.clocks),
            now_wall_ms=wall_ms,
            blocking=stored.allowlist.freeze if stored else (),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="focus-overlay", description="A floating timer pinned above other windows"
    )
    parser.add_argument("--session", default=str(SessionStore().path))
    parser.add_argument("--activity", default=None,
                        help="tracked hours json (default the user's state directory)")
    parser.add_argument(
        "--print-state", action="store_true",
        help="print what would be shown and exit, without opening a window",
    )
    args = parser.parse_args(argv)

    store = SessionStore(args.session)
    if args.print_state:
        stored = store.load()
        session = stored.session if stored else None
        wall_ms, boot_ms = now_wall_ms(), now_boot_ms()
        state = overlay_state(
            session=session,
            effective_ms=effective_now(session, wall_ms, boot_ms),
            now_wall_ms=wall_ms,
            blocking=stored.allowlist.freeze if stored else (),
        )
        for field, value in vars(state).items():
            print(f"{field}: {value}")
        print(f"tooltip: {state.tooltip}")
        # read_only_live rather than a Tracker, so asking what it would show
        # cannot add to your recorded hours.
        live = read_only_live(
            ActivityStore(args.activity), session, wall_ms,
            effort_now(session, wall_ms, boot_ms),
        )
        print(f"studied: {studied_badge(live).text or '(nothing)'}")
        print(f"today: {live.worked_today_ms} ms")
        return 0

    # Claimed before any window is built. Every way of launching this, the
    # drawer entry, the autostart file and the command line, ends up here, so
    # one copy running is enforced in the one place they all pass through. Without it each
    # launch drew another always on top window and polled four times a second
    # alongside the last, which is a way to make a desktop unusable by
    # clicking one button repeatedly.
    if not claim(OVERLAY_INSTANCE):
        # Knocked rather than only reported, because the copy that holds the
        # name may be hidden: closing the timer mid session hides it instead
        # of quitting, and without this, launching it again would say it is
        # running and leave the screen as empty as it found it.
        shown = knock(OVERLAY_INSTANCE)
        print(
            "The floating timer is already running"
            + (", and has been asked to show itself." if shown else "."),
            file=sys.stderr,
        )
        # Not a failure: what was asked for, a timer on screen, is already
        # true. Exiting non zero would make the desktop file report an error.
        return 0

    overlay = Overlay(
        store,
        Tracker(ActivityStore(args.activity)) if args.activity else None,
    )
    instance = held_socket()
    if instance is not None:
        # The other end of the knock above. One watch for the life of the
        # process, on the socket that is already the single instance lock.
        GLib.io_add_watch(
            instance.fileno(), GLib.IO_IN, lambda *_: overlay.reveal()
        )
    overlay.tick()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
