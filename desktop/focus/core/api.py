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

Reading from loopback needs no token, which sounds like a hole and is not.
/etc/focus/session.json is world readable, so anything already running on this
machine can read the session without asking anyone, and a token on a loopback
GET would protect nothing while forcing the browser extension through a
pairing step for information it could simply have opened. Writing still needs
the token everywhere, because a local process genuinely cannot start a session
on its own: the session file is owned by root.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
from dataclasses import dataclass, field
from typing import Any

from .activity import ReportedProgress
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
    client: str = ""

    @property
    def from_loopback(self) -> bool:
        return is_loopback(self.client)


@dataclass(frozen=True)
class Outcome:
    """What the server should answer, and the one side effect it may perform."""

    status: int
    payload: dict[str, Any] = field(default_factory=dict)
    start: StoredState | None = None

    #: Today's figures to remember, when the request was one reporting them.
    #: An outcome rather than a write, so handle() stays a function and the
    #: server keeps the only mutable thing in the process.
    report: ReportedProgress | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def is_loopback(address: str) -> bool:
    """
    Whether a client address is this machine talking to itself.

    IPv4 mapped addresses are unwrapped first, because the daemon serves both
    families on one socket and a local IPv4 client arrives as
    ::ffff:127.0.0.1. Reading that as a remote address would send the
    extension through pairing for no reason.
    """
    text = (address or "").strip().strip("[]")
    if not text:
        return False
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return False
    if getattr(parsed, "ipv4_mapped", None) is not None:
        parsed = parsed.ipv4_mapped
    return parsed.is_loopback


def needs_token(method: str, path: str, from_loopback: bool) -> bool:
    """
    Whether a request has to present the token.

    The loopback exemption covers reading and only reading. Anything on this
    machine can already read /etc/focus/session.json, so a token there buys
    nothing; nothing on this machine can write it, so a token there buys
    everything.
    """
    if path in OPEN_PATHS:
        return False
    if from_loopback and method == "GET" and path == "/session":
        return False
    if from_loopback and path == "/progress":
        # Whatever the method, because the route itself refuses anything that
        # is not loopback, so this cannot widen what is reachable. Exempting
        # only POST made a local GET answer 401 while a local POST worked,
        # which tells a caller on this machine that it is unauthenticated
        # when the truth is that it used the wrong verb.
        return False
    return True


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
    state: StoredState | None,
    now_wall_ms: int,
    now_boot_ms: int,
    report: ReportedProgress | None = None,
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
    # Sent only while it is both recent and about today. A figure that fails
    # either test is worse than no figure: the phone would draw a bar from
    # yesterday's hours and have no way to tell.
    progress = (
        report.to_dict()
        if report is not None and report.fresh(now_wall_ms)
        else None
    )
    return {
        "protocol": PROTOCOL,
        "session": {
            "settings": state.session.settings.to_dict(),
            "start_wall_ms": state.session.start.wall_ms,
        },
        "allowlist": state.allowlist.to_dict(),
        # The tasks and the day's total, so the phone can draw the same bars
        # without reading a file on a machine it is not on. The allocations
        # are not sent: they are derived from these two, and sending them
        # would be the one thing this design exists to avoid.
        "day": state.day.to_dict(),
        "progress": progress,
        "phase": phase_payload(state.session, now_wall_ms, now_boot_ms),
    }


def parse_report(body: bytes, now_wall_ms: int) -> ReportedProgress | None:
    """
    Today's figures from a request body, or None.

    The time of the report is taken here rather than from the body. A sender
    with a wrong clock would otherwise be able to make its figures look fresh
    for ever, or stale on arrival, and the freshness rule exists precisely to
    notice a sender that has stopped.
    """
    try:
        raw = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    reported = ReportedProgress.from_dict(dict(raw, reported_wall_ms=now_wall_ms))
    return reported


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
    report: ReportedProgress | None = None,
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

    if needs_token(request.method, path, request.from_loopback) and not token_matches(
        request.token, token
    ):
        return Outcome(401, {"error": "a valid token is required"})

    if path == "/progress":
        # Loopback only, whatever token is presented. The figures are the
        # user's own hours, which anything on this machine can already read
        # out of the activity file, so a token buys nothing here; but there
        # is no reason for a paired phone to be able to tell this daemon how
        # long its owner has worked, so it is refused rather than merely
        # unauthenticated.
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may report progress"})
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        reported = parse_report(request.body, now_wall_ms)
        if reported is None:
            return Outcome(400, {"error": "could not read the reported progress"})
        return Outcome(200, {"accepted": True}, report=reported)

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
        return Outcome(200, session_payload(state, now_wall_ms, now_boot_ms, report))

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
