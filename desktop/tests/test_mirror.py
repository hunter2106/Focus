"""
Tests for following an application rather than a browser tab.

Two halves. What a name in your config means, which is a lookup with one
real decision in it, and which url the laptop settles on when the browser
and the focused application disagree, which is the one that decides what
appears on your phone.
"""

import unittest

from focus.core.mirror import (
    MAX_MAPPINGS,
    read_mirror_map,
    same_site,
    url_for_app,
    url_for_focus,
)
from focus.core.tasks import Day, Task
from focus.core.tabs import (
    FOCUS_STALE_MS,
    TABS_STALE_MS,
    FocusedApp,
    parse_focus,
    parse_tabs,
    url_to_mirror,
)
from focus.watching import FocusWatcher

NOW = 1_700_000_000_000
CLAUDE = {"mirror": {"claude-desktop": "https://claude.ai"}}


class ReadingTheMap(unittest.TestCase):
    def test_a_mapping_is_read(self):
        self.assertEqual({"claude-desktop": "https://claude.ai"}, read_mirror_map(CLAUDE))

    def test_no_map_means_nothing_to_mirror(self):
        for raw in ({}, {"mirror": None}, {"mirror": []}, None, 7, "mirror"):
            with self.subTest(raw=raw):
                self.assertEqual({}, read_mirror_map(raw))

    def test_only_pages_may_be_mapped(self):
        # This url is opened on the phone without being asked about, so it
        # goes through the same gate every other url does.
        raw = {"mirror": {
            "a": "file:///home/me/notes.txt",
            "b": "chrome://settings",
            "c": "",
            "d": "https://fine.test",
        }}
        self.assertEqual({"d": "https://fine.test"}, read_mirror_map(raw))

    def test_a_broken_entry_costs_that_entry(self):
        raw = {"mirror": {"good": "https://a.test", "bad": None, "": "https://b.test"}}
        self.assertEqual({"good": "https://a.test"}, read_mirror_map(raw))

    def test_the_map_is_bounded(self):
        raw = {"mirror": {f"app{i}": f"https://x.test/{i}" for i in range(500)}}
        self.assertEqual(MAX_MAPPINGS, len(read_mirror_map(raw)))


class LookingAnAppUp(unittest.TestCase):
    def test_case_does_not_matter(self):
        # The accessibility bus is not consistent about it between
        # applications, and nobody should discover that by their mapping
        # silently not working.
        found = read_mirror_map({"mirror": {"Claude-Desktop": "https://claude.ai"}})
        self.assertEqual("https://claude.ai", url_for_app("claude-desktop", found))
        self.assertEqual("https://claude.ai", url_for_app("CLAUDE-DESKTOP", found))

    def test_an_unmapped_app_points_nowhere(self):
        self.assertEqual("", url_for_app("gedit", read_mirror_map(CLAUDE)))
        self.assertEqual("", url_for_app("", read_mirror_map(CLAUDE)))

    def test_it_is_the_whole_name_rather_than_part_of_one(self):
        # A substring match reads as helpful and is how "Code" claims both
        # your editor and everything else with those letters in it. The
        # cost of a wrong match is the phone opening a page unasked.
        found = read_mirror_map({"mirror": {"code": "https://code.test"}})
        self.assertEqual("", url_for_app("codeforces-desktop", found))
        self.assertEqual("https://code.test", url_for_app("Code", found))


