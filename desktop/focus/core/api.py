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

DELETE ends a session. For a long time the verb did not exist, so that
ending early stayed expensive: on the PC it means sudo, and a phone on the
same network was not going to be the way around it.

What that cost was a phone whose End session button could not work. It ended
the phone's own copy, the PC never heard about it, and ten seconds later the
phone found the session still running there and adopted it straight back. A
button that undoes itself is worse than either answer, and the two devices
are meant to be one session, so the verb exists now.

It buys parity rather than an open door. It still needs the token, which only
a paired device holds and which is root owned here, so nothing running as you
on this machine can end a session without sudo any more than before. The cost
is worth saying plainly: a paired phone is now a second stop button, and
there is no password on it.

A paired device may set the effort block on /progress and nothing else. The
rule it relaxes is "only this machine reports progress", and the reasoning
behind that rule genuinely stops applying for one half of the body: the phone
has nothing to say about how long you worked today, and everything to say
about what you just did on the phone. The daemon decides which of the two it
is from the socket, never from a field, and the clamps in core/effort.py
decide what the claim is worth.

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
from .effort import Claim, EffectiveClock
from .history import HistoryReport
from .pairing import attempt, open_window
from .plan import FocusPlan, FocusSettings, Session, adopt, offered_start
from .state import StoredState
from .tabs import FocusedApp, TabSet, parse_focus, parse_tabs, url_to_mirror
from .tasks import Day
from .unlock import Grant
from .unlock import Request as UnlockRequest
from .unlock import clean_nonce

#: The protocol this build speaks.
#:
#: Two since the effort clock. remaining_ms kept its name and changed what it
#: counts, from time remaining to effort remaining, and an older phone
#: reading it as time would unblock its apps early: the one failure this
#: project cannot tolerate. So the number is checked rather than the field
#: being made optional, and the two halves have to be installed together.
PROTOCOL = 2

# Paths that work without a token. Only one, and it says as little as it can:
# enough for a phone to confirm what it found over mDNS is this and not some
# other service on the same port, and nothing about you or your work.
#: Paths that are answered without the token.
#:
#: /pair is here because it is how a phone gets the token in the first
#: place, which is the one request that cannot be asked to present it. It
#: is not open in any other sense: core/pairing.py will only answer it
#: while somebody at the PC has opened a window, and only from this
#: network.
OPEN_PATHS = ("/health", "/pair", "/pair/open")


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

    #: Whether the server should clear the running session.
    #:
    #: An intent rather than a write, like start, so handle() stays a
    #: function and the session file is touched in exactly one place, under
    #: the lock that stops two requests racing over it.
    stop: bool = False

    #: Today's figures to remember, when the request was one reporting them.
    #: An outcome rather than a write, so handle() stays a function and the
    #: server keeps the only mutable thing in the process.
    report: ReportedProgress | None = None

    #: The tabs open in the browser, when the request was one publishing
    #: them. Same shape and same reason as report: an intent rather than a
    #: write, and held in memory rather than written anywhere.
    tabs: TabSet | None = None

    #: Which application is in front of you, when the request said so.
    focused: FocusedApp | None = None

    #: The pairing window as it now is, when the request was about pairing.
    #:
    #: Paired with [sets_window] rather than meaning "no change" when None,
    #: because closing a window is exactly as much of an instruction as
    #: opening one and the two must not be the same value.
    window: object | None = None
    sets_window: bool = False

    #: The name and key of a device to write into the list, when a code was
    #: just accepted. A pair rather than a Device because the id and the
    #: time belong to the caller, which is also the thing that owns the
    #: file: this function decides who may come in, not what the row says.
    admits: tuple[str, str] | None = None

    #: The id of a device to drop from the list, when somebody at the PC
    #: asked for it. Its key stops working with it, which is the whole
    #: point of each device having one.
    forgets: str | None = None

    #: What the sender says it has watched you work in this session, when the
    #: request carried a claim. An intent like the rest: the daemon's loop
    #: owns the effort clock and this function does not get to move it.
    claim: Claim | None = None

    #: A browser asking for a window to be let through, when the request
    #: was one asking. An intent in the weakest sense in this file: nothing
    #: anywhere acts on it except the window, which shows it to a person.
    #: Granting is a root command, and no route reaches it.
    asked: UnlockRequest | None = None

    #: Whether the server should forget the unlocked window.
    #:
    #: Unlike every other enforcement change here, this one is performed on
    #: the word of an unauthenticated loopback caller, deliberately: it can
    #: only ever make the blocking stricter. The asymmetry is the design.
    lock: bool = False

    #: The day by day chart, when the request was one publishing it. Same
    #: shape and same reason as report: an intent rather than a write, and
    #: held in memory rather than written anywhere, because it is a cache of
    #: an activity file that already exists in the user's home.
    history: HistoryReport | None = None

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


