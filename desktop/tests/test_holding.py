"""
Tests for the holding decision.

The holder is the one cgroup this project freezes directly, so it skips the
app.slice location constraint that guards everything else. These tests exist
to make that exemption impossible to widen by accident, and to check the
per process guard, which is a different question from the per scope one:
freezing a scope leaves its contents where they are, while moving a process
takes it somewhere else and leaving the others behind does not undo that.
"""

import unittest

from focus.core.holding import (
    DEFAULT_HOLDER,
    HOLDER_ROOT,
    Process,
    decide_hold,
    holder_refusal,
    is_sandbox_holder,
    is_system_holder,
    is_valid_holder,
)

APPS = "/user.slice/user-1000.slice/user@1000.service/app.slice"
DAEMON = "/system.slice/focus-daemon.service"


class WhatMayBeAHolder(unittest.TestCase):
    def test_the_default_holder_is_valid(self):
        self.assertTrue(is_valid_holder(DEFAULT_HOLDER))
        self.assertTrue(is_system_holder(DEFAULT_HOLDER))
        self.assertIsNone(holder_refusal(DEFAULT_HOLDER))

    def test_a_trailing_slash_is_tolerated(self):
        self.assertTrue(is_valid_holder(DEFAULT_HOLDER + "/"))

    def test_the_holder_root_itself_is_not_a_holder(self):
        # It would become the parent of the real holder, so freezing it would
        # freeze everything held plus anything added later by any means.
        self.assertFalse(is_valid_holder(HOLDER_ROOT))

    def test_nesting_deeper_than_one_level_is_not_a_holder(self):
        self.assertFalse(is_valid_holder(HOLDER_ROOT + "/held/inner"))

    def test_the_slices_that_hold_the_desktop_are_never_holders(self):
        for path in ("/", "/user.slice", "/system.slice", "/init.scope", APPS):
            with self.subTest(path=path):
                self.assertFalse(is_valid_holder(path))
                self.assertIsNotNone(holder_refusal(path))

    def test_an_app_scope_is_not_a_holder(self):
        self.assertFalse(is_valid_holder(APPS + "/app-com.google.Chrome-2973.scope"))

    def test_the_daemons_own_cgroup_is_not_a_holder(self):
        self.assertIsNotNone(holder_refusal(DAEMON, protected_paths=(DAEMON,)))

    def test_an_ancestor_of_the_holder_is_refused_when_protected(self):
        self.assertIsNotNone(
            holder_refusal(DEFAULT_HOLDER, protected_paths=(DEFAULT_HOLDER + "/x",))
        )

    def test_a_lookalike_path_is_not_a_holder(self):
        for path in ("/evil/focus.slice/held", "/focus.sliceX/held", "/focus.slice"):
            with self.subTest(path=path):
                self.assertFalse(is_valid_holder(path))


class TheSandboxHolder(unittest.TestCase):
    def test_a_sandbox_under_the_users_app_slice_is_recognised(self):
        self.assertTrue(is_sandbox_holder(APPS + "/focus-held-1234"))
        self.assertTrue(is_valid_holder(APPS + "/focus-held-1234"))

    def test_a_sandbox_is_not_mistaken_for_the_real_holder(self):
        # It gives none of the guarantees, since the user owns it, so the
        # distinction has to survive in the type of answer, not just in a
        # comment.
        self.assertFalse(is_system_holder(APPS + "/focus-held-1234"))

    def test_an_arbitrary_user_cgroup_is_not_a_sandbox(self):
        for name in ("app-discord-1.scope", "held", "focus", "notfocus-held"):
            with self.subTest(name=name):
                self.assertFalse(is_sandbox_holder(APPS + "/" + name))

    def test_a_sandbox_name_outside_app_slice_is_not_a_sandbox(self):
        self.assertFalse(is_sandbox_holder("/user.slice/focus-held-1"))
        self.assertFalse(is_sandbox_holder("/system.slice/focus-held-1"))


class WhichProcessesMove(unittest.TestCase):
    def test_an_ordinary_app_process_moves(self):
        decision = decide_hold((Process(4321, "Discord"), Process(4322, "Discord Helper")))
        self.assertEqual(decision.move, (4321, 4322))
        self.assertEqual(decision.keep, ())

    def test_init_never_moves(self):
        decision = decide_hold((Process(1, "systemd"), Process(0, "")))
        self.assertEqual(decision.move, ())
        self.assertEqual(len(decision.keep), 2)

    def test_the_holder_never_moves_itself(self):
        decision = decide_hold((Process(99, "python3"), Process(100, "Discord")), own_pid=99)
        self.assertEqual(decision.move, (100,))

    def test_a_protected_process_inside_a_chosen_scope_stays(self):
        # The case the per scope check cannot answer. A scope may pass as a
        # whole and still contain one process that must not be moved, and
        # moving it is not undone by leaving the rest alone.
        decision = decide_hold((Process(10, "Discord"), Process(11, "gnome-shell")))
        self.assertEqual(decision.move, (10,))
        self.assertIn("gnome-shell", decision.kept_reasons[11])

    def test_a_renamed_process_is_caught_by_its_executable(self):
        decision = decide_hold((Process(12, "harmless", exe="gnome-shell"),))
        self.assertEqual(decision.move, ())
        self.assertIn("gnome-shell", decision.kept_reasons[12])

    def test_a_clipped_comm_still_matches(self):
        decision = decide_hold((Process(13, "gnome-session-b"),))
        self.assertEqual(decision.move, ())

    def test_every_refusal_explains_itself(self):
        decision = decide_hold(
            (Process(1, "systemd"), Process(14, "chrome"), Process(15, "claude-desktop"))
        )
        self.assertEqual(decision.move, ())
        for pid, reason in decision.keep:
            with self.subTest(pid=pid):
                self.assertTrue(reason)

    def test_nothing_in_nothing_out(self):
        self.assertEqual(decide_hold(()), decide_hold(()))
        self.assertEqual(decide_hold(()).move, ())


if __name__ == "__main__":
    unittest.main()
