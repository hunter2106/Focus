"""
Signing in, on this machine, with a browser and a socket.

Every decision is in focus/core/account.py, which is pure. This is the
plumbing around it: a one shot listener on loopback, a browser pointed at
the project, and a file in the user's own home.

The file is deliberately not in /etc/focus beside the daemon's. Everything
there belongs to root and describes this machine. This describes a person,
it is read and written by the window running as them, and root has no use
for it: the relay gate reads whoever is calling, and the caller is the
phone. Putting a user's credentials in root's directory would mean either
the window runs as root or the file is world readable, and neither is a
trade worth making for a thing root does not want.
"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from datetime import datetime

from .core.billing import Billing, Plan
from .core.account import (
    ACCOUNT_KEY,
    RENEWED,
    SPENT,
    UNREACHABLE,
    worth_renewing,
    ACCOUNT_PROJECT,
    LOOPBACK_HOST,
    LOOPBACK_PATH,
    LOOPBACK_PORT,
    LANDING_HTML,
    NOT_OURS,
    REFUSED,
    Returned,
    SIGNED_IN,
    Session,
    read_return,
    renewable,
    signin_url,
    usable,
)

#: How long the window waits with the socket open. Long enough to find a
#: password manager and a second factor, short enough that a forgotten tab
#: does not hold the port all afternoon.
WAIT_SECONDS = 180

TIMEOUT_SECONDS = 10


def account_path() -> pathlib.Path:
    """Where this user's account is remembered."""
    base = os.environ.get("XDG_STATE_HOME")
    root = pathlib.Path(base) if base else pathlib.Path.home() / ".local" / "state"
    return root / "focus" / "account.json"


class AccountStore:
    """The signed in account, in the user's own state directory, 0600."""

    def __init__(self, path: pathlib.Path | str | None = None):
        self.path = pathlib.Path(path) if path else account_path()

    def load(self) -> tuple[Session | None, str]:
        """The session and the email, or (None, "") for anything unreadable."""
        try:
            said = json.loads(self.path.read_text())
            access = str(said["access"])
        except (OSError, ValueError, KeyError, TypeError):
            return None, ""
        if not access.strip():
            return None, ""
        return (
            Session(
                access=access,
                refresh=str(said.get("refresh", "")),
                until=int(said.get("until", 0)),
            ),
            str(said.get("email", "")),
        )

    def save(self, session: Session, email: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "access": session.access,
            "refresh": session.refresh,
            "until": session.until,
            "email": email,
        }))
        os.chmod(temporary, 0o600)
        temporary.replace(self.path)

    def forget(self) -> None:
        """Signs out here. Touches nothing the daemon owns."""
        try:
            self.path.unlink()
        except OSError:
            pass


class _Landing(BaseHTTPRequestHandler):
    """Serves the page, then takes the fragment the page hands back."""

    #: Filled in by sign_in before the server starts.
    caught: list = []

    def log_message(self, *args) -> None:
        """Quiet. This is a window, not a web server."""

    def do_GET(self) -> None:
        if self.path.split("?")[0] != LOOPBACK_PATH:
            self.send_error(404)
            return
        body = LANDING_HTML.encode()
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/handback":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("content-length", "0"))
        except ValueError:
            size = 0
        fragment = self.rfile.read(min(size, 8192)).decode("utf-8", "replace")
        got = read_return(fragment, int(time.time() * 1000))
        self.caught.append(got)
        # The page shows a different message for each, so the status is
        # the answer rather than decoration.
        self.send_response(200 if got.what == SIGNED_IN else 400)
        self.send_header("content-length", "0")
        self.end_headers()


def sign_in(open_browser=webbrowser.open, wait_seconds: int = WAIT_SECONDS) -> Returned:
    """
    Sign in with Google, and hand back what came of it.

    Blocks until the browser comes back, the wait runs out, or the port
    turns out to be taken. Never raises for any of those: each is a thing
    to show somebody, not a crash.
    """
    caught: list = []
    handler = type("_Caught", (_Landing,), {"caught": caught})
    try:
        server = HTTPServer((LOOPBACK_HOST, LOOPBACK_PORT), handler)
    except OSError:
        # The port is fixed because the project's allow list names it, so
        # this is a real possibility and it has to be said rather than
        # retried somewhere else that would then be refused.
        return Returned(REFUSED, why=(
            f"Something else is using port {LOOPBACK_PORT}. "
            "Sign in needs it for a moment."
        ))

    server.timeout = 1
    try:
        open_browser(signin_url())
        until = time.monotonic() + wait_seconds
        while not caught and time.monotonic() < until:
            server.handle_request()
    finally:
        server.server_close()

    if not caught:
        return Returned(REFUSED, why="Nothing came back from the browser.")
    return caught[-1]