def _address(text: str):
    """One client address, unwrapped, or None if it is not one."""
    text = (text or "").strip().strip("[]")
    if not text:
        return None
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    if getattr(parsed, "ipv4_mapped", None) is not None:
        parsed = parsed.ipv4_mapped
    return parsed


def on_my_network(address: str, mine: tuple[str, ...] = ()) -> bool:
    """
    Whether a client is on a network you control.

    Loopback counts, and so do the ranges a home router hands out, and so
    does anything sharing a /64 with one of this machine's own addresses.

    That last clause is here because of a live failure, and it is the
    interesting one. On IPv4 "same network" and "private address" are the
    same question, because every home is behind NAT. On IPv6 they are not:
    a home router hands every device a globally routable address, so a
    phone on the sofa reaches this machine from 2401:4900:... and a rule
    that only trusted private ranges refused it. The honest question is not
    "is this address private" but "is this address on my network", and the
    only machine that can answer it is this one, which is why its own
    addresses are passed in.

    A /64 because that is what a home network is given and what every
    router hands out of it. Not a guess that could be wrong by being too
    generous: a /64 is the smallest unit anybody is delegated.

    What never counts is anything that arrived from outside, which includes
    the relay: a call through the rendezvous carries the client name
    "relay" rather than an address, parses as nothing, and is refused.
    Pairing is the one thing that must never be reachable from the
    internet, because it is the thing that hands the token out.
    """
    parsed = _address(address)
    if parsed is None:
        return False
    if parsed.is_loopback or parsed.is_private:
        return True
    for local in mine:
        here = _address(local)
        if here is None or here.version != parsed.version or here.version != 6:
            continue
        if ipaddress.ip_network(f"{here}/64", strict=False).supernet_of(
            ipaddress.ip_network(f"{parsed}/128", strict=False)
        ):
            return True
    return False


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
    if from_loopback and path in (
        "/progress", "/tabs", "/focus", "/history", "/unlock", "/lock", "/devices"
    ):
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


def phase_payload(session: Session, effective_ms: int) -> dict | None:
    """
    The phase, as it travels.

    remaining_ms keeps its name and changes what it counts: it is now effort
    remaining, not time remaining. A reader cannot tell when the phase will
    end from it, because that depends on work not yet done, and the one
    honest thing to say about the wall clock is that it will be at least
    this long.
    """
    snapshot = session.snapshot(effective_ms)
    if snapshot is None:
        return None
    return {
        "kind": snapshot.kind.value,
        "index": snapshot.human_index,
        "total": snapshot.total_phases,
        "remaining_ms": snapshot.remaining_ms,
        "is_focus": snapshot.kind.is_focus,
    }


def effort_payload(clock: EffectiveClock | None, plan: FocusPlan) -> dict | None:
    """
    The effort clock as it travels, or None when there is nothing to say.

    Only what a reader needs and nothing it could enforce with: the effort
    banked, the wall clock those blocks cost, whether the clock is waiting on
    you, and when it last moved. Not the credited total and not the bank,
    which are the daemon's own accounting and would only invite a device to
    reason about what it may spend. Spending is decided here.

    None rather than zeroes when no clock has been kept for this session. A
    phone told zero would believe the session was at its beginning; a phone
    told nothing knows it has not been told, which is a different thing and
    the one it can act on safely.
    """
    if clock is None:
        return None
    return {
        "effective_ms": max(0, int(clock.effective_ms)),
        "focus_wall_ms": max(0, int(clock.focus_wall_ms)),
        "stalled": clock.stalled(plan),
        "updated_wall_ms": int(clock.updated_wall_ms),
        "moved_wall_ms": int(clock.moved_wall_ms),
    }


