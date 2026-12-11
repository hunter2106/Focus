"""
The one Chrome window that is exempt from blocking, as a value.

Everything here is pure. No clock, no file, no network: a grant is a record,
a nonce is a string, and whether they match is a function.

## Why a nonce and not a window id

The exemption is for a browser window, and the obvious thing to write down is
the window's id. Chrome reuses those. A window id stored across a browser
restart would eventually name a window nobody asked about, and the failure is
silent: some window you opened this morning is quietly unblocked.

So the browser mints a nonce, keeps it in chrome.storage.session beside the
window it belongs to, and this side stores only the nonce. Session storage is
cleared when Chrome shuts down, so a restart leaves a grant that matches
nothing and the exemption is gone without anything having to notice. The
failure direction is the safe one: the block comes back, it never leaks.

## Why asking and granting are different things

A request arrives over loopback from an extension, which can prove nothing
about who sent it. A grant is written by a root command the person
authenticated. Keeping them in separate types is what stops the first
becoming the second by accident: the daemon can hold a Request all day and
nothing is unblocked by it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

VERSION = 1

#: How long a request stays answerable, in milliseconds.
#:
#: A minute is long enough to reach the window and press the button, and
#: short enough that a request you walked away from cannot be approved by the
#: next person to glance at the screen. It also bounds the oldest thing the
#: daemon can be holding, which is what keeps "pending" an honest word.
REQUEST_GOOD_FOR_MS = 60_000

#: What a nonce may contain, and how long it may be.
#:
#: Checked rather than trusted, because this string is written to a root
#: owned file and read back, and it arrives from a browser extension over an
#: unauthenticated loopback POST. Hex only, so there is nothing in it that
#: could mean anything to a shell, a path or a JSON reader.
NONCE_PATTERN = re.compile(r"\A[0-9a-f]{16,64}\Z")


def clean_nonce(value: Any) -> str:
    """The nonce, or empty for anything that is not one."""
    text = str(value or "").strip().lower()
    return text if NONCE_PATTERN.match(text) else ""


@dataclass(frozen=True)
class Grant:
    """
    A window that may be used while a focus phase is running.

    granted_wall_ms is kept so the window can say how long it has been open
    rather than only that it is. A grant lasts until it is taken back, which
    is exactly the kind of thing that gets forgotten, so the one defence is
    that it can always be seen.
    """

    nonce: str
    granted_wall_ms: int = 0

    @property
    def real(self) -> bool:
        return bool(self.nonce)

    def matches(self, nonce: Any) -> bool:
        """Whether this grant is for the window offering this nonce."""
        candidate = clean_nonce(nonce)
        return bool(candidate) and candidate == self.nonce


@dataclass(frozen=True)
class Request:
    """
    Somebody asking. Not a grant, and never becomes one on its own.

    asked_wall_ms is stamped by the daemon on arrival rather than taken from
    the body, for the same reason the progress report's timestamp is: a
    sender with a wrong clock must not be able to make its request look
    permanently fresh.
    """

    nonce: str
    asked_wall_ms: int = 0

    @property
    def real(self) -> bool:
        return bool(self.nonce)

    def pending(self, now_wall_ms: int, good_for_ms: int = REQUEST_GOOD_FOR_MS) -> bool:
        """
        Whether this is still worth showing.

        A clock that jumped backwards reads as not pending rather than as
        pending for ever. The cost of being wrong here is one unanswered
        request and one more click, which is the cheaper mistake.
        """
        if not self.real:
            return False
        waited = int(now_wall_ms) - int(self.asked_wall_ms)
        return 0 <= waited < max(0, int(good_for_ms))


def encode(grant: Grant) -> dict:
    return {
        "version": VERSION,
        "nonce": grant.nonce,
        "granted_wall_ms": int(grant.granted_wall_ms),
    }


def decode(raw: Any) -> Grant | None:
    """
    A grant from disk, or None for every way of not having one.

    None for anything not understood in full, like the other decoders here,
    and here the consequence of None is that the window is blocked like any
    other. A half read grant that defaulted its fields would be an exemption
    nobody granted.
    """
    if not isinstance(raw, Mapping):
        return None
    if raw.get("version") != VERSION:
        return None
    nonce = clean_nonce(raw.get("nonce"))
    if not nonce:
        return None
    try:
        granted = int(raw.get("granted_wall_ms", 0))
    except (TypeError, ValueError):
        return None
    return Grant(nonce=nonce, granted_wall_ms=granted)


def describe(grant: Grant | None) -> str:
    """One line for the window and for focusctl status."""
    if grant is None or not grant.real:
        return "no window is unlocked"
    return f"one Chrome window is unlocked ({grant.nonce[:8]})"
