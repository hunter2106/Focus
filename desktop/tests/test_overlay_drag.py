"""
The overlay's dragging, driven by synthetic events.

The arithmetic has its own tests in test_geometry.py. What this covers is the
wiring, which is the part that was wrong: the window used to ask the window
manager for an interactive move, and Mutter ignores that for a dock. Pure
tests would have passed throughout.

It needs a display, so it skips where there is none, which is the case on a CI
runner. It opens no visible window: the overlay is only shown by apply(), and
nothing here calls it.
"""

import os
import types
import unittest

from tests.isolation import isolate_home, quiet_senders


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def press(button, x, y):
    return types.SimpleNamespace(button=button, x_root=x, y_root=y, time=0)


@unittest.skipUnless(have_display(), "needs a display")
class DraggingTheOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        # Before the window is built, because it reads the task list and the
        # chosen task out of whatever home it finds. Reading the real one
        # made this class pass or fail according to what was in the config
        # and what day it was.
        isolate_home(self)

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)
        self.moved = []
        self.window.move = lambda x, y: self.moved.append((x, y))
        self.window.get_position = lambda: self.moved[-1] if self.moved else (500, 400)
        self.window.get_size = lambda: (178, 83)
        # One monitor, so the clamping in these cases is predictable.
        self.window._monitors = lambda: (self.overlay_module.Rect(0, 27, 2560, 1413),)

    def test_a_press_begins_a_drag_and_consumes_the_event(self):
        self.assertTrue(self.window._on_press(None, press(1, 550, 430)))
        self.assertIsNotNone(self.window._drag)
        self.assertEqual((self.window._drag.offset_x, self.window._drag.offset_y), (50, 30))

    def test_moving_the_pointer_moves_the_window_by_the_same_amount(self):
        self.window._on_press(None, press(1, 550, 430))
        self.window._on_motion(None, press(1, 750, 630))
        self.assertEqual(self.moved[-1], (700, 600))

    def test_the_window_keeps_its_grab_offset_for_the_whole_drag(self):
        # The corner must not snap to the cursor.
        self.window._on_press(None, press(1, 550, 430))
        for pointer, expected in (((600, 500), (550, 470)), ((900, 900), (850, 870))):
            self.window._on_motion(None, press(1, *pointer))
            with self.subTest(pointer=pointer):
                self.assertEqual(self.moved[-1], expected)

    def test_motion_without_a_press_does_nothing(self):
        self.assertFalse(self.window._on_motion(None, press(1, 900, 900)))
        self.assertEqual(self.moved, [])

    def test_a_drag_cannot_push_it_off_screen(self):
        self.window._on_press(None, press(1, 500, 400))
        self.window._on_motion(None, press(1, 9000, 9000))
        x, y = self.moved[-1]
        self.assertEqual(x, 2560 - 178)
        self.assertEqual(y, 27 + 1413 - 83)

    def test_a_drag_cannot_push_it_under_the_top_bar(self):
        # Clamped to the work area, not the whole screen, so it cannot hide
        # half way under the GNOME panel.
        self.window._on_press(None, press(1, 500, 400))
        self.window._on_motion(None, press(1, -500, -500))
        self.assertEqual(self.moved[-1], (0, 27))

    def test_releasing_ends_the_drag_and_saves_where_it_was_left(self):
        saved = []
        self.overlay_module._save_layout = (
            lambda x, y, collapsed: saved.append((x, y))
        )
        self.window._on_press(None, press(1, 550, 430))
        self.window._on_motion(None, press(1, 800, 700))
        self.assertTrue(self.window._on_release(None, press(1, 800, 700)))
        self.assertIsNone(self.window._drag)
        self.assertEqual(saved, [(750, 670)])

    def test_releasing_a_button_that_was_not_dragging_is_ignored(self):
        self.assertFalse(self.window._on_release(None, press(1, 0, 0)))

    def test_releasing_a_different_button_does_not_end_the_drag(self):
        self.window._on_press(None, press(1, 550, 430))
        self.assertFalse(self.window._on_release(None, press(3, 550, 430)))
        self.assertIsNotNone(self.window._drag)

    def test_a_right_click_does_nothing_at_all(self):
        """
        Closing used to be a right click, and is now the cross in the
        controls row.

        Two reasons it had to go. It was undiscoverable, so the only way out
        of an always on top window was one you had to be told about; and it
        was destructive on a stray click, because a right click anywhere on
        the card took the window away with no confirmation.
        """
        closed = []
        self.window._on_close = lambda *_: closed.append(True)
        for button in (2, 3):
            with self.subTest(button=button):
                self.assertFalse(self.window._on_press(None, press(button, 550, 430)))
        self.assertEqual(closed, [])
        self.assertIsNone(self.window._drag)

    def test_the_close_button_is_what_closes_it(self):
        # Gtk.main_quit rather than the method, because the handler was
        # connected when the window was built and reassigning the attribute
        # afterwards would leave the real one wired up: the test would pass
        # against a button connected to nothing.
        quits = []
        real = self.overlay_module.Gtk.main_quit
        self.overlay_module.Gtk.main_quit = lambda: quits.append(True)
        self.addCleanup(
            lambda: setattr(self.overlay_module.Gtk, "main_quit", real)
        )
        self.window.close_button.clicked()
        self.assertEqual(quits, [True])

    def test_an_unknown_button_is_left_to_gtk(self):
        self.assertFalse(self.window._on_press(None, press(8, 550, 430)))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(have_display(), "needs a display")
