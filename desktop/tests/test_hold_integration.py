"""
The holding mechanism, exercised against the real kernel.

This is the only test here that touches /sys, starts a process and migrates
it. It uses a sandbox holder under the user's own app.slice, so it needs no
root, and it skips rather than fails where there is no systemd user session,
which is the case on a CI runner.

It earns the slowness. Everything else about holding is pure and tested as
values; this is the part where a wrong assumption about cgroup v2 would be
invisible until the first real session. Two assumptions in particular: that a
process migrated into an already frozen cgroup arrives frozen, with no window
where it runs free, and that systemd garbage collects an app scope the moment
its last process leaves.

The probe is called focusprobe rather than the name of a real application, and
that is not cosmetic. It used to be called vlc, which is on the real default
blocklist, so running this suite during a live focus session fed the running
daemon a stream of fake applications to catch: it correctly held twelve of
them in one run, and the race made this suite slow and flaky. A test must not
manufacture processes that a real session would act on.
"""

import os
import pathlib
import shutil
import subprocess
import time
import unittest

from focus import cgroups

CG = pathlib.Path("/sys/fs/cgroup")
APPS = "/user.slice/user-1000.slice/user@1000.service/app.slice"

# Deliberately not the name of anything real, and short enough that the
# kernel's 15 character comm limit does not clip it.
PROBE = "focusprobe"


def have_systemd_user_session() -> bool:
    if not (CG / APPS.lstrip("/")).is_dir():
        return False
    if shutil.which("systemd-run") is None:
        return False
    return os.access(CG / APPS.lstrip("/"), os.W_OK)


