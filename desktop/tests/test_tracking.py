"""
Tests for the tracker, which is the arithmetic plus a clock, a bus and a file.

All three are injected, so a whole session is walked here in a few
milliseconds with no GNOME, no D-Bus and no real time passing. The readings
are a dictionary the test writes to, which is as close to sitting at the
keyboard as a test can get.
"""

import json
import pathlib
import tempfile
import unittest

from focus.core.activity import IDLE_THRESHOLD_MS, Record
from focus.core.effort import Effort
from focus.core.plan import MINUTE_MS, FocusSettings, Session, SessionStart
from focus.idle import IdleUnavailable
from focus.core.tasks import Day, Task
from focus.tracking import (
    ActivityStore,
    DayCache,
    Tracker,
    day_start_wall_ms,
    load_day,
    read_only_live,
    save_day,
    state_dir,
)

SECOND = 1_000


class Keyboard:
    """A fake pair of hands. idle_ms is whatever the test last said it was."""

    def __init__(self):
        self.idle_ms = 0
        self.available = True
        self.reads = 0

    def __call__(self) -> int:
        self.reads += 1
        if not self.available:
            raise IdleUnavailable("no idle monitor in this test")
        return self.idle_ms


def so_far(session: Session | None, elapsed_ms: int) -> Effort:
    """
    The effort pair for a session this far along, with you at the desk for
    all of it.

    Effort.from_elapsed is the same thing a reader with no clock to read
    falls back to, so these walks are about what the tracker credits rather
    than about the clock feeding it: the person is present for the whole
    walk, and whether a given second counts is what the idle readings decide.
    """
    if session is None:
        return Effort()
    return Effort.from_elapsed(session.settings.build_plan(), elapsed_ms)


def a_session(minutes=25, blocks=1, start_wall_ms=1_700_000_000_000) -> Session:
    return Session(
        settings=FocusSettings(focus_minutes=minutes, focus_blocks_per_set=blocks),
        start=SessionStart(wall_ms=start_wall_ms, boot_ms=start_wall_ms),
    )


class TrackerCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "activity.json"
        self.store = ActivityStore(self.path)
        self.keyboard = Keyboard()

    def tracker(self, **kwargs) -> Tracker:
        kwargs.setdefault("flush_ms", 0)
        return Tracker(self.store, idle=self.keyboard, **kwargs)

    def walk(self, tracker, session, seconds, start_wall_ms, busy_until=None, step=SECOND):
        """
        Run a session forwards a second at a time. busy_until is how many
        seconds of it you spend touching the keyboard; after that you sit
        perfectly still and the idle reading climbs.
        """
        live = None
        still_since = busy_until if busy_until is not None else seconds
        for second in range(seconds + 1):
            now = start_wall_ms + second * step
            if second <= still_since:
                self.keyboard.idle_ms = 0
            else:
                self.keyboard.idle_ms = (second - still_since) * step
            effort = so_far(session, now - session.start.wall_ms if session else 0)
            live = tracker.sample(session, now, now, effort, task="algebra")
        return live


