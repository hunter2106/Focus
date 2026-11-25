"""
Tests for the installer, by staging it into a temporary directory.

An installer is the easiest thing in a project to break without noticing,
because nobody runs it twice and when they do it is with sudo over their real
/opt and /etc. Staging it with DESTDIR costs a few milliseconds and means the
version anyone runs as root has already been run here.

What is checked is what would actually hurt: a source file missing from the
package, a __pycache__ from whoever last ran the tests being copied in, a
wrapper baking in the staging path instead of the runtime one, and a file
landing writable by the user it is meant to be protected from.
"""

import configparser
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above " + str(pathlib.Path(__file__).resolve()))


ROOT = repo_root()
DESKTOP = ROOT / "desktop"
INSTALLER = DESKTOP / "packaging" / "install.sh"
REAL_PREFIX = pathlib.Path("/opt/focus")
WRAPPERS = ("focus-daemon", "focusctl", "focus", "focus-overlay")


def fingerprint(path: pathlib.Path) -> tuple:
    """
    Enough of a directory to notice if anything in it changed.

    Returns a marker for absent rather than raising, so the same comparison
    works on a machine with Focus installed and one without.
    """
    if not path.exists():
        return ("absent",)
    entries = []
    for child in sorted(path.rglob("*")):
        try:
            info = child.stat()
        except OSError:
            continue
        entries.append((str(child.relative_to(path)), info.st_size, int(info.st_mtime)))
    return ("present", tuple(entries))


