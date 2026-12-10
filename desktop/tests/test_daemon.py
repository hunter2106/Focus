"""
Tests for the daemon's loop.

The clock, the sleep and the world are all injected, so a whole session is
walked here in microseconds and the sequence of holds and releases is checked
against the plan's phases. Nothing in this file touches a cgroup.

The cases that matter most are the exits. A frozen app cannot be rescued
conveniently, so a daemon that goes away without releasing leaves apps held
until a reboot.
"""

import tempfile
import unittest
from pathlib import Path

from focus.cgroups import HoldReport
from focus.claims import LOCAL, REMOTE, ClaimBox
from focus.core.allowlist import Allowlist
from focus.core.effort import CLAIM_BANK_MS, CLAIM_STALE_MS, Claim
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart
from focus.core.state import StoredState
from focus.core.supervisor import Enforcement
from focus.daemon import Loop
from focus.store import EffectiveStore, SessionStore

START = SessionStart(wall_ms=1_700_000_000_000, boot_ms=1_000_000)
BLOCKED = ("discord", "vlc")

# Large enough that every sleep lands exactly on the next phase boundary,
# which walks a plan in one iteration per phase.
TO_THE_BOUNDARY = 10**9

SECOND = 1_000
HOUR_MS = 60 * MINUTE_MS


class FakeEnforcer:
    def __init__(self, report: HoldReport | None = None, held: int = 0):
        self.calls: list[str] = []
        self.blocked_seen: list[tuple[str, ...]] = []
        self.report = report or HoldReport(holder="/focus.slice/held", system_holder=True)
        self.held = held
        self.strays: tuple[str, ...] = ()

    def hold(self, blocked):
        self.calls.append("hold")
        self.blocked_seen.append(tuple(blocked))
        return self.report

    def release(self):
        self.calls.append("release")
        return self.held

    def thaw_strays(self):
        self.calls.append("thaw_strays")
        return self.strays


