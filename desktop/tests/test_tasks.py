"""
Tests for the day's tasks and the hours they divide between them.

The ones that matter most are not the examples, they are the two invariants:
the parts always add up to the total, and nothing is written down twice. Those
are what make a day whose numbers disagree with each other impossible to
represent, rather than merely unlikely.
"""

import unittest

from focus.core.plan import MINUTE_MS
from focus.core.tasks import (
    CHOICE_NONE,
    CHOICE_NOTHING,
    CHOICE_TASK,
    DAILY_RANGE,
    DEFAULT_DAILY_MINUTES,
    MAX_TASKS,
    Chosen,
    adopt_choice,
    Day,
    Progress,
    Task,
    allocations_ms,
    behind,
    choice_state,
    clamp_daily_minutes,
    day_from_config,
    day_progress,
    may_start,
    progress_for,
    why_not_start,
    weights_for,
)

HOUR_MS = 60 * MINUTE_MS


def hours(count: float) -> int:
    return int(count * HOUR_MS)


class TheExampleThatStartedThis(unittest.TestCase):
    """Six hours over three tasks is three, two and one."""

    def test_three_tasks_over_six_hours(self):
        self.assertEqual(
            allocations_ms(3, 360),
            (hours(3), hours(2), hours(1)),
        )

    def test_the_same_through_a_day(self):
        day = Day(
            tasks=(
                Task("Fullstack interview prep"),
                Task("JavaScript fullstack beginners guide"),
                Task("Something third"),
            ),
            daily_minutes=360,
        )
        self.assertEqual(day.allocations(), (hours(3), hours(2), hours(1)))

    def test_one_task_gets_the_whole_day(self):
        self.assertEqual(allocations_ms(1, 360), (hours(6),))

    def test_two_tasks_split_two_to_one(self):
        self.assertEqual(allocations_ms(2, 360), (hours(4), hours(2)))

    def test_four_tasks_descend_evenly(self):
        self.assertEqual(
            allocations_ms(4, 360),
            (hours(2.4), hours(1.8), hours(1.2), hours(0.6)),
        )


class ThePartsAlwaysAddUp(unittest.TestCase):
    """
    The invariant, checked across every shape a day can take.

    An allocation that rounds each share on its own would pass the examples
    above and fail here, by a few milliseconds, in a way no bar would show and
    no person would notice until the totals were compared.
    """

    def test_every_count_and_every_total(self):
        """
        Every legal minute, not a sample of them.

        The whole domain is 5586 combinations and runs in well under a second,
        so there is no reason to check one in seven and hope. A sampled version
        of this test passed while a real rounding fault sat between the samples
        would be the exact failure this file is written to prevent.
        """
        low, high = DAILY_RANGE
        for count in range(1, MAX_TASKS + 1):
            for minutes in range(low, high + 1):
                shares = allocations_ms(count, minutes)
                self.assertEqual(len(shares), count)
                self.assertEqual(
                    sum(shares),
                    minutes * MINUTE_MS,
                    f"{count} tasks over {minutes} min did not add up",
                )

    def test_nobody_gets_nothing(self):
        low, high = DAILY_RANGE
        for count in range(1, MAX_TASKS + 1):
            for minutes in (low, 360, high):
                for share in allocations_ms(count, minutes):
                    self.assertGreater(share, 0)

    def test_higher_priority_never_gets_less(self):
        for count in range(1, MAX_TASKS + 1):
            shares = allocations_ms(count, 360)
            self.assertEqual(list(shares), sorted(shares, reverse=True))

    def test_no_tasks_is_no_shares(self):
        self.assertEqual(allocations_ms(0, 360), ())
        self.assertEqual(weights_for(0), ())

    def test_weights_descend_to_one(self):
        self.assertEqual(weights_for(3), (3, 2, 1))
        self.assertEqual(weights_for(1), (1,))


