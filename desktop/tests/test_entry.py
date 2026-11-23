"""
Tests for finding this project's own commands.

Small, but the fallback matters: without it the GUI works only after an
install, and with a wrong fallback a privileged action could end up running
code from somewhere other than the root owned copy.
"""

import pathlib
import sys
import tempfile
import unittest

from focus import entry


class ResolvingACommand(unittest.TestCase):
    def test_the_installed_wrapper_is_preferred(self):
        # It is the root owned copy, and the only one a privileged action
        # should ever run.
        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / "focusctl"
            fake.write_text("#!/bin/sh\n")
            original = entry.INSTALLED_BIN
            entry.INSTALLED_BIN = pathlib.Path(directory)
            self.addCleanup(setattr, entry, "INSTALLED_BIN", original)
            self.assertEqual(entry.focusctl(), [str(fake)])

    def test_without_an_install_it_falls_back_to_this_package(self):
        original = entry.INSTALLED_BIN
        entry.INSTALLED_BIN = pathlib.Path("/focus-no-such-bin")
        self.addCleanup(setattr, entry, "INSTALLED_BIN", original)
        command = entry.focusctl(root="/somewhere")
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(command[1], "-c")
        self.assertIn("'/somewhere'", command[2])
        self.assertIn("from focus.cli import main", command[2])

    def test_the_fallback_names_the_right_module_for_each_command(self):
        original = entry.INSTALLED_BIN
        entry.INSTALLED_BIN = pathlib.Path("/focus-no-such-bin")
        self.addCleanup(setattr, entry, "INSTALLED_BIN", original)
        self.assertIn("from focus.overlay import main", entry.overlay()[2])
        self.assertIn("from focus.cli import main", entry.focusctl()[2])

    def test_the_fallback_path_is_this_package_by_default(self):
        original = entry.INSTALLED_BIN
        entry.INSTALLED_BIN = pathlib.Path("/focus-no-such-bin")
        self.addCleanup(setattr, entry, "INSTALLED_BIN", original)
        command = entry.overlay()
        self.assertIn(entry.PACKAGE_ROOT, command[2])
        self.assertTrue((pathlib.Path(entry.PACKAGE_ROOT) / "focus" / "overlay.py").is_file())

    def test_is_installed_reflects_the_wrapper_being_there(self):
        original = entry.INSTALLED_BIN
        entry.INSTALLED_BIN = pathlib.Path("/focus-no-such-bin")
        self.addCleanup(setattr, entry, "INSTALLED_BIN", original)
        self.assertFalse(entry.is_installed())


if __name__ == "__main__":
    unittest.main()
