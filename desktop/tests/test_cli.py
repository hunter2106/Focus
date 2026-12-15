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

from tests.isolation import isolate_home

from focus import cli
from focus.core.activity import IDLE_THRESHOLD_MS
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

        # An empty home, so the task gate reads an empty task list and lets
        # a session start. Without this the test reads whatever is in the
        # real config: it passed for days because a task happened to be
        # chosen, then went red at midnight when that choice expired.
        isolate_home(self)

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

    def pretend(self, code):
        """
        Stand in for the daemon, which may or may not be running on the
        machine these tests are on. Without this, what `pair` printed
        depended on whether the developer happened to have one up, which
        is the kind of test that passes all week and fails in CI.
        """
        was = cli.open_pairing_window
        cli.open_pairing_window = lambda args: code
        self.addCleanup(lambda: setattr(cli, "open_pairing_window", was))

    def test_with_a_daemon_it_shows_six_digits_and_little_else(self):
        token = self.store.ensure()
        self.pretend("481902")
        code, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertEqual(code, 0)
        self.assertIn("481902", out)
        self.assertIn("2 minutes", out)
        self.assertNotIn(token, out, "the token was printed beside the code")

    def test_without_a_daemon_it_falls_back_and_says_why(self):
        # A PC whose daemon is not up has no window to open, so there is no
        # code to give. Printing nothing would be worse than printing the
        # long way round, as long as it says what happened.
        token = self.store.ensure()
        self.pretend(None)
        code, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertEqual(code, 0)
        self.assertIn("_focus._tcp", out)
        self.assertIn("46337", out)
        self.assertIn(token, out)
        self.assertIn("not answering", out)

    def test_the_long_way_round_still_gives_a_command_to_check_it(self):
        token = self.store.ensure()
        self.pretend(None)
        _, out, _ = self._run(["--token", self.token_path, "pair"])
        self.assertIn("curl", out)
        self.assertIn("X-Focus-Token: " + token, out)
        self.assertIn("/session", out)

    def test_it_reports_an_address_another_device_could_reach(self):
        self.store.ensure()
        for code in ("481902", None):
            with self.subTest(daemon=code is not None):
                self.pretend(code)
                _, out, _ = self._run(["--token", self.token_path, "pair"])
                self.assertIn("address", out)

    def test_the_addresses_are_the_ones_routing_would_choose(self):
        addresses = cli.lan_addresses()
        self.assertTrue(addresses)
        for address in addresses:
            with self.subTest(address=address):
                self.assertNotIn(address, ("0.0.0.0", "::"))


