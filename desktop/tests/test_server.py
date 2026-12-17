"""
Tests for the server, which is the part that performs rather than decides.

core/api.py has the decisions and its own tests. What is left here is the
thin layer that reads a request, hands it over and does the one thing it may
be told to do, plus the race that layer exists to prevent: two requests
arriving together, both seeing no session running, and both starting one.
"""

import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from focus.claims import LOCAL, REMOTE, ClaimBox
from focus.core.api import Request
from focus.server import TOKEN_HEADER, SessionServer, now_wall_ms
from focus.core.unlock import Grant
from focus.store import DeviceStore, SessionStore, TokenStore, UnlockStore


class Harness(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = pathlib.Path(directory.name)
        self.sessions = SessionStore(box / "session.json")
        self.tokens = TokenStore(box / "token")
        self.token = self.tokens.ensure()
        self.logged = []
        self.claims = ClaimBox()
        # Its own file, like every other store here. Left to the default
        # this would read /etc/focus/unlock.json, and a test that passes
        # because the developer happens to have no window unlocked is a test
        # that goes red the afternoon they do.
        self.unlocks = UnlockStore(box / "unlock.json")
        # And its own device list, for the same reason: the default is a
        # root owned file in /etc, so a test without this either cannot
        # write it or writes the developer's real one.
        self.devices = DeviceStore(box / "devices.json")
        self.server = SessionServer(
            self.sessions, self.tokens, host="127.0.0.1", port=0,
            log=self.logged.append, claims=self.claims, unlocks=self.unlocks,
            devices=self.devices,
        )


NONCE = "0123456789abcdef0123"


class AskingForAWindow(Harness):
    """
    The route that grants nothing.

    Every test here is really the same assertion from a different angle: a
    request reaching this daemon must not be able to weaken the blocking. The
    only thing that can is a root command a person answered a prompt for, and
    no route reaches it.
    """

    def test_asking_is_accepted_and_unlocks_nothing(self):
        status, payload = self.server.respond_to(
            Request("POST", "/unlock", body=b'{"nonce": "%s"}' % NONCE.encode(),
                    client="127.0.0.1")
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["granted"])
        self.assertIsNone(self.unlocks.load())
        self.assertFalse(self.unlocks.path.exists())

    def test_the_ask_shows_up_for_the_window_to_answer(self):
        self.server.respond_to(
            Request("POST", "/unlock", body=b'{"nonce": "%s"}' % NONCE.encode(),
                    client="127.0.0.1")
        )
        _, payload = self.server.respond_to(
            Request("GET", "/session", self.token, client="127.0.0.1")
        )
        self.assertTrue(payload["unlock"]["asked"])
        self.assertEqual(payload["unlock"]["asked_nonce"], NONCE)
        self.assertEqual(payload["unlock"]["nonce"], "")

    def test_a_phone_may_not_ask_about_a_browser_it_cannot_see(self):
        status, _ = self.server.respond_to(
            Request("POST", "/unlock", self.token,
                    b'{"nonce": "%s"}' % NONCE.encode(), client="192.168.1.9")
        )
        self.assertEqual(status, 403)

    def test_something_that_is_not_a_window_key_is_refused(self):
        for body in (b'{}', b'{"nonce": ""}', b'{"nonce": "nope"}', b'not json'):
            with self.subTest(body=body):
                status, _ = self.server.respond_to(
                    Request("POST", "/unlock", body=body, client="127.0.0.1")
                )
                self.assertEqual(status, 400)

    def test_reading_a_grant_that_is_there(self):
        self.unlocks.save(Grant(nonce=NONCE, granted_wall_ms=7))
        _, payload = self.server.respond_to(
            Request("GET", "/session", self.token, client="127.0.0.1")
        )
        self.assertEqual(payload["unlock"]["nonce"], NONCE)
        self.assertEqual(payload["unlock"]["granted_wall_ms"], 7)


class LockingItAgain(Harness):
    def test_it_needs_no_token_and_removes_the_grant(self):
        self.unlocks.save(Grant(nonce=NONCE))
        status, payload = self.server.respond_to(
            Request("POST", "/lock", client="127.0.0.1")
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["locked"])
        self.assertIsNone(self.unlocks.load())

    def test_locking_with_nothing_unlocked_is_fine(self):
        status, _ = self.server.respond_to(Request("POST", "/lock", client="127.0.0.1"))
        self.assertEqual(status, 200)

    def test_it_also_drops_a_request_nobody_answered(self):
        # Otherwise the window would go on offering to unlock something you
        # have just finished locking.
        self.server.respond_to(
            Request("POST", "/unlock", body=b'{"nonce": "%s"}' % NONCE.encode(),
                    client="127.0.0.1")
        )
        self.server.respond_to(Request("POST", "/lock", client="127.0.0.1"))
        _, payload = self.server.respond_to(
            Request("GET", "/session", self.token, client="127.0.0.1")
        )
        self.assertFalse(payload["unlock"]["asked"])

    def test_a_phone_may_not_lock_this_machines_browser(self):
        status, _ = self.server.respond_to(
            Request("POST", "/lock", self.token, client="192.168.1.9")
        )
        self.assertEqual(status, 403)


class RespondingWithoutASocket(Harness):
    def test_health_needs_no_token(self):
        status, payload = self.server.respond_to(Request("GET", "/health"))
        self.assertEqual(status, 200)
        self.assertEqual(payload["service"], "focus")

    def test_the_session_needs_one(self):
        status, _ = self.server.respond_to(Request("GET", "/session"))
        self.assertEqual(status, 401)

    def test_starting_a_session_writes_it_to_the_store(self):
        status, _ = self.server.respond_to(
            Request("POST", "/session", self.token, b'{"allowlist": {"task": "writing"}}')
        )
        self.assertEqual(status, 200)
        stored = self.sessions.load()
        self.assertIsNotNone(stored)
        self.assertEqual(stored.allowlist.task, "writing")

    def test_reading_writes_nothing(self):
        self.server.respond_to(Request("GET", "/session", self.token))
        self.assertIsNone(self.sessions.load())

    def test_a_refused_request_writes_nothing(self):
        self.server.respond_to(Request("POST", "/session", "wrong", b"{}"))
        self.server.respond_to(Request("POST", "/session", self.token, b"not json"))
        self.assertIsNone(self.sessions.load())

    def test_the_token_is_read_fresh_rather_than_remembered(self):
        # So rotating it by replacing the file takes effect without a restart.
        self.tokens.path.write_text("a-different-token\n")
        self.assertEqual(self.server.respond_to(Request("GET", "/session", self.token))[0], 401)
        self.assertEqual(
            self.server.respond_to(Request("GET", "/session", "a-different-token"))[0], 200
        )

    def test_starting_a_session_is_logged_without_the_token(self):
        self.server.respond_to(
            Request("POST", "/session", self.token, b'{"allowlist": {"task": "writing"}}')
        )
        joined = "\n".join(self.logged)
        self.assertIn("started a session over the network", joined)
        self.assertNotIn(self.token, joined)


class PairingWithACode(Harness):
    """
    The window lives in the server, which is the part core/pairing.py
    cannot be asked about: the rules are values, and this is whether the
    thing holding them hands the token over once and once only.
    """

    def open_one(self, code="481902"):
        return self.server.respond_to(
            Request("POST", "/pair/open", None, json.dumps({"code": code}).encode(),
                    client="127.0.0.1")
        )

    def offer(self, code, client="192.168.1.26"):
        return self.server.respond_to(
            Request("POST", "/pair", None, json.dumps({"code": code}).encode(), client)
        )

    def test_a_code_from_the_pc_buys_the_token_from_the_phone(self):
        status, payload = self.open_one()
        self.assertEqual(status, 200)
        self.assertEqual(payload["code"], "481902")

        status, payload = self.offer("481902")
        self.assertEqual(status, 200)
        # Its own key, not the shared one, so forgetting this phone later
        # is forgetting this phone.
        self.assertNotEqual(payload["token"], self.token)
        self.assertEqual(len(self.devices.load()), 1)
        self.assertEqual(self.devices.load()[0].token, payload["token"])

    def test_the_same_code_does_not_work_twice(self):
        # The one that matters most: a code read off somebody's screen is
        # worth nothing once the phone it was meant for has used it.
        self.open_one()
        self.assertEqual(self.offer("481902")[0], 200)
        status, payload = self.offer("481902")
        self.assertEqual(status, 403)
        self.assertNotIn("token", payload)

    def test_no_window_means_no_token_however_right_the_code_is(self):
        status, payload = self.offer("481902")
        self.assertEqual(status, 403)
        self.assertNotIn("token", payload)

    def test_five_wrong_guesses_shut_the_window_on_the_right_one(self):
        self.open_one()
        for _ in range(5):
            self.assertEqual(self.offer("000000")[0], 403)
        status, payload = self.offer("481902")
        self.assertEqual(status, 403)
        self.assertNotIn("token", payload)

    def test_a_guess_from_off_the_network_costs_nobody_anything(self):
        self.open_one()
        for _ in range(20):
            self.assertEqual(self.offer("000000", client="relay")[0], 403)
        # The window is still there, with its tries intact.
        self.assertEqual(self.offer("481902")[0], 200)

    def test_the_window_is_not_opened_from_the_network(self):
        status, _ = self.server.respond_to(
            Request("POST", "/pair/open", None, b'{"code": "481902"}', "192.168.1.26")
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.offer("481902")[0], 403, "a window was opened anyway")


class TheRaceTheLockExistsFor(Harness):
    def test_two_simultaneous_starts_produce_one_session(self):
        # Both decide there is no session running, because the decision is
        # made outside the lock. The second must then lose, under it.
        results = []
        barrier = threading.Barrier(2)

        def start():
            barrier.wait()
            results.append(
                self.server.respond_to(Request("POST", "/session", self.token, b"{}"))[0]
            )

        threads = [threading.Thread(target=start) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertEqual(sorted(results), [200, 409])
        self.assertIsNotNone(self.sessions.load())

    def test_a_second_start_after_the_first_is_refused(self):
        self.assertEqual(
            self.server.respond_to(Request("POST", "/session", self.token, b"{}"))[0], 200
        )
        self.assertEqual(
            self.server.respond_to(Request("POST", "/session", self.token, b"{}"))[0], 409
        )


class OverRealHttp(Harness):
    def setUp(self):
        super().setUp()
        self.port = self.server.start()
        self.addCleanup(self.server.stop)

    def _call(self, method, path, body=None, token=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
        )
        if token:
            request.add_header(TOKEN_HEADER, token)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_it_binds_a_port_and_reports_which(self):
        self.assertGreater(self.port, 0)

    def test_health_over_the_wire(self):
        self.assertEqual(self._call("GET", "/health")[0], 200)

    def test_a_bearer_header_works_as_well_as_the_custom_one(self):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/session")
        request.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 200)

    def test_a_session_can_be_started_and_read_back(self):
        status, _ = self._call("POST", "/session", {"allowlist": {"task": "over the wire"}},
                               token=self.token)
        self.assertEqual(status, 200)
        status, payload = self._call("GET", "/session", token=self.token)
        self.assertEqual(payload["allowlist"]["task"], "over the wire")
        self.assertTrue(payload["phase"]["is_focus"])

    def test_it_can_be_ended_over_the_wire(self):
        # The whole of stopping is clearing the file, so this is the test
        # that matters: not the status, the session actually being gone. The
        # daemon releases whatever it was holding on its next tick, the same
        # way it does for sudo focusctl stop.
        self._call("POST", "/session", {}, token=self.token)
        self.assertIsNotNone(self.sessions.load())

        status, payload = self._call("DELETE", "/session", token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(payload["ended"])
        self.assertIsNone(self.sessions.load())

    def test_ending_it_over_the_wire_needs_the_token(self):
        # The negative control for the one above. Without this, the test
        # proving a phone can stop a session would equally pass if anything
        # on the network could.
        self._call("POST", "/session", {}, token=self.token)
        status, _ = self._call("DELETE", "/session")
        self.assertEqual(status, 401)
        self.assertIsNotNone(self.sessions.load())

    def test_ending_one_that_is_not_there_is_not_an_error(self):
        status, payload = self._call("DELETE", "/session", token=self.token)
        self.assertEqual(status, 200)
        self.assertFalse(payload["ended"])

    def test_a_session_started_over_the_wire_keeps_its_tasks(self):
        # A phone started session used to arrive with no task list, so the
        # bars on both devices read "no tasks set" until the next one started
        # from the PC.
        self._call(
            "POST", "/session",
            {"day": {"daily_minutes": 360, "tasks": [{"name": "Fullstack prep"}]}},
            token=self.token,
        )
        status, payload = self._call("GET", "/session", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual([t["name"] for t in payload["day"]["tasks"]], ["Fullstack prep"])
        self.assertEqual(self.sessions.load().day.daily_minutes, 360)

    def test_a_session_started_over_the_wire_keeps_the_time_it_began(self):
        # End to end, because the whole bug was a few seconds between the
        # phone starting a session and the request arriving: the PC wrote its
        # own clock over the one it was sent, so the plan began again and the
        # phone, adopting the reply, restarted with it.
        began = now_wall_ms() - 7 * 60_000
        status, payload = self._call(
            "POST", "/session", {"start_wall_ms": began}, token=self.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["session"]["start_wall_ms"], began)
        self.assertEqual(self.sessions.load().session.start.wall_ms, began)
        # The start time is kept verbatim, which is the whole of that bug.
        # Where the plan stands is a separate fact now and comes from the
        # effort clock: nothing has reported any, and this server has no
        # daemon beside it writing one, so the phase is at its beginning.
        # The seven minutes are seven minutes of wall clock, and the plan no
        # longer spends itself on those.
        status, payload = self._call("GET", "/session", token=self.token)
        self.assertEqual(payload["phase"]["index"], 1)
        self.assertEqual(payload["phase"]["remaining_ms"], 25 * 60_000)

    def test_a_hundred_routine_requests_leave_one_line_in_the_journal(self):
        """
        The whole of the logging change, over a real socket.

        Not a unit test of the rule, which test_access.py covers: this is the
        test that goes red if anyone puts log_message back. The timer posts
        every fifteen seconds for as long as you are logged in, and the
        journal filled with lines saying that something routine had gone as
        expected. The night the machine locked up hard, the last fourteen
        lines before it died were fourteen successful POSTs.
        """
        before = len(self.logged)
        for _ in range(100):
            status, _ = self._call("GET", "/session", token=self.token)
            self.assertEqual(status, 200)
        said = self.logged[before:]
        self.assertEqual(
            1, len(said), f"expected one line for a new client, got {said!r}"
        )
        self.assertIn("talking to this daemon", said[0])

    def test_a_refused_request_is_never_swallowed(self):
        # The negative control for the one above. Going quiet is only right
        # if the things worth hearing still get through, and a phone with a
        # stale token is the case this has to catch.
        #
        # A POST rather than a GET, because reading the session from
        # loopback is deliberately exempt from the token: anything on this
        # machine can already read the file. Writing needs it everywhere.
        before = len(self.logged)
        self._call("GET", "/session", token=self.token)
        status, _ = self._call("POST", "/session", {}, token="a-wrong-token")
        self.assertEqual(status, 401)
        said = self.logged[before:]
        self.assertTrue(
            any("401" in line for line in said), f"nothing said about it: {said!r}"
        )

    def test_an_oversized_body_is_not_read_into_memory(self):
        status, _ = self._call("POST", "/session", {"filler": "x" * 200_000}, token=self.token)
        # The body is ignored rather than parsed, so it reads as an empty one
        # and starts a default session.
        self.assertEqual(status, 200)

    def test_stopping_twice_is_safe(self):
        self.server.stop()
        self.server.stop()


if __name__ == "__main__":
    unittest.main()


class ServingBothAddressFamilies(unittest.TestCase):
    """
    One socket for IPv4 and IPv6.

    The daemon advertises both an IPv4 and an IPv6 address over mDNS, and a
    phone is as likely to resolve the IPv6 one first. Bound to 0.0.0.0 it
    refused exactly that connection, so the phone found the PC and then could
    not reach it, which looked from the outside like discovery failing.
    """

    def test_a_colon_in_the_host_means_the_ipv6_family(self):
        import socket

        from focus.server import address_family_for

        for host in ("::", "::1", "2401:4900::1"):
            with self.subTest(host=host):
                self.assertEqual(address_family_for(host), socket.AF_INET6)

    def test_anything_else_is_ipv4(self):
        import socket

        from focus.server import address_family_for

        for host in ("0.0.0.0", "127.0.0.1", "192.168.1.28", "localhost"):
            with self.subTest(host=host):
                self.assertEqual(address_family_for(host), socket.AF_INET)

    def test_the_default_host_serves_both(self):
        from focus.server import DEFAULT_HOST

        self.assertEqual(DEFAULT_HOST, "::")

    def test_one_socket_answers_on_both_families(self):
        import socket
        import urllib.error
        import urllib.request

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = pathlib.Path(directory.name)
        tokens = TokenStore(box / "token")
        tokens.ensure()
        server = SessionServer(SessionStore(box / "s.json"), tokens, port=0,
                               devices=DeviceStore(box / "devices.json"),
                               log=lambda _: None,
                               unlocks=UnlockStore(box / "unlock.json"))
        port = server.start()
        self.addCleanup(server.stop)

        self.assertEqual(server._server.address_family, socket.AF_INET6)
        for url in (f"http://127.0.0.1:{port}/health", f"http://[::1]:{port}/health"):
            with self.subTest(url=url):
                with urllib.request.urlopen(url, timeout=10) as response:
                    self.assertEqual(response.status, 200)

    def test_an_explicit_ipv4_host_is_still_honoured(self):
        import socket

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = pathlib.Path(directory.name)
        tokens = TokenStore(box / "token")
        tokens.ensure()
        server = SessionServer(
            SessionStore(box / "s.json"), tokens, host="127.0.0.1", port=0,
            log=lambda _: None, unlocks=UnlockStore(box / "unlock.json"),
            devices=DeviceStore(box / "devices.json"),
        )
        server.start()
        self.addCleanup(server.stop)
        self.assertEqual(server._server.address_family, socket.AF_INET)


class TheServerRemembersWhatWasReported(Harness):
    """
    The glue between the pure handler and what the phone is told.

    handle() decides and the server keeps, which is the shape everything
    else in this file follows. Nothing tested the keeping, so a server that
    threw every report away passed the whole suite while the phone's bars
    stayed empty for ever.
    """

    def _start_a_session(self):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.core.tasks import Day, Task
        from focus.daemon import now_boot_ms, now_wall_ms

        self.sessions.save(StoredState(
            session=Session(FocusSettings(focus_minutes=180),
                            SessionStart(wall_ms=now_wall_ms(), boot_ms=now_boot_ms())),
            allowlist=Allowlist(task="x"),
            day=Day(tasks=(Task("prep"),), daily_minutes=360),
        ))

    def _report(self, worked_ms=60_000, by_task=None):
        import json

        from focus.tracking import day_start_wall_ms
        from focus.daemon import now_wall_ms

        body = json.dumps({
            "day_start_wall_ms": day_start_wall_ms(now_wall_ms()),
            "worked_ms": worked_ms,
            "by_task": by_task if by_task is not None else {"prep": worked_ms},
        }).encode()
        return self.server.respond_to(
            Request("POST", "/progress", body=body, client="127.0.0.1")
        )

    def test_a_report_is_accepted(self):
        self._start_a_session()
        status, payload = self._report()
        self.assertEqual(status, 200)
        self.assertTrue(payload["accepted"])

    def test_and_comes_back_on_the_next_read(self):
        self._start_a_session()
        self._report(worked_ms=90_000)
        status, payload = self.server.respond_to(
            Request("GET", "/session", client="127.0.0.1")
        )
        self.assertEqual(status, 200)
        self.assertIsNotNone(payload["progress"], "the server forgot the report")
        self.assertEqual(payload["progress"]["worked_ms"], 90_000)
        self.assertEqual(payload["progress"]["by_task"], {"prep": 90_000})

    def test_a_later_report_replaces_the_earlier_one(self):
        self._start_a_session()
        self._report(worked_ms=60_000)
        self._report(worked_ms=120_000)
        _, payload = self.server.respond_to(
            Request("GET", "/session", client="127.0.0.1")
        )
        self.assertEqual(payload["progress"]["worked_ms"], 120_000)

    def test_nothing_reported_yet_reads_as_nothing(self):
        self._start_a_session()
        _, payload = self.server.respond_to(
            Request("GET", "/session", client="127.0.0.1")
        )
        self.assertIsNone(payload["progress"])

    def test_a_refused_report_does_not_erase_what_was_known(self):
        self._start_a_session()
        self._report(worked_ms=60_000)
        self.server.respond_to(
            Request("POST", "/progress", body=b"junk", client="127.0.0.1")
        )
        _, payload = self.server.respond_to(
            Request("GET", "/session", client="127.0.0.1")
        )
        self.assertEqual(payload["progress"]["worked_ms"], 60_000)


class TheClaimGetsFromTheSocketToTheLoop(Harness):
    """
    The only thing the server does with a claim, and the only way one ever
    reaches the clock: it puts it in the box the daemon's loop reads.

    The bucket comes from the socket the request arrived on and never from
    anything in the body. A sender able to name its own bucket could pose as
    several witnesses and raise the maximum combine() takes, which is the one
    figure every clamp in core/effort.py is protecting.
    """

    def _start_a_session(self):
        from focus.core.allowlist import Allowlist
        from focus.core.plan import FocusSettings, Session, SessionStart
        from focus.core.state import StoredState
        from focus.daemon import now_boot_ms

        self.started_at = now_wall_ms()
        self.sessions.save(StoredState(
            session=Session(FocusSettings(focus_minutes=180),
                            SessionStart(wall_ms=self.started_at, boot_ms=now_boot_ms())),
            allowlist=Allowlist(task="x"),
        ))

    def _post(self, worked_ms, client="127.0.0.1", session=None, token=None):
        from focus.tracking import day_start_wall_ms

        body = json.dumps({
            "day_start_wall_ms": day_start_wall_ms(now_wall_ms()),
            "worked_ms": worked_ms,
            "effort": {
                "session_start_wall_ms": self.started_at if session is None else session,
                "worked_ms": worked_ms,
            },
        }).encode()
        return self.server.respond_to(
            Request("POST", "/progress", token=token, body=body, client=client)
        )

    def test_a_claim_from_this_machine_lands_in_the_box(self):
        self._start_a_session()
        status, payload = self._post(42_000)
        self.assertEqual(status, 200)
        self.assertTrue(payload["effort"])
        self.assertEqual(
            [(LOCAL, 42_000)],
            [(LOCAL, claim.worked_ms) for claim in self.claims.all()],
        )

    def test_it_is_stamped_with_when_it_arrived(self):
        self._start_a_session()
        before = now_wall_ms()
        self._post(1_000)
        claim = self.claims.all()[0]
        self.assertGreaterEqual(claim.received_wall_ms, before)
        self.assertTrue(claim.fresh(now_wall_ms()))

    def test_a_later_claim_replaces_the_earlier_one_from_the_same_source(self):
        self._start_a_session()
        self._post(60_000)
        self._post(120_000)
        self.assertEqual([120_000], [c.worked_ms for c in self.claims.all()])

    def test_a_report_with_no_claim_leaves_the_box_empty(self):
        from focus.tracking import day_start_wall_ms

        self._start_a_session()
        body = json.dumps({
            "day_start_wall_ms": day_start_wall_ms(now_wall_ms()),
            "worked_ms": 60_000,
        }).encode()
        status, payload = self.server.respond_to(
            Request("POST", "/progress", body=body, client="127.0.0.1")
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["effort"])
        self.assertEqual((), self.claims.all())

    def test_a_paired_phone_lands_in_the_box(self):
        self._start_a_session()
        status, payload = self._post(60_000, client="192.168.1.28", token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(payload["effort"])
        self.assertEqual([60_000], [claim.worked_ms for claim in self.claims.all()])

    def test_the_two_devices_do_not_overwrite_each_other(self):
        # The whole reason the box is keyed at all, and the only way from
        # out here to see that the key really did come out differently for
        # the two. One bucket would leave whichever reporter spoke last as
        # the only one that counted, rather than whichever saw more of you.
        self._start_a_session()
        self._post(30_000)
        self._post(90_000, client="192.168.1.28", token=self.token)
        self.assertEqual(
            {30_000, 90_000}, {claim.worked_ms for claim in self.claims.all()},
        )

    def test_the_bucket_comes_from_the_socket_and_not_from_the_body(self):
        # A sender that could name its own bucket could pose as several
        # witnesses and raise the maximum combine() takes, which is the one
        # number the whole clamp exists to protect. Three different names in
        # three bodies from one address are still one witness.
        self._start_a_session()
        for pose in ("alpha", "bravo", "delta"):
            body = json.dumps({
                "source": pose,
                "effort": {
                    "session_start_wall_ms": self.started_at,
                    "worked_ms": 60_000,
                    "source": pose,
                },
            }).encode()
            self.server.respond_to(Request(
                "POST", "/progress", token=self.token, body=body,
                client="192.168.1.28",
            ))
        self.assertEqual(1, len(self.claims.all()))

    def test_a_phone_cannot_report_the_days_figures(self):
        from focus.tracking import day_start_wall_ms

        self._start_a_session()
        body = json.dumps({
            "day_start_wall_ms": day_start_wall_ms(now_wall_ms()),
            "worked_ms": 6 * 60 * 60_000,
        }).encode()
        status, _ = self.server.respond_to(Request(
            "POST", "/progress", token=self.token, body=body,
            client="192.168.1.28",
        ))
        self.assertEqual(403, status)
        self.assertEqual((), self.claims.all())

    def test_a_server_built_without_a_box_still_answers(self):
        # A server alone in a test, or one whose daemon runs with no clock:
        # the claim is taken and dropped rather than refused, because
        # answering 500 to a reporter would be a worse way to say "there is
        # nobody to tell".
        alone = SessionServer(self.sessions, self.tokens, host="127.0.0.1", port=0,
                              log=self.logged.append, unlocks=self.unlocks,
                              devices=self.devices)
        self._start_a_session()
        status, payload = alone.respond_to(
            Request("POST", "/progress", body=json.dumps({
                "day_start_wall_ms": 0,
                "worked_ms": 1,
                "effort": {"session_start_wall_ms": self.started_at, "worked_ms": 1},
            }).encode(), client="127.0.0.1")
        )
        self.assertEqual(status, 200)
        self.assertEqual((), self.claims.all())
        self.assertEqual(1, len(alone.claims.all()))

    def test_the_two_buckets_exist_and_are_not_the_same(self):
        self.assertNotEqual(LOCAL, REMOTE)
