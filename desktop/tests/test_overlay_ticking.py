"""
That the timer goes on ticking, whatever one tick does.

The timer is the only thing on this machine that watches whether you are
working, and since the effort clock a focus phase advances by nothing else. So
a timer that has stopped ticking is not a stale window, it is a block that no
amount of work can finish and that only a password can end.

A GLib timeout whose Python callback raises is removed. PyGObject prints the
traceback and the source is gone: the window stays on screen, the process
stays alive, and nothing ever ticks again. That happened, and the traceback
went to /dev/null because the autostart entry discards output and a GNOME
autostarted process has no journal of its own. These tests drive a real
window, because what was worth getting wrong was the wiring rather than the
arithmetic.

Needs a display, so it skips where there is none.
"""

import os
import tempfile
import unittest
from pathlib import Path

from tests.isolation import isolate_home, quiet_senders


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(have_display(), "needs a display")
class OneBadTickCostsOneTick(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        from focus.store import SessionStore
        from focus.trouble import Troubles

        isolate_home(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.box = Path(directory.name)
        self.window = self.overlay_module.Overlay(
            SessionStore(self.box / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.said = []
        self.window.troubles = Troubles(write=self.said.append, clock=lambda: 1_000)
        self.sent = quiet_senders(self.window)

    def test_an_ordinary_tick_says_nothing(self):
        self.window.tick()
        self.assertEqual([], self.said)

    def test_a_tick_that_raises_does_not_take_the_timer_with_it(self):
        def angry():
            raise RuntimeError("a disposed label")

        self.window._tick = angry
        # True keeps the GLib source alive. False or an exception would
        # remove it, which is the silent permanent failure this guards.
        self.assertTrue(self.window.tick())

    def test_and_what_went_wrong_is_written_down(self):
        def angry():
            raise RuntimeError("a disposed label")

        self.window._tick = angry
        self.window.tick()
        self.assertEqual(1, len(self.said))
        self.assertIn("a disposed label", self.said[0])

    def test_a_tick_that_rescheduled_itself_still_returns_false(self):
        # The one legitimate False: the source is being replaced by one at a
        # different interval. Swallowing that would leave two sources
        # ticking at once, both counting.
        self.window._tick = lambda: False
        self.assertFalse(self.window.tick())

    def test_the_reporters_complaints_reach_the_log(self):
        """
        The note has existed since the reporters were written and nothing
        ever read it, which is how a reporter that had stopped talking to the
        daemon went unnoticed for an afternoon.

        Driven by a send that actually fails rather than by setting the note
        by hand: a successful send clears the note, and this tick sends
        before it reads it, so a planted note would be wiped before anything
        could notice it. That is how this test first passed while proving
        nothing.
        """
        from focus.reporting import ProgressReporter

        def refuse(url, payload):
            raise OSError("nothing answered at that address")

        self.window.reporter = ProgressReporter(send=refuse, in_background=False)
        self.window.tick()
        self.assertTrue(
            any("not reaching the daemon" in line for line in self.said),
            self.said,
        )
        self.assertTrue(
            any("nothing answered" in line for line in self.said), self.said
        )

    def test_a_silent_reporter_says_nothing(self):
        self.window.reporter.note = ""
        self.window.history.note = ""
        self.window.tick()
        self.assertEqual([], self.said)


@unittest.skipUnless(have_display(), "needs a display")
class TheCountdownMovesWithTheDot(unittest.TestCase):
    """
    The two ends of the lag the drawn figure exists to close.

    The daemon's clock only moves when this window's report reaches it,
    every five seconds. Drawn from that figure alone, the countdown sat at
    the full block for the first five seconds of a session and kept falling
    for five seconds after the dot had gone hollow. Both were visible from
    a chair.

    A real window and a real tick, because what was wrong was the wiring:
    the arithmetic had been right in core/effort.py for a year and nothing
    on the screen was asking it.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def window_for(self, idle_ms: int, span_ms: int):
        from focus.boot import boot_id
        from focus.core.effort import EffectiveClock
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import Allowlist, StoredState
        from focus.store import EffectiveStore, SessionStore
        from focus.tracking import ActivityStore, Tracker

        isolate_home(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = Path(directory.name)

        wall_ms = self.overlay_module.now_wall_ms()
        boot_ms = self.overlay_module.now_boot_ms()
        session = Session(
            FocusSettings(focus_minutes=25, short_break_minutes=5, focus_blocks_per_set=4, sets=1),
            SessionStart(wall_ms=wall_ms - span_ms, boot_ms=boot_ms - span_ms),
        )
        sessions = SessionStore(box / "session.json")
        sessions.save(StoredState(session=session, allowlist=Allowlist()))

        clocks = EffectiveStore(box / "effective.json")
        # Nothing banked, and the last report was the whole span ago. That
        # is a session that has just started, which is the first half of
        # what this is about.
        clocks.save(
            EffectiveClock(
                session_start_wall_ms=session.start.wall_ms,
                effective_ms=0,
                updated_wall_ms=wall_ms - span_ms,
                updated_boot_ms=boot_ms - span_ms,
                boot_id=boot_id(),
                moved_wall_ms=wall_ms - span_ms,
            )
        )
        window = self.overlay_module.Overlay(
            sessions,
            clocks=clocks,
            tracker=Tracker(store=ActivityStore(box / "activity.json"), idle=lambda: idle_ms),
        )
        self.addCleanup(window.destroy)
        quiet_senders(window)
        return window

    def test_a_session_that_just_started_is_already_counting_down(self):
        window = self.window_for(idle_ms=0, span_ms=10_000)
        window.tick()
        shown = window.clock.get_text()
        self.assertNotEqual("25:00", shown, "the countdown is waiting for the first report")
        self.assertTrue(shown.startswith("24:"), shown)

    def test_and_stands_still_once_you_have_stopped(self):
        # Away for a minute, so nothing in the span counted and there is
        # nothing to run forward through. The dot is hollow and the
        # countdown agrees with it, which is the other half.
        window = self.window_for(idle_ms=60_000, span_ms=10_000)
        window.tick()
        self.assertEqual("25:00", window.clock.get_text())