class HoverControls(unittest.TestCase):
    """
    The row of buttons that appears under the pointer.

    What is tested here is the wiring, since the state is covered by
    controls_for in test_display.py. The case worth having is the INFERIOR
    leave event: moving onto a child widget fires a leave on the window, and
    treating that as leaving fades the row out at the one moment it must not,
    which is as you reach for a button.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        # Before the window is built, because it reads the task list and the
        # chosen task out of whatever home it finds. Reading the real one
        # made this class pass or fail according to what was in the config
        # and what day it was.
        isolate_home(self)

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    def _leave(self, detail):
        return types.SimpleNamespace(detail=detail)

    def test_the_row_is_there_without_hovering(self):
        """
        Changed deliberately. The row used to fade in on hover, which suited
        a window that was only a readout. This window is the whole app now, so
        play, stop and the cog are the shrunk view rather than something you
        have to discover by waving the pointer at it.
        """
        self.assertEqual(self.window.controls.get_opacity(), 1.0)
        self.assertTrue(self.window.controls.get_sensitive())

    def test_hovering_changes_nothing_about_it(self):
        from gi.repository import Gdk

        self.window._on_enter(None, None)
        self.assertEqual(self.window.controls.get_opacity(), 1.0)
        self.window._on_leave(None, self._leave(Gdk.NotifyType.ANCESTOR))
        self.assertEqual(self.window.controls.get_opacity(), 1.0)
        self.assertTrue(self.window.controls.get_sensitive())

    def test_leaving_is_still_tracked_for_the_drag_code(self):
        from gi.repository import Gdk

        self.window._on_enter(None, None)
        self.assertTrue(self.window._hovered)
        self.window._on_leave(None, self._leave(Gdk.NotifyType.ANCESTOR))
        self.assertFalse(self.window._hovered)

    def test_moving_onto_a_button_does_not_count_as_leaving(self):
        from gi.repository import Gdk

        self.window._on_enter(None, None)
        self.window._on_leave(None, self._leave(Gdk.NotifyType.INFERIOR))
        self.assertTrue(self.window._hovered)

    def test_the_actions_row_is_the_three_actions(self):
        # Close is not one of them. It is a way out rather than a thing you
        # do, and standing it beside play and stop made it read as a third
        # action. Opening the history is a thing you do, so it is one.
        labels = [child.get_label() for child in self.window.controls.get_children()]
        self.assertEqual(labels, ["▶", "■", "▥"])

    def test_close_sits_at_the_right_of_the_title_row(self):
        # Where every other window on the desktop keeps it. A floating
        # window with no titlebar has to borrow the convention rather than
        # invent one.
        #
        # The packing type rather than the position in get_children(), which
        # a negative control showed proves nothing: packing it on the left
        # leaves it last in that list too, and the test stayed green while
        # the button moved to the wrong side of the window.
        from gi.repository import Gtk

        children = self.window.header.get_children()
        self.assertIn(self.window.close_button, children)
        self.assertIn(self.window.label, children)
        packing = self.window.header.query_child_packing(self.window.close_button)
        self.assertEqual(Gtk.PackType.END, packing.pack_type)
        self.assertEqual(
            Gtk.PackType.START,
            self.window.header.query_child_packing(self.window.label).pack_type,
        )

    def test_close_is_not_one_of_the_session_actions(self):
        # The other half of moving it. Checked against the row's children
        # rather than its labels, because the button holds an icon and has
        # no label to compare.
        self.assertNotIn(self.window.close_button, self.window.controls.get_children())

    def test_the_title_stays_centred_whatever_sits_beside_it(self):
        # It was a spacer the width of the close button, which only centres
        # the title while both sides are the same width. The left side is the
        # effort badge now and it says "8 min" or "1 h 12 min", so the centre
        # is declared rather than balanced.
        self.assertIs(self.window.label, self.window.header.get_center_widget())

    def test_the_effort_badge_is_in_the_top_left(self):
        children = self.window.header.get_children()
        self.assertIs(self.window.studied, children[0])
        self.assertIs(self.window.close_button, children[-1])

    def test_the_close_button_uses_the_desktop_icon(self):
        # Rather than a cross typed as text, which sits on the text baseline
        # and takes the font's weight, and is the detail that made this read
        # as a third action rather than as the way out.
        from gi.repository import Gtk

        from focus.overlay import CLOSE_ICON

        child = self.window.close_button.get_child()
        theme = Gtk.IconTheme.get_default()
        if theme is not None and theme.has_icon(CLOSE_ICON):
            self.assertIsInstance(child, Gtk.Image)
            self.assertEqual(CLOSE_ICON, child.get_icon_name().icon_name)
        else:
            # The fallback, which must still be a close button rather than
            # the broken image GTK draws for a missing icon.
            self.assertEqual("✕", child.get_label())

    def test_with_no_session_start_is_the_one_that_works(self):
        self.window.apply_controls()
        self.assertTrue(self.window.start_button.get_sensitive())
        self.assertFalse(self.window.stop_button.get_sensitive())
        self.assertIn("password", self.window.start_button.get_tooltip_text())

    def test_the_disabled_button_explains_itself(self):
        self.window.apply_controls()
        self.assertIn("Nothing to stop", self.window.stop_button.get_tooltip_text())

    def test_the_window_stays_on_screen_with_no_session(self):
        # The play button lives here, and a button on a hidden window cannot
        # be pressed, which is why this no longer hides itself when idle.
        from focus.core.display import overlay_state

        state = overlay_state(None, 0, 1)
        self.assertFalse(state.visible)
        self.window.apply(state)
        self.assertEqual(self.window.clock.get_text(), "Ready")

    def test_a_running_session_shows_the_countdown_instead(self):
        from focus.core.display import overlay_state
        from focus.core.plan import FocusSettings, Session, SessionStart

        start = SessionStart(wall_ms=1_000_000, boot_ms=1_000)
        state = overlay_state(Session(FocusSettings(), start), 60_000, 1_060_000)
        self.window.apply(state)
        self.assertEqual(self.window.clock.get_text(), "24:00")

    def test_the_tooltip_is_not_reset_on_every_tick(self):
        # Setting it while it is showing restarts it, so doing that four
        # times a second kept it on screen permanently.
        from focus.core.display import overlay_state

        state = overlay_state(None, 0, 1)
        self.window.apply(state)
        calls = []
        self.window.set_tooltip_text = lambda text: calls.append(text)
        for _ in range(10):
            self.window.apply(state)
        self.assertEqual(calls, [], "an unchanged tooltip should not be set again")

    def test_a_changed_tooltip_is_set_once(self):
        from focus.core.display import overlay_state
        from focus.core.plan import FocusSettings, Session, SessionStart

        self.window.apply(overlay_state(None, 0, 1))
        calls = []
        self.window.set_tooltip_text = lambda text: calls.append(text)
        start = SessionStart(wall_ms=1_000_000, boot_ms=1_000)
        session = Session(FocusSettings(), start)
        for offset in (60_000, 61_000, 62_000):
            self.window.apply(overlay_state(session, offset, 1_000_000 + offset))
        self.assertEqual(len(calls), 1, "the clock changing should not reset it")

    def _classes(self, widget):
        return set(widget.get_style_context().list_classes())

    def _state(self, kind):
        from focus.core.display import overlay_state
        from focus.core.plan import FocusSettings, Session, SessionStart

        if kind == "idle":
            return overlay_state(None, 0, 1)
        start = SessionStart(wall_ms=1_000_000, boot_ms=1_000)
        session = Session(FocusSettings(), start)
        offset = 60_000 if kind == "focus" else 26 * 60_000
        return overlay_state(session, offset, 1_000_000 + offset)

    def test_the_whole_card_takes_the_phase_colour(self):
        # Not just the progress bar. A 3px bar is the least visible part of a
        # small window, and tinting only that left the timer looking the same
        # whether it was holding your apps or not.
        self.window.apply(self._state("focus"))
        for widget, expected in (
            (self.window.card, "card-focus"),
            (self.window.clock, "clock-focus"),
            (self.window.label, "label-focus"),
            (self.window.bar, "accent-focus"),
        ):
            self.assertIn(expected, self._classes(widget))

    def test_a_break_recolours_all_of_it(self):
        self.window.apply(self._state("break"))
        for widget, expected in (
            (self.window.card, "card-break"),
            (self.window.clock, "clock-break"),
            (self.window.label, "label-break"),
            (self.window.bar, "accent-break"),
        ):
            self.assertIn(expected, self._classes(widget))

    def test_changing_phase_removes_the_previous_colour(self):
        # Leaving the old class behind would have two palettes fighting, and
        # which won would depend on the order they appear in the stylesheet.
        self.window.apply(self._state("focus"))
        self.window.apply(self._state("break"))
        self.assertNotIn("card-focus", self._classes(self.window.card))
        self.assertNotIn("clock-focus", self._classes(self.window.clock))
        self.assertIn("card-break", self._classes(self.window.card))

    def test_idle_has_its_own_palette_rather_than_none(self):
        self.window.apply(self._state("idle"))
        self.assertIn("card-idle", self._classes(self.window.card))
        self.assertIn("clock-idle", self._classes(self.window.clock))

    def test_the_stylesheet_defines_every_class_the_code_applies(self):
        # A class with no rule behind it is a widget that silently keeps the
        # default colour, which looks like the feature not working.
        from focus import overlay

        css = overlay.STYLE.decode()
        for prefix in ("card", "clock", "label", "accent"):
            for suffix in ("focus", "break", "idle"):
                self.assertIn(f".{prefix}-{suffix}", css, f"{prefix}-{suffix} has no rule")
        for state in ("working", "resting", "off"):
            self.assertIn(f".studied-{state}", css, f"studied-{state} has no rule")


@unittest.skipUnless(have_display(), "needs a display")
class TheTrackedTimeOnTheTimer(unittest.TestCase):
    """
    The wiring between the tracker and the badge on the window.

    The arithmetic is tested in test_activity.py and the wording in
    test_display.py. What is left here is that the window actually asks, and
    actually shows the answer, with a tracker handed in so nothing touches
    the real recorded hours.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        import tempfile
        from pathlib import Path

        from focus.core.activity import Live, Studied
        from focus.store import SessionStore

        # Before the window is built, because it reads the task list and the
        # chosen task out of whatever home it finds. Reading the real one
        # made this class pass or fail according to what was in the config
        # and what day it was.
        isolate_home(self)

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.asked = []
        self.extras = []

        class FakeTracker:
            live = Live(tracking=True, working=True,
                        studied=Studied(45_000, 60_000, 60_000), worked_today_ms=45_000)

            def all_records(inner):
                return ()

            def sample(
                inner, session, now_wall_ms, now_boot_ms, effective_ms=0,
                task="", **extra,
            ):
                # **extra rather than the exact signature, and the extras are
                # recorded so a test can still check what the timer passes.
                # A fake that mirrors the real signature field by field turns
                # every new argument into five unrelated failures, which is
                # noise rather than a finding.
                self.asked.append((session, now_wall_ms, now_boot_ms, task))
                self.extras.append(extra)
                return inner.live

        self.tracker = FakeTracker()
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json"),
            tracker=self.tracker,
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    def _classes(self, widget):
        return widget.get_style_context().list_classes()

    def test_the_timer_hands_over_both_attribution_inputs(self):
        """
        The day's tasks and the published tab, every tick.

        Without either one the tracker can still count how long you worked
        but can never say which task it was, so a timer that stopped passing
        them would leave every per task figure at zero while the total kept
        climbing.
        """
        self.window.tick()
        self.assertTrue(self.extras)
        self.assertIn("day", self.extras[-1])
        self.assertIn("active", self.extras[-1])

    def test_a_tick_asks_the_tracker_and_shows_what_it_said(self):
        self.window.tick()
        self.assertEqual(len(self.asked), 1)
        self.assertIn("0:45", self.window.studied.get_text())

    def test_the_clock_is_read_once_and_shared(self):
        # Reading it again for the tracking is how the countdown and the
        # tracked time would come to disagree about which second it is.
        self.window.tick()
        _, wall, boot, _ = self.asked[0]
        self.assertIsInstance(wall, int)
        self.assertIsInstance(boot, int)

    def test_working_and_resting_look_different(self):
        from focus.core.activity import Live, Studied

        self.window.tick()
        self.assertIn("studied-working", self._classes(self.window.studied))
        self.tracker.live = Live(tracking=True, working=False,
                                 studied=Studied(45_000, 60_000, 60_000),
                                 worked_today_ms=45_000)
        self.window.tick()
        self.assertIn("studied-resting", self._classes(self.window.studied))

    def test_the_old_state_class_is_removed_rather_than_piled_up(self):
        # Adding a class that is already there is free; removing one that is
        # not logs a warning on every tick, and keeping both would make the
        # colour depend on which rule came last in the stylesheet.
        from focus.core.activity import Live

        self.window.tick()
        self.tracker.live = Live(tracking=True, working=False, studied=None,
                                 worked_today_ms=45_000)
        self.window.tick()
        classes = self._classes(self.window.studied)
        self.assertIn("studied-off", classes)
        self.assertNotIn("studied-working", classes)

    def test_the_badge_row_is_always_there_so_the_window_does_not_resize(self):
        from focus.core.activity import Live

        self.tracker.live = Live(tracking=True, working=False, studied=None,
                                 worked_today_ms=0)
        self.window.tick()
        self.assertEqual(self.window.studied.get_text(), "")
        # Still on screen with nothing to say, so the header does not change
        # height when the tracker stops and starts.
        self.assertIn(self.window.studied, self.window.header.get_children())
        self.assertIn(self.window.header, self.window.card.get_children())


