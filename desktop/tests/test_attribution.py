"""
Tests for crediting worked time to the task that was actually in front of you.

The arithmetic for how much you worked is tested in test_tracking.py. This is
only about where that time goes, and the case to get right is not the happy
one. It is every way of not knowing, because the honest answer then is "worked,
task unknown" and the tempting one is a guess that makes all three bars lie.
"""

import json
import pathlib
import tempfile
import unittest

from focus.core.plan import FocusSettings, Session, SessionStart
from focus.core.tasks import Day, Task
from focus.idle import IdleUnavailable
from focus.tracking import (
    ACTIVE_STALE_MS,
    ActiveStore,
    ActiveTab,
    ActivityStore,
    Tracker,
)

SECOND = 1_000
START = 1_700_000_000_000

PREP = "https://claude.ai/chat/prep-id"
GUIDE = "https://claude.ai/chat/guide-id"
ELSEWHERE = "https://youtube.com/watch?v=x"


def a_day() -> Day:
    return Day(
        tasks=(
            Task("prep", urls=(PREP,)),
            Task("guide", urls=(GUIDE,)),
            Task("reference", domains=("claude.ai", "stackoverflow.com")),
        ),
        daily_minutes=360,
    )


class Keyboard:
    def __init__(self):
        self.idle_ms = 0
        self.available = True

    def __call__(self) -> int:
        if not self.available:
            raise IdleUnavailable("no idle monitor in this test")
        return self.idle_ms


class AttributionCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.store = ActivityStore(self.root / "activity.json")
        self.keyboard = Keyboard()
        self.day = a_day()

    def tracker(self, **kwargs) -> Tracker:
        kwargs.setdefault("flush_ms", 0)
        return Tracker(self.store, idle=self.keyboard, **kwargs)

    def session(self, minutes=25) -> Session:
        return Session(
            settings=FocusSettings(focus_minutes=minutes, focus_blocks_per_set=1),
            start=SessionStart(wall_ms=START, boot_ms=START),
        )

    def walk(self, tracker, session, seconds, tabs, day=None, stale_by=0):
        """
        Walk a session with your hands on the keyboard the whole way.

        tabs is a function from the second to the URL in front of you then, or
        None for nothing published. stale_by ages every published reading by
        that many milliseconds, which is how a browser that stopped reporting
        is simulated without stopping the clock.
        """
        live = None
        for second in range(seconds + 1):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            url = tabs(second)
            active = ActiveTab(url=url, seen_wall_ms=now - stale_by) if url else None
            live = tracker.sample(
                session, now, now, task="study",
                day=self.day if day is None else day,
                active=active,
            )
        return live

    def by_task(self, live):
        record = self.store.load()[0]
        return record.task_times, record


class TimeGoesToTheTaskInFront(AttributionCase):
    def test_a_whole_session_on_one_task(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 60, lambda s: PREP)
        times, record = self.by_task(live)
        self.assertEqual(times, {"prep": 60 * SECOND})
        self.assertEqual(record.worked_ms, 60 * SECOND)
        self.assertEqual(record.unattributed_ms, 0)

    def test_switching_tabs_splits_the_time(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 60, lambda s: PREP if s <= 20 else GUIDE)
        times, record = self.by_task(live)
        self.assertEqual(sum(times.values()), record.worked_ms)
        self.assertEqual(times["prep"], 20 * SECOND)
        self.assertEqual(times["guide"], 40 * SECOND)

    def test_priority_decides_which_task_claims_a_page(self):
        """
        The third task claims all of claude.ai, so it also matches the first
        task's own conversation. The specific task keeps the credit.
        """
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: PREP)
        times, _ = self.by_task(live)
        self.assertEqual(set(times), {"prep"})

    def test_a_claude_page_that_is_nobodys_conversation_goes_to_the_domain_task(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: "https://claude.ai/chat/other")
        times, _ = self.by_task(live)
        self.assertEqual(set(times), {"reference"})

    def test_the_day_total_sees_it_too(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: PREP)
        self.assertEqual(live.task_times, {"prep": 30 * SECOND})


