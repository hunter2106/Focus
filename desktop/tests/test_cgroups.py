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

import unittest

from focus import cgroups


class RefusesToFreezeTheSessionItRunsIn(unittest.TestCase):
    def test_the_callers_own_cgroup_is_refused(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen(cgroups.self_cgroup(), True)

    def test_an_ancestor_of_the_callers_own_cgroup_is_refused(self):
        with self.assertRaises(cgroups.RefusedFreeze):
            cgroups.set_frozen("/user.slice/user-1000.slice", True)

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
        # Recursive, so the caller's own slice has to report at least the
        # caller. A non recursive read is how a slice full of the compositor
        # looks safely empty.
        self.assertIn("python3", cgroups.processes_in("/user.slice"))

    def test_nothing_is_left_frozen_on_this_machine(self):
        self.assertEqual(cgroups.frozen_under("/"), ())


if __name__ == "__main__":
    unittest.main()