class NothingIsWrittenDownTwice(unittest.TestCase):
    """
    Allocations are derived, so they cannot drift from the total.

    These are the tests that would fail if someone later stored a per task
    figure as a field "to save recomputing it".
    """

    def test_changing_the_total_moves_every_part(self):
        tasks = (Task("a"), Task("b"), Task("c"))
        six = Day(tasks=tasks, daily_minutes=360).allocations()
        three = Day(tasks=tasks, daily_minutes=180).allocations()
        self.assertEqual(six, (hours(3), hours(2), hours(1)))
        self.assertEqual(three, (hours(1.5), hours(1), hours(0.5)))

    def test_reordering_moves_the_hours_with_the_order(self):
        first = Day(tasks=(Task("a"), Task("b")), daily_minutes=360)
        swapped = Day(tasks=(Task("b"), Task("a")), daily_minutes=360)
        self.assertEqual(first.allocation_for("a"), hours(4))
        self.assertEqual(swapped.allocation_for("a"), hours(2))

    def test_a_task_not_in_the_day_is_allocated_nothing(self):
        day = Day(tasks=(Task("a"),), daily_minutes=360)
        self.assertEqual(day.allocation_for("b"), 0)


class HowLongTheDayMayBe(unittest.TestCase):
    def test_clamped_to_the_range(self):
        low, high = DAILY_RANGE
        self.assertEqual(clamp_daily_minutes(low - 100), low)
        self.assertEqual(clamp_daily_minutes(high + 100), high)
        self.assertEqual(clamp_daily_minutes(360), 360)

    def test_junk_becomes_the_default(self):
        for value in (None, "", "lots", [], {}, object()):
            self.assertEqual(clamp_daily_minutes(value), DEFAULT_DAILY_MINUTES)

    def test_a_days_total_is_clamped_too(self):
        self.assertEqual(Day(daily_minutes=100000).total_ms, DAILY_RANGE[1] * MINUTE_MS)


class WhichTaskAUrlCountsTowards(unittest.TestCase):
    def setUp(self):
        self.day = Day(
            tasks=(
                Task("prep", urls=("https://claude.ai/chat/prep-id",)),
                Task("guide", urls=("https://claude.ai/chat/guide-id",)),
                Task("reference", domains=("stackoverflow.com", "claude.ai")),
            ),
            daily_minutes=360,
        )

    def test_a_tasks_own_page(self):
        found = self.day.task_for("https://claude.ai/chat/prep-id")
        self.assertIsNotNone(found)
        self.assertEqual(found.name, "prep")

    def test_the_other_tasks_page(self):
        found = self.day.task_for("https://claude.ai/chat/guide-id")
        self.assertEqual(found.name, "guide")

    def test_priority_decides_an_overlap(self):
        """
        The third task claims all of claude.ai, so every Claude page matches
        it as well. The first task that claims a URL wins, and the list is in
        priority order, so the specific conversation keeps its own credit.
        """
        found = self.day.task_for("https://claude.ai/chat/prep-id")
        self.assertEqual(found.name, "prep")

    def test_a_claude_page_that_is_nobodys_task_falls_to_the_domain_task(self):
        found = self.day.task_for("https://claude.ai/chat/something-else")
        self.assertEqual(found.name, "reference")

    def test_something_off_the_list_counts_towards_nothing(self):
        self.assertIsNone(self.day.task_for("https://youtube.com/watch?v=x"))

    def test_an_empty_day_matches_nothing(self):
        self.assertIsNone(Day().task_for("https://claude.ai/chat/prep-id"))


class PagesThatAreNotStudying(unittest.TestCase):
    """
    The browser's own pages are allowed to exist but earn no credit.

    This is the one place where matching is deliberately stricter than the
    blocker. about:blank has to stay open, or the browser breaks; it must
    never be three hours of interview prep.
    """

    def setUp(self):
        self.task = Task("prep", domains=("claude.ai",))

    def test_a_real_page_matches(self):
        self.assertTrue(self.task.matches("https://claude.ai/chat/x"))

    def test_the_browsers_own_pages_do_not(self):
        for url in (
            "about:blank",
            "chrome://newtab",
            "chrome-extension://abc/blocked.html",
            "file:///home/someone/notes.html",
            "devtools://devtools/bundled/x.html",
        ):
            self.assertFalse(self.task.matches(url), url)

    def test_nor_does_nonsense(self):
        for url in ("", "   ", "not a url", "https://", "://x"):
            self.assertFalse(self.task.matches(url), repr(url))

    def test_a_subdomain_of_a_task_counts(self):
        self.assertTrue(self.task.matches("https://www.claude.ai/chat/x"))

    def test_a_lookalike_domain_does_not(self):
        self.assertFalse(self.task.matches("https://claude.ai.attacker.net/x"))


