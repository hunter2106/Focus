"""
Tests for telling the daemon today's figures.

The send itself is injected, so the throttle, the payload and the failure
behaviour are all checked without a socket. What is deliberately not tested
here is urllib: that it can POST to a URL is not this project's problem.
"""

import unittest

from focus.core.activity import Record, ReportedProgress
from focus.core.allowlist import Allowlist
from focus.core.api import Request, handle, parse_claim
from focus.core.history import HistoryReport, MONTH_DAYS, window
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart
from focus.core.state import StoredState
from focus.core.tasks import Day, Task
from focus.reporting import (
    HISTORY_EVERY_MS,
    HISTORY_URL,
    REPORT_EVERY_MS,
    REPORT_URL,
    HistoryReporter,
    ProgressReporter,
)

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
        reporter._flight_began_ms = 100_000
        self.assertFalse(reporter.report(100_000, 50_000, 60_000))
        self.assertEqual(self.daemon.calls, [])


class ASendThatNeverCameBack(unittest.TestCase):
    """
    The guard above, and the way out of it.

    Skipping a send while one is in flight was right and had no exit: a send
    that never finished left the flag raised and this reporter silent for the
    rest of the process's life. With the effort clock that is not a lost
    figure on a screen, it is a focus phase that no amount of work can
    finish, because nothing else on this machine reports effort. One
    afternoon was spent on exactly that, with the process alive and saying
    nothing.
    """

    def setUp(self):
        self.daemon = Daemon()
        self.reporter = ProgressReporter(
            send=self.daemon, in_background=False, stuck_after_ms=30_000
        )

    def flying(self, since_ms):
        self.reporter._in_flight = True
        self.reporter._flight_began_ms = since_ms

    def test_a_send_still_on_its_way_is_waited_for(self):
        self.flying(100_000)
        self.assertFalse(self.reporter.abandoned(120_000))
        self.assertFalse(self.reporter.due(120_000))

    def test_one_that_never_finished_is_given_up_on(self):
        self.flying(100_000)
        self.assertTrue(self.reporter.abandoned(130_000))
        self.assertTrue(self.reporter.due(130_000))

    def test_and_the_next_one_actually_goes(self):
        self.flying(100_000)
        self.assertTrue(self.reporter.report(130_000, 50_000, 60_000))
        self.assertEqual(1, len(self.daemon.calls))

    def test_giving_up_is_said_out_loud(self):
        # The note is the only record anything has of this, and something
        # reads it now: the window writes it to the trouble log.
        self.flying(100_000)
        self.reporter.due(130_000)
        self.assertIn("never finished", self.reporter.note)

    def test_a_flag_with_no_stamp_is_abandoned_at_once(self):
        # Reachable if a thread raised between raising the flag and being
        # started. Safe in the only direction that matters: the reporter
        # keeps reporting.
        self.reporter._in_flight = True
        self.reporter._flight_began_ms = 0
        self.assertTrue(self.reporter.abandoned(1))

    def test_a_clock_that_jumped_backwards_does_not_wait_for_ever(self):
        self.flying(1_000_000)
        self.assertTrue(self.reporter.abandoned(1_000))

    def test_nothing_in_flight_is_not_abandonment(self):
        # The distinction matters: this says "give up on it", not "there is
        # nothing happening", and a caller that confused the two would note
        # a problem on every ordinary tick.
        self.assertFalse(self.reporter.abandoned(1_000_000))

    def test_an_ordinary_send_clears_the_flag_and_the_stamp(self):
        self.reporter.report(100_000, 50_000, 60_000)
        self.assertFalse(self.reporter._in_flight)
        self.assertFalse(self.reporter.abandoned(100_001))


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

    def test_the_claim_travels_with_the_figures(self):
        # One request rather than two, so the hours on the bar and the effort
        # on the clock cannot be two different moments.
        payload = self._payload(
            session_start_wall_ms=1_700_000_000_000, session_worked_ms=42_000
        )
        self.assertEqual(
            payload["effort"],
            {"session_start_wall_ms": 1_700_000_000_000, "worked_ms": 42_000},
        )

    def test_no_session_means_no_claim(self):
        # A claim naming no session is one the daemon could only drop, since
        # every claim is checked against the session it is about.
        self.assertNotIn("effort", self._payload())

    def test_the_claim_is_the_session_total_and_not_the_day(self):
        # The day spans several sittings; the clock is about this one.
        payload = self._payload(
            worked_ms=4 * 60 * 60_000,
            session_start_wall_ms=1_700_000_000_000,
            session_worked_ms=12 * 60_000,
        )
        self.assertEqual(payload["effort"]["worked_ms"], 12 * 60_000)
        self.assertEqual(payload["worked_ms"], 4 * 60 * 60_000)

    def test_a_negative_claim_is_refused_like_the_figures(self):
        payload = self._payload(
            session_start_wall_ms=1_700_000_000_000, session_worked_ms=-5
        )
        self.assertEqual(payload["effort"]["worked_ms"], 0)


