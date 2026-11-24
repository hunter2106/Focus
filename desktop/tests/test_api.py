"""
Tests for the session API's decisions.

The interesting failure modes of a network API are all decisions rather than
I/O: letting an unauthenticated caller read the session, comparing tokens in a
way that leaks how much of a guess was right, or letting a POST replace a
running session and so end it early without the password that is meant to be
required. Each of those is a value here.
"""

import json
import unittest

from focus.core.allowlist import Allowlist
from focus.core.api import (
    OPEN_PATHS,
    PROTOCOL,
    Request,
    handle,
    parse_start,
    session_payload,
    token_matches,
)
from focus.core.plan import MINUTE_MS, FocusSettings, PhaseKind, Session, SessionStart
from focus.core.state import StoredState

TOKEN = "a-real-token-value"
NOW = 1_700_000_000_000
BOOT = 900_000


def running(elapsed_ms=60_000, settings=None, task="DSA", freeze=("discord",)):
    return StoredState(
        session=Session(
            settings or FocusSettings(),
            SessionStart(wall_ms=NOW - elapsed_ms, boot_ms=BOOT - elapsed_ms),
        ),
        allowlist=Allowlist(task=task, domains=("leetcode.com",), freeze=freeze),
    )


def ask(method, path, token=TOKEN, body=b"", state=None):
    return handle(Request(method, path, token, body), state, NOW, BOOT, TOKEN)


class ComparingTokens(unittest.TestCase):
    def test_the_right_token_matches(self):
        self.assertTrue(token_matches(TOKEN, TOKEN))

    def test_a_wrong_token_does_not(self):
        self.assertFalse(token_matches("wrong", TOKEN))

    def test_a_prefix_of_the_right_token_does_not(self):
        self.assertFalse(token_matches(TOKEN[:-1], TOKEN))

    def test_nothing_presented_never_matches(self):
        for presented in (None, ""):
            with self.subTest(presented=presented):
                self.assertFalse(token_matches(presented, TOKEN))

    def test_an_empty_expected_token_matches_nothing_at_all(self):
        # Otherwise a daemon that failed to generate a token would end up
        # accepting every caller rather than refusing them.
        for presented in (None, "", "anything"):
            with self.subTest(presented=presented):
                self.assertFalse(token_matches(presented, ""))


class Authentication(unittest.TestCase):
    def test_health_needs_no_token(self):
        outcome = handle(Request("GET", "/health"), None, NOW, BOOT, TOKEN)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload, {"service": "focus", "protocol": PROTOCOL})

    def test_health_is_the_only_open_path(self):
        self.assertEqual(OPEN_PATHS, ("/health",))

    def test_health_says_nothing_about_you_or_your_work(self):
        outcome = handle(Request("GET", "/health"), running(), NOW, BOOT, TOKEN)
        text = json.dumps(outcome.payload)
        self.assertNotIn("DSA", text)
        self.assertNotIn("discord", text)
        self.assertNotIn("leetcode", text)

    def test_everything_else_refuses_without_a_token(self):
        for method, path in (("GET", "/session"), ("POST", "/session"), ("GET", "/anything")):
            outcome = handle(Request(method, path), running(), NOW, BOOT, TOKEN)
            with self.subTest(method=method, path=path):
                self.assertEqual(outcome.status, 401)

    def test_an_unauthenticated_caller_cannot_tell_which_paths_exist(self):
        # With routing checked first, 404 against 401 maps the whole API
        # without ever holding a token.
        real = handle(Request("GET", "/session"), None, NOW, BOOT, TOKEN)
        fake = handle(Request("GET", "/no-such-thing"), None, NOW, BOOT, TOKEN)
        self.assertEqual(real.status, fake.status)
        self.assertEqual(real.payload, fake.payload)

    def test_a_wrong_token_is_refused_like_no_token(self):
        self.assertEqual(ask("GET", "/session", token="nope", state=running()).status, 401)


