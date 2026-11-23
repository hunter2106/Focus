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

    def test_status_describes_the_holder_without_creating_it(self):
        code, out, _ = self._run(["status"])
        self.assertEqual(code, 0)
        self.assertIn(DEFAULT_HOLDER, out)
        self.assertIn("root owned, outside your subtree", out)
        self.assertFalse(pathlib.Path("/sys/fs/cgroup" + DEFAULT_HOLDER).exists())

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
        code, _, err = self._run(["verify-escape"])
        self.assertEqual(code, 1)
        self.assertIn("Run a hold first", err)


if __name__ == "__main__":
    unittest.main()