class TheShareIsAgainstTheClockAndNotTheEffort(TrackerCase):
    """
    The badge's denominator, which breaks silently without the pair.

    The effort clock advances by exactly the work credited, so a badge that
    derived "focus time so far" from the plan and the effort would be
    comparing the work against itself and reading one hundred per cent for
    every session for ever. The clock keeps the wall time those blocks took,
    and that is what has to arrive here.
    """

    def test_the_wall_time_in_blocks_is_the_denominator(self):
        # Ten minutes at the desk, five of them working. The clock says so,
        # and the badge must say five of ten rather than five of five.
        session = a_session(minutes=25)
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.idle_ms = 0
        tracker.sample(session, start, start, Effort(0, 0), task="algebra")
        live = tracker.sample(
            session, start + 10 * SECOND, start + 10 * SECOND,
            Effort(effective_ms=5 * MINUTE_MS, focus_wall_ms=10 * MINUTE_MS),
            task="algebra",
        )
        self.assertEqual(10 * MINUTE_MS, live.studied.focus_elapsed_ms)

    def test_and_the_effort_is_not(self):
        session = a_session(minutes=25)
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.idle_ms = 0
        tracker.sample(session, start, start, Effort(0, 0), task="algebra")
        live = tracker.sample(
            session, start + 10 * SECOND, start + 10 * SECOND,
            Effort(effective_ms=5 * MINUTE_MS, focus_wall_ms=10 * MINUTE_MS),
            task="algebra",
        )
        self.assertNotEqual(5 * MINUTE_MS, live.studied.focus_elapsed_ms)

    def test_the_read_only_view_uses_the_same_figure(self):
        # focusctl studied and the window must not disagree about what the
        # share is a share of.
        session = a_session(minutes=25)
        self.store.save([Record(
            start_wall_ms=session.start.wall_ms,
            worked_ms=5 * MINUTE_MS,
            watched_ms=10 * MINUTE_MS,
        )])
        live = read_only_live(
            self.store, session, session.start.wall_ms + 10 * MINUTE_MS,
            Effort(effective_ms=5 * MINUTE_MS, focus_wall_ms=10 * MINUTE_MS),
        )
        self.assertEqual(10 * MINUTE_MS, live.studied.focus_elapsed_ms)
        self.assertEqual(50, live.studied.percent)


class WalkingAWholeSession(TrackerCase):
    def test_working_all_the_way_through_credits_all_of_it(self):
        # Six minutes, walked for five, so the last reading is still inside
        # the block rather than one tick past the end of the plan.
        session = a_session(minutes=6)
        tracker = self.tracker()
        live = self.walk(tracker, session, 300, session.start.wall_ms, busy_until=300)
        self.assertEqual(live.studied.worked_ms, 300 * SECOND)
        self.assertEqual(live.studied.percent, 100)
        self.assertTrue(live.working)

    def test_leaving_partway_credits_up_to_the_threshold_after_your_last_input(self):
        session = a_session(minutes=6)
        tracker = self.tracker()
        live = self.walk(tracker, session, 300, session.start.wall_ms, busy_until=120)
        self.assertEqual(live.studied.worked_ms, 120 * SECOND + IDLE_THRESHOLD_MS)
        self.assertFalse(live.working)

    def test_time_away_is_watched_without_being_credited(self):
        session = a_session(minutes=6)
        tracker = self.tracker()
        live = self.walk(tracker, session, 300, session.start.wall_ms, busy_until=0)
        # Watched throughout, which is how the window can tell "you were not
        # here" apart from "nothing was looking".
        self.assertEqual(live.studied.watched_ms, 300 * SECOND)
        self.assertEqual(live.studied.unwatched_ms, 0)
        self.assertEqual(live.studied.worked_ms, IDLE_THRESHOLD_MS)

    def test_a_break_credits_nothing_however_hard_you_type(self):
        session = a_session(minutes=5, blocks=2)  # 5 focus, 5 break, 5 focus
        tracker = self.tracker()
        start = session.start.wall_ms
        # Sit out the first focus block, then type all the way through the break.
        self.keyboard.idle_ms = 600_000
        tracker.sample(session, start, start, so_far(session, start - session.start.wall_ms), task="algebra")
        before = None
        for second in range(300, 600):
            now = start + second * SECOND
            self.keyboard.idle_ms = 0
            before = tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.assertEqual(before.studied.worked_ms, 0)
        self.assertEqual(before.studied.focus_elapsed_ms, 5 * MINUTE_MS)
        # Still reports you as at the keyboard, just not credited for it.
        self.assertTrue(before.working)

    def test_the_second_focus_block_starts_crediting_again(self):
        session = a_session(minutes=5, blocks=2)
        tracker = self.tracker()
        start = session.start.wall_ms
        for second in range(600, 661):
            now = start + second * SECOND
            self.keyboard.idle_ms = 0
            live = tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.assertEqual(live.studied.worked_ms, 60 * SECOND)
        self.assertEqual(live.studied.focus_elapsed_ms, 5 * MINUTE_MS + 60 * SECOND)

    def test_nothing_is_credited_once_the_plan_has_finished(self):
        session = a_session(minutes=5)
        tracker = self.tracker()
        self.walk(tracker, session, 299, session.start.wall_ms, busy_until=299)
        for second in range(301, 360):
            now = session.start.wall_ms + second * SECOND
            self.keyboard.idle_ms = 0
            live = tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.assertIsNone(live.studied)
        self.assertEqual(self.store.load()[0].worked_ms, 299 * SECOND)

    def test_no_session_means_nothing_to_report(self):
        tracker = self.tracker()
        live = tracker.sample(None, 1_000, 1_000)
        self.assertIsNone(live.studied)
        self.assertTrue(live.tracking)


