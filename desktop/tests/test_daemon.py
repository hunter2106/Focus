"""
Tests for the daemon's loop.

The clock, the sleep and the world are all injected, so a whole session is
walked here in microseconds and the sequence of holds and releases is checked
against the plan's phases. Nothing in this file touches a cgroup.

The cases that matter most are the exits. A frozen app cannot be rescued
conveniently, so a daemon that goes away without releasing leaves apps held
until a reboot.
"""

import tempfile
import unittest
from pathlib import Path

from focus.cgroups import HoldReport
from focus.core.allowlist import Allowlist
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart
from focus.core.state import StoredState
from focus.core.supervisor import Enforcement
from focus.daemon import Loop
from focus.store import EffectiveStore, SessionStore

START = SessionStart(wall_ms=1_700_000_000_000, boot_ms=1_000_000)
BLOCKED = ("discord", "vlc")

# Large enough that every sleep lands exactly on the next phase boundary,
# which walks a plan in one iteration per phase.
TO_THE_BOUNDARY = 10**9


class FakeEnforcer:
    def __init__(self, report: HoldReport | None = None, held: int = 0):
        self.calls: list[str] = []
        self.blocked_seen: list[tuple[str, ...]] = []
        self.report = report or HoldReport(holder="/focus.slice/held", system_holder=True)
        self.held = held
        self.strays: tuple[str, ...] = ()

    def hold(self, blocked):
        self.calls.append("hold")
        self.blocked_seen.append(tuple(blocked))
        return self.report

    def release(self):
        self.calls.append("release")
        return self.held

    def thaw_strays(self):
        self.calls.append("thaw_strays")
        return self.strays