class EverythingTheBrowserMayOpen(unittest.TestCase):
    def setUp(self):
        self.day = Day(
            tasks=(
                Task("prep", domains=("leetcode.com",), urls=("https://claude.ai/chat/a",)),
                Task("guide", domains=("developer.mozilla.org",), urls=("https://claude.ai/chat/b",)),
            ),
            daily_minutes=360,
        )

    def test_the_union_of_every_task(self):
        combined = self.day.allowlist()
        self.assertEqual(combined.domains, ("leetcode.com", "developer.mozilla.org"))
        self.assertEqual(
            combined.urls,
            ("https://claude.ai/chat/a", "https://claude.ai/chat/b"),
        )

    def test_every_task_stays_reachable_all_day(self):
        """
        Not just the task you are meant to be on. Allowing only the current
        one would put the app in charge of when you switch.
        """
        combined = self.day.allowlist()
        from focus.core.allowlist import is_allowed

        self.assertTrue(is_allowed(combined, "https://claude.ai/chat/a"))
        self.assertTrue(is_allowed(combined, "https://claude.ai/chat/b"))
        self.assertFalse(is_allowed(combined, "https://youtube.com/watch?v=x"))

    def test_duplicates_are_not_repeated(self):
        day = Day(tasks=(Task("a", domains=("x.com",)), Task("b", domains=("x.com",))))
        self.assertEqual(day.allowlist().domains, ("x.com",))

    def test_the_freeze_list_is_carried_through(self):
        combined = self.day.allowlist(freeze=("discord", "slack"))
        self.assertEqual(combined.freeze, ("discord", "slack"))

    def test_the_label_names_every_task_by_default(self):
        self.assertEqual(self.day.allowlist().task, "prep, guide")


class ADayThatCanBeStored(unittest.TestCase):
    def test_unnamed_tasks_are_dropped(self):
        day = Day(tasks=(Task("a"), Task("  "), Task(""))).sanitized()
        self.assertEqual([t.name for t in day.tasks], ["a"])

    def test_duplicate_names_are_dropped(self):
        day = Day(tasks=(Task("a"), Task("a"), Task("b"))).sanitized()
        self.assertEqual([t.name for t in day.tasks], ["a", "b"])

    def test_names_are_trimmed(self):
        day = Day(tasks=(Task("  a  "),)).sanitized()
        self.assertEqual(day.tasks[0].name, "a")

    def test_the_list_is_capped(self):
        day = Day(tasks=tuple(Task(f"t{i}") for i in range(20))).sanitized()
        self.assertEqual(len(day.tasks), MAX_TASKS)

    def test_a_round_trip_keeps_everything(self):
        day = Day(
            tasks=(Task("a", domains=("x.com",), urls=("https://y.com/z",)),),
            daily_minutes=420,
        )
        again = Day.from_dict(day.to_dict())
        self.assertEqual(again, day.sanitized())

    def test_reading_junk_never_raises(self):
        for raw in (None, 0, "", [], "nonsense", {"tasks": "no"}, {"tasks": [1, 2]}):
            day = Day.from_dict(raw)
            self.assertEqual(day.tasks, ())

    def test_a_task_missing_its_sites_still_reads(self):
        day = Day.from_dict({"daily_minutes": 360, "tasks": [{"name": "a"}]})
        self.assertEqual([t.name for t in day.tasks], ["a"])
        self.assertEqual(day.tasks[0].domains, ())