class OnlyOneProcessCountsTheTime(unittest.TestCase):
    """
    Two processes adding up the same seconds would double every total, and
    nothing in the arithmetic could notice: both would be right about the
    spans they saw. So it is settled structurally instead, here, where it
    fails if someone later gives the main window a tracker of its own.
    """

    def _source(self, name):
        import pathlib

        return (pathlib.Path(__file__).resolve().parent.parent / "focus" / name).read_text()

    def test_the_floating_timer_is_the_one_that_counts(self):
        self.assertIn("Tracker(", self._source("overlay.py"))

    def test_there_is_no_second_window_to_count_twice(self):
        """
        The strongest form of the single writer rule: the separate main window
        used to read the hours and had to be checked for not writing them.
        It is gone, so there is nothing left that could.
        """
        import pathlib

        self.assertFalse(
            (pathlib.Path(__file__).resolve().parent.parent / "focus" / "gui.py").exists()
        )

    def test_focusctl_only_reads(self):
        source = self._source("cli.py")
        self.assertIn("read_only_live", source)
        self.assertNotIn("Tracker(", source)

    def test_the_daemon_does_not_track_at_all(self):
        # It runs as root and outside the user's session, so it has no session
        # bus to ask and no business writing into a home directory.
        source = self._source("daemon.py")
        self.assertNotIn("tracking", source)
        self.assertNotIn("Tracker", source)


