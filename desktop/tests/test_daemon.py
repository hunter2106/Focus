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
from focus.store import SessionStore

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
        )

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.elapsed += int(seconds * 1000)

    def _save(self, settings=None, allowlist=None):
        self.store.save(StoredState(
            session=Session(settings or FocusSettings(), START),
            allowlist=allowlist or Allowlist(task="DSA", freeze=BLOCKED),
        ))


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
        self.elapsed = 26 * MINUTE_MS
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.RELEASE)
        self.assertEqual(self.enforcer.calls, ["release"])

    def test_a_whole_session_holds_exactly_the_focus_phases(self):
        settings = FocusSettings(focus_minutes=5, short_break_minutes=1, focus_blocks_per_set=3)
        self._save(settings)
        plan = settings.build_plan()
        loop = self._loop()

        seen = []
        for _ in plan.phases:
            decision = loop.run_once()
            seen.append(decision.should_hold)
            self._sleep(decision.sleep_ms / 1000)

        self.assertEqual(seen, [phase.kind.is_focus for phase in plan.phases])
        self.assertEqual(len(self.slept), len(plan.phases))

    def test_the_session_is_cleared_once_the_plan_ends(self):
        self._save()
        self.elapsed = FocusSettings().build_plan().total_ms
        decision = self._loop().run_once()
        self.assertTrue(decision.session_over)
        self.assertIsNone(self.store.load())
        self.assertIn("session finished, clearing it", self.logged)

    def test_clearing_a_finished_session_releases_rather_than_holds(self):
        self._save()
        self.elapsed = FocusSettings().build_plan().total_ms
        self._loop().run_once()
        self.assertEqual(self.enforcer.calls, ["release"])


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
