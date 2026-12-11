"""
Keeps the README's claims about the tests true.

The test count in the README went stale for four commits in a row while the
suite grew from 281 to 350. Each update was a blind string replacement of the
previous number, and each one silently matched nothing, so the README kept
saying 281 while commit messages quoted numbers it had never contained. A
stamp nothing checks is a stamp that drifts, which is the whole argument for
this file existing.

Counting the tests from inside the tests is a little odd, but it is a fixed
point as long as the number is right, and it fails loudly the moment it is
not.
"""

import pathlib
import re
import unittest


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above " + str(pathlib.Path(__file__).resolve()))


ROOT = repo_root()
DESKTOP = ROOT / "desktop"
README = ROOT / "README.md"
COUNT_PATTERN = re.compile(r"#\s*(\d+)\s+tests, no dependencies")
#: A repository path: at least one slash, and an extension to end it.
PATH_PATTERN = re.compile(r"[\w.~/-]+/[\w.-]+\.[a-z]{2,4}\b")


def count_tests() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(DESKTOP / "tests"), top_level_dir=str(DESKTOP))
    return suite.countTestCases()


class TheReadmeTellsTheTruth(unittest.TestCase):
    def test_it_states_a_test_count_at_all(self):
        self.assertIsNotNone(
            COUNT_PATTERN.search(README.read_text()),
            "The README should say how many tests there are, in the form "
            "'# <n> tests, no dependencies'.",
        )

    def test_the_count_it_states_is_the_real_one(self):
        stated = int(COUNT_PATTERN.search(README.read_text()).group(1))
        actual = count_tests()
        self.assertEqual(
            stated,
            actual,
            f"The README says {stated} tests and there are {actual}. "
            "Update the README rather than this test.",
        )

    def test_the_extension_count_it_states_is_the_real_one(self):
        """
        The browser half states a count too, and nothing was checking it.

        Counted by reading the test files rather than by running node, so
        this suite keeps its one promise of having no dependencies. An it()
        on its own line is one test under node:test, which is how all of
        them are written, and a nested or generated one would make this
        wrong in the direction of failing rather than passing.
        """
        import re

        stated = re.search(r"npm test\s+#\s*(\d+) tests", README.read_text())
        self.assertIsNotNone(stated, "The README should say how many there are.")
        root = README.parent / "extension" / "tests"
        actual = sum(
            len(re.findall(r"^\s*it\(", path.read_text(), re.M))
            for path in sorted(root.glob("*.test.js"))
        )
        self.assertEqual(
            int(stated.group(1)),
            actual,
            f"The README says {stated.group(1)} extension tests and there "
            f"are {actual}. Update the README rather than this test.",
        )

    def test_every_file_it_names_exists(self):
        """
        A README naming a file that moved is the thing that drifts here.

        Every path in the text rather than two that were listed by hand. A
        list is a second place to record which files the README mentions, and
        it is wrong the moment somebody adds a third.

        Skipped: anything absolute or under a home directory, because those
        are the installed copies and not in the tree; anything with an
        ellipsis in it, which is prose rather than a path; and anything under
        a build directory, which does not exist until something is built.
        """
        named = set(PATH_PATTERN.findall(README.read_text()))
        self.assertGreater(len(named), 3, "the README names almost no files")
        for path in sorted(named):
            if path.startswith(("/", "~")) or "..." in path or "/build/" in path:
                continue
            with self.subTest(path=path):
                self.assertTrue(
                    (ROOT / path).exists(),
                    f"The README names {path} and it is not there.",
                )


if __name__ == "__main__":
    unittest.main()
