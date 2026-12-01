"""
Tests for following an application rather than a browser tab.

Two halves. What a name in your config means, which is a lookup with one
real decision in it, and which url the laptop settles on when the browser
and the focused application disagree, which is the one that decides what
appears on your phone.
"""

import unittest

from focus.core.mirror import MAX_MAPPINGS, read_mirror_map, url_for_app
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