class TheOneWindow(unittest.TestCase):
    """
    The timer is the whole app now: shrunk it carries play, stop, the cog and
    the bars, and the cog expands the same window instead of opening another.

    Two windows showing the same countdown could disagree about it, and one of
    them was always the one you had not opened. There is only one now, so there
    is nothing to keep in step.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        isolate_home(self)
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    # -- the shrunk view ------------------------------------------------

    def test_shrunk_it_has_the_actions_and_the_way_out(self):
        labels = [child.get_label() for child in self.window.controls.get_children()]
        self.assertEqual(labels, ["▶", "■", "▥"])
        # Folded or not, the corner button is there: the way out must not be
        # something you have to unfold the window to find. Checked as
        # no_show_all rather than as visible, because these tests build the
        # window without ever showing it, and the blocked label beside it is
        # the one widget here that genuinely opts out of show_all.
        self.assertIs(self.window.header.get_children()[-1], self.window.close_button)
        self.assertFalse(self.window.close_button.get_no_show_all())
        self.assertTrue(self.window.blocked.get_no_show_all())

    def test_shrunk_it_has_the_phase_bar_and_the_day_strip(self):
        self.assertIsNotNone(self.window.bar)
        self.assertIsNotNone(self.window.day_strip)

    def test_the_day_is_drawn_exactly_like_a_task(self):
        """
        It used to be a bare 2px bar with no figures at all, which made the
        one bar that matters most the only one you could not read: the others
        reset with the session and this one does not.
        """
        self.assertIsInstance(self.window.day_strip, self.overlay_module.BarStrip)

    def test_shrunk_it_has_room_for_one_bar_per_task(self):
        self.assertIsNotNone(self.window.task_box)
        self.assertEqual(self.window.task_strips, [])

    def test_the_settings_start_closed(self):
        self.assertFalse(self.window.settings.get_visible())

    # -- expanding ------------------------------------------------------

    def test_the_settings_start_open_and_fold_away(self):
        """
        Open by default, which is the reverse of what it was.

        The task picker lives in that panel and a session may not start
        without a task, so a panel you have to find first made choosing feel
        optional. It folds, and the fold is remembered, but it begins open.
        """
        self.assertFalse(self.window._collapsed)
        self.window._on_settings(None)
        self.assertTrue(self.window._collapsed)
        self.assertFalse(self.window.settings.get_visible())
        self.window._on_settings(None)
        self.assertFalse(self.window._collapsed)
        self.assertTrue(self.window.settings.get_visible())

    def test_the_fold_label_says_which_way_it_goes(self):
        self.assertIn("Settings", self.window.settings_toggle.get_label())
        opened = self.window.settings_toggle.get_label()
        self.window._on_settings(None)
        self.assertNotEqual(self.window.settings_toggle.get_label(), opened)

    def test_expanding_opens_no_second_window(self):
        """
        The cog used to launch the separate main window as a subprocess. If it
        ever does again, this catches it: nothing here may spawn anything.
        """
        import subprocess

        calls = []
        original = subprocess.Popen
        subprocess.Popen = lambda *a, **k: calls.append(a) or original(["true"])
        try:
            self.window._on_settings(None)
        finally:
            subprocess.Popen = original
        self.assertEqual(calls, [])

    def test_the_panel_holds_the_plan_controls(self):
        self.window._on_settings(None)
        self.assertIsNotNone(self.window.target_buttons)
        self.assertIsNotNone(self.window.block_minutes)
        self.assertIsNotNone(self.window.plan_label)

    def test_the_plan_preview_says_what_you_would_get(self):
        self.window._on_settings(None)
        text = self.window.plan_label.get_text()
        self.assertIn("min", text)
        self.assertIn("with breaks", text)

    # -- the target ----------------------------------------------------

    def test_a_target_is_selected_to_begin_with(self):
        self.assertEqual(self.window.target_minutes, 120)
        self.assertTrue(self.window.target_buttons[120].get_active())

    def test_choosing_another_target_deselects_the_first(self):
        self.window.target_buttons[60].set_active(True)
        self.assertEqual(self.window.target_minutes, 60)
        self.assertFalse(self.window.target_buttons[120].get_active())

    def test_a_target_cannot_be_left_unselected(self):
        """
        Clicking the live one again would otherwise clear it, and a session
        with no target cannot be planned.
        """
        self.window.target_buttons[120].set_active(False)
        self.assertTrue(self.window.target_buttons[120].get_active())
        self.assertEqual(self.window.target_minutes, 120)

    def test_the_custom_row_only_shows_for_custom(self):
        self.window._on_settings(None)
        self.assertFalse(self.window.custom_row.get_visible())
        self.window.target_buttons[None].set_active(True)
        self.assertTrue(self.window.custom_row.get_visible())

    def test_custom_uses_the_typed_number(self):
        self.window.target_buttons[None].set_active(True)
        self.window.custom_minutes.set_value(90)
        self.assertEqual(self.window._chosen_target(), 90)

    def test_the_preview_follows_the_block_length(self):
        self.window._on_settings(None)
        self.window.block_minutes.set_value(50)
        first = self.window.plan_label.get_text()
        self.window.block_minutes.set_value(25)
        self.assertNotEqual(first, self.window.plan_label.get_text())

    # -- play ----------------------------------------------------------

    def test_play_passes_the_chosen_target_and_block_length(self):
        asked = []
        self.window._run_privileged = asked.append
        self.window.target_buttons[60].set_active(True)
        self.window.block_minutes.set_value(30)
        self.window._on_start(None)
        self.assertEqual(asked, [["start", "--target", "60", "--focus", "30"]])

    def test_play_passes_a_custom_target(self):
        asked = []
        self.window._run_privileged = asked.append
        self.window.target_buttons[None].set_active(True)
        self.window.custom_minutes.set_value(45)
        self.window._on_start(None)
        self.assertIn("45", asked[0])

    def test_stop_asks_for_nothing_else(self):
        asked = []
        self.window._run_privileged = asked.append
        self.window._on_stop(None)
        self.assertEqual(asked, [["stop"]])

    # -- the bars ------------------------------------------------------

    def test_the_task_bars_appear_for_the_configured_tasks(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("prep"), Task("guide")), daily_minutes=360)
        board = bars_for(day, Live(True, True, None, 60_000, chosen="prep"))
        self.window.apply_tasks(board)
        self.assertEqual(len(self.window.task_strips), 2)
        self.assertIn("prep", self.window.task_strips[0].label.get_text())

    def test_the_strips_are_reused_rather_than_rebuilt(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("prep"), Task("guide")), daily_minutes=360)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 60_000)))
        first = list(self.window.task_strips)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 120_000)))
        self.assertEqual([id(s) for s in first],
                         [id(s) for s in self.window.task_strips])

    def test_changing_the_task_list_rebuilds_them(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        two = Day(tasks=(Task("prep"), Task("guide")), daily_minutes=360)
        three = Day(tasks=(Task("prep"), Task("guide"), Task("ref")), daily_minutes=360)
        self.window.apply_tasks(bars_for(two, Live(True, True, None, 0)))
        self.window.apply_tasks(bars_for(three, Live(True, True, None, 0)))
        self.assertEqual(len(self.window.task_strips), 3)

    def test_the_tasks_are_divided_from_each_other_by_a_fainter_rule(self):
        """
        One rule between each pair, and nothing at the ends.

        Fainter than the rule around the section, because the hierarchy is
        the whole point: equal rules everywhere would make five tasks read as
        five sections.
        """
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("prep"), Task("guide"), Task("ref")), daily_minutes=360)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 0)))
        children = self.window.task_box.get_children()
        strips = [s.box for s in self.window.task_strips]
        rules = [c for c in children if c not in strips]
        self.assertEqual(len(rules), 2)
        for rule in rules:
            context = rule.get_style_context()
            self.assertTrue(context.has_class("focus-sep-faint"))
            self.assertFalse(context.has_class("focus-sep"))
        # Between, so the first and last child are tasks rather than lines.
        self.assertIs(children[0], strips[0])
        self.assertIs(children[-1], strips[-1])

    def test_rebuilding_the_list_takes_the_old_rules_with_it(self):
        # The strips were removed by name once, which left a line behind for
        # every task that had ever been in the list.
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        three = Day(tasks=(Task("prep"), Task("guide"), Task("ref")), daily_minutes=360)
        two = Day(tasks=(Task("prep"), Task("guide")), daily_minutes=360)
        self.window.apply_tasks(bars_for(three, Live(True, True, None, 0)))
        self.window.apply_tasks(bars_for(two, Live(True, True, None, 0)))
        self.assertEqual(len(self.window.task_box.get_children()), 3)

    def test_the_note_is_hidden_when_there_is_nothing_to_say(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("prep"),), daily_minutes=360)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 0)))
        self.assertFalse(self.window.note.get_visible())

    def test_the_note_shows_when_nothing_is_selected(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("prep"),), daily_minutes=360)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 60_000)))
        self.assertTrue(self.window.note.get_visible())
        self.assertIn("No task is selected", self.window.note.get_text())


class TheCardFitsItsText(unittest.TestCase):
    """
    The window had text sitting hard against its own border, and a note long
    enough to push the card wider than the window and spill out of the bottom
    of it. Both came from the same mistake: margins push the card away from
    the window edge and do nothing for the space inside the border.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        isolate_home(self)
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    def test_the_border_has_padding_inside_it(self):
        style = self.overlay_module.STYLE.decode()
        card = style[style.index(".focus-overlay {"):]
        card = card[: card.index("}")]
        self.assertIn("padding:", card,
                      "without padding every label sits against the border")

    def test_the_card_asks_for_a_fixed_width(self):
        width, _ = self.window.card.get_size_request()
        self.assertEqual(width, self.overlay_module.CARD_WIDTH)

    def test_the_note_cannot_widen_the_card(self):
        self.assertEqual(self.window.note.get_max_width_chars(),
                         self.overlay_module.NOTE_WIDTH_CHARS)
        self.assertTrue(self.window.note.get_line_wrap())

    def test_task_labels_are_capped_and_ellipsized(self):
        """
        The cap is the mechanism, so the cap is what is asserted.

        An earlier pair of tests here measured get_preferred_width against the
        card width instead. Both passed, and neither could ever have failed:
        a label that has never been realised reports a width of zero, so they
        were comparing nothing to 250. Asserting the property that prevents
        the overflow is weaker evidence than measuring it, and far better than
        measuring a number that is always zero.
        """
        from gi.repository import Pango

        strip = self.overlay_module.BarStrip()
        self.assertEqual(strip.label.get_max_width_chars(),
                         self.overlay_module.NOTE_WIDTH_CHARS)
        self.assertEqual(strip.label.get_ellipsize(), Pango.EllipsizeMode.END)

    def test_every_task_strip_built_by_the_window_is_capped(self):
        from focus.core.activity import Live
        from focus.core.display import bars_for
        from focus.core.tasks import Day, Task

        day = Day(tasks=(Task("a task with a deliberately long name " * 3),
                         Task("another")), daily_minutes=360)
        self.window.apply_tasks(bars_for(day, Live(True, True, None, 60_000)))
        self.assertEqual(len(self.window.task_strips), 2)
        for strip in self.window.task_strips:
            self.assertEqual(strip.label.get_max_width_chars(),
                             self.overlay_module.NOTE_WIDTH_CHARS)


