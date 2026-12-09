"""
What the close button does, which depends on whether a session is running.

The timer is the only thing on this machine that watches whether you are
working, and since the effort clock a focus phase advances by nothing else. A
timer that quit mid session would leave a block that no amount of typing
could finish, and the only way out of it would be the password. So mid
session it hides and the process lives on, still ticking, still claiming.

Driven through a real window rather than checked in the source, because the
part that was worth getting wrong is the wiring: a window that hid but
stopped ticking would look identical from the outside for ten seconds and
then hold your apps for ever.

Needs a display, so it skips where there is none. It opens no visible window:
the overlay is only shown by apply(), and the one test that calls it hides it
again before it returns.
"""

import os
import tempfile
import unittest
from pathlib import Path

from tests.isolation import isolate_home, quiet_senders


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(have_display(), "needs a display")
class ClosingTheTimer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms, now_wall_ms
        from focus.store import SessionStore

        isolate_home(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.box = Path(directory.name)
        self.store = SessionStore(self.box / "session.json")
        self.quits = []

        self.window = self.overlay_module.Overlay(self.store)
        self.addCleanup(self.window.destroy)
        self.sent = quiet_senders(self.window)
        # Counted rather than performed, or the first test would take the
        # main loop down and the rest would run against a dead window.
        self.overlay_module.Gtk.main_quit = lambda: self.quits.append(True)
        self.overlay_module._save_layout = lambda x, y, collapsed: None
        self.window.get_position = lambda: (100, 100)

        self._State = StoredState
        self._Session = Session
        self._Start = SessionStart
        self._Settings = FocusSettings
        self._Allowlist = Allowlist
        self._now = (now_wall_ms(), now_boot_ms())

    def _start_a_session(self, age_ms=60_000):
        wall, boot = self._now
        self.store.save(self._State(
            session=self._Session(
                self._Settings(),
                self._Start(wall_ms=wall - age_ms, boot_ms=boot - age_ms),
            ),
            allowlist=self._Allowlist(task="DSA", freeze=("discord",)),
        ))

    def test_with_nothing_running_it_quits(self):
        self.window.apply_controls()
        self.window._on_close()
        self.assertEqual(1, len(self.quits))
        self.assertFalse(self.window._hidden)

    def test_mid_session_it_hides_and_the_process_lives(self):
        self._start_a_session()
        self.window.apply_controls()
        self.window._on_close()
        self.assertEqual([], self.quits)
        self.assertTrue(self.window._hidden)

    def test_a_hidden_timer_goes_on_ticking(self):
        # The whole reason it hides rather than quits. If the tick stopped,
        # nothing would claim any effort and the block would never end.
        self._start_a_session()
        self.window.apply_controls()
        self.window._on_close()
        claims = []
        self.window.reporter.report = lambda **payload: claims.append(payload)
        self.window.tick()
        self.assertEqual(1, len(claims))
        self.assertGreater(claims[0]["session_start_wall_ms"], 0)

    def test_and_stays_hidden_while_it_ticks(self):
        self._start_a_session()
        self.window.apply_controls()
        self.window._on_close()
        shown = []
        self.window.show_all = lambda: shown.append(True)
        self.window.tick()
        self.assertEqual([], shown)
        self.assertTrue(self.window._hidden)

    def test_being_knocked_on_brings_it_back(self):
        # What a second launch of the timer does, so that launching it again
        # shows the window instead of reporting that it is already running
        # and leaving the screen as empty as it found it.
        self._start_a_session()
        self.window.apply_controls()
        self.window._on_close()
        shown = []
        self.window.show = lambda: shown.append(True)
        self.window.present = lambda: None
        self.window._shown = True
        self.assertTrue(self.window.reveal())
        self.assertFalse(self.window._hidden)
        self.assertEqual([True], shown)

    def test_escape_takes_the_same_path_as_the_button(self):
        from gi.repository import Gdk

        self._start_a_session()
        self.window.apply_controls()
        self.window._on_key(None, type("E", (), {"keyval": Gdk.KEY_Escape}))
        self.assertEqual([], self.quits)
        self.assertTrue(self.window._hidden)

    def test_once_the_session_ends_the_button_closes_again(self):
        self._start_a_session()
        self.window.apply_controls()
        self.assertFalse(self.window._closes)
        self.store.clear()
        self.window.apply_controls()
        self.window._on_close()
        self.assertEqual(1, len(self.quits))


if __name__ == "__main__":
    unittest.main()
