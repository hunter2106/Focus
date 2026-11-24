"""
The main window: what is running, and the two buttons that change it.

An ordinary Wayland window, unlike the overlay. Nothing here needs to be
pinned above anything, so there is no reason to force it onto XWayland and
inherit the fuzziness that comes with that on a scaled display.

It reads the session straight from /etc/focus/session.json, which is world
readable, and works out the phase with the same pure code the daemon uses. So
showing the timer needs no privileges and no talking to the daemon at all.

Changing the session is different. Starting and stopping both need root, and
rather than refusing or asking you to go to a terminal, both go through
pkexec, which is the desktop's own way of asking for a password. Stopping
therefore still costs a password, which is the whole point of the design.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import entry  # noqa: E402
from .single import OVERLAY_INSTANCE, is_running  # noqa: E402
from .core.display import summary  # noqa: E402
from .core.plan import FocusSettings  # noqa: E402
from .daemon import now_boot_ms, now_wall_ms  # noqa: E402
from .store import SessionStore  # noqa: E402

GLib.set_prgname("focus")
GLib.set_application_name("Focus")

TICK_MS = 500

STYLE = b"""
.focus-heading { font-size: 15px; font-weight: bold; }
.focus-clock { font-family: monospace; font-size: 48px; font-weight: bold; }
.focus-dim { color: alpha(currentColor, 0.6); font-size: 11px; }
.focus-error { color: #dc2626; font-size: 11px; }
"""


class Window(Gtk.Window):
    def __init__(self, store: SessionStore):
        super().__init__(title="Focus")
        self.store = store
        self.set_default_size(360, 300)
        self.set_resizable(False)

        provider = Gtk.CssProvider()
        provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{side}")(18)

        self.heading = Gtk.Label(xalign=0)
        self.heading.get_style_context().add_class("focus-heading")
        self.phase = Gtk.Label(xalign=0)
        self.phase.get_style_context().add_class("focus-dim")
        self.clock = Gtk.Label(label="")
        self.clock.get_style_context().add_class("focus-clock")
        self.bar = Gtk.ProgressBar()
        self.plan = Gtk.Label(xalign=0)
        self.plan.get_style_context().add_class("focus-dim")
        self.blocking = Gtk.Label(xalign=0, wrap=True)
        self.blocking.get_style_context().add_class("focus-dim")
        self.message = Gtk.Label(xalign=0, wrap=True)
        self.message.get_style_context().add_class("focus-error")

        outer.pack_start(self.heading, False, False, 0)
        outer.pack_start(self.phase, False, False, 0)
        outer.pack_start(self.clock, False, False, 6)
        outer.pack_start(self.bar, False, False, 0)
        outer.pack_start(self.plan, False, False, 0)
        outer.pack_start(self.blocking, False, False, 0)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.pack_start(Gtk.Label(label="Focus"), False, False, 0)
        self.minutes = Gtk.SpinButton.new_with_range(
            FocusSettings.__dataclass_fields__["focus_minutes"].default, 180, 5
        )
        self.minutes.set_value(25)
        controls.pack_start(self.minutes, False, False, 0)
        controls.pack_start(Gtk.Label(label="min"), False, False, 0)

        self.start_button = Gtk.Button(label="Start")
        self.start_button.connect("clicked", self._on_start)
        self.stop_button = Gtk.Button(label="Stop")
        self.stop_button.connect("clicked", self._on_stop)
        controls.pack_end(self.stop_button, False, False, 0)
        controls.pack_end(self.start_button, False, False, 0)
        outer.pack_start(controls, False, False, 6)

        self.timer_button = Gtk.Button(label="Show the floating timer")
        self.timer_button.connect("clicked", self._on_overlay)
        outer.pack_start(self.timer_button, False, False, 0)
        outer.pack_start(self.message, False, False, 0)

        self.add(outer)
        self.connect("destroy", Gtk.main_quit)
        self.tick()

    # Reading

    def tick(self) -> bool:
        stored = self.store.load()
        session = stored.session if stored else None
        lines = summary(
            session=session,
            now_wall_ms=now_wall_ms(),
            now_boot_ms=now_boot_ms(),
            task=stored.allowlist.task if stored else "",
            blocking=stored.allowlist.freeze if stored else (),
        )
        self.heading.set_text(lines.heading)
        self.phase.set_text(lines.phase)
        self.clock.set_text(lines.clock or "--:--")
        self.plan.set_text(lines.plan)
        self.blocking.set_text("Holding: " + lines.blocking)

        snapshot = session.snapshot(now_wall_ms(), now_boot_ms()) if session else None
        self.bar.set_fraction(snapshot.fraction_done if snapshot else 0.0)

        running = snapshot is not None
        self.start_button.set_sensitive(not running)
        self.stop_button.set_sensitive(running)
        self.minutes.set_sensitive(not running)
        return True

    # Changing

    def _run_privileged(self, arguments: list[str]) -> None:
        """
        Run focusctl as root through pkexec.

        pkexec rather than sudo because this is a desktop button and the
        desktop's own password dialog is the right surface for one. It also
        keeps the barrier the design depends on: stopping a session still
        costs a password, it is just no longer a trip to a terminal.
        """
        command = ["pkexec"] + entry.focusctl() + arguments
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.message.set_text(f"Could not run it: {error}")
            return
        if result.returncode == 126:
            # pkexec's own code for a dialog that was dismissed or refused.
            self.message.set_text("Cancelled.")
            return
        if result.returncode != 0:
            self.message.set_text((result.stderr or result.stdout).strip()[:300])
            return
        self.message.set_text("")
        self.tick()

    def _on_start(self, _button) -> None:
        self._run_privileged(["start", "--focus", str(int(self.minutes.get_value()))])

    def _on_stop(self, _button) -> None:
        self._run_privileged(["stop"])

    def _on_overlay(self, _button) -> None:
        # Asked before spawning, so clicking twice says something rather than
        # looking like it did nothing. The timer refuses to start twice on its
        # own as well; this is for telling you why, not for deciding.
        if is_running(OVERLAY_INSTANCE):
            self.message.set_text(
                "The floating timer is already running. It stays hidden until "
                "a focus phase starts.",
            )
            return
        try:
            subprocess.Popen(
                entry.overlay(),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.message.set_text("")
        except OSError as error:
            self.message.set_text(f"Could not start the timer: {error}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="focus", description="Focus, the PC half")
    parser.add_argument("--session", default=str(SessionStore().path))
    args = parser.parse_args(argv)

    window = Window(SessionStore(args.session))
    window.show_all()
    GLib.timeout_add(TICK_MS, window.tick)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