class ShowingTheDaysTasks(unittest.TestCase):
    """
    focusctl tasks, which is a view of the file the user keeps by hand.

    The case that matters is the old shape, because that is what is on this
    machine right now: one task, no tasks list. A release that stopped
    understanding it would report no tasks and unblock nothing, while looking
    like it had simply not been set up yet.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.config = self.root / "allowlist.json"

    def _write(self, raw):
        self.config.write_text(json.dumps(raw))

    def _run(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--allowlist", str(self.config), "tasks"])
        return code, out.getvalue(), err.getvalue()

    def test_the_example_split(self):
        self._write({
            "daily_minutes": 360,
            "tasks": [{"name": "first"}, {"name": "second"}, {"name": "third"}],
        })
        code, out, _ = self._run()
        self.assertEqual(code, 0)
        self.assertIn("3 : 2 : 1", out)
        self.assertIn("3 h", out)
        self.assertIn("2 h", out)
        self.assertIn("1 h", out)

    def test_the_tasks_are_listed_in_priority_order(self):
        self._write({
            "daily_minutes": 360,
            "tasks": [{"name": "alpha"}, {"name": "beta"}],
        })
        _, out, _ = self._run()
        self.assertLess(out.index("alpha"), out.index("beta"))

    def test_the_old_single_task_file_still_reads(self):
        self._write({
            "task": "DSA",
            "sites": {"domains": ["leetcode.com"]},
            "freeze": ["discord"],
        })
        code, out, _ = self._run()
        self.assertEqual(code, 0)
        self.assertIn("DSA", out)
        self.assertIn("leetcode.com", out)
        self.assertIn("1 task", out)

    def test_one_task_is_not_given_a_split_line(self):
        self._write({"task": "DSA", "sites": {"domains": ["x.com"]}})
        _, out, _ = self._run()
        self.assertNotIn("split", out)

    def test_the_freeze_list_is_not_listed_as_a_task(self):
        self._write({"freeze": ["discord", "slack"]})
        _, out, _ = self._run()
        self.assertIn("no tasks", out)
        self.assertNotIn("discord", out)

    def test_a_missing_file_says_so_without_failing(self):
        code, out, _ = self._run()
        self.assertEqual(code, 0)
        self.assertIn("no tasks", out)

    def test_junk_in_the_file_does_not_crash(self):
        self.config.write_text("{not json")
        code, _, err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("Could not read", err)

    def test_a_task_without_sites_is_called_out(self):
        self._write({"daily_minutes": 360, "tasks": [{"name": "nameonly"}]})
        _, out, _ = self._run()
        self.assertIn("nothing will be unblocked", out)

    def test_it_says_how_to_change_the_hours(self):
        """
        The line this replaced said per task hours were "not recorded yet",
        which stopped being true when the tracker learned to attribute time
        and nothing noticed. A command that states a stale fact about itself
        is worse than one that states nothing, so what is printed now is the
        four commands that change the day.
        """
        self._write({"daily_minutes": 360, "tasks": [{"name": "a"}]})
        _, out, _ = self._run()
        for command in ("focusctl total", "focusctl add", "focusctl allot", "focusctl drop"):
            self.assertIn(command, out)

    def test_it_says_whether_a_figure_was_asked_for_or_worked_out(self):
        # Two tasks can show the same number for different reasons, and which
        # one it is decides whether changing the total will move it.
        self._write({
            "daily_minutes": 360,
            "tasks": [{"name": "asked", "minutes": 120}, {"name": "shared"}],
        })
        _, out, _ = self._run()
        self.assertIn("asked for by hand", out)
        self.assertIn("as a share of the day", out)


class PickingWhichTaskYouAreOn(unittest.TestCase):
    """focusctl on, which is how the Claude desktop app gets attributed."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = pathlib.Path(self.directory.name)
        self.config = root / "allowlist.json"
        self.choice = root / "current.json"
        self.config.write_text(json.dumps({
            "daily_minutes": 360,
            "tasks": [{"name": "first"}, {"name": "second"}, {"name": "third"}],
        }))

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--allowlist", str(self.config), "--choice", str(self.choice), "on"]
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv + list(extra))
        return code, out.getvalue(), err.getvalue()

    def test_showing_when_nothing_is_picked(self):
        code, out, _ = self._run()
        self.assertEqual(code, 0)
        self.assertIn("Nothing selected", out)
        self.assertIn("focusctl on 1", out)

    def test_picking_by_number(self):
        code, out, _ = self._run("2")
        self.assertEqual(code, 0)
        self.assertIn("on second", out)
        self.assertIn("2 h", out, "it should say how long that task is meant to get")

    def test_picking_by_name(self):
        code, out, _ = self._run("third")
        self.assertEqual(code, 0)
        self.assertIn("on third", out)

    def test_the_pick_is_remembered_and_marked(self):
        self._run("2")
        _, out, _ = self._run()
        self.assertIn("-> 2. second", out)
        self.assertNotIn("-> 1.", out)

    def test_choosing_none_is_a_choice_rather_than_a_clear(self):
        """
        The difference the start gate rests on.

        Deleting the file would put this back to "nothing chosen", which
        refuses to start a session. Choosing none is a decision and has to
        survive being made, so it reads back as none rather than as nothing.
        """
        self._run("2")
        code, out, _ = self._run("none")
        self.assertEqual(code, 0)
        self.assertIn("none", out)
        _, shown, _ = self._run()
        self.assertIn("claimed by no task", shown)
        self.assertNotIn("Nothing selected", shown)

    def test_clearing_it_goes_back_to_nothing_chosen(self):
        self._run("2")
        code, out, _ = self._run("clear")
        self.assertEqual(code, 0)
        self.assertIn("cleared", out)
        _, shown, _ = self._run()
        self.assertIn("Nothing selected", shown)
        # And it says both ways out, so none stays discoverable.
        self.assertIn("focusctl on none", shown)

    def test_a_bad_number_fails_and_lists_the_real_ones(self):
        code, _, err = self._run("9")
        self.assertEqual(code, 1)
        self.assertIn("No task", err)
        self.assertIn("1. first", err)

    def test_a_bad_name_fails_the_same_way(self):
        code, _, err = self._run("nonsense")
        self.assertEqual(code, 1)
        self.assertIn("No task", err)

    def test_zero_is_refused_rather_than_meaning_the_first(self):
        """A zero can only be a mistake, and accepting it would silently
        credit a task the person did not name."""
        code, _, err = self._run("0")
        self.assertEqual(code, 1)
        self.assertIn("No task", err)

    def test_with_no_tasks_there_is_nothing_to_be_on(self):
        self.config.write_text(json.dumps({"freeze": ["discord"]}))
        code, out, _ = self._run("1")
        self.assertEqual(code, 0)
        self.assertIn("Nothing to be on", out)