class OneBar(unittest.TestCase):
    def test_part_way_through(self):
        bar = Progress("a", allocated_ms=hours(3), worked_ms=hours(1.5))
        self.assertEqual(bar.percent, 50)
        self.assertEqual(bar.remaining_ms, hours(1.5))
        self.assertFalse(bar.done)
        self.assertEqual(bar.overrun_ms, 0)

    def test_the_bar_stops_at_full_but_the_figure_does_not(self):
        bar = Progress("a", allocated_ms=hours(1), worked_ms=hours(1.5))
        self.assertEqual(bar.fraction, 1.0)
        self.assertEqual(bar.percent, 100)
        self.assertTrue(bar.done)
        self.assertEqual(bar.overrun_ms, hours(0.5))
        self.assertEqual(bar.remaining_ms, 0)

    def test_exactly_done(self):
        bar = Progress("a", allocated_ms=hours(1), worked_ms=hours(1))
        self.assertTrue(bar.done)
        self.assertEqual(bar.overrun_ms, 0)

    def test_nothing_allocated_and_nothing_done(self):
        bar = Progress("a", allocated_ms=0, worked_ms=0)
        self.assertEqual(bar.fraction, 0.0)
        self.assertFalse(bar.done)

    def test_nothing_allocated_but_something_done(self):
        bar = Progress("a", allocated_ms=0, worked_ms=hours(1))
        self.assertEqual(bar.fraction, 1.0)

    def test_describe_says_what_is_left(self):
        bar = Progress("prep", allocated_ms=hours(3), worked_ms=hours(1))
        text = bar.describe()
        self.assertIn("prep", text)
        self.assertIn("left", text)

    def test_describe_says_done_and_by_how_much_over(self):
        bar = Progress("prep", allocated_ms=hours(1), worked_ms=hours(2))
        text = bar.describe()
        self.assertIn("done", text)
        self.assertIn("over", text)


class AllTheBars(unittest.TestCase):
    def setUp(self):
        self.day = Day(tasks=(Task("a"), Task("b"), Task("c")), daily_minutes=360)

    def test_one_per_task_in_priority_order(self):
        bars = progress_for(self.day, {"a": hours(1), "b": hours(2), "c": 0})
        self.assertEqual([b.name for b in bars], ["a", "b", "c"])
        self.assertEqual([b.allocated_ms for b in bars], [hours(3), hours(2), hours(1)])
        self.assertEqual([b.worked_ms for b in bars], [hours(1), hours(2), 0])

    def test_an_unworked_task_reads_as_zero_not_missing(self):
        bars = progress_for(self.day, {})
        self.assertEqual([b.worked_ms for b in bars], [0, 0, 0])

    def test_negative_time_is_refused(self):
        bars = progress_for(self.day, {"a": -5000})
        self.assertEqual(bars[0].worked_ms, 0)

    def test_the_day_bar_adds_the_tasks_up(self):
        bar = day_progress(self.day, {"a": hours(1), "b": hours(2), "c": hours(0.5)})
        self.assertEqual(bar.worked_ms, hours(3.5))
        self.assertEqual(bar.allocated_ms, hours(6))

    def test_the_day_bar_ignores_time_on_anything_else(self):
        bar = day_progress(self.day, {"a": hours(1), "unrelated": hours(5)})
        self.assertEqual(bar.worked_ms, hours(1))


class WhichTaskToBeOnNow(unittest.TestCase):
    def test_the_one_furthest_behind_its_own_share(self):
        """
        By fraction, not by minutes left. The first task has more time left in
        absolute terms, and is still the better served of the two.
        """
        bars = (
            Progress("a", allocated_ms=hours(3), worked_ms=hours(2)),   # 67%
            Progress("b", allocated_ms=hours(1), worked_ms=hours(0.1)), # 10%
        )
        self.assertGreater(bars[0].remaining_ms, bars[1].remaining_ms)
        self.assertEqual(behind(bars).name, "b")

    def test_finished_tasks_are_not_suggested(self):
        bars = (
            Progress("a", allocated_ms=hours(1), worked_ms=hours(1)),
            Progress("b", allocated_ms=hours(2), worked_ms=hours(1)),
        )
        self.assertEqual(behind(bars).name, "b")

    def test_nothing_left_to_suggest(self):
        bars = (
            Progress("a", allocated_ms=hours(1), worked_ms=hours(1)),
            Progress("b", allocated_ms=hours(2), worked_ms=hours(2)),
        )
        self.assertIsNone(behind(bars))

    def test_a_fresh_day_suggests_the_top_priority(self):
        day = Day(tasks=(Task("a"), Task("b"), Task("c")), daily_minutes=360)
        self.assertEqual(behind(progress_for(day, {})).name, "a")

    def test_no_tasks_at_all(self):
        self.assertIsNone(behind(()))


