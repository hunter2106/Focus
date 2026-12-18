"""
The account row in the window.

Signed out it is a button, because a menu of nothing is a step towards
nothing. Signed in it is the letter in a ring that every app puts in this
corner, and the click opens the address and the way out. The failure to
guard is both showing at once, which is what happens when one is shown
and the other is never hidden.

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
class TheWindowShowsTheAccount(unittest.TestCase):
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
        self.window.troubles = Troubles(write=[].append, clock=lambda: 1_000)
        quiet_senders(self.window)
        # Shown first, or every visibility assertion below passes for the
        # wrong reason: a widget nobody ever showed reads as hidden, so a
        # missing hide() looks exactly like a working one.
        self.window.settings.show_all()

    def store(self):
        from focus.account import AccountStore
        return AccountStore(self.box / "account.json")

    def signed_in(self, email: str = "someone@example.com"):
        """Put an account in the isolated home and refresh the row."""
        from focus.account import AccountStore
        from focus.core.account import Session
        import focus.account as plumbing

        AccountStore(plumbing.account_path()).save(
            Session("token", "refresh", 9_999_999_999_999), email,
        )
        self.window.refresh_account()

    def test_signed_out_offers_a_button_and_no_menu(self):
        self.window.refresh_account()
        self.assertTrue(self.window.account_button.get_visible())
        self.assertFalse(self.window.account_menu.get_visible())
        self.assertEqual("Sign in", self.window.account_button.get_label())

    def test_signed_in_offers_the_letter_and_hides_the_button(self):
        self.signed_in("rakshit@example.com")
        self.assertFalse(
            self.window.account_button.get_visible(),
            "both the button and the badge are showing",
        )
        self.assertTrue(self.window.account_menu.get_visible())
        self.assertEqual("R", self.window.account_initial.get_label())

    def test_the_menu_holds_the_whole_address(self):
        # The ring has room for one letter. Losing the rest would mean no
        # way at all to see which account you are on.
        self.signed_in("someone@example.com")
        self.assertEqual("someone@example.com", self.window.account_who.get_label())
        self.assertEqual("Sign out", self.window.account_out.get_label())

    def test_an_account_with_no_email_yet_still_has_a_letter(self):
        self.signed_in("")
        self.assertEqual("?", self.window.account_initial.get_label())
        self.assertTrue(self.window.account_who.get_label().strip())

    def test_signing_out_puts_the_button_back(self):
        self.signed_in()
        self.window._on_account(self.window.account_out)
        self.window.refresh_account()
        self.assertTrue(self.window.account_button.get_visible())
        self.assertFalse(self.window.account_menu.get_visible())

    def test_the_row_never_claims_an_account_the_file_does_not_have(self):
        self.signed_in("someone@example.com")
        import focus.account as plumbing
        from focus.account import AccountStore
        AccountStore(plumbing.account_path()).forget()
        self.window.refresh_account()
        self.assertTrue(self.window.account_button.get_visible())


if __name__ == "__main__":
    unittest.main()
