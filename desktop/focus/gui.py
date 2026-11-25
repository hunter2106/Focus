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
from .core.display import bars_for, studied_lines, summary  # noqa: E402
from .core.plan import FocusSettings  # noqa: E402
from .core.target import (  # noqa: E402
    CUSTOM_RANGE,
    PRESET_MINUTES,
    plan_for_target,
    preset_label,
)
from .daemon import now_boot_ms, now_wall_ms  # noqa: E402
from .store import SessionStore  # noqa: E402
from .tracking import (  # noqa: E402
    ActivityStore,
    ChoiceStore,
    DayCache,
    read_only_live,
)

GLib.set_prgname("focus")
GLib.set_application_name("Focus")

TICK_MS = 500

STYLE = b"""
.focus-heading { font-size: 15px; font-weight: bold; }
.focus-clock { font-family: monospace; font-size: 48px; font-weight: bold; }
.focus-dim { color: alpha(currentColor, 0.6); font-size: 11px; }
.focus-studied { font-size: 12px; font-weight: bold; }
.focus-error { color: #dc2626; font-size: 11px; }
.focus-bar-label { font-size: 11px; }
.focus-note { color: alpha(currentColor, 0.7); font-size: 11px; font-style: italic; }

/* One colour per state, and the states are named in display.py so this file
   owns the palette and that one owns the meaning. Green for the day and for a
   finished task, amber for the task to be on now, grey for the rest, and a
   washed out bar for a figure nothing is reporting, which must not look like
   a real zero. */
progressbar.bar-day progress     { background-color: #4ade80; }
progressbar.bar-current progress { background-color: #38bdf8; }
progressbar.bar-done progress    { background-color: #22c55e; }
progressbar.bar-next progress    { background-color: #f59e0b; }
progressbar.bar-open progress    { background-color: #64748b; }
progressbar.bar-unknown progress { background-color: alpha(currentColor, 0.2); }
progressbar.focus-thin trough, progressbar.focus-thin progress { min-height: 4px; }
"""


BAR_CLASSES = ("bar-day", "bar-current", "bar-done", "bar-next", "bar-open",
               "bar-unknown")


class BarStrip:
    """
    One label and one progress bar, reused rather than rebuilt.

    Rebuilding the widgets every tick would flicker and would lose the
    pointer, so the strips are created when the task list changes and only
    their text, fraction and state class are updated after that.
    """

    def __init__(self, label_class: str = "focus-bar-label"):
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.label = Gtk.Label(xalign=0)
        self.label.get_style_context().add_class(label_class)
        self.bar = Gtk.ProgressBar()
        self.bar.get_style_context().add_class("focus-thin")
        self.box.pack_start(self.label, False, False, 0)
        self.box.pack_start(self.bar, False, False, 0)
        self._state = ""

    def apply(self, row) -> None:
        self.label.set_text(f"{row.label}  {row.detail}" if row.detail else row.label)
        self.bar.set_fraction(max(0.0, min(1.0, row.fraction)))
        wanted = f"bar-{row.state}"
        if wanted != self._state:
            # Swapped rather than added, or a bar that had been every state
            # would end up wearing all of their colours at once.
            context = self.bar.get_style_context()
            for name in BAR_CLASSES:
                context.remove_class(name)
            context.add_class(wanted)
            self._state = wanted

    def show(self) -> None:
        self.box.show_all()


