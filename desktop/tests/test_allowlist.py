"""
Tests for the site decision.

The cases that matter here are the ones where a naive check is wrong but looks
right: the suffix attack, a shared prefix, a pasted link that the site later
decorates with a timestamp. Each of those is a real way this feature would
fail quietly, which is why each has its own test rather than a comment.
"""

import unittest

from focus.core.allowlist import Allowlist, Reason, explain, is_allowed

DSA = Allowlist(
    task="DSA: segment trees",
    domains=("leetcode.com", "codeforces.com", "cp-algorithms.com"),
    urls=("https://www.youtube.com/watch?v=ZBHKZF5w4YU",),
)


class DomainEntries(unittest.TestCase):
    def test_an_empty_allowlist_blocks_the_web(self):
        self.assertFalse(is_allowed(Allowlist(), "https://leetcode.com/"))

    def test_the_site_itself_is_allowed(self):
        self.assertTrue(is_allowed(DSA, "https://leetcode.com/problems/two-sum"))

    def test_a_subdomain_is_allowed(self):
        self.assertTrue(is_allowed(DSA, "https://beta.leetcode.com/"))

    def test_a_suffix_of_the_domain_is_not_the_domain(self):
        # The oldest hole in this kind of check. Without the dot in the
        # endswith, an attacker or an ad network only needs to own
        # leetcode.com.something.net to be permanently allowed.
        self.assertFalse(is_allowed(DSA, "https://leetcode.com.attacker.net/"))

    def test_sharing_a_prefix_is_not_the_domain(self):
        self.assertFalse(is_allowed(DSA, "https://notleetcode.com/"))

    def test_an_unrelated_site_is_blocked(self):
        self.assertFalse(is_allowed(DSA, "https://www.instagram.com/"))

    def test_the_host_is_matched_without_case(self):
        self.assertTrue(is_allowed(DSA, "https://LeetCode.COM/problems/"))

    def test_an_entry_may_be_pasted_with_a_scheme_and_a_path(self):
        pasted = Allowlist(domains=("https://www.leetcode.com/problems/",))
        self.assertTrue(is_allowed(pasted, "https://leetcode.com/contest/"))

    def test_a_port_and_credentials_do_not_hide_the_host(self):
        self.assertTrue(is_allowed(DSA, "https://user:pw@leetcode.com:8443/x"))
        self.assertFalse(is_allowed(DSA, "https://user:pw@instagram.com:8443/x"))


class UrlEntries(unittest.TestCase):
    def test_the_listed_page_is_allowed(self):
        self.assertTrue(is_allowed(DSA, "https://www.youtube.com/watch?v=ZBHKZF5w4YU"))

    def test_another_page_on_the_same_host_is_blocked(self):
        self.assertFalse(is_allowed(DSA, "https://www.youtube.com/feed/trending"))

    def test_a_different_video_is_blocked(self):
        self.assertFalse(is_allowed(DSA, "https://www.youtube.com/watch?v=dQw4w9WgXcQ"))

    def test_a_url_entry_does_not_open_the_whole_site(self):
        self.assertFalse(is_allowed(DSA, "https://www.youtube.com/"))

    def test_a_url_entry_does_not_open_a_subdomain(self):
        self.assertFalse(is_allowed(DSA, "https://music.youtube.com/watch?v=ZBHKZF5w4YU"))

    def test_www_does_not_have_to_match(self):
        self.assertTrue(is_allowed(DSA, "https://youtube.com/watch?v=ZBHKZF5w4YU"))

    def test_extra_parameters_the_player_adds_are_ignored(self):
        # YouTube appends a timestamp, a playlist id and a referrer as you
        # watch. If those broke the match, the page would block itself halfway
        # through the lecture it was allowed for.
        self.assertTrue(
            is_allowed(DSA, "https://www.youtube.com/watch?v=ZBHKZF5w4YU&t=312s&list=PLabc")
        )

    def test_parameter_order_does_not_matter(self):
        self.assertTrue(is_allowed(DSA, "https://www.youtube.com/watch?t=9&v=ZBHKZF5w4YU"))

    def test_a_trailing_slash_does_not_matter(self):
        page = Allowlist(urls=("https://cp-algorithms.com/data_structures/segment_tree.html",))
        self.assertTrue(
            is_allowed(page, "https://cp-algorithms.com/data_structures/segment_tree.html")
        )
        site = Allowlist(urls=("https://example.org/docs",))
        self.assertTrue(is_allowed(site, "https://example.org/docs/"))

    def test_http_and_https_are_the_same_page(self):
        self.assertTrue(is_allowed(DSA, "http://www.youtube.com/watch?v=ZBHKZF5w4YU"))