def email_of(access: str) -> str:
    """The address on the account, or empty if it could not be had."""
    _, _, said = _ask("GET", "/auth/v1/user", access, None)
    return str(said.get("email", "")) if said else ""


def renew(refresh: str, now_ms: int) -> tuple[str, Session | None]:
    """
    Renew a session, and say which of the three things happened.

    The caller has to be able to tell a spent token from an unreachable
    project, because one means sign out and the other means wait. This
    used to return None for both, which made a lost network look exactly
    like a revoked account.
    """
    reached, status, said = _ask(
        "POST", "/auth/v1/token?grant_type=refresh_token", None,
        json.dumps({"refresh_token": refresh}).encode(),
    )
    if not reached:
        return UNREACHABLE, None
    # A 5xx is the project having a bad minute, not a verdict on the
    # token. Only an answer that refuses the token itself is final.
    if status >= 500:
        return UNREACHABLE, None
    if not said or not said.get("access_token"):
        return SPENT, None
    return RENEWED, Session(
        access=str(said["access_token"]),
        # A project may hand back a new refresh token or keep the old one.
        # Dropping the old one when it does not is how an account signs
        # itself out an hour later for no visible reason.
        refresh=str(said.get("refresh_token") or refresh),
        until=now_ms + int(said.get("expires_in", 3600)) * 1000,
    )


def billing(access: str) -> Billing | None:
    """
    What the database says about this account's billing.

    One call to a function that answers only about whoever is asking.
    The window does not work out entitlement from a status and a date:
    that rule is in the database, the relay asks it too, and a second
    copy here is a second copy to disagree with.

    None means it could not be asked, which is not the same as having
    no subscription and must not be shown as one.
    """
    reached, status, said = _ask("POST", "/rest/v1/rpc/my_billing", access, b"{}")
    if not reached or status not in range(200, 300):
        return None
    rows = said if isinstance(said, list) else []
    # No row is what an account that has never subscribed looks like,
    # and it means exactly what "none" means.
    if not rows:
        return Billing(status="none")
    row = rows[0]
    return Billing(
        status=str(row.get("status") or "none"),
        plan_code=str(row.get("plan_code") or ""),
        current_period_end=_when(row.get("current_period_end")),
        cancel_at_period_end=bool(row.get("cancel_at_period_end")),
        grace_until=_when(row.get("grace_until")),
        entitled=bool(row.get("entitled")),
    )


def plans() -> list[Plan]:
    """
    The plans on sale, so a price is never typed into a window.

    No token: prices are public, and a signed out window showing what
    the relay costs is the point of showing it.

    A list, not one row. The moment a second term existed, a lookup that
    took the first row started quietly hiding the other one, and nothing
    would have said so.
    """
    reached, status, said = _ask(
        "GET",
        "/rest/v1/plans?select=code,minor_units,currency,period"
        "&active=is.true&order=sort.asc",
        None, None,
    )
    if not reached or status not in range(200, 300) or not said:
        return []
    return [
        Plan(
            code=str(row.get("code") or ""),
            minor_units=int(row.get("minor_units") or 0),
            currency=str(row.get("currency") or ""),
            period=str(row.get("period") or "month"),
        )
        for row in said
    ]


