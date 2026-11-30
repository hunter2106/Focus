"""
Telling the daemon today's figures, so the phone can see them.

The hours live in a file in the user's home. The daemon runs as root from
boot and has no business reading there, and the phone cannot reach the file
at all. So the process that owns the figures says them out loud, once every
fifteen seconds, and the daemon repeats them to anyone who asks.

One process may send them, the same one that may write them, for the same
reason: two senders would race and the loser's numbers would win at random.
That is the floating timer.

Nothing here is on the critical path. A send that fails is dropped without a
word, because the figures are a convenience for another device and the timer
has a countdown to keep. The daemon forgets them after two minutes anyway, so
a missed send costs at most a slightly stale bar on the phone and a run of
them costs the bar, which is the honest outcome when the timer is not
running.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Callable, Iterable

#: Where the daemon listens. Fixed, like the port the extension is granted.
REPORT_URL = "http://127.0.0.1:46337/progress"

#: How often to send. The daemon treats a report as stale after two minutes,
#: so this is eight sends of headroom: enough that a slow tick or a busy
#: moment never makes the phone's bars flicker out.
REPORT_EVERY_MS = 15_000

#: How long to wait for the daemon. Loopback, so this is not a network
#: timeout, it is an upper bound on how long a wedged daemon may hold a
#: worker thread.
TIMEOUT_SECONDS = 2.0


def post(url: str, payload: dict, timeout: float = TIMEOUT_SECONDS) -> None:
    """One POST, raising on anything that is not success."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


class ProgressReporter:
    """
    Sends today's figures on a throttle, off the drawing thread.

    The send happens in a thread because the timer redraws four times a
    second and a two second timeout on that thread would be two seconds of
    frozen clock. Only one send is allowed in flight: a daemon that has
    stopped answering would otherwise collect a thread every fifteen seconds
    for as long as it stayed wedged.
    """

    def __init__(
        self,
        url: str = REPORT_URL,
        every_ms: int = REPORT_EVERY_MS,
        send: Callable[[str, dict], None] | None = None,
        in_background: bool = True,
    ):
        self.url = url
        self.every_ms = every_ms
        self._send = send if send is not None else (lambda u, p: post(u, p))
        self._in_background = in_background
        self._last_sent_ms = 0
        self._in_flight = False
        self._lock = threading.Lock()
        #: The last thing that went wrong, for the window to show if it ever
        #: wants to. Not raised, not logged: see the module docstring.
        self.note = ""

    def due(self, now_wall_ms: int) -> bool:
        if self._in_flight:
            return False
        # A clock that jumped backwards would otherwise stop sending until it
        # caught up, which on a laptop that resumed in another timezone could
        # be hours.
        if now_wall_ms < self._last_sent_ms:
            return True
        return now_wall_ms - self._last_sent_ms >= self.every_ms

    def report(
        self,
        now_wall_ms: int,
        day_start_wall_ms: int,
        worked_ms: int,
        by_task: Iterable[tuple[str, int]] = (),
        chosen: str = "",
    ) -> bool:
        """
        Send if due. Returns whether a send was started, for tests.

        The timestamp is not sent: the daemon stamps it on arrival, so a
        timer with a wrong clock cannot make its figures look permanently
        fresh, which is the one thing the freshness rule has to be able to
        notice.
        """
        if not self.due(now_wall_ms):
            return False
        payload = {
            "day_start_wall_ms": int(day_start_wall_ms),
            "worked_ms": max(0, int(worked_ms)),
            "by_task": {name: int(ms) for name, ms in by_task if ms > 0},
            # Which task the hours are currently going to, so the phone can
            # mark the same bar this window marks. Without it the phone drew
            # the right figures with nothing to say which one was live, and
            # the one bar you look at mid session was the one it could not
            # show.
            "chosen": str(chosen or "").strip(),
        }
        self._last_sent_ms = now_wall_ms
        with self._lock:
            self._in_flight = True
        if self._in_background:
            thread = threading.Thread(
                target=self._run, args=(payload,), daemon=True,
                name="focus-progress-report",
            )
            thread.start()
        else:
            self._run(payload)
        return True

    def _run(self, payload: dict) -> None:
        try:
            self._send(self.url, payload)
            self.note = ""
        except (urllib.error.URLError, OSError, ValueError) as error:
            # Dropped on purpose. The daemon may not be running, may be
            # restarting, or may be a version that has never heard of this
            # endpoint, and none of those is a reason to interrupt a
            # countdown.
            self.note = str(error)
        finally:
            with self._lock:
                self._in_flight = False