class WhatASessionWillAllow(unittest.TestCase):
    """
    The allowlist a session is started with, built from every task.

    This is the one that would make the app unusable if it were wrong. An
    allowlist built from only the top priority task would block the second and
    third tasks outright, so the day could never be worked as planned, and the
    bars would sit at zero while the blocker looked like it was doing its job.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = pathlib.Path(self.directory.name) / "allowlist.json"
        self.config.write_text(json.dumps({
            "daily_minutes": 360,
            "tasks": [
                {"name": "first", "sites": {"urls": ["https://claude.ai/chat/one"]}},
                {"name": "second", "sites": {"urls": ["https://claude.ai/chat/two"]}},
                {"name": "third", "sites": {"domains": ["leetcode.com"]}},
            ],
            "freeze": ["discord"],
        }))

    def _allowlist(self):
        import argparse
        from contextlib import redirect_stderr

        args = argparse.Namespace(allowlist=str(self.config))
        with redirect_stderr(io.StringIO()):
            return cli._read_allowlist(args)

    def test_every_task_is_reachable_not_just_the_first(self):
        from focus.core.allowlist import is_allowed

        allowlist = self._allowlist()
        self.assertTrue(is_allowed(allowlist, "https://claude.ai/chat/one"))
        self.assertTrue(is_allowed(allowlist, "https://claude.ai/chat/two"))
        self.assertTrue(is_allowed(allowlist, "https://leetcode.com/problems/x"))

    def test_everything_else_is_still_blocked(self):
        from focus.core.allowlist import is_allowed

        allowlist = self._allowlist()
        for url in ("https://youtube.com/watch?v=x", "https://reddit.com/",
                    "https://claude.ai/chat/not-a-task"):
            self.assertFalse(is_allowed(allowlist, url), url)

    def test_the_freeze_list_survives_the_rebuild(self):
        self.assertEqual(self._allowlist().freeze, ("discord",))

    def test_a_file_without_a_freeze_list_gets_the_default(self):
        self.config.write_text(json.dumps({"tasks": [{"name": "a"}]}))
        self.assertEqual(self._allowlist().freeze, cli.DEFAULT_BLOCKED)

    def test_the_label_names_the_tasks(self):
        self.assertEqual(self._allowlist().task, "first, second, third")

    def test_an_empty_file_allows_nothing_and_says_so(self):
        from contextlib import redirect_stderr
        import argparse

        self.config.write_text("{}")
        err = io.StringIO()
        with redirect_stderr(err):
            allowlist = cli._read_allowlist(argparse.Namespace(allowlist=str(self.config)))
        self.assertEqual(allowlist.domains, ())
        self.assertEqual(allowlist.urls, ())
        self.assertIn("No tasks", err.getvalue())


class ShowingHowMuchYouActuallyWorked(unittest.TestCase):
    """
    focusctl studied, which is a view of the file the floating timer keeps.

    It must never write, and it must distinguish "you worked none of it" from
    "nothing was counting", because the second one is a problem with the setup
    and the first one is a problem with the afternoon.
    """

    def setUp(self):
        import os

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.session_path = str(self.root / "session.json")
        self.activity_path = str(self.root / "activity.json")
        self._environment = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._environment)))

    def _run(self, extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--session", self.session_path, "--activity", self.activity_path] + extra
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _start_a_session(self, started_ms, focus_minutes=25):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.store import SessionStore

        SessionStore(self.session_path).save(StoredState(
            session=Session(
                FocusSettings(focus_minutes=focus_minutes),
                SessionStart(wall_ms=started_ms, boot_ms=started_ms),
            ),
            allowlist=Allowlist(task="algebra", freeze=("discord",)),
        ))

    def _record(self, start_wall_ms, worked_ms, watched_ms, task="algebra"):
        from focus.core.activity import Record
        from focus.tracking import ActivityStore

        ActivityStore(self.activity_path).save([
            Record(start_wall_ms=start_wall_ms, task=task,
                   worked_ms=worked_ms, watched_ms=watched_ms),
        ])

    def test_it_says_what_counts_as_working(self):
        # Against the threshold itself rather than a number typed twice. The
        # line exists to tell you where the cut off is, so the one way it can
        # be wrong is by naming a figure the code does not use.
        code, out, _ = self._run(["studied"])
        self.assertEqual(code, 0)
        self.assertIn(f"{IDLE_THRESHOLD_MS // 1000} seconds", out)

    def test_with_nothing_recorded_it_names_the_file_it_looked_in(self):
        code, out, _ = self._run(["studied"])
        self.assertEqual(code, 0)
        self.assertIn("none running", out)
        self.assertIn(self.activity_path, out)

    def test_it_reports_a_tracked_session(self):
        from focus.daemon import now_wall_ms

        started = now_wall_ms() - 600_000  # ten minutes in
        self._start_a_session(started)
        self._record(started, worked_ms=540_000, watched_ms=600_000)
        code, out, _ = self._run(["studied"])
        self.assertEqual(code, 0)
        self.assertIn("algebra", out)
        self.assertIn("9 min", out)
        self.assertIn("90%", out)

    def test_an_untracked_session_is_distinguished_from_an_idle_one(self):
        from focus.daemon import now_wall_ms

        self._start_a_session(now_wall_ms() - 600_000)
        code, out, _ = self._run(["studied"])
        self.assertEqual(code, 0)
        self.assertIn("nothing has tracked it", out)
        self.assertIn("floating timer", out)

    def test_a_long_unwatched_stretch_is_named(self):
        from focus.daemon import now_wall_ms

        started = now_wall_ms() - 600_000
        self._start_a_session(started)
        self._record(started, worked_ms=120_000, watched_ms=180_000)
        _, out, _ = self._run(["studied"])
        self.assertIn("not watched", out)

    def test_it_lists_what_was_done_before(self):
        from focus.daemon import now_wall_ms

        self._record(now_wall_ms() - 86_400_000, worked_ms=1_800_000, watched_ms=1_800_000,
                     task="revision")
        _, out, _ = self._run(["studied"])
        self.assertIn("recent", out)
        self.assertIn("revision", out)
        self.assertIn("30 min", out)

    def test_it_writes_nothing(self):
        from focus.daemon import now_wall_ms

        started = now_wall_ms() - 600_000
        self._start_a_session(started)
        self._record(started, worked_ms=540_000, watched_ms=600_000)
        before = pathlib.Path(self.activity_path).read_bytes()
        for _ in range(3):
            self._run(["studied"])
        self.assertEqual(pathlib.Path(self.activity_path).read_bytes(), before)


class FindingTheUsersOwnFiles(unittest.TestCase):
    """
    Under sudo, pathlib.Path.home() is /root. Looking there would report an
    empty allowlist and zero hours worked, both of which read as a mistake
    the user made rather than one the command made.
    """

    def test_sudo_looks_in_the_invoking_users_home(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"SUDO_USER": "root"}):
            self.assertEqual(cli.invoking_home(), pathlib.Path("/root"))

    def test_an_unknown_sudo_user_falls_back_rather_than_raising(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"SUDO_USER": "nobody-called-this"}):
            self.assertEqual(cli.invoking_home(), pathlib.Path.home())

    def test_both_of_the_users_files_are_found_the_same_way(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"SUDO_USER": "root"}):
            self.assertEqual(cli.user_allowlist_path(),
                             pathlib.Path("/root/.config/focus/allowlist.json"))
            self.assertEqual(cli.user_activity_path(),
                             pathlib.Path("/root/.local/state/focus/activity.json"))

    def test_without_sudo_the_xdg_setting_is_honoured(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/tmp/elsewhere"}, clear=True):
            self.assertEqual(cli.user_activity_path(),
                             pathlib.Path("/tmp/elsewhere/focus/activity.json"))


class StartingNeedsATaskToBeChosen(unittest.TestCase):
    """
    focusctl start refuses before it even asks for root, when nothing has
    been chosen.

    The same gate the window has, and here for the same reason: a session
    with no task attached counts hours against nothing, so the bars meant to
    say whether the day went where you intended stay empty and the app
    quietly becomes a clock.

    The refusal is the thing being tested. It sits before the root check, so
    these run as an ordinary user.
    """

    def setUp(self):
        import tempfile

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.config = self.root / "allowlist.json"
        self.config.write_text(json.dumps({
            "daily_minutes": 360,
            "tasks": [{"name": "first"}, {"name": "second"}],
        }))
        self.choice = self.root / "current.json"
        self.session = self.root / "session.json"

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = [
            "--session", str(self.session),
            "--allowlist", str(self.config),
            "--choice", str(self.choice),
        ] + list(extra)
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_with_nothing_chosen_it_refuses(self):
        code, _, err = self._run("start")
        self.assertEqual(code, 1)
        self.assertIn("Pick a task", err)

    def test_the_refusal_names_both_ways_out(self):
        _, _, err = self._run("start")
        self.assertIn("focusctl on 1", err)
        self.assertIn("focusctl on none", err)

    def test_it_writes_no_session_when_it_refuses(self):
        self._run("start")
        self.assertFalse(self.session.exists())

    def test_choosing_none_gets_past_the_gate(self):
        # Past the gate, then stopped by the root check, which is the next
        # thing in the way and not this test's business.
        self._run("on", "none")
        _, _, err = self._run("start")
        self.assertNotIn("Pick a task", err)

    def test_choosing_a_task_gets_past_the_gate(self):
        self._run("on", "1")
        _, _, err = self._run("start")
        self.assertNotIn("Pick a task", err)

    def test_a_config_with_no_tasks_is_not_gated(self):
        # Nothing to choose, so refusing would leave the app unusable for
        # anyone who has not written a config yet.
        self.config.write_text(json.dumps({"freeze": []}))
        _, _, err = self._run("start")
        self.assertNotIn("Pick a task", err)


class WhatTheStatusSaysAboutTheClock(unittest.TestCase):
    """
    The line that tells the two silences apart.

    A countdown that has stopped looks identical whether you are away from
    the desk or nothing is measuring whether you are, they are the two things
    to check when a block will not end, and one of them is a bug report. The
    clock keeps two stamps so this line can say which.
    """

    def setUp(self):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms, now_wall_ms
        from focus.store import EffectiveStore, SessionStore

        isolate_home(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = pathlib.Path(directory.name)
        self.session_path = str(box / "session.json")
        # Injected rather than left at /var/lib/focus, or this reads whatever
        # the daemon on this machine happens to have written and passes or
        # fails according to whether a session is running right now.
        self.clock_path = str(box / "effective.json")
        self.clocks = EffectiveStore(self.clock_path)
        self.now_wall, self.now_boot = now_wall_ms(), now_boot_ms()
        SessionStore(self.session_path).save(StoredState(
            session=Session(
                FocusSettings(),
                SessionStart(wall_ms=self.now_wall - 600_000,
                             boot_ms=self.now_boot - 600_000),
            ),
            allowlist=Allowlist(task="running", freeze=("discord",)),
        ))

    def _status(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            cli.main(["--session", self.session_path, "--clock", self.clock_path,
                      "status"])
        return out.getvalue()

    def _write_clock(self, effective_ms=0, quiet_ms=0, looked_ms=0):
        from focus.core.effort import EffectiveClock

        self.clocks.save(EffectiveClock(
            session_start_wall_ms=self.now_wall - 600_000,
            effective_ms=effective_ms,
            updated_wall_ms=self.now_wall - looked_ms,
            updated_boot_ms=self.now_boot - looked_ms,
            moved_wall_ms=self.now_wall - quiet_ms,
        ))

    def test_with_no_clock_it_says_nothing_is_keeping_one(self):
        out = self._status()
        self.assertIn("Nothing is keeping the effort clock", out)

    def test_and_falls_back_to_wall_time_so_the_phase_still_reads(self):
        # A checkout with no daemon shows a timer rather than 0:00 for ever.
        out = self._status()
        self.assertIn("focus 1 of 7", out)

    def test_a_clock_that_is_moving_says_it_is_counting(self):
        self._write_clock(effective_ms=120_000)
        out = self._status()
        self.assertIn("Counting while you work", out)
        self.assertIn("effort done", out)

    def test_a_clock_standing_still_says_it_is_waiting_on_you(self):
        self._write_clock(effective_ms=120_000, quiet_ms=240_000)
        out = self._status()
        self.assertIn("Waiting on you", out)
        self.assertIn("4 min", out)

    def test_a_clock_nobody_has_touched_says_nothing_is_measuring(self):
        # The daemon stopped. Different words, and a different thing to do
        # about it.
        self._write_clock(effective_ms=120_000, looked_ms=600_000)
        out = self._status()
        self.assertIn("nothing is measuring", out)
        self.assertNotIn("Waiting on you", out)

    def test_the_phase_comes_from_the_clock_and_not_from_the_wall(self):
        # Ten minutes since it started, two minutes of it worked, so the
        # work left is twenty-three minutes rather than fifteen.
        self._write_clock(effective_ms=120_000)
        out = self._status()
        self.assertIn("23:00", out)

    def test_a_clock_from_another_session_is_not_read_at_all(self):
        from focus.core.effort import EffectiveClock

        self.clocks.save(EffectiveClock(
            session_start_wall_ms=self.now_wall - 999_999_999,
            effective_ms=20 * 60_000,
            updated_wall_ms=self.now_wall,
            updated_boot_ms=self.now_boot,
            moved_wall_ms=self.now_wall,
        ))
        out = self._status()
        self.assertIn("Nothing is keeping the effort clock", out)


class EditingTheDayFromTheCommandLine(unittest.TestCase):
    """
    focusctl total, add, drop and allot: the day, adjustable at last.

    The file these write is the user's own, hand written, and holds more than
    the day. So the case that matters most here is not any single command, it
    is that a file with a freeze list, a mirror map and a key nobody here has
    heard of comes back with all of them intact. The first edit that dropped
    somebody's allowlist would be the last time they trusted the command.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.config = self.root / "allowlist.json"

    def _write(self, raw):
        self.config.write_text(json.dumps(raw))

    def _read(self):
        return json.loads(self.config.read_text())

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--allowlist", str(self.config)] + list(extra))
        return code, out.getvalue(), err.getvalue()

    def _three(self):
        self._write({
            "daily_minutes": 360,
            "freeze": ["discord", "vlc"],
            "mirror": {"claude-desktop": "https://claude.ai"},
            "written_by_hand": 42,
            "tasks": [
                {"name": "DSA", "sites": {"domains": ["leetcode.com"], "urls": []}},
                {"name": "Study"},
                {"name": "Job"},
            ],
        })

    def test_everything_else_in_the_file_survives_an_edit(self):
        self._three()
        code, _, _ = self._run("total", "300")
        self.assertEqual(0, code)
        after = self._read()
        self.assertEqual(["discord", "vlc"], after["freeze"])
        self.assertEqual({"claude-desktop": "https://claude.ai"}, after["mirror"])
        self.assertEqual(42, after["written_by_hand"])
        self.assertEqual(300, after["daily_minutes"])
        self.assertEqual(
            ["leetcode.com"], after["tasks"][0]["sites"]["domains"]
        )

    def test_the_old_one_task_shape_keeps_its_sites_when_first_edited(self):
        # The shape on this machine before any of this existed. Editing it
        # writes the list form, which is the migration, and the sites have to
        # come with it or the browser half stops unblocking anything.
        self._write({
            "task": "DSA",
            "sites": {"domains": ["leetcode.com"], "urls": []},
            "freeze": ["discord"],
        })
        code, _, _ = self._run("add", "Study", "60")
        self.assertEqual(0, code)
        after = self._read()
        self.assertEqual(["DSA", "Study"], [t["name"] for t in after["tasks"]])
        self.assertEqual(["leetcode.com"], after["tasks"][0]["sites"]["domains"])
        self.assertEqual(["discord"], after["freeze"])

    def test_the_file_is_written_for_the_user_alone(self):
        self._three()
        self._run("total", "300")
        self.assertEqual(0o600, self.config.stat().st_mode & 0o777)

    def test_the_total_is_shown_when_no_number_is_given(self):
        self._three()
        code, out, _ = self._run("total")
        self.assertEqual(0, code)
        self.assertIn("6 h", out)
        self.assertEqual(360, self._read()["daily_minutes"])

    def test_a_task_can_be_given_its_hours(self):
        self._three()
        code, out, _ = self._run("allot", "1", "120")
        self.assertEqual(0, code)
        self.assertIn("2 h", out)
        self.assertEqual(120, self._read()["tasks"][0]["minutes"])

    def test_an_allotment_can_be_handed_back_to_the_split(self):
        self._three()
        self._run("allot", "1", "120")
        code, out, _ = self._run("allot", "1", "auto")
        self.assertEqual(0, code)
        self.assertIn("takes a share", out)
        self.assertNotIn("minutes", self._read()["tasks"][0])

    def test_allotting_more_than_the_day_has_says_what_it_did(self):
        self._three()
        self._run("allot", "1", "300")
        code, out, _ = self._run("allot", "2", "300")
        self.assertEqual(0, code)
        self.assertIn("asked for", out)
        self.assertIn("all of the day is allotted", out)
        self.assertEqual(60, self._read()["tasks"][1]["minutes"])

    def test_a_refusal_is_a_failing_exit_code_and_leaves_the_file_alone(self):
        self._three()
        before = self.config.read_text()
        for argv in (
            ("add", "DSA"),
            ("add", "dsa"),
            ("drop", "Gardening"),
            ("allot", "Gardening", "60"),
            ("allot", "1", "two hours"),
        ):
            code, out, _ = self._run(*argv)
            self.assertEqual(1, code, argv)
            self.assertTrue(out.strip(), argv)
            self.assertEqual(before, self.config.read_text(), argv)

    def test_a_task_can_be_dropped_by_number(self):
        self._three()
        code, out, _ = self._run("drop", "2")
        self.assertEqual(0, code)
        self.assertIn("back in the day", out)
        self.assertEqual(["DSA", "Job"], [t["name"] for t in self._read()["tasks"]])

    def test_the_division_is_printed_after_every_edit(self):
        # The point of the feature is seeing what the day now looks like, so
        # every command that changes it ends by saying so.
        self._three()
        for argv in (("total", "300"), ("add", "Reading"), ("allot", "1", "60")):
            _, out, _ = self._run(*argv)
            self.assertIn("day  ", out, argv)
            self.assertIn("meant for", out, argv)


