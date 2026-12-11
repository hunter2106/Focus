"""
Tests for the unlocked browser window.

Two things are being pinned here, and only one of them is arithmetic.

The first is the decoder, which has the same job as every other decoder in
this project: anything it does not understand in full is nothing at all. The
consequence here is the safe one, a window that stays blocked, and a test for
each way of being wrong is how it stays that way.

The second is the asymmetry between unlocking and locking. Unlocking needs
root and locking does not, deliberately, and that is a property somebody
tidying the two commands into one shape would quietly remove.
"""

import json
import pathlib
import tempfile
import unittest

from focus.cli import main
from focus.core.unlock import (
    REQUEST_GOOD_FOR_MS,
    Grant,
    Request,
    clean_nonce,
    decode,
    describe,
    encode,
)
from focus.store import UnlockStore

from .isolation import isolate_home

NONCE = "0123456789abcdef0123"


class WhatCountsAsAWindowKey(unittest.TestCase):
    def test_hex_of_a_reasonable_length(self):
        self.assertEqual(clean_nonce(NONCE), NONCE)

    def test_case_does_not_matter(self):
        self.assertEqual(clean_nonce(NONCE.upper()), NONCE)
        self.assertEqual(clean_nonce(f"  {NONCE}  "), NONCE)

    def test_everything_else_is_not_one(self):
        # This string is written into a root owned file and read back, and it
        # arrives over an unauthenticated loopback POST, so the question is
        # not "is it tidy" but "could it mean something somewhere else".
        for value in (
            "", "   ", None, 12, "nope", "../../etc/passwd", f"{NONCE};rm -rf /",
            "g" * 20, "ab", "a" * 65, f"{NONCE[:10]}\n{NONCE[10:]}",
        ):
            with self.subTest(value=value):
                self.assertEqual(clean_nonce(value), "")

    def test_a_grant_only_matches_its_own_window(self):
        grant = Grant(nonce=NONCE)
        self.assertTrue(grant.matches(NONCE))
        self.assertTrue(grant.matches(NONCE.upper()))
        self.assertFalse(grant.matches("f" * 20))

    def test_an_empty_grant_matches_nothing_including_itself(self):
        # The case that would turn "no window is unlocked" into "every window
        # offering an empty key is unlocked".
        empty = Grant(nonce="")
        self.assertFalse(empty.real)
        self.assertFalse(empty.matches(""))
        self.assertFalse(empty.matches(None))


