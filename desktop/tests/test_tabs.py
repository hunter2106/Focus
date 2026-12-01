"""
Tests for what the laptop will tell the phone about its open tabs.

Almost all of this is about what is refused. The browser hands over whatever
it has, including its own internal pages, local files, duplicates, three
hundred tabs and titles a website chose, and every one of those is a decision
about what crosses to another device rather than a formatting detail.
"""

import unittest

from focus.core.tabs import (
    MAX_TABS,
    TABS_STALE_MS,
    TITLE_LIMIT,
    URL_LIMIT,
    Tab,
    TabSet,
    clean_tab,
    clean_tabs,
    parse_tabs,
)

NOW = 1_700_000_000_000


def published(*raw, now=NOW):
    return parse_tabs({"tabs": list(raw)}, now)


class WhatCrossesToThePhone(unittest.TestCase):
    def test_an_ordinary_page_crosses(self):
        tab = clean_tab({"title": "Claude", "url": "https://claude.ai/new"})
        self.assertEqual(Tab(title="Claude", url="https://claude.ai/new"), tab)

    def test_http_as_well_as_https(self):
        self.assertIsNotNone(clean_tab({"title": "x", "url": "http://localhost:3000"}))

    def test_the_browser_s_own_pages_do_not(self):
        # Useless on a phone, and chrome://history is not a thing to send
        # anywhere at all.
        for url in (
            "chrome://extensions",
            "chrome://history",
            "about:blank",
            "edge://settings",
            "chrome-extension://abcdef/options.html",
        ):
            with self.subTest(url=url):
                self.assertIsNone(clean_tab({"title": "x", "url": url}))

    def test_local_files_do_not(self):
        # A file:// url is a path on this machine. It would not open on the
        # phone, and it says where things are on the laptop.
        self.assertIsNone(clean_tab({"title": "notes", "url": "file:///home/me/x.pdf"}))

    def test_a_tab_with_no_url_is_not_a_tab(self):
        for raw in ({"title": "x"}, {"title": "x", "url": ""}, {"url": "   "}):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_tab(raw))

    def test_anything_that_is_not_a_mapping_is_not_a_tab(self):
        for raw in ("https://example.com", 7, None, ["https://example.com"]):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_tab(raw))

    def test_a_scheme_that_only_passes_after_being_cut_is_still_refused(self):
        # The order the checks run in, as a test. Cutting first and checking
        # the scheme afterwards would let a very long javascript: url through
        # if it happened to start with something harmless once truncated.
        long_url = "javascript:" + "a" * (URL_LIMIT * 2)
        self.assertIsNone(clean_tab({"title": "x", "url": long_url}))


class WhatIsTrimmedRatherThanRefused(unittest.TestCase):
    def test_a_long_title_is_cut_and_kept(self):
        # Kept, because a long title is still the best name that page has.
        tab = clean_tab({"title": "T" * 500, "url": "https://example.com"})
        self.assertEqual(TITLE_LIMIT, len(tab.title))
        self.assertEqual("https://example.com", tab.url)

    def test_a_title_is_flattened_to_one_line(self):
        # Page titles can hold newlines and runs of spaces. One goes into a
        # list on a phone and possibly into a notification.
        tab = clean_tab({"title": "  two\n\tlines   here ", "url": "https://x.test"})
        self.assertEqual("two lines here", tab.title)

    def test_a_page_with_no_title_shows_its_url(self):
        tab = clean_tab({"title": "", "url": "https://example.com/page"})
        self.assertEqual("", tab.title)
        self.assertEqual("https://example.com/page", tab.shown)

    def test_a_titled_page_shows_its_title(self):
        tab = clean_tab({"title": "Claude", "url": "https://claude.ai"})
        self.assertEqual("Claude", tab.shown)

    def test_a_very_long_url_is_cut(self):
        tab = clean_tab({"title": "x", "url": "https://x.test/" + "a" * (URL_LIMIT * 2)})
        self.assertEqual(URL_LIMIT, len(tab.url))


class TheListItself(unittest.TestCase):
    def test_the_order_the_browser_gave_is_kept(self):
        tabs = clean_tabs([
            {"title": "one", "url": "https://a.test"},
            {"title": "two", "url": "https://b.test"},
            {"title": "three", "url": "https://c.test"},
        ])
        self.assertEqual(["one", "two", "three"], [tab.title for tab in tabs])

    def test_the_same_page_twice_is_one_page(self):
        # As far as "take me back to it" is concerned. The first title seen
        # is as good as the second.
        tabs = clean_tabs([
            {"title": "Claude", "url": "https://claude.ai/new"},
            {"title": "Claude (2)", "url": "https://claude.ai/new"},
        ])
        self.assertEqual(1, len(tabs))
        self.assertEqual("Claude", tabs[0].title)

    def test_refused_tabs_do_not_use_up_the_cap(self):
        # Otherwise a browser with forty internal pages open would push every
        # real one off the end of the list.
        raw = [{"title": "x", "url": "chrome://settings"} for _ in range(MAX_TABS)]
        raw.append({"title": "real", "url": "https://claude.ai"})
        tabs = clean_tabs(raw)
        self.assertEqual(1, len(tabs))
        self.assertEqual("real", tabs[0].title)

    def test_a_browser_with_three_hundred_tabs_sends_forty(self):
        raw = [{"title": str(i), "url": f"https://x.test/{i}"} for i in range(300)]
        self.assertEqual(MAX_TABS, len(clean_tabs(raw)))

    def test_the_cap_keeps_the_first_rather_than_the_last(self):
        raw = [{"title": str(i), "url": f"https://x.test/{i}"} for i in range(300)]
        self.assertEqual("0", clean_tabs(raw)[0].title)


