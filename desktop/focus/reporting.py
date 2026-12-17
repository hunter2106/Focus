"""
Telling the daemon today's figures and that you are here, so the session can
go on.

The hours live in a file in the user's home. The daemon runs as root from
boot and has no business reading there, and the phone cannot reach the file
at all. So the process that owns the figures says them out loud, once every
few seconds, and the daemon repeats them to anyone who asks.

Since the effort clock, one of those figures is no longer a convenience. The
daemon advances a focus phase by the work claimed here and clamps it to a
span it timed itself, so a report that never arrives is a focus phase that
never ends. That is the intended behaviour when you have left the desk and a
nuisance when it is this module at fault, which is why the interval is five
seconds rather than fifteen: it bounds how late a phase boundary can be, and
the claim is cumulative so a dropped send costs latency rather than credit.

One process may send them, the same one that may write them, for the same
reason: two senders would race and the loser's numbers would win at random.
That is the floating timer.

Nothing here is on the critical path. A send that fails is dropped without a
word, because the figures are a convenience for another device and the timer
has a countdown to keep. The daemon forgets them after two minutes anyway, so
a missed send costs at most a slightly stale bar on the phone and a run of
them costs the bar, which is the honest outcome when the timer is not
running.

Two things are sent, on two throttles. Today's figures and the claim go every
five seconds, in one request: one sender saying both is the only arrangement
where the hours on the bar and the effort on the clock cannot be two
different moments. The day by day chart goes every minute because it changes
once a day, and sending thirty days of totals twelve times a minute would be
pure waste. They share one sender because the thread discipline is the
interesting part and having it written twice is how the two copies come to
differ.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Callable, Iterable, Sequence

from .core.activity import Record
from .core.history import MONTH_DAYS, encode_totals, totals_for, window

#: Where the daemon listens. Fixed, like the port the extension is granted.
REPORT_URL = "http://127.0.0.1:46337/progress"

#: Where the chart goes. A path of its own rather than a field on the report
#: above, because the phone polls /session every five seconds to follow the
#: laptop's tabs and the chart has no business on that poll.
HISTORY_URL = "http://127.0.0.1:46337/history"

#: Where the window says "block that browser window again".
#:
#: A route of its own rather than a field on the report above, because it is
#: a thing a person just did rather than a figure on a throttle, and waiting
#: up to five seconds to act on a click would read as a broken button.
LOCK_URL = "http://127.0.0.1:46337/lock"

#: Where the window opens a pairing window and reads the list of phones.
#: Loopback, like everything else here: these are the daemon's own routes
#: for the machine it is running on, and the daemon refuses them from
#: anywhere else.
PAIR_OPEN_URL = "http://127.0.0.1:46337/pair/open"
DEVICES_URL = "http://127.0.0.1:46337/devices"

#: How often to send. The daemon treats a report as stale after two minutes,
#: so this is twenty four sends of headroom: enough that a slow tick or a
#: busy moment never makes the phone's bars flicker out.
#:
#: Five rather than fifteen because of what else rides along now. The daemon
#: cannot advance a focus phase further than the effort claimed here, so this
#: interval is also the worst case lateness of a phase boundary: a block ends
#: within about this long of the moment it was earned, plus the daemon's own
#: second. Fifteen would have been fifteen seconds of a break you had already
#: bought. It is a few hundred bytes over loopback, so the cost of the change
#: is nothing measurable.
REPORT_EVERY_MS = 5_000

#: How often to send the chart. It changes once a day. The daemon holds one
#: for ten minutes, so this is ten sends of headroom for something that would
#: still be correct if it arrived an hour late. Deliberately not tied to the
#: interval above, which has a job now.
HISTORY_EVERY_MS = 60_000

#: How long to wait for the daemon. Loopback, so this is not a network
#: timeout, it is an upper bound on how long a wedged daemon may hold a
#: worker thread.
TIMEOUT_SECONDS = 2.0


#: How long a send may be in flight before the next one goes without it.
#:
#: A send is skipped while one is already in flight, so that a wedged daemon
#: cannot collect a thread every few seconds. That guard had no way out: a
#: send that never finished left the flag raised and the reporter silent for
#: the rest of the process's life, and with the effort clock a silent reporter
#: is a focus phase that no amount of work can finish. The request itself has
#: a two second timeout, so thirty seconds is already far past anything that
#: could still be on its way; what it covers is the send that cannot be
#: accounted for at all, including a thread that never started.
STUCK_AFTER_MS = 30_000


def ask(url: str, method: str = "GET", payload: dict | None = None,
        timeout: float = TIMEOUT_SECONDS) -> dict:
    """
    One request that is not a POST, raising on anything but success.

    Separate from post() rather than a parameter on it, because post() is
    on the hot path: the floating timer sends one every five seconds and
    the reader of that line should not have to check which verb it is.
    """
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"} if payload is not None else {},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        body = answer.read()
    try:
        found = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return found if isinstance(found, dict) else {}


def post(url: str, payload: dict, timeout: float = TIMEOUT_SECONDS) -> dict:
    """
    One POST, raising on anything that is not success.

    Returns what the daemon said, as far as it is a JSON object, and an
    empty dict for anything else. The answer used to be read and dropped.
    It carries one thing now that cannot arrive any other way: whether a
    browser on this machine has asked for a window to be let through, which
    lives in the daemon's memory and is never written down. Reading it here
    is what saves the floating timer from polling a route of its own.
    """
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    try:
        answer = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return answer if isinstance(answer, dict) else {}


class ThrottledSender:
    """
    One POST at a time, on a throttle, off the drawing thread.

    The send happens in a thread because the timer redraws four times a
    second and a two second timeout on that thread would be two seconds of
    frozen clock. Only one send is allowed in flight: a daemon that has
    stopped answering would otherwise collect a thread every interval for as
    long as it stayed wedged.

    Subclasses decide what to send and how often. This decides when, and that
    a failure costs nothing.
    """

    def __init__(
        self,
        url: str,
        every_ms: int,
        send: Callable[[str, dict], None] | None = None,
        in_background: bool = True,
        thread_name: str = "focus-report",
        stuck_after_ms: int = STUCK_AFTER_MS,
    ):
        self.url = url
        self.every_ms = every_ms
        self.stuck_after_ms = stuck_after_ms
        self._send = send if send is not None else (lambda u, p: post(u, p))
        #: What the daemon said last time it answered, or an empty dict.
        #: Written from the worker thread and read from the drawing one, so
        #: it is replaced whole rather than mutated.
        self.answer: dict = {}
        self._in_background = in_background
        self._thread_name = thread_name
        self._last_sent_ms = 0
        self._in_flight = False
        #: When the send in flight started, so one that never finishes can be
        #: told from one that is still on its way.
        self._flight_began_ms = 0
        self._lock = threading.Lock()
        #: The last thing that went wrong, for the window to show if it ever
        #: wants to. Not raised, not logged: see the module docstring.
        self.note = ""

    def abandoned(self, now_wall_ms: int) -> bool:
        """
        Whether the send in flight has been there too long to wait for.

        False when nothing is in flight, so this says "give up on it" rather
        than "there is nothing happening". A clock that jumped backwards
        abandons rather than waits, for the same reason due() does: the
        alternative is a reporter that goes quiet for hours.
        """
        if not self._in_flight:
            return False
        if self._flight_began_ms <= 0:
            return True
        waited = now_wall_ms - self._flight_began_ms
        return waited < 0 or waited >= self.stuck_after_ms

    def due(self, now_wall_ms: int) -> bool:
        if self._in_flight and not self.abandoned(now_wall_ms):
            return False
        if self._in_flight:
            # Said out loud rather than fixed quietly. A send that never
            # finished means something is wrong with the daemon or the
            # socket, and the whole point of this class having a note is
            # that somebody reads it.
            self.note = "the last send never finished; sending anyway"
        # A clock that jumped backwards would otherwise stop sending until it
        # caught up, which on a laptop that resumed in another timezone could
        # be hours.
        if now_wall_ms < self._last_sent_ms:
            return True
        return now_wall_ms - self._last_sent_ms >= self.every_ms

    def dispatch(self, payload: dict, now_wall_ms: int) -> bool:
        """Send now, whether or not it was due. Returns True, for tests."""
        self._last_sent_ms = now_wall_ms
        with self._lock:
            self._in_flight = True
            self._flight_began_ms = now_wall_ms
        if self._in_background:
            thread = threading.Thread(
                target=self._run,
                args=(payload,),
                daemon=True,
                name=self._thread_name,
            )
            thread.start()
        else:
            self._run(payload)
        return True

    def _run(self, payload: dict) -> None:
        try:
            answer = self._send(self.url, payload)
            self.answer = answer if isinstance(answer, dict) else {}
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


class ProgressReporter(ThrottledSender):
    """Sends today's figures."""

    def __init__(
        self,
        url: str = REPORT_URL,
        every_ms: int = REPORT_EVERY_MS,
        send: Callable[[str, dict], None] | None = None,
        in_background: bool = True,
        stuck_after_ms: int = STUCK_AFTER_MS,
    ):
        super().__init__(
            url=url,
            every_ms=every_ms,
            send=send,
            in_background=in_background,
            thread_name="focus-progress-report",
            stuck_after_ms=stuck_after_ms,
        )

    def report(
        self,
        now_wall_ms: int,
        day_start_wall_ms: int,
        worked_ms: int,
        by_task: Iterable[tuple[str, int]] = (),
        chosen: str = "",
        session_start_wall_ms: int = 0,
        session_worked_ms: int = 0,
    ) -> bool:
        """
        Send if due. Returns whether a send was started, for tests.

        The timestamp is not sent: the daemon stamps it on arrival, so a
        timer with a wrong clock cannot make its figures look permanently
        fresh, which is the one thing the freshness rule has to be able to
        notice.

        The claim is cumulative: how much of this session this machine has
        watched you work, in total, not since the last send. That is what
        makes a dropped send, a duplicated send and an out of order send all
        harmless, and it is the figure the tracker already keeps, so there is
        no second count that could disagree with the bar.

        No session, no claim. An effort block naming no session would be a
        claim the daemon could only drop, since every claim is checked
        against the session it is about.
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
        if session_start_wall_ms > 0:
            payload["effort"] = {
                "session_start_wall_ms": int(session_start_wall_ms),
                "worked_ms": max(0, int(session_worked_ms)),
            }
        return self.dispatch(payload, now_wall_ms)


class HistoryReporter(ThrottledSender):
    """
    Sends the day by day chart.

    Day totals rather than the records they came from. The records are
    sessions, there can be two hundred of them, and the chart draws at most
    thirty bars: sending the records would be sending the task breakdown of
    every session this year so the phone could add it back up.
    """

    def __init__(
        self,
        url: str = HISTORY_URL,
        every_ms: int = HISTORY_EVERY_MS,
        send: Callable[[str, dict], None] | None = None,
        in_background: bool = True,
        days: int = MONTH_DAYS,
        stuck_after_ms: int = STUCK_AFTER_MS,
    ):
        super().__init__(
            url=url,
            every_ms=every_ms,
            send=send,
            in_background=in_background,
            thread_name="focus-history-report",
            stuck_after_ms=stuck_after_ms,
        )
        self.days = days

    def report(
        self,
        now_wall_ms: int,
        today_start_wall_ms: int,
        records: Iterable[Record],
        daily_minutes: int,
        day_starts: Sequence[int] | None = None,
    ) -> bool:
        """
        Send if due. Returns whether a send was started, for tests.

        The thirty days are built here rather than on the phone because this
        is the side that has the records. The phone is sent totals and the
        goal and draws from those, which is the same arithmetic reaching the
        same answer: there is a test that the two routes agree.

        No timestamp, for the same reason the progress report sends none.
        """
        if not self.due(now_wall_ms):
            return False
        starts = list(day_starts) if day_starts is not None else list(
            window(today_start_wall_ms, self.days)
        )
        payload = {
            "days": encode_totals(totals_for(records, starts)),
            # The goal travels with the days so the details screen is one
            # request and cannot draw bars against a goal read at a different
            # moment than the bars themselves.
            "daily_minutes": int(daily_minutes),
        }
        return self.dispatch(payload, now_wall_ms)
