"""
Noticing which application you switched to, and telling the daemon.

This is the only part of the project that needs the accessibility bus, and
it is worth saying why, because the obvious routes are all closed on this
desktop:

    Mutter's own introspection     org.gnome.Shell.Introspect.GetWindows
                                   answers "GetWindows is not allowed": it
                                   is reserved for the shell's own tooling.
    X11 tools                      xdotool and xwininfo see XWayland clients
                                   only, and the applications worth
                                   mirroring are native Wayland ones.
    ext-foreign-toplevel-list      not in Mutter 42, which is what Ubuntu
                                   22.04 ships.
    polling accessibility state    every application marks its own front
                                   window ACTIVE, so two of them are ACTIVE
                                   at once and the state cannot say which
                                   has the desktop's focus.

What does work is the accessibility bus's window:activate event, which is
how a screen reader follows you around, and which named claude-desktop
correctly in testing. So that is what this uses.

The cost is real and is why this does nothing unless you ask for it.
Registering a listener makes Chromium and Electron applications build their
full accessibility tree, which they otherwise skip. No mirror map in your
config means no listener, and no listener means that cost is not paid.
"""

from __future__ import annotations

import threading
import urllib.error
import urllib.request
import json
from typing import Callable, Mapping

from .core.mirror import url_for_focus

#: Where the daemon listens, matching the progress reporter.
FOCUS_URL = "http://127.0.0.1:46337/focus"

#: An upper bound on how long a wedged daemon may hold the listener thread,
#: rather than a network timeout: this is loopback.
TIMEOUT_SECONDS = 2.0


class FocusUnavailable(Exception):
    """No way to see which application is in front, with a reason."""


class FocusWatcher:
    """
    Watches for application switches and posts them, on its own thread.

    Started only when there is a mirror map to act on, and stopped when
    there is not. Nothing here is on the critical path: a failed post is
    dropped without a word, exactly as the progress reporter drops one,
    because the timer has a countdown to keep and the phone forgets a stale
    answer by itself.
    """

    def __init__(
        self,
        mirror_map: Mapping[str, str],
        url: str = FOCUS_URL,
        send: Callable[[str, dict], None] | None = None,
        task_url: Callable[[], str] | None = None,
    ):
        self.mirror_map = dict(mirror_map)
        #: Where today's chosen task is worked, read at the moment of a
        #: switch rather than held, because the choice changes during a day
        #: and a copy taken at startup would send you to this morning's
        #: conversation all afternoon.
        self.task_url = task_url or (lambda: "")
        self.url = url
        self._send = send or _post
        self._thread: threading.Thread | None = None
        self._registry = None
        self._last_app = ""
        self.note = ""

    def on_focus(self, app: str) -> bool:
        """
        One focus change. Returns whether anything was sent, for tests.

        The same application twice is not a change. Alt tabbing between two
        windows of one application fires an event each time, and sending
        those would have the phone reopen the same page on a loop.
        """
        name = " ".join(str(app or "").split())
        if not name or name == self._last_app:
            return False
        self._last_app = name
        payload = {
            "app": name,
            "url": url_for_focus(name, self.mirror_map, self.task_url()),
        }
        try:
            self._send(self.url, payload)
            self.note = ""
        except (urllib.error.URLError, OSError, ValueError) as error:
            self.note = str(error)
        return True

    def start(self) -> None:
        """
        Begin listening, on a thread of its own.

        Raises FocusUnavailable when the accessibility bus is not there,
        which is a desktop without it rather than a fault, so the caller
        carries on without this feature.
        """
        if self._thread is not None:
            return
        try:
            import pyatspi
        except (ImportError, ValueError) as error:  # pragma: no cover - needs atspi
            raise FocusUnavailable(
                f"the accessibility bus is not available: {error}"
            ) from error

        self._registry = pyatspi.Registry

        def handle(event) -> None:
            try:
                application = event.host_application
                self.on_focus(application.name if application else "")
            except Exception:  # pragma: no cover - the bus hands back anything
                return

        self._registry.registerEventListener(handle, "window:activate")
        self._thread = threading.Thread(
            target=self._registry.start, daemon=True, name="focus-window-watch"
        )
        self._thread.start()

    def stop(self) -> None:
        if self._registry is not None:
            try:
                self._registry.stop()
            except Exception:  # pragma: no cover - stopping a stopped loop
                pass
        self._registry = None
        self._thread = None


def _post(url: str, payload: dict) -> None:
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
        return