class WhenTheReadingIsNotAvailable(TrackerCase):
    def test_it_says_so_rather_than_recording_zeroes(self):
        session = a_session()
        tracker = self.tracker()
        self.keyboard.available = False
        live = tracker.sample(session, session.start.wall_ms, session.start.wall_ms, Effort())
        self.assertFalse(live.tracking)
        self.assertFalse(live.working)
        self.assertEqual(live.studied.worked_ms, 0)
        self.assertIn("no idle monitor", live.note)

    def test_the_span_across_an_outage_is_dropped_not_credited(self):
        """
        The reading goes away for a minute and comes back. Crediting from the
        sample either side of the hole would hand you that minute on the
        strength of one reading taken after it, which is exactly the kind of
        invented number this file exists to avoid.
        """
        session = a_session()
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.idle_ms = 0
        tracker.sample(session, start, start, so_far(session, start - session.start.wall_ms), task="algebra")
        self.keyboard.available = False
        for second in range(1, 60):
            now = start + second * SECOND
            tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.keyboard.available = True
        self.keyboard.idle_ms = 0
        live = tracker.sample(session, start + 60 * SECOND, start + 60 * SECOND,
                              so_far(session, 60 * SECOND), task="algebra")
        self.assertEqual(live.studied.worked_ms, 0)
        self.assertEqual(live.studied.watched_ms, 0)
        self.assertEqual(live.studied.unwatched_ms, 60 * SECOND)

    def test_a_brief_outage_is_not_bridged_either(self):
        """
        Four seconds, which is well inside the gap limit, so no other guard
        would turn this span down. The only reason it is not credited is that
        the tracker throws away the reading it took before the hole. Written
        after the longer test above turned out to be proving the gap limit
        instead of this.
        """
        session = a_session()
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.idle_ms = 0
        tracker.sample(session, start, start, so_far(session, start - session.start.wall_ms), task="algebra")
        self.keyboard.available = False
        for second in (1, 2, 3, 4):
            now = start + second * SECOND
            tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.keyboard.available = True
        self.keyboard.idle_ms = 0
        now = start + 5 * SECOND
        live = tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        self.assertEqual(live.studied.worked_ms, 0)
        self.assertEqual(live.studied.watched_ms, 0)
        self.assertEqual(live.studied.unwatched_ms, 5 * SECOND)

    def test_it_recovers_on_the_next_reading(self):
        session = a_session()
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.available = False
        tracker.sample(session, start, start, so_far(session, start - session.start.wall_ms), task="algebra")
        self.keyboard.available = True
        self.keyboard.idle_ms = 0
        tracker.sample(session, start + SECOND, start + SECOND, task="algebra")
        live = tracker.sample(session, start + 2 * SECOND, start + 2 * SECOND,
                              task="algebra")
        self.assertTrue(live.tracking)
        self.assertEqual(live.note, "")
        self.assertEqual(live.studied.worked_ms, SECOND)