def session_payload(
    state: StoredState | None,
    now_wall_ms: int,
    clock: EffectiveClock | None = None,
    report: ReportedProgress | None = None,
    tabs: TabSet | None = None,
    focused: FocusedApp | None = None,
    grant: Grant | None = None,
    asked: UnlockRequest | None = None,
    relay: str = "",
) -> dict[str, Any]:
    """
    The session as it travels.

    Only the wall clock crosses the wire. Boot time is local and unrelated
    between devices, so the receiver reconstructs its own with adopt() and
    stays tamper resistant on its own terms. Sending boot time would be
    meaningless on the other side and inviting it to be used.
    """
    # The clock is the only form E travels in through this module, and the
    # phase below is derived from it here rather than being passed in beside
    # it. Both would be one fact in two places, and the day they disagreed
    # the payload would name a phase the clock was not in.
    effective_ms = clock.effective_ms if clock is not None else 0
    # Outside the session branch on purpose. The tabs are a fact about the
    # browser rather than about the session, and the phone is most likely to
    # want them when nothing is running: you put the laptop down mid article
    # and picked the phone up.
    open_tabs = tabs.to_dict() if tabs is not None and tabs.fresh(now_wall_ms) else None
    if open_tabs is not None:
        # The one url the phone should be on, decided here from everything
        # this machine knows. The phone goes on opening whatever "active"
        # says and needs no idea that applications exist.
        open_tabs["active"] = url_to_mirror(tabs, focused, now_wall_ms)
    elif focused is not None and focused.fresh(now_wall_ms) and focused.url:
        # No browser has spoken, but something mapped is in front. Worth a
        # payload of its own, or switching to the Claude app with the
        # browser shut would mirror nothing.
        open_tabs = {
            "tabs": [],
            "seen_wall_ms": int(focused.seen_wall_ms),
            "active": focused.url,
        }
    # Outside the session branch, like the tabs and for the same kind of
    # reason: an unlocked window is a fact about the browser, and the
    # extension has to be told about it on every poll whether or not a
    # session is running. Being told early costs nothing, since the rules it
    # builds are empty outside a focus phase anyway.
    unlock = unlock_payload(grant, asked, now_wall_ms)
    # A fact about this machine rather than about the session, like the tabs
    # and the unlocked window, so it is in both shapes of this payload and
    # outside the branch between them.
    #
    # It is here so that nobody has to type it twice. This machine is the one
    # that knows where its own rendezvous is, and the phone is already
    # talking to it every time they are on the same network, so the phone can
    # be told rather than asked. Always sent, empty included: the difference
    # between "I have no relay" and a daemon too old to have the idea is a
    # difference the phone acts on, and it can only tell them apart if the
    # key is there whenever the idea is.
    if state is None:
        return {
            "protocol": PROTOCOL,
            "session": None,
            "phase": None,
            "tabs": open_tabs,
            "unlock": unlock,
            "relay": relay,
        }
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
        "relay": relay,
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
        "tabs": open_tabs,
        "phase": phase_payload(state.session, effective_ms),
        # The clock itself, beside the phase derived from it. The phase is
        # what a reader draws; this is what it derives the phase from when
        # the laptop is asleep and nothing new has arrived.
        "effort": effort_payload(clock, state.session.settings.build_plan()),
        "unlock": unlock,
    }


def unlock_payload(
    grant: Grant | None,
    asked: UnlockRequest | None,
    now_wall_ms: int,
) -> dict[str, Any]:
    """
    The unlocked window, and anyone asking to be one.

    The key itself travels. It is not a secret: nothing is unlocked by
    presenting it, since the only thing that writes a grant is a root
    command, and the extension decides by comparing this against the key it
    minted and kept to itself. What a reader learns from it is that some
    window is unlocked, which is a thing this design wants shown rather than
    hidden.

    A request that has gone stale is left out rather than sent with its age,
    so the one place that decides what "pending" means is the pure function
    that says so.
    """
    pending = asked is not None and asked.pending(now_wall_ms)
    return {
        "nonce": grant.nonce if grant is not None and grant.real else "",
        "granted_wall_ms": int(grant.granted_wall_ms) if grant is not None else 0,
        "asked": bool(pending),
        "asked_nonce": asked.nonce if pending and asked is not None else "",
    }


