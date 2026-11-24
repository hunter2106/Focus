"""
The session API, as a pure function from a request to a decision.

Nothing here opens a socket, reads a clock or writes a file. handle() is given
a request, the current session and the time, and returns a status, a payload,
and at most one intent: start this session. The server then does that and
nothing else.

That split is the point. The interesting failure modes of a network API are
all decisions, not I/O: letting an unauthenticated caller read the session,
letting a stale token through, comparing tokens in a way that leaks their
length, or letting a POST replace a running session and so end it without the
password that is supposed to be required. Every one of those is testable here
as values.

Two deliberate asymmetries.

Reading needs the token, even though the same session file is world readable
on the PC. On the machine itself, the reader is already the person who owns
the session. Over a network it is whoever is on the wifi, and the session
names what you are working on.

There is no DELETE. Ending a session early is the one thing that must stay
expensive, and on the PC that means sudo. A phone on the same network must not
be a way around it, so the verb simply does not exist rather than being
refused: a route that is not there cannot be mis-implemented later.

Authentication happens before routing. With routing first, an unauthenticated
caller can map which paths exist by watching 404 against 401, so everything
except /health answers 401 instead.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass, field
from typing import Any

from .allowlist import Allowlist
from .plan import FocusSettings, Session, SessionStart
from .state import StoredState

PROTOCOL = 1

# Paths that work without a token. Only one, and it says as little as it can:
# enough for a phone to confirm what it found over mDNS is this and not some
# other service on the same port, and nothing about you or your work.
OPEN_PATHS = ("/health",)


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    token: str | None = None
    body: bytes = b""


@dataclass(frozen=True)
class Outcome:
    """What the server should answer, and the one side effect it may perform."""

    status: int
    payload: dict[str, Any] = field(default_factory=dict)
    start: StoredState | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def token_matches(presented: str | None, expected: str) -> bool:
    """
    Constant time, and false for anything empty.

    compare_digest rather than ==, so the comparison does not return early on
    the first wrong character and leak how much of a guess was right. An empty
    expected token would otherwise match a caller sending nothing, which is
    how a daemon that failed to generate a token would end up unauthenticated
    rather than unreachable.
    """
    if not presented or not expected:
        return False
    return hmac.compare_digest(presented, expected)


def phase_payload(session: Session, now_wall_ms: int, now_boot_ms: int) -> dict | None:
    snapshot = session.snapshot(now_wall_ms, now_boot_ms)
    if snapshot is None:
        return None
    return {
        "kind": snapshot.kind.value,
        "index": snapshot.human_index,
        "total": snapshot.total_phases,
        "remaining_ms": snapshot.remaining_ms,
        "is_focus": snapshot.kind.is_focus,
    }


def session_payload(
    state: StoredState | None, now_wall_ms: int, now_boot_ms: int
) -> dict[str, Any]:
    """
    The session as it travels.

    Only the wall clock crosses the wire. Boot time is local and unrelated
    between devices, so the receiver reconstructs its own with adopt() and
    stays tamper resistant on its own terms. Sending boot time would be
    meaningless on the other side and inviting it to be used.
    """
    if state is None:
        return {"protocol": PROTOCOL, "session": None, "phase": None}
    return {
        "protocol": PROTOCOL,
        "session": {
            "settings": state.session.settings.to_dict(),
            "start_wall_ms": state.session.start.wall_ms,
        },
        "allowlist": state.allowlist.to_dict(),
        "phase": phase_payload(state.session, now_wall_ms, now_boot_ms),
    }


def parse_start(body: bytes, now_wall_ms: int, now_boot_ms: int) -> StoredState | None:
    """A session to start from a request body, or None if it cannot be read."""
    try:
        raw = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None

    settings_raw = raw.get("settings") or {}
    allowlist_raw = raw.get("allowlist") or {}
    if not isinstance(settings_raw, dict) or not isinstance(allowlist_raw, dict):
        return None
    try:
        settings = FocusSettings.from_dict(settings_raw)
        allowlist = Allowlist.from_dict(allowlist_raw)
    except (TypeError, ValueError):
        return None

    return StoredState(
        session=Session(
            settings=settings,
            start=SessionStart(wall_ms=int(now_wall_ms), boot_ms=int(now_boot_ms)),
        ),
        allowlist=allowlist,
    )


def handle(
    request: Request,
    state: StoredState | None,
    now_wall_ms: int,
    now_boot_ms: int,
    token: str,
) -> Outcome:
    """
    The whole decision.

    Authentication comes before routing, which is the opposite of the obvious
    order and is deliberate. With routing first, an unauthenticated caller
    learns which paths exist by watching 404 against 401, and can map the API
    without ever holding a token. Checking the token first means everything
    except /health answers 401 and tells them nothing.

    It also makes OPEN_PATHS the single place that decides what is reachable
    without a token. An earlier version returned /health before consulting
    that list, which left the list doing nothing at all while looking as
    though it were the rule.
    """
    path = request.path.split("?", 1)[0].rstrip("/") or "/"

    if path not in OPEN_PATHS and not token_matches(request.token, token):
        return Outcome(401, {"error": "a valid token is required"})

    if path == "/health":
        if request.method != "GET":
            return Outcome(405, {"error": "method not allowed"})
        return Outcome(200, {"service": "focus", "protocol": PROTOCOL})

    if path != "/session":
        return Outcome(404, {"error": "not found"})

    if request.method not in ("GET", "POST"):
        # Named rather than silent, so a client sending DELETE learns that
        # ending a session is not something this API does, instead of
        # assuming the route is missing and trying something else.
        return Outcome(
            405,
            {
                "error": "method not allowed",
                "allowed": ["GET", "POST"],
                "note": "a session can be started here but not ended; ending needs root on the host",
            },
        )

    if request.method == "GET":
        return Outcome(200, session_payload(state, now_wall_ms, now_boot_ms))

    running = state is not None and state.session.snapshot(now_wall_ms, now_boot_ms) is not None
    if running:
        # The same refusal the command line gives, and for the same reason:
        # replacing a running session with one whose first phase is a break
        # would end it early without the password that is meant to be needed.
        return Outcome(
            409,
            {
                "error": "a session is already running",
                "phase": phase_payload(state.session, now_wall_ms, now_boot_ms),
            },
        )

    requested = parse_start(request.body, now_wall_ms, now_boot_ms)
    if requested is None:
        return Outcome(400, {"error": "could not read the requested session"})

    return Outcome(
        200,
        session_payload(requested, now_wall_ms, now_boot_ms),
        start=requested,
    )