class HowOftenTheClaimGoes(unittest.TestCase):
    def test_every_five_seconds_rather_than_every_fifteen(self):
        """
        The interval stopped being only about the phone's bars.

        The daemon cannot advance a focus phase further than the effort
        claimed here, so this interval is also the worst case lateness of a
        phase boundary: a block ends within about this long of the moment it
        was earned. Fifteen seconds would have been fifteen seconds of a
        break already bought.
        """
        self.assertEqual(5_000, REPORT_EVERY_MS)

    def test_well_inside_what_the_daemon_treats_as_fresh(self):
        from focus.core.effort import CLAIM_STALE_MS

        self.assertGreater(CLAIM_STALE_MS, 10 * REPORT_EVERY_MS)

    def test_and_inside_the_bank_so_nothing_is_lost_to_the_cap(self):
        # A sender on this interval never arrives with a backlog larger than
        # the bank, so the cap costs it nothing and only bites a reporter
        # that went quiet.
        from focus.core.effort import CLAIM_BANK_MS

        self.assertGreaterEqual(CLAIM_BANK_MS, REPORT_EVERY_MS)

    def test_the_chart_is_not_dragged_along_with_it(self):
        # Thirty days of totals twelve times a minute would be pure waste.
        self.assertGreater(HISTORY_EVERY_MS, REPORT_EVERY_MS)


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
            self.state, now, 0, None, "secret",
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
                     self.state, 10_000, 0, None, "secret")
        self.assertEqual(out.status, 405)


class TheClaimThatRidesAlong(unittest.TestCase):
    """
    The effort block on the same request as the figures.

    One sender saying both in one request is the only arrangement where the
    hours on the bar and the effort on the clock cannot be two different
    moments. What this checks is that handle() hands the claim back as an
    intent and never acts on it: the daemon's loop decides what a claim buys,
    because only the loop knows the span it timed itself.
    """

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
                    body=json.dumps(body).encode(), client=client),
            self.state, now, 0, None, "secret",
        )

    def _figures(self, **extra):
        return dict({"day_start_wall_ms": 500, "worked_ms": 60_000}, **extra)

    def test_a_claim_arrives_as_a_claim(self):
        out = self._post(self._figures(
            effort={"session_start_wall_ms": 1000, "worked_ms": 42_000}
        ))
        self.assertEqual(out.status, 200)
        self.assertIsNotNone(out.claim)
        self.assertEqual(out.claim.worked_ms, 42_000)
        self.assertEqual(out.claim.session_start_wall_ms, 1000)
        self.assertTrue(out.payload["effort"])

    def test_the_daemon_stamps_when_it_arrived(self):
        # Not the sender's idea of now, for the same reason the figures are
        # stamped here: a wrong clock must not be able to look fresh for ever.
        out = self._post(
            self._figures(effort={
                "session_start_wall_ms": 1000,
                "worked_ms": 1,
                "received_wall_ms": 999_999_999,
            }),
            now=777_000,
        )
        self.assertEqual(out.claim.received_wall_ms, 777_000)

    def test_a_report_with_no_claim_is_still_a_report(self):
        out = self._post(self._figures())
        self.assertEqual(out.status, 200)
        self.assertIsNone(out.claim)
        self.assertIsNotNone(out.report)
        self.assertFalse(out.payload["effort"])

    def test_an_unreadable_claim_is_dropped_and_the_figures_still_land(self):
        """
        Dropped rather than answered with a 400, which would throw away the
        figures that arrived in the same request. Safe in the only direction
        that matters: no claim means nothing is credited, which means a focus
        phase lasts longer. There is no malformed body that ends a block
        sooner.
        """
        for broken in ({}, {"worked_ms": 5}, {"session_start_wall_ms": "soon"},
                       "not a block", 7, None):
            with self.subTest(effort=broken):
                out = self._post(self._figures(effort=broken))
                self.assertEqual(out.status, 200)
                self.assertIsNone(out.claim)
                self.assertEqual(out.report.worked_ms, 60_000)

    def test_a_negative_claim_is_clamped_rather_than_believed(self):
        out = self._post(self._figures(
            effort={"session_start_wall_ms": 1000, "worked_ms": -90_000}
        ))
        self.assertEqual(out.claim.worked_ms, 0)

    def test_handle_does_not_touch_the_clock_itself(self):
        # The whole point of returning an intent. Only the daemon's loop
        # knows the span it timed, and only it may decide what the claim
        # buys.
        out = self._post(self._figures(
            effort={"session_start_wall_ms": 1000, "worked_ms": 10 * 60_000}
        ))
        self.assertIsNone(out.start)
        self.assertFalse(out.stop)