def _body_json(body: bytes) -> Any:
    """Whatever a body decodes to, or None. Never raises."""
    try:
        return json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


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


def parse_claim(body: bytes, now_wall_ms: int) -> Claim | None:
    """
    The effort claim from a request body, or None if there is not one.

    None covers both "no effort block" and "an effort block that could not be
    read", and that is safe in the only direction that matters: no claim
    means nothing is credited, which means a focus phase lasts longer. There
    is no malformed body that makes a block end sooner, so there is nothing
    to be gained by answering 400 and throwing away the figures that arrived
    in the same request.

    The time is stamped here, not read from the body, exactly as it is for a
    progress report: a sender with a wrong clock must not be able to make its
    claim look permanently fresh, because the freshness rule is what notices
    a reporter that has stopped.
    """
    raw = _body_json(body)
    if not isinstance(raw, dict):
        return None
    block = raw.get("effort")
    if not isinstance(block, dict):
        return None
    try:
        return Claim(
            session_start_wall_ms=int(block["session_start_wall_ms"]),
            worked_ms=max(0, int(block["worked_ms"])),
            received_wall_ms=now_wall_ms,
        )
    except (KeyError, TypeError, ValueError):
        return None


def parse_start(body: bytes, now_wall_ms: int, now_boot_ms: int) -> StoredState | None:
    """
    A session to start from a request body, or None if it cannot be read.

    The start time comes from the body when the caller sent one, so a session
    that began on the phone arrives here as old as it really is instead of
    beginning again. offered_start says what is trusted and what is not, and
    adopt turns that one wall clock time into the local pair, exactly as the
    phone does with a session going the other way.
    """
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
            start=adopt(
                start_wall_ms=offered_start(raw.get("start_wall_ms"), now_wall_ms),
                now_wall_ms=now_wall_ms,
                now_boot_ms=now_boot_ms,
            ),
        ),
        allowlist=allowlist,
        # The day the caller sent, which in practice is this PC's own task
        # list coming back from the phone that was given it. The daemon runs
        # as root and cannot read your config: sudo focusctl resolves it
        # through SUDO_USER, and a service started at boot has no such thing.
        #
        # Without this a phone started session arrived with no tasks, so the
        # bars on both devices read "no tasks set" until the next session
        # started from the PC. Taking the caller's word for it is safe in a
        # way it would not be for the freeze list: the day decides what the
        # bars say, and the allowlist above decides what gets held.
        day=Day.from_dict(raw.get("day")),
    )


