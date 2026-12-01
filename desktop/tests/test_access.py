"""
Tests for what the daemon says about the requests it answers.

The rule being tested is that a line is written when it tells you something
you did not already know. That sounds like a preference and is not: the
journal filled with 9,495 routine lines in one boot, and when the machine
locked up hard the last fourteen lines before it died were fourteen
successful POSTs. The evidence was there and unreadable.

So the cases that matter are the silent ones. A test suite that only checked
the lines it writes would stay green on a daemon that logged everything.
"""

import unittest

from focus.core.access import (
    FAILED_FROM,
    SUMMARY_EVERY_MS,
    AccessLog,
    summary_line,
)

NOW = 1_700_000_000_000
PHONE = "192.168.1.26"
HERE = "127.0.0.1"


def routine(log: AccessLog, client=HERE, at=NOW, status=200, path="/progress"):
    """One ordinary answered request."""
    return log.note(
        method="POST", path=path, status=status, client=client, now_wall_ms=at
    )


class TheRoutineIsSilent(unittest.TestCase):
    def test_the_first_request_from_a_device_is_worth_one_line(self):
        _, line = routine(AccessLog())
        self.assertIn(HERE, line)
        self.assertIn("talking to this daemon", line)

    def test_the_second_one_says_nothing(self):
        log, _ = routine(AccessLog())
        _, line = routine(log, at=NOW + 15_000)
        self.assertEqual("", line)

    def test_an_hour_of_the_timer_posting_is_one_line_not_two_hundred(self):
        # The floating timer posts every fifteen seconds. This is the whole
        # change, as a number: 240 requests, and the journal gets the one
        # line that says a device appeared.
        log = AccessLog()
        lines = []
        for i in range(240):
            log, line = routine(log, at=NOW + i * 15_000)
            if line:
                lines.append(line)
        self.assertEqual(1, len(lines))
        self.assertIn("talking to this daemon", lines[0])

    def test_before_the_change_this_would_have_been_two_hundred_and_forty(self):
        # The negative control, stated as the thing that must not come back.
        log = AccessLog()
        spoken = 0
        for i in range(240):
            log, line = routine(log, at=NOW + i * 15_000)
            spoken += 1 if line else 0
        self.assertLess(spoken, 5)

    def test_a_second_device_is_also_worth_saying_once(self):
        log, _ = routine(AccessLog())
        log, line = routine(log, client=PHONE, at=NOW + 1_000)
        self.assertIn(PHONE, line)
        log, line = routine(log, client=PHONE, at=NOW + 2_000)
        self.assertEqual("", line)

    def test_an_address_it_cannot_read_is_still_only_said_once(self):
        log, first = routine(AccessLog(), client="")
        log, second = routine(log, client="", at=NOW + 1_000)
        self.assertIn("unknown address", first)
        self.assertEqual("", second)


class AnythingRefusedIsAlwaysSaid(unittest.TestCase):
    def test_a_refusal_speaks_every_time(self):
        # Not once per client. A phone retrying with a stale token every ten
        # seconds is something you want to see continuing, not a single line
        # an hour ago.
        log, _ = routine(AccessLog())
        for i in range(5):
            log, line = routine(log, status=401, at=NOW + i * 10_000)
            self.assertIn("401", line)

    def test_it_names_the_client_the_verb_and_the_path(self):
        _, line = AccessLog().note(
            method="DELETE", path="/session", status=403, client=PHONE, now_wall_ms=NOW
        )
        self.assertIn(PHONE, line)
        self.assertIn("DELETE", line)
        self.assertIn("/session", line)
        self.assertIn("403", line)

    def test_the_query_string_is_left_off(self):
        # One endpoint reads as one endpoint however it was called. Tokens
        # travel in a header, so this is tidiness rather than safety.
        _, line = AccessLog().note(
            method="GET", path="/session?since=12345", status=404,
            client=PHONE, now_wall_ms=NOW,
        )
        self.assertIn("/session", line)
        self.assertNotIn("since", line)

    def test_the_boundary_is_four_hundred(self):
        quiet, _ = routine(AccessLog(), status=200)
        _, line = routine(quiet, status=FAILED_FROM - 1, at=NOW + 1_000)
        self.assertEqual("", line)
        _, line = routine(quiet, status=FAILED_FROM, at=NOW + 1_000)
        self.assertIn(str(FAILED_FROM), line)

    def test_a_refusal_outranks_a_first_sighting(self):
        # Both could fire. The failure says more, and it names the client
        # anyway, so nothing is lost by preferring it.
        _, line = routine(AccessLog(), client=PHONE, status=401)
        self.assertIn("401", line)
        self.assertNotIn("talking to this daemon", line)


