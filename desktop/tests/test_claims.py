"""
Tests for the box a claim waits in between arriving and being believed.

Small, because it should be. The deciding is in core/effort.py where it can
be tested as values; what is left here is "the later word from one source
replaces the earlier one, and two sources do not replace each other", which
is the one thing a mapping keyed by source buys and the one thing that would
be silently wrong if the key were ever taken from the body.
"""

import threading
import unittest

from focus.claims import LOCAL, REMOTE, ClaimBox
from focus.core.effort import Claim


def a_claim(worked_ms, session=1_000, received=50_000) -> Claim:
    return Claim(
        session_start_wall_ms=session, worked_ms=worked_ms, received_wall_ms=received
    )


class KeepingTheLatest(unittest.TestCase):
    def test_an_empty_box_has_nothing_to_say(self):
        self.assertEqual((), ClaimBox().all())

    def test_one_source_keeps_only_its_latest_word(self):
        box = ClaimBox()
        box.note(LOCAL, a_claim(1_000))
        box.note(LOCAL, a_claim(2_000))
        self.assertEqual((a_claim(2_000),), box.all())

    def test_two_sources_are_two_claims(self):
        # Not added together here or anywhere else: combine() takes the
        # larger, because two devices watching one person are the same
        # minutes seen twice.
        box = ClaimBox()
        box.note(LOCAL, a_claim(1_000))
        box.note(REMOTE, a_claim(5_000))
        self.assertEqual({1_000, 5_000}, {claim.worked_ms for claim in box.all()})

    def test_a_later_claim_may_be_smaller_and_still_replaces(self):
        # A reinstalled phone claiming less than it did. The box keeps what
        # it was told; refusing to go backwards is the clock's job, and
        # having it in both places is how the two come to disagree.
        box = ClaimBox()
        box.note(REMOTE, a_claim(9_000))
        box.note(REMOTE, a_claim(10))
        self.assertEqual((a_claim(10),), box.all())

    def test_clearing_forgets_everything(self):
        box = ClaimBox()
        box.note(LOCAL, a_claim(1_000))
        box.clear()
        self.assertEqual((), box.all())

    def test_the_two_source_names_are_not_the_same(self):
        self.assertNotEqual(LOCAL, REMOTE)


class AcrossThreads(unittest.TestCase):
    """
    The reason there is a lock. A claim arrives on a socket thread and is
    read on the loop thread, which in an interpreter without the global lock
    would be a dictionary being written while it is iterated.
    """

    def test_writing_while_reading_does_not_raise(self):
        box = ClaimBox()
        problems = []
        stop = threading.Event()

        def write():
            worked = 0
            while not stop.is_set():
                worked += 1
                box.note(LOCAL, a_claim(worked))

        def read():
            try:
                while not stop.is_set():
                    for claim in box.all():
                        self.assertGreaterEqual(claim.worked_ms, 0)
            except RuntimeError as error:  # pragma: no cover
                problems.append(error)

        threads = [threading.Thread(target=write), threading.Thread(target=read)]
        for thread in threads:
            thread.start()
        stop.wait(0.2)
        stop.set()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual([], problems)


if __name__ == "__main__":
    unittest.main()