class TheTasksOwnPage(unittest.TestCase):
    """
    A task may name the page it is worked on, and when you switch to the
    application that page lives in, that is where the phone should land.

    The desktop app does not say which conversation is on screen, through
    any route that exists, so this is the user saying it once rather than
    the machine guessing every time.
    """

    MAP = {"claude-desktop": "https://claude.ai"}
    CHAT = "https://claude.ai/chat/0fe8622-7110"

    def test_the_tasks_page_wins_over_the_apps_home(self):
        self.assertEqual(
            self.CHAT, url_for_focus("claude-desktop", self.MAP, self.CHAT)
        )

    def test_without_one_the_apps_home_stands(self):
        self.assertEqual(
            "https://claude.ai", url_for_focus("claude-desktop", self.MAP, "")
        )

    def test_a_task_page_on_another_site_does_not_follow_you_around(self):
        # Having a Claude chat on today's task must not send you to Claude
        # every time you switch to your editor. A task's page replaces the
        # app's page; it does not become the answer for every app.
        editors = {"obsidian": "https://obsidian.md"}
        self.assertEqual("https://obsidian.md", url_for_focus("obsidian", editors, self.CHAT))

    def test_an_unmapped_app_stays_unmapped(self):
        self.assertEqual("", url_for_focus("gedit", self.MAP, self.CHAT))

    def test_a_task_page_that_is_not_a_page_is_ignored(self):
        for bad in ("file:///etc/passwd", "chrome://x", "claude.ai/chat/x", ""):
            with self.subTest(bad=bad):
                self.assertEqual(
                    "https://claude.ai", url_for_focus("claude-desktop", self.MAP, bad)
                )


class WhatATaskMayPointAt(unittest.TestCase):
    """
    The page on a task is opened on the phone without being asked about, so
    it goes through the same gate as every other url that crosses. A
    negative control found this had no test at all: the check could be
    deleted and the suite stayed green.
    """

    def task(self, mirror):
        return Task.from_dict({"name": "DSA", "mirror": mirror})

    def test_a_page_is_kept(self):
        self.assertEqual(
            "https://claude.ai/chat/x", self.task("https://claude.ai/chat/x").mirror
        )
        self.assertEqual("http://localhost:3000", self.task("http://localhost:3000").mirror)

    def test_anything_else_is_dropped(self):
        for bad in (
            "file:///etc/passwd",
            "chrome://settings",
            "javascript:alert(1)",
            "claude.ai/chat/x",
            "intent://evil#Intent;end",
            "",
            None,
        ):
            with self.subTest(bad=bad):
                self.assertEqual("", self.task(bad).mirror)

    def test_it_survives_the_round_trip(self):
        task = self.task("https://claude.ai/chat/x")
        self.assertEqual(task, Task.from_dict(task.to_dict()))

    def test_a_task_with_no_page_writes_no_key(self):
        # So a task written before this existed and one written now with no
        # page are the same bytes.
        self.assertNotIn("mirror", Task.from_dict({"name": "DSA"}).to_dict())


class SanitisingADayKeepsEveryField(unittest.TestCase):
    """
    The bug this guards is not about the page; it is about the next field.

    Day.sanitized rebuilt each task by naming its fields, so it silently
    dropped whatever was added to Task last. It had already done it once:
    the page a task is worked on was lost on every read, and the phone
    opened claude.ai's front page instead of the conversation. tracking.py
    carries the same comment about Record, which is where this was learned
    the first time, so this is the second occurrence of one mistake.

    Asserted over dataclasses.fields rather than by listing them, so a
    field added tomorrow is covered by this test today.
    """

    def test_no_field_is_dropped(self):
        import dataclasses

        task = Task(
            name="  DSA  ",
            domains=("leetcode.com",),
            urls=("https://leetcode.com/problemset/",),
            mirror="https://claude.ai/chat/x",
            minutes=120,
        )
        kept = Day(tasks=(task,), daily_minutes=360).sanitized().tasks[0]
        for field in dataclasses.fields(Task):
            before = getattr(task, field.name)
            after = getattr(kept, field.name)
            if field.name == "name":
                # The one field sanitising is meant to change.
                self.assertEqual("DSA", after)
                continue
            self.assertEqual(before, after, f"{field.name} was lost")

    def test_every_field_is_actually_set_in_this_test(self):
        # Otherwise the test above passes by comparing defaults to
        # defaults, which is the way a test like this quietly stops
        # testing anything.
        import dataclasses

        task = Task(
            name="DSA",
            domains=("leetcode.com",),
            urls=("https://leetcode.com/problemset/",),
            mirror="https://claude.ai/chat/x",
            minutes=120,
        )
        for field in dataclasses.fields(Task):
            value = getattr(task, field.name)
            self.assertTrue(value, f"{field.name} is empty, so it proves nothing")


