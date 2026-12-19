"""
The house style check, on the Python side.

The Kotlin suite has the same check and walks the same tree, so either job
catches an em dash on its own. That duplication is on purpose: the PC half
has to be testable without a JDK and an Android SDK, and a check that only
runs in the other language's job is a check that does not run when you are
working on this one.
"""

import pathlib
import unittest

# Built from its code point so this file cannot contain the character it
# forbids. Writing it as an escape once let an editor rewrite it into the
# literal, and the check then failed on itself.
EM_DASH = chr(0x2014)

CHECKED_SUFFIXES = {
    ".py", ".kt", ".kts", ".java", ".xml", ".md", ".toml", ".properties",
    ".pro", ".txt", ".sh", ".yml", ".yaml", ".json", ".service", ".cfg",
    ".js", ".ts", ".html", ".css",
}

SKIPPED_DIRS = {
    ".git", "build", ".gradle", ".kotlin", ".idea", "gradle-wrapper",
    "__pycache__", ".pytest_cache", ".venv", "node_modules",
}


def repo_root() -> pathlib.Path:
    """
    Found by the .git marker rather than by counting parents, so moving a
    directory cannot quietly shrink what this covers. That is not theoretical:
    moving the Android app into android/ did exactly that to the Kotlin copy
    of this check.
    """
    for candidate in [pathlib.Path(__file__).resolve(), *pathlib.Path(__file__).resolve().parents]:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("No .git found above " + str(pathlib.Path(__file__).resolve()))


def offenders() -> list[str]:
    root = repo_root()
    found = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in CHECKED_SUFFIXES:
            continue
        if SKIPPED_DIRS.intersection(path.relative_to(root).parts):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="strict").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(lines, start=1):
            if EM_DASH in line:
                found.append(f"{path.relative_to(root)}:{number}: {line.strip()}")
    return found


class HouseStyle(unittest.TestCase):
    def test_no_em_dash_anywhere_in_the_project_sources(self):
        found = offenders()
        self.assertEqual(
            found,
            [],
            "Em dash found. Use a comma, colon, semicolon, full stop, brackets, "
            "or the middle dot separator instead:\n" + "\n".join(found),
        )

    def test_the_check_actually_looks_at_both_halves_of_the_repository(self):
        # A check that walks the wrong tree passes for the wrong reason, which
        # is indistinguishable from working. This pins that it reaches the
        # Kotlin and the Python.
        root = repo_root()
        self.assertTrue((root / "android" / "app" / "build.gradle.kts").is_file())
        self.assertTrue((root / "desktop" / "focus" / "core" / "allowlist.py").is_file())


if __name__ == "__main__":
    unittest.main()


class AServerTestNeverReadsTheRealEtc(unittest.TestCase):
    """
    The same fault as the one below, one directory along.

    SessionServer defaults its stores to the real paths under /etc/focus, so
    a test that builds one and leaves the unlocked window to the default is
    reading whatever the developer last left on this machine. It passes
    today because nothing is unlocked and goes red the afternoon something
    is, with no code having changed.

    Structural rather than a list of files, because a list is wrong the
    first time somebody writes a second server test.
    """

    def test_every_server_a_test_builds_is_given_its_own_stores(self):
        """
        Both of the root owned files a server reads by default.

        The unlock store came first and the device list joined it for the
        same reason, which is the reason this is one test rather than two:
        the rule is not about either file, it is that a test which reads
        /etc is reading the developer's laptop.
        """
        for keyword, file in (("unlocks=", "unlock.json"), ("devices=", "devices.json")):
            offenders = []
            for path in sorted((repo_root() / "desktop" / "tests").glob("test_*.py")):
                # Not this file. It names the thing it is looking for, so
                # it would otherwise find itself.
                if path.name == "test_house_style.py":
                    continue
                lines = path.read_text().splitlines()
                for number, line in enumerate(lines):
                    if "SessionServer(" not in line:
                        continue
                    block = "\n".join(lines[number:number + 14])
                    if keyword not in block:
                        offenders.append(f"{path.name}:{number + 1}")
            with self.subTest(store=file):
                self.assertEqual(
                    offenders, [],
                    f"These build a server without their own {file}, so they "
                    f"read /etc/focus/{file}:\n" + "\n".join(offenders),
                )