@unittest.skipUnless(INSTALLER.is_file(), "installer missing")
class StagedInstall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.mkdtemp(prefix="focus-install-test-")
        cls.stage = pathlib.Path(cls.directory)
        cls.real_before = fingerprint(REAL_PREFIX)
        result = subprocess.run(
            ["sh", str(INSTALLER)],
            env=dict(os.environ, DESTDIR=str(cls.stage)),
            capture_output=True,
            text=True,
        )
        cls.result = result
        cls.real_after = fingerprint(REAL_PREFIX)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.directory, ignore_errors=True)

    @property
    def prefix(self) -> pathlib.Path:
        return self.stage / "opt" / "focus"

    def test_it_succeeds_without_root(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertIn("staged install", self.result.stdout)

    def test_a_staged_run_leaves_a_real_install_untouched(self):
        # Compared before and after rather than asserted absent. The first
        # version of this checked that /opt/focus did not exist, which passed
        # only because nothing was installed yet and failed the moment it was.
        # A test that passes because the thing it guards is missing is not
        # testing anything.
        self.assertEqual(self.real_before, self.real_after)

    def test_the_staged_run_wrote_only_inside_the_staging_directory(self):
        for path in self.stage.rglob("*"):
            with self.subTest(path=str(path)):
                self.assertTrue(str(path).startswith(str(self.stage)))
        self.assertTrue((self.stage / "opt" / "focus").is_dir())

    def test_every_source_file_is_installed(self):
        expected = sorted(
            str(path.relative_to(DESKTOP))
            for path in DESKTOP.rglob("focus/**/*.py")
            if "__pycache__" not in path.parts
        )
        installed = sorted(
            str(path.relative_to(self.prefix)) for path in self.prefix.rglob("focus/**/*.py")
        )
        self.assertEqual(installed, expected)
        self.assertIn("focus/daemon.py", installed)
        self.assertIn("focus/core/holding.py", installed)

    def test_no_bytecode_or_stray_files_come_along(self):
        self.assertEqual(list(self.prefix.rglob("__pycache__")), [])
        strays = [
            str(path.relative_to(self.prefix))
            for path in (self.prefix / "focus").rglob("*")
            if path.is_file() and path.suffix != ".py"
        ]
        self.assertEqual(strays, [])

    def test_the_wrappers_point_at_the_runtime_path_not_the_staging_one(self):
        # Getting this wrong would install a daemon that imports from a
        # temporary directory, which would work once and then not exist.
        for name in WRAPPERS:
            text = (self.prefix / "bin" / name).read_text()
            with self.subTest(name=name):
                self.assertIn('sys.path.insert(0, "/opt/focus")', text)
                self.assertNotIn(str(self.stage), text)

    def test_the_wrappers_isolate_the_interpreter(self):
        # -I so PYTHONPATH and the user's site-packages are ignored. A root
        # process must not be pointable at code the user can write.
        for name in WRAPPERS:
            with self.subTest(name=name):
                self.assertIn("python3 -I", (self.prefix / "bin" / name).read_text())

    def test_the_wrappers_write_no_bytecode_into_the_install(self):
        # -B, so /opt/focus stays exactly what the installer put there and can
        # be diffed against the repository. Without it the daemon wrote
        # __pycache__ there on its first start, which a real install showed
        # and this suite could not have caught, since it only ever checks what
        # the installer produces.
        for name in WRAPPERS:
            with self.subTest(name=name):
                self.assertIn("-B", (self.prefix / "bin" / name).read_text())

    def test_the_wrappers_pass_arguments_through(self):
        for name in WRAPPERS:
            with self.subTest(name=name):
                self.assertIn('"$@"', (self.prefix / "bin" / name).read_text())

    def test_nothing_is_group_or_world_writable(self):
        for path in self.prefix.rglob("*"):
            with self.subTest(path=str(path)):
                self.assertEqual(path.stat().st_mode & 0o022, 0)

    def test_the_wrappers_are_executable_and_the_sources_are_not(self):
        for name in WRAPPERS:
            with self.subTest(name=name):
                self.assertEqual((self.prefix / "bin" / name).stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.prefix / "focus" / "daemon.py").stat().st_mode & 0o777, 0o644)

    def test_the_unit_is_installed_unchanged(self):
        installed = self.stage / "etc" / "systemd" / "system" / "focus-daemon.service"
        self.assertTrue(installed.is_file())
        self.assertEqual(
            installed.read_text(),
            (DESKTOP / "packaging" / "focus-daemon.service").read_text(),
        )

    def test_the_unit_releases_on_every_exit_path(self):
        # The safety net that covers a SIGKILL, where the daemon's own finally
        # never runs. Losing this line would mean apps held until a reboot.
        text = (self.stage / "etc" / "systemd" / "system" / "focus-daemon.service").read_text()
        self.assertIn("ExecStopPost=/opt/focus/bin/focusctl release", text)

    def test_the_config_directory_is_created(self):
        self.assertTrue((self.stage / "etc" / "focus").is_dir())

    def test_the_commands_are_linked_onto_the_path(self):
        for name in ("focusctl", "focus", "focus-overlay"):
            link = self.stage / "usr" / "local" / "bin" / name
            with self.subTest(name=name):
                self.assertTrue(link.is_symlink())
                self.assertEqual(os.readlink(link), f"/opt/focus/bin/{name}")

    def test_the_daemon_is_not_linked_onto_the_path(self):
        # Nothing should invite running it by hand: systemd starts it, and a
        # second copy would fight the first over the same holder.
        self.assertFalse((self.stage / "usr" / "local" / "bin" / "focus-daemon").exists())

    def test_every_wrapper_exists(self):
        for name in WRAPPERS:
            with self.subTest(name=name):
                self.assertTrue((self.prefix / "bin" / name).is_file())

    def test_installing_twice_is_safe(self):
        again = subprocess.run(
            ["sh", str(INSTALLER)],
            env=dict(os.environ, DESTDIR=str(self.stage)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertTrue((self.prefix / "focus" / "daemon.py").is_file())

    def test_uninstalling_removes_what_it_installed_and_keeps_the_config(self):
        stage = tempfile.mkdtemp(prefix="focus-uninstall-test-")
        self.addCleanup(shutil.rmtree, stage, ignore_errors=True)
        env = dict(os.environ, DESTDIR=stage)
        subprocess.run(["sh", str(INSTALLER)], env=env, capture_output=True, text=True)
        self.assertTrue(pathlib.Path(stage, "opt", "focus").is_dir())

        removed = subprocess.run(
            ["sh", str(INSTALLER), "--uninstall"], env=env, capture_output=True, text=True
        )
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertFalse(pathlib.Path(stage, "opt", "focus").exists())
        self.assertFalse(pathlib.Path(stage, "etc", "systemd", "system",
                                      "focus-daemon.service").exists())
        # An allowlist someone wrote is not the installer's to delete.
        self.assertTrue(pathlib.Path(stage, "etc", "focus").is_dir())


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(INSTALLER.is_file(), "installer missing")
class TheDesktopIntegration(unittest.TestCase):
    """
    The app drawer entry, its icon, and the autostarted timer.

    Checked from the staged install rather than from the source files, so a
    path that is right in the repository and wrong once installed is caught.
    """

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.mkdtemp(prefix="focus-desktop-test-")
        cls.stage = pathlib.Path(cls.directory)
        subprocess.run(
            ["sh", str(INSTALLER)],
            env=dict(os.environ, DESTDIR=str(cls.stage)),
            capture_output=True,
            text=True,
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.directory, ignore_errors=True)

    @property
    def entry(self) -> pathlib.Path:
        return self.stage / "usr" / "share" / "applications" / "focus.desktop"

    @property
    def icon(self) -> pathlib.Path:
        return self.stage / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "focus.svg"

    @property
    def autostart(self) -> pathlib.Path:
        return self.stage / "etc" / "xdg" / "autostart" / "focus-overlay.desktop"

    def _parse(self, path):
        parser = configparser.RawConfigParser()
        parser.optionxform = str
        parser.read(path)
        return parser

    def test_the_drawer_entry_is_installed(self):
        self.assertTrue(self.entry.is_file())

    def test_it_runs_the_installed_wrapper_not_a_checkout(self):
        # A privileged-adjacent launcher must point at the root owned copy.
        parser = self._parse(self.entry)
        self.assertEqual(parser["Desktop Entry"]["Exec"], "/opt/focus/bin/focus")
        self.assertNotIn(str(self.stage), self.entry.read_text())

    def test_its_icon_name_matches_the_installed_icon(self):
        # Icon=focus resolves through the theme to focus.svg, so a mismatch
        # here is a generic placeholder in the drawer and nothing to see.
        parser = self._parse(self.entry)
        self.assertEqual(parser["Desktop Entry"]["Icon"], "focus")
        self.assertEqual(self.icon.stem, "focus")
        self.assertTrue(self.icon.is_file())

    def test_the_entry_opens_the_timer_itself(self):
        """
        There used to be a right click action for the floating timer, because
        the entry opened a separate main window. The entry is the timer now,
        so an action that opened it again would be the same window twice and
        the second one would refuse to start.
        """
        parser = self._parse(self.entry)
        self.assertEqual(parser["Desktop Entry"]["Exec"], "/opt/focus/bin/focus")
        self.assertNotIn("Actions", parser["Desktop Entry"])
        self.assertNotIn("Desktop Action timer", parser)

    def test_the_window_class_is_declared_so_the_icon_sticks_to_the_window(self):
        parser = self._parse(self.entry)
        self.assertEqual(parser["Desktop Entry"]["StartupWMClass"], "focus")

    def test_the_autostarted_timer_is_installed_and_hidden_from_the_drawer(self):
        # One Focus entry in the drawer, not two. The timer is reachable from
        # that entry's right click menu.
        self.assertTrue(self.autostart.is_file())
        parser = self._parse(self.autostart)
        self.assertEqual(parser["Desktop Entry"]["NoDisplay"], "true")
        self.assertEqual(parser["Desktop Entry"]["Exec"], "/opt/focus/bin/focus-overlay")

    @unittest.skipUnless(shutil.which("desktop-file-validate"), "needs desktop-file-validate")
    def test_both_entries_pass_the_freedesktop_validator(self):
        for path in (self.entry, self.autostart):
            with self.subTest(path=path.name):
                result = subprocess.run(
                    ["desktop-file-validate", str(path)], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_icon_renders_at_the_sizes_a_desktop_asks_for(self):
        try:
            import gi

            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
        except (ImportError, ValueError):
            self.skipTest("needs GdkPixbuf")
        for size in (16, 24, 32, 48, 64, 256):
            with self.subTest(size=size):
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(str(self.icon), size, size)
                self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (size, size))

    def test_the_opening_tag_is_near_the_start_of_the_icon_file(self):
        # gdk-pixbuf sniffs the format from the first bytes, so a long comment
        # above the svg tag makes the file unrecognisable as an image while
        # remaining perfectly valid XML. That happened, and it was confusing
        # enough to be worth a test rather than a comment.
        text = self.icon.read_text()
        self.assertLess(text.index("<svg"), 120)

    def test_uninstalling_removes_the_drawer_entry_the_icon_and_the_autostart(self):
        stage = tempfile.mkdtemp(prefix="focus-desktop-uninstall-")
        self.addCleanup(shutil.rmtree, stage, ignore_errors=True)
        env = dict(os.environ, DESTDIR=stage)
        subprocess.run(["sh", str(INSTALLER)], env=env, capture_output=True, check=True)
        paths = [
            pathlib.Path(stage, "usr", "share", "applications", "focus.desktop"),
            pathlib.Path(stage, "usr", "share", "icons", "hicolor", "scalable", "apps", "focus.svg"),
            pathlib.Path(stage, "etc", "xdg", "autostart", "focus-overlay.desktop"),
        ]
        for path in paths:
            self.assertTrue(path.is_file(), path)
        subprocess.run(["sh", str(INSTALLER), "--uninstall"], env=env, capture_output=True, check=True)
        for path in paths:
            with self.subTest(path=path.name):
                self.assertFalse(path.exists())
