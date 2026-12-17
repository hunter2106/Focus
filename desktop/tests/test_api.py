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
from focus.core.pairing import open_window
from focus.core.api import (
    OPEN_PATHS,
    PROTOCOL,
    Request,
    handle,
    parse_start,
    session_payload,
    token_matches,
)
from focus.core.effort import EffectiveClock
from focus.core.plan import MINUTE_MS, FocusSettings, PhaseKind, Session, SessionStart
from focus.core.state import StoredState
from focus.core.tabs import parse_tabs

TOKEN = "a-real-token-value"
HERE = "127.0.0.1"
NOW = 1_700_000_000_000
BOOT = 900_000

#: Effort banked, as the clock the daemon now hands to handle(). The cases
#: here were written when it was time since the start, so the default
#: matches running()'s default elapsed and they go on meaning what they did.
#:
#: A clock rather than a number, because the clock is the only form E
#: travels in: the payload needs the wall time the blocks cost and whether
#: the clock is waiting on you, and passing the number beside it would be
#: one fact in two places.
EFFORT_MS = 60_000


def banked(effective_ms=EFFORT_MS, start_wall_ms=None, **fields):
    """A clock holding this much effort, for a session begun when running() says."""
    return EffectiveClock(
        session_start_wall_ms=(
            NOW - EFFORT_MS if start_wall_ms is None else start_wall_ms
        ),
        effective_ms=effective_ms,
        credited_total_ms=effective_ms,
        updated_wall_ms=NOW,
        updated_boot_ms=BOOT,
        moved_wall_ms=NOW,
        **fields,
    )


EFFORT = banked()


def running(elapsed_ms=60_000, settings=None, task="DSA", freeze=("discord",)):
    return StoredState(
        session=Session(
            settings or FocusSettings(),
            SessionStart(wall_ms=NOW - elapsed_ms, boot_ms=BOOT - elapsed_ms),
        ),
        allowlist=Allowlist(task=task, domains=("leetcode.com",), freeze=freeze),
    )