class NonWebAndMalformed(unittest.TestCase):
    def test_the_browsers_own_pages_are_never_blocked(self):
        # Blocking these breaks the browser rather than the distraction, and a
        # browser that cannot open its own settings cannot be used to fix this.
        for url in ("about:blank", "chrome://settings", "devtools://devtools/x", "file:///tmp/a"):
            with self.subTest(url=url):
                self.assertIs(explain(Allowlist(), url), Reason.NOT_WEB)

    def test_an_extension_page_is_never_blocked(self):
        self.assertTrue(is_allowed(Allowlist(), "chrome-extension://abcd/options.html"))

    def test_something_that_is_not_a_url_fails_closed(self):
        for text in ("", "   ", "not a url", "https://", "http:///path"):
            with self.subTest(text=text):
                self.assertIs(explain(Allowlist(), text), Reason.MALFORMED)
                self.assertFalse(is_allowed(Allowlist(), text))


class Reasons(unittest.TestCase):
    def test_the_reason_says_which_kind_of_entry_matched(self):
        self.assertIs(explain(DSA, "https://leetcode.com/"), Reason.DOMAIN)
        self.assertIs(explain(DSA, "https://youtube.com/watch?v=ZBHKZF5w4YU"), Reason.URL)
        self.assertIs(explain(DSA, "https://instagram.com/"), Reason.NOT_ON_LIST)

    def test_every_reason_agrees_with_is_allowed(self):
        cases = {
            "https://leetcode.com/": True,
            "https://youtube.com/watch?v=ZBHKZF5w4YU": True,
            "about:blank": True,
            "https://instagram.com/": False,
            "nonsense": False,
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(explain(DSA, url).allowed, expected)
                self.assertEqual(is_allowed(DSA, url), expected)


class Serialisation(unittest.TestCase):
    def test_a_written_allowlist_reads_back_the_same(self):
        text = '''
        {
          "task": "DSA: segment trees",
          "sites": {
            "domains": ["leetcode.com", "codeforces.com", "cp-algorithms.com"],
            "urls": ["https://www.youtube.com/watch?v=ZBHKZF5w4YU"]
          },
          "freeze": ["discord", "telegram-desktop"]
        }
        '''
        parsed = Allowlist.from_json(text)
        self.assertEqual(parsed.task, "DSA: segment trees")
        self.assertEqual(parsed.domains, DSA.domains)
        self.assertEqual(parsed.urls, DSA.urls)
        self.assertEqual(parsed.freeze, ("discord", "telegram-desktop"))
        self.assertEqual(Allowlist.from_dict(parsed.to_dict()), parsed)

    def test_missing_and_empty_fields_do_not_crash(self):
        self.assertEqual(Allowlist.from_json("{}"), Allowlist())
        self.assertEqual(Allowlist.from_json('{"sites": {"domains": ["", "  "]}}').domains, ())

    def test_an_allowlist_with_no_sites_blocks_everything_on_the_web(self):
        empty = Allowlist.from_json('{"task": "deep work"}')
        self.assertFalse(is_allowed(empty, "https://leetcode.com/"))


if __name__ == "__main__":
    unittest.main()