class TheBodyBothSendersWrite(unittest.TestCase):
    """
    The fixture the phone's claim is spelled against, checked against this
    parser rather than against the last time somebody ran the generator.

    effort.json is written by tools/write_effort.py and read by the phone's
    tests, so the phone's two field names are pinned to what this daemon
    accepts. That pin only holds while the file is current: a rename here
    with the generator unrun would leave the phone agreeing to the millisecond
    with a spelling nothing reads, and the only symptom would be a laptop
    crediting nothing while the phone worked.
    """

    def _cases(self):
        import json
        import pathlib

        fixture = (
            pathlib.Path(__file__).resolve().parent.parent.parent
            / "android" / "app" / "src" / "test" / "resources" / "effort.json"
        )
        self.assertTrue(
            fixture.exists(),
            "effort.json is missing. Generate it with tools/write_effort.py",
        )
        return json.loads(fixture.read_text())["claim_wire"]

    def test_every_body_in_the_fixture_still_reads_as_a_claim(self):
        cases = self._cases()
        self.assertGreater(len(cases), 4)
        for case in cases:
            with self.subTest(body=case["body"]):
                claim = parse_claim(case["body"].encode(), 1_234)
                self.assertIsNotNone(
                    claim,
                    "the fixture is stale. Run tools/write_effort.py",
                )
                self.assertEqual(
                    case["read_session_start_wall_ms"],
                    claim.session_start_wall_ms,
                )
                self.assertEqual(case["read_worked_ms"], claim.worked_ms)


