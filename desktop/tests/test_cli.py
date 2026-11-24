"""
Tests for focusctl's argument handling and its read only subcommands.

Nothing here holds or releases anything. The point is the parts that decide
what to act on, since a blocklist read from the wrong place, or silently
defaulted when a file is malformed, would be invisible until a session.
"""

import io
import json
import pathlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from focus import cli
from focus.core.holding import DEFAULT_HOLDER


class WhichAppsGetBlocked(unittest.TestCase):
    def _args(self, **kwargs):
        parser_args = {"blocked": None, "allowlist": None, "holder": DEFAULT_HOLDER}
        parser_args.update(kwargs)
        return type("Args", (), parser_args)

    def test_an_explicit_list_wins(self):
        self.assertEqual(
            cli._blocked_from(self._args(blocked="discord, slack ,vlc")),
            ("discord", "slack", "vlc"),
        )

    def test_blank_entries_are_dropped(self):
        self.assertEqual(cli._blocked_from(self._args(blocked="discord,,  ,slack")),
                         ("discord", "slack"))

    def test_the_freeze_list_comes_from_the_allowlist_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "allowlist.json"
            path.write_text(json.dumps({
                "task": "DSA",
                "sites": {"domains": ["leetcode.com"]},
                "freeze": ["discord", "telegram-desktop"],
            }))
            self.assertEqual(
                cli._blocked_from(self._args(allowlist=str(path))),
                ("discord", "telegram-desktop"),
            )

    def test_an_allowlist_with_no_freeze_list_falls_back_to_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "allowlist.json"
            path.write_text('{"task": "DSA"}')
            self.assertEqual(cli._blocked_from(self._args(allowlist=str(path))),
                             cli.DEFAULT_BLOCKED)

    def test_a_malformed_allowlist_says_so_and_does_not_block_nothing(self):
        # Falling back silently to an empty list would mean a focus phase that
        # blocks nothing at all, which looks exactly like the app working.
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "allowlist.json"
            path.write_text("{not json")
            errors = io.StringIO()
            with redirect_stderr(errors):
                blocked = cli._blocked_from(self._args(allowlist=str(path)))
            self.assertEqual(blocked, cli.DEFAULT_BLOCKED)
            self.assertIn("Could not read", errors.getvalue())

    def test_a_missing_file_falls_back_to_the_default(self):
        self.assertEqual(
            cli._blocked_from(self._args(allowlist="/focus-no-such-file.json")),
            cli.DEFAULT_BLOCKED,
        )

    def test_the_default_names_apps_that_exist_on_this_machine(self):
        # Read off the machine rather than guessed, so this is a reminder that
        # changing it means checking again.
        self.assertEqual(cli.DEFAULT_BLOCKED, ("discord", "telegram-desktop", "slack", "vlc"))


