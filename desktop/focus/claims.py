"""
The one place a claim waits between arriving and being believed.

The API and the loop are two threads of one process with no other way to
speak. A claim arrives on a socket thread, the clock moves on the loop
thread, and the daemon is the only thing allowed to decide what the claim
buys. So the claim is put here and read from here, and the deciding stays in
core/effort.py where it can be tested as values.

In memory and nowhere else, like the progress report and the tabs. A claim is
worth at most a few seconds and is replaced every few seconds; writing it to
disk would make a second answer to a question the clock already answers, and
the one on disk would be the stale one.

Kept per source, because a source is an observer rather than a measurement.
Two claims from the laptop are the same witness speaking twice and only the
later one counts; a claim from the laptop and one from the phone are two
witnesses, and core/effort.combine takes the larger rather than their sum.
The bucket key comes from the socket the request arrived on and never from
anything in the body, or one sender could pose as several and buy itself a
larger maximum.
"""

from __future__ import annotations

import threading

from .core.effort import Claim

#: The laptop's own reporter: the floating timer, over loopback.
LOCAL = "local"

#: A paired device, over the network, with the token. The phone's own effort
#: clock arrives here, which is what makes "either device counts" true: the
#: laptop idle while the work happens on the phone is one witness saying
#: nothing and another saying plenty, and combine() believes the larger.
REMOTE = "remote"


class ClaimBox:
    """The latest claim from each source. Thread safe, and it forgets nothing
    until something replaces it: freshness is decided when the claims are
    read, by whoever knows what time it is."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._claims: dict[str, Claim] = {}

    def note(self, source: str, claim: Claim) -> None:
        with self._lock:
            self._claims[source] = claim

    def by_source(self) -> dict[str, Claim]:
        """
        The claims with their source names, which is how the daemon needs
        them: each one is netted against a baseline of its own, and the
        baseline is keyed by source. A copy, so the caller can hold it across
        a tick while another thread writes.
        """
        with self._lock:
            return dict(self._claims)

    def all(self) -> tuple[Claim, ...]:
        """The claims without their names, for a caller that only counts."""
        with self._lock:
            return tuple(self._claims.values())

    def clear(self) -> None:
        """Forget everything. For the end of a session, so a claim about one
        session cannot be sitting here when the next one starts: combine()
        would drop it on identity anyway, and this means it does not have to
        be the only thing that does."""
        with self._lock:
            self._claims.clear()
