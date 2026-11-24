"""
How long since you last touched the keyboard or mouse, on Wayland.

Wayland gives an ordinary application no way to watch input it did not
receive, which is the right decision and makes a global key logger impossible
for a program like this one. There is no X11 escape hatch either: XScreenSaver's
idle counter only sees XWayland clients, so it would sit at zero while you
typed in anything native.

The compositor does know, though, and GNOME publishes it. Mutter exports
org.gnome.Mutter.IdleMonitor on the session bus, where GetIdletime returns
milliseconds since the last input, over the whole desktop, Wayland and
XWayland alike. It needs no privileges, no device access and no extra package:
it is the same counter the lock screen uses. Checked on this machine before
any of this was written.

What it costs: it is GNOME. On a desktop running something else there is no
reading at all, and the tracker says so rather than reporting zeroes, because
a tracker that silently records nothing is worse than one that is absent.
"""

from __future__ import annotations


class IdleUnavailable(Exception):
    """No idle reading is available, with a sentence saying why."""


_proxy = None


def gnome_idle_ms() -> int:
    """
    Milliseconds since the last key or mouse movement anywhere on the desktop.

    The proxy is built once and kept. Building one per reading would mean a
    bus round trip for the introspection on every tick, about once a second
    for the whole time you are logged in.
    """
    global _proxy

    try:
        import gi

        from gi.repository import Gio, GLib
    except (ImportError, ValueError) as error:  # pragma: no cover - needs no gi
        raise IdleUnavailable(f"PyGObject is not available: {error}") from error

    if _proxy is None:
        try:
            _proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_AUTO_START,
                None,
                "org.gnome.Mutter.IdleMonitor",
                "/org/gnome/Mutter/IdleMonitor/Core",
                "org.gnome.Mutter.IdleMonitor",
                None,
            )
        except GLib.Error as error:
            raise IdleUnavailable(
                "GNOME's idle monitor is not on the session bus "
                f"({error.message}). Activity tracking needs GNOME Shell."
            ) from error

    try:
        result = _proxy.call_sync(
            "GetIdletime", None, Gio.DBusCallFlags.NONE, 2000, None
        )
    except GLib.Error as error:
        # The proxy is dropped so a shell restart is recovered from on the
        # next reading rather than failing for the rest of the login.
        _proxy = None
        raise IdleUnavailable(f"Could not read the idle time: {error.message}") from error

    unpacked = result.unpack()
    if not unpacked:
        raise IdleUnavailable("The idle monitor returned nothing")
    return max(0, int(unpacked[0]))


def available() -> bool:
    """Whether a reading can be taken at all, without raising."""
    try:
        gnome_idle_ms()
    except IdleUnavailable:
        return False
    return True