class ReadingTheUsersOwnFile(unittest.TestCase):
    """
    The config file is hand written and already exists, so both shapes read.

    The one that matters is the old one. Rakshit's file has a single task in
    it right now, and a release that quietly stopped understanding it would
    unblock nothing while looking like it was working.
    """

    LEGACY = {
        "task": "DSA: segment trees and range queries",
        "sites": {"domains": ["leetcode.com", "claude.ai"], "urls": []},
        "freeze": ["discord", "slack"],
    }

    def test_the_old_single_task_shape_still_reads(self):
        day = day_from_config(self.LEGACY)
        self.assertEqual([t.name for t in day.tasks], ["DSA: segment trees and range queries"])
        self.assertEqual(day.tasks[0].domains, ("leetcode.com", "claude.ai"))

    def test_one_task_is_given_the_whole_day(self):
        day = day_from_config(self.LEGACY)
        self.assertEqual(day.allocations(), (day.total_ms,))

    def test_the_old_shape_defaults_the_hours(self):
        self.assertEqual(day_from_config(self.LEGACY).daily_minutes, DEFAULT_DAILY_MINUTES)

    def test_a_stated_total_is_honoured_in_either_shape(self):
        legacy = dict(self.LEGACY, daily_minutes=420)
        self.assertEqual(day_from_config(legacy).daily_minutes, 420)

    def test_sites_without_a_name_are_still_a_task(self):
        day = day_from_config({"sites": {"domains": ["leetcode.com"]}})
        self.assertEqual([t.name for t in day.tasks], ["Focus"])

    def test_the_new_shape_reads_as_a_list(self):
        day = day_from_config(
            {
                "daily_minutes": 360,
                "tasks": [
                    {"name": "prep", "sites": {"urls": ["https://claude.ai/chat/a"]}},
                    {"name": "guide", "sites": {"urls": ["https://claude.ai/chat/b"]}},
                    {"name": "third", "sites": {"domains": ["leetcode.com"]}},
                ],
            }
        )
        self.assertEqual([t.name for t in day.tasks], ["prep", "guide", "third"])
        self.assertEqual(day.allocations(), (hours(3), hours(2), hours(1)))

    def test_a_tasks_list_wins_over_a_stray_old_field(self):
        day = day_from_config(
            {"task": "ignored", "tasks": [{"name": "real"}], "daily_minutes": 360}
        )
        self.assertEqual([t.name for t in day.tasks], ["real"])

    def test_an_empty_file_is_an_empty_day(self):
        for raw in ({}, {"freeze": ["discord"]}, {"sites": {}}):
            self.assertEqual(day_from_config(raw).tasks, ())

    def test_junk_never_raises(self):
        for raw in (None, 0, "", [], "nonsense", {"tasks": 5}):
            self.assertEqual(day_from_config(raw).tasks, ())

    def test_the_freeze_list_is_not_a_task(self):
        """
        Apps to freeze are not sites to study, and must never become a task
        with hours of its own.
        """
        day = day_from_config({"freeze": ["discord", "slack", "vlc"]})
        self.assertEqual(day.tasks, ())


if __name__ == "__main__":
    unittest.main()


