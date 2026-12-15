"""
Tests for the PC's end of the rendezvous.

The relay is the one path that leaves the building, and the failure worth
being sure about is not a dropped call. It is a daemon that hammers a relay
it cannot reach, or one that gives up on a pairing that was briefly gone, or
one whose listening thread dies on a bad call and is never reachable from a
train again until somebody restarts it.

So most of this drives the loop against a transport that answers from a list.
None of it opens a socket.
"""

import json
import pathlib
import tempfile
import unittest


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above this file")


ROOT = repo_root()

from focus.core import relay as rules
from focus.core.api import Request
from focus.relay import RELAY_CLIENT, RelayAgent, agent_for, configured_url


class Spoken:
    """A transport that answers from a script and remembers what it was told."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, method, route, token, payload=None, timeout=None):
        self.sent.append((method, route, token, payload))
        if not self.answers:
            return 204, None
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Token:
    def __init__(self, value="a-token-long-enough"):
        self.value = value

    def read(self):
        return self.value


class Answers:
    """A stand in for the session server, which is the thing that decides."""

    def __init__(self, status=200, payload=None, raises=None):
        self.status = status
        self.payload = payload if payload is not None else {"ok": True}
        self.raises = raises
        self.asked = []
        self.noted = []

    def respond_to(self, request: Request):
        self.asked.append(request)
        if self.raises is not None:
            raise self.raises
        return self.status, self.payload

    def note_access(self, method, path, status, client):
        self.noted.append((method, path, status, client))


def agent(answers, server=None, token="a-token-long-enough"):
    """An agent whose waits are recorded rather than slept through."""
    waited = []
    built = RelayAgent(
        server or Answers(), Token(token), Spoken(answers),
        sleep=waited.append,
    )
    built.waited = waited
    return built


class TheLoopKnowsWhatToDoAboutEachFailure(unittest.TestCase):
    """
    core/relay.py, which is the whole of the policy and needs no network.
    """

    def test_a_poll_that_worked_goes_straight_back_round(self):
        # The relay already held the line open for its full wait, so there
        # is nothing left to wait for and this is not a busy loop.
        for outcome in (rules.GOT_CALL, rules.NOTHING):
            with self.subTest(outcome=outcome):
                step = rules.after(outcome, failures=5)
                self.assertEqual(step.wait_ms, 0)
                self.assertFalse(step.register)
                self.assertEqual(step.failures, 0, "a success did not clear the count")

    def test_a_pairing_the_relay_forgot_is_registered_again(self):
        step = rules.after(rules.STRANGER)
        self.assertTrue(step.register)
        self.assertEqual(step.failures, 0, "the one thing that fixes it is not a failure")

    def test_a_refused_token_waits_for_a_person(self):
        # Nothing the daemon does changes a token the relay will not take.
        step = rules.after(rules.REFUSED)
        self.assertEqual(step.wait_ms, rules.LONGEST_WAIT_MS)
        self.assertFalse(step.register)

    def test_being_unreachable_backs_off_and_stops_growing(self):
        waits = [rules.after(rules.UNREACHABLE, failures=n).wait_ms for n in range(0, 8)]
        self.assertEqual(waits[:4], [1_000, 2_000, 4_000, 8_000])
        self.assertEqual(waits[-1], rules.LONGEST_WAIT_MS, "the wait grew past the cap")
        self.assertEqual(sorted(waits), waits, "the wait does not only grow")

    def test_an_outcome_nobody_defined_is_refused_rather_than_guessed(self):
        with self.assertRaises(ValueError):
            rules.after("sideways")


class TheAgentAnswersFromTheSessionApi(unittest.TestCase):
    def test_a_call_is_answered_by_the_same_code_wifi_is(self):
        # The point of the whole design: one place decides what the API
        # does, and the relay is not a second one.
        server = Answers(status=201, payload={"started": True})
        it = agent([(200, {"id": 7, "method": "POST", "path": "/session", "body": "{}"})],
                   server=server)
        it._registered = True
        self.assertEqual(it.once(), rules.GOT_CALL)

        asked = server.asked[0]
        self.assertEqual((asked.method, asked.path), ("POST", "/session"))
        self.assertEqual(asked.body, b"{}")
        self.assertEqual(asked.token, "a-token-long-enough")

        method, route, _, payload = it.transport.sent[-1]
        self.assertEqual((method, route), ("POST", "/reply"))
        self.assertEqual(payload["id"], 7)
        self.assertEqual(payload["status"], 201)
        # The same bytes the HTTP server would have written, so a phone
        # cannot tell the two paths apart by what it got back.
        self.assertEqual(payload["body"], json.dumps({"started": True}) + "\n")

    def test_a_relayed_call_is_not_this_machine_talking_to_itself(self):
        # /session over loopback is readable without a token. A call that
        # came in off the internet must not inherit that.
        server = Answers()
        it = agent([(200, {"id": 1, "method": "GET", "path": "/session"})], server=server)
        it._registered = True
        it.once()
        self.assertFalse(server.asked[0].from_loopback)
        self.assertEqual(server.asked[0].client, RELAY_CLIENT)

    def test_every_relayed_call_is_one_witness(self):
        # Claims are bucketed by the client string, which is what stops one
        # sender posing as several and raising the effort it can credit.
        server = Answers()
        it = agent([(200, {"id": 1, "method": "POST", "path": "/progress"}),
                    (200, None),
                    (200, {"id": 2, "method": "POST", "path": "/progress"}),
                    (200, None)], server=server)
        it._registered = True
        it.once()
        it.once()
        self.assertEqual({request.client for request in server.asked}, {RELAY_CLIENT})

    def test_the_access_log_hears_about_a_relayed_call(self):
        server = Answers()
        it = agent([(200, {"id": 3, "method": "GET", "path": "/progress"})], server=server)
        it._registered = True
        it.once()
        self.assertEqual(server.noted, [("GET", "/progress", 200, RELAY_CLIENT)])


class TheLoopSurvivesEverythingItCanBeHanded(unittest.TestCase):
    def test_a_call_that_blows_up_is_answered_rather_than_dropped(self):
        # A thread that dies here is a PC that is never reachable from a
        # train again. The phone gets a 500 and the loop carries on.
        server = Answers(raises=RuntimeError("the session store is on fire"))
        it = agent([(200, {"id": 9, "method": "GET", "path": "/session"}), (200, None)],
                   server=server)
        it._registered = True
        self.assertEqual(it.once(), rules.GOT_CALL)
        payload = it.transport.sent[-1][3]
        self.assertEqual(payload["status"], 500)
        self.assertIn("could not answer", payload["body"])

    def test_a_reply_that_cannot_be_posted_is_not_fatal(self):
        server = Answers()
        it = agent([(200, {"id": 4, "method": "GET", "path": "/health"}),
                    OSError("network went away")], server=server)
        it._registered = True
        self.assertEqual(it.once(), rules.GOT_CALL)

    def test_a_poll_that_cannot_be_made_backs_off(self):
        it = agent([OSError("no route to host")])
        it._registered = True
        self.assertEqual(it.once(), rules.UNREACHABLE)
        self.assertEqual(it.waited, [rules.FIRST_WAIT_MS])

    def test_an_answer_that_is_not_a_call_is_not_treated_as_one(self):
        it = agent([(200, {"nothing": "useful"})])
        it._registered = True
        self.assertEqual(it.once(), rules.BROKEN)

    def test_a_forgotten_pairing_is_registered_before_the_next_poll(self):
        it = agent([(404, {"error": "no PC has registered this pairing"}),
                    (200, {"ok": True}), (204, None)])
        it._registered = True
        self.assertEqual(it.once(), rules.STRANGER)
        self.assertFalse(it._registered, "it would poll again without saying hello")
        self.assertEqual(it.once(), rules.NOTHING)
        self.assertIn("/register", [route for _, route, _, _ in it.transport.sent])

    def test_an_unpaired_machine_listens_for_nothing(self):
        # No token means no pairing to hold, and polling with an empty one
        # would be a refusal every time.
        it = agent([(200, {"id": 1})], token="")
        self.assertEqual(it.once(), rules.REFUSED)
        self.assertEqual(it.transport.sent, [], "it went to the relay with no token")
        self.assertEqual(it.waited, [rules.LONGEST_WAIT_MS])


class ThePhoneIsToldTheDoorItShouldUse(unittest.TestCase):
    """
    One address is configured and two doors are cut in it. This end
    registers and polls at the base; the phone sends the PC's own paths
    under /pc, which is where the relay mounts them.

    Working the second out of the first means the daemon is configured
    once. Writing both down would mean a phone that could be told an
    address answering "no such route" to everything, which from the phone
    looks exactly like a relay that is down.
    """

    def test_the_phone_is_sent_under_the_prefix_the_relay_mounts(self):
        from focus.relay import PHONE_PREFIX, phone_url

        self.assertEqual(
            phone_url("https://r.example.com/relay"),
            "https://r.example.com/relay" + PHONE_PREFIX,
        )

    def test_a_trailing_slash_does_not_become_a_double_one(self):
        from focus.relay import phone_url

        self.assertEqual(phone_url("https://r.example.com/relay/"),
                         "https://r.example.com/relay/pc")
        self.assertEqual(phone_url("  https://r.example.com/relay  "),
                         "https://r.example.com/relay/pc")

    def test_no_relay_means_no_door_rather_than_a_bare_prefix(self):
        from focus.relay import phone_url

        # Or a phone would be told "/pc" and race it as an address.
        self.assertEqual(phone_url(""), "")
        self.assertEqual(phone_url("   "), "")

    def test_the_prefix_is_the_one_the_relay_actually_serves(self):
        # The two ends of this are in different languages and different
        # repositories' worth of distance apart, so the one that is a
        # string in both is checked against the other.
        from focus.relay import PHONE_PREFIX

        served = (ROOT / "cloud" / "functions" / "relay" / "index.ts").read_text()
        self.assertIn(f'route.startsWith("{PHONE_PREFIX}")', served,
                      "the relay no longer mounts the PC's paths where the daemon says")


class TheRendezvousIsOffUntilItIsAskedFor(unittest.TestCase):
    def setUp(self):
        self.where = pathlib.Path(tempfile.mkdtemp()) / "relay.json"

    def test_no_file_means_no_relay(self):
        self.assertEqual(configured_url(self.where), "")
        self.assertIsNone(agent_for(Answers(), Token(), path=self.where))

    def test_a_file_that_is_not_json_is_not_a_crash(self):
        self.where.write_text("{half of a fi")
        self.assertEqual(configured_url(self.where), "")

    def test_plain_http_is_refused(self):
        # This is the one path that leaves the building and the token
        # travels on it.
        self.where.write_text(json.dumps({"url": "http://relay.example.com/relay"}))
        self.assertEqual(configured_url(self.where), "")

    def test_an_https_address_is_taken_and_tidied(self):
        self.where.write_text(json.dumps({"url": "https://relay.example.com/relay/ "}))
        self.assertEqual(configured_url(self.where), "https://relay.example.com/relay")
        self.assertIsNotNone(agent_for(Answers(), Token(), path=self.where))


if __name__ == "__main__":
    unittest.main()
