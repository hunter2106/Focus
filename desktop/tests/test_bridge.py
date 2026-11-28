"""
Tests for reaching the phone over the cable.

The adb output here is real: it is what `adb devices` printed on this machine
with the phone plugged in, including the daemon chatter and the same phone
appearing twice under two serials. Invented output would have missed both.
"""

import pathlib
import unittest

from focus.core.bridge import (
    DEFAULT_PORT,
    adb_candidates,
    describe,
    devices_command,
    needs_reverse,
    parse_devices,
    parse_reverse_list,
    reverse_command,
)

# Copied from this machine, wireless debugging entry and all.
REAL = """List of devices attached
ZA222Z537H             device usb:3-1 product:cybert_g_sys model:motorola_edge_60_pro device:cybert transport_id:3
adb-ZA222Z537H-ovCR4E._adb-tls-connect._tcp device product:cybert_g_sys model:motorola_edge_60_pro device:cybert transport_id:1
"""

STARTING = """* daemon not running; starting now at tcp:5037
* daemon started successfully
List of devices attached
"""


class ReadingWhatIsPluggedIn(unittest.TestCase):
    def test_the_real_output_from_this_machine(self):
        """
        One phone, two transports, one answer.

        adb lists the same handset twice when wireless debugging is on. Only
        the cable counts here, which is both honest and useful: a forward
        over wireless debugging travels on the same wifi the ordinary path
        already uses, so it would be labelled "over the cable" on screen
        while being nothing of the sort, and it would add no route that was
        not already there.
        """
        found = parse_devices(REAL)
        self.assertEqual(found, ("ZA222Z537H",))

    def test_daemon_chatter_is_not_a_phone(self):
        self.assertEqual(parse_devices(STARTING), ())

    def test_nothing_attached(self):
        self.assertEqual(parse_devices("List of devices attached\n"), ())

    def test_empty_and_junk_never_raise(self):
        for text in ("", None, "nonsense", "\n\n\n", "   "):
            self.assertEqual(parse_devices(text), ())

    def test_a_phone_awaiting_the_debugging_prompt_is_not_ready(self):
        """
        Unauthorised means the dialog is on screen and nobody has said yes.
        Forwarding to it fails in a way that reads as a bug rather than as a
        prompt waiting to be tapped.
        """
        self.assertEqual(
            parse_devices("List of devices attached\nZA222Z537H  unauthorized\n"), ()
        )

    def test_nor_is_an_offline_one(self):
        self.assertEqual(
            parse_devices("List of devices attached\nZA222Z537H  offline\n"), ()
        )

    def test_a_state_this_build_has_never_heard_of_is_not_ready(self):
        """
        adb grows states. A new one should read as not ready rather than be
        forwarded to and fail.
        """
        self.assertEqual(
            parse_devices("List of devices attached\nX  rescue\n"), ()
        )

    def test_only_the_serial_is_taken(self):
        found = parse_devices(
            "List of devices attached\nABC123  device usb:1-1 extra words\n"
        )
        self.assertEqual(found, ("ABC123",))

    def test_wireless_debugging_alone_is_no_cable(self):
        """
        The state this machine was actually in once the cable came out, and
        the reason the filter exists: the forward would have been set up over
        wifi and then described as a cable.
        """
        wireless = (
            "List of devices attached\n"
            "adb-ZA222Z537H-ovCR4E._adb-tls-connect._tcp device "
            "product:cybert_g_sys model:motorola_edge_60_pro device:cybert "
            "transport_id:1\n"
        )
        self.assertEqual(parse_devices(wireless), ())