class Harness(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = SessionStore(Path(self.directory.name) / "session.json")
        # Injected, or the loop writes the effort clock to /var/lib/focus on
        # the machine running the tests. The first run of these caught that,
        # which is the whole argument for the store being a parameter.
        self.clocks = EffectiveStore(Path(self.directory.name) / "effective.json")
        self.boot_id = "boot-one"
        self.enforcer = FakeEnforcer()
        self.logged: list[str] = []
        self.elapsed = 0
        self.slept: list[float] = []

    def _loop(self, poll_ms=TO_THE_BOUNDARY):
        return Loop(
            store=self.store,
            enforcer=self.enforcer,
            wall=lambda: START.wall_ms + self.elapsed,
            boot=lambda: START.boot_ms + self.elapsed,
            sleep=self._sleep,
            log=self.logged.append,
            poll_ms=poll_ms,
            clocks=self.clocks,
            boot_id_of=lambda: self.boot_id,
        )

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.elapsed += int(seconds * 1000)

    def _at(self, loop, elapsed_ms):
        """
        Run one iteration with the session this far along.

        Two iterations, not one, and that is the behaviour rather than the
        harness: the first tick of a session plants the clock and measures
        nothing, so a test that teleported straight to minute twenty-six
        would find a session still at its beginning. Which is correct, and
        is what a daemon restarted mid session now sees.
        """
        loop.run_once()
        self.elapsed = elapsed_ms
        return loop.run_once()

    def _save(self, settings=None, allowlist=None):
        self.store.save(StoredState(
            session=Session(settings or FocusSettings(), START),
            allowlist=allowlist or Allowlist(task="DSA", freeze=BLOCKED),
        ))


class TheDaemonKeepsTheEffortClock(Harness):
    """
    Nothing reads the clock yet, so none of this changes a phase boundary.
    What it does prove is the three things that can only really go wrong in
    production: the file, whose session it belongs to, and what a reboot
    does to it.
    """

    def clock(self):
        return self.clocks.load()

    def test_no_session_means_no_clock_is_written(self):
        self._loop().run_once()
        self.assertIsNone(self.clock())

    def test_a_session_starts_its_clock_at_zero(self):
        self._save()
        self._loop().run_once()
        clock = self.clock()
        self.assertIsNotNone(clock)
        self.assertEqual(0, clock.effective_ms)
        self.assertEqual(START.wall_ms, clock.session_start_wall_ms)

    def test_and_says_so_once_rather_than_every_tick(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        self.assertEqual(
            1, len([m for m in self.logged if "effort clock started" in m])
        )

    def test_it_moves_on_by_the_span_between_ticks(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 5 * MINUTE_MS
        loop.run_once()
        self.assertEqual(5 * MINUTE_MS, self.clock().effective_ms)

    def test_which_is_wall_elapsed_while_nothing_reports(self):
        # The point of this change: the clock exists and tracks exactly what
        # the session already tracked, so not one boundary moves. Claims
        # arrive next, and this is the line that will stop being true.
        self._save()
        loop = self._loop()
        loop.run_once()
        for _ in range(4):
            self.elapsed += 3 * MINUTE_MS
            loop.run_once()
        self.assertEqual(12 * MINUTE_MS, self.clock().effective_ms)

    def test_it_survives_the_daemon_being_replaced(self):
        # Two Loops over one store, which is what a restart looks like from
        # the file's point of view.
        self._save()
        self._loop().run_once()
        self.elapsed += 2 * MINUTE_MS
        self._loop().run_once()
        self.assertEqual(2 * MINUTE_MS, self.clock().effective_ms)

    def test_a_clock_from_another_session_is_ignored_rather_than_inherited(self):
        # The head start this check exists to prevent: a session that ran
        # for twenty minutes, then a new one started, and the file still
        # there claiming twenty minutes are done.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 20 * MINUTE_MS
        loop.run_once()
        self.assertEqual(20 * MINUTE_MS, self.clock().effective_ms)

        later = SessionStart(wall_ms=START.wall_ms + 10**6, boot_ms=START.boot_ms)
        self.store.save(StoredState(
            session=Session(FocusSettings(), later),
            allowlist=Allowlist(task="DSA", freeze=BLOCKED),
        ))
        loop.run_once()
        self.assertEqual(0, self.clock().effective_ms)
        self.assertEqual(later.wall_ms, self.clock().session_start_wall_ms)

    def test_a_finished_session_takes_its_clock_with_it(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += FocusSettings().build_plan().total_ms + MINUTE_MS
        loop.run_once()
        self.assertIsNone(self.clock())

    def test_a_reboot_measures_the_span_on_the_wall_clock(self):
        # The boot clock restarted, so the difference on it is meaningless.
        # Three minutes of wall time passed, and three is what is credited.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 3 * MINUTE_MS
        self.boot_id = "boot-two"
        loop.boot = lambda: 42
        loop.run_once()
        self.assertEqual(3 * MINUTE_MS, self.clock().effective_ms)

    def test_a_clock_that_cannot_be_written_does_not_stop_the_daemon(self):
        # A daemon that exits because it could not write a convenience file
        # is a daemon that has stopped holding your apps.
        self._save()
        self.clocks.path = Path("/var/lib/focus-does-not-exist/nope/clock.json")
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.HOLD)

    def test_and_complains_once_rather_than_every_second(self):
        self._save()
        self.clocks.path = Path("/var/lib/focus-does-not-exist/nope/clock.json")
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        loop.run_once()
        self.assertEqual(
            1, len([m for m in self.logged if "could not write" in m])
        )


class WithNoSession(Harness):
    def test_it_releases_and_never_holds(self):
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.RELEASE)
        self.assertEqual(self.enforcer.calls, ["release"])

    def test_it_says_so_once_rather_than_every_tick(self):
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        loop.run_once()
        self.assertEqual([m for m in self.logged if "no session" in m],
                         ["release: no session is running"])


class DuringASession(Harness):
    def test_focus_holds_the_apps_from_the_allowlist(self):
        self._save()
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.HOLD)
        self.assertEqual(self.enforcer.calls, ["hold"])
        self.assertEqual(self.enforcer.blocked_seen, [BLOCKED])

    def test_the_blocklist_comes_from_the_stored_session_not_from_a_file(self):
        # Which is what makes it immutable for the life of the session.
        self._save(allowlist=Allowlist(task="writing", freeze=("slack",)))
        self._loop().run_once()
        self.assertEqual(self.enforcer.blocked_seen, [("slack",)])

    def test_a_break_releases(self):
        self._save()
        decision = self._at(self._loop(), 26 * MINUTE_MS)
        self.assertIs(decision.enforcement, Enforcement.RELEASE)
        self.assertEqual(self.enforcer.calls[-1], "release")

    def test_a_whole_session_holds_exactly_the_focus_phases(self):
        # Walked in fixed steps rather than by sleeping to each boundary,
        # because a focus phase no longer has a boundary it can sleep to:
        # when it ends depends on work not yet done. Half a minute a step,
        # which is finer than any phase here.
        settings = FocusSettings(focus_minutes=5, short_break_minutes=1, focus_blocks_per_set=3)
        self._save(settings)
        plan = settings.build_plan()
        loop = self._loop(poll_ms=30_000)
        step = 30_000

        seen = []
        wanted = []
        while self.elapsed < plan.total_ms:
            decision = loop.run_once()
            snapshot = plan.snapshot_at(self.elapsed)
            seen.append(decision.should_hold)
            wanted.append(snapshot is not None and snapshot.kind.is_focus)
            self.elapsed += step

        self.assertEqual(seen, wanted)
        # And it really did walk the whole plan rather than stopping early.
        self.assertEqual(plan.total_ms // step, len(seen))
        self.assertIn(True, seen)
        self.assertIn(False, seen)

    def test_the_session_is_cleared_once_the_plan_ends(self):
        self._save()
        decision = self._at(self._loop(), FocusSettings().build_plan().total_ms)
        self.assertTrue(decision.session_over)
        self.assertIsNone(self.store.load())
        self.assertIn("session finished, clearing it", self.logged)

    def test_clearing_a_finished_session_releases_rather_than_holds(self):
        self._save()
        self._at(self._loop(), FocusSettings().build_plan().total_ms)
        self.assertEqual(self.enforcer.calls[-1], "release")


class WhatItReports(Harness):
    def test_processes_it_held_are_named(self):
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            moved=(101, 102), moved_names=("Discord", "vlc"),
        )
        self._save()
        self._loop().run_once()
        self.assertIn("held 2 processes: Discord, vlc", self.logged)

    def test_a_refusal_is_never_silent(self):
        # A guard that refuses quietly is indistinguishable from one that is
        # not running.
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            kept=((7, "it is gnome-shell, which has to keep running"),),
            scopes_refused=(("/user.slice/x", "not a launched application"),),
        )
        self._save()
        self._loop().run_once()
        self.assertTrue(any("left 7 alone" in m for m in self.logged))
        self.assertTrue(any("refused /user.slice/x" in m for m in self.logged))

    def test_a_failure_to_hold_is_shouted_about(self):
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            failed=((9, "permission denied"),),
        )
        self._save()
        self._loop().run_once()
        self.assertTrue(any("FAILED to hold 9" in m for m in self.logged))

    def test_rubbish_on_disk_does_not_stop_the_daemon(self):
        # A daemon that exits on a bad session file is a daemon that stops
        # enforcing, which is worse than one that enforces nothing loudly.
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{ not json")
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.RELEASE)