class WhatAPairedDeviceMayReport(unittest.TestCase):
    """
    The one half of /progress a phone may set, and the half it may not.

    This is the route where "either device counts" is either true or a
    slogan. The laptop idle while the work happens on the phone has to reach
    the laptop's clock somehow, and this is the somehow. What the relaxation
    is careful about is its width: the effort block and nothing else, so a
    phone still cannot tell this daemon how long its owner worked today, and
    there is no path from a remote request to the day's bars.
    """

    def setUp(self):
        self.state = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=1000, boot_ms=0)),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"),), daily_minutes=360),
        )

    def _post(self, body, client="192.168.1.28", token="secret",
              now=10_000, method="POST"):
        import json

        return handle(
            Request(method, "/progress", token=token,
                    body=json.dumps(body).encode(), client=client),
            self.state, now, 0, None, "secret",
        )

    def _claim(self, worked_ms=42_000, start=1000):
        return {"effort": {"session_start_wall_ms": start, "worked_ms": worked_ms}}

    def test_a_phone_with_the_token_may_claim(self):
        out = self._post(self._claim())
        self.assertEqual(200, out.status)
        self.assertIsNotNone(out.claim)
        self.assertEqual(42_000, out.claim.worked_ms)
        self.assertTrue(out.payload["effort"])

    def test_the_figures_in_the_same_body_are_not_read_at_all(self):
        # The body is a whole progress report with a claim riding on it, as
        # the laptop's own reporter sends. From a phone only the claim is
        # taken: there is no path from here to the bars.
        out = self._post(dict(
            self._claim(), day_start_wall_ms=500, worked_ms=6 * 60 * 60_000,
        ))
        self.assertEqual(200, out.status)
        self.assertIsNotNone(out.claim)
        self.assertIsNone(out.report)

    def test_without_the_token_it_is_unauthorised(self):
        out = self._post(self._claim(), token=None)
        self.assertEqual(401, out.status)
        self.assertIsNone(out.claim)

    def test_with_the_wrong_token_it_is_unauthorised(self):
        out = self._post(self._claim(), token="guess")
        self.assertEqual(401, out.status)
        self.assertIsNone(out.claim)

    def test_a_body_with_no_effort_block_is_still_refused(self):
        # Which is the old rule, kept: this is a phone reporting progress,
        # and that was never its business.
        out = self._post({"day_start_wall_ms": 500, "worked_ms": 60_000})
        self.assertEqual(403, out.status)
        self.assertIsNone(out.claim)
        self.assertIsNone(out.report)

    def test_an_unreadable_effort_block_is_refused_rather_than_dropped(self):
        # The other way round from loopback, and on purpose. A local request
        # has figures worth keeping even when the claim is junk; a remote one
        # has nothing else in it, so there is nothing to protect by
        # answering 200, and saying so plainly is what makes a phone with a
        # bug in it visible rather than silently uncounted.
        for broken in ({}, {"worked_ms": 5}, {"session_start_wall_ms": "soon"},
                       "not a block", 7, None):
            with self.subTest(effort=broken):
                out = self._post({"effort": broken})
                self.assertEqual(403, out.status)
                self.assertIsNone(out.claim)

    def test_the_claim_is_stamped_here_as_it_is_from_loopback(self):
        out = self._post(
            {"effort": {"session_start_wall_ms": 1000, "worked_ms": 1,
                        "received_wall_ms": 999_999_999}},
            now=777_000,
        )
        self.assertEqual(777_000, out.claim.received_wall_ms)

    def test_a_claim_for_another_session_is_taken_and_decided_later(self):
        # Not refused here. Whether a claim is about the running session is
        # combine()'s question, and it has the session start and the time to
        # answer it with; this only has the body.
        out = self._post(self._claim(start=999_999))
        self.assertEqual(200, out.status)
        self.assertEqual(999_999, out.claim.session_start_wall_ms)

    def test_another_verb_is_not_allowed(self):
        out = self._post(self._claim(), method="GET")
        self.assertEqual(405, out.status)
        self.assertIsNone(out.claim)

    def test_handle_still_only_hands_the_claim_back(self):
        out = self._post(self._claim(worked_ms=10 * 60_000))
        self.assertIsNone(out.start)
        self.assertFalse(out.stop)
        self.assertIsNone(out.tabs)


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
                      self.state, now, 0, None, "secret", report=self.report).payload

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
                         self.state, 10_000, 0, None, "secret").payload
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


