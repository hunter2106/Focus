"""
The account row in the window.

Signed out it is a button, because a menu of nothing is a step towards
nothing. Signed in it is the letter in a ring that every app puts in this
corner, and the click opens the address and the way out. The failure to
guard is both showing at once, which is what happens when one is shown
and the other is never hidden.

Needs a display, so it skips where there is none.
"""

import pathlib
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
    The window is gated behind signing in, when the gate is switched on.

    What it gates is worth being exact about, because the two are easy
    to confuse: it is a door in front of the **window**, not in front of
    the blocking. The daemon is root owned, runs on its own, and holds
    its cgroup whether or not anybody is signed in or any window is
    open. Nothing here is a security boundary.

    These all run with GATE forced on, whatever it is shipping as. The
    gate is off while Focus itself is being built, and a test suite
    that went quiet the moment somebody flipped a flag would be no use
    on the day it gets flipped back.
    """

    def setUp(self):
        super().setUp()
        from unittest import mock
        from focus.core import account as account_core
        patch = mock.patch.object(account_core, "GATE", True)
        patch.start()
        self.addCleanup(patch.stop)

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
class TheDoorCanBeTakenOffItsHinges(TheWindowShowsTheAccount):
    """
    With the gate off, which is how Focus ships while it is being
    built, a signed out window opens straight onto the timer.

    Worth its own tests rather than trusting the flag by eye: the
    failure mode is a window nobody can open, found by launching it.
    """

    def setUp(self):
        super().setUp()
        from unittest import mock
        from focus.core import account as account_core
        patch = mock.patch.object(account_core, "GATE", False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_signed_out_the_window_opens_anyway(self):
        self.window.refresh_account()
        self.assertEqual("card", self.window.doors.get_visible_child_name())

    def test_signed_in_is_no_different(self):
        self.signed_in()
        self.assertEqual("card", self.window.doors.get_visible_child_name())

    def test_the_first_showing_opens_onto_the_timer(self):
        # The path the window actually takes on launch, not a call by
        # hand: show_all settles the stack, and this is where a gate
        # bug hides.
        from focus.store import SessionStore
        from focus.core.display import overlay_state

        fresh = self.overlay_module.Overlay(SessionStore(self.box / "open.json"))
        self.addCleanup(fresh.destroy)
        fresh.troubles = self.window.troubles
        quiet_senders(fresh)
        fresh.apply(overlay_state(None, 0, 1))
        self.assertEqual("card", fresh.doors.get_visible_child_name(),
                         "the window is shut with the gate switched off")

    def test_signing_in_is_still_offered(self):
        # Off is not gone. Somebody who wants the relay still needs an
        # account, and the row is how they get one.
        self.window.refresh_account()
        self.assertTrue(self.window.account_button.get_visible(),
                        "there is no way to sign in at all any more")


class TheGateIsOneFlag(unittest.TestCase):
    """
    It ships off, and turning it on is one line.

    The gate took a while to get right, so it is switched off rather
    than deleted. A test that says which, and that both halves are
    still wired, is what stops "for now" becoming "gone".
    """

    def test_it_is_off_in_both_apps(self):
        from focus.core.account import GATE
        self.assertFalse(GATE, "the desktop gate is on")
        kt = (pathlib.Path(__file__).resolve().parents[2]
              / "android/app/src/main/java/dev/rakshit/focuslock/core/Account.kt")
        self.assertIn("const val GATE = false", kt.read_text(),
                      "the phone gate is on while the desktop one is off")

    def test_the_door_is_still_there_to_switch_on(self):
        import inspect
        from focus import overlay
        source = inspect.getsource(overlay.Overlay)
        self.assertIn('self.doors.add_named(self.gate, "gate")',
                      source, "the gate was deleted rather than switched off")
        body = inspect.getsource(overlay.Overlay.refresh_account)
        self.assertIn("GATE", body, "the window no longer reads the flag")

    def test_both_apps_read_the_flag_in_one_place(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        kt = (root / "android/app/src/main/java/dev/rakshit/focuslock/ui/MainActivity.kt")
        self.assertIn("if (GATE && state.account == null)", kt.read_text(),
                      "the phone does not consult the flag")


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

    def row(self, status, entitled=True, ends=1_900_000_000_000, grace=None,
            cancelling=False):
        from focus.core.billing import Billing
        return Billing(status=status, current_period_end=ends,
                       grace_until=grace, entitled=entitled,
                       cancel_at_period_end=cancelling)

    def draw(self, billing, plan=True):
        from focus.core.billing import Plan
        self.window._billing = billing
        self.window._plans = [
            Plan("relay-monthly", 9900, "INR", "month"),
            Plan("relay-yearly", 99900, "INR", "year"),
        ] if plan else []
        self.window._chosen = "relay-monthly" if plan else ""
        self.window._draw_billing()

    def labels(self):
        """What each plan toggle says, in order."""
        return [child.get_label() for child in self.window.billing_plans.get_children()]

    def test_an_account_with_no_subscription_is_offered_every_term(self):
        self.draw(self.row("none"))
        self.assertIn("No subscription", self.window.billing_line.get_label())
        said = self.labels()
        self.assertEqual(2, len(said), "a term on sale was not offered")
        self.assertIn("₹99 a month", said[0])
        self.assertIn("₹999 a year", said[1])
        self.assertTrue(self.window.billing_buy.get_visible())
        self.assertFalse(self.window.billing_manage.get_visible())

    def test_the_saving_on_the_longer_term_is_worked_out(self):
        # ₹999 against twelve months at ₹99 is ₹1188, so 16%. Written
        # beside the price instead, it would stop being true the first
        # time either figure changed and nothing would complain.
        self.draw(self.row("none"))
        self.assertIn("save 16%", self.labels()[1])
        self.assertNotIn("save", self.labels()[0],
                         "the monthly term claims a saving over itself")

    def test_only_one_term_can_be_chosen_at_a_time(self):
        self.draw(self.row("none"))
        buttons = self.window.billing_plans.get_children()
        buttons[1].set_active(True)
        self.assertEqual("relay-yearly", self.window._chosen)
        self.assertFalse(buttons[0].get_active(),
                         "two terms are chosen at once, and only one can be bought")

    def test_a_term_that_stops_being_sold_leaves_no_button_behind(self):
        from focus.core.billing import Plan
        self.draw(self.row("none"))
        self.assertEqual(2, len(self.labels()))
        self.window._plans = [Plan("relay-monthly", 9900, "INR", "month")]
        self.window._draw_billing()
        self.assertEqual(1, len(self.labels()),
                         "a plan no longer on sale is still offered")

    def test_a_paid_account_is_not_offered_a_second_one(self):
        self.draw(self.row("active"))
        self.assertFalse(self.window.billing_buy.get_visible(),
                         "it offered to sell something already owned")
        self.assertTrue(self.window.billing_manage.get_visible())
        self.assertFalse(self.window.billing_plans.get_visible())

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
        self.assertFalse(self.window.billing_plans.get_visible(),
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

    def test_nothing_is_bought_before_a_term_is_chosen(self):
        said = []
        self.window.troubles.say = said.append
        self.window._chosen = ""
        self.window._on_checkout(None)
        self.assertTrue(any("Choose a plan" in line for line in said),
                        "it started a checkout without knowing what for")

    def test_there_is_nothing_to_cancel_when_nothing_is_running(self):
        said = []
        self.window.troubles.say = said.append
        self.window._billing = None
        self.window._on_portal(None)
        self.assertTrue(any("nothing to cancel" in line for line in said),
                        "it asked the processor to cancel a subscription nobody has")

    def test_cancelling_asks_before_it_does_anything(self):
        """
        It is the one thing on this screen the processor will not undo:
        "Once cancelled, you cannot renew or reactivate it."
        """
        import inspect
        from focus import overlay
        body = inspect.getsource(overlay.Overlay._on_portal)
        self.assertIn("MessageDialog", body, "it cancels without asking")
        self.assertIn("already paid for", body,
                      "the question does not say what is kept")
        self.assertIn("cannot be restarted", body,
                      "the question does not say it is one way")
        # The safe answer is the default, so a stray return key does not
        # end somebody's subscription.
        self.assertIn("set_default_response(Gtk.ResponseType.CANCEL)", body,
                      "the default answer cancels the subscription")

    def test_the_window_never_names_the_subscription_it_cancels(self):
        # A caller who could name a subscription could cancel somebody
        # else's. The relay finds it from the token.
        import inspect
        from focus import overlay, account
        for body in (inspect.getsource(overlay.Overlay._ask_stop),
                     inspect.getsource(account.stop_subscription)):
            for leak in ("provider_subscription", "subscription_id", "sub_"):
                with self.subTest(field=leak):
                    self.assertNotIn(leak, body)

    def test_a_subscription_already_stopping_is_not_cancelled_twice(self):
        # Shown as active by the processor with a flag raised, so a
        # status check alone would offer to cancel it again.
        self.draw(self.row("active", entitled=True, ends=1_900_000_000_000,
                           cancelling=True))
        self.assertFalse(self.window.billing_manage.get_visible(),
                         "it offered to cancel something already cancelled")
        said = self.window.billing_line.get_label()
        self.assertIn("keeps working until", said)
        self.assertNotIn("Renews on", said,
                         "it says somebody renews on the day they stop")

    def test_the_window_never_builds_a_payment_link_itself(self):
        """
        A window that assembles its own checkout address can send
        somebody to a page for the wrong plan, or for the wrong account.
        It asks the relay, which knows both.
        """
        import inspect
        from focus import overlay
        body = inspect.getsource(overlay.Overlay._ask_checkout)
        self.assertIn("start_checkout(", body)
        self.assertNotIn("owner", body, "the window is naming the account itself")
        whole = inspect.getsource(overlay.Overlay)
        self.assertNotIn("CHECKOUT_URL", whole,
                         "a fixed checkout address is back, and it fits one plan at most")
