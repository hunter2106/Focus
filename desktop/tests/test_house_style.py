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

    def test_every_server_a_test_builds_is_given_its_own_unlock_store(self):
        offenders = []
        for path in sorted((repo_root() / "desktop" / "tests").glob("test_*.py")):
            lines = path.read_text().splitlines()
            for number, line in enumerate(lines):
                if "SessionServer(" not in line:
                    continue
                block = "\n".join(lines[number:number + 12])
                if "unlocks=" not in block:
                    offenders.append(f"{path.name}:{number + 1}")
        self.assertEqual(
            offenders, [],
            "These build a server without their own unlock store, so they "
            "read /etc/focus/unlock.json:\n" + "\n".join(offenders),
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

    def test_every_setup_that_builds_a_window_isolates_the_home(self):
        offenders = []
        for path in self._sources():
            lines = path.read_text().splitlines()
            for number, line in enumerate(lines):
                if line.strip() != "def setUp(self):":
                    continue
                block = "\n".join(lines[number:number + 40])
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