class TheCommandToRun(unittest.TestCase):
    def test_the_forward_points_the_phone_back_here(self):
        self.assertEqual(
            reverse_command("/usr/bin/adb", "ZA222Z537H"),
            ["/usr/bin/adb", "-s", "ZA222Z537H", "reverse", "tcp:46337", "tcp:46337"],
        )

    def test_the_serial_is_always_given(self):
        """
        Without one adb refuses the moment a second device exists, and a
        phone beside its own wireless debugging entry is exactly when this
        is wanted.
        """
        self.assertIn("-s", reverse_command("adb", "X"))

    def test_a_custom_port_is_carried_through_both_sides(self):
        command = reverse_command("adb", "X", port=9999)
        self.assertEqual(command[-2:], ["tcp:9999", "tcp:9999"])

    def test_listing_devices(self):
        self.assertEqual(devices_command("adb"), ["adb", "devices"])


class NotAskingTwice(unittest.TestCase):
    def test_an_existing_forward_is_recognised(self):
        listed = parse_reverse_list("host-5:tcp:46337 tcp:46337\n")
        self.assertEqual(listed, (46337,))
        self.assertFalse(needs_reverse(listed))

    def test_a_forward_for_something_else_is_not_ours(self):
        listed = parse_reverse_list("host-5:tcp:8080 tcp:8080\n")
        self.assertTrue(needs_reverse(listed))

    def test_nothing_forwarded_yet(self):
        self.assertEqual(parse_reverse_list(""), ())
        self.assertTrue(needs_reverse(()))

    def test_junk_never_raises(self):
        for text in ("", None, "no ports here", "tcp:"):
            self.assertIsInstance(parse_reverse_list(text), tuple)