class EveryWayOfNotKnowing(AttributionCase):
    """
    Four ways, one answer. Worked, but claimed by no task.

    Each of these would be a plausible place to guess, and a guess here is
    worse than a gap: the gap shows up as unattributed time and reads as
    honest, while the guess shows up as progress you did not make.
    """

    def _worked_but_unclaimed(self, live, seconds):
        times, record = self.by_task(live)
        self.assertEqual(record.worked_ms, seconds * SECOND)
        self.assertEqual(times, {})
        self.assertEqual(record.unattributed_ms, seconds * SECOND)

    def test_nothing_published_at_all(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: None)
        self._worked_but_unclaimed(live, 30)

    def test_a_page_on_nobodys_list(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: ELSEWHERE)
        self._worked_but_unclaimed(live, 30)

    def test_a_reading_too_old_to_believe(self):
        tracker = self.tracker()
        live = self.walk(
            tracker, self.session(), 30, lambda s: PREP, stale_by=ACTIVE_STALE_MS + SECOND
        )
        self._worked_but_unclaimed(live, 30)

    def test_no_tasks_configured(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: PREP, day=Day())
        self._worked_but_unclaimed(live, 30)

    def test_a_reading_just_inside_the_window_is_still_believed(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: PREP, stale_by=ACTIVE_STALE_MS)
        times, _ = self.by_task(live)
        self.assertEqual(times, {"prep": 30 * SECOND})

    def test_a_reading_from_the_future_is_not_believed(self):
        tracker = self.tracker()
        live = self.walk(tracker, self.session(), 30, lambda s: PREP, stale_by=-SECOND)
        self._worked_but_unclaimed(live, 30)

    def test_going_stale_partway_stops_attribution_but_not_counting(self):
        tracker = self.tracker()
        session = self.session()
        live = None
        for second in range(61):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            age = 0 if second <= 30 else ACTIVE_STALE_MS + SECOND
            live = tracker.sample(
                session, now, now, task="study", day=self.day,
                active=ActiveTab(url=PREP, seen_wall_ms=now - age),
            )
        times, record = self.by_task(live)
        self.assertEqual(record.worked_ms, 60 * SECOND)
        self.assertEqual(times["prep"], 30 * SECOND)
        self.assertEqual(record.unattributed_ms, 30 * SECOND)


