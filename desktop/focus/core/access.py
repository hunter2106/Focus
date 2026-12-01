"""
What is worth saying about a request, and what is noise.

The daemon used to log every request it answered. The floating timer posts
today's figures every fifteen seconds and a phone with the PC tab open asks
every ten, so that was four to ten lines a minute, for ever, every one of them
saying that something routine had gone exactly as expected.

The cost was not disk. It was that the journal stopped being readable. In one
boot, 9,495 of 14,165 lines were this; and when the machine locked up hard,
the last fourteen lines before it died were fourteen successful POSTs. The one
place to look for the cause of a crash was full of our own noise.

So the rule, stated once: a line is worth writing when it tells you something
you did not already know.

    a request that failed          always, with the status and the path
    a device heard from first time  once per address, per run
    an hour of routine traffic      one summary line, so silence is not
                                    mistaken for the daemon being dead
    anything else                   nothing

Everything here is a function over values. [AccessLog] is immutable and
returns the next one alongside the line, so there is no counter kept somewhere
else that could disagree with what was printed, and a whole day of traffic can
be run through it in a test in milliseconds.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

#: How often a summary of routine traffic is worth one line. An hour, so a
#: day of heavy use costs 24 lines instead of about 6,000.
SUMMARY_EVERY_MS = 3_600_000

#: Below this a reply is routine. At or above it something was refused, and
#: every one of those is worth seeing: a stale token on the phone, a verb the
#: daemon does not allow, a body it could not read.
FAILED_FROM = 400


def _tidy_path(path: str) -> str:
    """
    The path alone, without the query string.

    The token travels in a header rather than a query, so this is not what
    keeps it out of the journal; the handler never logs headers at all. This
    is so one endpoint reads as one endpoint however it was called.
    """
    return (path or "").split("?", 1)[0] or "/"


@dataclass(frozen=True)
class AccessLog:
    """
    What this run of the API has seen so far.

    Immutable on purpose. [note] returns the next log and the line to write
    together, so a caller cannot take one without the other and end up with
    counters that disagree with the journal.
    """

    #: Client addresses heard from, in the order they first appeared.
    seen: tuple[str, ...] = ()

    #: When the current summary window began, or 0 before the first request.
    since_wall_ms: int = 0

    #: Requests and failures inside the current window.
    requests: int = 0
    failures: int = 0

    def note(
        self,
        method: str,
        path: str,
        status: int,
        client: str,
        now_wall_ms: int,
        summary_every_ms: int = SUMMARY_EVERY_MS,
    ) -> tuple["AccessLog", str]:
        """
        Fold one request in, and say what to write about it, or "".

        At most one line per request, and when more than one rule could fire
        the most specific wins: a failure says more than a first sighting,
        which says more than a summary. Nothing is lost by that, because a
        failure line names the client too, and the summary window is not
        reset by the other two, so the hour still gets its line.
        """
        address = (client or "").strip() or "an unknown address"
        window = self.since_wall_ms or int(now_wall_ms)
        failed = int(status) >= FAILED_FROM
        folded = replace(
            self,
            since_wall_ms=window,
            requests=self.requests + 1,
            failures=self.failures + (1 if failed else 0),
        )

        if failed:
            return folded, (
                f"api: {address} {method} {_tidy_path(path)} refused with {status}"
            )

        if address not in self.seen:
            return replace(folded, seen=self.seen + (address,)), (
                f"api: {address} is talking to this daemon"
            )

        # Only once the window is genuinely over. The first request of a run
        # opens the window rather than closing one that never existed.
        if int(now_wall_ms) - window >= int(summary_every_ms):
            return (
                replace(
                    folded,
                    since_wall_ms=int(now_wall_ms),
                    requests=0,
                    failures=0,
                ),
                summary_line(folded),
            )

        return folded, ""


def summary_line(log: AccessLog) -> str:
    """One line for a window of routine traffic."""
    devices = len(log.seen) or 1
    text = (
        f"api: {log.requests} requests in the last hour "
        f"from {devices} device{'' if devices == 1 else 's'}"
    )
    if log.failures:
        text += f", {log.failures} refused"
    return text
