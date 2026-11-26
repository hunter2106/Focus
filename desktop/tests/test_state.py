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


class TheDayTravelsWithTheSession(unittest.TestCase):
    """
    The tasks are part of the session, not re-read from a file.

    The same reasoning the allowlist already follows: a file the daemon read
    every tick would be a file you could edit mid session, and the phone
    cannot read it at all. Carrying it makes "decided once, at the start"
    literal rather than a convention someone could forget.
    """

    def _state(self, day=None):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.core.tasks import Day, Task

        return StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1000, boot_ms=2000)),
            allowlist=Allowlist(task="x"),
            day=day if day is not None else Day(
                tasks=(Task("prep", domains=("leetcode.com",)), Task("guide")),
                daily_minutes=360,
            ),
        )

    def test_a_round_trip_keeps_the_tasks(self):
        from focus.core.state import decode, encode

        again = decode(encode(self._state()))
        self.assertIsNotNone(again)
        self.assertEqual([t.name for t in again.day.tasks], ["prep", "guide"])
        self.assertEqual(again.day.tasks[0].domains, ("leetcode.com",))
        self.assertEqual(again.day.daily_minutes, 360)

    def test_the_allocations_survive_by_being_derived(self):
        from focus.core.state import decode, encode

        again = decode(encode(self._state()))
        self.assertEqual(again.day.allocations(), self._state().day.allocations())

    def test_an_older_session_without_a_day_still_reads(self):
        """
        No version bump, on purpose. Refusing to read yesterday's session
        would stop the daemon enforcing it, which is worse than reading it
        with no tasks.
        """
        from focus.core.state import decode, encode

        raw = encode(self._state())
        del raw["day"]
        again = decode(raw)
        self.assertIsNotNone(again)
        self.assertEqual(again.day.tasks, ())

    def test_a_malformed_day_is_no_tasks_rather_than_no_session(self):
        from focus.core.state import decode, encode

        for junk in ("nonsense", 5, [], {"tasks": "no"}):
            raw = encode(self._state())
            raw["day"] = junk
            again = decode(raw)
            self.assertIsNotNone(again, junk)
            self.assertEqual(again.day.tasks, ())

    def test_a_state_with_no_day_at_all_is_allowed(self):
        from focus.core.tasks import Day

        self.assertEqual(self._state(day=Day()).day.tasks, ())


class TheApiSendsTheDay(unittest.TestCase):
    def _payload(self):
        from focus.core.allowlist import Allowlist
        from focus.core.api import session_payload
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.core.tasks import Day, Task

        state = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1000, boot_ms=0)),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"), Task("guide"), Task("ref")), daily_minutes=360),
        )
        return session_payload(state, 1000, 0)

    def test_the_tasks_and_the_total_cross_the_wire(self):
        day = self._payload()["day"]
        self.assertEqual([t["name"] for t in day["tasks"]], ["prep", "guide", "ref"])
        self.assertEqual(day["daily_minutes"], 360)

    def test_the_allocations_do_not(self):
        """
        They are derived from the two figures above. Sending them as well
        would be the one thing this whole design exists to avoid: the same
        fact written down twice, free to disagree.
        """
        import json

        text = json.dumps(self._payload())
        self.assertNotIn("allocation", text)
        self.assertNotIn("10800000", text)

    def test_no_session_sends_no_day(self):
        from focus.core.api import session_payload

        self.assertNotIn("day", session_payload(None, 1, 1))