class SendingTheChart(unittest.TestCase):
    """
    Tests for HistoryReporter.

    The throttle is the base class's and is already tested above, so what is
    left is what this one chooses to send: day totals rather than records,
    the goal alongside them, and no timestamp.
    """

    DAY_MS = 86_400_000
    HOUR = 3_600_000
    NOW = 1_700_000_000_000

    def setUp(self):
        self.sent = []
        self.reporter = HistoryReporter(
            send=lambda url, payload: self.sent.append((url, payload)),
            in_background=False,
        )

    def today(self):
        return self.NOW - self.NOW % self.DAY_MS

    def records(self, *hours):
        starts = window(self.today(), len(hours))
        return [
            Record(start_wall_ms=start + self.HOUR, worked_ms=int(h * self.HOUR),
                   watched_ms=int(h * self.HOUR) + 60_000)
            for start, h in zip(starts, hours)
            if h > 0
        ]

    def send(self, *hours, daily_minutes=360, days=None):
        # A reporter of its own each time. The throttle is the base class's
        # and is tested above; sharing one here made the second send in a
        # test silently do nothing and the assertion read the first payload
        # back, which looked like the goal not travelling.
        reporter = HistoryReporter(
            send=lambda url, payload: self.sent.append((url, payload)),
            in_background=False,
        )
        starts = window(self.today(), len(hours))
        sent = reporter.report(
            now_wall_ms=self.NOW,
            today_start_wall_ms=self.today(),
            records=self.records(*hours),
            daily_minutes=daily_minutes,
            day_starts=starts if days is None else days,
        )
        self.assertTrue(sent, "the reporter did not send")
        return self.sent[-1][1]

    def test_it_goes_to_the_history_path_and_not_the_progress_one(self):
        self.send(6, 3)
        self.assertEqual(HISTORY_URL, self.sent[-1][0])

    def test_it_sends_day_totals_rather_than_the_records(self):
        payload = self.send(6, 0, 3)
        self.assertEqual(3, len(payload["days"]))
        self.assertEqual(
            [6 * self.HOUR, 0, 3 * self.HOUR],
            [day["worked_ms"] for day in payload["days"]],
        )
        # No task breakdown: the chart does not draw one, so sending it would
        # be sending every session's split so the phone could ignore it.
        for day in payload["days"]:
            self.assertNotIn("by_task", day)
            self.assertNotIn("task", day)

    def test_a_day_with_no_work_is_sent_as_zero_and_not_left_out(self):
        # Otherwise the phone closes the gap and the streak it counts is a
        # lie. The same rule as the chart itself, enforced on the wire.
        payload = self.send(6, 0, 0, 6)
        self.assertEqual(4, len(payload["days"]))
        self.assertEqual([6 * self.HOUR, 0, 0, 6 * self.HOUR],
                         [d["worked_ms"] for d in payload["days"]])

    def test_the_goal_travels_with_the_days(self):
        self.assertEqual(360, self.send(6)["daily_minutes"])
        self.assertEqual(480, self.send(6, daily_minutes=480)["daily_minutes"])

    def test_it_sends_no_timestamp_so_a_wrong_clock_cannot_look_fresh(self):
        # The daemon stamps it on arrival, exactly as it does for the
        # figures. A timer whose clock is wrong must not be able to make its
        # chart look permanently current.
        self.assertNotIn("reported_wall_ms", self.send(6))

    def test_watched_time_travels_too(self):
        payload = self.send(2)
        self.assertEqual(2 * self.HOUR + 60_000, payload["days"][0]["watched_ms"])

    def test_it_asks_for_thirty_days_by_default(self):
        reporter = HistoryReporter(
            send=lambda url, payload: self.sent.append((url, payload)),
            in_background=False,
        )
        reporter.report(
            now_wall_ms=self.NOW,
            today_start_wall_ms=self.today(),
            records=[],
            daily_minutes=360,
        )
        self.assertEqual(MONTH_DAYS, len(self.sent[-1][1]["days"]))

    def test_the_last_day_it_sends_is_today(self):
        reporter = HistoryReporter(
            send=lambda url, payload: self.sent.append((url, payload)),
            in_background=False,
        )
        reporter.report(
            now_wall_ms=self.NOW,
            today_start_wall_ms=self.today(),
            records=[],
            daily_minutes=360,
        )
        days = self.sent[-1][1]["days"]
        self.assertEqual(self.today(), days[-1]["day_start_wall_ms"])

    def test_it_is_throttled_more_slowly_than_the_figures(self):
        # The chart changes once a day. Sending it as often as the figures
        # would be thirty days of totals four times a minute.
        self.assertGreater(HISTORY_EVERY_MS, REPORT_EVERY_MS)

    def test_a_second_call_inside_the_interval_sends_nothing(self):
        self.assertTrue(
            self.reporter.report(self.NOW, self.today(), [], 360)
        )
        self.assertFalse(
            self.reporter.report(self.NOW + 1_000, self.today(), [], 360)
        )
        self.assertEqual(1, len(self.sent))

    def test_a_failed_send_is_dropped_and_noted_rather_than_raised(self):
        def explode(url, payload):
            raise OSError("daemon is restarting")

        reporter = HistoryReporter(send=explode, in_background=False)
        reporter.report(self.NOW, self.today(), [], 360)
        self.assertIn("restarting", reporter.note)

    def test_what_it_sends_is_what_the_daemon_can_read_back(self):
        # The one test that crosses the wire format. A payload this reporter
        # builds has to be one HistoryReport.from_dict accepts, or the whole
        # path is two halves that each look right.
        payload = self.send(6, 0, 3)
        report = HistoryReport.from_dict(payload, self.NOW)
        self.assertIsNotNone(report)
        self.assertEqual(3, len(report.days))
        self.assertEqual(360, report.daily_minutes)
        # No timestamp was sent, so the daemon stamped it with now.
        self.assertEqual(self.NOW, report.reported_wall_ms)
        self.assertTrue(report.fresh(self.NOW))


