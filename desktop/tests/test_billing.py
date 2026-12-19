"""
Tests for the words on the billing screen.

The interesting ones are at the bottom: three screens describe one
account, in three languages, with no shared code between them. One
account called two different things on two screens is a support
question nobody can answer, so the words are held to each other.
"""

import json
import pathlib
import re
import unittest


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above this file")


ROOT = repo_root()

from focus.core.billing import Billing, Plan, Shown, STATUSES, describe, money, per

ON_THE = lambda at: "a date"  # noqa: E731


def shown(status, entitled=True, ends=1_700_000_000_000, grace=None) -> Shown:
    return describe(
        Billing(status=status, current_period_end=ends, grace_until=grace, entitled=entitled),
        ON_THE,
    )


class TheMoney(unittest.TestCase):

    def test_minor_units_become_money_and_are_divided_in_one_place(self):
        self.assertEqual("₹99", money(9900, "INR"))
        self.assertEqual("₹99.50", money(9950, "INR"))
        self.assertEqual("$4.99", money(499, "USD"))
        self.assertEqual("₹0", money(0, "INR"))

    def test_a_price_never_loses_its_second_decimal_place(self):
        # "₹99.5" is five paise short of the truth and reads as a bug.
        self.assertEqual("₹99.05", money(9905, "INR"))

    def test_a_currency_nobody_wrote_a_symbol_for_still_reads_as_money(self):
        self.assertEqual("AUD 12", money(1200, "AUD"))

    def test_the_term_is_spelled_out(self):
        self.assertEqual("a month", per("month"))
        self.assertEqual("a year", per("year"))


class WhatTheScreenSays(unittest.TestCase):

    def test_no_row_reads_as_no_subscription_rather_than_an_error(self):
        got = describe(None, ON_THE)
        self.assertEqual("Off", got.head)
        self.assertTrue(got.can_subscribe)
        self.assertFalse(got.can_stop)

    def test_an_active_subscription_says_when_it_renews(self):
        got = shown("active")
        self.assertEqual("On", got.head)
        self.assertIn("Renews on", got.line)
        self.assertFalse(got.can_subscribe, "it offered to sell something already owned")

    def test_an_open_ended_subscription_does_not_invent_a_renewal_date(self):
        self.assertNotIn("Renews", shown("active", ends=None).line)

    def test_a_failed_payment_says_it_still_works_and_until_when(self):
        got = shown("past_due", entitled=True, grace=1_700_000_000_000)
        self.assertIn("keeps working", got.line)
        self.assertIn("until", got.line, "it does not say when it stops")

    def test_a_failed_payment_past_its_grace_says_it_has_stopped(self):
        self.assertIn("has stopped", shown("past_due", entitled=False).line)

    def test_cancelling_says_what_is_left_rather_than_that_it_is_over(self):
        got = shown("cancelled", entitled=True)
        self.assertEqual("On, ending", got.head)
        self.assertIn("keeps working until", got.line)

    def test_paused_keeps_what_was_paid_for(self):
        self.assertIn("runs until", shown("paused").line)

    def test_only_the_states_that_could_buy_are_offered_the_price(self):
        for status in ("none", "expired"):
            with self.subTest(status=status):
                self.assertTrue(shown(status).show_price)
                self.assertTrue(shown(status).can_subscribe)
        for status in ("trialing", "active", "past_due", "paused", "cancelled"):
            with self.subTest(status=status):
                self.assertFalse(shown(status).show_price,
                                 "a price was shown to somebody who cannot act on it")
                self.assertFalse(shown(status).can_subscribe,
                                 "a second subscription was offered")

    def test_every_status_has_words(self):
        for status in STATUSES:
            with self.subTest(status=status):
                got = describe(Billing(status=status), ON_THE)
                self.assertTrue(got.head.strip() and got.line.strip())

    def test_nothing_here_decides_whether_somebody_is_entitled(self):
        # entitled comes from the database, which is what the relay asks
        # too. Worked out again here, the two can disagree.
        source = (ROOT / "desktop" / "focus" / "core" / "billing.py").read_text()
        body = source[source.index("def describe("):]
        for guess in ("time.time", "datetime.now", "current_period_end >", "grace_until >"):
            with self.subTest(guess=guess):
                self.assertNotIn(guess, body, "the words are deciding entitlement")
        self.assertIn("row.entitled", body)