def start_checkout(access: str, plan_code: str) -> tuple[str, str]:
    """
    Ask the relay to start a subscription, and get back a link to pay.

    Returns (url, trouble): exactly one of the two is filled.

    The account id is not sent. The function works it out from the
    token, because a caller who could name the owner could buy a
    subscription for somebody else, or attach their own payment to
    another account; and this machine is a caller like any other.
    """
    reached, status, said = _ask(
        "POST", "/functions/v1/billing/checkout", access, {"plan": plan_code},
    )
    if not reached:
        return "", "Could not reach the payment service. Nothing has been charged."
    if status in range(200, 300) and isinstance(said, dict) and said.get("url"):
        return str(said["url"]), ""
    # The function passes the processor's own sentence through, which
    # tells somebody what to do in a way a status code never does.
    trouble = ""
    if isinstance(said, dict):
        trouble = str(said.get("error") or "")
    return "", trouble or "That could not be started. Nothing has been charged."


def stop_subscription(access: str) -> tuple[bool, str]:
    """
    Ask the relay to cancel, at the end of what was paid for.

    Returns (stopped, trouble). The subscription is never named from
    here: the relay finds it from the token, because a caller who could
    name a subscription could cancel somebody else's.
    """
    reached, status, said = _ask("POST", "/functions/v1/billing/cancel", access, {})
    if not reached:
        return False, "Could not reach the payment service. Nothing has changed."
    if status in range(200, 300):
        return True, ""
    trouble = ""
    if isinstance(said, dict):
        trouble = str(said.get("error") or "")
    return False, trouble or "That could not be cancelled. Nothing has changed."


#: How many fractional digits datetime.fromisoformat will take on the
#: oldest Python this supports.
FRACTION_DIGITS = 6


def _when(said) -> int | None:
    """
    An ISO timestamp in milliseconds, or None.

    The padding is not decoration. Postgres writes however many
    fractional digits the value needed, so a timestamp comes back as
    `19:39:17.69553+00:00` with five of them, and Python 3.10's
    fromisoformat accepts only three or six. This returned None for
    every real timestamp the database sent, which reads as an open
    ended subscription, which is the most generous way to be wrong.

    None stays None rather than becoming zero, because a zero here is
    1970, which reads as long expired.
    """
    if not said:
        return None
    text = str(said).strip().replace("Z", "+00:00")
    if "." in text:
        head, _, rest = text.partition(".")
        digits = ""
        for character in rest:
            if not character.isdigit():
                break
            digits += character
        text = head + "." + digits.ljust(FRACTION_DIGITS, "0")[:FRACTION_DIGITS] \
             + rest[len(digits):]
    try:
        return int(datetime.fromisoformat(text).timestamp() * 1000)
    except (ValueError, TypeError):
        return None


def sign_out(access: str) -> None:
    """Tells the project to forget this session. Best effort, on purpose."""
    _ask("POST", "/auth/v1/logout", access, b"")


def fresh(store: AccountStore, now_ms: int) -> tuple[Session | None, str]:
    """
    The stored session, renewed if it needed it, and the email.

    Returns (None, "") once there is nothing left worth keeping, having
    already forgotten it, so a caller has one thing to check.
    """
    session, email = store.load()
    if session is None:
        return None, ""
    # Renewed before it expires, not after. Waiting until the token is
    # unusable makes the first attempt the last one, and a refresh token
    # can only be spent once.
    if worth_renewing(session, now_ms):
        if not renewable(session):
            store.forget()
            return None, ""
        what, renewed = renew(session.refresh, now_ms)
        if what == SPENT:
            store.forget()
            return None, ""
        if what == UNREACHABLE:
            # Kept, not forgotten. The token may still have minutes left
            # on it, and even once it does not, being signed out because
            # the wifi dropped is not recoverable the way a stale token
            # is.
            return session, email
        session = renewed
        store.save(session, email)
    if not email:
        email = email_of(session.access)
        if email:
            store.save(session, email)
    return session, email


def _ask(
    method: str, path: str, access: str | None, body: bytes | None,
) -> tuple[bool, int, dict | None]:
    """
    (reached, status, body). Reached says whether anything answered at
    all, which is the thing callers could not tell before.
    """
    request = urllib.request.Request(ACCOUNT_PROJECT + path, method=method, data=body)
    request.add_header("apikey", ACCOUNT_KEY)
    if access:
        request.add_header("Authorization", f"Bearer {access}")
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
            return True, answer.status, json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as refused:
        # It answered, and the answer was no. That is a verdict, and the
        # caller is entitled to know it was one.
        return True, refused.code, None
    except (urllib.error.URLError, OSError, ValueError, socket.timeout):
        return False, 0, None
