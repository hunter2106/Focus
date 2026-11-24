"""
The session API over HTTP, so the phone and the PC can share one session.

The server does no deciding. It reads a request off the socket, hands it to
core/api.handle(), and performs the one side effect that function may ask for.
Everything about who may do what lives there, as values, with tests.

Deliberately plain HTTP on the local network, and that is a real limitation
rather than an oversight. The token travels in a header, so anyone able to
watch the traffic on your wifi could capture it and start sessions. They could
not end one, because the API has no way to, and starting a focus session on
someone else's behalf is a prank rather than a breach. Signing each request
instead would be better and is not here.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .core.api import Request, handle
from .daemon import now_boot_ms, now_wall_ms
from .store import SessionStore, TokenStore

DEFAULT_PORT = 46337
TOKEN_HEADER = "X-Focus-Token"

# Enough for a session and an allowlist with room to spare, and small enough
# that a body which is not one of those is rejected before being read.
MAX_BODY = 64 * 1024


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
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
        log: Callable[[str], None] | None = None,
    ):
        self.session_store = session_store
        self.token_store = token_store
        self.host = host
        self.port = port
        self.log = log or (lambda message: print(message, flush=True))
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def respond_to(self, request: Request) -> tuple[int, dict]:
        """The whole request path, minus the socket. Used directly by tests."""
        outcome = handle(
            request=request,
            state=self.session_store.load(),
            now_wall_ms=now_wall_ms(),
            now_boot_ms=now_boot_ms(),
            token=self.token_store.read(),
        )
        if outcome.start is not None:
            with self._lock:
                # Checked again under the lock, since the decision was made
                # outside it and another request may have started a session in
                # between.
                current = self.session_store.load()
                if current is not None and current.session.snapshot(
                    now_wall_ms(), now_boot_ms()
                ) is not None:
                    return 409, {"error": "a session is already running"}
                self.session_store.save(outcome.start)
            task = outcome.start.allowlist.task or "no task named"
            self.log(f"api: started a session over the network: {task}")
        return outcome.status, outcome.payload

    def start(self) -> int:
        """Begin serving, and report the port actually bound."""
        server = ThreadingHTTPServer((self.host, self.port), _make_handler(self))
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
            status, payload = owner.respond_to(
                Request(
                    method=self.command,
                    path=self.path,
                    token=self._token(),
                    body=self._body(),
                )
            )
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
            # Through the daemon's logger, and never the headers, so the token
            # cannot end up in the journal.
            owner.log(f"api: {self.address_string()} {fmt % args}")

    return Handler