class Harness(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = SessionStore(Path(self.directory.name) / "session.json")
        # Injected, or the loop writes the effort clock to /var/lib/focus on
        # the machine running the tests. The first run of these caught that,
        # which is the whole argument for the store being a parameter.
        self.clocks = EffectiveStore(Path(self.directory.name) / "effective.json")
        self.boot_id = "boot-one"
        self.enforcer = FakeEnforcer()
        self.logged: list[str] = []
        # Shared by every class below, because the helpers that use them are
        # on this harness now: two copies of "claim a cumulative total" is
        # two definitions of what a reporter does.
        self.box = ClaimBox()
        self.claimed = 0
        self.elapsed = 0
        self.slept: list[float] = []

    def _loop(self, poll_ms=TO_THE_BOUNDARY, claims=None):
        return Loop(
            store=self.store,
            enforcer=self.enforcer,
            wall=lambda: START.wall_ms + self.elapsed,
            boot=lambda: START.boot_ms + self.elapsed,
            sleep=self._sleep,
            log=self.logged.append,
            poll_ms=poll_ms,
            clocks=self.clocks,
            boot_id_of=lambda: self.boot_id,
            # None by default, which is the daemon with no API: no reporter
            # can reach it, so the clock runs on attendance. The tests about
            # effort pass a box.
            claims=claims,
        )

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.elapsed += int(seconds * 1000)

    def _at(self, loop, elapsed_ms):
        """
        Run one iteration with the session this far along.

        Two iterations, not one, and that is the behaviour rather than the
        harness: the first tick of a session plants the clock and measures
        nothing, so a test that teleported straight to minute twenty-six
        would find a session still at its beginning. Which is correct, and
        is what a daemon restarted mid session now sees.
        """
        loop.run_once()
        self.elapsed = elapsed_ms
        return loop.run_once()

    def clock(self):
        return self.clocks.load()

    def claim(self, worked_ms, source=LOCAL, session=START.wall_ms, age_ms=0):
        self.box.note(
            source,
            Claim(
                session_start_wall_ms=session,
                worked_ms=worked_ms,
                received_wall_ms=START.wall_ms + self.elapsed - age_ms,
            ),
        )

    def work(self, loop, step_ms, ticks, active_ms=None):
        """
        Run the loop for a while, claiming active_ms of work per step.

        active_ms defaults to the whole step, which is you typing throughout.
        Zero is you sitting still. The claim is cumulative, as it is on the
        wire, so this adds to a running total rather than restating a window.
        """
        earned = step_ms if active_ms is None else active_ms
        for _ in range(ticks):
            self.elapsed += step_ms
            self.claimed += earned
            self.claim(self.claimed)
            loop.run_once()

    def _save(self, settings=None, allowlist=None):
        self.store.save(StoredState(
            session=Session(settings or FocusSettings(), START),
            allowlist=allowlist or Allowlist(task="DSA", freeze=BLOCKED),
        ))


class TheDaemonKeepsTheEffortClock(Harness):
    """
    Nothing reads the clock yet, so none of this changes a phase boundary.
    What it does prove is the three things that can only really go wrong in
    production: the file, whose session it belongs to, and what a reboot
    does to it.
    """

    def clock(self):
        return self.clocks.load()

    def test_no_session_means_no_clock_is_written(self):
        self._loop().run_once()
        self.assertIsNone(self.clock())

    def test_a_session_starts_its_clock_at_zero(self):
        self._save()
        self._loop().run_once()
        clock = self.clock()
        self.assertIsNotNone(clock)
        self.assertEqual(0, clock.effective_ms)
        self.assertEqual(START.wall_ms, clock.session_start_wall_ms)

    def test_and_says_so_once_rather_than_every_tick(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        self.assertEqual(
            1, len([m for m in self.logged if "effort clock started" in m])
        )

    def test_it_moves_on_by_the_span_between_ticks(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 5 * MINUTE_MS
        loop.run_once()
        self.assertEqual(5 * MINUTE_MS, self.clock().effective_ms)

    def test_which_is_wall_elapsed_when_nothing_can_report(self):
        # This Loop has no claim box, which is the --no-api daemon and the
        # daemon whose port was taken: there is no channel a claim could
        # arrive on, so the clock tracks exactly what the session tracked
        # before any of this existed and not one boundary moves. A daemon
        # with a box behaves quite differently; see below.
        self._save()
        loop = self._loop()
        loop.run_once()
        for _ in range(4):
            self.elapsed += 3 * MINUTE_MS
            loop.run_once()
        self.assertEqual(12 * MINUTE_MS, self.clock().effective_ms)

    def test_it_survives_the_daemon_being_replaced(self):
        # Two Loops over one store, which is what a restart looks like from
        # the file's point of view.
        self._save()
        self._loop().run_once()
        self.elapsed += 2 * MINUTE_MS
        self._loop().run_once()
        self.assertEqual(2 * MINUTE_MS, self.clock().effective_ms)

    def test_a_clock_from_another_session_is_ignored_rather_than_inherited(self):
        # The head start this check exists to prevent: a session that ran
        # for twenty minutes, then a new one started, and the file still
        # there claiming twenty minutes are done.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 20 * MINUTE_MS
        loop.run_once()
        self.assertEqual(20 * MINUTE_MS, self.clock().effective_ms)

        later = SessionStart(wall_ms=START.wall_ms + 10**6, boot_ms=START.boot_ms)
        self.store.save(StoredState(
            session=Session(FocusSettings(), later),
            allowlist=Allowlist(task="DSA", freeze=BLOCKED),
        ))
        loop.run_once()
        self.assertEqual(0, self.clock().effective_ms)
        self.assertEqual(later.wall_ms, self.clock().session_start_wall_ms)

    def test_a_finished_session_takes_its_clock_with_it(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += FocusSettings().build_plan().total_ms + MINUTE_MS
        loop.run_once()
        self.assertIsNone(self.clock())

    def test_a_reboot_measures_the_span_on_the_wall_clock(self):
        # The boot clock restarted, so the difference on it is meaningless.
        # Three minutes of wall time passed, and three is what is credited.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 3 * MINUTE_MS
        self.boot_id = "boot-two"
        loop.boot = lambda: 42
        loop.run_once()
        self.assertEqual(3 * MINUTE_MS, self.clock().effective_ms)

    def test_a_clock_that_cannot_be_written_does_not_stop_the_daemon(self):
        # A daemon that exits because it could not write a convenience file
        # is a daemon that has stopped holding your apps.
        self._save()
        self.clocks.path = Path("/var/lib/focus-does-not-exist/nope/clock.json")
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.HOLD)

    def test_and_complains_once_rather_than_every_second(self):
        self._save()
        self.clocks.path = Path("/var/lib/focus-does-not-exist/nope/clock.json")
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        loop.run_once()
        self.assertEqual(
            1, len([m for m in self.logged if "could not write" in m])
        )


class WhenNobodyIsReporting(Harness):
    """
    The deadlock the daemon could see all along and never mentioned.

    A focus phase advances on nothing but a claim. So a session whose
    reporters have all gone quiet cannot end, whatever the person at the desk
    does, and the only way out is a password. That is not a hypothetical: an
    afternoon went to exactly this, with the timer alive and silent and the
    daemon holding the apps and saying nothing about why.

    The daemon cannot tell a crashed timer from a closed one from a person
    who walked away. What it can tell exactly is that no claim from anybody
    is fresh, which during a focus phase means the clock cannot move. One
    line when that starts and one when it ends.
    """

    def setUp(self):
        super().setUp()
        self.box = ClaimBox()

    def said(self, fragment):
        return len([line for line in self.logged if fragment in line])

    def quiet(self, loop, ticks, step_ms=10 * SECOND):
        for _ in range(ticks):
            self.elapsed += step_ms
            loop.run_once()

    def test_a_short_silence_is_not_worth_a_word(self):
        # Five seconds between reports is normal, and a reporter is allowed
        # to miss a couple without anybody being told.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.claim(10 * SECOND)
        self.quiet(loop, 6)
        self.assertEqual(0, self.said("nothing has reported"))

    def test_a_session_that_has_only_just_begun_is_not_a_silence(self):
        # What the first live session said, one second in: "nothing has
        # reported effort for 1 min", while the timer was alive and about to
        # send its first claim. Nothing had reported because nothing had had
        # the chance yet, which is not the same fact as everybody having gone
        # quiet, though the test for freshness cannot tell them apart.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.quiet(loop, 2, step_ms=SECOND)
        self.assertEqual(0, self.said("nothing has reported"), self.logged)

    def test_nor_is_the_first_report_interval(self):
        # The timer claims every five seconds, so several seconds with no
        # claim in them is the ordinary state of a session that has just
        # started rather than a fault worth a line.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.quiet(loop, 8, step_ms=SECOND)
        self.assertEqual(0, self.said("nothing has reported"), self.logged)

    def test_it_says_how_long_the_silence_actually_was(self):
        # The figure was max(1, quiet // 60_000), so a one second gap printed
        # as "1 min". This line is read when a block will not advance, and a
        # number invented there is worse than no number at all.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.claim(10 * SECOND)
        loop.run_once()
        self.quiet(loop, 25)
        said = [line for line in self.logged if "nothing has reported" in line]
        self.assertTrue(said, self.logged)
        self.assertIn("for 2 min", said[0])

    def test_a_long_one_is_said_out_loud(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.claim(10 * SECOND)
        self.quiet(loop, 20)
        self.assertEqual(1, self.said("nothing has reported"))

    def test_and_it_says_what_to_do_about_it(self):
        # The one action that always works. Without it the line is a
        # complaint rather than a way out.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.quiet(loop, 20)
        self.assertTrue(
            any("focusctl stop" in line for line in self.logged), self.logged
        )

    def test_it_is_not_repeated_every_tick(self):
        # A line a second for as long as a fault lasts is how the journal
        # became unreadable before, and the night the machine locked up the
        # last fourteen lines were all routine.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.quiet(loop, 40)
        self.assertLessEqual(self.said("nothing has reported"), 3)

    def test_a_reporter_coming_back_is_said_too(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.quiet(loop, 20)
        self.claim(10 * SECOND)
        loop.run_once()
        self.assertEqual(1, self.said("reporting again"))

    def test_a_break_is_not_a_silence_worth_reporting(self):
        # A break advances on the ordinary clock with nobody claiming, which
        # is the whole point of a break. Warning there would mean warning
        # through every break of every session.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 150)
        self.assertFalse(self.clock().stalled(
            self.store.load().session.settings.build_plan()
        ))
        self.quiet(loop, 20)
        self.assertEqual(0, self.said("nothing has reported"))

    def test_attendance_mode_has_no_reporters_to_miss(self):
        # With no claim box there is nothing that could report, by
        # construction, and the clock advances by the whole span anyway.
        self._save()
        loop = self._loop(claims=None)
        loop.run_once()
        self.quiet(loop, 20)
        self.assertEqual(0, self.said("nothing has reported"))


class TheClockRunsOnWorkRatherThanTime(Harness):
    """
    The behaviour change, and the one worth being suspicious of.

    A focus phase now advances by the work a reporter claims, clamped to a
    span this daemon timed on its own clock. Sitting at the desk doing
    nothing does not end a block, and no claim, however large or however
    forged, ends one sooner than wall time would have.

    Every test here steps the clock by hand and says what was claimed at each
    step, which is what a reporter speaking every five seconds looks like
    from in here.
    """

    def setUp(self):
        super().setUp()
        self.box = ClaimBox()
        self.claimed = 0

    def test_a_focus_phase_does_not_advance_while_nothing_is_claimed(self):
        # The headline. Ten minutes at the desk with the keyboard untouched
        # buy nothing at all.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 60, active_ms=0)
        self.assertEqual(0, self.clock().effective_ms)
        self.assertIs(loop.run_once().enforcement, Enforcement.HOLD)

    def test_but_the_wall_clock_time_it_cost_is_still_counted(self):
        # The denominator for "25 minutes of effort took 48 of clock", and
        # the number the worked share would read 100% for ever without.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 60, active_ms=0)
        self.assertEqual(10 * MINUTE_MS, self.clock().focus_wall_ms)

    def test_working_throughout_moves_it_exactly_as_time_used_to(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 30)
        self.assertEqual(5 * MINUTE_MS, self.clock().effective_ms)

    def test_working_half_the_time_takes_twice_as_long(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 60, active_ms=5 * SECOND)
        self.assertEqual(5 * MINUTE_MS, self.clock().effective_ms)
        self.assertEqual(10 * MINUTE_MS, self.clock().focus_wall_ms)

    def test_a_block_lasts_until_the_work_is_done_and_not_until_the_time_is_up(self):
        # Twenty-five minutes of plan, worked at half rate. At minute forty
        # the block is still running, which before this change was
        # impossible.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 240, active_ms=5 * SECOND)
        snapshot = self.store.load().session.snapshot(self.clock().effective_ms)
        self.assertEqual(40 * MINUTE_MS, self.elapsed)
        self.assertTrue(snapshot.kind.is_focus)
        self.assertIs(loop.run_once().enforcement, Enforcement.HOLD)

    def test_a_claim_larger_than_the_span_buys_only_the_span(self):
        # The floor the whole design rests on: an hour claimed inside a ten
        # second tick buys ten seconds.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += 10 * SECOND
        self.claim(60 * MINUTE_MS)
        loop.run_once()
        self.assertEqual(10 * SECOND, self.clock().effective_ms)

    def test_and_only_the_span_is_written_down_as_spent(self):
        """
        The quieter half of the clamp, and the one a test of the clock alone
        would miss. advance() clamps activity to the span again, so a credit
        that escaped the first clamp would still not move the phase; what it
        would do is record an hour as spent against a claim that bought ten
        seconds, and the backlog accounting would be wrong from then on.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += 10 * SECOND
        self.claim(60 * MINUTE_MS)
        loop.run_once()
        self.assertEqual(10 * SECOND, self.clock().credited_total_ms)

    def test_a_forged_total_buys_at_most_the_bank_before_it_has_to_speak_again(self):
        # A reporter that was quiet for an hour, or lied about one, cannot
        # spend the whole backlog on the tick it arrives on.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += HOUR_MS
        self.claim(HOUR_MS)
        loop.run_once()
        self.assertEqual(CLAIM_BANK_MS, self.clock().effective_ms)

    def test_a_claim_about_another_session_moves_nothing(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += MINUTE_MS
        self.claim(MINUTE_MS, session=START.wall_ms + 10**6)
        loop.run_once()
        self.assertEqual(0, self.clock().effective_ms)

    def test_a_reporter_that_stopped_talking_stops_moving_the_clock(self):
        # Not the same as one claiming zero: a dead reporter is no evidence
        # either way, and the answer to no evidence is to stall.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += MINUTE_MS
        self.claim(MINUTE_MS, age_ms=CLAIM_STALE_MS + SECOND)
        loop.run_once()
        self.assertEqual(0, self.clock().effective_ms)

    def test_two_devices_watching_one_person_are_not_added_together(self):
        """
        Both saw the same ten seconds of a twenty second span. Adding them
        would credit the whole span and let a laptop and a phone on one desk
        earn a block twice as fast as either alone.

        Half the span each, deliberately. Two claims of the whole span would
        sum to more than the span and be clamped back down to it by the
        clamp, so the sum would be invisible and this test would pass whether
        the combine took the maximum or not.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += 20 * SECOND
        self.claim(10 * SECOND, source=LOCAL)
        self.claim(10 * SECOND, source=REMOTE)
        loop.run_once()
        self.assertEqual(10 * SECOND, self.clock().effective_ms)

    def test_a_device_that_saw_less_is_not_dead_weight_for_the_session(self):
        """
        The session that found this, in miniature.

        The phone watches you work for a minute; the laptop, sitting idle on
        the desk, sees none of it. Then you put the phone down and work at
        the laptop. Under a maximum over cumulative totals the laptop's own
        total is below everything already paid out, so the clock stops for
        good and the block can only be ended by a password. Under a maximum
        over each source's unpaid backlog, the laptop's thirty seconds is
        thirty seconds.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        phone = 0
        self.claim(0, source=LOCAL)
        for _ in range(6):
            self.elapsed += 10 * SECOND
            phone += 10 * SECOND
            self.claim(phone, source=REMOTE)
            self.claim(0, source=LOCAL)
            loop.run_once()
        self.assertEqual(MINUTE_MS, self.clock().effective_ms)

        laptop = 0
        for _ in range(3):
            self.elapsed += 10 * SECOND
            laptop += 10 * SECOND
            self.claim(laptop, source=LOCAL)
            loop.run_once()
        self.assertEqual(MINUTE_MS + 30 * SECOND, self.clock().effective_ms)

    def test_a_baseline_does_not_outlive_the_session_it_belongs_to(self):
        """
        One session replaced by another between two ticks, which is a stop
        and a start inside the same second.

        A baseline belongs to one source and one session. Left over, it sits
        above everything the new session claims and refuses to credit any of
        it, which is the same freeze as the bug this rule was written for,
        arriving by a different door. No test caught this one either until it
        was looked for.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 6)
        self.assertEqual(MINUTE_MS, self.clock().effective_ms)

        later = SessionStart(
            wall_ms=START.wall_ms + HOUR_MS, boot_ms=START.boot_ms + HOUR_MS
        )
        self.store.save(StoredState(
            session=Session(FocusSettings(), later),
            allowlist=Allowlist(task="DSA", freeze=BLOCKED),
        ))
        self.elapsed += HOUR_MS
        loop.run_once()
        self.assertEqual(0, self.clock().effective_ms)

        for worked in (10 * SECOND, 20 * SECOND):
            self.elapsed += 10 * SECOND
            self.claim(worked, session=later.wall_ms)
            loop.run_once()
        self.assertEqual(20 * SECOND, self.clock().effective_ms)

    def test_and_the_same_second_is_still_not_funded_twice(self):
        # The guard the maximum exists for, now that the maximum is over
        # backlogs. Both devices watch the same twenty seconds, both grow by
        # it, and the clock moves by twenty seconds rather than forty.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        both = 0
        for _ in range(2):
            self.elapsed += 10 * SECOND
            both += 10 * SECOND
            self.claim(both, source=LOCAL)
            self.claim(both, source=REMOTE)
            loop.run_once()
        self.assertEqual(20 * SECOND, self.clock().effective_ms)

    def test_a_reporter_arriving_mid_session_buys_nothing_with_its_backlog(self):
        # A phone paired half way through a block arrives claiming every
        # minute of it. It cannot prove which of those minutes were already
        # credited, so all of them are assumed to have been.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 6)
        self.assertEqual(MINUTE_MS, self.clock().effective_ms)

        self.elapsed += 10 * SECOND
        self.claim(MINUTE_MS, source=REMOTE)
        loop.run_once()
        self.assertEqual(MINUTE_MS, self.clock().effective_ms)

    def test_whichever_device_saw_more_of_you_is_the_one_believed(self):
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += 20 * SECOND
        self.claim(5 * SECOND, source=LOCAL)
        self.claim(20 * SECOND, source=REMOTE)
        loop.run_once()
        self.assertEqual(20 * SECOND, self.clock().effective_ms)

    def test_a_break_runs_on_the_ordinary_clock_with_nobody_claiming(self):
        # You earned the break by working for the block. Sitting in the
        # kitchen through it is the entire point of a break.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 150)
        self.assertEqual(25 * MINUTE_MS, self.clock().effective_ms)

        self.work(loop, 10 * SECOND, 18, active_ms=0)
        snapshot = self.store.load().session.snapshot(self.clock().effective_ms)
        self.assertFalse(snapshot.kind.is_focus)
        self.assertIs(loop.run_once().enforcement, Enforcement.RELEASE)

    def test_the_clock_never_goes_backwards_whatever_arrives(self):
        # A phone reinstalled mid session arrives claiming less than it has
        # already spent. The answer is to stall, not to rewind.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 6)
        banked = self.clock().effective_ms
        self.assertEqual(MINUTE_MS, banked)

        for worked in (0, 10, -5_000, 1):
            self.elapsed += 10 * SECOND
            self.claim(worked)
            loop.run_once()
            self.assertGreaterEqual(self.clock().effective_ms, banked)
            banked = self.clock().effective_ms
        self.assertEqual(MINUTE_MS, banked)

    def test_an_honest_reporter_that_dies_stalls_the_clock_at_once(self):
        # Its last claim has nothing outstanding on it, so there is nothing
        # left to spend. Closing the floating timer looks like this.
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.work(loop, 10 * SECOND, 6)
        banked = self.clock().effective_ms

        for _ in range(6):
            self.elapsed += 10 * SECOND
            loop.run_once()
        self.assertEqual(banked, self.clock().effective_ms)

    def test_but_an_inflated_one_goes_on_paying_out_until_it_goes_stale(self):
        """
        The bound worth stating, because it is not the one the bank
        suggests. The bank caps what one tick may spend, not what one claim
        may spend in total: a claim with an hour outstanding credits a tick's
        worth every tick, at wall rate, for as long as it stays fresh. Two
        minutes, and then it is ignored and the clock stalls.

        Which is the floor holding rather than failing. Wall rate is exactly
        the behaviour that came before any of this, so the worst a forged
        total buys is two minutes of the old app. It is still worth a test,
        because "a dead reporter stops moving the clock" is true only after
        that window and reads as though it were immediate.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += SECOND
        self.claim(HOUR_MS, age_ms=0)
        loop.run_once()
        # The daemon's own clock, not the file: the file is written at most
        # every five seconds and this is one second in.
        self.assertEqual(SECOND, loop.clock.effective_ms)

        # The reporter is gone. Its claim is still in the box and still
        # fresh, and the clock keeps wall time while that is true. Past the
        # window it is ignored, and the stall arrives.
        while self.elapsed <= 2 * CLAIM_STALE_MS:
            self.elapsed += SECOND
            loop.run_once()
        paid_out = self.clock().effective_ms
        # Everything from the moment it was claimed to the moment it went
        # stale, and nothing after. Within a tick either way, since
        # freshness is checked once per tick.
        self.assertAlmostEqual(CLAIM_STALE_MS + SECOND, paid_out, delta=SECOND)

        for _ in range(120):
            self.elapsed += SECOND
            loop.run_once()
        self.assertEqual(paid_out, self.clock().effective_ms)

    def test_a_session_nobody_works_does_not_finish_by_itself_any_more(self):
        """
        Gone by request, and the one consequence worth stating out loud.

        There used to be a wall clock moment at which a session was
        guaranteed to be over. There is not one now: a plan is a quantity of
        work, and work nobody does is never done. A session left running on
        an empty desk stays running, and ending it costs the password that
        ending it early always cost.
        """
        self._save()
        loop = self._loop(claims=self.box)
        loop.run_once()
        self.elapsed += 24 * HOUR_MS
        loop.run_once()
        self.assertIsNotNone(self.clock())
        self.assertIs(loop.run_once().enforcement, Enforcement.HOLD)

    def test_a_claim_is_forgotten_with_the_session_it_was_about(self):
        # A five minute plan of one phase, worked through, which is now the
        # only way a session reaches its end.
        self._save(settings=FocusSettings(focus_minutes=1, focus_blocks_per_set=1, sets=1))
        loop = self._loop(claims=self.box)
        loop.run_once()
        # Exactly the plan, so the tick that notices is the tick that was
        # just claimed to. A reporter that speaks again afterwards puts a
        # claim back in the box, and combine() drops it on identity: this is
        # the tidying, not the check that makes a stale claim worthless.
        self.work(loop, 10 * SECOND, 30)
        self.assertIsNone(self.clock())
        self.assertEqual((), self.box.all())


class HowOftenTheClockReachesTheDisk(Harness):
    """
    The write is a temporary file, an fsync and a rename. At one hertz that
    is eighty six thousand of each a day on the root filesystem, for a
    figure nobody consults between one second and the next, so it is
    throttled.

    The clock lives in memory and the file is a copy for other processes.
    Not for the arithmetic's sake: a clock carries the stamps its span is
    measured from, so reading a copy four seconds old and crediting four
    seconds lands where four one second ticks land, and that was tried as a
    negative control and stayed green. It is for the write failing, which is
    the last test here.
    """

    def writes(self):
        return len([m for m in self.logged if m.startswith("wrote")])

    def _loop(self, **kwargs):
        loop = super()._loop(**kwargs)
        # Counted here rather than by stat()ing the file, so a write of
        # identical bytes still counts as a write: it is the fsync and the
        # rename that cost, not the change.
        original = loop._write_clock

        def noted(clock):
            self.logged.append(f"wrote {clock.effective_ms}")
            return original(clock)

        loop._write_clock = noted
        return loop

    def test_the_first_tick_of_a_session_writes_at_once(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        self.assertEqual(1, self.writes())
        self.assertIsNotNone(self.clocks.load())

    def test_a_moving_clock_reaches_the_disk_every_second(self):
        """
        One write a second while the clock is moving, because that is the
        rate the window counts down at.

        It used to be one write every five. Nothing outside this process can
        see the clock except by reading the file, so the countdown sat still
        for five seconds and then jumped five, which is not a timer. The
        write is an fsync, so it is not free; what pays for it is the
        heartbeat below, which costs nothing while nothing is being earned.
        """
        self._save()
        loop = self._loop()
        loop.run_once()
        for _ in range(4):
            self.elapsed += 1_000
            loop.run_once()
        self.assertEqual(5, self.writes())

    def test_and_a_tick_inside_that_second_does_not(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        for _ in range(3):
            self.elapsed += 250
            loop.run_once()
        self.assertEqual(1, self.writes())

    def test_a_clock_that_is_not_moving_waits_for_the_heartbeat(self):
        """
        A session spent away from the desk earns nothing, so the clock does
        not move, so there is nothing to write down. It is still written now
        and then: the phone's blocker reads the stamp to tell "the clock says
        focus" from "nothing has written a clock for a minute", so a stalled
        clock that stopped being written would read as a fault.
        """
        self._save()
        loop = self._loop()
        loop.run_once()
        stalled = loop.clock
        plan = FocusSettings().build_plan()
        before = self.writes()
        written_at = loop._flushed_boot_ms
        for second in range(1, 5):
            loop._flush_clock(stalled, plan, written_at + second * 1_000)
        self.assertEqual(before, self.writes())
        loop._flush_clock(stalled, plan, written_at + 5_000)
        self.assertEqual(before + 1, self.writes())

    def test_a_phase_change_is_never_throttled(self):
        # The edge something else acts on: the phone's blocker reads a stored
        # number rather than deriving one, so a break that reached the disk
        # five seconds late would be five seconds of a break spent blocked.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed = FocusSettings().build_plan().phases[0].duration_ms
        loop.run_once()
        self.assertEqual(2, self.writes())
        snapshot = self.store.load().session.snapshot(self.clocks.load().effective_ms)
        self.assertFalse(snapshot.kind.is_focus)

    def test_the_unflushed_seconds_are_still_counted(self):
        self._save()
        loop = self._loop()
        loop.run_once()
        for _ in range(5):
            self.elapsed += 1_000
            loop.run_once()
        self.assertEqual(5_000, loop.clock.effective_ms)

    def test_a_clock_that_cannot_be_written_goes_on_moving(self):
        """
        Why the clock is held in memory, and the one thing that would
        genuinely break without it.

        A full disk or a read only root leaves the file where it was for
        ever. A daemon that read it back each tick would start from the same
        figure every time and never get past one span, so the session would
        freeze part way through a focus phase, holding your apps, with
        nothing any amount of work could do to release them. The written
        copy is allowed to fail. The session is not.
        """
        self._save()
        self.clocks.path = Path("/var/lib/focus-does-not-exist/nope/clock.json")
        loop = self._loop()
        loop.run_once()
        for _ in range(10):
            self.elapsed += 1_000
            loop.run_once()
        self.assertEqual(10_000, loop.clock.effective_ms)
        self.assertEqual(
            1, len([m for m in self.logged if "could not write" in m])
        )

    def test_stopping_writes_what_the_last_flush_missed(self):
        # Under a second, since a second of work now reaches the disk on its
        # own. The part worth keeping is the same: the seconds between the
        # last write and the stop are not lost.
        self._save()
        loop = self._loop()
        loop.run_once()
        self.elapsed += 900
        loop.run_once()
        self.assertEqual(0, self.clocks.load().effective_ms)

        loop.request_stop()
        loop.run()
        self.assertEqual(900, self.clocks.load().effective_ms)

    def test_a_restarted_daemon_picks_the_file_up_rather_than_its_memory(self):
        # Two Loops over one store. The second has nothing in memory, so the
        # file is the only thing that can tell it where the session is.
        self._save()
        first = self._loop()
        first.run_once()
        self.elapsed += 10_000
        first.run_once()
        self.assertEqual(10_000, self.clocks.load().effective_ms)

        self.elapsed += 10_000
        second = self._loop()
        second.run_once()
        self.assertEqual(20_000, second.clock.effective_ms)

    def test_an_idle_daemon_writes_nothing_at_all(self):
        loop = self._loop()
        for _ in range(10):
            self.elapsed += 1_000
            loop.run_once()
        self.assertEqual(0, self.writes())


class WithNoSession(Harness):
    def test_it_releases_and_never_holds(self):
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.RELEASE)
        self.assertEqual(self.enforcer.calls, ["release"])

    def test_it_says_so_once_rather_than_every_tick(self):
        loop = self._loop()
        loop.run_once()
        loop.run_once()
        loop.run_once()
        self.assertEqual([m for m in self.logged if "no session" in m],
                         ["release: no session is running"])


class DuringASession(Harness):
    def test_focus_holds_the_apps_from_the_allowlist(self):
        self._save()
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.HOLD)
        self.assertEqual(self.enforcer.calls, ["hold"])
        self.assertEqual(self.enforcer.blocked_seen, [BLOCKED])

    def test_the_blocklist_comes_from_the_stored_session_not_from_a_file(self):
        # Which is what makes it immutable for the life of the session.
        self._save(allowlist=Allowlist(task="writing", freeze=("slack",)))
        self._loop().run_once()
        self.assertEqual(self.enforcer.blocked_seen, [("slack",)])

    def test_a_break_releases(self):
        self._save()
        decision = self._at(self._loop(), 26 * MINUTE_MS)
        self.assertIs(decision.enforcement, Enforcement.RELEASE)
        self.assertEqual(self.enforcer.calls[-1], "release")

    def test_a_whole_session_holds_exactly_the_focus_phases(self):
        # Walked in fixed steps rather than by sleeping to each boundary,
        # because a focus phase no longer has a boundary it can sleep to:
        # when it ends depends on work not yet done. Half a minute a step,
        # which is finer than any phase here.
        settings = FocusSettings(focus_minutes=5, short_break_minutes=1, focus_blocks_per_set=3)
        self._save(settings)
        plan = settings.build_plan()
        loop = self._loop(poll_ms=30_000)
        step = 30_000

        seen = []
        wanted = []
        while self.elapsed < plan.total_ms:
            decision = loop.run_once()
            snapshot = plan.snapshot_at(self.elapsed)
            seen.append(decision.should_hold)
            wanted.append(snapshot is not None and snapshot.kind.is_focus)
            self.elapsed += step

        self.assertEqual(seen, wanted)
        # And it really did walk the whole plan rather than stopping early.
        self.assertEqual(plan.total_ms // step, len(seen))
        self.assertIn(True, seen)
        self.assertIn(False, seen)

    def test_the_session_is_cleared_once_the_plan_ends(self):
        self._save()
        decision = self._at(self._loop(), FocusSettings().build_plan().total_ms)
        self.assertTrue(decision.session_over)
        self.assertIsNone(self.store.load())
        self.assertIn("session finished, clearing it", self.logged)

    def test_clearing_a_finished_session_releases_rather_than_holds(self):
        self._save()
        self._at(self._loop(), FocusSettings().build_plan().total_ms)
        self.assertEqual(self.enforcer.calls[-1], "release")


class WhatItReports(Harness):
    def test_processes_it_held_are_named(self):
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            moved=(101, 102), moved_names=("Discord", "vlc"),
        )
        self._save()
        self._loop().run_once()
        self.assertIn("held 2 processes: Discord, vlc", self.logged)

    def test_a_refusal_is_never_silent(self):
        # A guard that refuses quietly is indistinguishable from one that is
        # not running.
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            kept=((7, "it is gnome-shell, which has to keep running"),),
            scopes_refused=(("/user.slice/x", "not a launched application"),),
        )
        self._save()
        self._loop().run_once()
        self.assertTrue(any("left 7 alone" in m for m in self.logged))
        self.assertTrue(any("refused /user.slice/x" in m for m in self.logged))

    def test_a_failure_to_hold_is_shouted_about(self):
        self.enforcer.report = HoldReport(
            holder="/focus.slice/held", system_holder=True,
            failed=((9, "permission denied"),),
        )
        self._save()
        self._loop().run_once()
        self.assertTrue(any("FAILED to hold 9" in m for m in self.logged))

    def test_rubbish_on_disk_does_not_stop_the_daemon(self):
        # A daemon that exits on a bad session file is a daemon that stops
        # enforcing, which is worse than one that enforces nothing loudly.
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{ not json")
        decision = self._loop().run_once()
        self.assertIs(decision.enforcement, Enforcement.RELEASE)


class Exits(Harness):
    def test_startup_thaws_what_an_earlier_run_left_frozen(self):
        self.enforcer.strays = ("/user.slice/x", "/user.slice/y")
        loop = self._loop()
        loop.request_stop()
        loop.run()
        self.assertEqual(self.enforcer.calls[0], "thaw_strays")
        self.assertIn("thawed 2 cgroups left frozen by an earlier run", self.logged)

    def test_stopping_releases_before_returning(self):
        self._save()
        loop = self._loop()
        loop.request_stop()
        loop.run()
        self.assertEqual(self.enforcer.calls[-1], "release")
        self.assertTrue(any("stopping, released" in m for m in self.logged))

    def test_an_exception_in_the_loop_still_releases(self):
        self._save()
        loop = self._loop()
        broken = FakeEnforcer()

        def explode(_blocked):
            broken.calls.append("hold")
            raise RuntimeError("the kernel said no")

        broken.hold = explode
        loop.enforcer = broken
        with self.assertRaises(RuntimeError):
            loop.run()
        self.assertEqual(broken.calls[-1], "release")

    def test_it_does_not_sleep_once_asked_to_stop(self):
        self._save()
        loop = self._loop()
        original = loop.run_once

        def stop_after_one():
            result = original()
            loop.request_stop()
            return result

        loop.run_once = stop_after_one
        loop.run()
        self.assertEqual(self.slept, [])

    def test_a_signal_handler_only_asks_and_does_not_act(self):
        # So a signal arriving mid hold cannot interleave with it. The release
        # happens on the way out of run(), in one place.
        loop = self._loop()
        loop.request_stop(15, None)
        self.assertTrue(loop.stopping)
        self.assertEqual(self.enforcer.calls, [])


if __name__ == "__main__":
    unittest.main()
