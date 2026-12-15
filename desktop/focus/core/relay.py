"""
What the PC's end of the rendezvous does next, as values.

The loop itself is in focus/relay.py and needs a network to say anything.
This says what to do about each thing that can come back from one poll, which
is the part worth being sure of: the failure that matters is not a dropped
call, it is a daemon that hammers a relay it cannot reach, or one that gives
up on a pairing that was only briefly gone.

Nothing here opens a socket or reads a clock.
"""

from __future__ import annotations

from dataclasses import dataclass

#: There is a call waiting; answer it and come straight back.
GOT_CALL = "call"
#: The relay held the line open and nothing came. Not a failure: it is what
#: an idle minute looks like, and it has already cost the time it was going
#: to cost, so there is nothing to wait for.
NOTHING = "nothing"
#: The relay has never heard of this pairing. Either the row was pruned after
#: a month of silence or the project was rebuilt; registering again fixes
#: both, and nothing else does.
STRANGER = "stranger"
#: The relay would not take the token. A person has to re-pair, so retrying
#: quickly only makes noise.
REFUSED = "refused"
#: No network, no DNS, or nothing answered in time.
UNREACHABLE = "unreachable"
#: Something answered and it was not sense: a 5xx, or a body that is not the
#: shape this expects. Treated like being unreachable rather than specially,
#: because from here they are the same problem with the same answer.
BROKEN = "broken"

OUTCOMES = (GOT_CALL, NOTHING, STRANGER, REFUSED, UNREACHABLE, BROKEN)

#: The first wait after something goes wrong, and the longest it ever grows
#: to. A minute is short enough that a laptop coming back on wifi is reachable
#: again within a minute, and long enough that a relay that is down is not
#: being asked about by a daemon that will be running for weeks.
FIRST_WAIT_MS = 1_000
LONGEST_WAIT_MS = 60_000


@dataclass(frozen=True)
class Step:
    """What to do before the next poll."""

    #: Say hello again first. Only ever true for a pairing the relay does
    #: not know, because that is the only thing registering repairs.
    register: bool
    #: How long to wait first, in milliseconds.
    wait_ms: int
    #: How many times in a row this has now gone wrong, which is what the
    #: next wait is worked out from. Carried rather than kept, so this file
    #: holds no state and the loop holds all of it.
    failures: int


def backoff_ms(failures: int) -> int:
    """
    How long to wait after this many failures in a row.

    Doubling from a second to a minute. No jitter: there is one of these per
    machine, so there is no thundering herd to spread out, and a wait a test
    can predict is worth more here than one it cannot.
    """
    if failures <= 0:
        return 0
    wait = FIRST_WAIT_MS << min(failures - 1, 16)
    return min(wait, LONGEST_WAIT_MS)


def after(outcome: str, failures: int = 0) -> Step:
    """
    What to do after one poll came back like that.

    `failures` is how many in a row had gone wrong before this one, and the
    Step says what it is now, so the caller keeps no rule of its own.
    """
    if outcome not in OUTCOMES:
        raise ValueError(f"not an outcome: {outcome!r}")
    if outcome in (GOT_CALL, NOTHING):
        # A poll that worked, whether or not it carried anything. The line
        # was already held open for its full wait, so going straight back is
        # not a busy loop.
        return Step(register=False, wait_ms=0, failures=0)
    if outcome == STRANGER:
        # Not a failure to back off from: the one thing that fixes it is
        # cheap and is about to be done. A short pause anyway, so a relay
        # that refuses to register cannot become a tight loop.
        return Step(register=True, wait_ms=FIRST_WAIT_MS, failures=0)
    if outcome == REFUSED:
        # Nothing this daemon can do. Wait the longest wait from the first
        # one, because the fix is somebody running focusctl pair.
        return Step(register=False, wait_ms=LONGEST_WAIT_MS, failures=failures + 1)
    return Step(register=False, wait_ms=backoff_ms(failures + 1), failures=failures + 1)
