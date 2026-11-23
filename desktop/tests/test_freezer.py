"""
Tests for the freeze decision.

The interesting cases are all the same shape: something that looks freezable
but would take the desktop down with it. A wrong answer here does not annoy
you, it ends your login session, so the guards are tested individually and
then together.

The scope paths and process names are the real ones from this machine, read
out of /sys/fs/cgroup and /proc rather than invented.
"""

import unittest

from focus.core.freezer import (
    NEVER_FREEZE,
    REFUSE_PATHS,
    Scope,
    freeze_targets,
    is_protected,
    name_matches,
)

USER = "/user.slice/user-1000.slice/user@1000.service"
APPS = USER + "/app.slice"
DAEMON = "/system.slice/focus-daemon.service"

BLOCKED = ("discord", "telegram-desktop", "slack", "spotify", "vlc", "steam")


class Matching(unittest.TestCase):
    def test_an_exact_name_matches(self):
        self.assertTrue(name_matches("discord", "discord"))

    def test_the_case_does_not_matter(self):
        # Discord's own process reports a capital D.
        self.assertTrue(name_matches("Discord", "discord"))

    def test_a_name_clipped_by_the_kernel_still_matches(self):
        # /proc/PID/comm is truncated, so telegram-desktop arrives as
        # telegram-deskto and a plain equality check would never fire.
        self.assertTrue(name_matches("telegram-deskto", "telegram-desktop"))
        self.assertTrue(name_matches("gnome-session-b", "gnome-session-binary"))
        self.assertTrue(name_matches("at-spi-bus-laun", "at-spi-bus-launcher"))

    def test_a_short_prefix_is_not_a_match(self):
        self.assertFalse(name_matches("tele", "telegram-desktop"))
        self.assertFalse(name_matches("code", "codium"))

    def test_a_different_name_does_not_match(self):
        self.assertFalse(name_matches("firefox", "discord"))

    def test_nothing_matches_nothing(self):
        self.assertFalse(name_matches("", "discord"))
        self.assertFalse(name_matches("discord", ""))


class Protection(unittest.TestCase):
    def test_the_daemons_own_cgroup_is_protected(self):
        self.assertTrue(is_protected(DAEMON, (DAEMON,)))

    def test_an_ancestor_of_the_daemon_is_protected(self):
        # Freezing a parent freezes everything below it, so this is how the
        # daemon structurally cannot suspend itself and then be unable to thaw.
        self.assertTrue(is_protected("/system.slice", (DAEMON,)))
        self.assertTrue(is_protected("/", (DAEMON,)))

    def test_a_sibling_of_the_daemon_is_not_protected(self):
        self.assertFalse(is_protected("/system.slice/cups.service", (DAEMON,)))

    def test_a_path_that_merely_shares_a_prefix_is_not_an_ancestor(self):
        self.assertFalse(is_protected("/system.slice-other", (DAEMON,)))

    def test_a_trailing_slash_does_not_change_the_answer(self):
        self.assertTrue(is_protected(DAEMON + "/", (DAEMON,)))


class FreezeTargets(unittest.TestCase):
    def test_a_blocked_app_in_its_own_scope_is_frozen(self):
        scopes = (Scope(APPS + "/app-discord.scope", ("Discord", "Discord Helper")),)
        self.assertEqual(freeze_targets(scopes, BLOCKED), (APPS + "/app-discord.scope",))

    def test_an_app_that_is_not_blocked_is_left_alone(self):
        scopes = (Scope(APPS + "/app-code.scope", ("code", "code-oss")),)
        self.assertEqual(freeze_targets(scopes, BLOCKED), ())

    def test_an_empty_blocklist_freezes_nothing(self):
        scopes = (Scope(APPS + "/app-discord.scope", ("Discord",)),)
        self.assertEqual(freeze_targets(scopes, ()), ())

    def test_a_clipped_process_name_is_still_caught(self):
        scopes = (Scope(APPS + "/app-telegram.scope", ("telegram-deskto",)),)
        self.assertEqual(freeze_targets(scopes, BLOCKED), (APPS + "/app-telegram.scope",))

    def test_several_scopes_are_returned_in_order(self):
        scopes = (
            Scope(APPS + "/app-slack.scope", ("slack",)),
            Scope(APPS + "/app-code.scope", ("code",)),
            Scope(APPS + "/app-vlc.scope", ("vlc",)),
        )
        self.assertEqual(
            freeze_targets(scopes, BLOCKED),
            (APPS + "/app-slack.scope", APPS + "/app-vlc.scope"),
        )

    def test_the_compositor_is_never_frozen_even_if_it_sits_with_a_blocked_app(self):
        # This is the guard that matters. If a blocked app somehow shares a
        # cgroup with gnome-shell, the right answer is to do nothing, because
        # freezing the compositor ends the session.
        scopes = (Scope(USER + "/session.slice", ("gnome-shell", "Discord")),)
        self.assertEqual(freeze_targets(scopes, BLOCKED), ())

    def test_every_protected_process_blocks_its_whole_scope(self):
        for protected in sorted(NEVER_FREEZE):
            scopes = (Scope(APPS + "/app-mixed.scope", (protected, "discord")),)
            with self.subTest(protected=protected):
                self.assertEqual(freeze_targets(scopes, BLOCKED), ())

    def test_the_slices_that_hold_the_desktop_are_refused_outright(self):
        # cgroup.procs is not recursive, so a careless reader sees these as
        # nearly empty. They are refused by path as a second line of defence,
        # independently of what a caller claims is inside them.
        for path in REFUSE_PATHS:
            scopes = (Scope(path, ("discord",)),)
            with self.subTest(path=path):
                self.assertEqual(freeze_targets(scopes, BLOCKED), ())

    def test_the_daemon_cannot_freeze_itself(self):
        scopes = (Scope(DAEMON, ("focus-daemon", "discord")),)
        self.assertEqual(freeze_targets(scopes, BLOCKED, protected_paths=(DAEMON,)), ())

    def test_the_guards_are_checked_before_the_match(self):
        # A blocklist containing something essential must not be able to act,
        # whatever is in it, because the blocklist comes from a file.
        scopes = (
            Scope(USER + "/session.slice", ("gnome-shell",)),
            Scope(APPS + "/app-discord.scope", ("Discord",)),
        )
        reckless = ("gnome-shell", "systemd", "discord")
        self.assertEqual(
            freeze_targets(scopes, reckless), (APPS + "/app-discord.scope",)
        )


if __name__ == "__main__":
    unittest.main()