class Routing(unittest.TestCase):
    def test_an_unknown_path_with_a_valid_token_is_not_found(self):
        self.assertEqual(ask("GET", "/elsewhere").status, 404)

    def test_a_trailing_slash_is_the_same_path(self):
        self.assertEqual(ask("GET", "/session/", state=running()).status, 200)

    def test_a_query_string_is_ignored(self):
        self.assertEqual(ask("GET", "/session?since=5", state=running()).status, 200)

    def test_there_is_no_way_to_end_a_session_over_the_network(self):
        # The barrier the whole design rests on. A phone on the same wifi must
        # not be a route around sudo.
        for method in ("DELETE", "PUT", "PATCH"):
            outcome = ask(method, "/session", state=running())
            with self.subTest(method=method):
                self.assertEqual(outcome.status, 405)
                self.assertEqual(outcome.payload["allowed"], ["GET", "POST"])
                self.assertIn("needs root", outcome.payload["note"])
                self.assertIsNone(outcome.start)

    def test_health_only_answers_get(self):
        self.assertEqual(handle(Request("POST", "/health"), None, NOW, BOOT, TOKEN).status, 405)


class ReadingTheSession(unittest.TestCase):
    def test_with_no_session_it_says_so_plainly(self):
        outcome = ask("GET", "/session")
        self.assertEqual(outcome.status, 200)
        self.assertIsNone(outcome.payload["session"])
        self.assertIsNone(outcome.payload["phase"])

    def test_a_running_session_comes_back_with_its_phase(self):
        outcome = ask("GET", "/session", state=running())
        self.assertEqual(outcome.payload["phase"]["kind"], PhaseKind.FOCUS.value)
        self.assertEqual(outcome.payload["phase"]["index"], 1)
        self.assertEqual(outcome.payload["phase"]["total"], 7)
        self.assertEqual(outcome.payload["phase"]["remaining_ms"], 24 * MINUTE_MS)
        self.assertTrue(outcome.payload["phase"]["is_focus"])

    def test_only_the_wall_clock_crosses_the_wire(self):
        # Boot time is local and unrelated between devices. The receiver
        # rebuilds its own with adopt(), so sending ours would be meaningless
        # there and an invitation to use it.
        outcome = ask("GET", "/session", state=running())
        text = json.dumps(outcome.payload)
        self.assertIn("start_wall_ms", text)
        self.assertNotIn("boot", text)

    def test_the_allowlist_travels_so_the_phone_knows_what_is_blocked(self):
        outcome = ask("GET", "/session", state=running())
        self.assertEqual(outcome.payload["allowlist"]["task"], "DSA")
        self.assertEqual(outcome.payload["allowlist"]["freeze"], ["discord"])

    def test_a_finished_session_has_no_phase(self):
        total = FocusSettings().build_plan().total_ms
        outcome = ask("GET", "/session", state=running(elapsed_ms=total + 1000))
        self.assertEqual(outcome.status, 200)
        self.assertIsNone(outcome.payload["phase"])
        self.assertIsNotNone(outcome.payload["session"])

    def test_reading_never_starts_anything(self):
        self.assertIsNone(ask("GET", "/session", state=running()).start)
        self.assertIsNone(ask("GET", "/session").start)

    def test_the_payload_declares_its_protocol(self):
        self.assertEqual(session_payload(None, NOW, BOOT)["protocol"], PROTOCOL)


class StartingASession(unittest.TestCase):
    def test_a_valid_request_asks_for_a_session_to_be_started(self):
        body = json.dumps({
            "settings": {"focus_minutes": 50, "sets": 2},
            "allowlist": {"task": "writing", "freeze": ["slack"]},
        }).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.status, 200)
        self.assertIsNotNone(outcome.start)
        self.assertEqual(outcome.start.session.settings.focus_minutes, 50)
        self.assertEqual(outcome.start.session.settings.sets, 2)
        self.assertEqual(outcome.start.allowlist.freeze, ("slack",))

    def test_the_session_starts_now_rather_than_whenever_the_caller_thinks(self):
        # A caller choosing its own start time could backdate a session into
        # its final phase and so skip it.
        outcome = ask("POST", "/session", body=b'{"start_wall_ms": 0}')
        self.assertEqual(outcome.start.session.start.wall_ms, NOW)
        self.assertEqual(outcome.start.session.start.boot_ms, BOOT)

    def test_an_empty_body_starts_a_default_session(self):
        outcome = ask("POST", "/session", body=b"")
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.start.session.settings, FocusSettings())

    def test_a_session_already_running_is_refused_rather_than_replaced(self):
        # Replacing it with a plan whose first phase is a break would end the
        # running one early, without the password that is supposed to be
        # needed. This is the same refusal the command line gives.
        outcome = ask("POST", "/session", body=b"{}", state=running())
        self.assertEqual(outcome.status, 409)
        self.assertIsNone(outcome.start)
        self.assertEqual(outcome.payload["phase"]["index"], 1)

    def test_a_finished_session_does_not_block_a_new_one(self):
        total = FocusSettings().build_plan().total_ms
        outcome = ask("POST", "/session", body=b"{}", state=running(elapsed_ms=total + 1))
        self.assertEqual(outcome.status, 200)
        self.assertIsNotNone(outcome.start)

    def test_nonsense_is_refused_without_starting_anything(self):
        for body in (b"not json", b"[]", b'"a string"', b"123", b'{"settings": 5}',
                     b'{"allowlist": "x"}'):
            outcome = ask("POST", "/session", body=body)
            with self.subTest(body=body):
                self.assertEqual(outcome.status, 400)
                self.assertIsNone(outcome.start)

    def test_settings_out_of_range_are_clamped_rather_than_refused(self):
        outcome = ask("POST", "/session", body=b'{"settings": {"focus_minutes": 9999}}')
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.start.session.settings.focus_minutes, 180)

    def test_parse_start_reads_nothing_from_an_unreadable_body(self):
        self.assertIsNone(parse_start(b"{", NOW, BOOT))
        self.assertIsNone(parse_start(b"[1,2]", NOW, BOOT))