class WhetherTwoUrlsAreTheSameSite(unittest.TestCase):
    def test_the_obvious_cases(self):
        self.assertTrue(same_site("https://claude.ai/chat/x", "https://claude.ai"))
        self.assertTrue(same_site("http://claude.ai", "https://claude.ai/"))
        self.assertFalse(same_site("https://leetcode.com/x", "https://claude.ai"))

    def test_a_lookalike_host_is_not_the_same_site(self):
        # Compared on the host rather than by prefix, because a prefix
        # match treats this as part of claude.ai, and what is being decided
        # is which page the phone opens.
        self.assertFalse(same_site("https://claude.ai.evil.test/x", "https://claude.ai"))
        self.assertFalse(same_site("https://notclaude.ai/x", "https://claude.ai"))

    def test_credentials_in_the_authority_do_not_fool_it(self):
        # The oldest trick for making one site look like another.
        self.assertFalse(same_site("https://claude.ai@evil.test/x", "https://claude.ai"))

    def test_a_port_does_not_make_it_a_different_site(self):
        self.assertTrue(same_site("https://claude.ai:443/x", "https://claude.ai"))

    def test_nothing_is_not_the_same_as_anything(self):
        self.assertFalse(same_site("", "https://claude.ai"))
        self.assertFalse(same_site("not a url", "https://claude.ai"))


class WhichUrlTheLaptopSettlesOn(unittest.TestCase):
    def tabs(self, active="https://leetcode.com/", at=NOW):
        return parse_tabs({"tabs": [], "active": active}, at)

    def test_the_browser_tab_when_the_browser_is_in_front(self):
        focused = FocusedApp(app="Google Chrome", url="", seen_wall_ms=NOW)
        self.assertEqual(
            "https://leetcode.com/", url_to_mirror(self.tabs(), focused, NOW)
        )

    def test_a_mapped_app_wins_over_the_tab(self):
        # The more specific fact: you are looking at that application now,
        # and the tab is merely what the browser has open behind it.
        focused = FocusedApp(app="claude-desktop", url="https://claude.ai", seen_wall_ms=NOW)
        self.assertEqual("https://claude.ai", url_to_mirror(self.tabs(), focused, NOW))

    def test_an_unmapped_app_in_front_mirrors_nothing(self):
        # Not the browser's tab. You are in your editor; offering the page
        # you had open twenty minutes ago is how the phone ends up on
        # something you walked away from.
        focused = FocusedApp(app="gedit", url="", seen_wall_ms=NOW)
        self.assertEqual("", url_to_mirror(self.tabs(), focused, NOW))

    def test_with_nothing_said_about_focus_the_tab_is_all_there_is(self):
        # An older timer, or one with no mirror map, says nothing here, and
        # following the browser has to go on working exactly as before.
        self.assertEqual("https://leetcode.com/", url_to_mirror(self.tabs(), None, NOW))

    def test_a_stale_focus_is_ignored_rather_than_believed(self):
        focused = FocusedApp(app="gedit", url="", seen_wall_ms=NOW)
        late = NOW + FOCUS_STALE_MS + 1
        # Falls back to the tab rather than holding the old answer, because
        # a timer that stopped saying is not evidence you are still there.
        self.assertEqual(
            "https://leetcode.com/", url_to_mirror(self.tabs(at=late), focused, late)
        )

    def test_a_stale_browser_is_ignored_too(self):
        late = NOW + TABS_STALE_MS + 1
        self.assertEqual("", url_to_mirror(self.tabs(), None, late))

    def test_a_mapped_app_with_no_browser_at_all_still_mirrors(self):
        # The browser shut and the Claude app in front, which is the case
        # this whole thing was asked for.
        focused = FocusedApp(app="claude-desktop", url="https://claude.ai", seen_wall_ms=NOW)
        self.assertEqual("https://claude.ai", url_to_mirror(None, focused, NOW))