class Window(Gtk.Window):
    def __init__(self, store: SessionStore, activity: ActivityStore | None = None):
        super().__init__(title="Focus")
        self.store = store
        self.activity = activity if activity is not None else ActivityStore()
        self.set_default_size(400, 400)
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
        # How much of the focus time you were actually at the desk for. Read
        # from the file the floating timer keeps, never written here: exactly
        # one process may add the time up or the same second gets counted
        # twice, and that process is the timer, because it is the one that is
        # always running and is single instanced.
        self.studied = Gtk.Label(xalign=0, wrap=True)
        self.studied.get_style_context().add_class("focus-studied")
        self.today = Gtk.Label(xalign=0)
        self.today.get_style_context().add_class("focus-dim")
        self.message = Gtk.Label(xalign=0, wrap=True)
        self.message.get_style_context().add_class("focus-error")

        outer.pack_start(self.heading, False, False, 0)
        outer.pack_start(self.phase, False, False, 0)
        outer.pack_start(self.clock, False, False, 6)
        outer.pack_start(self.bar, False, False, 0)
        outer.pack_start(self.plan, False, False, 0)
        outer.pack_start(self.blocking, False, False, 0)
        outer.pack_start(self.studied, False, False, 0)
        outer.pack_start(self.today, False, False, 0)

        self.days = DayCache()
        self.choices = ChoiceStore()
        self.day_strip = BarStrip(label_class="focus-studied")
        self.task_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.task_strips: list[BarStrip] = []
        self._task_labels: tuple[str, ...] = ()
        self.note = Gtk.Label(xalign=0, wrap=True)
        self.note.get_style_context().add_class("focus-note")
        outer.pack_start(self.day_strip.box, False, False, 4)
        outer.pack_start(self.task_box, False, False, 0)
        outer.pack_start(self.note, False, False, 0)

        # How long to work for, as one click. The shape of the session, how
        # many blocks and whether they need a long break in the middle, is
        # worked out from the target rather than configured, because nobody
        # thinks in blocks. They think "I have two hours".
        self.target_minutes = 120
        # Set while this code is toggling buttons itself, so the handler can
        # tell a real click from the echo of its own work. Without it,
        # deselecting the old button fired its handler, which refused to
        # leave nothing selected and turned itself straight back on.
        self._setting_target = False
        targets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        targets.pack_start(Gtk.Label(label="Work for"), False, False, 0)
        self.target_buttons: dict[int | None, Gtk.ToggleButton] = {}
        for minutes in PRESET_MINUTES:
            button = Gtk.ToggleButton(label=preset_label(minutes))
            button.connect("toggled", self._on_target, minutes)
            self.target_buttons[minutes] = button
            targets.pack_start(button, False, False, 0)
        custom = Gtk.ToggleButton(label="Custom")
        custom.connect("toggled", self._on_target, None)
        self.target_buttons[None] = custom
        targets.pack_start(custom, False, False, 0)
        outer.pack_start(targets, False, False, 0)

        self.custom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.custom_minutes = Gtk.SpinButton.new_with_range(*CUSTOM_RANGE, 15)
        self.custom_minutes.set_value(180)
        self.custom_minutes.connect("value-changed", lambda _s: self._refresh_plan())
        self.custom_row.pack_start(self.custom_minutes, False, False, 0)
        self.custom_row.pack_start(Gtk.Label(label="minutes"), False, False, 0)
        outer.pack_start(self.custom_row, False, False, 0)
        self.custom_row.set_no_show_all(True)

        self.plan_label = Gtk.Label(xalign=0, wrap=True)
        self.plan_label.get_style_context().add_class("focus-dim")
        outer.pack_start(self.plan_label, False, False, 0)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.pack_start(Gtk.Label(label="Blocks of"), False, False, 0)
        self.minutes = Gtk.SpinButton.new_with_range(5, 180, 5)
        self.minutes.set_value(25)
        self.minutes.connect("value-changed", lambda _s: self._refresh_plan())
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
        self.target_buttons[120].set_active(True)
        self._refresh_plan()
        self.tick()

    # The target

    def _on_target(self, button: Gtk.ToggleButton, minutes: int | None) -> None:
        if self._setting_target:
            return

        if not button.get_active():
            # A real click on the one already chosen. Leaving nothing selected
            # would leave no target to start, so it stays on.
            self._setting_target = True
            button.set_active(True)
            self._setting_target = False
            return

        self._setting_target = True
        for key, other in self.target_buttons.items():
            if key != minutes:
                other.set_active(False)
        self._setting_target = False

        self.custom_row.set_visible(minutes is None)
        self.target_minutes = minutes if minutes is not None else int(
            self.custom_minutes.get_value()
        )
        self._refresh_plan()

    def _chosen_target(self) -> int:
        if self.target_buttons[None].get_active():
            return int(self.custom_minutes.get_value())
        return self.target_minutes

    def _refresh_plan(self) -> None:
        """Say what the chosen target actually works out to, before starting it."""
        base = FocusSettings(focus_minutes=int(self.minutes.get_value()))
        plan = plan_for_target(self._chosen_target(), base)
        off = plan.difference_ms // 60_000
        tail = "" if off == 0 else f", {abs(off)} min {'over' if off > 0 else 'short'}"
        self.plan_label.set_text(f"{plan.describe()}{tail}")

    # Reading

    def apply_bars(self, board) -> None:
        """
        Draw the day's bar and one per task.

        The strips are rebuilt only when the task names change, which is why
        the labels are compared rather than the whole board: the figures change
        four times a second and the list almost never does.
        """
        self.day_strip.apply(board.day)
        self.day_strip.show()

        labels = tuple(row.label for row in board.tasks)
        if labels != self._task_labels:
            for strip in self.task_strips:
                self.task_box.remove(strip.box)
            self.task_strips = [BarStrip() for _ in labels]
            for strip in self.task_strips:
                self.task_box.pack_start(strip.box, False, False, 0)
            self._task_labels = labels

        for strip, row in zip(self.task_strips, board.tasks):
            strip.apply(row)
            strip.show()

        self.note.set_text(board.note)
        self.note.set_visible(bool(board.note))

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
        day = self.days.get()
        live = read_only_live(
            self.activity, session, now_wall_ms(), now_boot_ms(),
            day=day, chosen=self.choices.load(),
        )
        studied, today = studied_lines(live)
        self.studied.set_text(studied)
        self.today.set_text(today)
        self.apply_bars(bars_for(day, live))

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
        for button in self.target_buttons.values():
            button.set_sensitive(not running)
        self.custom_minutes.set_sensitive(not running)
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
        self._run_privileged([
            "start",
            "--focus", str(int(self.minutes.get_value())),
            "--target", str(self._chosen_target()),
        ])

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
    parser.add_argument("--activity", default=None, help="tracked hours json")
    args = parser.parse_args(argv)

    window = Window(
        SessionStore(args.session),
        ActivityStore(args.activity) if args.activity else None,
    )
    window.show_all()
    GLib.timeout_add(TICK_MS, window.tick)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