class WritingItDown(TrackerCase):
    def test_the_total_reaches_the_disk(self):
        session = a_session(minutes=5)
        tracker = self.tracker()
        self.walk(tracker, session, 60, session.start.wall_ms, busy_until=60)
        records = self.store.load()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].start_wall_ms, session.start.wall_ms)
        self.assertEqual(records[0].task, "algebra")
        self.assertEqual(records[0].worked_ms, 60 * SECOND)

    def test_the_file_is_private(self):
        session = a_session()
        tracker = self.tracker()
        start = session.start.wall_ms
        self.keyboard.idle_ms = 0
        tracker.sample(session, start, start, so_far(session, start - session.start.wall_ms), task="algebra")
        tracker.sample(session, start + SECOND, start + SECOND, task="algebra")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_writes_are_throttled_rather_than_once_a_second(self):
        session = a_session(minutes=5)
        tracker = self.tracker(flush_ms=5_000)
        start = session.start.wall_ms
        for second in range(31):
            now = start + second * SECOND
            self.keyboard.idle_ms = 0
            tracker.sample(session, now, now, so_far(session, now - session.start.wall_ms), task="algebra")
        written = json.loads(self.path.read_text())["records"][0]["worked_ms"]
        # Thirty seconds at one write every five: the file is behind, by less
        # than the throttle.
        self.assertGreaterEqual(written, 25 * SECOND)
        self.assertLess(written, 30 * SECOND)

    def test_the_last_of_it_is_written_when_the_session_ends(self):
        """
        The session file is cleared the moment a plan finishes, so there is no
        later tick that still knows the session existed. If the tail were not
        flushed then, every session would lose its last few seconds.
        """
        session = a_session(minutes=5)
        tracker = self.tracker(flush_ms=600_000)
        self.walk(tracker, session, 299, session.start.wall_ms, busy_until=299)
        # Throttled for longer than the session lasted. The first credit
        # always reaches the disk, so there is a record, but it stopped a
        # second in: only the forced flush can bring it up to date.
        self.assertEqual(self.store.load()[0].worked_ms, SECOND)
        # The plan has run out, so this tick is the one that notices.
        end = session.start.wall_ms + 301 * SECOND
        tracker.sample(session, end, end, so_far(session, end - session.start.wall_ms))
        self.assertEqual(self.store.load()[0].worked_ms, 299 * SECOND)

    def test_a_new_tracker_picks_up_where_the_last_one_stopped(self):
        session = a_session(minutes=5)
        first = self.tracker()
        self.walk(first, session, 60, session.start.wall_ms, busy_until=60)
        second = self.tracker()
        start = session.start.wall_ms + 100 * SECOND
        self.keyboard.idle_ms = 0
        second.sample(session, start, start, task="algebra")
        live = second.sample(session, start + SECOND, start + SECOND, task="algebra")
        self.assertEqual(live.studied.worked_ms, 61 * SECOND)

    def test_an_unwritable_file_does_not_stop_the_tracking(self):
        session = a_session(minutes=5)
        tracker = Tracker(ActivityStore(pathlib.Path("/proc/nope/activity.json")),
                          idle=self.keyboard, flush_ms=0)
        live = self.walk(tracker, session, 60, session.start.wall_ms, busy_until=60)
        self.assertEqual(live.studied.worked_ms, 60 * SECOND)
        self.assertIn("Could not save", live.note)


class TotallingTheDay(TrackerCase):
    def test_sessions_from_today_are_added_up(self):
        morning = day_start_wall_ms(1_700_000_000_000) + 9 * 3_600_000
        self.store.save([
            Record(start_wall_ms=morning, worked_ms=20 * MINUTE_MS),
            Record(start_wall_ms=morning + 3_600_000, worked_ms=35 * MINUTE_MS),
        ])
        tracker = self.tracker()
        live = tracker.sample(None, morning + 7_200_000, morning + 7_200_000)
        self.assertEqual(live.worked_today_ms, 55 * MINUTE_MS)

    def test_yesterday_is_not_part_of_today(self):
        today = day_start_wall_ms(1_700_000_000_000)
        self.store.save([
            Record(start_wall_ms=today - 3_600_000, worked_ms=99 * MINUTE_MS),
            Record(start_wall_ms=today + 3_600_000, worked_ms=20 * MINUTE_MS),
        ])
        tracker = self.tracker()
        live = tracker.sample(None, today + 7_200_000, today + 7_200_000)
        self.assertEqual(live.worked_today_ms, 20 * MINUTE_MS)

    def test_midnight_is_local_and_is_the_start_of_the_day(self):
        import datetime

        start = day_start_wall_ms(1_700_000_000_000)
        moment = datetime.datetime.fromtimestamp(start / 1000)
        self.assertEqual((moment.hour, moment.minute, moment.second), (0, 0, 0))
        self.assertLessEqual(start, 1_700_000_000_000)

    def test_a_session_that_crosses_midnight_counts_towards_the_day_it_began(self):
        today = day_start_wall_ms(1_700_000_000_000)
        late = today - 1_800_000  # half eleven the night before
        self.store.save([Record(start_wall_ms=late, worked_ms=40 * MINUTE_MS)])
        tracker = self.tracker()
        live = tracker.sample(None, today + 600_000, today + 600_000)
        self.assertEqual(live.worked_today_ms, 0)