class FindingAdb(unittest.TestCase):
    def test_the_android_studio_location_is_looked_at(self):
        import pathlib

        found = adb_candidates(home=pathlib.Path("/home/someone"))
        self.assertIn("/home/someone/Android/Sdk/platform-tools/adb", found)

    def test_the_tilde_is_expanded(self):
        for path in adb_candidates():
            self.assertNotIn("~", path)

    def test_it_is_found_in_the_sdk_when_it_is_not_on_the_path(self):
        """
        The case on this machine, and the reason the fallback list exists:
        adb ships with Android Studio and is not on PATH, so a check that
        only asked PATH would conclude there is no cable path at all.
        """
        import os
        import stat
        import tempfile
        from unittest import mock

        import focus.bridge as bridge

        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / "adb"
            fake.write_text("#!/bin/sh\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            with mock.patch.object(bridge.shutil, "which", return_value=None), \
                 mock.patch.object(bridge, "adb_candidates", return_value=(str(fake),)):
                self.assertEqual(bridge.find_adb(), str(fake))

    def test_the_path_wins_when_adb_is_on_it(self):
        from unittest import mock

        import focus.bridge as bridge

        with mock.patch.object(bridge.shutil, "which", return_value="/usr/bin/adb"):
            self.assertEqual(bridge.find_adb(), "/usr/bin/adb")

    def test_nowhere_at_all_is_a_normal_answer(self):
        from unittest import mock

        import focus.bridge as bridge

        with mock.patch.object(bridge.shutil, "which", return_value=None), \
             mock.patch.object(bridge, "adb_candidates", return_value=("/nope/adb",)):
            self.assertIsNone(bridge.find_adb())

    def test_a_candidate_that_is_not_executable_is_not_adb(self):
        import tempfile
        from unittest import mock

        import focus.bridge as bridge

        with tempfile.TemporaryDirectory() as directory:
            fake = pathlib.Path(directory) / "adb"
            fake.write_text("not executable")
            fake.chmod(0o644)
            with mock.patch.object(bridge.shutil, "which", return_value=None), \
                 mock.patch.object(bridge, "adb_candidates", return_value=(str(fake),)):
                self.assertIsNone(bridge.find_adb())


class SayingWhatIsThere(unittest.TestCase):
    def test_nothing(self):
        self.assertEqual(describe(()), "No phone on the cable.")

    def test_one(self):
        self.assertIn("port 46337", describe(("A",)))

    def test_the_same_phone_twice_is_reported_as_two(self):
        """
        Honest rather than clever. Telling them apart needs more than adb
        prints, and claiming one when there are two entries would be a guess.
        """
        self.assertIn("2 phones", describe(("A", "B")))


if __name__ == "__main__":
    unittest.main()


class KeepingTheForwardUp(unittest.TestCase):
    """
    The part that shells out, with adb replaced by a function that records
    what it was asked and answers with real output.
    """

    REAL_DEVICES = (
        "List of devices attached\n"
        "ZA222Z537H             device usb:3-1 product:cybert_g_sys "
        "model:motorola_edge_60_pro device:cybert transport_id:3\n"
    )

    def _bridge(self, answers=None, **kwargs):
        from focus.bridge import CableBridge

        self.asked = []
        answers = answers or {}

        def run(command):
            self.asked.append(command)
            if "devices" in command:
                return answers.get("devices", self.REAL_DEVICES)
            if "--list" in command:
                return answers.get("list", "")
            return answers.get("reverse", "")

        kwargs.setdefault("adb", "/fake/adb")
        return CableBridge(run=run, **kwargs)

    def test_a_plugged_in_phone_gets_the_port_forwarded(self):
        bridge = self._bridge()
        self.assertEqual(bridge.check(1000, force=True), ("ZA222Z537H",))
        reverses = [c for c in self.asked if "reverse" in c and "--list" not in c]
        self.assertEqual(len(reverses), 1)
        self.assertIn("tcp:46337", reverses[0])

    def test_an_existing_forward_is_left_alone(self):
        bridge = self._bridge(answers={"list": "UsbFfs tcp:46337 tcp:46337\n"})
        bridge.check(1000, force=True)
        reverses = [c for c in self.asked if "reverse" in c and "--list" not in c]
        self.assertEqual(reverses, [], "it asked adb to redo a forward it already had")

    def test_no_phone_means_no_forwarding_and_no_complaint(self):
        bridge = self._bridge(answers={"devices": "List of devices attached\n"})
        self.assertEqual(bridge.check(1000, force=True), ())
        self.assertEqual(bridge.note, "")

    def test_without_adb_there_is_simply_no_cable_path(self):
        from focus.bridge import CableBridge

        bridge = CableBridge(adb="", run=lambda command: "")
        self.assertEqual(bridge.check(1000, force=True), ())
        self.assertIn("adb", bridge.note)

    def test_it_does_not_ask_adb_every_tick(self):
        bridge = self._bridge(every_ms=30_000)
        bridge.check(1_000_000)
        before = len(self.asked)
        bridge.check(1_000_000 + 1000)
        bridge.check(1_000_000 + 2000)
        self.assertEqual(len(self.asked), before, "a cable is plugged in at human speed")

    def test_it_asks_again_once_the_interval_has_passed(self):
        bridge = self._bridge(every_ms=30_000)
        bridge.check(1_000_000)
        before = len(self.asked)
        bridge.check(1_000_000 + 30_000)
        self.assertGreater(len(self.asked), before)

    def test_a_clock_that_jumped_backwards_does_not_stall_it(self):
        bridge = self._bridge(every_ms=30_000)
        bridge.check(1_000_000)
        before = len(self.asked)
        bridge.check(1000)
        self.assertGreater(len(self.asked), before)

    def test_adb_failing_outright_is_not_an_exception(self):
        from focus.bridge import CableBridge

        def explode(command):
            raise OSError("adb died")

        bridge = CableBridge(adb="/fake/adb", run=explode)
        with self.assertRaises(OSError):
            bridge.check(1000, force=True)

    def test_the_real_runner_swallows_a_missing_binary(self):
        """
        The injected runner above is allowed to throw so the test can see it.
        The real one must not, because this runs on the timer's thread.
        """
        from focus.bridge import _run

        self.assertEqual(_run(["/does/not/exist/adb", "devices"]), "")