class TaskTimeIsPartOfWorkedTime(AttributionCase):
    """
    The invariant: per task figures can never add up to more than the total.

    Structural rather than checked, because the only way to add task time is
    the call that adds the total. These tests exist so that stays true if
    someone later reaches for a shortcut.
    """

    def test_across_a_session_of_switching(self):
        tracker = self.tracker()
        urls = [PREP, GUIDE, ELSEWHERE, "https://claude.ai/chat/x", None]
        live = self.walk(tracker, self.session(), 120, lambda s: urls[(s // 7) % len(urls)])
        _, record = self.by_task(live)
        self.assertLessEqual(record.attributed_ms, record.worked_ms)
        self.assertGreater(record.attributed_ms, 0)
        self.assertGreater(record.unattributed_ms, 0)

    def test_resting_earns_nothing_for_any_task(self):
        tracker = self.tracker()
        session = self.session()
        live = None
        for second in range(61):
            now = START + second * SECOND
            # Never touched: the idle reading only ever climbs.
            self.keyboard.idle_ms = (second + 1) * 60 * SECOND
            live = tracker.sample(
                session, now, now, task="study", day=self.day,
                active=ActiveTab(url=PREP, seen_wall_ms=now),
            )
        record = self.store.load()[0] if self.store.load() else None
        self.assertIsNotNone(record)
        self.assertEqual(record.worked_ms, 0)
        self.assertEqual(record.task_times, {})

    def test_a_renamed_session_keeps_its_task_figures(self):
        """
        The rebuild on a changed session label used to list Record's fields by
        hand, so a field added later was dropped. Renaming must move the label
        and nothing else.
        """
        tracker = self.tracker()
        session = self.session()
        for second in range(31):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            tracker.sample(session, now, now, task="first name", day=self.day,
                           active=ActiveTab(url=PREP, seen_wall_ms=now))
        before = self.store.load()[0]
        self.assertEqual(before.task_times, {"prep": 30 * SECOND})

        now = START + 31 * SECOND
        tracker.sample(session, now, now, task="second name", day=self.day,
                       active=ActiveTab(url=PREP, seen_wall_ms=now))
        after = self.store.load()[0]
        self.assertEqual(after.task, "second name")
        self.assertGreaterEqual(after.task_times.get("prep", 0), 30 * SECOND)


class NoEmptyEntries(unittest.TestCase):
    """
    A span worth no time does not create a task entry.

    This is hygiene rather than correctness, and it is worth being clear about
    which: a zero entry would not make any figure wrong, would not draw a bar,
    and decodes away on the next read, because bars come from the day's task
    list rather than from this mapping. What it would do is leave rows in the
    file claiming a task was touched when it was not, so task_times could no
    longer be read as "the tasks you were actually on today".

    The guard that keeps it out had no test behind it, which the negative
    controls found by putting the bug back and watching nothing go red.
    """

    def test_a_zero_span_leaves_no_trace(self):
        from focus.core.activity import Record

        record = Record(start_wall_ms=START).plus(0, SECOND, task="prep")
        self.assertEqual(record.by_task, ())
        self.assertEqual(record.worked_ms, 0)
        self.assertEqual(record.watched_ms, SECOND)

    def test_a_negative_span_leaves_no_trace_either(self):
        from focus.core.activity import Record

        record = Record(start_wall_ms=START).plus(-5000, SECOND, task="prep")
        self.assertEqual(record.by_task, ())
        self.assertEqual(record.worked_ms, 0)

    def test_task_times_lists_only_tasks_actually_worked(self):
        from focus.core.activity import Record

        record = (
            Record(start_wall_ms=START)
            .plus(SECOND, SECOND, task="prep")
            .plus(0, SECOND, task="guide")
        )
        self.assertEqual(set(record.task_times), {"prep"})


class ReadingThePublishedTab(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "active.json"
        self.store = ActiveStore(self.path)

    def _write(self, raw):
        self.path.write_text(raw if isinstance(raw, str) else json.dumps(raw))

    def test_a_good_reading(self):
        self._write({"url": PREP, "seen_wall_ms": START})
        self.assertEqual(self.store.load(), ActiveTab(url=PREP, seen_wall_ms=START))

    def test_a_missing_file_is_simply_unknown(self):
        self.assertIsNone(self.store.load())

    def test_everything_unreadable_is_the_same_answer(self):
        for raw in ("{not json", "[]", '"text"', "null",
                    json.dumps({"url": "", "seen_wall_ms": START}),
                    json.dumps({"url": PREP}),
                    json.dumps({"url": PREP, "seen_wall_ms": "soon"}),
                    json.dumps({"seen_wall_ms": START})):
            self._write(raw)
            self.assertIsNone(self.store.load(), raw)

    def test_the_url_is_trimmed(self):
        self._write({"url": f"  {PREP}  ", "seen_wall_ms": START})
        self.assertEqual(self.store.load().url, PREP)

    def test_freshness_is_a_window_not_a_moment(self):
        tab = ActiveTab(url=PREP, seen_wall_ms=START)
        self.assertTrue(tab.fresh(START))
        self.assertTrue(tab.fresh(START + ACTIVE_STALE_MS))
        self.assertFalse(tab.fresh(START + ACTIVE_STALE_MS + 1))
        self.assertFalse(tab.fresh(START - 1))


class ADayCarriedAcrossSittings(AttributionCase):
    def test_two_sessions_in_one_day_add_up_per_task(self):
        """
        The day is worked in sittings, so the per task figures have to sum
        across them. A bar that read only the current session would measure
        the sitting and call it the day.
        """
        tracker = self.tracker()
        first = self.session()
        for second in range(31):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            tracker.sample(first, now, now, task="one", day=self.day,
                           active=ActiveTab(url=PREP, seen_wall_ms=now))

        later = START + 3_600_000
        second_session = Session(
            settings=FocusSettings(focus_minutes=25, focus_blocks_per_set=1),
            start=SessionStart(wall_ms=later, boot_ms=later),
        )
        live = None
        for second in range(21):
            now = later + second * SECOND
            self.keyboard.idle_ms = 0
            live = tracker.sample(second_session, now, now, task="two", day=self.day,
                                  active=ActiveTab(url=GUIDE, seen_wall_ms=now))

        self.assertEqual(len(self.store.load()), 2)
        self.assertEqual(live.task_times, {"prep": 30 * SECOND, "guide": 20 * SECOND})


class WhatIsStored(AttributionCase):
    def test_a_record_with_no_attribution_stores_no_extra_key(self):
        tracker = self.tracker()
        self.walk(tracker, self.session(), 10, lambda s: None)
        raw = json.loads((self.root / "activity.json").read_text())
        self.assertNotIn("by_task", raw["records"][0])

    def test_a_record_with_attribution_stores_it(self):
        tracker = self.tracker()
        self.walk(tracker, self.session(), 10, lambda s: PREP)
        raw = json.loads((self.root / "activity.json").read_text())
        self.assertEqual(raw["records"][0]["by_task"], {"prep": 10 * SECOND})

    def test_a_stored_lie_is_refused_rather_than_scaled(self):
        """
        A row claiming more task time than time worked cannot be repaired,
        because there is no way to tell which number is wrong. It is dropped
        to unattributed, which reads as a gap rather than as a false total.
        """
        from focus.core.activity import Record

        bad = Record(start_wall_ms=START, worked_ms=1000).to_dict()
        bad["by_task"] = {"prep": 99_000}
        self.assertEqual(Record.from_dict(bad).by_task, ())
        self.assertEqual(Record.from_dict(bad).unattributed_ms, 1000)

    def test_an_old_file_without_the_key_still_reads(self):
        from focus.core.activity import Record

        old = {"start_wall_ms": START, "task": "a", "worked_ms": 5000, "watched_ms": 6000}
        record = Record.from_dict(old)
        self.assertEqual(record.worked_ms, 5000)
        self.assertEqual(record.by_task, ())


if __name__ == "__main__":
    unittest.main()


class TheReadOnlyViewSeesTheSameFigures(AttributionCase):
    """
    The seam the demo caught. The main window never calls Tracker.sample; it
    calls read_only_live, which was returning the day's total without its per
    task split. Every bar therefore read "not reported" while the file in
    front of it held the numbers, and no test noticed because the tests went
    through the tracker.

    Both answers now come from one function that returns the pair, so a caller
    cannot fetch half of it.
    """

    def _written_day(self):
        from focus.core.activity import Record

        now = START
        self.store.save([
            Record(start_wall_ms=now, task="a", worked_ms=90 * 60_000,
                   watched_ms=100 * 60_000,
                   by_task=(("guide", 30 * 60_000), ("prep", 60 * 60_000))),
        ])
        return now

    def test_read_only_live_reports_the_per_task_split(self):
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(self.store, self.session(), now + 60_000, now + 60_000)
        self.assertEqual(live.task_times, {"prep": 60 * 60_000, "guide": 30 * 60_000})

    def test_it_reports_them_with_no_session_running_too(self):
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(self.store, None, now + 60_000, now + 60_000)
        self.assertEqual(live.task_times, {"prep": 60 * 60_000, "guide": 30 * 60_000})

    def test_the_bars_fill_from_the_read_only_view(self):
        """
        The end to end check that was missing: file on disk, read only view,
        bars. This is what the main window actually does.
        """
        from focus.core.display import BAR_UNKNOWN, bars_for
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(self.store, self.session(), now + 60_000, now + 60_000)
        board = bars_for(self.day, live)
        self.assertNotIn(BAR_UNKNOWN, [r.state for r in board.tasks])
        self.assertEqual(board.tasks[0].detail, "1 h / 3 h")
        self.assertNotIn("Nothing is reporting", board.note)

    def test_read_only_live_resolves_the_chosen_task(self):
        """
        The main window marks the current task from this, so a view that did
        not resolve it would leave the blue bar permanently absent while the
        timer knew perfectly well which task was selected.
        """
        from focus.core.tasks import Chosen
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(
            self.store, self.session(), now + 60_000, now + 60_000,
            day=self.day, chosen=Chosen(name="guide", set_wall_ms=now),
        )
        self.assertEqual(live.chosen, "guide")

    def test_the_window_marks_the_current_task(self):
        from focus.core.display import BAR_CURRENT, bars_for
        from focus.core.tasks import Chosen
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(
            self.store, self.session(), now + 60_000, now + 60_000,
            day=self.day, chosen=Chosen(name="guide", set_wall_ms=now),
        )
        board = bars_for(self.day, live)
        marked = [r.label for r in board.tasks if r.state == BAR_CURRENT]
        self.assertEqual(marked, ["guide"])

    def test_a_stale_choice_is_not_marked_either(self):
        from focus.core.tasks import Chosen
        from focus.tracking import read_only_live

        now = self._written_day()
        live = read_only_live(
            self.store, self.session(), now + 60_000, now + 60_000,
            day=self.day,
            chosen=Chosen(name="guide", set_wall_ms=now - 48 * 3_600_000),
        )
        self.assertEqual(live.chosen, "")

    def test_the_tracker_and_the_read_only_view_agree(self):
        from focus.tracking import read_only_live

        tracker = self.tracker()
        session = self.session()
        live = self.walk(tracker, session, 30, lambda s: PREP)
        quiet = read_only_live(self.store, session, START + 31 * SECOND, START + 31 * SECOND)
        self.assertEqual(quiet.task_times, live.task_times)
        self.assertEqual(quiet.worked_today_ms, live.worked_today_ms)


class SayingWhichTaskYouAreOn(AttributionCase):
    """
    The manual selector, which is the primary mechanism rather than a
    fallback.

    Nothing on this desktop can see inside a native Wayland application: the
    window title, the active window and a screenshot were all tried and all
    refused. The Claude desktop app is one of those applications, so for
    anything that is not a browser tab the only honest source is you saying
    so, and a guess would be worse than a gap.
    """

    def setUp(self):
        super().setUp()
        from focus.tracking import ChoiceStore

        self.choices = ChoiceStore(self.root / "current.json")

    def _chosen(self, name, when=START):
        from focus.core.tasks import Chosen

        return Chosen(name=name, set_wall_ms=when)

    def _walk_with(self, chosen, tabs=lambda s: None, seconds=30):
        tracker = self.tracker()
        session = self.session()
        live = None
        for second in range(seconds + 1):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            url = tabs(second)
            live = tracker.sample(
                session, now, now, task="study", day=self.day,
                active=ActiveTab(url=url, seen_wall_ms=now) if url else None,
                chosen=chosen,
            )
        return live

    def test_a_chosen_task_earns_the_time(self):
        live = self._walk_with(self._chosen("prep"))
        times, record = self.by_task(live)
        self.assertEqual(times, {"prep": 30 * SECOND})
        self.assertEqual(record.unattributed_ms, 0)
        self.assertEqual(live.chosen, "prep")

    def test_it_works_with_no_browser_at_all(self):
        """
        The whole point. No tab published, ever, and the time still lands on
        the right task, which is what makes the Claude desktop app usable.
        """
        live = self._walk_with(self._chosen("guide"), tabs=lambda s: None)
        times, _ = self.by_task(live)
        self.assertEqual(times, {"guide": 30 * SECOND})

    def test_a_fresh_tab_beats_the_choice(self):
        """
        Direct evidence of the page in front of you wins. The browser only
        publishes while it has focus, so a fresh tab means you are looking at
        it rather than at whatever you selected earlier.
        """
        live = self._walk_with(self._chosen("prep"), tabs=lambda s: GUIDE)
        times, _ = self.by_task(live)
        self.assertEqual(times, {"guide": 30 * SECOND})

    def test_a_stale_tab_falls_back_to_the_choice(self):
        tracker = self.tracker()
        session = self.session()
        live = None
        for second in range(31):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            live = tracker.sample(
                session, now, now, task="study", day=self.day,
                active=ActiveTab(url=GUIDE, seen_wall_ms=now - ACTIVE_STALE_MS - SECOND),
                chosen=self._chosen("prep"),
            )
        times, _ = self.by_task(live)
        self.assertEqual(times, {"prep": 30 * SECOND})

    def test_a_fresh_tab_on_nobodys_task_credits_nothing(self):
        """
        Not even the choice. You are demonstrably looking at the browser, and
        the page is on no list, so what you selected earlier is not what you
        are doing now.
        """
        live = self._walk_with(self._chosen("prep"), tabs=lambda s: ELSEWHERE)
        times, record = self.by_task(live)
        self.assertEqual(times, {})
        self.assertEqual(record.worked_ms, 30 * SECOND)

    def test_yesterdays_choice_is_not_evidence_about_today(self):
        live = self._walk_with(self._chosen("prep", when=START - 48 * 3_600_000))
        times, record = self.by_task(live)
        self.assertEqual(times, {})
        self.assertEqual(record.worked_ms, 30 * SECOND)

    def test_a_choice_naming_a_task_no_longer_in_the_day_is_ignored(self):
        live = self._walk_with(self._chosen("deleted task"))
        times, _ = self.by_task(live)
        self.assertEqual(times, {})

    def test_switching_the_choice_splits_the_time(self):
        tracker = self.tracker()
        session = self.session()
        live = None
        for second in range(61):
            now = START + second * SECOND
            self.keyboard.idle_ms = 0
            live = tracker.sample(
                session, now, now, task="study", day=self.day,
                chosen=self._chosen("prep" if second <= 20 else "guide"),
            )
        times, record = self.by_task(live)
        self.assertEqual(times["prep"], 20 * SECOND)
        self.assertEqual(times["guide"], 40 * SECOND)
        self.assertEqual(sum(times.values()), record.worked_ms)


class RememberingTheChoice(unittest.TestCase):
    def setUp(self):
        from focus.tracking import ChoiceStore

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "current.json"
        self.store = ChoiceStore(self.path)

    def test_a_round_trip(self):
        from focus.core.tasks import Chosen

        self.store.save(Chosen(name="prep", set_wall_ms=START))
        self.assertEqual(self.store.load(), Chosen(name="prep", set_wall_ms=START))

    def test_nothing_chosen_yet(self):
        self.assertIsNone(self.store.load())

    def test_clearing_it(self):
        from focus.core.tasks import Chosen

        self.store.save(Chosen(name="prep", set_wall_ms=START))
        self.store.clear()
        self.assertIsNone(self.store.load())

    def test_clearing_what_is_not_there_is_not_an_error(self):
        self.store.clear()
        self.assertIsNone(self.store.load())

    def test_everything_unreadable_is_no_choice(self):
        # A missing or unparseable time is what makes a payload garbage.
        # The name is allowed to be absent, because absent means "no task,
        # deliberately", which is the case below.
        for raw in ("{not json", "[]", "null", '"prep"',
                    json.dumps({"name": ""}),
                    json.dumps({"name": "prep"}),
                    json.dumps({"name": "prep", "set_wall_ms": "now"}),
                    json.dumps({"name": "prep", "set_wall_ms": -1})):
            self.path.write_text(raw)
            self.assertIsNone(self.store.load(), raw)

    def test_a_named_time_with_no_task_is_a_deliberate_none(self):
        """
        The shape that separates "I chose nothing" from "I have not chosen".

        They used to be the same thing on disk, the file's absence, and they
        are opposite answers to whether a session may start. So the deliberate
        one is a file with a time in it and no name.
        """
        self.path.write_text(json.dumps({"set_wall_ms": START}))
        stored = self.store.load()
        self.assertIsNotNone(stored)
        self.assertTrue(stored.is_none)
        self.assertEqual(stored.set_wall_ms, START)

    def test_it_is_written_for_your_eyes_only(self):
        from focus.core.tasks import Chosen

        self.store.save(Chosen(name="prep", set_wall_ms=START))
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), "0o600")
