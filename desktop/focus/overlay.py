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
tested, so the overlay and the main window cannot disagree about the time
remaining because neither of them works it out.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

# Set before gi touches a display, or GDK picks Wayland and the window cannot
# be pinned above anything.
os.environ.setdefault("GDK_BACKEND", "x11")

import gi  # noqa: E402

# Both namespaces have to be pinned. Requiring only Gtk lets the Gdk import
# resolve to the newest installed, which is 4.0 here, and the two cannot be
# loaded in one process.
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gdk, Gtk  # noqa: E402

from . import entry  # noqa: E402
from .core.display import (  # noqa: E402
    ACCENT_BREAK,
    ACCENT_FOCUS,
    BAR_UNKNOWN,
    Badge,
    OverlayState,
    bars_for,
    controls_for,
    overlay_state,
    studied_badge,
    tick_interval,
)
from .core.geometry import Drag, Rect, clamp_to_monitors  # noqa: E402
from .single import OVERLAY_INSTANCE, claim  # noqa: E402
from .daemon import now_boot_ms, now_wall_ms  # noqa: E402
from .store import SessionStore  # noqa: E402
from .tracking import (  # noqa: E402
    ActiveStore,
    ActivityStore,
    ChoiceStore,
    DayCache,
    Tracker,
    read_only_live,
)

# Sets WM_CLASS, which is what everything else on the desktop uses to name a
# window. Without it the class is taken from the script and reads overlay.py.
GLib.set_prgname("focus-overlay")
GLib.set_application_name("Focus timer")
Gdk.set_program_class("Focus")

POSITION_PATH = pathlib.Path.home() / ".config" / "focus" / "overlay.json"

STYLE = b"""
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
}
.card-focus {
  border-color: rgba(249, 115, 22, 0.55);
  background-image: linear-gradient(to bottom, #2e1d10, #17151a);
  box-shadow: 0 0 16px 2px rgba(249, 115, 22, 0.22);
}
.card-break {
  border-color: rgba(34, 197, 94, 0.55);
  background-image: linear-gradient(to bottom, #11291b, #15181a);
  box-shadow: 0 0 16px 2px rgba(34, 197, 94, 0.20);
}
.card-idle {
  border-color: rgba(255, 255, 255, 0.14);
  background-image: linear-gradient(to bottom, #232329, #16161a);
}

.focus-clock {
  font-family: monospace;
  font-size: 28px;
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

.focus-label { font-size: 11px; font-weight: bold; letter-spacing: 0.08em; }
.label-focus { color: #fb923c; }
.label-break { color: #4ade80; }
.label-idle  { color: rgba(250, 250, 250, 0.45); }

.focus-detail { font-size: 10px; color: rgba(250, 250, 250, 0.40); }

/*
 * The tracked time, and whether it is counting right now. A filled dot while
 * your last input was recent enough to count, hollow once it was not, so the
 * one thing that is easy to get wrong about this feature, whether a pause is
 * being counted, is visible without hovering or opening anything.
 */
.focus-studied { font-size: 10px; font-weight: bold; letter-spacing: 0.04em; }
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
.focus-day trough, .focus-day progress { min-height: 2px; }
.focus-day progress { background-color: #4ade80; }
.focus-day-unknown progress { background-color: rgba(250, 250, 250, 0.18); }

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

progressbar trough { min-height: 4px; background-color: rgba(255, 255, 255, 0.08); }
progressbar progress { min-height: 4px; border-radius: 2px; }
.accent-focus progress { background-color: #f97316; }
.accent-break progress { background-color: #22c55e; }
.accent-idle progress  { background-color: rgba(255, 255, 255, 0.18); }
"""