class ReadingWhatThedatabaseSends(unittest.TestCase):
    """
    Timestamps, which are the part that silently returned nothing.

    Postgres writes however many fractional digits a value needed, so a
    real timestamp arrives with five of them, and Python 3.10's
    fromisoformat takes only three or six. Every date the database sent
    parsed as None, which reads as an open ended subscription: the most
    generous possible way to be wrong about who has paid.
    """

    def when(self, said):
        from focus.account import _when
        return _when(said)

    def test_the_fractional_digits_postgres_actually_sends(self):
        # Five digits, which is what the live project returned.
        self.assertEqual(1_799_609_957_695, self.when("2027-01-10T19:39:17.69553+00:00"))

    def test_the_shapes_python_already_accepted_still_work(self):
        self.assertEqual(1_799_609_957_695, self.when("2027-01-10T19:39:17.695530+00:00"))
        self.assertEqual(1_799_609_957_000, self.when("2027-01-10T19:39:17+00:00"))

    def test_a_trailing_zulu_is_a_timezone(self):
        self.assertEqual(1_799_609_957_500, self.when("2027-01-10T19:39:17.5Z"))

    def test_nothing_readable_is_none_rather_than_the_epoch(self):
        # Zero here is 1970, which reads as long expired, which would
        # cut somebody off rather than merely confuse them.
        for said in (None, "", "   ", "nonsense", "2027-13-45T99:99:99Z", 12345):
            with self.subTest(said=said):
                self.assertIsNone(self.when(said))


class AllThreeScreensAgree(unittest.TestCase):
    """
    One account, three screens, three languages, no shared code.
    """

    def statuses(self) -> list:
        table = json.loads(
            (ROOT / "cloud" / "functions" / "billing" / "states.json").read_text()
        )
        return table["ours"]

    def test_the_statuses_here_are_the_ones_the_database_can_hold(self):
        self.assertEqual(sorted(self.statuses()), sorted(STATUSES))

    def test_the_desktop_and_the_page_use_the_same_headline(self):
        page = (ROOT / "docs" / "index.html").read_text()
        says = json.loads(
            '{' + page.split('"says": {')[1].split('}')[0] + '}'
        )
        for status, head in says.items():
            with self.subTest(status=status):
                got = describe(
                    Billing(status=status, current_period_end=1,
                            entitled=status == "cancelled"),
                    ON_THE,
                )
                self.assertEqual(head, got.head,
                                 f"the window and the page disagree about {status}")

    def test_the_desktop_and_the_phone_use_the_same_sentences(self):
        # Checked by the phrases that carry meaning rather than by
        # whole strings, which would make every wording change a
        # two-file chore for no benefit.
        kotlin = (ROOT / "android" / "app" / "src" / "main" / "java" / "dev" / "rakshit"
                  / "focuslock" / "core" / "Billing.kt").read_text()
        for phrase in ("No subscription. Everything on your own network still works.",
                       "The last payment did not go through",
                       "Cancelled. It keeps working until",
                       "What you have paid for runs until",
                       "That subscription has run out"):
            with self.subTest(phrase=phrase[:34]):
                self.assertIn(phrase, kotlin,
                              "the window says this and the phone does not")

    def test_the_price_is_divided_by_a_hundred_in_one_place_per_language(self):
        kotlin = (ROOT / "android" / "app" / "src" / "main" / "java" / "dev" / "rakshit"
                  / "focuslock" / "core" / "Billing.kt").read_text()
        page = (ROOT / "docs" / "index.html").read_text()
        self.assertEqual(1, len(re.findall(r"minorUnits / 100", kotlin)))
        self.assertEqual(1, len(re.findall(r"minorUnits / 100", page)))
        source = (ROOT / "desktop" / "focus" / "core" / "billing.py").read_text()
        self.assertEqual(1, len(re.findall(r"divmod\(max\(0, minor_units\), 100\)", source)))


if __name__ == "__main__":
    unittest.main()


