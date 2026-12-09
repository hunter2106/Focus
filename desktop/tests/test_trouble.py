"""
The timer's log of its own problems.

Small, because what it decides is small: whether a message is worth writing
again, and that writing it can never be the thing that breaks. Both rules
come out of one afternoon where the floating timer stopped reporting, which
with the effort clock means a focus phase that no amount of work can finish,
and the only evidence left afterwards was that the process was alive and
silent.
"""

import pathlib
import tempfile
import unittest

from focus.trouble import FLOOR_MS, MAX_BYTES, REMEMBER, REPEAT_MS, Troubles, worth_saying


class WhetherToSayItAgain(unittest.TestCase):
    def test_something_never_said_is_always_worth_saying(self):
        self.assertTrue(worth_saying(None, 0))

    def test_the_same_thing_again_at_once_is_not(self):
        # The timer wakes four times a second. A problem on every tick would
        # be a hundred thousand identical lines an hour, which is the same
        # as no log at all.
        self.assertFalse(worth_saying(1_000, 1_000))

    def test_but_it_is_once_the_interval_has_passed(self):
        self.assertTrue(worth_saying(1_000, 1_000 + REPEAT_MS))
        self.assertFalse(worth_saying(1_000, 1_000 + REPEAT_MS - 1))

    def test_a_clock_that_went_backwards_says_it_rather_than_waiting(self):
        # A laptop resumed in another timezone would otherwise log nothing
        # until the clock caught up, which is hours.
        self.assertTrue(worth_saying(1_000_000, 1_000))


class WritingItDown(unittest.TestCase):
    def setUp(self):
        self.said = []
        self.now = 1_000
        # No floor in this group: what these are about is the dedupe by
        # message, and a floor would make every test here a test of the
        # floor instead. It has its own group below.
        self.log = Troubles(
            write=self.said.append, clock=lambda: self.now, floor_ms=0
        )

    def test_a_problem_is_written_with_a_timestamp(self):
        self.assertTrue(self.log.say("the tick failed"))
        self.assertEqual(1, len(self.said))
        self.assertIn("the tick failed", self.said[0])
        self.assertTrue(self.said[0].endswith("\n"))

    def test_the_same_problem_twice_is_written_once(self):
        self.log.say("the tick failed")
        self.assertFalse(self.log.say("the tick failed"))
        self.assertEqual(1, len(self.said))

    def test_two_different_problems_are_both_written(self):
        self.log.say("one")
        self.log.say("two")
        self.assertEqual(2, len(self.said))

    def test_a_problem_that_lasts_is_repeated_at_the_interval(self):
        # So a line says it is still happening, rather than the log showing
        # one line for a fault that lasted all afternoon.
        self.log.say("still broken")
        self.now += REPEAT_MS
        self.assertTrue(self.log.say("still broken"))

    def test_the_last_thing_said_is_kept_for_anything_that_wants_it(self):
        self.log.say("the figures are not reaching the daemon")
        self.assertEqual("the figures are not reaching the daemon", self.log.last)

    def test_nothing_is_written_for_nothing(self):
        self.assertFalse(self.log.say(""))
        self.assertFalse(self.log.say("   "))
        self.assertEqual([], self.said)

    def test_a_writer_that_raises_does_not_raise_here(self):
        """
        The whole point. This is called from the handler of last resort, so a
        logger that can throw turns a skipped tick into a dead timer, which
        is the fault it exists to report.
        """
        def angry(line):
            raise OSError("read only file system")

        log = Troubles(write=angry, clock=lambda: 1_000)
        self.assertTrue(log.say("something"))


class TheFloorUnderAllOfThem(unittest.TestCase):
    """
    The dedupe above is by message, which is no defence against a message
    that varies. An exception whose text carries an address or a millisecond
    is a different string every time, and the timer wakes four times a
    second: that is fourteen thousand lines an hour, each one unique, which
    is the same unreadable log the dedupe was meant to prevent.
    """

    def setUp(self):
        self.said = []
        self.now = 1_000
        self.log = Troubles(
            write=self.said.append, clock=lambda: self.now, floor_ms=1_000
        )

    def test_two_different_problems_at_once_are_one_line(self):
        self.assertTrue(self.log.say("one"))
        self.assertFalse(self.log.say("two"))

    def test_the_second_gets_through_once_the_floor_has_passed(self):
        self.log.say("one")
        self.now += 1_000
        self.assertTrue(self.log.say("two"))

    def test_a_message_that_changes_every_tick_cannot_flood_it(self):
        for tick in range(400):
            self.now += 250  # four times a second, which is the timer's rate
            self.log.say(f"the tick failed: RuntimeError at 0x{tick:x}")
        # A hundred seconds at the timer's rate, floored at one a second.
        self.assertLessEqual(len(self.said), 101)

    def test_the_table_of_what_has_been_said_is_bounded(self):
        for tick in range(REMEMBER * 4):
            self.now += 1_000
            self.log.say(f"problem {tick}")
        self.assertLessEqual(len(self.log._said), REMEMBER)

    def test_the_floor_is_shorter_than_the_repeat(self):
        # They are different rules: one is "not the same thing again", the
        # other is "not anything at all yet". Inverting them would make the
        # dedupe unreachable.
        self.assertLess(FLOOR_MS, REPEAT_MS)


class OnARealDisk(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name) / "deeper" / "overlay.log"

    def test_the_directory_is_made_if_it_is_not_there(self):
        Troubles(path=self.path, floor_ms=0).say("hello")
        self.assertTrue(self.path.exists())
        self.assertIn("hello", self.path.read_text())

    def test_lines_accumulate(self):
        log = Troubles(path=self.path, floor_ms=0)
        log.say("first")
        log.say("second")
        self.assertEqual(2, len(self.path.read_text().strip().splitlines()))

    def test_the_file_is_capped_and_the_newest_half_is_kept(self):
        # An unbounded log in a home directory is a promise to fill the disk.
        log = Troubles(
            path=self.path, max_bytes=2_000, repeat_ms=0, floor_ms=0
        )
        for index in range(400):
            log.say(f"problem number {index}")
        self.assertLessEqual(self.path.stat().st_size, 2_000 + 200)
        kept = self.path.read_text()
        self.assertIn("problem number 399", kept)
        self.assertNotIn("problem number 0 ", kept)

    def test_a_path_that_cannot_be_written_is_not_an_error_here(self):
        log = Troubles(path=pathlib.Path("/proc/version/nope/overlay.log"))
        self.assertTrue(log.say("something"))

    def test_the_default_cap_is_small_enough_to_be_harmless(self):
        self.assertLessEqual(MAX_BYTES, 1024 * 1024)