class ReadingWhatTheBrowserSent(unittest.TestCase):
    def test_a_published_list_is_stamped_on_arrival(self):
        # The time is taken here rather than from the body, as the progress
        # report does it. A browser with a wrong clock could otherwise make
        # its list look fresh for ever.
        found = published({"title": "Claude", "url": "https://claude.ai"})
        self.assertEqual(NOW, found.seen_wall_ms)
        self.assertEqual(1, len(found))

    def test_an_empty_list_is_an_answer_rather_than_no_answer(self):
        # "The browser is here and has nothing worth carrying open" is a
        # different fact from "no browser has ever spoken", and the phone
        # should be able to tell them apart.
        found = published()
        self.assertIsNotNone(found)
        self.assertEqual(0, len(found))

    def test_a_body_that_is_not_a_list_of_tabs_is_no_answer(self):
        for raw in (None, 7, "tabs", {"tabs": "one"}, {"tabs": 3}, {}):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_tabs(raw, NOW))

    def test_rubbish_inside_the_list_costs_that_entry_and_nothing_else(self):
        found = parse_tabs(
            {"tabs": [
                7,
                {"title": "Claude", "url": "https://claude.ai"},
                "nonsense",
                {"url": "chrome://flags"},
            ]},
            NOW,
        )
        self.assertEqual(1, len(found))
        self.assertEqual("https://claude.ai", found.tabs[0].url)


class WhichTabIsInFront(unittest.TestCase):
    """
    The active tab, which is the one the phone may be told to open by
    itself. It goes through the same gate as the rest of the list, and if
    anything it deserves the check more than they do.
    """

    def test_it_is_carried(self):
        found = parse_tabs(
            {"tabs": [], "active": "https://claude.ai/new"}, NOW
        )
        self.assertEqual("https://claude.ai/new", found.active)

    def test_it_is_refused_on_the_same_terms_as_the_list(self):
        for url in ("file:///etc/passwd", "chrome://settings", "javascript:x", ""):
            with self.subTest(url=url):
                found = parse_tabs({"tabs": [], "active": url}, NOW)
                self.assertEqual("", found.active)

    def test_it_need_not_be_in_the_list(self):
        # The list is capped at forty and the active tab must never be the
        # one that got cut, so it travels on its own rather than as a flag.
        raw = [{"title": str(i), "url": f"https://x.test/{i}"} for i in range(300)]
        found = parse_tabs({"tabs": raw, "active": "https://x.test/299"}, NOW)
        self.assertEqual(MAX_TABS, len(found))
        self.assertEqual("https://x.test/299", found.active)
        self.assertNotIn(found.active, [tab.url for tab in found.tabs])

    def test_a_browser_that_sends_no_active_tab_is_not_an_error(self):
        found = parse_tabs({"tabs": []}, NOW)
        self.assertIsNotNone(found)
        self.assertEqual("", found.active)

    def test_it_travels_in_the_payload(self):
        found = parse_tabs({"tabs": [], "active": "https://claude.ai"}, NOW)
        self.assertEqual("https://claude.ai", found.to_dict()["active"])


class HowLongItStaysBelievable(unittest.TestCase):
    def test_a_list_just_published_is_fresh(self):
        self.assertTrue(TabSet(seen_wall_ms=NOW).fresh(NOW))

    def test_the_boundary_belongs_to_the_fresh_side(self):
        self.assertTrue(TabSet(seen_wall_ms=NOW).fresh(NOW + TABS_STALE_MS))
        self.assertFalse(TabSet(seen_wall_ms=NOW).fresh(NOW + TABS_STALE_MS + 1))

    def test_a_closed_browser_stops_being_reported_as_open(self):
        # The whole reason for the rule. Without it the phone shows
        # yesterday's tabs for ever and offers to reopen them.
        self.assertFalse(TabSet(seen_wall_ms=NOW).fresh(NOW + 10 * 60_000))

    def test_a_list_from_the_future_is_not_fresh(self):
        # A machine whose clock moved, not a browser that is unusually up to
        # date.
        self.assertFalse(TabSet(seen_wall_ms=NOW + 60_000).fresh(NOW))

    def test_never_published_is_never_fresh(self):
        self.assertFalse(TabSet().fresh(NOW))


if __name__ == "__main__":
    unittest.main()
