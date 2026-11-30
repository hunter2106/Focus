"""
Tests for telling the daemon today's figures.

The send itself is injected, so the throttle, the payload and the failure
behaviour are all checked without a socket. What is deliberately not tested
here is urllib: that it can POST to a URL is not this project's problem.
"""

import unittest

from focus.core.activity import ReportedProgress
from focus.core.allowlist import Allowlist
from focus.core.api import Request, handle
from focus.core.plan import FocusSettings, Session, SessionStart
from focus.core.state import StoredState
from focus.core.tasks import Day, Task
from focus.reporting import REPORT_EVERY_MS, REPORT_URL, ProgressReporter

SECOND = 1_000


class Daemon:
    """A stand in that keeps whatever it was told, or refuses to listen."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def __call__(self, url, payload):
        self.calls.append((url, payload))
        if self.fail is not None:
            raise self.fail


class TheThrottle(unittest.TestCase):
    def setUp(self):
        self.daemon = Daemon()
        self.reporter = ProgressReporter(send=self.daemon, in_background=False)

    def test_the_first_report_goes_out(self):
        self.assertTrue(self.reporter.report(100_000, 50_000, 60_000))
        self.assertEqual(len(self.daemon.calls), 1)

    def test_the_second_one_a_moment_later_does_not(self):
        self.reporter.report(100_000, 50_000, 60_000)
        self.assertFalse(self.reporter.report(100_000 + SECOND, 50_000, 61_000))
        self.assertEqual(len(self.daemon.calls), 1)

    def test_it_goes_out_again_once_the_interval_has_passed(self):
        self.reporter.report(100_000, 50_000, 60_000)
        self.assertTrue(
            self.reporter.report(100_000 + REPORT_EVERY_MS, 50_000, 75_000)
        )
        self.assertEqual(len(self.daemon.calls), 2)

    def test_exactly_on_the_interval_counts_as_due(self):
        self.reporter.report(0, 0, 0)
        self.assertTrue(self.reporter.due(REPORT_EVERY_MS))

    def test_a_clock_that_jumped_backwards_does_not_stop_it(self):
        """
        A laptop resumed in another timezone would otherwise send nothing
        until the clock caught up, which could be hours.
        """
        self.reporter.report(1_000_000, 50_000, 60_000)
        self.assertTrue(self.reporter.report(1_000, 50_000, 60_000))

    def test_nothing_is_sent_while_a_send_is_in_flight(self):
        """
        A daemon that has stopped answering would otherwise collect a thread
        every fifteen seconds for as long as it stayed wedged.
        """
        reporter = ProgressReporter(send=self.daemon, in_background=False)
        reporter._in_flight = True
        self.assertFalse(reporter.report(100_000, 50_000, 60_000))
        self.assertEqual(self.daemon.calls, [])


class WhatIsSent(unittest.TestCase):
    def setUp(self):
        self.daemon = Daemon()
        self.reporter = ProgressReporter(send=self.daemon, in_background=False)

    def _payload(self, **kwargs):
        defaults = dict(now_wall_ms=100_000, day_start_wall_ms=50_000,
                        worked_ms=60_000, by_task=(("prep", 40_000),))
        defaults.update(kwargs)
        self.reporter.report(**defaults)
        return self.daemon.calls[-1][1]

    def test_it_goes_to_the_daemon_on_this_machine(self):
        self._payload()
        self.assertEqual(self.daemon.calls[-1][0], REPORT_URL)
        self.assertIn("127.0.0.1", REPORT_URL)

    def test_the_figures_and_the_day_boundary_travel(self):
        payload = self._payload()
        self.assertEqual(payload["worked_ms"], 60_000)
        self.assertEqual(payload["day_start_wall_ms"], 50_000)
        self.assertEqual(payload["by_task"], {"prep": 40_000})

    def test_the_time_of_the_report_does_not(self):
        """
        The daemon stamps it on arrival. A timer with a wrong clock could
        otherwise make its figures look fresh for ever, and noticing a sender
        that has stopped is the whole point of the freshness rule.
        """
        self.assertNotIn("reported_wall_ms", self._payload())

    def test_tasks_with_no_time_are_left_out(self):
        payload = self._payload(by_task=(("prep", 40_000), ("guide", 0)))
        self.assertEqual(payload["by_task"], {"prep": 40_000})

    def test_negative_time_is_refused(self):
        self.assertEqual(self._payload(worked_ms=-5)["worked_ms"], 0)


class WhenTheDaemonWillNotListen(unittest.TestCase):
    def test_a_refused_connection_is_dropped_without_a_word(self):
        daemon = Daemon(fail=OSError("connection refused"))
        reporter = ProgressReporter(send=daemon, in_background=False)
        self.assertTrue(reporter.report(100_000, 50_000, 60_000))
        self.assertIn("refused", reporter.note)

    def test_it_keeps_trying_on_the_next_interval(self):
        daemon = Daemon(fail=OSError("down"))
        reporter = ProgressReporter(send=daemon, in_background=False)
        reporter.report(100_000, 50_000, 60_000)
        reporter.report(100_000 + REPORT_EVERY_MS, 50_000, 60_000)
        self.assertEqual(len(daemon.calls), 2)

    def test_a_recovered_daemon_clears_the_note(self):
        daemon = Daemon(fail=OSError("down"))
        reporter = ProgressReporter(send=daemon, in_background=False)
        reporter.report(100_000, 50_000, 60_000)
        daemon.fail = None
        reporter.report(100_000 + REPORT_EVERY_MS, 50_000, 60_000)
        self.assertEqual(reporter.note, "")


class TheDaemonsSideOfIt(unittest.TestCase):
    """The endpoint the reporter talks to, as the pure handler sees it."""

    def setUp(self):
        self.state = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1000, boot_ms=0)),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"),), daily_minutes=360),
        )

    def _post(self, body, client="127.0.0.1", token=None, now=10_000):
        import json

        return handle(
            Request("POST", "/progress", token=token,
                    body=json.dumps(body).encode() if body is not None else b"junk",
                    client=client),
            self.state, now, 0, "secret",
        )

    def test_this_machine_may_report(self):
        out = self._post({"day_start_wall_ms": 500, "worked_ms": 60_000})
        self.assertEqual(out.status, 200)
        self.assertIsNotNone(out.report)
        self.assertEqual(out.report.worked_ms, 60_000)

    def test_the_daemon_stamps_the_arrival_time(self):
        out = self._post({"day_start_wall_ms": 500, "worked_ms": 1}, now=777_000)
        self.assertEqual(out.report.reported_wall_ms, 777_000)

    def test_a_sender_cannot_claim_its_own_freshness(self):
        out = self._post(
            {"day_start_wall_ms": 500, "worked_ms": 1, "reported_wall_ms": 999_999_999},
            now=10_000,
        )
        self.assertEqual(out.report.reported_wall_ms, 10_000)

    def test_a_paired_phone_may_not_report_even_with_the_token(self):
        """
        There is no reason for another device to tell this daemon how long
        its owner has worked, so it is refused rather than merely
        unauthenticated.
        """
        out = self._post({"day_start_wall_ms": 500, "worked_ms": 1},
                         client="192.168.1.28", token="secret")
        self.assertEqual(out.status, 403)

    def test_an_unauthenticated_stranger_learns_nothing(self):
        out = self._post({"day_start_wall_ms": 500, "worked_ms": 1},
                         client="192.168.1.28")
        self.assertEqual(out.status, 401)

    def test_junk_is_refused_without_forgetting_what_was_known(self):
        out = self._post(None)
        self.assertEqual(out.status, 400)
        self.assertIsNone(out.report)

    def test_a_body_without_the_day_boundary_is_refused(self):
        out = self._post({"worked_ms": 60_000})
        self.assertEqual(out.status, 400)

    def test_reading_is_not_reporting(self):
        out = handle(Request("GET", "/progress", client="127.0.0.1"),
                     self.state, 10_000, 0, "secret")
        self.assertEqual(out.status, 405)


class WhatThePhoneIsTold(unittest.TestCase):
    def setUp(self):
        self.state = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1000, boot_ms=0)),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"),), daily_minutes=360),
        )
        self.report = ReportedProgress(
            day_start_wall_ms=500, worked_ms=60_000,
            by_task=(("prep", 40_000),), reported_wall_ms=10_000,
        )

    def _payload(self, now):
        return handle(Request("GET", "/session", client="127.0.0.1"),
                      self.state, now, 0, "secret", report=self.report).payload

    def test_a_fresh_report_is_passed_on(self):
        progress = self._payload(10_000)["progress"]
        self.assertEqual(progress["worked_ms"], 60_000)
        self.assertEqual(progress["by_task"], {"prep": 40_000})

    def test_a_stale_one_is_not(self):
        """
        Worse than no figure: the phone would draw a bar from an hour ago
        with no way to tell that is what it was looking at.
        """
        self.assertIsNone(self._payload(10_000 + 10 * 60_000)["progress"])

    def test_none_at_all_is_not_an_error(self):
        payload = handle(Request("GET", "/session", client="127.0.0.1"),
                         self.state, 10_000, 0, "secret").payload
        self.assertIsNone(payload["progress"])

    def test_the_day_boundary_travels_so_the_phone_can_check_it(self):
        self.assertEqual(self._payload(10_000)["progress"]["day_start_wall_ms"], 500)


class WhichTaskTheHoursAreGoingTo(unittest.TestCase):
    """
    The chosen task travels with the figures, not with the session.

    The daemon cannot know it: the choice is a file in the user's home, the
    daemon runs as root from boot, and the phone cannot reach the file at
    all. The floating timer owns the file and is already saying the figures
    out loud once every fifteen seconds, so it says this too.
    """

    def _sent(self, **kwargs):
        daemon = Daemon()
        reporter = ProgressReporter(send=daemon, in_background=False)
        reporter.report(now_wall_ms=REPORT_EVERY_MS, day_start_wall_ms=0,
                        worked_ms=0, **kwargs)
        return daemon.calls[0][1]

    def test_it_is_sent(self):
        self.assertEqual(self._sent(chosen="DSA")["chosen"], "DSA")

    def test_nothing_chosen_sends_an_empty_name_rather_than_no_field(self):
        # The receiver reads this to decide which bar is current. A missing
        # field and an empty one have to mean the same thing, because
        # "nothing chosen" and "chose none" both mean no bar is current.
        self.assertEqual(self._sent()["chosen"], "")

    def test_surrounding_space_is_taken_off_before_it_travels(self):
        # Names are the key the other device looks a task up by, so a name
        # with a space on it would match nothing there.
        self.assertEqual(self._sent(chosen="  DSA  ")["chosen"], "DSA")

    def test_it_survives_the_round_trip_to_the_phone(self):
        from focus.core.api import parse_report

        import json

        body = json.dumps(self._sent(chosen="DSA")).encode()
        report = parse_report(body, now_wall_ms=1_000)
        self.assertEqual(report.chosen, "DSA")
        self.assertEqual(report.to_dict()["chosen"], "DSA")

    def test_a_report_from_an_older_timer_has_no_chosen_and_still_reads(self):
        # The timer and the daemon are updated separately, and a daemon that
        # refused a report without this field would lose the bars entirely.
        from focus.core.api import parse_report

        report = parse_report(b'{"day_start_wall_ms": 0, "worked_ms": 60000}', 1_000)
        self.assertIsNotNone(report)
        self.assertEqual(report.chosen, "")


if __name__ == "__main__":
    unittest.main()
