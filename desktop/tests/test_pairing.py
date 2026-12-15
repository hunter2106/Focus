"""
Tests for pairing with a short code.

Six digits is only safe because of what surrounds it, so that is what these
are about: the window is opened by somebody at the machine, it closes in two
minutes, it closes after five wrong guesses, it is single use, and it is
only answered on the local network. Take any one of those away and a
million codes is not many.

The refusals are tested as carefully as the successes, because the ways this
goes wrong are all ways it keeps working for the wrong person.
"""

import unittest

from focus.core.pairing import (
    DIGITS,
    EXHAUSTED,
    EXPIRED,
    MAX_TRIES,
    NO_WINDOW,
    NOT_LOCAL,
    WINDOW_MS,
    WRONG,
    Window,
    attempt,
    open_window,
)

NOW = 1_700_000_000_000
CODE = "481902"


def window(at=NOW):
    return open_window(CODE, at)


class ACodeOpensAWindowRatherThanADoor(unittest.TestCase):
    def test_the_right_code_hands_the_token_over(self):
        said = attempt(window(), CODE, NOW, from_local=True)
        self.assertTrue(said.allowed)
        self.assertEqual(said.why, "")

    def test_a_code_that_worked_is_not_a_code_any_more(self):
        # Single use. The window closes behind the phone that came through
        # it, so a code shoulder surfed off the screen is worth nothing by
        # the time it is typed.
        said = attempt(window(), CODE, NOW, from_local=True)
        self.assertIsNone(said.window, "the window stayed open after letting someone in")

    def test_nothing_is_handed_over_with_no_window_open(self):
        said = attempt(None, CODE, NOW, from_local=True)
        self.assertFalse(said.allowed)
        self.assertEqual(said.why, NO_WINDOW)

    def test_a_window_only_lasts_two_minutes(self):
        self.assertTrue(attempt(window(), CODE, NOW + WINDOW_MS - 1, from_local=True).allowed)
        late = attempt(window(), CODE, NOW + WINDOW_MS, from_local=True)
        self.assertFalse(late.allowed)
        self.assertEqual(late.why, EXPIRED)
        self.assertIsNone(late.window, "an expired window was left lying open")

    def test_five_wrong_guesses_close_it(self):
        open_at = window()
        for guess in range(MAX_TRIES - 1):
            with self.subTest(guess=guess):
                said = attempt(open_at, "000000", NOW, from_local=True)
                self.assertEqual(said.why, WRONG)
                self.assertIsNotNone(said.window)
                open_at = said.window
        last = attempt(open_at, "000000", NOW, from_local=True)
        self.assertEqual(last.why, EXHAUSTED)
        self.assertIsNone(last.window, "the window survived its last wrong guess")

    def test_the_right_code_still_works_after_a_mistype(self):
        # Or a person who fumbles one digit has to go back to the laptop.
        after = attempt(window(), "000000", NOW, from_local=True).window
        self.assertTrue(attempt(after, CODE, NOW, from_local=True).allowed)

    def test_only_this_network_may_ask(self):
        said = attempt(window(), CODE, NOW, from_local=False)
        self.assertFalse(said.allowed)
        self.assertEqual(said.why, NOT_LOCAL)

    def test_a_stranger_cannot_burn_the_tries_of_somebody_standing_there(self):
        # The network check comes first on purpose. If it did not, anything
        # that could reach this daemon could close the window five guesses
        # at a time while the person at the PC watched it fail.
        open_at = window()
        for _ in range(MAX_TRIES * 3):
            open_at = attempt(open_at, "000000", NOW, from_local=False).window
        self.assertIsNotNone(open_at, "a window was closed from off the network")
        self.assertEqual(open_at.tries, 0, "guesses from off the network were counted")
        self.assertTrue(attempt(open_at, CODE, NOW, from_local=True).allowed)

    def test_an_expired_window_is_expired_before_it_is_wrong(self):
        # So a late guess says the honest thing rather than naming it a
        # wrong code, which would send somebody hunting for a typo.
        said = attempt(window(), "000000", NOW + WINDOW_MS, from_local=True)
        self.assertEqual(said.why, EXPIRED)


class ACodeIsSixDigits(unittest.TestCase):
    def test_that_is_what_opening_a_window_insists_on(self):
        for bad in ("12345", "1234567", "12345a", "", "abcdef"):
            with self.subTest(code=bad):
                with self.assertRaises(ValueError):
                    open_window(bad, NOW)

    def test_six_digits_is_what_everything_else_uses_for_this(self):
        self.assertEqual(DIGITS, 6)
        self.assertEqual(len(open_window(CODE, NOW).code), DIGITS)

    def test_a_window_says_how_long_it_has_left(self):
        # Shown beside the code, because a code with no clock on it is one
        # people retype three times before reading the error.
        open_at = window()
        self.assertEqual(open_at.left_ms(NOW), WINDOW_MS)
        self.assertEqual(open_at.left_ms(NOW + 30_000), WINDOW_MS - 30_000)
        self.assertEqual(open_at.left_ms(NOW + WINDOW_MS * 2), 0)


class ThePhoneAsksForTheRightNumberOfDigits(unittest.TestCase):
    """
    The two ends of this are in different languages, and a phone that
    expected five digits would refuse every code a PC ever shows. Neither
    side can check the other at run time, so it is checked here.
    """

    def kotlin(self) -> str:
        import pathlib

        for candidate in pathlib.Path(__file__).resolve().parents:
            if (candidate / ".git").exists():
                root = candidate
                break
        else:
            raise AssertionError("no .git above this file")
        return (root / "android" / "app" / "src" / "main" / "java" / "dev"
                / "rakshit" / "focuslock" / "core" / "Sync.kt").read_text()

    def test_the_phone_counts_the_same_digits_the_pc_shows(self):
        import re

        found = re.search(r"const val CODE_DIGITS = (\d+)", self.kotlin())
        self.assertIsNotNone(found, "the phone no longer says how long a code is")
        self.assertEqual(int(found.group(1)), DIGITS)


if __name__ == "__main__":
    unittest.main()
