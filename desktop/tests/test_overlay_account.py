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
        # The stack has no visible child until its children are shown,
        # which is exactly the trap the window hit: deciding the door
        # before show_all does not survive show_all.
        self.window.doors.show_all()
        self.window.settings.show_all()
        self.window.refresh_account()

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


@unittest.skipUnless(have_display(), "needs a display")
class TheWindowHasADoor(TheWindowShowsTheAccount):
    """
    The window is gated behind signing in.

    What it gates is worth being exact about, because the two are easy
    to confuse: it is a door in front of the **window**, not in front of
    the blocking. The daemon is root owned, runs on its own, and holds
    its cgroup whether or not anybody is signed in or any window is
    open. Nothing here is a security boundary.
    """

    def test_signed_out_the_window_shows_the_door_and_not_the_timer(self):
        self.window.refresh_account()
        self.assertEqual("gate", self.window.doors.get_visible_child_name())

    def test_signed_in_the_window_shows_the_timer(self):
        self.signed_in()
        self.assertEqual("card", self.window.doors.get_visible_child_name())

    def test_the_door_starts_shut(self):
        # A door that opens first and closes a tick later is not a door:
        # the timer would be readable for a frame on every launch.
        from focus.store import SessionStore
        fresh = self.overlay_module.Overlay(SessionStore(self.box / "second.json"))
        self.addCleanup(fresh.destroy)
        fresh.doors.show_all()
        fresh.refresh_account()
        self.assertEqual("gate", fresh.doors.get_visible_child_name())

    def test_opening_settings_does_not_reopen_the_door(self):
        # show_all() re-shows everything it contains, which is how both
        # halves of the account row ended up on screen at once.
        self.signed_in()
        self.window.settings.show_all()
        self.window.refresh_account()
        self.assertEqual("card", self.window.doors.get_visible_child_name())
        self.assertFalse(self.window.account_button.get_visible())
        self.assertTrue(self.window.account_menu.get_visible())

    def test_the_first_showing_settles_the_door(self):
        """
        Driven through apply(), which is the path the window actually
        takes, rather than by calling refresh_account directly.

        That distinction is the whole test. show_all() makes both sides
        of the stack visible, so the stack settles on the first one,
        which is the timer. Calling refresh_account by hand afterwards
        hides that: the earlier tests here all passed with the fix
        deleted, because their setUp did the call the window was
        supposed to be making for itself.
        """
        from focus.store import SessionStore

        fresh = self.overlay_module.Overlay(SessionStore(self.box / "third.json"))
        self.addCleanup(fresh.destroy)
        fresh.troubles = self.window.troubles
        quiet_senders(fresh)
        self.assertFalse(fresh._shown, "this test is no longer driving the first showing")
        from focus.core.display import overlay_state

        fresh.apply(overlay_state(None, 0, 1))
        self.assertEqual(
            "gate", fresh.doors.get_visible_child_name(),
            "show_all opened the door and nothing shut it again",
        )

    def test_the_door_says_the_blocking_is_still_running(self):
        # Somebody who signs out must not think they have unblocked
        # themselves, because they have not.
        said = []

        def walk(widget):
            getter = getattr(widget, "get_label", None)
            if getter:
                said.append(getter() or "")
            children = getattr(widget, "get_children", None)
            if children:
                for child in children():
                    walk(child)

        walk(self.window.gate)
        words = " ".join(said).lower()
        self.assertIn("blocking keeps running", words)


@unittest.skipUnless(have_display(), "needs a display")
class TheWindowShowsWhatIsPaidFor(TheWindowShowsTheAccount):
    """
    The billing rows.

    Two things here are worth guarding. A button nobody can act on is a
    promise the screen cannot keep, so the buttons follow the state.
    And an unreachable project is not an unsubscribed account: saying
    "no subscription" because a request timed out tells somebody they
    have lost something they still have.
    """

    def row(self, status, entitled=True, ends=1_900_000_000_000, grace=None):
        from focus.core.billing import Billing
        return Billing(status=status, current_period_end=ends,
                       grace_until=grace, entitled=entitled)

    def draw(self, billing, plan=True):
        from focus.core.billing import Plan
        self.window._billing = billing
        self.window._plan = Plan("relay-monthly", 9900, "INR", "month") if plan else None
        self.window._draw_billing()

    def test_an_account_with_no_subscription_is_offered_the_price(self):
        self.draw(self.row("none"))
        self.assertIn("No subscription", self.window.billing_line.get_label())
        self.assertEqual("₹99 a month", self.window.billing_price.get_label())
        self.assertTrue(self.window.billing_buy.get_visible())
        self.assertFalse(self.window.billing_manage.get_visible())

    def test_a_paid_account_is_not_offered_a_second_one(self):
        self.draw(self.row("active"))
        self.assertFalse(self.window.billing_buy.get_visible(),
                         "it offered to sell something already owned")
        self.assertTrue(self.window.billing_manage.get_visible())
        self.assertFalse(self.window.billing_price.get_visible())

    def test_a_failed_payment_says_it_still_works(self):
        self.draw(self.row("past_due", entitled=True, grace=1_900_000_000_000))
        said = self.window.billing_line.get_label()
        self.assertIn("keeps working", said)
        self.assertIn("until", said, "it does not say when it stops")

    def test_an_unreachable_project_is_not_an_unsubscribed_account(self):
        self.draw(None)
        said = self.window.billing_line.get_label()
        self.assertIn("Could not check", said)
        self.assertNotIn("No subscription", said)
        # And no button, because none of them could do anything useful
        # with an answer nobody has.
        self.assertFalse(self.window.billing_buy.get_visible())
        self.assertFalse(self.window.billing_manage.get_visible())

    def test_no_price_at_all_rather_than_an_invented_one(self):
        self.draw(self.row("none"), plan=False)
        self.assertFalse(self.window.billing_price.get_visible(),
                         "a price was shown without one being known")
        self.assertTrue(self.window.billing_buy.get_visible())

    def test_signed_out_shows_no_billing_at_all(self):
        self.window.refresh_billing()
        self.assertFalse(self.window.billing_line.get_visible())
        self.assertFalse(self.window.billing_buy.get_visible())

    def test_the_rows_renew_the_token_before_asking(self):
        # Reading the store and using whatever is in it means every
        # call after the first hour is a 401, and the row sits on
        # "could not check your subscription" for ever while the
        # account is perfectly fine. This happened.
        import inspect
        from focus import overlay
        body = inspect.getsource(overlay.Overlay._ask_billing)
        self.assertIn("fresh(", body, "the billing rows no longer renew the token")
        self.assertNotIn("AccountStore().load()", body)

    def test_nothing_buyable_is_offered_when_no_processor_is_wired(self):
        said = []
        self.window.troubles.say = said.append
        self.window._on_checkout(None)
        self.assertTrue(any("no payment processor" in line for line in said),
                        "it sent somebody to a page that does not exist")
