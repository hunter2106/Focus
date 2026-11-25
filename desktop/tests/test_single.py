"""
Tests for letting only one copy run.

Written after clicking "Show the floating timer" three times produced three
always on top windows, each polling four times a second, which made the
desktop unusable. The button spawned a process every time and asked nothing.

The cross process test is the one that matters. A guard that only works
within a single interpreter would have passed every in-process check and
failed at exactly the thing it exists for.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from focus import single

DESKTOP = Path(__file__).resolve().parent.parent


class ClaimingAName(unittest.TestCase):
    def setUp(self):
        self.addCleanup(single.release)
        single.release()

    def test_a_free_name_can_be_claimed(self):
        self.assertFalse(single.is_running("test-free"))
        self.assertTrue(single.claim("test-free"))
        self.assertTrue(single.is_running("test-free"))

    def test_claiming_twice_in_one_process_fails(self):
        self.assertTrue(single.claim("test-twice"))
        self.assertFalse(single.claim("test-twice"))

    def test_releasing_gives_the_name_back(self):
        single.claim("test-release")
        single.release()
        self.assertFalse(single.is_running("test-release"))
        self.assertTrue(single.claim("test-release"))

    def test_releasing_nothing_is_safe(self):
        single.release()
        single.release()

    def test_different_names_do_not_collide(self):
        self.assertTrue(single.claim("test-a"))
        self.assertFalse(single.is_running("test-b"))

    def test_asking_does_not_take_the_name(self):
        # is_running binds and lets go, so it answers about other processes
        # rather than locking the caller out of its own name.
        self.assertFalse(single.is_running("test-probe"))
        self.assertTrue(single.claim("test-probe"))

    def test_the_name_is_per_user(self):
        # Two people logged into one machine each get their own timer,
        # instead of the second silently refusing to start.
        self.assertIn(str(os.getuid()), single.instance_name("overlay"))
        self.assertNotEqual(
            single.instance_name("overlay", uid=1000),
            single.instance_name("overlay", uid=1001),
        )

    def test_the_overlay_has_a_name_of_its_own(self):
        self.assertEqual(single.OVERLAY_INSTANCE, "overlay")


class AcrossProcesses(unittest.TestCase):
    """
    The case the guard exists for, and the one an in-process test cannot
    reach: a second launch of the program while the first is still running.
    """

    def _claimer(self, name, hold_seconds):
        code = (
            f"import sys, time; sys.path.insert(0, {str(DESKTOP)!r}); "
            "from focus import single; "
            f"ok = single.claim({name!r}); "
            "print('claimed' if ok else 'refused', flush=True); "
            f"time.sleep({hold_seconds}) if ok else None"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True
        )
        # Closed as well as killed, or the interpreter warns about the pipe
        # and the warning is noise in every later run.
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)
        return process

    def test_a_second_process_is_refused_while_the_first_holds_it(self):
        first = self._claimer("test-cross", 5)
        self.assertEqual(first.stdout.readline().strip(), "claimed")

        second = self._claimer("test-cross", 0)
        self.assertEqual(second.stdout.readline().strip(), "refused")

    def test_the_name_is_free_again_once_the_first_exits(self):
        # The whole reason for an abstract socket rather than a lock file: a
        # process that dies releases the name, with nothing to clean up and
        # no stale pid to check.
        first = self._claimer("test-cross-exit", 0.2)
        self.assertEqual(first.stdout.readline().strip(), "claimed")
        first.wait(timeout=10)

        second = self._claimer("test-cross-exit", 0)
        self.assertEqual(second.stdout.readline().strip(), "claimed")

    def test_a_killed_process_releases_it_too(self):
        first = self._claimer("test-cross-kill", 30)
        self.assertEqual(first.stdout.readline().strip(), "claimed")
        first.kill()
        first.wait(timeout=10)

        second = self._claimer("test-cross-kill", 0)
        self.assertEqual(second.stdout.readline().strip(), "claimed")


class TheOverlayUsesIt(unittest.TestCase):
    def test_it_claims_before_building_a_window(self):
        # Checked in the source rather than by running it, because running it
        # opens a window. The order is the point: claiming after the window
        # exists would still draw the extra one.
        #
        # Matched on the call rather than on its arguments. An earlier version
        # looked for "overlay = Overlay(store)" and broke the day the window
        # gained a second argument, which is a true statement about the text
        # of the file and says nothing at all about the order of the two
        # lines this test exists to pin.
        source = (DESKTOP / "focus" / "overlay.py").read_text()
        claim_at = source.index("claim(OVERLAY_INSTANCE)")
        window_at = source.index("overlay = Overlay(")
        self.assertLess(claim_at, window_at)

    def test_a_refused_launch_is_not_an_error(self):
        # What was asked for, a timer on screen, is already true. Exiting non
        # zero would make the desktop entry report a failure.
        source = (DESKTOP / "focus" / "overlay.py").read_text()
        after = source[source.index("if not claim(OVERLAY_INSTANCE):"):]
        self.assertIn("return 0", after[: after.index("overlay = Overlay")])

    def test_nothing_spawns_a_second_window_any_more(self):
        """
        There used to be a separate main window with a button that launched
        the timer, and it had to check the lock before pressing it. Both are
        gone: the timer is the whole app, so the only thing that may spawn a
        process is the privileged action, and that runs focusctl rather than
        a window.
        """
        source = (DESKTOP / "focus" / "overlay.py").read_text()
        for spawn in ("Popen", "exec", "spawn"):
            for line in source.splitlines():
                if spawn in line and "pkexec" not in line and "focusctl" not in line:
                    self.assertNotIn(
                        "overlay", line.lower(),
                        f"something still launches a window: {line.strip()!r}",
                    )
        self.assertFalse((DESKTOP / "focus" / "gui.py").exists())