def handle(
    request: Request,
    state: StoredState | None,
    now_wall_ms: int,
    now_boot_ms: int,
    clock: EffectiveClock | None,
    token: str,
    report: ReportedProgress | None = None,
    tabs: TabSet | None = None,
    focused: FocusedApp | None = None,
    history: HistoryReport | None = None,
    grant: Grant | None = None,
    asked: UnlockRequest | None = None,
    relay: str = "",
    window=None,
    mine: tuple[str, ...] = (),
    devices: tuple = (),
    fresh_token: str = "",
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
    # No clock means no effort banked, which means a session is at its
    # beginning and a focus phase is held. Never wall elapsed: the readers in
    # effortread.py may guess that, and this is the answer a paired device
    # adopts and enforces from.
    effective_ms = clock.effective_ms if clock is not None else 0

    # The shared token, or any one device's own. Both, rather than only the
    # second, because the extension and focusctl use the shared one and a
    # browser is not a device you pair.
    if needs_token(request.method, path, request.from_loopback) and not (
        token_matches(request.token, token)
        or any(token_matches(request.token, one.token) for one in devices)
    ):
        return Outcome(401, {"error": "a valid token is required"})

    if path == "/progress":
        # Two senders with two different rights, on one route.
        #
        # The day's figures stay loopback only. They are the user's own
        # hours, which anything on this machine can already read out of the
        # activity file, so a token buys nothing here; and there is no reason
        # for a paired phone to be able to tell this daemon how long its
        # owner has worked, so it is refused rather than merely
        # unauthenticated.
        #
        # The effort block is open to a paired device, with the token. That
        # is the narrow relaxation the effort clock needs and it is not the
        # same decision as the one above, because the reasoning changes: "the
        # phone has nothing to say about your hours" is true, and "the phone
        # has nothing to say about what you did on the phone" is not. Either
        # device counts was a promise this route is the only place to keep.
        #
        # What the relaxation costs is bounded by the clamps rather than by
        # trust. A claim buys min(span, bank) on a clock the daemon times
        # itself, so the most a captured token buys is the wall clock
        # behaviour this app had before any of this existed. It cannot make a
        # block end sooner than that, which is the one failure that matters.
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        # Parsed first, because it is the half both senders may set, and
        # read with no regard to where the request came from. Where it came
        # from decides what is done with it, and the server decides which
        # bucket it lands in from the socket it arrived on.
        claimed = parse_claim(request.body, now_wall_ms)
        if not request.from_loopback:
            if claimed is None:
                return Outcome(
                    403, {"error": "a paired device may report only effort"}
                )
            # The rest of the body is not read at all, rather than read and
            # discarded. A phone that sent the day's figures along with its
            # claim gets the claim taken and the figures ignored, and there
            # is no path from here to the bars.
            return Outcome(200, {"accepted": True, "effort": True}, claim=claimed)
        reported = parse_report(request.body, now_wall_ms)
        if reported is None:
            return Outcome(400, {"error": "could not read the reported progress"})
        # The claim rides along on the report rather than having a route of
        # its own, because one sender saying both in one request is the only
        # arrangement where the hours on the bar and the effort on the clock
        # cannot be two different moments.
        # The answer carries the unlocked window back. The floating timer is
        # the only place a person can be asked to approve one, and a request
        # lives in the daemon's memory and is never written down, so there
        # would otherwise be no way for the timer to hear about it short of
        # polling a route of its own four times a second. This reply already
        # goes to exactly the right process on exactly the right interval.
        return Outcome(
            200,
            {
                "accepted": True,
                "effort": claimed is not None,
                "unlock": unlock_payload(grant, asked, now_wall_ms),
            },
            report=reported,
            claim=claimed,
        )

    if path == "/history":
        # The day by day chart. Loopback only to write, exactly as /progress
        # is and for the same reason: the days are the user's own hours,
        # which anything on this machine can already read out of the activity
        # file, but there is no reason for a paired phone to be able to tell
        # this daemon how long its owner worked last Tuesday.
        #
        # Reading is a different matter and is what the phone is here for, so
        # GET is allowed to anything holding the token. It is a path of its
        # own rather than another block inside /session because the phone
        # polls /session every five seconds to follow the laptop's tabs, and
        # thirty days of figures on that poll would be two kilobytes sent
        # two hundred times an hour for a screen that is opened twice a day.
        if request.method == "GET":
            if history is None or not history.fresh(now_wall_ms):
                # 404 rather than an empty chart. "Nothing has been reported"
                # and "you have never worked" are different answers, and the
                # phone has its own records to fall back on for the first.
                return Outcome(404, {"error": "no chart has been reported yet"})
            return Outcome(200, history.to_dict())
        if request.method != "POST":
            return Outcome(
                405, {"error": "method not allowed", "allowed": ["GET", "POST"]}
            )
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may report a chart"})
        reported_history = HistoryReport.from_dict(_body_json(request.body), now_wall_ms)
        if reported_history is None:
            return Outcome(400, {"error": "could not read the reported chart"})
        return Outcome(
            200,
            {"accepted": True, "days": len(reported_history.days)},
            history=reported_history,
        )

    if path == "/tabs":
        # Loopback only, whatever token is presented, exactly as /progress
        # is. The browser extension runs on this machine and can already see
        # its own tabs, so a token here would protect nothing; but there is
        # no reason for a paired phone to be able to tell this daemon what is
        # open in a browser it cannot see, so it is refused rather than
        # merely unauthenticated.
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may publish tabs"})
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        published = parse_tabs(_body_json(request.body), now_wall_ms)
        if published is None:
            return Outcome(400, {"error": "could not read the published tabs"})
        return Outcome(200, {"accepted": True, "tabs": len(published)}, tabs=published)

    if path == "/focus":
        # Loopback only, like /tabs and /progress. The floating timer runs
        # as you and can already see your screen; a paired phone has no
        # business telling this daemon what is in front of you on a machine
        # it cannot see.
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may say what is focused"})
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        said = parse_focus(_body_json(request.body), now_wall_ms)
        if said is None:
            return Outcome(400, {"error": "could not read the focused app"})
        return Outcome(200, {"accepted": True, "app": said.app}, focused=said)

    if path == "/unlock":
        # Loopback only, and a token would buy nothing: this route grants
        # nothing. It records that a browser on this machine asked, and the
        # only thing that can turn that into an exemption is a person at the
        # keyboard answering a root prompt. A phone has no business asking
        # about a browser it cannot see, so it is refused outright.
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may ask"})
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        body = _body_json(request.body)
        nonce = clean_nonce(body.get("nonce") if isinstance(body, dict) else None)
        if not nonce:
            return Outcome(400, {"error": "that is not a window key"})
        return Outcome(
            200,
            {"accepted": True, "granted": False},
            asked=UnlockRequest(nonce=nonce, asked_wall_ms=now_wall_ms),
        )

    if path == "/lock":
        # The one route that changes what is enforced without anything
        # authenticating. It can only ever block more, which is why it is
        # allowed to, and the button in the window that uses it would
        # otherwise be a password prompt charged for doing the right thing.
        if not request.from_loopback:
            return Outcome(403, {"error": "only this machine may lock"})
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed", "allowed": ["POST"]})
        return Outcome(200, {"locked": True}, lock=True)

    if path == "/health":
        if request.method != "GET":
            return Outcome(405, {"error": "method not allowed"})
        return Outcome(200, {"service": "focus", "protocol": PROTOCOL})

    # ---- pairing, which is how the token gets to a phone ----------------
    #
    # Both of these are answered without the token, because the whole point
    # of them is to hand it over. What stands in for it is in
    # core/pairing.py: a window somebody at the PC opened, two minutes, five
    # guesses, single use, and only from this network.
    if path == "/pair/open":
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed"})
        if not request.from_loopback:
            # Opening a window is a thing you do at the machine. Nothing
            # that is merely on the network gets to start one, or a stranger
            # on your wifi could open windows all day and guess at them.
            #
            # Loopback rather than the token, and that is not a hole: on
            # this machine the token file is already readable, so anything
            # that could call this could have read it instead.
            return Outcome(403, {"error": "open a window from the PC itself"})
        asked = _body_json(request.body)
        code = str(asked.get("code", "")) if isinstance(asked, dict) else ""
        try:
            opened = open_window(code, now_wall_ms)
        except ValueError as error:
            return Outcome(400, {"error": str(error)})
        return Outcome(
            200,
            {"code": opened.code, "left_ms": opened.left_ms(now_wall_ms)},
            window=opened,
            sets_window=True,
        )

    if path == "/pair":
        if request.method != "POST":
            return Outcome(405, {"error": "method not allowed"})
        asked = _body_json(request.body)
        offered = str(asked.get("code", "")) if isinstance(asked, dict) else ""
        tried = attempt(
            window, offered, now_wall_ms,
            from_local=on_my_network(request.client, mine),
        )
        if not tried.allowed:
            # 403 for all of them. Which one it was is in the words, and the
            # phone shows those; the status is the same because telling a
            # guesser apart from a latecomer by the number is free help.
            return Outcome(
                403, {"error": tried.why}, window=tried.window, sets_window=True,
            )
        # A key of its own, not the shared one. That is what makes the
        # list on the PC worth having: forgetting this phone later is
        # forgetting this phone, rather than changing the secret and
        # re-pairing everything that was using it.
        #
        # fresh_token is handed in because this function does not get to
        # generate secrets, for the same reason it does not get to read a
        # clock. With nothing handed in there is nothing to admit anybody
        # with, and it says so rather than quietly falling back to the
        # shared one.
        if not fresh_token:
            return Outcome(500, {"error": "this PC could not make a key for you"})
        asked_name = str(asked.get("name", "")) if isinstance(asked, dict) else ""
        return Outcome(
            200,
            {"token": fresh_token},
            window=tried.window,
            sets_window=True,
            admits=(asked_name, fresh_token),
        )

    # ---- the list of devices, for the window on this machine -------------
    #
    # Loopback only, and no key in the answer. Anything on this machine can
    # already read the shared token, so listing names and times is nothing
    # new; handing out every paired device's own key would be, because one
    # of those reaches this machine from outside the house.
    if path == "/devices":
        if not request.from_loopback:
            return Outcome(403, {"error": "the device list is for this machine"})
        if request.method == "GET":
            return Outcome(200, {"devices": [
                {
                    "id": one.id,
                    "name": one.name,
                    "added_wall_ms": one.added_wall_ms,
                    "last_seen_wall_ms": one.last_seen_wall_ms,
                    "last_reach": one.last_reach,
                    "seen_recently": one.seen_recently(now_wall_ms),
                }
                for one in devices
            ]})
        if request.method == "DELETE":
            asked = _body_json(request.body)
            which = str(asked.get("id", "")) if isinstance(asked, dict) else ""
            if not which:
                return Outcome(400, {"error": "which device?"})
            if not any(one.id == which for one in devices):
                # Idempotent on purpose: forgetting a device that is
                # already gone is what the caller wanted either way.
                return Outcome(200, {"forgotten": False})
            return Outcome(200, {"forgotten": True}, forgets=which)
        return Outcome(405, {"error": "method not allowed"})

    if path != "/session":
        return Outcome(404, {"error": "not found"})

    if request.method not in ("GET", "POST", "DELETE"):
        return Outcome(
            405,
            {"error": "method not allowed", "allowed": ["GET", "POST", "DELETE"]},
        )

    if request.method == "GET":
        return Outcome(
            200,
            session_payload(
                state, now_wall_ms, clock, report, tabs, focused, grant, asked,
                relay=relay,
            )
        )

    if request.method == "DELETE":
        # The body is the same shape a GET would now return, which is to say
        # no session at all, so the caller can read the answer with the
        # parser it already has instead of a second one that only ever sees
        # one reply.
        #
        # Idempotent, and it still says which of the two happened. Ending a
        # session twice, or ending one the PC had already finished, is what
        # the caller asked for either way, so neither is an error; but
        # "there was nothing to end" and "a session was ended" are different
        # facts and there is no reason to hide which.
        #
        # A finished session that has not been cleared yet is cleared too.
        # That is what focusctl stop does and for the same reason: the file
        # on disk is what makes the daemon hold apps, so leaving it behind is
        # not the harmless tidiness it looks like.
        answer = dict(session_payload(None, now_wall_ms, relay=relay))
        answer["ended"] = state is not None
        return Outcome(200, answer, stop=state is not None)

    running = state is not None and state.session.snapshot(effective_ms) is not None
    if running:
        # The same refusal the command line gives, and for the same reason:
        # replacing a running session with one whose first phase is a break
        # would end it early without the password that is meant to be needed.
        return Outcome(
            409,
            {
                "error": "a session is already running",
                "phase": phase_payload(state.session, effective_ms),
            },
        )

    requested = parse_start(request.body, now_wall_ms, now_boot_ms)
    if requested is None:
        return Outcome(400, {"error": "could not read the requested session"})

    # An offered session can no longer have finished before it is saved, and
    # the refusal that used to stand here has gone with the reason for it.
    # A session's progress is the effort banked into it, an offered one has
    # banked none, so however old the start time is the plan is at its
    # beginning. The start time is identity now, not progress. A test pins
    # the new answer rather than leaving the old one to be rediscovered.

    return Outcome(
        200,
        # No clock: an offered session has banked no effort, whatever its
        # start time says. The start time is identity, not progress.
        session_payload(requested, now_wall_ms, relay=relay),
        start=requested,
    )
