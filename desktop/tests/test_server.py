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

from focus.core.api import Request
from focus.server import TOKEN_HEADER, SessionServer
from focus.store import SessionStore, TokenStore


class Harness(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        box = pathlib.Path(directory.name)
        self.sessions = SessionStore(box / "session.json")
        self.tokens = TokenStore(box / "token")
        self.token = self.tokens.ensure()
        self.logged = []
        self.server = SessionServer(
            self.sessions, self.tokens, host="127.0.0.1", port=0, log=self.logged.append
        )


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

    def test_there_is_no_way_to_end_it_over_the_wire(self):
        self._call("POST", "/session", {}, token=self.token)
        status, payload = self._call("DELETE", "/session", token=self.token)
        self.assertEqual(status, 405)
        self.assertIn("needs root", payload["note"])
        self.assertIsNotNone(self.sessions.load())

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
        server = SessionServer(SessionStore(box / "s.json"), tokens, port=0, log=lambda _: None)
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
            SessionStore(box / "s.json"), tokens, host="127.0.0.1", port=0, log=lambda _: None
        )
        server.start()
        self.addCleanup(server.stop)
        self.assertEqual(server._server.address_family, socket.AF_INET)
