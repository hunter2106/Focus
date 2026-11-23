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

from .core.display import (  # noqa: E402
    ACCENT_BREAK,
    ACCENT_FOCUS,
    OverlayState,
    overlay_state,
    tick_interval,
)
from .daemon import now_boot_ms, now_wall_ms  # noqa: E402
from .store import SessionStore  # noqa: E402

# Sets WM_CLASS, which is what everything else on the desktop uses to name a
# window. Without it the class is taken from the script and reads overlay.py.
GLib.set_prgname("focus-overlay")
GLib.set_application_name("Focus timer")
Gdk.set_program_class("Focus")

POSITION_PATH = pathlib.Path.home() / ".config" / "focus" / "overlay.json"

STYLE = b"""
.focus-overlay {
  background-color: rgba(24, 24, 27, 0.88);
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.10);
}
.focus-clock {
  font-family: monospace;
  font-size: 26px;
  font-weight: bold;
  color: #fafafa;
}
.focus-label { font-size: 11px; color: rgba(250, 250, 250, 0.72); }
.focus-detail { font-size: 10px; color: rgba(250, 250, 250, 0.45); }
.accent-focus { background-color: #f97316; }
.accent-break { background-color: #22c55e; }
.accent-idle  { background-color: rgba(255, 255, 255, 0.2); }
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
    def __init__(self, store: SessionStore):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.store = store
        self._shown = False
        self._accent_class = ""
        self._interval = 0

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

        self.label = Gtk.Label(label="Focus")
        self.label.get_style_context().add_class("focus-label")
        self.clock = Gtk.Label(label="0:00")
        self.clock.get_style_context().add_class("focus-clock")
        self.detail = Gtk.Label(label="")
        self.detail.get_style_context().add_class("focus-detail")

        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        self.bar.set_size_request(-1, 3)

        for widget in (self.label, self.clock, self.detail, self.bar):
            box.pack_start(widget, False, False, 0)
        self.add(box)

        # Draggable, since it is undecorated and would otherwise be stuck,
        # and dismissible, which matters more. There is no titlebar and no
        # close button, and the window is pinned above everything, so without
        # a deliberate way out it would be a thing on screen that cannot be
        # removed. Right click quits, Escape quits, and delete-event is
        # handled for the case where something does send one.
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        self.connect("button-press-event", self._on_press)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", self._on_close)

        position = _load_position()
        if position:
            self.move(*position)
        else:
            self._place_top_right()

    def _place_top_right(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is None:
            return
        area = monitor.get_workarea()
        self.move(area.x + area.width - 160, area.y + 24)

    def _on_press(self, _widget, event):
        if event.button == 1:
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        if event.button in (2, 3):
            self._on_close()
            return True
        return False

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
        """Render a state. Called on a timer, and by tests directly."""
        if not state.visible:
            if self._shown:
                _save_position(*self.get_position())
                self.hide()
                self._shown = False
            return

        self.label.set_text(state.label)
        self.clock.set_text(state.clock)
        self.detail.set_text(state.detail)
        self.bar.set_fraction(state.progress)
        self.set_tooltip_text(state.tooltip + "   (drag to move, right click to close)")

        wanted = {ACCENT_FOCUS: "accent-focus", ACCENT_BREAK: "accent-break"}.get(
            state.accent, "accent-idle"
        )
        if wanted != self._accent_class:
            context = self.bar.get_style_context()
            if self._accent_class:
                context.remove_class(self._accent_class)
            context.add_class(wanted)
            self._accent_class = wanted

        if not self._shown:
            self.show_all()
            self._shown = True

    def tick(self) -> bool:
        """
        One update. Returns False when it has rescheduled itself at a new
        interval, which is how a GLib timeout changes period: the source has a
        fixed one, so a different rate means replacing it.
        """
        state = self.current_state()
        self.apply(state)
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
        return 0

    overlay = Overlay(store)
    overlay.tick()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
