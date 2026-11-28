"""
Reaching the phone over the cable, decided as pure functions.

`adb reverse` makes a port on the phone point back at this machine, so the
phone can ask its own loopback and the packets go down the USB cable. No
wifi, no router, no network of any kind: it is the only path that works on a
train, and when wifi is there it is still the fastest, because nothing is in
the way.

Everything here is a function over values. Finding adb, running it and
deciding when to try again are in bridge.py, which has the subprocess calls
in it; this file decides what to run and what the output meant, which is the
part with judgement in it and therefore the part with tests.

The prerequisite is real and worth stating: this needs adb present and USB
debugging turned on. That is a developer setting, not something a phone has
by default, so this path is an extra rather than the one the design leans on.
Nothing breaks without it; the race simply has one fewer address to try.
"""

from __future__ import annotations

import pathlib
import re

#: The port the daemon listens on, forwarded unchanged so the phone can use
#: one number whichever way it reaches us.
DEFAULT_PORT = 46337

#: Where adb lives when it is not on PATH. Android Studio installs the SDK
#: here by default, and a phone's owner is far more likely to have that than
#: a system package.
ADB_FALLBACKS = (
    "~/Android/Sdk/platform-tools/adb",
    "~/Library/Android/sdk/platform-tools/adb",
    "/opt/android-sdk/platform-tools/adb",
    "/usr/lib/android-sdk/platform-tools/adb",
)

#: A line of `adb devices` output: a serial, a state, and then whatever else
#: adb felt like printing.
#:
#: The trailing group is not optional decoration. A plugged in phone prints
#: "ZA222Z537H device usb:3-1 product:cybert_g_sys model:motorola_edge_60_pro
#: device:cybert transport_id:3", and an expression anchored straight after
#: the state matches none of it. That was written first and found by testing
#: against output copied off this machine rather than output imagined.
_DEVICE_LINE = re.compile(r"^(\S+)\s+(\S+)(?:\s+.*)?$")

#: States that are not a phone ready to be talked to. Kept as a set of what
#: to refuse rather than a set of what to accept, because adb grows states
#: and a new one should read as "not ready" rather than crash.
NOT_READY = frozenset({"offline", "unauthorized", "unauthorised", "no", "host", "bootloader"})


def adb_candidates(home: pathlib.Path | None = None) -> tuple[str, ...]:
    """Where to look for adb, in order, with ~ already expanded."""
    base = home if home is not None else pathlib.Path.home()
    return tuple(
        str(pathlib.Path(path.replace("~", str(base))))
        for path in ADB_FALLBACKS
    )


def parse_devices(text: str) -> tuple[str, ...]:
    """
    The serials of phones ready to talk to, from `adb devices` output.

    Drops the header, blank lines, daemon chatter, and anything whose state
    is not "device": an unauthorised phone is one where the user has not
    accepted the debugging prompt, and forwarding to it fails in a way that
    reads as a bug rather than as a prompt waiting on screen.

    Only devices on a real cable. adb reports a USB transport with a "usb:"
    field on the line; a wireless debugging entry has none.

    That filter is the difference between a true claim and a false one. A
    forward set up over wireless debugging works perfectly well, but it
    travels over the same wifi the ordinary path already uses, so calling it
    "over the cable" on screen would be a lie, and it would buy nothing: if
    wifi is up, the saved address was already going to answer.

    The same phone often appears twice, once per transport, so filtering also
    stops one phone being raced as two.
    """
    found = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            continue
        if stripped.lower().startswith("list of devices"):
            continue
        match = _DEVICE_LINE.match(stripped)
        if match is None:
            continue
        serial, state = match.group(1), match.group(2).lower()
        if state != "device" or state in NOT_READY:
            continue
        if "usb:" not in stripped:
            continue
        found.append(serial)
    return tuple(found)


def reverse_command(adb: str, serial: str, port: int = DEFAULT_PORT) -> list[str]:
    """
    The command that points a port on the phone back at this machine.

    Always with an explicit serial. Without one, adb refuses outright the
    moment a second device appears, and a phone plugged in beside an emulator
    or a wireless debugging entry of itself is exactly when this is wanted.
    """
    return [adb, "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"]


def devices_command(adb: str) -> list[str]:
    return [adb, "devices"]


def parse_reverse_list(text: str) -> tuple[int, ...]:
    """
    The ports already forwarded, from `adb reverse --list` output.

    Lines look like "host-5:tcp:46337 tcp:46337". Only the remote port
    matters here: if it is already pointed at us, asking again is wasted
    work on a tick that happens every half minute.
    """
    ports = []
    for line in (text or "").splitlines():
        found = re.findall(r"tcp:(\d+)", line)
        if found:
            ports.append(int(found[0]))
    return tuple(ports)


def needs_reverse(listed_ports: tuple[int, ...], port: int = DEFAULT_PORT) -> bool:
    return port not in listed_ports


def describe(serials: tuple[str, ...], port: int = DEFAULT_PORT) -> str:
    """One line for the window or the command line, never an exception."""
    if not serials:
        return "No phone on the cable."
    if len(serials) == 1:
        return f"Phone on the cable, port {port} forwarded."
    return f"{len(serials)} phones on the cable, port {port} forwarded."