class ReadOnlySubcommands(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_status_describes_a_holder_without_creating_it(self):
        # An explicit holder that cannot exist, rather than the default. This
        # asserted that /focus.slice/held was absent, which was true only
        # while no session had ever run and failed the moment one did.
        absent = "/focus.slice/no-such-holder"
        code, out, _ = self._run(["--holder", absent, "status"])
        self.assertEqual(code, 0)
        self.assertIn(absent, out)
        self.assertIn("root owned, outside your subtree", out)
        self.assertFalse(pathlib.Path("/sys/fs/cgroup" + absent).exists())

    def test_status_names_a_sandbox_as_a_sandbox(self):
        sandbox = "/user.slice/user-1000.slice/user@1000.service/app.slice/focus-held-x"
        code, out, _ = self._run(["--holder", sandbox, "status"])
        self.assertEqual(code, 0)
        self.assertIn("gives no guarantees", out)

    def test_plan_reports_the_blocklist_it_is_using(self):
        code, out, _ = self._run(["--blocked", "discord,vlc", "plan"])
        self.assertEqual(code, 0)
        self.assertIn("discord, vlc", out)

    def test_holding_without_root_refuses_and_explains(self):
        code, _, err = self._run(["hold"])
        self.assertEqual(code, 1)
        self.assertIn("needs root", err)

    def test_releasing_without_root_refuses(self):
        code, _, err = self._run(["release"])
        self.assertEqual(code, 1)
        self.assertIn("needs root", err)

    def test_a_subcommand_is_required(self):
        with self.assertRaises(SystemExit):
            cli.main([])

    def test_verifying_an_absent_holder_says_to_hold_first(self):
        code, _, err = self._run(["--holder", "/focus.slice/no-such-holder", "verify-escape"])
        self.assertEqual(code, 1)
        self.assertIn("Run a hold first", err)


if __name__ == "__main__":
    unittest.main()


class StartingASessionWhenOneIsRunning(unittest.TestCase):
    """
    Starting is refused while a session is running, and that is a stop
    barrier rather than a convenience.

    Replacing a running session would end it early without sudo: start a new
    plan whose first phase is a break and the blocked apps come back. So the
    refusal is the thing being tested, not the error message.

    A negative control found this had no test at all: the whole check could be
    deleted and the suite stayed green.
    """

    def setUp(self):
        import tempfile

        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms, now_wall_ms
        from focus.store import SessionStore

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(pathlib.Path(self.directory.name) / "session.json")
        self.store = SessionStore(self.path)
        self.now_wall, self.now_boot = now_wall_ms(), now_boot_ms()
        self._State = StoredState
        self._Session = Session
        self._Start = SessionStart
        self._Settings = FocusSettings
        self._Allowlist = Allowlist

    def _store_session(self, age_ms: int):
        self.store.save(self._State(
            session=self._Session(
                self._Settings(),
                self._Start(wall_ms=self.now_wall - age_ms, boot_ms=self.now_boot - age_ms),
            ),
            allowlist=self._Allowlist(task="running", freeze=("discord",)),
        ))

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_starting_is_refused_while_a_session_runs(self):
        self._store_session(age_ms=60_000)
        code, _, err = self._run(["--session", self.path, "start"])
        self.assertEqual(code, 1)
        self.assertIn("already running", err)
        self.assertIn("needs sudo", err)

    def test_the_refusal_names_the_phase_and_the_time_left(self):
        # Formatted as a countdown rather than whole minutes. Flooring to
        # minutes made this test brittle and the message wrong: a session a
        # second into a 25 minute phase reported 23 minutes left.
        import re

        self._store_session(age_ms=60_000)
        _, _, err = self._run(["--session", self.path, "start"])
        self.assertIn("focus", err)
        self.assertRegex(err, r"\b24:00 left\b")

    def test_the_running_session_is_left_exactly_as_it_was(self):
        self._store_session(age_ms=60_000)
        before = self.store.load()
        self._run(["--session", self.path, "start", "--focus", "5"])
        self.assertEqual(self.store.load(), before)

    def test_a_finished_session_does_not_block_a_new_one(self):
        # It reaches the root check instead, which is the next barrier rather
        # than this one. A finished session the daemon has not cleared yet
        # must not lock you out of starting another.
        total = self._Settings().build_plan().total_ms
        self._store_session(age_ms=total + 1000)
        code, _, err = self._run(["--session", self.path, "start"])
        self.assertEqual(code, 1)
        self.assertIn("needs root", err)
        self.assertNotIn("already running", err)

    def test_with_no_session_it_reaches_the_root_check(self):
        code, _, err = self._run(["--session", self.path, "start"])
        self.assertEqual(code, 1)
        self.assertIn("needs root", err)

    def test_stopping_without_root_is_refused_even_with_a_session_running(self):
        self._store_session(age_ms=60_000)
        code, _, err = self._run(["--session", self.path, "stop"])
        self.assertEqual(code, 1)
        self.assertIn("needs root", err)
        self.assertIsNotNone(self.store.load())

    def test_status_shows_the_running_session_without_root(self):
        self._store_session(age_ms=60_000)
        code, out, _ = self._run(["--session", self.path, "status"])
        self.assertEqual(code, 0)
        self.assertIn("running", out)
        self.assertIn("focus 1 of 7", out)
        self.assertIn("discord", out)


class ShowingWhatThePhoneNeeds(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        import tempfile

        from focus.store import TokenStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.token_path = str(pathlib.Path(directory.name) / "token")
        self.store = TokenStore(self.token_path)

    def test_without_a_token_it_says_how_to_get_one(self):
        code, _, err = self._run(["--token", self.token_path, "pair"])
        self.assertEqual(code, 1)
        self.assertIn("no token", err)
        self.assertIn("systemctl enable --now focus-daemon", err)

    def test_it_shows_the_service_the_port_and_the_token(self):
        token = self.store.ensure()
        code, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertEqual(code, 0)
        self.assertIn("_focus._tcp", out)
        self.assertIn("46337", out)
        self.assertIn(token, out)

    def test_it_gives_a_command_that_can_be_pasted_to_check_it(self):
        token = self.store.ensure()
        _, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertIn("curl", out)
        self.assertIn("X-Focus-Token: " + token, out)
        self.assertIn("/session", out)

    def test_it_reports_an_address_another_device_could_reach(self):
        self.store.ensure()
        _, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertIn("address", out)

    def test_the_addresses_are_the_ones_routing_would_choose(self):
        addresses = cli.lan_addresses()
        self.assertTrue(addresses)
        for address in addresses:
            with self.subTest(address=address):
                self.assertNotIn(address, ("0.0.0.0", "::"))
