"""
Tests for the guard at the point of the write.

Nothing here freezes anything. These cases all raise before any write
happens, which is the whole point: the refusal has to come from the function
that does the damage, not only from the policy that normally chooses for it.

This file exists because of a real incident rather than a hypothesis. The pure
policy in core/freezer.py was correct, every guard in it held when tested, and
a hand written call to set_frozen() froze the cgroup of the application this
project is developed inside, suspending the session mid script before the line
that would have thawed it.
"""

import os
import unittest

from focus import cgroups


class RefusesToFreezeTheSessionItRunsIn(unittest.TestCase):
    def test_the_callers_own_cgroup_is_refused(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen(cgroups.self_cgroup(), True)

    def test_an_ancestor_of_the_callers_own_cgroup_is_refused(self):
        # Derived from where this process actually is, not written out, so it
        # holds on a CI runner as well as on a desktop. A hardcoded
        # /user.slice/user-1000.slice passed here only because that happens to
        # be an ancestor on this machine.
        own = cgroups.self_cgroup().rstrip("/")
        ancestor = own.rsplit("/", 1)[0] or "/"
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen(ancestor, True)

    def test_the_slices_holding_the_desktop_are_refused(self):
        for path in ("/", "/user.slice", "/system.slice", "/init.scope"):
            with self.subTest(path=path):
                with self.assertRaises(cgroups.RefusedFreeze):
                    cgroups.set_frozen(path, True)

    def test_an_explicit_protected_list_is_honoured(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen(
                "/user.slice/user-1000.slice/user@1000.service/app.slice/app-x.scope",
                True,
                protected_paths=("/user.slice/user-1000.slice/user@1000.service/app.slice",),
            )

    def test_thawing_is_never_refused(self):
        # Thawing cannot hurt anything and has to stay available precisely
        # when something has already gone wrong, so it carries no guard. A
        # path that does not exist is a no-op rather than an error.
        cgroups.set_frozen("/focus-no-such-cgroup-exists", False)
        cgroups.set_frozen(cgroups.self_cgroup(), False)


class ReadsRealState(unittest.TestCase):
    def test_this_machine_has_a_cgroup_v2_mount(self):
        cgroups.check_available()

    def test_the_caller_has_a_cgroup_path(self):
        own = cgroups.self_cgroup()
        self.assertTrue(own.startswith("/"), own)

    def test_a_cgroup_reports_the_processes_below_it(self):
        # Recursive, so an ancestor of this process has to report this
        # process. A non recursive read is how a slice full of the compositor
        # looks safely empty. Asserted by pid rather than by name, since the
        # interpreter is called python3 here and python elsewhere.
        own = cgroups.self_cgroup().rstrip("/")
        ancestor = own.rsplit("/", 1)[0] or "/"
        self.assertIn(str(os.getpid()), cgroups._pids_in(ancestor))
        self.assertTrue(cgroups.processes_in(ancestor))

    def test_nothing_is_left_frozen_on_this_machine(self):
        self.assertEqual(cgroups.frozen_under("/"), ())


if __name__ == "__main__":
    unittest.main()


class TheRaceBetweenDecidingAndWriting(unittest.TestCase):
    """
    The window where a scope is chosen, and a protected process joins it
    before the write lands.

    A browser helper, a shell, a portal the desktop starts on demand: any of
    these can enter a cgroup in the time between a poll and a write. The
    decision cannot be trusted at the moment it is acted on, so set_frozen
    re-reads and re-checks rather than carrying the snapshot forward.
    """

    def setUp(self):
        self.real = cgroups.scope_now
        self.addCleanup(setattr, cgroups, "scope_now", self.real)

    def test_a_protected_process_arriving_late_stops_the_freeze(self):
        from focus.core.freezer import Scope

        target = "/user.slice/user-1000.slice/user@1000.service/app.slice/app-discord-1.scope"

        # What the decision saw: a clean scope holding only Discord.
        clean = Scope(target, ("Discord",))
        self.assertIsNone(__import__(
            "focus.core.freezer", fromlist=["refusal_reason"]
        ).refusal_reason(clean))

        # What is actually there by the time of the write.
        cgroups.scope_now = lambda rel: Scope(rel, ("Discord", "gnome-shell"))
        with self.assertRaises(cgroups.RefusedFreeze) as caught:
            cgroups.set_frozen(target, True)
        self.assertIn("gnome-shell", str(caught.exception))

    def test_a_scope_that_is_still_clean_is_not_refused_by_the_recheck(self):
        from focus.core.freezer import Scope

        target = "/user.slice/user-1000.slice/user@1000.service/app.slice/app-discord-1.scope"
        cgroups.scope_now = lambda rel: Scope(rel, ("Discord",))
        # No exception means the guard allowed it. The write itself then fails
        # on a path that does not exist, which set_frozen treats as a closed
        # app rather than an error.
        cgroups.set_frozen(target, True)

    def test_the_recheck_reads_executables_as_well_as_process_names(self):
        from focus.core.freezer import Scope

        target = "/user.slice/user-1000.slice/user@1000.service/app.slice/app-discord-1.scope"
        cgroups.scope_now = lambda rel: Scope(
            rel, processes=("Discord", "harmless"), executables=("gnome-shell",)
        )
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen(target, True)


class ReadsBothNameSources(unittest.TestCase):
    def test_the_callers_own_scope_reports_comms_and_executables(self):
        scope = cgroups.scope_now(cgroups.self_cgroup())
        self.assertTrue(scope.processes)
        self.assertTrue(scope.executables)

    def test_a_truncated_comm_has_a_full_executable_name_beside_it(self):
        # On this machine the helper's comm is clipped to cowork-linux-he
        # while its exe is cowork-linux-helper, which is the whole reason for
        # reading both.
        scope = cgroups.scope_now(cgroups.self_cgroup())
        clipped = [name for name in scope.processes if len(name) >= 15]
        self.assertTrue(clipped, scope.processes)


class TheDaemonCannotDeadlockItself(unittest.TestCase):
    """
    The deadlock question, answered structurally rather than by a list.

    The way a freezer deadlocks itself is to suspend something it then waits
    on: a helper process, a bus it talks to, the shell that started it. The
    location constraint makes that unreachable rather than merely unlikely,
    because a root systemd service lives in /system.slice and anything it
    spawns inherits that cgroup, and nothing under /system.slice can satisfy
    is_freezable_location at all.
    """

    def test_the_daemons_own_service_is_not_a_freezable_location(self):
        from focus.core.freezer import is_freezable_location

        self.assertFalse(is_freezable_location("/system.slice/focus-daemon.service"))

    def test_a_subprocess_the_daemon_spawns_is_not_freezable_either(self):
        # It inherits the daemon's cgroup, so the same refusal covers the
        # avahi helper and anything else the daemon shells out to.
        from focus.core.freezer import is_freezable_location

        self.assertFalse(
            is_freezable_location("/system.slice/focus-daemon.service/helper-1")
        )

    def test_asking_to_freeze_the_daemons_own_service_is_refused_at_the_write(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen("/system.slice/focus-daemon.service", True)

    def test_thawing_everything_is_always_possible(self):
        # The safety net. A frozen app cannot be rescued by killing it in any
        # convenient way, so the escape has to be the thaw, and the thaw has
        # to work with no session, no config and nothing else running.
        self.assertEqual(cgroups.thaw_all("/"), ())
        self.assertEqual(cgroups.frozen_under("/"), ())

    def test_a_cgroup_that_does_not_exist_cannot_be_killed(self):
        self.assertFalse(cgroups.kill_cgroup("/focus-no-such-cgroup"))


class TheHolderGuardStandsOnItsOwn(unittest.TestCase):
    """
    set_holder_frozen is tested directly rather than only through hold().

    A negative control found this gap: its guard could be deleted and nothing
    went red, because ensure_holder validates the path first and hold() is the
    only caller. That is precisely the shape of the mistake that froze this
    machine's session, where the pure policy was correct and a direct call to
    the writer went around it. A public function has to refuse on its own.
    """

    def test_a_slice_holding_the_desktop_is_refused_as_a_holder(self):
        for path in ("/", "/user.slice", "/system.slice"):
            with self.subTest(path=path):
                with self.assertRaises(cgroups.RefusedFreeze):
                    cgroups.set_holder_frozen(path, True)

    def test_an_app_scope_is_refused_as_a_holder(self):
        scope = "/user.slice/user-1000.slice/user@1000.service/app.slice/app-discord-1.scope"
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_holder_frozen(scope, True)

    def test_the_holder_root_itself_is_refused(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_holder_frozen("/focus.slice", True)

    def test_the_daemons_own_cgroup_is_refused_as_a_holder(self):
        daemon = "/system.slice/focus-daemon.service"
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_holder_frozen(daemon, True, protected_paths=(daemon,))

    def test_thawing_a_bad_holder_is_refused_too(self):
        # Unlike set_frozen, where thawing is deliberately unguarded, a bad
        # holder path is wrong in both directions: writing a 0 to
        # /user.slice/cgroup.freeze is not a rescue, it is a different bug.
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_holder_frozen("/user.slice", False)

    def test_creating_a_bad_holder_is_refused_before_any_mkdir(self):
        with self.assertRaises(cgroups.HolderUnavailable):
            cgroups.ensure_holder("/user.slice")
        with self.assertRaises(cgroups.HolderUnavailable):
            cgroups.ensure_holder("/focus.slice/held/deeper")