class TheFixtureBothLanguagesAreTestedOn(unittest.TestCase):
    """
    The contract between this file and the phone's Tasks.kt.

    The same arithmetic exists twice, in two languages, and two
    implementations of one calculation drift. Neither side checks the other
    directly, because they cannot run in the same process; they both check
    this fixture instead. A change here turns this test red until the fixture
    is regenerated, and regenerating it turns the Kotlin test red until that
    side is changed to match. Drift therefore cannot be silent, which is the
    only property worth having.
    """

    @staticmethod
    def _fixture():
        import json
        import pathlib

        path = (pathlib.Path(__file__).resolve().parent.parent.parent
                / "android" / "app" / "src" / "test" / "resources"
                / "allocations.json")
        return path, json.loads(path.read_text())

    def test_it_exists_and_is_not_empty(self):
        _, data = self._fixture()
        self.assertGreater(len(data["cases"]), 300)

    def test_every_case_matches_what_this_file_computes(self):
        path, data = self._fixture()
        for case in data["cases"]:
            self.assertEqual(
                list(allocations_ms(case["count"], case["minutes"])),
                case["shares"],
                f"{case['count']} tasks over {case['minutes']} min disagrees with "
                f"{path.name}. Regenerate it with tools/write_allocations.py "
                f"and update the Kotlin side to match.",
            )

    def test_it_covers_every_task_count(self):
        _, data = self._fixture()
        self.assertEqual(
            sorted({case["count"] for case in data["cases"]}),
            list(range(1, MAX_TASKS + 1)),
        )

    def test_it_covers_the_cases_where_the_remainder_matters(self):
        """
        A fixture sampled only at round hours would divide evenly every time
        and prove nothing about largest remainder, which is the part most
        likely to be transcribed wrongly into another language.
        """
        _, data = self._fixture()
        awkward = [
            case for case in data["cases"]
            if (case["minutes"] * MINUTE_MS) % (case["count"] * (case["count"] + 1) // 2)
        ]
        self.assertGreater(len(awkward), 20, "the sample misses the hard cases")

    def test_the_minute_it_states_is_the_one_in_use(self):
        _, data = self._fixture()
        self.assertEqual(data["minute_ms"], MINUTE_MS)


class ChoosingWhatTheDayIsFor(unittest.TestCase):
    """
    The three states a stored choice can be in, and the gate they feed.

    Three rather than two is the whole point. "I have not said" and "I said
    none" are opposite answers to whether a session may start, and they used
    to be the same thing on disk: the file's absence. A session that starts
    with no task counts hours against nothing, so the bars meant to tell you
    whether the day went where you intended stay empty and the app quietly
    becomes a clock.
    """

    DAY_START = 1_700_000_000_000
    LATER = DAY_START + 3_600_000

    def _day(self, *names):
        return Day(tasks=tuple(Task(name=name) for name in names))

    def test_no_choice_at_all_is_nothing(self):
        self.assertEqual(
            choice_state(self._day("DSA"), None, self.DAY_START), CHOICE_NOTHING
        )

    def test_a_named_task_in_the_day_is_a_task(self):
        chosen = Chosen(name="DSA", set_wall_ms=self.LATER)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_TASK
        )

    def test_an_empty_name_is_a_deliberate_none(self):
        chosen = Chosen.none_at(self.LATER)
        self.assertTrue(chosen.is_none)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_NONE
        )

    def test_a_task_that_has_left_the_config_is_nothing(self):
        # The safe failure is being asked to choose again. The unsafe one is
        # crediting hours to a task the day no longer contains.
        chosen = Chosen(name="gone", set_wall_ms=self.LATER)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_NOTHING
        )

    def test_yesterdays_choice_has_expired(self):
        chosen = Chosen(name="DSA", set_wall_ms=self.DAY_START - 1)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_NOTHING
        )

    def test_yesterdays_none_has_expired_too(self):
        # A standing choice should survive a break and a walk to the kitchen,
        # but not a night's sleep: the point of requiring one is that you
        # decide what today is for.
        chosen = Chosen.none_at(self.DAY_START - 1)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_NOTHING
        )

    def test_a_choice_made_exactly_at_midnight_still_counts(self):
        chosen = Chosen(name="DSA", set_wall_ms=self.DAY_START)
        self.assertEqual(
            choice_state(self._day("DSA"), chosen, self.DAY_START), CHOICE_TASK
        )