class AWindowTestNeverReadsTheRealHome(unittest.TestCase):
    """
    A window test that reads the developer's own state is not a test.

    overlay.py kept the saved position and fold state in a module level
    constant built from Path.home() at import, so no test could point it
    anywhere else. The test asserting the settings panel starts open passed
    for weeks and went red the day the panel was folded in the real app,
    without a line of code changing. isolation.py was written about exactly
    this and a constant is how it got back in.

    Structural rather than a list of classes to remember, for the usual
    reason: a list is wrong the first time somebody adds a window test and
    nothing says so.
    """

    def _sources(self):
        root = repo_root() / "desktop" / "tests"
        return sorted(path for path in root.glob("test_*.py"))

    def _body(self, lines, start):
        """
        One setUp, ending where it ends.

        Was a flat forty lines, which ran past the end of short setUps
        and into the tests below them. A setUp that isolates nothing and
        builds nothing was flagged for an Overlay() in the next method
        along, and the honest fix for that is a bounded block, not a
        looser rule.
        """
        indent = len(lines[start]) - len(lines[start].lstrip())
        body = [lines[start]]
        for line in lines[start + 1:]:
            if line.strip() and (len(line) - len(line.lstrip())) <= indent:
                break
            body.append(line)
        return "\n".join(body)

    def test_every_setup_that_builds_a_window_isolates_the_home(self):
        offenders = []
        for path in self._sources():
            lines = path.read_text().splitlines()
            for number, line in enumerate(lines):
                if line.strip() != "def setUp(self):":
                    continue
                block = self._body(lines, number)
                # super().setUp() counts: it runs a parent setUp, and a
                # window test whose parent does not isolate is caught by
                # the parent's own entry in this same scan.
                if "super().setUp()" in block:
                    continue
                if "Overlay(" in block and "isolate_home(self)" not in block:
                    offenders.append(f"{path.name}:{number + 1}")
        self.assertEqual(
            offenders, [],
            "These build a window without isolate_home, so they read the "
            "real ~/.config/focus and their result depends on how the app "
            "was last left:\n" + "\n".join(offenders),
        )

    def test_the_window_remembers_itself_under_the_config_directory(self):
        # Not Path.home() read at import. A function, so XDG_CONFIG_HOME is
        # honoured and a test can put it somewhere harmless.
        import os
        from unittest import mock

        from tests.isolation import have_gtk

        if not have_gtk():
            self.skipTest("no GTK here, as on CI")
        from focus.overlay import position_path

        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/nowhere"}):
            self.assertEqual(
                pathlib.Path("/tmp/nowhere/focus/overlay.json"), position_path()
            )


class ThePredictionStaysOnTheScreen(unittest.TestCase):
    """
    The mirror of DrawnEffortStaysOnScreenTest on the phone.

    effort_to_draw runs the clock forward from the last report so the
    countdown moves with the dot rather than five seconds behind it. It is
    ahead of what the daemon has agreed to, so it must reach the screen and
    nothing else. A block released on a prediction is the one failure this
    project cannot have, and the way it would happen is somebody reaching
    for the figure that happens to be in scope.

    Structural, because the rule is about which process may hold the value
    and not about today's call sites.
    """

    #: The window draws, and the two readers it draws through. Everything
    #: else here either enforces something or reports to something that does.
    ALLOWED = {"overlay.py", "effortread.py", "effort.py"}

    def python_sources(self):
        root = repo_root() / "desktop" / "focus"
        return sorted(path for path in root.rglob("*.py"))

    def test_only_the_window_and_its_readers_name_the_prediction(self):
        offenders = []
        for path in self.python_sources():
            if path.name in self.ALLOWED:
                continue
            text = path.read_text()
            for name in ("effort_to_draw", "drawn_from"):
                if name in text:
                    offenders.append(f"{path.name} names {name}")
        self.assertEqual(
            offenders, [],
            "A drawn figure is ahead of what the daemon has agreed to, so "
            "only the window may see it:\n" + "\n".join(offenders),
        )

    def test_the_daemon_holds_apps_on_the_banked_figure(self):
        # Named rather than left to the sweep above, because this is the one
        # file where getting it wrong ends a focus block early.
        daemon = (repo_root() / "desktop" / "focus" / "daemon.py").read_text()
        # assertFalse rather than assertNotIn, which prints the whole file
        # it searched when it fails.
        for name in ("effort_to_draw", "drawn_from"):
            self.assertFalse(name in daemon, f"the daemon must not see {name}")

    def test_the_window_draws_the_prediction_rather_than_the_banked_figure(self):
        # The other direction, and the one the countdown's lag was. Every
        # figure the window renders comes from one variable, so this pins
        # which variable that is.
        overlay = (repo_root() / "desktop" / "focus" / "overlay.py").read_text()
        self.assertIn("drawn_ms = drawn_from(", overlay)
        self.assertIn("effective_ms=drawn_ms", overlay)
        self.assertIn("segments_for(session, drawn_ms)", overlay)
