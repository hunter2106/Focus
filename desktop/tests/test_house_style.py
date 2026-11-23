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
