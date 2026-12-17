"""
The PC's end of the rendezvous.

The fourth rung of the ladder in android/.../core/Endpoints.kt is a relay the
phone can reach when it cannot reach this machine: out of the house, no
cable, and a router nobody has configured. The relay holds the phone's
request until this loop collects it and holds the reply until the phone
collects that.

It carries calls, not sessions, which is the whole reason this file is short.
The request that comes off the relay is the same request the phone sends over
wifi, and it is answered by the same `SessionServer.respond_to`, so there is
one place that decides what the API does and this is not it. A second
implementation of the API for the remote case is exactly the thing that would
drift.

What this file owns is the loop and its failures, and the decisions it makes
about those live in core/relay.py as values, with tests that need no network.
"""

from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

from .core import relay as rules
from .core.api import Request

#: Where the relay's address is kept. Absent means the rendezvous is off,
#: which is the default: a machine that never leaves the house has no use for
#: it, and a feature that reaches the internet should be asked for.
CONFIG_PATH = pathlib.Path("/etc/focus/relay.json")

#: Where the phone sends the PC's own paths, under the base this daemon
#: uses. The relay mounts them there: /relay is where this end registers
#: and polls, and /relay/pc/session is the phone asking for /session.
#:
#: One config value and two doors, so the daemon works the phone's out of
#: its own rather than asking for both. The two drifting apart would be a
#: phone told an address that answers "no such route" to everything, which
#: looks exactly like a relay that is down.
PHONE_PREFIX = "/pc"


def phone_url(base: str) -> str:
    """Where the phone should ask, given where this daemon asks, or empty."""
    trimmed = base.strip().rstrip("/")
    return f"{trimmed}{PHONE_PREFIX}" if trimmed else ""


#: The client every relayed call is attributed to. Not a loopback address, so
#: a remote caller gets none of the things this daemon only lets itself do,
#: and one fixed string, so the whole relay is a single witness: a claim
#: bucket per socket is what stops one sender posing as several, and every
#: call that arrives this way did come from the same place.
RELAY_CLIENT = "relay"

#: Long enough for the relay's own 25 second poll to return first, so a
#: timeout here means the network went away rather than the line being idle.
POLL_TIMEOUT_S = 40
SHORT_TIMEOUT_S = 15


