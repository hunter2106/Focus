"""
Tests for the tracked time in the main window.

The window reads the file the floating timer keeps and never adds anything to
it, which is checked structurally in test_overlay_drag.py. What is here is
that it shows the number, and that it tells you when there is no number to
show rather than displaying a zero that looks like a wasted afternoon.
"""

import os
import tempfile
import unittest
from pathlib import Path


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(have_display(), "needs a display")
class TheTrackedTimeInTheWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import gui
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.gui = gui

    def setUp(self):
        from focus.tracking import ActivityStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.session_path = self.root / "session.json"
        self.activity = ActivityStore(self.root / "activity.json")

    def _window(self):
        from focus.store import SessionStore

        window = self.gui.Window(SessionStore(self.session_path), self.activity)
        self.addCleanup(window.destroy)
        return window

    def _start_a_session(self, age_ms, focus_minutes=25):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms, now_wall_ms
        from focus.store import SessionStore

        started_wall = now_wall_ms() - age_ms
        SessionStore(self.session_path).save(StoredState(
            session=Session(
                FocusSettings(focus_minutes=focus_minutes),
                SessionStart(wall_ms=started_wall, boot_ms=now_boot_ms() - age_ms),
            ),
            allowlist=Allowlist(task="algebra"),
        ))
        return started_wall

    def test_with_no_session_it_says_nothing_about_one(self):
        window = self._window()
        self.assertEqual(window.studied.get_text(), "")

    def test_it_shows_what_the_timer_recorded(self):
        from focus.core.activity import Record

        started = self._start_a_session(600_000)
        self.activity.save([Record(start_wall_ms=started, task="algebra",
                                   worked_ms=540_000, watched_ms=600_000)])
        window = self._window()
        window.tick()
        self.assertIn("9 min", window.studied.get_text())
        self.assertIn("90%", window.studied.get_text())

    def test_a_session_nothing_tracked_is_explained(self):
        self._start_a_session(600_000)
        window = self._window()
        window.tick()
        self.assertIn("floating timer", window.studied.get_text())

    def test_the_day_total_is_shown_separately(self):
        from focus.core.activity import Record
        from focus.tracking import day_start_wall_ms
        from focus.daemon import now_wall_ms

        today = day_start_wall_ms(now_wall_ms())
        self.activity.save([
            Record(start_wall_ms=today + 1_000, worked_ms=1_800_000, watched_ms=1_800_000),
            Record(start_wall_ms=today + 7_200_000, worked_ms=900_000, watched_ms=900_000),
        ])
        window = self._window()
        window.tick()
        self.assertEqual(window.today.get_text(), "Today 45 min")

    def test_yesterday_is_not_counted_in_today(self):
        from focus.core.activity import Record
        from focus.tracking import day_start_wall_ms
        from focus.daemon import now_wall_ms

        today = day_start_wall_ms(now_wall_ms())
        self.activity.save([
            Record(start_wall_ms=today - 3_600_000, worked_ms=9_000_000, watched_ms=9_000_000),
        ])
        window = self._window()
        window.tick()
        self.assertEqual(window.today.get_text(), "")

    def test_it_reads_the_store_it_was_given_rather_than_the_real_one(self):
        # So a test run cannot report, or alter, the hours actually worked on
        # this machine.
        window = self._window()
        self.assertEqual(window.activity.path, self.root / "activity.json")


if __name__ == "__main__":
    unittest.main()