class TheEffortBlockOnTheWire(unittest.TestCase):
    """
    What the daemon says about the clock, and what it deliberately does not.

    This is the number a paired phone now derives every phase from, so the
    cases worth having are the ones where saying the wrong thing would make
    the phone unblock early. There is exactly one: telling it zero when the
    truth is "I have not kept a clock for this session". Zero is a real
    position, the beginning of the plan, and a phone that read it that way
    would restart a session the laptop was nearly through.
    """

    NOW = 1_700_000_000_000

    def setUp(self):
        self.state = StoredState(
            session=Session(FocusSettings(), SessionStart(wall_ms=self.NOW - 600_000, boot_ms=0)),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"),), daily_minutes=360),
        )

    def clock(self, **fields):
        from focus.core.effort import EffectiveClock

        fields.setdefault("effective_ms", 120_000)
        fields.setdefault("focus_wall_ms", 600_000)
        fields.setdefault("updated_wall_ms", self.NOW)
        fields.setdefault("moved_wall_ms", self.NOW)
        return EffectiveClock(
            session_start_wall_ms=self.state.session.start.wall_ms, **fields
        )

    def payload(self, clock=None):
        return handle(
            Request("GET", "/session", client="127.0.0.1"),
            self.state, self.NOW, 0, clock, "secret",
        ).payload

    def test_the_clock_travels(self):
        effort = self.payload(self.clock())["effort"]
        self.assertEqual(120_000, effort["effective_ms"])
        self.assertEqual(600_000, effort["focus_wall_ms"])
        self.assertEqual(self.NOW, effort["updated_wall_ms"])
        self.assertEqual(self.NOW, effort["moved_wall_ms"])

    def test_and_says_whether_it_is_waiting_on_you(self):
        self.assertTrue(self.payload(self.clock())["effort"]["stalled"])
        resting = self.clock(effective_ms=25 * MINUTE_MS + 1_000)
        self.assertFalse(self.payload(resting)["effort"]["stalled"])

    def test_no_clock_sends_null_rather_than_zeroes(self):
        # The distinction the phone acts on. Null is "nothing has been said";
        # a block of zeroes would be "you are at the beginning", and for a
        # session that is nearly over those are opposite instructions.
        self.assertIsNone(self.payload(None)["effort"])

    def test_the_phase_is_derived_from_the_same_clock_it_sends(self):
        # One fact, one place. A payload naming a phase the clock was not in
        # would be the two halves of this answer disagreeing on the wire.
        clock = self.clock(effective_ms=26 * MINUTE_MS)
        payload = self.payload(clock)
        self.assertEqual(payload["effort"]["effective_ms"], 26 * MINUTE_MS)
        self.assertEqual("short_break", payload["phase"]["kind"])

    def test_what_the_daemon_keeps_to_itself(self):
        # The credited total and the bank are its own accounting. A device
        # that could see them could reason about what it may spend, and
        # spending is not its decision.
        effort = self.payload(self.clock(credited_total_ms=999))["effort"]
        self.assertNotIn("credited_total_ms", effort)
        self.assertNotIn("bank_ms", effort)

    def test_no_session_sends_no_effort_block_at_all(self):
        answer = handle(
            Request("GET", "/session", client="127.0.0.1"),
            None, self.NOW, 0, None, "secret",
        ).payload
        self.assertNotIn("effort", answer)

    def test_the_protocol_moved_with_it(self):
        # remaining_ms kept its name and changed what it counts, so an older
        # phone reading it as time would unblock early. Both halves have to
        # be installed together, and the number is how that is enforced.
        from focus.core.api import PROTOCOL

        self.assertEqual(2, PROTOCOL)
