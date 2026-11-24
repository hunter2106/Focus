"""
Tests for storing and reading back a session.

decode() is the interesting half. It is handed a file that root wrote but that
anything could have corrupted, and it has exactly two acceptable answers: the
whole session, or None. A partially understood session would hold the wrong
apps, or hold them at the wrong time, and look like the daemon working.
"""

import json
import tempfile
import unittest
from pathlib import Path

from focus.core.allowlist import Allowlist
from focus.core.plan import FocusSettings, Session, SessionStart
from focus.core.state import VERSION, StoredState, decode, encode
from focus.store import SessionStore

STATE = StoredState(
    session=Session(
        settings=FocusSettings(focus_minutes=50, sets=2),
        start=SessionStart(wall_ms=1_700_000_000_000, boot_ms=812_345),
    ),
    allowlist=Allowlist(
        task="DSA: segment trees",
        domains=("leetcode.com", "cp-algorithms.com"),
        urls=("https://www.youtube.com/watch?v=ZBHKZF5w4YU",),
        freeze=("discord", "vlc"),
    ),
)


class RoundTrip(unittest.TestCase):
    def test_a_session_survives_being_written_and_read(self):
        self.assertEqual(decode(encode(STATE)), STATE)

    def test_it_survives_going_through_json(self):
        self.assertEqual(decode(json.loads(json.dumps(encode(STATE)))), STATE)

    def test_the_allowlist_is_stored_with_the_session(self):
        # Not read from a file each tick, which is what makes it immutable for
        # the life of the session.
        self.assertIn("allowlist", encode(STATE))
        self.assertEqual(decode(encode(STATE)).allowlist, STATE.allowlist)

    def test_the_stored_form_is_stable_and_readable(self):
        encoded = encode(STATE)
        self.assertEqual(encoded["version"], VERSION)
        self.assertEqual(encoded["start"], {"wall_ms": 1_700_000_000_000, "boot_ms": 812_345})
        self.assertEqual(encoded["settings"]["focus_minutes"], 50)


class RefusingWhatItCannotRead(unittest.TestCase):
    def test_nothing_at_all(self):
        for raw in (None, "", [], 0, "a string", ["a", "list"]):
            with self.subTest(raw=raw):
                self.assertIsNone(decode(raw))

    def test_a_version_it_does_not_know(self):
        for version in (0, 2, "1", None):
            encoded = encode(STATE) | {"version": version}
            with self.subTest(version=version):
                self.assertIsNone(decode(encoded))

    def test_a_missing_or_broken_start_time(self):
        for start in (None, {}, {"wall_ms": 1}, {"wall_ms": "x", "boot_ms": 2}, "now", []):
            encoded = encode(STATE) | {"start": start}
            with self.subTest(start=start):
                self.assertIsNone(decode(encoded))

    def test_missing_settings_or_allowlist(self):
        for key in ("settings", "allowlist"):
            for value in (None, "x", [], 5):
                encoded = encode(STATE) | {key: value}
                with self.subTest(key=key, value=value):
                    self.assertIsNone(decode(encoded))

    def test_settings_out_of_range_are_clamped_rather_than_rejected(self):
        # A stored value that drifted out of range should not throw away a
        # running session, because the plan builder clamps anyway and the
        # alternative is a session that silently stops being enforced.
        encoded = encode(STATE)
        encoded["settings"]["focus_minutes"] = 9_999
        state = decode(encoded)
        self.assertIsNotNone(state)
        self.assertEqual(state.session.settings.focus_minutes, 180)

    def test_an_empty_allowlist_is_a_valid_session(self):
        encoded = encode(STATE)
        encoded["allowlist"] = {}
        state = decode(encoded)
        self.assertIsNotNone(state)
        self.assertEqual(state.allowlist, Allowlist())