def _load_position() -> tuple[int, int] | None:
    try:
        raw = json.loads(POSITION_PATH.read_text())
        return int(raw["x"]), int(raw["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_position(x: int, y: int) -> None:
    try:
        POSITION_PATH.parent.mkdir(parents=True, exist_ok=True)
        POSITION_PATH.write_text(json.dumps({"x": int(x), "y": int(y)}) + "\n")
    except OSError:
        pass


class Overlay(Gtk.Window):
    def __init__(self, store: SessionStore, tracker: Tracker | None = None):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.store = store
        # This process is the one that counts the time, and it is the only one
        # that may: two of them would credit the same second twice. It is this
        # one because it is single instanced by the lock claimed in main()
        # before any window exists, and because it is already ticking anyway.
        # The main window and focusctl read the file it keeps.
        self.tracker = tracker if tracker is not None else Tracker()
        # Both are read only. The timer is the single writer of your hours,
        # and these are the two inputs that say which task a second belongs
        # to: the list you configured, and the page the browser published.
        self.days = DayCache()
        self.active = ActiveStore()
        self.choices = ChoiceStore()
        self._badge_state = ""
        self._shown = False
        self._accent_class = ""
        self._interval = 0
        self._drag: Drag | None = None
        self._placed = False
        self._hovered = False
        self._tooltip = ""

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

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.get_style_context().add_class("focus-overlay")

        self.card = box
        self.label = Gtk.Label(label="Focus")
        self.label.get_style_context().add_class("focus-label")
        self.clock = Gtk.Label(label="0:00")
        self.clock.get_style_context().add_class("focus-clock")
        self.detail = Gtk.Label(label="")
        self.detail.get_style_context().add_class("focus-detail")
        self.studied = Gtk.Label(label="")
        self.studied.get_style_context().add_class("focus-studied")

        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        self.bar.set_size_request(-1, 3)

        self.day_bar = Gtk.ProgressBar()
        self.day_bar.set_show_text(False)
        self.day_bar.set_size_request(-1, 2)
        self.day_bar.get_style_context().add_class("focus-day")
        self._day_state = ""

        for widget in (self.label, self.clock, self.detail, self.studied,
                       self.bar, self.day_bar):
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
        self.settings_button = self._control("\u2699", self._on_settings)
        for button in (self.start_button, self.stop_button, self.settings_button):
            self.controls.pack_start(button, False, False, 0)
        box.pack_start(self.controls, False, False, 0)
        # Both, and from the start. Setting only the opacity leaves an
        # invisible row that still takes clicks, which is the exact trap this
        # was meant to avoid: a press lands on a button nobody can see
        # instead of starting a drag.
        self.controls.set_opacity(0.0)
        self.controls.set_sensitive(False)

        self.add(box)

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
        if event.button in (2, 3):
            self._on_close()
            return True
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
        _save_position(*self.get_position())
        return True

    def _control(self, label: str, handler) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.get_style_context().add_class("focus-control")
        button.set_relief(Gtk.ReliefStyle.NONE)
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
        self._hovered = hovered
        self.controls.set_opacity(1.0 if hovered else 0.0)
        # Insensitive while invisible, so an unseen button cannot be clicked
        # and a click there starts a drag instead, as it would anywhere else
        # on the window.
        self.controls.set_sensitive(hovered)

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
        self._run_privileged(["start"])

    def _on_stop(self, _button) -> None:
        self._run_privileged(["stop"])

    def _on_settings(self, _button) -> None:
        try:
            subprocess.Popen(
                entry.command("focus", "gui"),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def _on_key(self, _widget, event):
        # Kept for the case where something does give this window the
        # keyboard, though set_accept_focus(False) means normally nothing will.
        if event.keyval in (Gdk.KEY_Escape, Gdk.KEY_q):
            self._on_close()
            return True
        return False

    def _on_close(self, *_args):
        _save_position(*self.get_position())
        Gtk.main_quit()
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
            self.bar.set_fraction(state.progress)
        else:
            self.label.set_text("Focus")
            self.clock.set_text("Ready")
            self.detail.set_text(state.detail)
            self.bar.set_fraction(0.0)

        idle = self.clock.get_style_context()
        if state.visible:
            idle.remove_class("focus-idle")
        else:
            idle.add_class("focus-idle")
        # Set only when it changes. Calling set_tooltip_text while a tooltip
        # is showing restarts it, so doing it on every tick kept it on screen
        # for good.
        tooltip = state.tooltip + "   (drag to move, right click to close)"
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

        if not self._shown:
            self.show_all()
            self._shown = True
            if not self._placed:
                # After showing, so get_size() reports what the contents
                # actually need rather than the requested default.
                self._place()
                self._placed = True

    def apply_day(self, row) -> None:
        """
        The day's bar. Washed out when nothing is reporting which task you are
        on, so an unknown figure cannot be mistaken for a real zero.
        """
        self.day_bar.set_fraction(max(0.0, min(1.0, row.fraction)))
        wanted = "focus-day-unknown" if row.state == BAR_UNKNOWN else ""
        if wanted != self._day_state:
            context = self.day_bar.get_style_context()
            context.remove_class("focus-day-unknown")
            if wanted:
                context.add_class(wanted)
            self._day_state = wanted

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
        controls = controls_for(
            session=session,
            now_wall_ms=wall_ms,
            now_boot_ms=boot_ms,
            hovered=self._hovered,
        )
        self.start_button.set_sensitive(controls.can_start)
        self.stop_button.set_sensitive(controls.can_stop)
        self.start_button.set_tooltip_text(controls.start_tooltip)
        self.stop_button.set_tooltip_text(controls.stop_tooltip)
        self.settings_button.set_tooltip_text("Open the Focus window")

    def tick(self) -> bool:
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
        state = overlay_state(
            session=session,
            now_wall_ms=wall_ms,
            now_boot_ms=boot_ms,
            blocking=stored.allowlist.freeze if stored else (),
        )
        live = self.tracker.sample(
            session, wall_ms, boot_ms,
            task=stored.allowlist.task if stored else "",
            day=self.days.get(),
            active=self.active.load(),
            chosen=self.choices.load(),
        )
        self.apply(state)
        board = bars_for(self.days.get(), live)
        self.apply_badge(studied_badge(live))
        self.apply_day(board.day)
        self.apply_controls(session, wall_ms, boot_ms)
        wanted = tick_interval(state.visible)
        if wanted != self._interval:
            self.schedule(wanted)
            return False
        return True

    def schedule(self, interval_ms: int) -> None:
        self._interval = interval_ms
        GLib.timeout_add(interval_ms, self.tick)

    def current_state(self) -> OverlayState:
        stored = self.store.load()
        return overlay_state(
            session=stored.session if stored else None,
            now_wall_ms=now_wall_ms(),
            now_boot_ms=now_boot_ms(),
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
        state = overlay_state(
            session=stored.session if stored else None,
            now_wall_ms=now_wall_ms(),
            now_boot_ms=now_boot_ms(),
            blocking=stored.allowlist.freeze if stored else (),
        )
        for field, value in vars(state).items():
            print(f"{field}: {value}")
        print(f"tooltip: {state.tooltip}")
        # read_only_live rather than a Tracker, so asking what it would show
        # cannot add to your recorded hours.
        live = read_only_live(
            ActivityStore(args.activity), stored.session if stored else None,
            now_wall_ms(), now_boot_ms(),
        )
        print(f"studied: {studied_badge(live).text or '(nothing)'}")
        print(f"today: {live.worked_today_ms} ms")
        return 0

    # Claimed before any window is built. Every way of launching this, the
    # main window's button, the drawer entry's right click action, the
    # autostart file and the command line, ends up here, so one copy running
    # is enforced in the one place they all pass through. Without it each
    # launch drew another always on top window and polled four times a second
    # alongside the last, which is a way to make a desktop unusable by
    # clicking one button repeatedly.
    if not claim(OVERLAY_INSTANCE):
        print("The floating timer is already running.", file=sys.stderr)
        # Not a failure: what was asked for, a timer on screen, is already
        # true. Exiting non zero would make the desktop file report an error.
        return 0

    overlay = Overlay(
        store,
        Tracker(ActivityStore(args.activity)) if args.activity else None,
    )
    overlay.tick()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
