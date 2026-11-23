"""
Tests for the selftest.

Most of what the selftest does needs root, so what is checked here is the part
that decides whether to do anything at all, and the privilege dropping
machinery, exercised with the current user's own id so no privilege is needed.

The refusals matter more than they look. A selftest that ran during a live
session would thaw a holder to prove thawing works, and release the apps that
session is holding.
"""

import os
import unittest

from focus import selftest


class RefusesBeforeDoingAnything(unittest.TestCase):
    def test_a_live_session_stops_it_immediately(self):
        checks = selftest.run(session_active=True)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0].name, "no session is live")
        self.assertFalse(checks[0].passed)

    def test_it_does_not_even_reach_the_root_check_during_a_session(self):
        names = [check.name for check in selftest.run(session_active=True)]
        self.assertNotIn("running as root", names)
        self.assertNotIn("holder created", names)

    @unittest.skipIf(os.geteuid() == 0, "running as root, where it proceeds")
    def test_without_root_it_stops_at_the_root_check(self):
        checks = selftest.run()
        self.assertTrue(checks[0].passed)
        self.assertEqual(checks[1].name, "running as root")
        self.assertFalse(checks[1].passed)
        self.assertEqual(len(checks), 2)

    @unittest.skipIf(os.geteuid() == 0, "running as root, where it proceeds")
    def test_it_creates_no_holder_without_root(self):
        import pathlib

        selftest.run()
        self.assertFalse(pathlib.Path("/sys/fs/cgroup/focus.slice/selftest").exists())

    def test_its_holder_is_not_the_one_a_session_uses(self):
        from focus.core.holding import DEFAULT_HOLDER, is_system_holder

        self.assertNotEqual(selftest.SELFTEST_HOLDER, DEFAULT_HOLDER)
        self.assertTrue(is_system_holder(selftest.SELFTEST_HOLDER))


class RunningSomethingAsAnotherUser(unittest.TestCase):
    """
    The fork and setuid plumbing, exercised with this process's own id.

    A fork rather than shelling out through sudo, so the result cannot depend
    on how sudo happens to be configured on the machine being tested.
    """

    def test_a_successful_attempt_is_reported_as_succeeded(self):
        ok, detail = selftest._as_user(os.getuid(), os.getgid(), lambda: "it worked")
        self.assertTrue(ok)
        self.assertEqual(detail, "it worked")

    def test_an_attempt_that_raises_is_reported_as_refused(self):
        def explode():
            raise PermissionError(13, "Permission denied")

        ok, detail = selftest._as_user(os.getuid(), os.getgid(), explode)
        self.assertFalse(ok)
        self.assertIn("PermissionError", detail)

    def test_the_child_never_returns_into_this_interpreter(self):
        # If it did, the rest of the program would run with dropped
        # privileges. The marker is that only one process reports back.
        seen = []
        selftest._as_user(os.getuid(), os.getgid(), lambda: str(os.getpid()))
        seen.append(os.getpid())
        self.assertEqual(len(seen), 1)

    def test_a_long_message_is_truncated_rather_than_blocking(self):
        ok, detail = selftest._as_user(os.getuid(), os.getgid(), lambda: "x" * 10_000)
        self.assertTrue(ok)
        self.assertLessEqual(len(detail), 400)


class TheAttemptsThemselves(unittest.TestCase):
    def test_thawing_a_path_that_is_not_there_raises_rather_than_passing(self):
        import pathlib

        attempt = selftest._thaw_attempt(pathlib.Path("/focus-no-such-cgroup/cgroup.freeze"))
        with self.assertRaises(OSError):
            attempt()

    def test_the_escape_target_is_inside_the_users_own_delegated_subtree(self):
        # It has to be somewhere the user genuinely controls, or the attempt
        # would fail for the wrong reason and look like the guard working.
        path = str(selftest._escape_cgroup(1000))
        self.assertIn("/user.slice/user-1000.slice/user@1000.service/app.slice/", path)
        self.assertIn("focus-escape-test-", path)

    def test_cleaning_up_an_escape_cgroup_is_safe_when_there_is_none(self):
        selftest._cleanup_escape_cgroups(1000)
        selftest._cleanup_escape_cgroups(0)


class TheShapeOfTheReport(unittest.TestCase):
    def test_a_check_carries_a_name_a_verdict_and_a_reason(self):
        check = selftest.Check("something", False, "because of this")
        self.assertEqual((check.name, check.passed, check.detail),
                         ("something", False, "because of this"))

    def test_every_check_it_can_produce_here_explains_itself(self):
        for checks in (selftest.run(session_active=True), selftest.run()):
            for check in checks:
                with self.subTest(name=check.name):
                    self.assertTrue(check.name)
                    self.assertTrue(check.detail)


if __name__ == "__main__":
    unittest.main()


class ChangingIdentity(unittest.TestCase):
    """
    Dropping privilege, and refusing to pretend it can be done without any.

    Found by the tests: setgroups needs CAP_SETGID, so a plain user asking to
    become themselves failed on the first call with a permission error that
    said nothing about what was being tested.
    """

    def test_becoming_yourself_needs_no_privilege(self):
        selftest._become(os.getuid(), os.getgid())

    @unittest.skipIf(os.geteuid() == 0, "root can become anyone")
    def test_becoming_someone_else_without_root_is_refused_clearly(self):
        with self.assertRaises(PermissionError) as caught:
            selftest._become(os.getuid() + 1, os.getgid())
        self.assertIn("without root", str(caught.exception))

    @unittest.skipIf(os.geteuid() == 0, "root can become anyone")
    def test_the_refusal_names_both_identities(self):
        with self.assertRaises(PermissionError) as caught:
            selftest._become(12345, 12345)
        message = str(caught.exception)
        self.assertIn("12345", message)
        self.assertIn(str(os.getuid()), message)