def configured_url(path: pathlib.Path | str | None = None) -> str:
    """
    The relay's address, or empty when there is not one.

    Never raises. A missing file, a file that is not json and a file written
    by somebody's editor halfway through a save all mean the same thing here,
    which is that there is no rendezvous, and the daemon's job is not to
    stop over it.
    """
    where = pathlib.Path(path) if path is not None else CONFIG_PATH
    try:
        raw = json.loads(where.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return ""
    if not isinstance(raw, dict):
        return ""
    url = str(raw.get("url") or "").strip().rstrip("/")
    # http is refused rather than quietly allowed. This is the one path that
    # leaves the building, and the token travels on it.
    return url if url.startswith("https://") else ""


class HttpTransport:
    """
    The one place this file touches a network.

    Separate so the loop can be tested against a transport that answers from
    a list, which is how every failure in core/relay.py is exercised without
    a relay to be unreachable.
    """

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def send(self, method: str, route: str, token: str, payload=None, timeout=SHORT_TIMEOUT_S):
        """Returns (status, decoded body or None). Raises nothing but OSError."""
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            f"{self.url}{route}",
            data=data,
            method=method,
            headers={
                "X-Focus-Token": token,
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                body = answer.read()
                return answer.status, (json.loads(body) if body else None)
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read() or b"null")
            except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                return error.code, None


class RelayAgent:
    """
    Registers with the relay, polls it, and answers from the session API.

    One thread, which exits when told to and never otherwise: every failure
    is a wait and another go, because the alternative is a daemon that stops
    being reachable from the train and says nothing about it.
    """

    def __init__(self, server, token_store, transport, log=None, sleep=None):
        self.server = server
        self.token_store = token_store
        self.transport = transport
        self.log = log or (lambda message: None)
        self._stop = threading.Event()
        # Injected so a test can run the loop at full speed, and so stopping
        # is noticed during a wait rather than after it.
        self._sleep = sleep or (lambda ms: self._stop.wait(ms / 1000))
        self._thread: threading.Thread | None = None
        self._registered = False
        self._failures = 0
        self._said = ""

    # -- one turn of the loop, which is what the tests drive ---------------

    def once(self) -> str:
        """
        Register if needed, poll once, answer anything that came, and wait.

        Returns the outcome it saw, for the tests and for nothing else.
        """
        token = (self.token_store.read() or "").strip()
        if not token:
            # Not paired yet. Nothing to register and nothing to poll for,
            # and a person has to do something about it, so this waits as
            # long as a refusal does.
            self._note("relay: not paired yet, so there is nothing to listen for")
            self._sleep(rules.LONGEST_WAIT_MS)
            return rules.REFUSED

        if not self._registered and not self._register(token):
            return rules.UNREACHABLE

        outcome, call = self._poll(token)
        if outcome == rules.GOT_CALL:
            self._answer(token, call)
        if outcome == rules.STRANGER:
            # The relay has forgotten this pairing, so the next turn has to
            # say hello before it asks for anything.
            self._registered = False

        step = rules.after(outcome, self._failures)
        self._failures = step.failures
        if step.register:
            self._registered = False
        if step.wait_ms:
            self._sleep(step.wait_ms)
        return outcome

    # -- the three things it says to the relay -----------------------------

    def _register(self, token: str) -> bool:
        try:
            status, _ = self.transport.send("POST", "/register", token, payload={})
        except OSError as error:
            self._fail(f"relay: cannot be reached ({error})")
            self._failures = rules.after(rules.UNREACHABLE, self._failures).failures
            self._sleep(rules.backoff_ms(self._failures))
            return False
        if status == 200:
            self._registered = True
            self._note("relay: listening for your phone over the internet")
            self._failures = 0
            return True
        self._fail(f"relay: would not take the pairing ({status})")
        step = rules.after(rules.REFUSED if status == 401 else rules.BROKEN, self._failures)
        self._failures = step.failures
        self._sleep(step.wait_ms)
        return False

    def _poll(self, token: str):
        try:
            status, body = self.transport.send(
                "GET", "/poll", token, timeout=POLL_TIMEOUT_S,
            )
        except OSError as error:
            self._fail(f"relay: lost touch ({error})")
            return rules.UNREACHABLE, None
        if status == 204:
            return rules.NOTHING, None
        if status == 200:
            if not isinstance(body, dict) or "id" not in body:
                return rules.BROKEN, None
            return rules.GOT_CALL, body
        if status == 404:
            return rules.STRANGER, None
        if status == 401:
            return rules.REFUSED, None
        return rules.BROKEN, None

    def _answer(self, token: str, call: dict) -> None:
        """
        Hand the call to the session API and post back what it said.

        Everything is caught. A call that cannot be answered is one phone
        request that times out; a thread that dies on one is a PC that is
        never reachable again until somebody restarts the daemon.
        """
        try:
            status, payload = self.server.respond_to(
                Request(
                    method=str(call.get("method") or "GET"),
                    path=str(call.get("path") or "/"),
                    # The relay only hands over calls made by somebody who
                    # proved they hold this token, so this is the one place
                    # the transport is trusted rather than the message. The
                    # API checks it again anyway, against this same file.
                    token=token,
                    body=(call.get("body") or "").encode(),
                    client=RELAY_CLIENT,
                )
            )
            body = json.dumps(payload) + "\n"
        except Exception as error:  # noqa: BLE001 - see the docstring
            self._fail(f"relay: could not answer a call ({error})")
            status, body = 500, json.dumps({"error": "the PC could not answer"}) + "\n"
        self.server.note_access(
            str(call.get("method") or "GET"), str(call.get("path") or "/"),
            status, RELAY_CLIENT,
        )
        try:
            self.transport.send(
                "POST", "/reply", token,
                payload={"id": call["id"], "status": status, "body": body},
            )
        except OSError as error:
            # The phone will time out and try again, and the call is pruned.
            # Nothing to repair here.
            self._fail(f"relay: could not post an answer ({error})")

    # -- the thread --------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="focus-relay", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.once()
            except Exception as error:  # noqa: BLE001
                # The loop is the thing that must not die. Anything that got
                # this far is a bug, and the daemon stays reachable on wifi
                # whatever it was.
                self._fail(f"relay: unexpected ({error})")
                self._sleep(rules.LONGEST_WAIT_MS)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    # -- saying so ---------------------------------------------------------

    def _note(self, line: str) -> None:
        """Log a line only when it is not the one already said."""
        if line != self._said:
            self._said = line
            self.log(line)

    def _fail(self, line: str) -> None:
        self._note(line)


def agent_for(server, token_store, log=None, path=None):
    """
    The agent the daemon should run, or None when no relay is configured.

    None rather than a disabled agent, so the daemon's startup reads as the
    feature being off rather than a thread sitting there doing nothing.
    """
    url = configured_url(path)
    if not url:
        return None
    return RelayAgent(server, token_store, HttpTransport(url), log=log)