class WhetherASessionMayStart(unittest.TestCase):
    DAY_START = 1_700_000_000_000

    def _day(self, *names):
        return Day(tasks=tuple(Task(name=name) for name in names))

    def test_nothing_chosen_refuses(self):
        day = self._day("DSA")
        self.assertFalse(may_start(day, CHOICE_NOTHING))
        self.assertIn("Pick a task", why_not_start(day, CHOICE_NOTHING))

    def test_a_task_allows_it(self):
        day = self._day("DSA")
        self.assertTrue(may_start(day, CHOICE_TASK))
        self.assertEqual(why_not_start(day, CHOICE_TASK), "")

    def test_a_deliberate_none_allows_it(self):
        day = self._day("DSA")
        self.assertTrue(may_start(day, CHOICE_NONE))
        self.assertEqual(why_not_start(day, CHOICE_NONE), "")

    def test_a_day_with_no_tasks_may_always_start(self):
        # Nothing to choose, so refusing would leave the app unusable for
        # anyone who has not written a config yet.
        self.assertTrue(may_start(Day(), CHOICE_NOTHING))
        self.assertEqual(why_not_start(Day(), CHOICE_NOTHING), "")

    def test_the_reason_names_both_ways_out(self):
        # Telling someone a session is refused without saying that None is
        # an option would make None undiscoverable.
        reason = why_not_start(self._day("DSA"), CHOICE_NOTHING)
        self.assertIn("task", reason)
        self.assertIn("None", reason)


class ASessionArrivingWithATaskOnIt(unittest.TestCase):
    """
    adopt_choice: what the laptop does with the task the phone insisted on.

    The phone refuses to start without one and sends the name with the
    session. Without this the name arrived and was ignored, so a session
    started on the phone was tracked against nothing at all and both devices
    drew bars with no current task. The point of requiring a choice is that
    the hours land somewhere.
    """

    START = 5_000_000

    def _day(self, *names):
        return Day(tasks=tuple(Task(n) for n in names))

    def test_a_named_task_becomes_the_choice(self):
        choice = adopt_choice(self._day("DSA", "SQL"), None, "SQL", self.START)
        self.assertEqual(choice, Chosen("SQL", self.START))

    def test_an_unnamed_session_says_nothing_so_nothing_changes(self):
        # Most sessions have no task on them. Treating that as a choice of
        # none would silently overwrite a real one.
        self.assertIsNone(adopt_choice(self._day("DSA"), None, "", self.START))

    def test_a_task_the_day_does_not_contain_is_refused(self):
        # Inventing it would credit hours to something not in the list, and
        # every figure derived from the list would then be wrong.
        self.assertIsNone(adopt_choice(self._day("DSA"), None, "Golf", self.START))

    def test_your_own_later_choice_outranks_the_session(self):
        # Start on the phone, then switch task on the laptop. The later act
        # wins, because the alternative is the app arguing with you.
        mine = Chosen("DSA", self.START + 60_000)
        self.assertIsNone(adopt_choice(self._day("DSA", "SQL"), mine, "SQL", self.START))

    def test_an_earlier_choice_is_replaced(self):
        stale = Chosen("DSA", self.START - 60_000)
        choice = adopt_choice(self._day("DSA", "SQL"), stale, "SQL", self.START)
        self.assertEqual(choice, Chosen("SQL", self.START))

    def test_the_same_task_again_is_not_a_change(self):
        # This runs four times a second. Returning a choice every time would
        # rewrite the file four times a second for the length of the session.
        already = Chosen("SQL", self.START - 1)
        self.assertIsNone(adopt_choice(self._day("SQL"), already, "SQL", self.START))

    def test_a_deliberate_none_made_after_the_session_is_left_alone(self):
        # Choosing None is a choice, and a later one than the session.
        none = Chosen.none_at(self.START + 1)
        self.assertIsNone(adopt_choice(self._day("SQL"), none, "SQL", self.START))

    def test_the_name_is_taken_from_the_day_rather_than_the_wire(self):
        # So surrounding space in a pushed name cannot create a choice that
        # matches no task when it is read back.
        choice = adopt_choice(self._day("SQL"), None, "  SQL  ", self.START)
        self.assertEqual(choice, Chosen("SQL", self.START))

    def test_it_does_not_expire_at_the_day_boundary(self):
        # Unlike choice_state. The session is now, and a session is evidence
        # about now whatever hour it began in.
        choice = adopt_choice(self._day("SQL"), None, "SQL", 1)
        self.assertEqual(choice, Chosen("SQL", 1))