def ask(method, path, token=TOKEN, body=b"", state=None, clock=EFFORT, relay=""):
    return handle(
        Request(method, path, token, body), state, NOW, BOOT, clock, TOKEN, relay=relay,
    )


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
        outcome = handle(Request("GET", "/health"), None, NOW, BOOT, EFFORT, TOKEN)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload, {"service": "focus", "protocol": PROTOCOL})

    def test_nothing_is_open_that_does_not_have_to_be(self):
        """
        The unauthenticated surface, named in full, so widening it is a
        decision somebody made rather than a line somebody added.

        Three, and each is here for a reason that does not generalise.
        /health says nothing. The two pairing paths are how the token gets
        to a phone in the first place, which is the one request that cannot
        be asked to present it, and neither is open in any other sense:
        opening a window needs to come from the machine itself, and using
        one needs a code somebody at that machine is looking at, within two
        minutes, from this network.
        """
        self.assertEqual(OPEN_PATHS, ("/health", "/pair", "/pair/open"))

    def test_a_phone_on_your_own_wifi_is_on_your_network_over_ipv6_too(self):
        """
        The failure this is here for, found by pairing a real phone.

        On IPv4 "same network" and "private address" are the same question,
        because every home is behind NAT. On IPv6 they are not: the router
        gives every device a globally routable address, so the phone on the
        sofa arrived from 2401:4900:... and a rule that only trusted
        private ranges turned it away. The question is not whether the
        address is private, it is whether it is on this machine's network,
        and only this machine can answer that.
        """
        mine = ("192.168.1.28", "2401:4900:88cd:e5f2:fe29:1fa7:5ce6:6c84")
        window = open_window("481902", NOW)
        outcome = handle(
            Request("POST", "/pair", None, b'{"code": "481902"}',
                    "2401:4900:88cd:e5f2:aaa0:cc9:d12:ed94"),
            None, NOW, BOOT, EFFORT, TOKEN, window=window, mine=mine,
            fresh_token="a-key-of-its-own",
        )
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload["token"], "a-key-of-its-own")

    def test_a_stranger_on_another_prefix_is_still_a_stranger(self):
        # The same ISP, a different home. Sharing the first half of an
        # address is not sharing a network, and a /64 is the smallest thing
        # anybody is given, so it is the honest line to draw.
        mine = ("2401:4900:88cd:e5f2:fe29:1fa7:5ce6:6c84",)
        window = open_window("481902", NOW)
        outcome = handle(
            Request("POST", "/pair", None, b'{"code": "481902"}',
                    "2401:4900:9999:0000:aaa0:cc9:d12:ed94"),
            None, NOW, BOOT, EFFORT, TOKEN, window=window, mine=mine,
        )
        self.assertEqual(outcome.status, 403)
        self.assertNotIn("token", outcome.payload)

    def test_pairing_is_never_reachable_from_outside_this_network(self):
        # The one thing that must not be: it is the path that hands the
        # token out. A call that came through the relay carries "relay"
        # rather than an address, which is not a private one.
        window = open_window("481902", NOW)
        for client in ("relay", "8.8.8.8", ""):
            with self.subTest(client=client):
                outcome = handle(
                    Request("POST", "/pair", None, b'{"code": "481902"}', client),
                    None, NOW, BOOT, EFFORT, TOKEN, window=window,
                )
                self.assertEqual(outcome.status, 403)
                self.assertNotIn("token", outcome.payload)

    def test_a_window_is_only_opened_from_the_machine_itself(self):
        # Being on the wifi is not enough. Otherwise a stranger on it could
        # open windows all day and guess at them.
        outcome = handle(
            Request("POST", "/pair/open", None, b'{"code": "481902"}', "192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(outcome.status, 403)
        self.assertFalse(outcome.sets_window, "a refused open still changed the window")

    def test_the_right_code_from_this_network_hands_the_token_over(self):
        window = open_window("481902", NOW)
        outcome = handle(
            Request("POST", "/pair", None, b'{"code": "481902"}', "192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, window=window,
            fresh_token="a-key-of-its-own",
        )
        self.assertEqual(outcome.status, 200)
        # Never the shared token. A device that came in on a code gets a
        # key of its own, which is what makes forgetting it mean anything.
        self.assertEqual(outcome.payload["token"], "a-key-of-its-own")
        self.assertNotEqual(outcome.payload["token"], TOKEN)
        self.assertEqual(outcome.admits, ("", "a-key-of-its-own"))
        self.assertTrue(outcome.sets_window)
        self.assertIsNone(outcome.window, "the window stayed open behind it")

    def test_a_pc_that_cannot_make_a_key_says_so_rather_than_sharing_its_own(self):
        # The failure that would be quiet and awful: falling back to the
        # shared token would pair the phone with a key that cannot be
        # revoked without unpairing everything.
        window = open_window("481902", NOW)
        outcome = handle(
            Request("POST", "/pair", None, b'{"code": "481902"}', "192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, window=window,
        )
        self.assertEqual(outcome.status, 500)
        self.assertNotIn("token", outcome.payload)

    def test_health_says_nothing_about_you_or_your_work(self):
        outcome = handle(Request("GET", "/health"), running(), NOW, BOOT, EFFORT, TOKEN)
        text = json.dumps(outcome.payload)
        self.assertNotIn("DSA", text)
        self.assertNotIn("discord", text)
        self.assertNotIn("leetcode", text)

    def test_everything_else_refuses_without_a_token(self):
        for method, path in (("GET", "/session"), ("POST", "/session"), ("GET", "/anything")):
            outcome = handle(Request(method, path), running(), NOW, BOOT, EFFORT, TOKEN)
            with self.subTest(method=method, path=path):
                self.assertEqual(outcome.status, 401)

    def test_an_unauthenticated_caller_cannot_tell_which_paths_exist(self):
        # With routing checked first, 404 against 401 maps the whole API
        # without ever holding a token.
        real = handle(Request("GET", "/session"), None, NOW, BOOT, EFFORT, TOKEN)
        fake = handle(Request("GET", "/no-such-thing"), None, NOW, BOOT, EFFORT, TOKEN)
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

    def test_the_only_verbs_on_a_session_are_the_three(self):
        for method in ("PUT", "PATCH", "HEAD"):
            outcome = ask(method, "/session", state=running())
            with self.subTest(method=method):
                self.assertEqual(outcome.status, 405)
                self.assertEqual(outcome.payload["allowed"], ["GET", "POST", "DELETE"])
                self.assertIsNone(outcome.start)
                self.assertFalse(outcome.stop)

    def test_health_only_answers_get(self):
        self.assertEqual(handle(Request("POST", "/health"), None, NOW, BOOT, EFFORT, TOKEN).status, 405)


class EndingASession(unittest.TestCase):
    """
    DELETE, which for most of this project's life deliberately did not exist.

    It exists because the phone's End session button could not work without
    it: the phone ended its own copy, the PC never heard, and the next poll
    adopted the still running session straight back. The tests that used to
    live here asserted the opposite policy and were replaced rather than
    deleted, so the change shows up as a change rather than as a gap.

    What has not changed is the token. Ending still needs one, from loopback
    as much as from the wifi, which is what keeps sudo meaning something for
    anything running as you on this machine.
    """

    def test_a_running_session_is_ended(self):
        outcome = ask("DELETE", "/session", state=running())
        self.assertEqual(outcome.status, 200)
        self.assertTrue(outcome.payload["ended"])
        self.assertTrue(outcome.stop)

    def test_the_answer_is_a_session_payload_saying_there_is_none(self):
        # So the phone reads the reply with the parser it already has.
        outcome = ask("DELETE", "/session", state=running())
        self.assertEqual(outcome.payload["protocol"], PROTOCOL)
        self.assertIsNone(outcome.payload["session"])
        self.assertIsNone(outcome.payload["phase"])

    def test_with_nothing_running_it_says_there_was_nothing_to_end(self):
        outcome = ask("DELETE", "/session", state=None)
        self.assertEqual(outcome.status, 200)
        self.assertFalse(outcome.payload["ended"])
        # Nothing to clear, so the server is not asked to write anything.
        self.assertFalse(outcome.stop)

    def test_a_finished_session_is_still_cleared(self):
        # The file is what makes the daemon hold apps, so a finished session
        # left on disk is not the harmless leftover it looks like. This is
        # what sudo focusctl stop does with one too.
        over = running(elapsed_ms=10 * 60 * 60 * 1000)
        finished = FocusSettings().build_plan().total_ms + 1
        self.assertIsNone(over.session.snapshot(finished))
        outcome = ask("DELETE", "/session", state=over)
        self.assertTrue(outcome.payload["ended"])
        self.assertTrue(outcome.stop)

    def test_ending_twice_is_not_an_error(self):
        first = ask("DELETE", "/session", state=running())
        second = ask("DELETE", "/session", state=None)
        self.assertEqual(first.status, 200)
        self.assertEqual(second.status, 200)

    def test_ending_needs_the_token(self):
        outcome = handle(
            Request("DELETE", "/session", token=None, client="192.168.1.26"),
            running(), NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(outcome.status, 401)
        self.assertFalse(outcome.stop)

    def test_a_wrong_token_cannot_end_it(self):
        outcome = ask("DELETE", "/session", token="nope", state=running())
        self.assertEqual(outcome.status, 401)
        self.assertFalse(outcome.stop)

    def test_ending_from_loopback_still_needs_the_token(self):
        # The one that keeps sudo honest. Reading from loopback is exempt
        # because the session file is world readable anyway; ending is not,
        # because a process running as you cannot write that file and must
        # not be handed a way around it.
        outcome = handle(
            Request("DELETE", "/session", token=None, client="127.0.0.1"),
            running(), NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(outcome.status, 401)
        self.assertFalse(outcome.stop)

    def test_nothing_else_is_ended_by_reading_or_starting(self):
        # The negative control for the one field that now clears the session
        # file. If stop were ever set by a GET or a POST, reading the session
        # would end it.
        for method, body in (("GET", b""), ("POST", b"{}")):
            with self.subTest(method=method):
                self.assertFalse(ask(method, "/session", body=body).stop)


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
        # Finished means the effort is spent, not that the start time is
        # old. A session begun yesterday that was never worked is at its
        # beginning, which is the whole change.
        total = FocusSettings().build_plan().total_ms
        outcome = ask(
            "GET", "/session", state=running(), clock=banked(total + 1000)
        )
        self.assertEqual(outcome.status, 200)
        self.assertIsNone(outcome.payload["phase"])
        self.assertIsNotNone(outcome.payload["session"])

    def test_reading_never_starts_anything(self):
        self.assertIsNone(ask("GET", "/session", state=running()).start)
        self.assertIsNone(ask("GET", "/session").start)

    def test_the_payload_declares_its_protocol(self):
        self.assertEqual(session_payload(None, NOW)["protocol"], PROTOCOL)

    def test_the_payload_says_where_this_machine_can_be_reached(self):
        """
        So that nobody types the address twice.

        This machine is the one that knows where its own rendezvous is, and
        a paired phone is already asking it what the session is every time
        they are on the same network. Telling it then is the difference
        between a phone that gains the fourth rung by having been plugged in
        once and one that gains it by somebody typing a URL on a phone.
        """
        relay = "https://relay.example.com/relay/pc"
        for state in (None, running()):
            with self.subTest(running=state is not None):
                self.assertEqual(
                    session_payload(state, NOW, EFFORT, relay=relay)["relay"], relay,
                )

    def test_it_says_so_even_when_there_is_no_rendezvous(self):
        # Empty and absent are different answers on the other side: one
        # clears what the phone has stored and the other leaves it alone,
        # because a daemon too old to know about any of this sends nothing
        # and must not be read as saying it has none.
        for state in (None, running()):
            with self.subTest(running=state is not None):
                self.assertEqual(session_payload(state, NOW, EFFORT)["relay"], "")

    def test_every_answer_about_the_session_carries_it(self):
        # Including the one that ends a session, because that reply is the
        # same shape and is read with the same parser.
        relay = "https://relay.example.com/relay/pc"
        for method, state in (("GET", None), ("GET", running()), ("DELETE", running())):
            with self.subTest(method=method, running=state is not None):
                answer = ask(method, "/session", state=state, relay=relay)
                self.assertEqual(answer.payload["relay"], relay)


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

    def test_a_session_that_began_on_the_phone_arrives_as_old_as_it_is(self):
        # The bug this closes. Starting a session on the phone takes a few
        # seconds to reach the PC, and the PC used to stamp its own clock on
        # whatever arrived: it began the plan again from zero, the phone
        # adopted that newer start time back, and a session already under way
        # restarted in front of you.
        age = 4 * MINUTE_MS
        body = json.dumps({"start_wall_ms": NOW - age}).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.start.session.start.wall_ms, NOW - age)
        # And it lands in the same place in the plan, which is the thing the
        # wall clock was carried for. Boot time is rebuilt locally by adopt.
        self.assertEqual(outcome.start.session.start.boot_ms, BOOT - age)
        # The start time is kept verbatim, which is what the two devices
        # compare for identity. Where it lands in the plan is no longer a
        # function of it: that is the effort clock's answer, and a session
        # just offered has banked none.
        self.assertEqual(0, outcome.start.session.snapshot(0).elapsed_in_phase_ms)

    def test_the_start_time_comes_back_in_the_reply_unchanged(self):
        # The phone adopts what the reply says, so this is what stops it
        # moving its own session to a different start a moment later.
        age = 30_000
        body = json.dumps({"start_wall_ms": NOW - age}).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.payload["session"]["start_wall_ms"], NOW - age)

    def test_a_start_time_in_the_future_is_not_taken_as_given(self):
        # The one thing a caller may not do. Backdating only means starting a
        # session later than it says, which nothing stops anyway, and a
        # running session is refused rather than replaced; but a start in the
        # future would shorten the focus phase it lands in.
        outcome = ask("POST", "/session", body=b'{"start_wall_ms": 9999999999999999}')
        self.assertEqual(outcome.start.session.start.wall_ms, NOW)
        self.assertEqual(outcome.start.session.start.boot_ms, BOOT)

    def test_a_caller_that_sends_no_start_time_still_starts_now(self):
        # An older build of the phone, which is the only caller that does
        # this. It pairs and starts sessions exactly as it did before.
        for body in (b"{}", b'{"start_wall_ms": 0}', b'{"start_wall_ms": "now"}'):
            with self.subTest(body=body):
                outcome = ask("POST", "/session", body=body)
                self.assertEqual(outcome.status, 200)
                self.assertEqual(outcome.start.session.start.wall_ms, NOW)
                self.assertEqual(outcome.start.session.start.boot_ms, BOOT)

    def test_a_session_offered_with_an_ancient_start_is_taken_and_begins(self):
        # This used to be refused with a 410, because a start time that old
        # meant the plan had already run out. It cannot mean that any more:
        # a session's progress is the effort banked into it, an offered one
        # has banked none, and the start time is identity rather than
        # progress. So it is accepted and begins at its first phase.
        total = FocusSettings().build_plan().total_ms
        body = json.dumps({"start_wall_ms": NOW - total - 1}).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.status, 200)
        self.assertIsNotNone(outcome.start)
        self.assertEqual(NOW - total - 1, outcome.start.session.start.wall_ms)
        self.assertEqual(0, outcome.start.session.snapshot(0).elapsed_in_phase_ms)

    def test_a_session_with_one_millisecond_left_is_still_taken(self):
        # The negative control for the refusal above: the boundary belongs to
        # the session, not to the refusal, so a plan that has not quite run
        # out is accepted.
        total = FocusSettings().build_plan().total_ms
        body = json.dumps({"start_wall_ms": NOW - total + 1}).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.status, 200)
        self.assertIsNotNone(outcome.start)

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
        outcome = ask(
            "POST", "/session", body=b"{}", state=running(), clock=banked(total + 1)
        )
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

    def test_a_started_session_keeps_the_day_the_caller_sent(self):
        # The daemon runs as root and cannot read your config: sudo focusctl
        # resolves it through SUDO_USER and a boot time service has none. So
        # a session started from the phone carries the task list the phone
        # was given, and without this it arrived with none, which is why the
        # bars on both devices read "no tasks set" afterwards.
        body = json.dumps({
            "day": {
                "daily_minutes": 360,
                "tasks": [
                    {"name": "Fullstack interview prep"},
                    {"name": "Javascript guide"},
                ],
            },
        }).encode()
        state = parse_start(body, NOW, BOOT)
        self.assertEqual([task.name for task in state.day.tasks],
                         ["Fullstack interview prep", "Javascript guide"])
        self.assertEqual(state.day.daily_minutes, 360)

    def test_the_day_comes_straight_back_in_the_reply(self):
        # So the phone that pushed it can draw bars from the answer rather
        # than waiting for the next poll.
        body = json.dumps({"day": {"tasks": [{"name": "DSA"}]}}).encode()
        outcome = ask("POST", "/session", body=body)
        self.assertEqual(outcome.status, 200)
        names = [task["name"] for task in outcome.payload["day"]["tasks"]]
        self.assertEqual(names, ["DSA"])

    def test_a_session_started_with_no_day_is_not_refused(self):
        # An older phone, or one that has never been told the tasks. It still
        # gets a session; it just has nothing to put in the bars.
        state = parse_start(b"{}", NOW, BOOT)
        self.assertIsNotNone(state)
        self.assertEqual(state.day.tasks, ())

    def test_an_unreadable_day_costs_the_bars_and_not_the_session(self):
        for broken in ("not a mapping", 7, [1, 2], None):
            with self.subTest(day=broken):
                state = parse_start(json.dumps({"day": broken}).encode(), NOW, BOOT)
                self.assertIsNotNone(state)
                self.assertEqual(state.day.tasks, ())


if __name__ == "__main__":
    unittest.main()


class PublishingTheOpenTabs(unittest.TestCase):
    """
    The browser says what is open; the phone is told. The route is loopback
    only for the same reason /progress is: the extension runs on this machine
    and can already see its own tabs, so a token would protect nothing, but a
    paired phone has no business telling this daemon what a browser it cannot
    see has open.
    """

    def _post(self, body, client=HERE, token=None, method="POST"):
        return handle(
            Request(method, "/tabs", token, json.dumps(body).encode(), client),
            None, NOW, BOOT, EFFORT, TOKEN,
        )

    def test_a_published_list_is_accepted_and_handed_back(self):
        outcome = self._post({"tabs": [{"title": "Claude", "url": "https://claude.ai"}]})
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload["tabs"], 1)
        self.assertIsNotNone(outcome.tabs)
        self.assertEqual("https://claude.ai", outcome.tabs.tabs[0].url)

    def test_it_is_an_intent_rather_than_a_write(self):
        # Same shape as the progress report: handle stays a function and the
        # server is the only thing that holds anything.
        outcome = self._post({"tabs": []})
        self.assertIsNone(outcome.start)
        self.assertFalse(outcome.stop)

    def test_the_phone_may_not_publish_tabs(self):
        outcome = self._post({"tabs": []}, client="192.168.1.26", token=TOKEN)
        self.assertEqual(outcome.status, 403)
        self.assertIsNone(outcome.tabs)

    def test_a_token_is_not_needed_from_this_machine(self):
        outcome = self._post({"tabs": []}, token=None)
        self.assertEqual(outcome.status, 200)

    def test_reading_the_route_is_not_a_way_to_ask_what_is_open(self):
        # The tabs come back on /session, which needs the token from
        # anywhere but loopback. A GET here would be a second way to the
        # same thing with different rules.
        outcome = self._post({"tabs": []}, method="GET")
        self.assertEqual(outcome.status, 405)

    def test_a_body_it_cannot_read_is_refused(self):
        outcome = handle(
            Request("POST", "/tabs", None, b"not json", HERE), None, NOW, BOOT, EFFORT, TOKEN
        )
        self.assertEqual(outcome.status, 400)
        self.assertIsNone(outcome.tabs)


class TheTabsOnTheWayOut(unittest.TestCase):
    def test_they_travel_with_the_session(self):
        tabs = parse_tabs({"tabs": [{"title": "Claude", "url": "https://claude.ai"}]}, NOW)
        payload = session_payload(running(), NOW, EFFORT, tabs=tabs)
        self.assertEqual("https://claude.ai", payload["tabs"]["tabs"][0]["url"])

    def test_they_travel_without_one_too(self):
        # The case the phone most wants: you put the laptop down mid article
        # with no session running, and picked the phone up.
        tabs = parse_tabs({"tabs": [{"title": "Claude", "url": "https://claude.ai"}]}, NOW)
        payload = session_payload(None, NOW, tabs=tabs)
        self.assertIsNone(payload["session"])
        self.assertEqual(1, len(payload["tabs"]["tabs"]))

    def test_a_stale_list_is_left_out_rather_than_sent(self):
        # A browser that was closed an hour ago must not have its tabs
        # offered on the phone as though they were open.
        old = parse_tabs({"tabs": [{"title": "x", "url": "https://x.test"}]}, NOW)
        payload = session_payload(running(), NOW + 10 * 60_000, EFFORT, tabs=old)
        self.assertIsNone(payload["tabs"])

    def test_no_browser_at_all_reads_as_nothing_known(self):
        self.assertIsNone(session_payload(running(), NOW, EFFORT)["tabs"])
        self.assertIsNone(session_payload(None, NOW)["tabs"])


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
        outcome = handle(request, running(), NOW, BOOT, EFFORT, TOKEN)
        self.assertEqual(outcome.status, 200)
        self.assertEqual(outcome.payload["allowlist"]["task"], "DSA")

    def test_the_same_request_from_the_network_is_refused(self):
        request = Request("GET", "/session", token=None, client="192.168.1.26")
        self.assertEqual(handle(request, running(), NOW, BOOT, EFFORT, TOKEN).status, 401)

    def test_a_request_with_no_client_address_is_treated_as_remote(self):
        # Failing closed: an unknown origin is not this machine.
        self.assertEqual(ask("GET", "/session", token=None, state=running()).status, 401)

    def test_loopback_cannot_start_a_session_without_the_token(self):
        request = Request("POST", "/session", token=None, body=b"{}", client="127.0.0.1")
        outcome = handle(request, None, NOW, BOOT, EFFORT, TOKEN)
        self.assertEqual(outcome.status, 401)
        self.assertIsNone(outcome.start)

    def test_loopback_cannot_reach_an_unknown_path_without_the_token(self):
        request = Request("GET", "/secrets", token=None, client="127.0.0.1")
        self.assertEqual(handle(request, None, NOW, BOOT, EFFORT, TOKEN).status, 401)


class ReportingAndServingTheChart(unittest.TestCase):
    """
    Tests for /history.

    The chart is published by the floating timer and read by the phone, which
    is the opposite of every other endpoint here: writing is loopback only and
    reading needs the token. The cases worth having are the ones where those
    two rules could be mixed up.
    """

    DAY_MS = 86_400_000
    HOUR_MS = 3_600_000

    def days(self, count=7):
        newest = NOW - NOW % self.DAY_MS
        return [newest - (count - 1 - i) * self.DAY_MS for i in range(count)]

    def body(self, worked_hours=(6, 0, 3), daily_minutes=360, stamp=NOW):
        starts = self.days(len(worked_hours))
        return json.dumps(
            {
                "days": [
                    {
                        "day_start_wall_ms": start,
                        "worked_ms": int(h * self.HOUR_MS),
                        "watched_ms": int(h * self.HOUR_MS) + 60_000,
                    }
                    for start, h in zip(starts, worked_hours)
                ],
                "daily_minutes": daily_minutes,
                "reported_wall_ms": stamp,
            }
        ).encode()

    def published(self, **kwargs):
        """The report the daemon would be holding after one publish."""
        outcome = handle(
            Request("POST", "/history", TOKEN, self.body(**kwargs), client=HERE),
            None,
            NOW,
            BOOT,
            EFFORT,
            TOKEN,
        )
        self.assertEqual(200, outcome.status)
        self.assertIsNotNone(outcome.history)
        return outcome.history

    # -- publishing ------------------------------------------------------

    def test_this_machine_may_publish_a_chart(self):
        outcome = handle(
            Request("POST", "/history", TOKEN, self.body(), client=HERE),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(200, outcome.status)
        self.assertEqual(3, outcome.payload["days"])
        self.assertEqual(3, len(outcome.history.days))

    def test_a_paired_phone_may_not(self):
        # There is no reason for a phone to tell this daemon how long its
        # owner worked last Tuesday, so it is refused rather than merely
        # unauthenticated.
        outcome = handle(
            Request("POST", "/history", TOKEN, self.body(), client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(403, outcome.status)
        self.assertIsNone(outcome.history)

    def test_publishing_without_the_token_still_works_from_here(self):
        # Loopback is exempt whatever the method, because the route refuses
        # anything that is not loopback anyway.
        outcome = handle(
            Request("POST", "/history", None, self.body(), client=HERE),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(200, outcome.status)

    def test_an_unreadable_body_is_refused_rather_than_stored(self):
        for body in (b"", b"{", b"null", b"[]", b'{"days": []}', b'{"days": "lots"}'):
            outcome = handle(
                Request("POST", "/history", TOKEN, body, client=HERE),
                None, NOW, BOOT, EFFORT, TOKEN,
            )
            self.assertEqual(400, outcome.status, body)
            self.assertIsNone(outcome.history)

    def test_one_unreadable_day_costs_that_day_and_not_the_chart(self):
        raw = json.loads(self.body(worked_hours=(6, 3, 1)))
        raw["days"][1] = {"worked_ms": 500}
        outcome = handle(
            Request("POST", "/history", TOKEN, json.dumps(raw).encode(), client=HERE),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(200, outcome.status)
        self.assertEqual(2, len(outcome.history.days))

    def test_a_wrong_verb_says_so_and_names_both(self):
        outcome = handle(
            Request("DELETE", "/history", TOKEN, b"", client=HERE),
            None, NOW, BOOT, EFFORT, TOKEN,
        )
        self.assertEqual(405, outcome.status)
        self.assertEqual(["GET", "POST"], outcome.payload["allowed"])

    # -- reading ---------------------------------------------------------

    def test_the_phone_may_read_it_with_the_token(self):
        held = self.published()
        outcome = handle(
            Request("GET", "/history", TOKEN, b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=held,
        )
        self.assertEqual(200, outcome.status)
        self.assertEqual(360, outcome.payload["daily_minutes"])
        self.assertEqual(3, len(outcome.payload["days"]))

    def test_and_not_without_one(self):
        held = self.published()
        outcome = handle(
            Request("GET", "/history", "wrong-token", b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=held,
        )
        self.assertEqual(401, outcome.status)

    def test_nothing_reported_is_a_miss_and_not_an_empty_chart(self):
        # "Nothing has been reported" and "you have never worked" are
        # different answers, and the phone has its own records to fall back
        # on for the first.
        outcome = handle(
            Request("GET", "/history", TOKEN, b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=None,
        )
        self.assertEqual(404, outcome.status)

    def test_a_chart_from_a_laptop_shut_hours_ago_is_a_miss_too(self):
        held = self.published(stamp=NOW - 7_200_000)
        outcome = handle(
            Request("GET", "/history", TOKEN, b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=held,
        )
        self.assertEqual(404, outcome.status)

    def test_a_chart_minutes_old_is_still_served(self):
        # Longer than a progress report's two minutes, deliberately: this is
        # a chart of whole days, which does not go wrong in ten minutes.
        held = self.published(stamp=NOW - 300_000)
        outcome = handle(
            Request("GET", "/history", TOKEN, b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=held,
        )
        self.assertEqual(200, outcome.status)

    def test_it_round_trips_through_the_payload(self):
        held = self.published(worked_hours=(6, 0, 3))
        outcome = handle(
            Request("GET", "/history", TOKEN, b"", client="192.168.1.26"),
            None, NOW, BOOT, EFFORT, TOKEN, history=held,
        )
        worked = [day["worked_ms"] for day in outcome.payload["days"]]
        self.assertEqual([6 * self.HOUR_MS, 0, 3 * self.HOUR_MS], worked)

    # -- and not on the hot path -----------------------------------------

    def test_the_session_payload_does_not_carry_the_chart(self):
        # The phone polls /session every five seconds to follow the laptop's
        # tabs. Thirty days of figures on that poll would be two kilobytes
        # sent two hundred times an hour for a screen opened twice a day,
        # which is why /history is a path of its own. This is the test that
        # notices if someone folds it back in.
        payload = session_payload(running(), NOW, EFFORT)
        self.assertNotIn("history", payload)
        outcome = handle(
            Request("GET", "/session", TOKEN, b"", client="192.168.1.26"),
            running(), NOW, BOOT, EFFORT, TOKEN, history=self.published(),
        )
        self.assertNotIn("history", outcome.payload)
