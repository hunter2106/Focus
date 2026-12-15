"""
Pairing with six digits instead of sixty four characters.

The token is a long random string because it has to be; typing it into a
phone is not. So the token stops being the thing a person handles. Somebody
at the PC opens a window with `focusctl pair`, the PC shows a short code,
the phone asks for the token with that code, and the code is never useful
again.

What makes six digits safe here is not the digits. It is that the window is
opened deliberately by someone sitting at the machine, it closes in two
minutes, it closes after a handful of wrong guesses, it is single use, and
it is only answered on the local network. A million codes with five tries
and a two minute life is a worse bet than guessing the token, which is the
only comparison that matters: this is not a new way in, it is a shorter one
to the same door.

Nothing here reads a clock, opens a socket or touches a file.
"""

from __future__ import annotations

from dataclasses import dataclass

#: How long a window stays open. Long enough to walk to the phone, short
#: enough that an open one is a thing you just did rather than a thing you
#: did last week and forgot.
WINDOW_MS = 120_000

#: Wrong guesses before the window closes. Five rather than three because a
#: person mistyping twice is ordinary, and five rather than fifty because
#: the whole point is that a million codes are not many.
MAX_TRIES = 5

#: How many digits. Six is what everything else in the world uses for this,
#: which matters: it is instantly recognisable as a code to type.
DIGITS = 6

#: Why an attempt was refused, as words the caller can show.
NO_WINDOW = "no window is open"
EXPIRED = "that code has expired"
WRONG = "that code is not the one shown"
EXHAUSTED = "too many wrong codes"
NOT_LOCAL = "pairing only happens on your own network"


@dataclass(frozen=True)
class Window:
    """An open pairing window. Immutable: every change returns a new one."""

    code: str
    opened_wall_ms: int
    tries: int = 0

    def expired(self, now_wall_ms: int) -> bool:
        return now_wall_ms - self.opened_wall_ms >= WINDOW_MS

    def left_ms(self, now_wall_ms: int) -> int:
        return max(0, WINDOW_MS - (now_wall_ms - self.opened_wall_ms))


@dataclass(frozen=True)
class Attempt:
    """What to do about one try at a code."""

    #: Whether to hand over the token.
    allowed: bool
    #: The window as it now is, or None when it should be closed. Closed on
    #: success too: a code that worked once is not a code any more.
    window: Window | None
    #: Why not, in words, or empty when it was allowed.
    why: str = ""


def open_window(code: str, now_wall_ms: int) -> Window:
    """A window, from a code somebody else generated."""
    if not (code.isdigit() and len(code) == DIGITS):
        raise ValueError(f"a code is {DIGITS} digits, not {code!r}")
    return Window(code=code, opened_wall_ms=now_wall_ms)


def attempt(
    window: Window | None,
    offered: str,
    now_wall_ms: int,
    from_local: bool,
) -> Attempt:
    """
    One try at a code.

    The order of the checks is the order the refusals should be given in: a
    caller that is not on this network is told so whether or not it guessed
    right, and an expired window is expired whatever is offered. Only the
    wrong guess costs a try, because the other three are not guesses.
    """
    if not from_local:
        # Checked before anything else, and before the window is even
        # looked at, so nothing off the network can learn whether one is
        # open or burn the tries of somebody who is standing there.
        return Attempt(False, window, NOT_LOCAL)
    if window is None:
        return Attempt(False, None, NO_WINDOW)
    if window.expired(now_wall_ms):
        return Attempt(False, None, EXPIRED)
    if offered != window.code:
        spent = Window(window.code, window.opened_wall_ms, window.tries + 1)
        if spent.tries >= MAX_TRIES:
            return Attempt(False, None, EXHAUSTED)
        return Attempt(False, spent, WRONG)
    # Right, in time, from here. The window closes behind it.
    return Attempt(True, None)