class AnHourOfQuietStillGetsALine(unittest.TestCase):
    def test_a_summary_arrives_once_the_hour_is_up(self):
        # So that silence is not mistaken for a daemon that has died.
        log, _ = routine(AccessLog())
        log, line = routine(log, at=NOW + 30 * 60_000)
        self.assertEqual("", line)
        _, line = routine(log, at=NOW + SUMMARY_EVERY_MS)
        self.assertIn("requests in the last hour", line)

    def test_the_first_request_opens_the_window_rather_than_closing_one(self):
        # since_wall_ms starts at zero, and a naive subtraction would make
        # the very first request look like an hour of traffic.
        _, line = routine(AccessLog(), at=NOW)
        self.assertNotIn("last hour", line)

    def test_the_window_restarts_after_a_summary(self):
        log, _ = routine(AccessLog())
        log, _ = routine(log, at=NOW + SUMMARY_EVERY_MS)
        self.assertEqual(NOW + SUMMARY_EVERY_MS, log.since_wall_ms)
        self.assertEqual(0, log.requests)
        _, line = routine(log, at=NOW + SUMMARY_EVERY_MS + 60_000)
        self.assertEqual("", line)

    def test_the_summary_counts_what_the_hour_actually_held(self):
        log = AccessLog()
        for i in range(10):
            log, _ = routine(log, at=NOW + i * 1_000)
        for i in range(3):
            log, _ = routine(log, status=500, at=NOW + 20_000 + i * 1_000)
        _, line = routine(log, at=NOW + SUMMARY_EVERY_MS)
        self.assertIn("14 requests", line)
        self.assertIn("3 refused", line)

    def test_a_clean_hour_does_not_mention_refusals(self):
        log = AccessLog()
        for i in range(5):
            log, _ = routine(log, at=NOW + i * 1_000)
        _, line = routine(log, at=NOW + SUMMARY_EVERY_MS)
        self.assertNotIn("refused", line)

    def test_one_device_is_not_called_devices(self):
        self.assertIn("1 device", summary_line(AccessLog(seen=(HERE,), requests=4)))
        self.assertIn(
            "2 devices", summary_line(AccessLog(seen=(HERE, PHONE), requests=4))
        )


class TheCountersAreTheOnesPrinted(unittest.TestCase):
    def test_every_request_is_counted_including_the_silent_ones(self):
        log = AccessLog()
        for i in range(7):
            log, _ = routine(log, at=NOW + i * 1_000)
        self.assertEqual(7, log.requests)

    def test_failures_are_counted_separately(self):
        log, _ = routine(AccessLog())
        log, _ = routine(log, status=401, at=NOW + 1_000)
        log, _ = routine(log, status=500, at=NOW + 2_000)
        self.assertEqual(3, log.requests)
        self.assertEqual(2, log.failures)

    def test_the_log_is_immutable_so_a_caller_cannot_take_half_of_it(self):
        # note() returns the next log and the line together. Dropping the
        # first and keeping the second would leave counters that disagree
        # with the journal, which is the bug this shape prevents.
        before = AccessLog()
        after, _ = routine(before)
        self.assertEqual(0, before.requests)
        self.assertEqual(1, after.requests)
        self.assertIsNot(before, after)


if __name__ == "__main__":
    unittest.main()
