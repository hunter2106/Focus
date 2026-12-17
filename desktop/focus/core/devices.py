"""
Which devices this machine has let in.

A single shared secret has no idea what a device is, so there was nothing
to list and nothing to revoke: forgetting a phone meant changing the token
and re-pairing everything that used it. Each device gets its own here, so
forgetting one is forgetting one.

What lets a device in is the code, which is in core/pairing.py. Nothing in
this file decides that; it only remembers who came through.

Nothing here reads a clock, opens a socket, touches a file or generates a
secret. Ids and tokens are handed in, because a pure function cannot make
them and a tested one should not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace

#: How long a request waits for somebody to notice it. Two minutes is long
#: enough to pick the laptop up and short enough that an unanswered one is
#: gone before you have forgotten asking.
REQUEST_MS = 120_000

#: How long a device may go unseen before the list stops claiming to know.
#: Nothing is deleted at this point; it is only the difference between
#: "last seen four minutes ago" and "last seen", which a reader needs.
SEEN_RECENT_MS = 5 * 60_000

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


def admit(
    devices: tuple[Device, ...],
    name: str,
    token: str,
    now_wall_ms: int,
    device_id: str,
    reach: str = "",
) -> tuple[tuple[Device, ...], Device]:
    """
    Let one device in, with a key of its own.

    A key of its own rather than the shared one, because that is the whole
    of what makes the list worth having: forgetting a phone is forgetting a
    phone, instead of changing the secret and re-pairing everything that
    was using it.
    """
    made = Device(
        id=device_id,
        name=clean_name(name),
        token=token,
        added_wall_ms=now_wall_ms,
        last_seen_wall_ms=now_wall_ms,
        last_reach=reach,
    )
    return devices + (made,), made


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