class ReadingWithoutWriting(TrackerCase):
    def test_it_reports_what_the_tracker_recorded(self):
        session = a_session(minutes=5)
        tracker = self.tracker()
        self.walk(tracker, session, 120, session.start.wall_ms, busy_until=60)
        now = session.start.wall_ms + 120 * SECOND
        live = read_only_live(self.store, session, now, so_far(session, now - session.start.wall_ms))
        self.assertEqual(live.studied.worked_ms, 60 * SECOND + IDLE_THRESHOLD_MS)
        self.assertEqual(live.studied.focus_elapsed_ms, 120 * SECOND)

    def test_it_writes_nothing(self):
        session = a_session(minutes=5)
        tracker = self.tracker()
        self.walk(tracker, session, 60, session.start.wall_ms, busy_until=60)
        before = self.path.read_bytes()
        now = session.start.wall_ms + 120 * SECOND
        for _ in range(5):
            read_only_live(self.store, session, now, so_far(session, now - session.start.wall_ms))
        self.assertEqual(self.path.read_bytes(), before)

    def test_it_never_claims_to_be_tracking_when_nothing_is(self):
        """
        The main window reads the file the timer keeps. With the timer closed
        there is no record for the running session, and saying so is how the
        window can tell you the time is not being counted.
        """
        session = a_session()
        now = session.start.wall_ms + 60 * SECOND
        live = read_only_live(self.store, session, now, so_far(session, now - session.start.wall_ms))
        self.assertFalse(live.tracking)
        self.assertEqual(live.studied.worked_ms, 0)
        self.assertEqual(live.studied.unwatched_ms, 60 * SECOND)

    def test_with_no_session_it_still_knows_about_today(self):
        today = day_start_wall_ms(1_700_000_000_000)
        self.store.save([Record(start_wall_ms=today + 60_000, worked_ms=5 * MINUTE_MS)])
        live = read_only_live(self.store, None, today + 120_000)
        self.assertIsNone(live.studied)
        self.assertEqual(live.worked_today_ms, 5 * MINUTE_MS)


