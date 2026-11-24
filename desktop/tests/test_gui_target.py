"""
Tests for the target buttons in the main window.

The arithmetic is covered in test_target.py. What is here is the part that
only exists in the window: which button is selected, that exactly one always
is, and that what the label promises is what Start actually runs.

That last one is the point. A label saying "4 x 25 min" above a button that
starts something else is worse than no label.
"""

import os
import tempfile
import unittest
from pathlib import Path


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(have_display(), "needs a display")
class TargetButtons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import gui
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.gui = gui

    def setUp(self):
        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.gui.Window(SessionStore(Path(directory.name) / "session.json"))
        self.addCleanup(self.window.destroy)

    def _selected(self):
        return [key for key, button in self.window.target_buttons.items() if button.get_active()]

    def test_it_opens_with_two_hours_chosen(self):
        self.assertEqual(self._selected(), [120])
        self.assertEqual(self.window._chosen_target(), 120)

    def test_choosing_one_deselects_the_others(self):
        self.window.target_buttons[60].set_active(True)
        self.assertEqual(self._selected(), [60])
        self.assertEqual(self.window._chosen_target(), 60)

    def test_exactly_one_is_always_chosen(self):
        # Clicking the selected one again would otherwise leave nothing
        # selected and no target to start.
        self.window.target_buttons[120].set_active(False)
        self.assertEqual(self._selected(), [120])

    def test_custom_reveals_the_minutes_box(self):
        self.assertFalse(self.window.custom_row.get_visible())
        self.window.target_buttons[None].set_active(True)
        self.assertTrue(self.window.custom_row.get_visible())
        self.assertEqual(self._selected(), [None])

    def test_custom_uses_whatever_the_box_says(self):
        self.window.target_buttons[None].set_active(True)
        self.window.custom_minutes.set_value(90)
        self.assertEqual(self.window._chosen_target(), 90)

    def test_going_back_to_a_preset_hides_the_box_again(self):
        self.window.target_buttons[None].set_active(True)
        self.window.target_buttons[240].set_active(True)
        self.assertFalse(self.window.custom_row.get_visible())
        self.assertEqual(self.window._chosen_target(), 240)


@unittest.skipUnless(have_display(), "needs a display")
class WhatTheLabelPromises(TargetButtons):
    def test_it_describes_the_chosen_target(self):
        self.window.target_buttons[60].set_active(True)
        self.assertIn("2 x 25 min", self.window.plan_label.get_text())
        self.window.target_buttons[240].set_active(True)
        self.assertIn("2 sets of 4 x 25 min", self.window.plan_label.get_text())

    def test_it_says_how_far_off_the_target_it_lands(self):
        # Five minutes short of an hour is still an hour's work, but the
        # person choosing deserves to know before they start.
        self.window.target_buttons[60].set_active(True)
        self.assertIn("5 min short", self.window.plan_label.get_text())
        self.window.target_buttons[240].set_active(True)
        self.assertIn("5 min over", self.window.plan_label.get_text())

    def test_changing_the_block_length_rewrites_it(self):
        self.window.target_buttons[120].set_active(True)
        self.window.minutes.set_value(50)
        self.assertIn("50 min", self.window.plan_label.get_text())

    def test_start_runs_exactly_what_the_label_promised(self):
        from focus.core.plan import FocusSettings
        from focus.core.target import plan_for_target

        self.window.target_buttons[240].set_active(True)
        self.window.minutes.set_value(25)

        sent = []
        self.window._run_privileged = sent.append
        self.window._on_start(None)

        self.assertEqual(len(sent), 1)
        arguments = sent[0]
        self.assertEqual(arguments[0], "start")
        self.assertEqual(arguments[arguments.index("--target") + 1], "240")
        self.assertEqual(arguments[arguments.index("--focus") + 1], "25")

        promised = plan_for_target(240, FocusSettings(focus_minutes=25))
        self.assertIn(promised.describe(), self.window.plan_label.get_text())

    def test_everything_is_disabled_while_a_session_runs(self):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms, now_wall_ms

        self.window.store.save(StoredState(
            session=Session(
                __import__("focus.core.plan", fromlist=["FocusSettings"]).FocusSettings(),
                SessionStart(now_wall_ms() - 60_000, now_boot_ms() - 60_000),
            ),
            allowlist=Allowlist(task="running"),
        ))
        self.window.tick()
        for button in self.window.target_buttons.values():
            self.assertFalse(button.get_sensitive())
        self.assertFalse(self.window.custom_minutes.get_sensitive())
        self.assertFalse(self.window.start_button.get_sensitive())
        self.assertTrue(self.window.stop_button.get_sensitive())
