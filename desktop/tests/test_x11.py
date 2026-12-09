"""
The two settings that have to happen before anything opens an X display.

Worth a test file of its own because both are useless a moment late and
neither fails loudly when they are. The suite aborted about one run in four
with Xlib's own complaint that XInitThreads had not been called, went on
aborting after the call was added at the top of overlay.py, and the reason
was import order: details.py reaches gi without passing through overlay.py,
and a test that opens the history window gets there first.

So the test that matters here is not that the functions work. It is that
every way into gi goes through them.
"""

import pathlib
import unittest

from focus import x11


class TheBackend(unittest.TestCase):
    def test_x11_is_asked_for(self):
        self.assertEqual("x11", x11.pin_backend())

    def test_but_an_explicit_choice_is_left_alone(self):
        # Somebody running this under a compositor where they want Wayland
        # means it, and the timer being unable to stay on top is their
        # business rather than a thing to override.
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"GDK_BACKEND": "wayland"}):
            self.assertEqual("wayland", x11.pin_backend())


class TheLock(unittest.TestCase):
    def test_it_is_taken(self):
        self.assertTrue(x11.x_threads())

    def test_a_machine_with_no_libx11_is_not_an_error(self):
        # A headless box or a pure Wayland build. There is no X connection to
        # protect there, and refusing to import would take the window with it.
        import ctypes
        from unittest import mock

        with mock.patch.object(ctypes, "CDLL", side_effect=OSError("no libX11")):
            self.assertFalse(x11.x_threads())


class EveryWayIntoGiGoesThroughIt(unittest.TestCase):
    """
    The rule that cannot be broken rather than the rule written down.

    Read out of the source rather than observed, because by the time a test
    runs, every import has already happened and the order cannot be seen any
    more. A module that reaches gi without this above it is the bug, whatever
    it does afterwards.
    """

    def modules(self):
        """
        Every module that reaches Gtk or Gdk.

        Gtk and Gdk rather than gi, and the distinction is the rule rather
        than a convenience. What opens an X display is importing Gtk, which
        initialises GDK; both settings have to be in place before that and
        are useless after it. idle.py imports gi too, for Gio and GLib, to
        ask Mutter over D-Bus how long you have been idle: it opens no
        display, so it needs nothing from here. Including it would state a
        rule wider than the reason for it, and a rule nobody can explain is
        one that gets dropped the next time it is inconvenient.
        """
        here = pathlib.Path(__file__).resolve().parent.parent / "focus"
        return sorted(
            path for path in here.glob("*.py")
            if "from gi.repository import" in path.read_text()
            and ("Gtk" in path.read_text() or "Gdk" in path.read_text())
            and path.name != "x11.py"
        )

    def test_there_are_some_to_check(self):
        # Or this file would pass by finding nothing, which is how a rule
        # stops being checked without anybody noticing.
        self.assertGreaterEqual(len(self.modules()), 2)

    def test_the_one_that_only_wants_d_bus_is_not_dragged_in(self):
        # idle.py asks Mutter how long you have been idle. It has no window
        # and opens no display, and a CLI that reads the day's hours goes
        # through it: pinning a GDK backend and loading libX11 there would be
        # a cost paid by every focusctl invocation for nothing.
        self.assertNotIn("idle.py", [path.name for path in self.modules()])

    def test_each_of_them_imports_the_preamble_first(self):
        for path in self.modules():
            with self.subTest(module=path.name):
                source = path.read_text()
                self.assertIn("from . import x11", source)
                self.assertLess(
                    source.index("from . import x11"),
                    source.index("import gi"),
                    f"{path.name} reaches gi before the preamble",
                )

    def test_the_preamble_runs_on_import_rather_than_waiting_to_be_called(self):
        source = (
            pathlib.Path(__file__).resolve().parent.parent
            / "focus" / "x11.py"
        ).read_text()
        self.assertIn("\npin_backend()\n", source)
        self.assertIn("\nx_threads()\n", source)