class WhereItLives(unittest.TestCase):
    def test_it_follows_the_xdg_convention(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/tmp/state-here"}):
            self.assertEqual(state_dir(), pathlib.Path("/tmp/state-here/focus"))

    def test_it_falls_back_to_the_usual_place(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(state_dir(), pathlib.Path.home() / ".local/state/focus")

    def test_it_is_not_in_etc_focus(self):
        # /etc/focus is root owned on purpose, so that a session cannot be
        # ended without a password. Recording your own hours must never need
        # one, so this must not drift into living there.
        self.assertNotIn("/etc/", str(state_dir()))


class SavingTheDay(unittest.TestCase):
    """
    The one writer both editors use.

    These used to be covered only through focusctl, which was enough while
    the command line was the only thing that could edit a day. The floating
    timer edits one now, and it calls this directly, so what an edit keeps is
    tested here rather than only through a command that happens to call it.
    """

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "allowlist.json"

    def _write(self, raw: dict) -> None:
        self.path.write_text(json.dumps(raw))

    def _read(self) -> dict:
        return json.loads(self.path.read_text())

    def _hand_written(self) -> None:
        self._write({
            "freeze": ["discord", "vlc"],
            "mirror": {"claude-desktop": "https://claude.ai"},
            "written_by_hand": 42,
            "daily_minutes": 360,
            "tasks": [
                {"name": "DSA", "sites": {"domains": ["leetcode.com"], "urls": []}},
                {"name": "Study"},
            ],
        })

    def test_it_keeps_everything_it_was_not_asked_to_change(self):
        self._hand_written()
        save_day(Day(tasks=(Task(name="DSA"),), daily_minutes=300), self.path)
        after = self._read()
        self.assertEqual(["discord", "vlc"], after["freeze"])
        self.assertEqual({"claude-desktop": "https://claude.ai"}, after["mirror"])
        self.assertEqual(42, after["written_by_hand"])

    def test_it_writes_the_day_it_was_given(self):
        self._hand_written()
        save_day(
            Day(tasks=(Task(name="DSA", minutes=120), Task(name="Gym")), daily_minutes=480),
            self.path,
        )
        after = self._read()
        self.assertEqual(480, after["daily_minutes"])
        self.assertEqual(["DSA", "Gym"], [task["name"] for task in after["tasks"]])
        self.assertEqual(120, after["tasks"][0]["minutes"])
        self.assertNotIn("minutes", after["tasks"][1])

    def test_editing_a_day_that_was_read_keeps_its_sites(self):
        # The window edits hours and never touches domains. The hours it
        # changes come from Day.with_allocation on the day it read, so the
        # sites ride along on the Task objects. If they did not, the browser
        # half would stop unblocking anything, which is a failure you would
        # not see until you were already in a session.
        self._hand_written()
        edit = load_day(self.path).with_allocation("DSA", 90)
        self.assertTrue(edit.changed)
        save_day(edit.day, self.path)
        after = self._read()
        self.assertEqual(["leetcode.com"], after["tasks"][0]["sites"]["domains"])
        self.assertEqual(90, after["tasks"][0]["minutes"])

    def test_saving_a_day_built_from_nothing_does_drop_them(self):
        # The other side of the line above, written down so that it is a
        # decision rather than a surprise. save_day writes the day it is
        # given and nothing more, so an editor must edit the day it read and
        # never assemble one out of names and numbers it happens to hold.
        self._hand_written()
        save_day(Day(tasks=(Task(name="DSA", minutes=90),), daily_minutes=360), self.path)
        self.assertEqual([], self._read()["tasks"][0].get("sites", {}).get("domains", []))

    def test_the_file_is_written_for_the_user_alone(self):
        self._hand_written()
        save_day(Day(daily_minutes=300), self.path)
        self.assertEqual(0o600, self.path.stat().st_mode & 0o777)

    def test_it_writes_a_file_that_was_not_there(self):
        save_day(Day(tasks=(Task(name="DSA"),), daily_minutes=300), self.path)
        self.assertEqual(300, self._read()["daily_minutes"])

    def test_a_broken_file_is_not_a_reason_to_lose_the_day(self):
        # Not a reason to refuse either. The unknown keys are gone because
        # they could not be read, which is the most that can be kept.
        self.path.write_text("{ not json")
        save_day(Day(tasks=(Task(name="DSA"),), daily_minutes=300), self.path)
        self.assertEqual(["DSA"], [task["name"] for task in self._read()["tasks"]])

    def test_the_reader_sees_the_write_without_being_told(self):
        # The whole reason the window needs no plumbing: DayCache is keyed on
        # the file's modification time, so an edit from either editor turns up
        # in the other on its next tick. If this ever stops holding, the two
        # halves have to start talking to each other.
        self._hand_written()
        cache = DayCache(self.path)
        self.assertEqual(360, cache.get().daily_minutes)
        save_day(Day(tasks=(Task(name="DSA"),), daily_minutes=480), self.path)
        self.assertEqual(480, cache.get().daily_minutes)


if __name__ == "__main__":
    unittest.main()