class TheStoreOnDisk(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = SessionStore(Path(self.directory.name) / "focus" / "session.json")

    def test_nothing_stored_reads_as_no_session(self):
        self.assertIsNone(self.store.load())
        self.assertFalse(self.store.exists())

    def test_a_saved_session_reads_back(self):
        self.store.save(STATE)
        self.assertTrue(self.store.exists())
        self.assertEqual(self.store.load(), STATE)

    def test_it_is_written_readable_but_not_writable_by_others(self):
        self.store.save(STATE)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o644)

    def test_saving_twice_replaces_rather_than_appends(self):
        self.store.save(STATE)
        other = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1, boot_ms=2)),
            allowlist=Allowlist(task="other"),
        )
        self.store.save(other)
        self.assertEqual(self.store.load(), other)

    def test_no_temporary_files_are_left_behind(self):
        self.store.save(STATE)
        self.store.save(STATE)
        leftovers = [p.name for p in self.store.path.parent.iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers, [])

    def test_clearing_removes_the_session_and_is_safe_twice(self):
        self.store.save(STATE)
        self.store.clear()
        self.store.clear()
        self.assertIsNone(self.store.load())

    def test_rubbish_on_disk_reads_as_no_session_rather_than_raising(self):
        # A daemon that exits on a bad file is a daemon that stops enforcing.
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        for text in ("", "{", "null", "[]", '{"version": 99}'):
            self.store.path.write_text(text)
            with self.subTest(text=text):
                self.assertIsNone(self.store.load())

    def test_a_directory_where_the_file_should_be_reads_as_no_session(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.mkdir()
        self.assertIsNone(self.store.load())

    def test_the_real_location_is_not_writable_without_root(self):
        # The whole reason the session lives in /etc: the user chose a session
        # that needs sudo to stop, so the file saying one is running must not
        # be one they can delete.
        import os

        if os.geteuid() == 0:
            self.skipTest("running as root, where it is writable by design")
        self.assertFalse(SessionStore().writable())


if __name__ == "__main__":
    unittest.main()


class TheApiToken(unittest.TestCase):
    """
    The shared secret the phone presents.

    Readable by anyone on the machine, deliberately, because it authorises
    reading the session and starting one and nothing else: there is no way to
    end a session over the API. A local process that reads it gains the
    ability to start a focus session on a machine it is already on.
    """

    def setUp(self):
        from focus.store import TokenStore

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = TokenStore(Path(self.directory.name) / "focus" / "token")

    def test_nothing_stored_reads_as_empty(self):
        self.assertEqual(self.store.read(), "")

    def test_the_first_call_generates_one(self):
        token = self.store.ensure()
        self.assertTrue(token)
        self.assertGreaterEqual(len(token), 32)

    def test_it_is_never_regenerated(self):
        # A new token on every start would unpair the phone each time the
        # daemon restarted.
        first = self.store.ensure()
        self.assertEqual(self.store.ensure(), first)
        self.assertEqual(self.store.read(), first)

    def test_two_tokens_are_not_the_same(self):
        from focus.store import TokenStore

        other = TokenStore(Path(self.directory.name) / "other" / "token")
        self.assertNotEqual(self.store.ensure(), other.ensure())

    def test_it_is_readable_by_anyone_and_writable_by_its_owner_only(self):
        self.store.ensure()
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o644)

    def test_surrounding_whitespace_is_not_part_of_it(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("  a-token-with-space  \n")
        self.assertEqual(self.store.read(), "a-token-with-space")

    def test_an_unreadable_token_reads_as_empty_rather_than_raising(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.mkdir()
        self.assertEqual(self.store.read(), "")

    def test_an_empty_token_authorises_nobody(self):
        # Paired with token_matches refusing an empty expected value, this is
        # what stops a daemon that failed to write a token from accepting
        # every caller.
        from focus.core.api import token_matches

        self.assertEqual(self.store.read(), "")
        self.assertFalse(token_matches("anything", self.store.read()))

    def test_no_temporary_files_are_left_behind(self):
        self.store.ensure()
        leftovers = [p.name for p in self.store.path.parent.iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers, [])

    def test_the_real_location_is_not_writable_without_root(self):
        import os

        from focus.store import TokenStore

        if os.geteuid() == 0:
            self.skipTest("running as root, where it is writable by design")
        self.assertFalse(TokenStore().writable())
