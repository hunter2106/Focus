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
    The window drawing its own measurement rather than the daemon's receipt
    for it.

    The timer claims a cumulative worked total every five seconds and the
    daemon pays that backlog out one tick's span at a time, so the debt
    stands at about five seconds for as long as you keep working. The dot
    shows the measurement and the countdown showed the receipt, which is
    how a screenshot came back reading 0:08 beside a countdown four seconds
    down.

    A real window and a real tick, because what was wrong was the wiring:
    the number was in the tracker the whole time and the countdown was not
    asking it.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def window_for(self, worked_ms: int, credited_ms: int):
        from focus.boot import boot_id
        from focus.core.activity import Record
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
            SessionStart(wall_ms=wall_ms - worked_ms, boot_ms=boot_ms - worked_ms),
        )
        sessions = SessionStore(box / "session.json")
        sessions.save(StoredState(session=session, allowlist=Allowlist()))

        # What this machine has measured, which is what the dot draws.
        activity = ActivityStore(box / "activity.json")
        activity.save((
            Record(
                start_wall_ms=session.start.wall_ms,
                worked_ms=worked_ms,
                watched_ms=worked_ms,
            ),
        ))

        # And what the daemon has paid for, which is less.
        clocks = EffectiveStore(box / "effective.json")
        clocks.save(
            EffectiveClock(
                session_start_wall_ms=session.start.wall_ms,
                effective_ms=credited_ms,
                credited_total_ms=credited_ms,
                updated_wall_ms=wall_ms,
                updated_boot_ms=boot_ms,
                boot_id=boot_id(),
                moved_wall_ms=wall_ms,
            )
        )
        window = self.overlay_module.Overlay(
            sessions,
            clocks=clocks,
            tracker=Tracker(store=activity, idle=lambda: 0),
        )
        self.addCleanup(window.destroy)
        quiet_senders(window)
        return window

    def test_the_countdown_is_the_measurement_and_not_the_receipt(self):
        # The screenshot: eight seconds measured, four paid for. The block
        # has eight seconds gone, not four.
        window = self.window_for(worked_ms=8_000, credited_ms=4_000)
        window.tick()
        self.assertEqual("24:52", window.clock.get_text())

    def test_a_session_that_just_started_is_already_counting_down(self):
        # Four seconds in, before the first claim has been paid for at all.
        # The countdown used to sit at the full block for five seconds.
        window = self.window_for(worked_ms=4_000, credited_ms=0)
        window.tick()
        self.assertEqual("24:56", window.clock.get_text())

    def test_and_stands_still_once_the_measurement_does(self):
        # Nothing measured and nothing paid for, which is a session whose
        # owner has not touched anything: the block is still whole.
        window = self.window_for(worked_ms=0, credited_ms=0)
        window.tick()
        self.assertEqual("25:00", window.clock.get_text())