class ReadingATypedLength(unittest.TestCase):
    """
    minutes_from_text, which is the inverse of format_span near enough.

    The program printed "1 h 30 min" and would read back only "90", so the
    first thing anybody tries after seeing the output was refused with an
    argparse error rather than a sentence.
    """

    def test_a_bare_number_is_minutes(self):
        self.assertEqual(90, cli.minutes_from_text("90"))
        self.assertEqual(0, cli.minutes_from_text("0"))

    def test_hours_in_every_spelling(self):
        for text in ("2h", "2 h", "2hr", "2hrs", "2 hours", "2HOURS"):
            self.assertEqual(120, cli.minutes_from_text(text), text)

    def test_minutes_in_every_spelling(self):
        for text in ("45m", "45 min", "45mins", "45 minutes"):
            self.assertEqual(45, cli.minutes_from_text(text), text)

    def test_the_two_together(self):
        for text in ("1h30", "1h30m", "1 h 30 min", "1hr30mins"):
            self.assertEqual(90, cli.minutes_from_text(text), text)

    def test_a_clock_face(self):
        self.assertEqual(150, cli.minutes_from_text("2:30"))
        self.assertEqual(120, cli.minutes_from_text("2:00"))

    def test_half_an_hour_written_as_a_fraction(self):
        self.assertEqual(90, cli.minutes_from_text("1.5h"))
        # Rounded rather than truncated, because nothing here is precise
        # enough for half a minute to mean anything.
        self.assertEqual(91, cli.minutes_from_text("1.51h"))

    def test_what_it_refuses(self):
        for text in ("", "   ", "abc", "two hours", "2x", "1:70", "1:5", "-5", "h"):
            with self.assertRaises(ValueError, msg=text):
                cli.minutes_from_text(text)

    def test_it_says_something_a_person_can_act_on(self):
        with self.assertRaises(ValueError) as caught:
            cli.minutes_from_text("2x")
        self.assertIn("hours or minutes", str(caught.exception))