class ReadingItBackOffDisk(unittest.TestCase):
    def test_a_grant_survives_the_round_trip(self):
        grant = Grant(nonce=NONCE, granted_wall_ms=1_700_000_000_000)
        self.assertEqual(decode(encode(grant)), grant)

    def test_anything_not_understood_in_full_is_no_grant(self):
        for raw in (
            None, [], "", {}, {"version": 2, "nonce": NONCE},
            {"version": 1}, {"version": 1, "nonce": ""},
            {"version": 1, "nonce": "nope"},
            {"version": 1, "nonce": NONCE, "granted_wall_ms": "soon"},
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(decode(raw))

    def test_the_store_reads_a_missing_file_as_no_grant(self):
        with tempfile.TemporaryDirectory() as home:
            store = UnlockStore(pathlib.Path(home) / "unlock.json")
            self.assertIsNone(store.load())

    def test_and_a_corrupt_one_the_same_way(self):
        with tempfile.TemporaryDirectory() as home:
            path = pathlib.Path(home) / "unlock.json"
            path.write_text("{not json")
            self.assertIsNone(UnlockStore(path).load())

    def test_a_saved_grant_comes_back(self):
        with tempfile.TemporaryDirectory() as home:
            store = UnlockStore(pathlib.Path(home) / "unlock.json")
            store.save(Grant(nonce=NONCE, granted_wall_ms=5))
            self.assertEqual(store.load(), Grant(nonce=NONCE, granted_wall_ms=5))
            store.clear()
            self.assertIsNone(store.load())

    def test_it_is_world_readable_because_everything_has_to_see_it(self):
        # The extension applies it, the window says it is there, focusctl
        # prints it. None of them are root.
        with tempfile.TemporaryDirectory() as home:
            path = pathlib.Path(home) / "unlock.json"
            UnlockStore(path).save(Grant(nonce=NONCE))
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_what_is_written_is_json_a_browser_could_read(self):
        with tempfile.TemporaryDirectory() as home:
            path = pathlib.Path(home) / "unlock.json"
            UnlockStore(path).save(Grant(nonce=NONCE, granted_wall_ms=7))
            self.assertEqual(
                json.loads(path.read_text()),
                {"version": 1, "nonce": NONCE, "granted_wall_ms": 7},
            )


class HowLongARequestStaysAnswerable(unittest.TestCase):
    def test_a_fresh_one_is_pending(self):
        self.assertTrue(Request(NONCE, asked_wall_ms=1_000).pending(1_500))

    def test_an_old_one_is_not(self):
        asked = 1_000
        self.assertFalse(
            Request(NONCE, asked_wall_ms=asked).pending(asked + REQUEST_GOOD_FOR_MS)
        )

    def test_a_request_for_nothing_is_never_pending(self):
        self.assertFalse(Request("", asked_wall_ms=1_000).pending(1_000))

    def test_a_clock_that_went_backwards_reads_as_not_pending(self):
        # One unanswered request and one more click is the cheaper mistake.
        # Pending for ever would be a button that cannot be got rid of.
        self.assertFalse(Request(NONCE, asked_wall_ms=5_000).pending(1_000))


class TheTwoCommandsAreNotSymmetrical(unittest.TestCase):
    """
    The design, as a test. Granting an exemption is paid for; taking it back
    is free. Making the pair consistent would be the bug.
    """

    def setUp(self):
        isolate_home(self)
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.path = pathlib.Path(self.home.name) / "unlock.json"

    def run_cli(self, *arguments) -> int:
        return main(["--unlock", str(self.path), *arguments])

    def test_unlocking_as_yourself_is_refused_and_writes_nothing(self):
        self.assertEqual(self.run_cli("unlock", NONCE), 1)
        self.assertFalse(self.path.exists())

    def test_a_key_that_is_not_one_is_refused_before_the_file_is_touched(self):
        self.assertEqual(self.run_cli("unlock", "nope"), 1)
        self.assertFalse(self.path.exists())

    def test_locking_needs_nothing_and_says_so_when_there_is_nothing(self):
        self.assertEqual(self.run_cli("lock"), 0)

    def test_locking_removes_a_grant_without_root(self):
        UnlockStore(self.path).save(Grant(nonce=NONCE))
        self.assertEqual(self.run_cli("lock"), 0)
        self.assertFalse(self.path.exists())


class WhatStatusSays(unittest.TestCase):
    def setUp(self):
        isolate_home(self)
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.path = pathlib.Path(self.home.name) / "unlock.json"

    def _status(self) -> str:
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--unlock", str(self.path), "status"])
        return out.getvalue()

    def test_it_says_so_when_nothing_is_unlocked(self):
        self.assertIn("no window is unlocked", self._status())

    def test_and_names_the_window_when_one_is(self):
        # Outside the session branch, because an exemption that outlives a
        # session has to be visible when none is running.
        UnlockStore(self.path).save(Grant(nonce=NONCE))
        self.assertIn(NONCE[:8], self._status())


class SayingItOutLoud(unittest.TestCase):
    def test_nothing_unlocked_reads_as_nothing(self):
        self.assertEqual(describe(None), "no window is unlocked")
        self.assertEqual(describe(Grant(nonce="")), "no window is unlocked")

    def test_a_grant_names_itself_short(self):
        # Short, because the whole key is noise on a line that exists to be
        # noticed rather than read.
        self.assertIn(NONCE[:8], describe(Grant(nonce=NONCE)))


if __name__ == "__main__":
    unittest.main()