class TheSavingIsArithmeticNotAClaim(unittest.TestCase):
    """
    A discount written beside a price stops being true the first time
    either figure changes, and nothing errors when it does. These use
    figures other than the real ones on purpose: with the real ones, a
    hardcoded answer and a derived one agree, and the test proves
    nothing.
    """

    def plan(self, minor, period):
        from focus.core.billing import Plan
        return Plan(f"relay-{period}", minor, "INR", period)

    def test_it_is_worked_out_from_both_prices(self):
        from focus.core.billing import saving
        monthly = self.plan(20000, "month")   # ₹200 a month, so ₹2400 a year
        yearly = self.plan(120000, "year")    # ₹1200, which is half
        self.assertEqual(50, saving(yearly, [monthly, yearly]))

    def test_a_different_pair_gives_a_different_answer(self):
        from focus.core.billing import saving
        monthly = self.plan(10000, "month")   # ₹1200 a year
        yearly = self.plan(90000, "year")     # ₹900, so 25% off
        self.assertEqual(25, saving(yearly, [monthly, yearly]))

    def test_the_shorter_term_never_claims_a_saving_over_itself(self):
        from focus.core.billing import saving
        monthly = self.plan(20000, "month")
        self.assertEqual(0, saving(monthly, [monthly]))

    def test_a_yearly_term_that_saves_nothing_says_nothing(self):
        from focus.core.billing import saving
        monthly = self.plan(10000, "month")
        dearer = self.plan(130000, "year")    # more than twelve months
        self.assertEqual(0, saving(dearer, [monthly, dearer]))
        same = self.plan(120000, "year")      # exactly twelve months
        self.assertEqual(0, saving(same, [monthly, same]))

    def test_no_monthly_term_to_compare_against_is_not_a_crash(self):
        from focus.core.billing import saving
        yearly = self.plan(99900, "year")
        self.assertEqual(0, saving(yearly, [yearly]))
        self.assertEqual(0, saving(yearly, []))

    def test_a_free_monthly_term_is_not_divided_by(self):
        from focus.core.billing import saving
        free = self.plan(0, "month")
        yearly = self.plan(99900, "year")
        self.assertEqual(0, saving(yearly, [free, yearly]))


class StoppingAgreesWithTheRelay(unittest.TestCase):
    """
    can_stop here and mayStop() in cloud/functions/billing/cancel.ts
    decide the same thing in two languages. A button that offers to
    cancel something the relay will refuse is a button that can only
    produce an error, and the only way anybody finds out is by pressing
    it on their own subscription.
    """

    def setUp(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[2]
        self.cancel = (root / "cloud/functions/billing/cancel.ts").read_text()

    def shown(self, status, cancelling=False, entitled=True):
        from focus.core.billing import Billing, describe
        return describe(
            Billing(status=status, current_period_end=1_900_000_000_000,
                    entitled=entitled, cancel_at_period_end=cancelling),
            lambda at: "the date",
        )

    def test_the_statuses_the_relay_refuses_offer_no_button(self):
        # ALREADY_OVER in cancel.ts, read rather than retyped.
        listed = self.cancel[self.cancel.index("ALREADY_OVER = ["):]
        listed = listed[: listed.index("]")]
        over = [word.strip().strip('"\'') for word in listed.split("[")[1].split(",")]
        over = [word for word in over if word]
        self.assertTrue(over, "ALREADY_OVER could not be read from cancel.ts")
        for status in over:
            with self.subTest(status=status):
                self.assertFalse(self.shown(status).can_stop,
                                 f"{status} is offered a cancel the relay refuses")

    def test_a_subscription_already_stopping_offers_no_button(self):
        # The relay refuses this one too, by cancel_at_period_end.
        self.assertIn("holding.cancel_at_period_end", self.cancel)
        for status in ("active", "trialing", "past_due", "paused"):
            with self.subTest(status=status):
                self.assertFalse(self.shown(status, cancelling=True).can_stop,
                                 f"{status} set to stop is offered a second cancel")

    def test_a_live_subscription_does_offer_the_button(self):
        for status in ("active", "trialing", "past_due", "paused"):
            with self.subTest(status=status):
                self.assertTrue(self.shown(status).can_stop,
                                f"{status} cannot be cancelled from the screen")

    def test_nothing_is_both_buyable_and_stoppable(self):
        from focus.core.billing import STATUSES
        for status in STATUSES:
            for cancelling in (False, True):
                with self.subTest(status=status, cancelling=cancelling):
                    got = self.shown(status, cancelling=cancelling)
                    self.assertFalse(
                        got.can_subscribe and got.can_stop,
                        "the same row is offered a subscription and a cancellation",
                    )

    def test_an_active_subscription_that_ends_never_says_it_renews(self):
        said = self.shown("active", cancelling=True).line
        self.assertNotIn("Renews", said,
                         "it says somebody renews on the very day they stop")
        self.assertIn("keeps working until", said)