if __name__ == "__main__":
    unittest.main()


class ReadingFromThisMachine(unittest.TestCase):
    """
    The loopback exemption, which sounds like a hole and is not.

    /etc/focus/session.json is world readable, so anything already running on
    this machine can read the session without asking. A token on a loopback
    GET would protect nothing while forcing the browser extension through a
    pairing step for information it could simply have opened. Writing is the
    opposite: nothing local can write that file, since root owns it, so the
    token there is the whole protection.
    """

    def test_an_ipv4_mapped_address_is_still_loopback(self):
        # The daemon serves both families on one socket, so a local IPv4
        # client arrives as ::ffff:127.0.0.1. Reading that as remote would
        # send the extension through pairing for nothing.
        from focus.core.api import is_loopback

        for address in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "[::1]", "127.0.0.5"):
            with self.subTest(address=address):
                self.assertTrue(is_loopback(address))

    def test_a_real_address_is_not_loopback(self):
        from focus.core.api import is_loopback

        for address in ("192.168.1.26", "::ffff:192.168.1.26", "2401:4900::1", "", "nonsense"):
            with self.subTest(address=address):
                self.assertFalse(is_loopback(address))

    def test_reading_from_loopback_needs_no_token(self):
        from focus.core.api import needs_token

        self.assertFalse(needs_token("GET", "/session", from_loopback=True))

    def test_reading_from_anywhere_else_does(self):
        from focus.core.api import needs_token

        self.assertTrue(needs_token("GET", "/session", from_loopback=False))

    def test_writing_needs_the_token_even_from_loopback(self):
        # A local process cannot write the session file itself, so this is a
        # capability the token genuinely grants rather than one it duplicates.
        from focus.core.api import needs_token

        self.assertTrue(needs_token("POST", "/session", from_loopback=True))

    def test_the_extension_can_read_the_session_with_no_token_at_all(self):
        request = Request("GET", "/session", token=None, client="127.0.0.1")
        outcome = handle(request, running(), NOW, BOOT, TOKEN)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload["allowlist"]["task"], "DSA")

    def test_the_same_request_from_the_network_is_refused(self):
        request = Request("GET", "/session", token=None, client="192.168.1.26")
        self.assertEqual(handle(request, running(), NOW, BOOT, TOKEN).status, 401)

    def test_a_request_with_no_client_address_is_treated_as_remote(self):
        # Failing closed: an unknown origin is not this machine.
        self.assertEqual(ask("GET", "/session", token=None, state=running()).status, 401)

    def test_loopback_cannot_start_a_session_without_the_token(self):
        request = Request("POST", "/session", token=None, body=b"{}", client="127.0.0.1")
        outcome = handle(request, None, NOW, BOOT, TOKEN)
        self.assertEqual(outcome.status, 401)
        self.assertIsNone(outcome.start)

    def test_loopback_cannot_reach_an_unknown_path_without_the_token(self):
        request = Request("GET", "/secrets", token=None, client="127.0.0.1")
        self.assertEqual(handle(request, None, NOW, BOOT, TOKEN).status, 401)