class ReadingWhatTheTimerSent(unittest.TestCase):
    def test_an_app_and_its_url_arrive(self):
        found = parse_focus({"app": "claude-desktop", "url": "https://claude.ai"}, NOW)
        self.assertEqual("claude-desktop", found.app)
        self.assertEqual("https://claude.ai", found.url)
        self.assertEqual(NOW, found.seen_wall_ms)

    def test_an_app_with_no_mapping_still_arrives(self):
        # The daemon needs it to know the browser is not in front, which is
        # a different fact from not knowing what is.
        found = parse_focus({"app": "gedit"}, NOW)
        self.assertEqual("gedit", found.app)
        self.assertEqual("", found.url)

    def test_a_url_that_would_not_be_opened_is_dropped_not_kept(self):
        found = parse_focus({"app": "x", "url": "file:///etc/passwd"}, NOW)
        self.assertEqual("", found.url)

    def test_no_app_is_no_answer(self):
        for raw in ({}, {"app": ""}, {"app": "   "}, None, 7, "gedit"):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_focus(raw, NOW))


class TheWatcher(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.watcher = FocusWatcher(
            read_mirror_map(CLAUDE),
            url="http://127.0.0.1:1/focus",
            send=lambda url, payload: self.sent.append(payload),
        )

    def test_the_chosen_tasks_page_is_what_gets_sent(self):
        watcher = FocusWatcher(
            read_mirror_map(CLAUDE),
            send=lambda url, payload: self.sent.append(payload),
            task_url=lambda: "https://claude.ai/chat/abc",
        )
        watcher.on_focus("claude-desktop")
        self.assertEqual(
            [{"app": "claude-desktop", "url": "https://claude.ai/chat/abc"}], self.sent
        )

    def test_the_task_is_read_at_the_switch_rather_than_held(self):
        # The choice changes through the day, and a copy taken at startup
        # would send you to this morning's conversation all afternoon.
        current = ["https://claude.ai/chat/morning"]
        watcher = FocusWatcher(
            read_mirror_map(CLAUDE),
            send=lambda url, payload: self.sent.append(payload),
            task_url=lambda: current[0],
        )
        watcher.on_focus("claude-desktop")
        current[0] = "https://claude.ai/chat/afternoon"
        watcher.on_focus("Google Chrome")
        watcher.on_focus("claude-desktop")
        self.assertEqual("https://claude.ai/chat/afternoon", self.sent[-1]["url"])

    def test_a_switch_is_sent_with_its_url(self):
        self.assertTrue(self.watcher.on_focus("claude-desktop"))
        self.assertEqual(
            [{"app": "claude-desktop", "url": "https://claude.ai"}], self.sent
        )

    def test_the_same_app_twice_is_not_a_switch(self):
        # Alt tabbing between two windows of one application fires an event
        # each time, and sending those has the phone reopen one page on a
        # loop.
        self.watcher.on_focus("claude-desktop")
        self.assertFalse(self.watcher.on_focus("claude-desktop"))
        self.assertEqual(1, len(self.sent))

    def test_switching_away_and_back_is_two_switches(self):
        self.watcher.on_focus("claude-desktop")
        self.watcher.on_focus("Google Chrome")
        self.assertTrue(self.watcher.on_focus("claude-desktop"))
        self.assertEqual(3, len(self.sent))

    def test_an_unmapped_app_is_still_sent(self):
        self.watcher.on_focus("gedit")
        self.assertEqual([{"app": "gedit", "url": ""}], self.sent)

    def test_a_nameless_event_is_not_sent(self):
        self.assertFalse(self.watcher.on_focus(""))
        self.assertFalse(self.watcher.on_focus("   "))
        self.assertEqual([], self.sent)

    def test_a_failed_send_is_noted_and_swallowed(self):
        # The timer has a countdown to keep, and the daemon may simply not
        # be running.
        def boom(url, payload):
            raise OSError("no daemon")

        watcher = FocusWatcher(read_mirror_map(CLAUDE), send=boom)
        self.assertTrue(watcher.on_focus("claude-desktop"))
        self.assertIn("no daemon", watcher.note)


if __name__ == "__main__":
    unittest.main()