class TheSettingsPanel(unittest.TestCase):
    """
    The cog, and what is behind it.

    It opened nothing at all once: no_show_all does not merely stop the
    window's show_all from reaching into a widget, it stops show_all on that
    widget as well, so the panel became visible with every child still hidden
    and the window grew by a few pixels showing nothing.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        isolate_home(self)
        import json
        import os
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "focus").mkdir()
        (self.root / "focus" / "allowlist.json").write_text(json.dumps({
            "daily_minutes": 360,
            "tasks": [{"name": "first task"}, {"name": "second task"},
                      {"name": "third task"}],
        }))
        state = self.root / "state"
        state.mkdir()
        self._environment = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._environment)))
        os.environ["XDG_CONFIG_HOME"] = str(self.root)
        os.environ["XDG_STATE_HOME"] = str(state)

        self.window = self.overlay_module.Overlay(
            SessionStore(self.root / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    def _open(self):
        # Already open on construction; this re-reads the config as well,
        # which the tests that rewrite it afterwards rely on.
        self.window.set_collapsed(False)

    # -- the bug ---------------------------------------------------------

    def test_opening_it_shows_its_children_not_just_itself(self):
        self._open()
        self.assertTrue(self.window.settings.get_visible())
        shown = [c.get_visible() for c in self.window.settings.get_children()]
        self.assertTrue(any(shown), "the panel opened with every child hidden")
        self.assertGreater(sum(shown), 3, f"only {sum(shown)} children shown")

    def test_folding_it_hides_it_again(self):
        self._open()
        self.window._on_settings(None)
        self.assertFalse(self.window.settings.get_visible())

    def test_a_folded_panel_stays_folded_when_the_window_shows_itself(self):
        """
        apply() calls show_all on the window when a session starts, so the
        panel has to go back to refusing show_all when it closes. Without
        that it springs open by itself every time you press play.
        """
        self._open()
        self.window._on_settings(None)
        self.window.show_all()
        self.assertFalse(self.window.settings.get_visible())

    def test_it_can_be_unfolded_twice(self):
        self._open()
        self.window._on_settings(None)
        self._open()
        self.assertTrue(self.window.settings.get_visible())
        self.assertTrue(any(c.get_visible() for c in self.window.settings.get_children()))

    # -- picking a task --------------------------------------------------

    def test_it_offers_one_row_per_task_and_none(self):
        """
        Named rows rather than numbered buttons.

        "On 1 2 3 None" fitted and could not be read: it said nothing about
        what you were choosing between, and the names lived only in the
        tooltips. A session will not start until one of these is picked, so
        the one control that has to be understood cannot be a puzzle.
        """
        self._open()
        children = self.window.task_row.get_children()
        # A caption, three tasks and None.
        self.assertEqual(len(children), 5)
        self.assertEqual(children[0].get_text(), "Working on")

    @staticmethod
    def _pick(line):
        """
        The toggle inside one picker line.

        A line is a box now: the toggle, and the two steppers that change
        what the task is worth. The steppers cannot live inside the toggle or
        every press of plus would also change which task you are on.
        """
        return line.get_children()[0]

    def test_each_row_carries_the_name_and_what_it_is_worth(self):
        self._open()
        rows = self.window.task_row.get_children()[1:4]
        names, figures = [], []
        for row in rows:
            labels = self._pick(row).get_child().get_children()
            names.append(labels[1].get_text())
            figures.append(labels[2].get_text())
        self.assertEqual(names, ["first task", "second task", "third task"])
        # 3:2:1 over six hours, which is the whole point of the ordering.
        self.assertEqual(figures, ["3 h", "2 h", "1 h"])

    def test_the_none_row_says_what_it_does(self):
        self._open()
        labels = self.window.none_button.get_child().get_children()
        self.assertEqual(labels[1].get_text(), "None")
        self.assertEqual(labels[2].get_text(), "claims no time")

    def test_the_none_row_carries_no_priority_marker(self):
        # It has no priority, so the column is empty rather than holding a
        # glyph standing in for one. The em dash that was there is forbidden
        # by the house style and was passing the check only by being written
        # as an escape.
        self._open()
        labels = self.window.none_button.get_child().get_children()
        self.assertEqual(labels[0].get_text(), "")

    def test_the_numbers_match_the_bars_and_carry_the_name(self):
        self._open()
        lines = self.window.task_row.get_children()[1:4]
        self.assertEqual([self._pick(b).get_tooltip_text() for b in lines],
                         ["first task", "second task", "third task"])

    def test_nothing_is_picked_to_begin_with_not_even_none(self):
        """
        None used to be on by default, which made "no task" look like a
        selection and let a session start without anyone having decided
        anything. Nothing selected now means nothing selected.
        """
        self._open()
        self.assertFalse(self.window.none_button.get_active())
        self.assertFalse(any(b.get_active() for b in self.window.task_buttons.values()))

    def test_start_is_refused_until_something_is_picked(self):
        self._open()
        self.window.apply_controls()
        self.assertFalse(self.window.start_button.get_sensitive())
        self.assertTrue(self.window.blocked.get_visible())
        self.assertIn("Pick a task", self.window.blocked.get_text())

    def test_picking_a_task_allows_the_start(self):
        self._open()
        self.window.task_buttons["first task"].set_active(True)
        self.window.apply_controls()
        self.assertTrue(self.window.start_button.get_sensitive())
        self.assertFalse(self.window.blocked.get_visible())

    def test_choosing_none_allows_the_start_as_well(self):
        # A deliberate choice, and a different act from not choosing.
        self._open()
        self.window.none_button.set_active(True)
        self.window.apply_controls()
        self.assertTrue(self.window.start_button.get_sensitive())

    def test_picking_one_writes_the_choice(self):
        self._open()
        self.window.task_buttons["second task"].set_active(True)
        chosen = self.window.choices.load()
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.name, "second task")

    def test_picking_one_deselects_none(self):
        self._open()
        self.window.none_button.set_active(True)
        self.window.task_buttons["second task"].set_active(True)
        self.assertFalse(self.window.none_button.get_active())

    def test_picking_another_moves_the_choice(self):
        self._open()
        self.window.task_buttons["first task"].set_active(True)
        self.window.task_buttons["third task"].set_active(True)
        self.assertEqual(self.window.choices.load().name, "third task")
        self.assertFalse(self.window.task_buttons["first task"].get_active())

    def test_none_is_stored_rather_than_clearing_it(self):
        """
        The difference the whole gate rests on. Deleting the file would put
        this back to "nothing chosen", which refuses to start; None is a
        decision and has to survive being made.
        """
        self._open()
        self.window.task_buttons["first task"].set_active(True)
        self.window.none_button.set_active(True)
        stored = self.window.choices.load()
        self.assertIsNotNone(stored)
        self.assertTrue(stored.is_none)

    def test_an_existing_choice_shows_as_selected_when_it_opens(self):
        from focus.core.tasks import Chosen
        from focus.daemon import now_wall_ms

        self.window.choices.save(Chosen(name="third task", set_wall_ms=now_wall_ms()))
        self._open()
        self.assertTrue(self.window.task_buttons["third task"].get_active())
        self.assertFalse(self.window.none_button.get_active())

    def test_with_no_tasks_it_says_where_to_add_them(self):
        import json

        (self.root / "focus" / "allowlist.json").write_text(json.dumps({"freeze": []}))
        self._open()
        self.assertTrue(self.window.task_hint.get_visible())
        self.assertIn("allowlist.json", self.window.task_hint.get_text())
        self.assertEqual(self.window.task_buttons, {})

    def test_the_hint_is_hidden_when_there_are_tasks(self):
        self._open()
        self.assertFalse(self.window.task_hint.get_visible())


class TheStripPutsItsFiguresOnScreen(unittest.TestCase):
    """
    The widget half of the bars, which nothing covered.

    Every figure here is tested as a value in test_display.py, and three
    reintroduced bugs still passed because no test checked that apply() ever
    puts those values into a label. That is the same seam that hid the
    read_only_live bug: the pure side was right and nothing read it.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def test_the_name_and_the_figure_are_different_widgets(self):
        from focus.core.display import BarRow

        strip = self.overlay_module.BarStrip()
        strip.apply(BarRow(label="DSA: segment trees and range queries",
                           detail="? / 6 h", fraction=0.0, state="unknown"))
        self.assertEqual(strip.label.get_text(), "DSA: segment trees and range queries")
        self.assertEqual(strip.figure.get_text(), "? / 6 h")

    def test_the_whole_name_is_on_the_tooltip(self):
        from focus.core.display import BarRow

        strip = self.overlay_module.BarStrip()
        strip.apply(BarRow(label="a very long task name indeed",
                           detail="0s / 1 h", fraction=0.0, state="open"))
        self.assertEqual(strip.label.get_tooltip_text(), "a very long task name indeed")

    def _applied(self, **extra):
        from focus.core.display import BarRow

        strip = self.overlay_module.BarStrip()
        row = BarRow(label="prep", detail="1 h / 3 h", fraction=0.3333,
                     state="current", remaining="2 h left")
        import dataclasses

        strip.apply(dataclasses.replace(row, **extra))
        return strip

    def test_the_done_percentage_and_the_time_left_reach_the_screen(self):
        strip = self._applied()
        self.assertEqual(strip.done.get_text(), "33.33%")
        self.assertEqual(strip.remaining.get_text(), "2 h left")

    def test_the_percentage_remaining_is_not_drawn_twice(self):
        """
        The bar is the percentage remaining.

        The window used to draw "33.33%", a bar a third full, "66.67%" and
        "2 h left": two facts in four figures, five bars at a time, which is
        what made the thing unreadable. The figure that goes is the one the
        bar already draws. BarRow still carries left_percent, because the
        phone draws it and the shared fixture pins its wording; this is about
        what the laptop's window puts on screen, not about what the figure is.
        """
        strip = self.overlay_module.BarStrip()
        self.assertFalse(hasattr(strip, "left"))

    def test_an_empty_time_left_leaves_its_column_alone(self):
        # It no longer hides. The two figures beside the bar are fixed width
        # columns so that every bar starts and ends in the same place, and a
        # label that vanished would let the bar on that row grow longer than
        # the ones above and below it. Bars of different lengths cannot be
        # compared at a glance, which is the only thing a column of bars is
        # for.
        strip = self._applied(remaining="")
        self.assertEqual(strip.remaining.get_text(), "")

    def test_every_bar_starts_and_ends_in_the_same_place(self):
        short = self._applied(remaining="2 h left")
        long = self._applied(remaining="5 h 57 min left")
        self.assertEqual(short.done.get_width_chars(), long.done.get_width_chars())
        self.assertEqual(
            short.remaining.get_width_chars(), long.remaining.get_width_chars()
        )

    def test_an_unreported_row_shows_question_marks_not_zeroes(self):
        strip = self._applied(state="unknown", measured=False, remaining="")
        self.assertEqual(strip.done.get_text(), "?")

    def test_each_bar_has_air_under_it(self):
        # Five bars stacked edge to edge read as one block of figures rather
        # than as five things, which is half of what "too cluttered" meant.
        strip = self.overlay_module.BarStrip()
        self.assertGreater(strip.box.get_margin_bottom(), 0)

    def test_the_bar_is_not_pressed_against_the_text(self):
        """
        The row holding the bar carries the gap, not the labels, so the bar
        and the figures either side of it move together and cannot drift
        apart.
        """
        strip = self.overlay_module.BarStrip()
        middle = strip.bar.get_parent()
        self.assertGreater(middle.get_margin_top(), 0)

    def test_the_fraction_reaches_the_bar(self):
        strip = self._applied(fraction=0.5)
        self.assertAlmostEqual(strip.bar.get_fraction(), 0.5)

    def test_the_figure_does_not_shrink(self):
        strip = self.overlay_module.BarStrip()
        self.assertEqual(strip.figure.get_ellipsize(), 0)