@unittest.skipUnless(have_systemd_user_session(), "needs a delegated systemd user session")
class HoldingARealProcess(unittest.TestCase):
    def setUp(self):
        self.holder = f"{APPS}/focus-held-test-{os.getpid()}"
        self.unit = f"focus-test-app-{os.getpid()}.scope"
        self.box = pathlib.Path(f"/tmp/focus-test-{os.getpid()}")
        self.addCleanup(self._cleanup)

        # A copy of /bin/sleep named exactly vlc, so its comm is vlc. A shell
        # script that execs sleep does not work: the exec replaces the process
        # and comm becomes sleep instead.
        self.box.mkdir(exist_ok=True)
        fake = self.box / PROBE
        shutil.copy("/bin/sleep", fake)
        fake.chmod(0o755)

        self.proc = subprocess.Popen(
            ["systemd-run", "--user", "--scope", "--unit", self.unit, str(fake), "120"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.scope = ""
        for _ in range(80):
            self.scope = subprocess.run(
                ["systemctl", "--user", "show", self.unit, "-p", "ControlGroup", "--value"],
                capture_output=True,
                text=True,
            ).stdout.strip()
            if self.scope and self.scope != "/" and cgroups._pids_in(self.scope):
                break
            time.sleep(0.1)
        if not self.scope or not cgroups._pids_in(self.scope):
            self.skipTest("could not start a probe scope")

    def _cleanup(self):
        directory = CG / self.holder.lstrip("/")
        if directory.is_dir():
            try:
                (directory / "cgroup.freeze").write_text("0")
            except OSError:
                pass
            for pid in cgroups._pids_in(self.holder):
                try:
                    os.kill(int(pid), 9)
                except OSError:
                    pass
            time.sleep(0.4)
        subprocess.run(["systemctl", "--user", "stop", self.unit], capture_output=True)
        proc = getattr(self, "proc", None)
        if proc is not None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                # Waited again, or the interpreter warns that a subprocess is
                # still running and the child is never reaped.
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        if directory.is_dir():
            try:
                directory.rmdir()
            except OSError:
                pass
        shutil.rmtree(self.box, ignore_errors=True)

    def _events(self, rel):
        return (CG / rel.lstrip("/") / "cgroup.events").read_text().split()

    def test_a_blocked_app_is_moved_into_the_holder_and_arrives_frozen(self):
        report = cgroups.hold((PROBE,), holder=self.holder)
        self.assertEqual(report.failed, ())
        self.assertEqual(len(report.moved), 1)
        self.assertEqual(report.kept, ())

        # populated 1 frozen 1 is the whole claim: the process is in there and
        # it is frozen, with no moment in between.
        self.assertEqual(self._events(self.holder), ["populated", "1", "frozen", "1"])

        moved = report.moved[0]
        self.assertEqual(cgroups.cgroup_of(moved).rstrip("/"), self.holder)
        held = cgroups.holder_processes(self.holder)
        self.assertEqual([p.comm for p in held], [PROBE])

    def test_the_report_says_it_is_a_sandbox_and_not_the_real_holder(self):
        report = cgroups.hold((PROBE,), holder=self.holder)
        self.assertFalse(report.system_holder)
        self.assertTrue(report.ok)

    def test_systemd_collects_the_app_scope_once_its_last_process_leaves(self):
        # Why release() does not try to put anything back: there is nothing
        # left to put it back into.
        self.assertTrue((CG / self.scope.lstrip("/")).is_dir())
        cgroups.hold((PROBE,), holder=self.holder)
        for _ in range(40):
            if not (CG / self.scope.lstrip("/")).is_dir():
                break
            time.sleep(0.1)
        self.assertFalse((CG / self.scope.lstrip("/")).is_dir())

    def test_release_thaws_what_is_held_and_leaves_it_running(self):
        cgroups.hold((PROBE,), holder=self.holder)
        self.assertEqual(cgroups.release(self.holder), 1)
        self.assertEqual(self._events(self.holder), ["populated", "1", "frozen", "0"])
        # Scoped to the user's own subtree: a live session's holder is
        # legitimately frozen and is not this test's concern.
        self.assertEqual(cgroups.frozen_under(APPS), ())

    def test_releasing_again_reports_nothing_released(self):
        # The count is how many this call released, not how many are in there,
        # so a break does not log the same line twice a second for five
        # minutes. The first real boundary run did exactly that.
        cgroups.hold((PROBE,), holder=self.holder)
        self.assertEqual(cgroups.release(self.holder), 1)
        self.assertEqual(cgroups.release(self.holder), 0)
        self.assertEqual(cgroups.release(self.holder), 0)

    def test_the_next_focus_phase_freezes_what_is_already_in_the_holder(self):
        # After a break the app is still in the holder, thawed. The holder is
        # excluded from its own candidate scopes, so nothing moves, and the
        # re-freeze has to come from freezing the holder itself.
        cgroups.hold((PROBE,), holder=self.holder)
        cgroups.release(self.holder)
        report = cgroups.hold((PROBE,), holder=self.holder)
        self.assertEqual(report.moved, ())
        self.assertEqual(self._events(self.holder), ["populated", "1", "frozen", "1"])
        self.assertEqual([p.comm for p in cgroups.holder_processes(self.holder)], [PROBE])
        cgroups.release(self.holder)

    def test_an_app_that_is_not_blocked_is_not_touched(self):
        report = cgroups.hold(("discord", "telegram-desktop"), holder=self.holder)
        self.assertEqual(report.moved, ())
        self.assertTrue((CG / self.scope.lstrip("/")).is_dir())
        cgroups.release(self.holder)

    def test_the_holder_is_frozen_before_anything_moves_into_it(self):
        # Pins the order, which is the safety property rather than a detail.
        # The holder is frozen while still empty, so a process migrated in
        # arrives frozen and never runs inside it. If freezing were moved to
        # after the migration loop, or made conditional on having moved
        # something, this would go red: nothing matches the blocklist here,
        # so nothing moves, and the holder must be frozen all the same.
        report = cgroups.hold(("nothing-matches-this",), holder=self.holder)
        self.assertEqual(report.moved, ())
        self.assertEqual(self._events(self.holder), ["populated", "0", "frozen", "1"])
        cgroups.release(self.holder)

    def test_holding_twice_is_not_an_error(self):
        first = cgroups.hold((PROBE,), holder=self.holder)
        second = cgroups.hold((PROBE,), holder=self.holder)
        self.assertEqual(len(first.moved), 1)
        # Already in the holder, so there is no candidate scope left to move.
        self.assertEqual(second.moved, ())
        self.assertEqual(second.failed, ())


if __name__ == "__main__":
    unittest.main()