class TypingALengthAtTheCommands(EditingTheDayFromTheCommandLine):
    """The three commands that take a length all read it the same way."""

    def test_the_total_takes_hours(self):
        self._three()
        code, out, _ = self._run("total", "8h")
        self.assertEqual(0, code)
        self.assertIn("8 h", out)
        self.assertEqual(480, self._read()["daily_minutes"])

    def test_an_allotment_takes_hours_and_minutes(self):
        self._three()
        code, _, _ = self._run("allot", "1", "1h30")
        self.assertEqual(0, code)
        self.assertEqual(90, self._read()["tasks"][0]["minutes"])

    def test_a_new_task_takes_hours(self):
        self._three()
        code, _, _ = self._run("add", "Gym", "45m")
        self.assertEqual(0, code)
        self.assertEqual(45, self._read()["tasks"][-1]["minutes"])

    def test_auto_still_means_a_share(self):
        self._three()
        self._run("allot", "1", "2h")
        code, out, _ = self._run("allot", "1", "auto")
        self.assertEqual(0, code)
        self.assertIn("takes a share", out)

    def test_a_length_it_cannot_read_changes_nothing(self):
        self._three()
        before = self.config.read_text()
        for argv in (("total", "lots"), ("add", "Gym", "soon"), ("allot", "1", "2x")):
            code, out, _ = self._run(*argv)
            self.assertEqual(1, code, argv)
            self.assertIn("Try 90, 2h", out, argv)
            self.assertEqual(before, self.config.read_text(), argv)