class TheWindowShowsTheNewDetail(unittest.TestCase):
    """
    The widget side of the desk strip and the holding line, because the pure
    side being right has twice now not been enough.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        isolate_home(self)
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)

    def _desk(self, worked, watched, elapsed):
        from focus.core.activity import Live, Studied
        from focus.core.display import desk_row

        return desk_row(Live(True, True, Studied(worked, watched, elapsed), worked))

    def test_the_desk_strip_reaches_the_screen(self):
        self.window.apply_desk(self._desk(300_000, 600_000, 600_000))
        self.assertEqual(self.window.desk_strip.label.get_text(), "At the desk")
        self.assertEqual(self.window.desk_strip.figure.get_text(), "5:00 / 10:00")
        self.assertEqual(self.window.desk_strip.done.get_text(), "50.00%")

    def test_no_desk_strip_before_any_focus_time(self):
        self.window.apply_desk(None)
        self.assertFalse(self.window.desk_strip.box.get_visible())

    def test_nothing_is_said_when_no_window_is_unlocked(self):
        self.window._apply_unlock({"nonce": "", "asked": False, "asked_nonce": ""})
        self.assertFalse(self.window.unlock_row.get_visible())

    def test_a_browser_asking_gets_a_question_and_two_buttons(self):
        self.window._apply_unlock(
            {"nonce": "", "asked": True, "asked_nonce": "a" * 20}
        )
        self.assertTrue(self.window.unlock_row.get_visible())
        self.assertIn("wants through", self.window.unlock_label.get_text())
        self.assertTrue(self.window.unlock_yes.get_visible())
        self.assertFalse(self.window.unlock_lock.get_visible())

    def test_saying_no_puts_the_question_away_and_keeps_it_away(self):
        asking = {"nonce": "", "asked": True, "asked_nonce": "a" * 20}
        self.window._apply_unlock(asking)
        self.window._on_unlock_dismiss(None)
        self.window._apply_unlock(asking)
        self.assertFalse(self.window.unlock_row.get_visible())

    def test_but_a_later_request_is_asked_again(self):
        # Saying no to one request must not silence the browser for good.
        self.window._apply_unlock({"nonce": "", "asked": True, "asked_nonce": "a" * 20})
        self.window._on_unlock_dismiss(None)
        self.window._apply_unlock({"nonce": "", "asked": False, "asked_nonce": ""})
        self.window._apply_unlock({"nonce": "", "asked": True, "asked_nonce": "a" * 20})
        self.assertTrue(self.window.unlock_row.get_visible())

    def test_a_live_grant_is_a_standing_line_with_a_way_out(self):
        self.window._apply_unlock(
            {"nonce": "b" * 20, "asked": False, "asked_nonce": ""}
        )
        self.assertTrue(self.window.unlock_row.get_visible())
        self.assertIn("unlocked", self.window.unlock_label.get_text())
        self.assertTrue(self.window.unlock_lock.get_visible())
        self.assertFalse(self.window.unlock_yes.get_visible())

    def test_a_daemon_that_said_nothing_is_not_an_unlocked_window(self):
        # The ordinary case on a machine with no daemon, and the one where
        # reading a missing field as "yes" would be a standing lie.
        for answer in (None, {}, "nope", []):
            with self.subTest(answer=answer):
                self.window._apply_unlock(answer)
                self.assertFalse(self.window.unlock_row.get_visible())

    def test_allowing_it_runs_the_root_command_with_that_key(self):
        ran = []
        self.window._run_privileged = ran.append
        self.window._apply_unlock(
            {"nonce": "", "asked": True, "asked_nonce": "c" * 20}
        )
        self.window._on_unlock_allow(None)
        self.assertEqual(ran, [["unlock", "c" * 20]])

    def test_and_allowing_nothing_runs_nothing(self):
        ran = []
        self.window._run_privileged = ran.append
        self.window._apply_unlock({"nonce": "", "asked": False, "asked_nonce": ""})
        self.window._on_unlock_allow(None)
        self.assertEqual(ran, [])

    def test_the_holding_line_names_what_is_held(self):
        from focus.core.display import overlay_state
        from focus.core.plan import FocusSettings, Session, SessionStart

        start = SessionStart(1_700_000_000_000, 0)
        session = Session(FocusSettings(focus_minutes=25), start)
        state = overlay_state(session, 0, start.wall_ms,
                              blocking=("discord", "slack"))
        self.window.apply_holding(state)
        self.assertEqual(self.window.holding.get_text(), "Holding discord, slack")
        self.assertTrue(self.window.holding.get_visible())

    def test_the_holding_line_is_hidden_with_no_session(self):
        from focus.core.display import overlay_state

        self.window.apply_holding(overlay_state(None, 0, 1))
        self.assertFalse(self.window.holding.get_visible())

    def test_the_bars_are_thicker_than_they_were(self):
        style = self.overlay_module.STYLE.decode()
        line = [l for l in style.splitlines() if "focus-strip trough" in l][0]
        height = int(line.split("min-height:")[1].split("px")[0].strip())
        self.assertGreaterEqual(height, 6, "the bars were asked to be bigger")

    def test_the_card_grew_with_the_text(self):
        self.assertGreaterEqual(self.overlay_module.CARD_WIDTH, 300)


class EditingTheDayFromTheWindow(TheSettingsPanel):
    """
    The day's own controls, which until now were only in focusctl.

    The window showed the hours and would not let you touch them, which is
    the worst of both: the figures are right there and the only way to change
    them is a command you have to already know about.

    The arithmetic is not retested here. Day.with_total and the rest are pure
    and have their own tests; what these check is that the window calls them,
    writes the result, and draws what came back rather than what it hoped for.
    """

    def _read(self):
        import json

        return json.loads((self.root / "focus" / "allowlist.json").read_text())

    def _figures(self):
        rows = self.window.task_row.get_children()[1:-1]
        return [self._pick(r).get_child().get_children()[2].get_text() for r in rows]

    # -- the hours on one task -------------------------------------------

    def test_a_press_of_plus_writes_the_file_and_redraws(self):
        self._open()
        self.window._on_task_step("second task", 1)
        self.assertEqual(135, self._read()["tasks"][1]["minutes"])
        self.assertEqual("2 h 15 min", self._figures()[1])

    def test_it_steps_from_the_share_rather_than_from_nothing(self):
        # The second task is taking two hours as its share of six. The first
        # press means "a bit more than it has now", not "stop sharing and
        # start from zero", which is what starting from the ask would do.
        self._open()
        self.window._on_task_step("second task", -1)
        self.assertEqual(105, self._read()["tasks"][1]["minutes"])

    def test_it_cannot_be_pushed_below_nothing(self):
        self._open()
        for _ in range(12):
            self.window._on_task_step("third task", -1)
        self.assertEqual(0, self._read()["tasks"][2]["minutes"])

    def test_a_task_can_be_handed_back_to_the_share(self):
        self._open()
        self.window._on_task_step("second task", 1)
        self.window.hand_back_task("second task")
        self.assertNotIn("minutes", self._read()["tasks"][1])
        self.assertEqual("2 h", self._figures()[1])

    # -- the day's total --------------------------------------------------

    def test_the_total_writes_the_day(self):
        self._open()
        self.window.daily_minutes.set_value(480)
        self.assertEqual(480, self._read()["daily_minutes"])
        self.assertEqual("8 h", self.window.daily_span.get_text())

    def test_drawing_the_panel_is_not_an_edit(self):
        self._open()
        path = self.root / "focus" / "allowlist.json"
        before = path.stat().st_mtime_ns
        for _ in range(5):
            self.window.refresh_tasks()
        self.assertEqual(before, path.stat().st_mtime_ns)

    def test_filling_the_control_in_cannot_write_the_file(self):
        # The one above passes for several reasons at once, which means it
        # would keep passing after the guard was removed. This is the guard
        # itself: _refresh_day sets the spin from the file, value-changed is
        # what writes it, and the flag is what tells the handler that this
        # particular change came from the file rather than from a finger.
        # Written this way because a day edited in focusctl while the window
        # is open is exactly a changed value arriving during a redraw.
        self._open()
        path = self.root / "focus" / "allowlist.json"
        before = path.read_text()
        self.window._setting_day = True
        self.window.daily_minutes.set_value(480)
        self.window._setting_day = False
        self.assertEqual(before, path.read_text())

    def test_a_day_changed_in_focusctl_shows_up_without_being_rewritten(self):
        import json

        self._open()
        path = self.root / "focus" / "allowlist.json"
        raw = json.loads(path.read_text())
        raw["daily_minutes"] = 480
        path.write_text(json.dumps(raw))
        self.window.refresh_tasks()
        self.assertEqual(480, int(self.window.daily_minutes.get_value()))
        self.assertEqual("8 h", self.window.daily_span.get_text())
        self.assertEqual(480, json.loads(path.read_text())["daily_minutes"])

    # -- adding and removing ----------------------------------------------

    def test_a_task_can_be_added_by_name(self):
        self._open()
        self.window.add_entry.set_text("  reading  ")
        self.window._on_add_task()
        self.assertEqual(
            ["first task", "second task", "third task", "reading"],
            [task["name"] for task in self._read()["tasks"]],
        )
        self.assertEqual("", self.window.add_entry.get_text())

    def test_an_empty_name_is_refused_without_touching_the_file(self):
        self._open()
        path = self.root / "focus" / "allowlist.json"
        before = path.read_text()
        self.window.add_entry.set_text("   ")
        self.window._on_add_task()
        self.assertEqual(before, path.read_text())
        self.assertIn("Name the task", self.window.message.get_text())

    def test_a_name_already_in_the_day_is_refused_in_the_cores_words(self):
        self._open()
        path = self.root / "focus" / "allowlist.json"
        before = path.read_text()
        self.window.add_entry.set_text("First Task")
        self.window._on_add_task()
        self.assertEqual(before, path.read_text())
        self.assertTrue(self.window.message.get_text())

    def test_a_task_can_be_removed(self):
        self._open()
        self.window.remove_task("second task")
        self.assertEqual(
            ["first task", "third task"],
            [task["name"] for task in self._read()["tasks"]],
        )

    # -- what the division came to ----------------------------------------

    def test_the_division_line_says_what_the_terminal_says(self):
        self._open()
        self.assertEqual(
            "every minute of the day is accounted for",
            self.window.division_label.get_text(),
        )

    def test_crowding_a_task_out_says_so_and_is_marked(self):
        # The whole reason for editing here rather than in a terminal. In
        # focusctl you read the warning after typing a command; here you
        # watch the third task fall to nothing as you press the button that
        # does it.
        self._open()
        self.window._on_task_step("first task", 1)
        for _ in range(16):
            self.window._on_task_step("second task", 1)
        self.assertIn("gets nothing", self.window.division_label.get_text())
        self.assertTrue(
            self.window.division_label.get_style_context()
            .has_class("focus-division-starved")
        )

    def test_an_ordinary_day_is_not_marked(self):
        self._open()
        self.assertFalse(
            self.window.division_label.get_style_context()
            .has_class("focus-division-starved")
        )

    def test_a_crowded_out_task_loses_its_bar_rather_than_showing_an_empty_one(self):
        from focus.core.display import BAR_STARVED, bars_for

        self._open()
        self.window._on_task_step("first task", 1)
        for _ in range(16):
            self.window._on_task_step("second task", 1)
        board = bars_for(self.window.days.get(), read_only_live_stub())
        self.assertEqual(BAR_STARVED, board.tasks[-1].state)
        self.assertFalse(board.tasks[-1].shows_percent)


def read_only_live_stub():
    from focus.core.activity import Live

    return Live(tracking=True, working=True, studied=None,
                worked_today_ms=0, today_by_task=(), chosen="")


class TheWindowIsInSections(TheSettingsPanel):
    """
    Rules between the groups of figures, because without them it is one wall.

    The window stacked a plan bar, a block strip, a badge, five progress bars,
    a note and a held list edge to edge. Every one of them is a different
    question and nothing on screen said so.

    Two tests rather than six, each building a real window. GTK keeps a
    process wide cache keyed on style nodes, and a suite that builds and
    destroys windows as fast as it can trips an assertion in it; see
    tests/__init__.py. Fewer windows for the same coverage is not a tidying
    preference here, it is the difference between a suite that finishes and
    one that sometimes does not.
    """

    def test_the_stack_is_ruled_into_session_today_tasks_and_held(self):
        window = self.window
        stack = window.get_child().get_children()
        rules = [
            child for child in stack
            if child.get_style_context().has_class("focus-sep")
        ]
        self.assertGreaterEqual(len(rules), 3)
        at = stack.index
        # Above the first rule: this session's plan and its blocks. Below it:
        # what today came to, which outlives the session. Then the tasks it
        # divides into, then what is being held.
        order = [
            window.segments.box, rules[0], window.day_strip.box,
            window.desk_strip.box, rules[1], window.task_box,
            rules[2], window.holding,
        ]
        self.assertEqual(
            [at(widget) for widget in order],
            sorted(at(widget) for widget in order),
        )

    def test_a_rule_is_thin_and_has_air_on_both_sides(self):
        # It has to separate without becoming another thing to look at. A
        # rule with no margins is just a sixth line of the block it was meant
        # to break up.
        rules = [
            child for child in self.window.get_child().get_children()
            if child.get_style_context().has_class("focus-sep")
        ]
        for rule in rules[:3]:
            self.assertGreater(rule.get_margin_top(), 0)
            self.assertGreater(rule.get_margin_bottom(), 0)