class Exits(Harness):
    def test_startup_thaws_what_an_earlier_run_left_frozen(self):
        self.enforcer.strays = ("/user.slice/x", "/user.slice/y")
        loop = self._loop()
        loop.request_stop()
        loop.run()
        self.assertEqual(self.enforcer.calls[0], "thaw_strays")
        self.assertIn("thawed 2 cgroups left frozen by an earlier run", self.logged)

    def test_stopping_releases_before_returning(self):
        self._save()
        loop = self._loop()
        loop.request_stop()
        loop.run()
        self.assertEqual(self.enforcer.calls[-1], "release")
        self.assertTrue(any("stopping, released" in m for m in self.logged))

    def test_an_exception_in_the_loop_still_releases(self):
        self._save()
        loop = self._loop()
        broken = FakeEnforcer()

        def explode(_blocked):
            broken.calls.append("hold")
            raise RuntimeError("the kernel said no")

        broken.hold = explode
        loop.enforcer = broken
        with self.assertRaises(RuntimeError):
            loop.run()
        self.assertEqual(broken.calls[-1], "release")

    def test_it_does_not_sleep_once_asked_to_stop(self):
        self._save()
        loop = self._loop()
        original = loop.run_once

        def stop_after_one():
            result = original()
            loop.request_stop()
            return result

        loop.run_once = stop_after_one
        loop.run()
        self.assertEqual(self.slept, [])

    def test_a_signal_handler_only_asks_and_does_not_act(self):
        # So a signal arriving mid hold cannot interleave with it. The release
        # happens on the way out of run(), in one place.
        loop = self._loop()
        loop.request_stop(15, None)
        self.assertTrue(loop.stopping)
        self.assertEqual(self.enforcer.calls, [])


if __name__ == "__main__":
    unittest.main()
