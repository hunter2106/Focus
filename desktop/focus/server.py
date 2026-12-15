"""
The session API over HTTP, so the phone and the PC can share one session.

The server does no deciding. It reads a request off the socket, hands it to
core/api.handle(), and performs the one side effect that function may ask for.
Everything about who may do what lives there, as values, with tests.

Deliberately plain HTTP on the local network, and that is a real limitation
rather than an oversight. The token travels in a header, so anyone able to
watch the traffic on your wifi could capture it, and with it they can both
start a session and end one. Ending used to be impossible over the network,
which made the weak transport cheap; now that a paired phone can stop a
session, a captured token is worth more than it was. Signing each request
instead would be better and is not here.
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

import secrets

from .addresses import lan_addresses
from .core.devices import admit, forget
from .claims import LOCAL, REMOTE, ClaimBox
from .core.access import AccessLog
from .core.api import Request, handle, is_loopback
from .daemon import now_boot_ms, now_wall_ms
from .store import (
    TOKEN_BYTES,
    DeviceStore,
    EffectiveStore,
    SessionStore,
    TokenStore,
    UnlockStore,
)

DEFAULT_PORT = 46337
TOKEN_HEADER = "X-Focus-Token"

# "::" rather than "0.0.0.0", so one socket serves both families. The daemon
# advertises an IPv4 and an IPv6 address over mDNS, and a phone is as likely
# to resolve the IPv6 one first. Binding 0.0.0.0 meant the address it chose
# refused the connection, which is what this looked like in practice: the
# phone found the PC and then could not reach it.
DEFAULT_HOST = "::"

# Enough for a session and an allowlist with room to spare, and small enough
# that a body which is not one of those is rejected before being read.
MAX_BODY = 64 * 1024


def describe_reach(client: str) -> str:
    """
    How a device got here, in the words the window shows.

    The relay names itself; everything else is an address, and the only
    thing worth saying about an address is whether it is this machine.
    """
    if client == "relay":
        return "over the internet"
    return "on this machine" if is_loopback(client) else "on this network"


def address_family_for(host: str) -> int:
    """
    The socket family a host string needs.

    A colon means an IPv6 literal, including "::" for every address. Anything
    else is treated as IPv4, so an explicitly requested 0.0.0.0 or a single
    interface address still works as asked.
    """
    return socket.AF_INET6 if ":" in host else socket.AF_INET


class DualStackServer(ThreadingHTTPServer):
    """
    An HTTP server that accepts IPv4 and IPv6 on one socket.

    IPV6_V6ONLY is cleared so an IPv6 socket also serves IPv4, which arrives
    mapped as ::ffff:a.b.c.d. Without that, "::" would refuse every IPv4
    client and "0.0.0.0" every IPv6 one, and the daemon advertises both.
    """

    def __init__(self, address, handler, family: int):
        self.address_family = family
        super().__init__(address, handler)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                # A kernel with IPv6 disabled, where IPv4 only is the only
                # option anyway. Not worth refusing to start over.
                pass
        super().server_bind()


class SessionServer:
    """
    The API, on a thread of its own.

    Session writes are taken under a lock, because two requests arriving
    together could otherwise both see no session running and both start one.
    Reads need no lock: a session is replaced by an atomic rename, so a reader
    sees either the whole old file or the whole new one.
    """

    def __init__(
        self,
        session_store: SessionStore,
        token_store: TokenStore,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        log: Callable[[str], None] | None = None,
        clocks: EffectiveStore | None = None,
        claims: ClaimBox | None = None,
        unlocks: UnlockStore | None = None,
        relay: str = "",
        devices: DeviceStore | None = None,
    ):
        self.session_store = session_store
        self.token_store = token_store
        self.clocks = clocks if clocks is not None else EffectiveStore()
        self.unlocks = unlocks if unlocks is not None else UnlockStore()
        #: This machine's rendezvous, passed on to anything that asks what
        #: the session is, so a paired phone never has to be told by hand.
        self.relay = relay
        #: The phones this daemon has let in. Read on every request that
        #: needs a token, because a device forgotten in the window has to
        #: stop working on the next request rather than at the next
        #: restart, which is the whole promise of a Forget button.
        self.devices = devices if devices is not None else DeviceStore()
        # The daemon's box when it has one. A box of its own otherwise, so
        # that a server built alone in a test accepts claims and drops them
        # rather than refusing to take one.
        self.claims = claims if claims is not None else ClaimBox()
        self.host = host
        self.port = port
        self.log = log or (lambda message: print(message, flush=True))
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._report = None
        self._tabs = None
        self._focused = None
        self._history = None
        #: The last browser to ask for a window, and when it asked. In
        #: memory and nowhere near the disk: a request is not a grant, and
        #: the one thing that stops it quietly becoming one is that nothing
        #: here can write the file that holds a grant.
        self._asked = None
        #: The pairing window, while one is open. In memory and nowhere
        #: else: a window is a thing somebody is doing right now, and one
        #: that survived a restart would be a door left open by a process
        #: that is no longer running.
        self._window = None
        self._access = AccessLog()

    def note_access(self, method: str, path: str, status: int, client: str) -> None:
        """
        Fold one answered request into the access log, and write a line only
        if that request said something new.

        The daemon used to log every request. The floating timer posts the
        figures every fifteen seconds, so the journal filled with lines
        saying that something routine had gone as expected, and the night the
        machine locked up hard the last fourteen lines before it died were
        fourteen successful POSTs. core/access.py holds the rule; this holds
        the lock.
        """
        with self._lock:
            self._access, line = self._access.note(
                method=method,
                path=path,
                status=status,
                client=client,
                now_wall_ms=now_wall_ms(),
            )
        if line:
            self.log(line)

    def clock_for(self, state):
        """
        The effort clock for a session, or None.

        Read from the file the daemon writes, which makes this answer a few
        seconds stale and never ahead. No fallback to wall elapsed, unlike
        the readers in effortread.py: this is what a paired phone adopts and
        enforces from, so guessing it would export the escape hatch to
        another device.
        """
        if state is None:
            return None
        return self.clocks.for_session(state.session.start.wall_ms)

    def respond_to(self, request: Request) -> tuple[int, dict]:
        """The whole request path, minus the socket. Used directly by tests."""
        with self._lock:
            report = self._report
            tabs = self._tabs
            focused = self._focused
            history = self._history
            asked = self._asked
            window = self._window
        known = self.devices.load()
        state = self.session_store.load()
        outcome = handle(
            request=request,
            state=state,
            now_wall_ms=now_wall_ms(),
            now_boot_ms=now_boot_ms(),
            clock=self.clock_for(state),
            token=self.token_store.read(),
            report=report,
            tabs=tabs,
            focused=focused,
            history=history,
            grant=self.unlocks.load(),
            asked=asked,
            relay=self.relay,
            window=window,
            # Asked fresh rather than cached. It is two UDP sockets that
            # send nothing, it only happens on a pairing request, and an
            # address cached at boot is wrong the first time the laptop
            # changes network, which is the moment somebody is most likely
            # to be pairing a phone.
            mine=lan_addresses(),
            devices=known,
            # Made here, because core/api.py does not get to generate
            # secrets any more than it gets to read a clock, and only for
            # the one path that could possibly need it.
            fresh_token=(
                secrets.token_urlsafe(TOKEN_BYTES)
                if request.path.split("?", 1)[0].rstrip("/") == "/pair" else ""
            ),
        )
        if outcome.admits is not None:
            name, key = outcome.admits
            with self._lock:
                admitted, _ = admit(
                    self.devices.load(), name, key, now_wall_ms(),
                    secrets.token_hex(8), reach=describe_reach(request.client),
                )
                self.devices.save(admitted)
            self.log(f"paired: {name}")
        if outcome.forgets is not None:
            with self._lock:
                self.devices.save(forget(self.devices.load(), outcome.forgets))
            self.log("forgot a device")
        if outcome.sets_window:
            # Set rather than cleared, because closing a window is as much
            # an instruction as opening one: a wrong guess spends a try and
            # the fifth one shuts it.
            with self._lock:
                self._window = outcome.window
        if outcome.focused is not None:
            with self._lock:
                self._focused = outcome.focused
        if outcome.tabs is not None:
            # In memory and nowhere else, like the figures above. A root
            # owned file listing everything open in your browser is not a
            # thing this project is going to put on disk, and the browser
            # already knows: this is a cache of that, for the phone.
            with self._lock:
                self._tabs = outcome.tabs
        if outcome.claim is not None:
            # Bucketed by the socket, never by anything in the body. A sender
            # that could name its own bucket could pose as several witnesses
            # and raise the maximum combine() takes, which is the one number
            # the whole clamp is protecting.
            self.claims.note(
                LOCAL if request.from_loopback else REMOTE, outcome.claim
            )
        if outcome.report is not None:
            # In memory and nowhere else, on purpose. These are a cache of a
            # file that already exists in the user's home: writing a second
            # copy as root would make two answers to one question, and the
            # root owned one would be the stale one every time.
            with self._lock:
                self._report = outcome.report
        if outcome.history is not None:
            # In memory, like the figures above, and for the same reason: the
            # days are a cache of a file in the user's home, and a root owned
            # second copy would be the stale answer every time.
            with self._lock:
                self._history = outcome.history
        if outcome.asked is not None:
            # Remembered, and that is all. Nothing downstream of this line
            # unblocks anything: the window shows it to a person, and the
            # person answers a root prompt. Keeping the asking and the
            # granting in different processes, with a password between them,
            # is the whole reason this is not simply applied here.
            with self._lock:
                self._asked = outcome.asked
        if outcome.lock:
            # Performed on the word of an unauthenticated caller, which
            # nothing else here is. It only ever blocks more.
            try:
                self.unlocks.clear()
            except OSError as error:
                self.log(f"api: could not lock the browser window: {error}")
            else:
                with self._lock:
                    self._asked = None
                self.log("api: the unlocked browser window was locked again")
        if outcome.stop:
            # Clearing the file is the whole of stopping. The daemon releases
            # whatever it was holding on its next tick, which is the same
            # path sudo focusctl stop takes, so there is one way a session
            # ends rather than two that have to agree.
            with self._lock:
                self.session_store.clear()
            self.log("api: a paired device ended the session")
        if outcome.start is not None:
            with self._lock:
                # Checked again under the lock, since the decision was made
                # outside it and another request may have started a session in
                # between.
                current = self.session_store.load()
                running = self.clock_for(current)
                if current is not None and current.session.snapshot(
                    running.effective_ms if running is not None else 0
                ) is not None:
                    return 409, {"error": "a session is already running"}
                self.session_store.save(outcome.start)
            task = outcome.start.allowlist.task or "no task named"
            self.log(f"api: started a session over the network: {task}")
        return outcome.status, outcome.payload

    def start(self) -> int:
        """Begin serving, and report the port actually bound."""
        family = address_family_for(self.host)
        server = DualStackServer((self.host, self.port), _make_handler(self), family)
        server.daemon_threads = True
        self._server = server
        self.port = server.server_address[1]
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        self.log(f"api: listening on {self.host}:{self.port}")
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def _make_handler(owner: SessionServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "focus"
        sys_version = ""

        def _token(self) -> str | None:
            presented = self.headers.get(TOKEN_HEADER)
            if presented:
                return presented.strip()
            # Bearer as well, since that is what most clients reach for.
            authorization = self.headers.get("Authorization", "")
            if authorization.lower().startswith("bearer "):
                return authorization[7:].strip()
            return None

        def _body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return b""
            if length <= 0 or length > MAX_BODY:
                return b""
            return self.rfile.read(length)

        def _serve(self) -> None:
            client = self.client_address[0] if self.client_address else ""
            status, payload = owner.respond_to(
                Request(
                    method=self.command,
                    path=self.path,
                    token=self._token(),
                    body=self._body(),
                    client=client,
                )
            )
            owner.note_access(self.command, self.path, status, client)
            body = (json.dumps(payload) + "\n").encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = _serve
        do_POST = _serve
        do_PUT = _serve
        do_PATCH = _serve
        do_DELETE = _serve
        do_HEAD = _serve

        def log_message(self, fmt: str, *args) -> None:
            # Silent. What is worth saying about an answered request is
            # decided in _serve from the method, path and status as values,
            # rather than by formatting a line here and parsing it back. The
            # headers are never logged either way, so the token cannot reach
            # the journal.
            return

        def log_error(self, fmt: str, *args) -> None:
            # Not silent. This fires for the requests that never reach
            # _serve at all, a malformed request line or an unsupported
            # version, which the base class answers by itself. Those are rare
            # and every one of them is worth seeing.
            owner.log(f"api: {self.address_string()} {fmt % args}")

    return Handler
