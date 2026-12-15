"""
Which devices this machine has let in, and which are asking to be.

Pairing used to be a secret you carried from one screen to another. This is
the other way round: the phone asks, and somebody at the PC says yes. A
four character fingerprint is shown on both, so "allow" is answering a
question about a phone you can see rather than about a request from
somewhere.

That change is what makes a list of connections possible at all. A single
shared secret has no idea what a device is, so there was nothing to list
and nothing to revoke: forgetting a phone meant changing the token and
re-pairing everything. Each device gets its own token here, so forgetting
one is forgetting one.

Nothing in this file reads a clock, opens a socket, touches a file or
generates a secret. Ids, tokens and fingerprints are handed in, because a
pure function cannot make them and a tested one should not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

#: How long a request waits for somebody to notice it. Two minutes is long
#: enough to pick the laptop up and short enough that an unanswered one is
#: gone before you have forgotten asking.
REQUEST_MS = 120_000

#: How many requests may wait at once. Not a security boundary, a tidiness
#: one: a list with fifty rows in it is a list nobody reads, and the fifty
#: first would push the real one off the bottom.
MAX_WAITING = 5

#: How long a device may go unseen before the list stops claiming to know.
#: Nothing is deleted at this point; it is only the difference between
#: "last seen four minutes ago" and "last seen", which a reader needs.
SEEN_RECENT_MS = 5 * 60_000

#: Fingerprint characters. No vowels, so nothing spells anything, and no
#: 0/O or 1/I, because the whole point is that two people compare it.
ALPHABET = "23456789BCDFGHJKMNPQRSTVWXZ"
FINGERPRINT_LENGTH = 4


@dataclass(frozen=True)
class Asking:
    """A device that has asked to connect and is waiting."""

    id: str
    name: str
    fingerprint: str
    asked_wall_ms: int
    #: How it reached this machine, for the line under the name. A phone on
    #: the cable and a phone on wifi are different things to be asked about.
    reach: str = ""

    def expired(self, now_wall_ms: int) -> bool:
        return now_wall_ms - self.asked_wall_ms >= REQUEST_MS

    def left_ms(self, now_wall_ms: int) -> int:
        return max(0, REQUEST_MS - (now_wall_ms - self.asked_wall_ms))


@dataclass(frozen=True)
class Device:
    """A device that was allowed in, and its own key."""

    id: str
    name: str
    token: str
    added_wall_ms: int
    last_seen_wall_ms: int = 0
    last_reach: str = ""

    def seen_recently(self, now_wall_ms: int) -> bool:
        return (
            self.last_seen_wall_ms > 0
            and now_wall_ms - self.last_seen_wall_ms < SEEN_RECENT_MS
        )


def clean_name(name: str) -> str:
    """
    A device name fit to show.

    Trimmed, one line, and bounded. It arrives from another device and ends
    up in a window and a log, so it is not allowed to be a novel or to
    contain the control characters that would let it draw over either.
    """
    text = " ".join(str(name or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    return text[:40] or "A device"


def ask(
    waiting: tuple[Asking, ...],
    name: str,
    now_wall_ms: int,
    request_id: str,
    fingerprint: str,
    reach: str = "",
) -> tuple[tuple[Asking, ...], Asking]:
    """
    Add a request, and return the list as it now is.

    Expired ones are dropped on the way past, which is the only time
    anything prunes them: there is no clock in here to do it on a timer and
    no need for one, since nothing reads this list without also asking a
    question that carries the time.
    """
    alive = tuple(one for one in waiting if not one.expired(now_wall_ms))
    asked = Asking(
        id=request_id,
        name=clean_name(name),
        fingerprint=fingerprint,
        asked_wall_ms=now_wall_ms,
        reach=reach,
    )
    # The newest is kept at the end, and the oldest falls off the front, so
    # a device that floods this cannot push out the request somebody is
    # about to allow by being louder than it.
    return (alive + (asked,))[-MAX_WAITING:], asked


def waiting_now(waiting: tuple[Asking, ...], now_wall_ms: int) -> tuple[Asking, ...]:
    """The requests still worth showing."""
    return tuple(one for one in waiting if not one.expired(now_wall_ms))


def find_request(
    waiting: tuple[Asking, ...], request_id: str, now_wall_ms: int
) -> Asking | None:
    """One live request by id, or None."""
    for one in waiting:
        if one.id == request_id and not one.expired(now_wall_ms):
            return one
    return None


def approve(
    waiting: tuple[Asking, ...],
    devices: tuple[Device, ...],
    request_id: str,
    token: str,
    now_wall_ms: int,
) -> tuple[tuple[Asking, ...], tuple[Device, ...], Device | None]:
    """
    Say yes to one request.

    Returns the two lists as they now are and the device that was made, or
    None when there was nothing to say yes to. An expired request is nothing
    to say yes to: a window that has closed has closed, and the phone is
    told to ask again rather than let in on a stale one.
    """
    found = find_request(waiting, request_id, now_wall_ms)
    left = tuple(one for one in waiting_now(waiting, now_wall_ms) if one.id != request_id)
    if found is None:
        return left, devices, None
    device = Device(
        id=found.id,
        name=found.name,
        token=token,
        added_wall_ms=now_wall_ms,
        last_seen_wall_ms=now_wall_ms,
        last_reach=found.reach,
    )
    return left, devices + (device,), device


def deny(
    waiting: tuple[Asking, ...], request_id: str, now_wall_ms: int
) -> tuple[Asking, ...]:
    """Say no, which is only ever forgetting the request."""
    return tuple(
        one for one in waiting_now(waiting, now_wall_ms) if one.id != request_id
    )


def forget(devices: tuple[Device, ...], device_id: str) -> tuple[Device, ...]:
    """Revoke one device. Its token stops working with it."""
    return tuple(one for one in devices if one.id != device_id)


def device_for(devices: tuple[Device, ...], token: str) -> Device | None:
    """
    Whose token this is, or None.

    Not constant time, and it does not need to be: the caller compares the
    token itself with compare_digest, and this only decides which row to
    update afterwards.
    """
    if not token:
        return None
    for one in devices:
        if one.token == token:
            return one
    return None


def seen(
    devices: tuple[Device, ...], device_id: str, now_wall_ms: int, reach: str = ""
) -> tuple[Device, ...]:
    """Note that a device was heard from, for the line under its name."""
    return tuple(
        replace(one, last_seen_wall_ms=now_wall_ms, last_reach=reach or one.last_reach)
        if one.id == device_id else one
        for one in devices
    )


# -- how the list is stored ------------------------------------------------

VERSION = 1


def encode(devices: tuple[Device, ...]) -> str:
    rows = [
        {
            "id": one.id,
            "name": one.name,
            "token": one.token,
            "added_wall_ms": one.added_wall_ms,
            "last_seen_wall_ms": one.last_seen_wall_ms,
            "last_reach": one.last_reach,
        }
        for one in devices
    ]
    return json.dumps({"version": VERSION, "devices": rows}, indent=2, sort_keys=True) + "\n"


def decode(raw: str) -> tuple[Device, ...]:
    """
    Whatever is in the file, or nothing. Never raises.

    A row missing an id or a token is dropped rather than repaired: a device
    with no token cannot be authenticated and one with no id cannot be
    forgotten, and either would be a row in the list that nothing could act
    on.
    """
    try:
        body = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return ()
    if not isinstance(body, dict):
        return ()
    found = []
    for row in body.get("devices", []) or []:
        if not isinstance(row, dict):
            continue
        id_ = str(row.get("id") or "")
        token = str(row.get("token") or "")
        if not id_ or not token:
            continue
        found.append(
            Device(
                id=id_,
                name=clean_name(row.get("name")),
                token=token,
                added_wall_ms=int(row.get("added_wall_ms") or 0),
                last_seen_wall_ms=int(row.get("last_seen_wall_ms") or 0),
                last_reach=str(row.get("last_reach") or ""),
            )
        )
    return tuple(found)
