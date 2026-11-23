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

    def test_the_commands_it_tells_you_to_run_exist(self):
        # Another thing that drifts: a README naming a file that moved.
        text = README.read_text()
        for path in ("desktop/packaging/install.sh", "desktop/focus/core/allowlist.py"):
            with self.subTest(path=path):
                self.assertIn(path.rsplit("/", 1)[-1], text)
                self.assertTrue((ROOT / path).is_file())


if __name__ == "__main__":
    unittest.main()
