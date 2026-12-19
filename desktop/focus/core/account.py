"""
Signing in on the PC, as values.

The account exists for one reason: the relay costs money to run, and
somebody has to be paying for it. Nothing else here needs one, and the
window has to keep saying so, because a timer that asks for a Google
account before it will start is a timer nobody should trust.

The PC's half of this is not the phone's. A phone has a browser that can
hand an answer straight back to an app through a scheme of its own; a
Python process has no such thing. So it does what every desktop sign in
does: it listens on loopback for a moment, sends the browser somewhere
that will come back to it, and shuts the socket again.

The awkward part, and the reason the landing page below exists: the
tokens come back in the **fragment**, and a fragment is the one part of a
URL a browser never sends to a server. Listening on loopback is therefore
not enough on its own. The page served at the end of the redirect has to
read its own address in the browser and hand the fragment back over a
second request. That is not a trick; it is the only way, and it is why
the page is part of this module rather than an afterthought in the
server.

Nothing here opens a socket, reads a clock or spawns a browser.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, unquote_plus

#: The project the accounts live in. Fixed, unlike the relay address,
#: which anybody can stand up for themselves: this is where the accounts
#: and the subscriptions are, and there is one of it.
ACCOUNT_PROJECT = "https://cldgjoksfrezetafghct.supabase.co"
#: The publishable key, which is meant to be in here. It names the project
#: and opens nothing on its own; the row level policies do that work.
ACCOUNT_KEY = "sb_publishable_whnkB3RQzaA7NuqcpY0Fng_clIGR0VW"

#: Whether signing in is required to open the app at all.
#:
#: Off while Focus itself is being built. The gate is still here, whole
#: and tested both ways: a signed out window shows the card instead of
#: the sign in door, and that is the only difference. Flip this to True
#: to put the door back.
#:
#: A flag rather than deleted code, because the gate took a while to
#: get right (the stack has to be settled after show_all(), not before)
#: and writing it a second time would mean finding that out again.
#:
#: Nothing about the relay changes either way. The relay asks the
#: database who is entitled, and an unsigned window has no token to
#: send it, so turning this off opens the window and not the relay.
GATE = False

#: Where the browser comes back to.
#:
#: A fixed port, not a free one. The project has to list this address
#: before it will redirect to it, and a list cannot name a port picked at
#: random. The cost is that sign in fails while something else holds the
#: port, which is said plainly rather than worked around, because the
#: alternative is a wildcard in the project's allow list and that is a
#: worse thing to own.
LOOPBACK_HOST = "127.0.0.1"
LOOPBACK_PORT = 8732
LOOPBACK_PATH = "/done"
#: What the project is told to come back to. localhost rather than the
#: address it resolves to, because that is the spelling the allow list
#: holds and the two have to match exactly.
REDIRECT = f"http://localhost:{LOOPBACK_PORT}{LOOPBACK_PATH}"

#: A minute of headroom on every token. One that expires between the check
#: and the request it was checked for reads as being signed out, and
#: nothing downstream can tell that apart from a real refusal.
HEADROOM_MS = 60_000

#: How long before expiry a session is worth renewing.
#:
#: Renewing only once a token has already expired is cutting it far too
#: fine. A refresh token can be used once, so every renewal has to land;
#: one attempted on a train, against a project that has already tidied
#: the session away, is a sign out rather than a retry. Ten minutes is
#: enough slack to catch a bad network two or three times before the
#: thing being renewed is gone.
RENEW_BEFORE_MS = 600_000


@dataclass(frozen=True)
class Session:
    """A signed in session, as much of one as this ever holds."""

    access: str
    refresh: str
    #: Milliseconds, the same clock as everything else here.
    until: int


#: What came of trying to renew a session.
#:
#: Three outcomes, not two, and the difference between the last two is
#: the whole point. "The project says this token is dead" means sign out.
#: "I could not reach the project" means try again later and change
#: nothing. Treating them alike means a train tunnel signs you out, and
#: with a door in front of the app a train tunnel locks you out of your
#: own timer.
RENEWED = "renewed"
SPENT = "spent"
UNREACHABLE = "unreachable"

RENEWALS = (RENEWED, SPENT, UNREACHABLE)

#: The browser came back with a session.
SIGNED_IN = "signed-in"
#: Google or the project said no, in words worth showing.
REFUSED = "refused"
#: Not a sign in at all. Something else asked for the page.
NOT_OURS = "not-ours"

RETURNS = (SIGNED_IN, REFUSED, NOT_OURS)


@dataclass(frozen=True)
class Returned:
    what: str
    session: Session | None = None
    why: str = ""


def signin_url(base: str = ACCOUNT_PROJECT, redirect: str = REDIRECT) -> str:
    """The address to open in a browser to sign in with Google."""
    return (
        base.rstrip("/")
        + "/auth/v1/authorize?provider=google&redirect_to="
        + quote(redirect, safe="")
    )


def read_return(fragment: str, now_ms: int) -> Returned:
    """
    Read what the browser handed back.

    [fragment] is the part after the hash, with no hash. A refusal has to
    be told apart from a page that was simply asked for: saying "sign in
    failed" to somebody who never tried is worse than saying nothing.
    """
    said = fields_of(fragment)

    refused = said.get("error_description") or said.get("error")
    if refused:
        return Returned(REFUSED, why=refused)

    access = said.get("access_token", "")
    if not access.strip():
        return Returned(NOT_OURS)

    try:
        lasts = int(said.get("expires_in", "3600"))
    except ValueError:
        lasts = 3600
    return Returned(
        SIGNED_IN,
        session=Session(
            access=access,
            refresh=said.get("refresh_token", ""),
            until=now_ms + lasts * 1000,
        ),
    )


def usable(session: Session | None, now_ms: int) -> bool:
    """Is this worth sending, or does it need renewing first?"""
    return bool(
        session
        and session.access.strip()
        and session.until - now_ms > HEADROOM_MS
    )


def worth_renewing(session: Session | None, now_ms: int) -> bool:
    """
    Is it time to renew, while there is still room to fail and try again?

    Deliberately not the same question as [usable]. A session can be
    perfectly usable and still be worth renewing, and waiting until it
    is unusable means the first attempt is also the last.
    """
    return bool(
        session
        and session.access.strip()
        and session.until - now_ms < RENEW_BEFORE_MS
    )


def renewable(session: Session | None) -> bool:
    """Can this be renewed rather than signed in again?"""
    return bool(session and session.refresh.strip())


def fields_of(fragment: str) -> dict:
    """The `a=b&c=d` of a fragment, decoded, ignoring anything shapeless."""
    out = {}
    for part in fragment.lstrip("#").split("&"):
        if "=" not in part:
            continue
        name, _, value = part.partition("=")
        if name:
            out[name] = unquote_plus(value)
    return out


#: The page the browser lands on, which hands the fragment back.
#:
#: Everything it needs is in the address bar, and none of it reached the
#: server, which is the whole reason this exists. It posts the fragment to
#: the same loopback port it was served from, then says the one thing a
#: person wants to read at that point, which is that they can close it.
#:
#: It is plain and offline on purpose: no font, no image, no request to
#: anywhere but the port it came from. A sign in page that fetches from
#: the internet is a sign in page that hangs when the internet is the
#: thing that just went wrong.
LANDING_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Focus</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #06070a; color: #f2f5f9;
         font: 15px/1.6 ui-sans-serif, system-ui, sans-serif; }
  .box { text-align: center; padding: 32px 36px; border: 1px solid #262d3a;
         border-radius: 12px; background: #0d1016; max-width: 34ch; }
  h1 { font-size: 19px; margin: 0 0 10px; }
  p { margin: 0; color: #97a1b2; font-size: 13.5px; }
  .bad { color: #ff8a1f; }
</style></head>
<body><div class="box" id="box">
  <h1 id="head">Signing you in</h1>
  <p id="note">One moment.</p>
</div>
<script>
  // The tokens are in the fragment, which never reached the server that
  // sent this page. Hand them back over a request that can carry them.
  var said = location.hash.slice(1);
  fetch('/handback', { method: 'POST', body: said }).then(function (answer) {
    var ok = answer.ok;
    document.getElementById('head').textContent = ok ? 'Signed in' : 'That did not work';
    document.getElementById('head').className = ok ? '' : 'bad';
    document.getElementById('note').textContent = ok
      ? 'You can close this tab and go back to Focus.'
      : 'Go back to Focus and try again.';
  }).catch(function () {
    document.getElementById('head').textContent = 'Focus is not listening';
    document.getElementById('head').className = 'bad';
    document.getElementById('note').textContent =
      'It stopped waiting. Start the sign in again from the window.';
  });
</script></body></html>
"""
