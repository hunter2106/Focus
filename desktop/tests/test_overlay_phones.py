"""
The phones section of the floating window.

Pairing used to need a terminal, which is a fine way to do a thing and a
poor way to find it. This is the window doing it instead, so these are
about the wiring rather than the arithmetic: core/phones.py has the words
and core/devices.py has the rules, and what can still go wrong here is a
button that does nothing, a list that never refreshes, and a request that
freezes the countdown while it waits.

Needs a display, so it skips where there is none.
"""

import os
import tempfile
import unittest
from pathlib import Path

from tests.isolation import isolate_home, quiet_senders


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(have_display(), "needs a display")
class TheWindowPairsAPhone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        from focus.store import SessionStore
        from focus.trouble import Troubles

        isolate_home(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.box = Path(directory.name)
        self.window = self.overlay_module.Overlay(
            SessionStore(self.box / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.said = []
        self.window.troubles = Troubles(write=self.said.append, clock=lambda: 1_000)
        quiet_senders(self.window)

        # Stand in for the daemon. Every one of these tests would otherwise
        # talk to whatever is listening on the developer's own loopback.
        self.asked = []
        self.answers = {}
        def ask(url, method="GET", payload=None, timeout=None):
            self.asked.append((method, url, payload))
            if url in self.answers:
                answer = self.answers[url]
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return {}
        self.overlay_module.ask = ask
        self.addCleanup(
            setattr, self.overlay_module, "ask", self.overlay_module.ask
        )

    def devices(self, *rows):
        from focus.reporting import DEVICES_URL

        self.answers[DEVICES_URL] = {"devices": list(rows)}

    def test_the_panel_has_somewhere_to_connect_a_phone(self):
        self.assertIsNotNone(self.window.phones_connect)
        self.assertEqual(self.window.phones_connect.get_label(), "Connect a phone")

    def test_asking_for_a_code_shows_one_and_says_what_to_do(self):
        from focus.reporting import PAIR_OPEN_URL

        self.answers[PAIR_OPEN_URL] = {"code": "481902", "left_ms": 120_000}
        self.window._open_pairing()
        self.window._show_code("481902", self.overlay_module.now_wall_ms() + 120_000)
        self.window.refresh_phones(self.overlay_module.now_wall_ms())
        self.assertIn("481902", self.window.phones_code.get_text())
        self.assertIn("PC tab", self.window.phones_hint.get_text())

    def test_a_daemon_that_will_not_answer_says_so_rather_than_nothing(self):
        # A button that quietly does nothing leaves somebody waiting for a
        # code that is not coming.
        from focus.reporting import PAIR_OPEN_URL

        self.answers[PAIR_OPEN_URL] = OSError("connection refused")
        self.window._open_pairing()
        self.assertTrue(self.said, "the window said nothing about a failed pairing")
        self.assertIn("could not start pairing", self.said[0])

    def test_a_code_that_has_run_out_is_cleared_away(self):
        # Rather than sitting there looking usable.
        now = self.overlay_module.now_wall_ms()
        self.window._show_code("481902", now + 1_000)
        self.window.refresh_phones(now)
        self.assertIn("481902", self.window.phones_code.get_text())
        self.window.refresh_phones(now + 2_000)
        self.assertEqual(self.window.phones_code.get_text(), "")
        self.assertEqual(self.window.phones_hint.get_text(), "")

    def test_the_list_shows_what_the_daemon_says_is_paired(self):
        now = self.overlay_module.now_wall_ms()
        self.devices(
            {"id": "d1", "name": "Motorola edge 60 pro",
             "last_seen_wall_ms": now, "last_reach": "on this network"},
        )
        self.window.refresh_phones(now)
        self.assertEqual(self.window.phones_title.get_text(), "1 phone")
        rows = self.window.phones_list.get_children()
        self.assertEqual(len(rows), 1)
        self.assertIn("here now", rows[0].seen_label.get_text())

    def test_an_empty_list_says_so_rather_than_leaving_a_blank(self):
        self.devices()
        self.window.refresh_phones(self.overlay_module.now_wall_ms())
        self.assertEqual(self.window.phones_title.get_text(), "No phones yet")
        self.assertEqual(self.window.phones_list.get_children(), [])

    def test_the_rows_are_not_rebuilt_while_the_names_are_the_same(self):
        # Rebuilding every second takes the pointer off a button halfway
        # to clicking Forget.
        now = self.overlay_module.now_wall_ms()
        self.devices({"id": "d1", "name": "A phone", "last_seen_wall_ms": now})
        self.window.refresh_phones(now)
        was = self.window.phones_list.get_children()[0]
        self.window.refresh_phones(now + 1_000)
        self.assertIs(self.window.phones_list.get_children()[0], was)

    def test_but_a_phone_arriving_does_rebuild_them(self):
        now = self.overlay_module.now_wall_ms()
        self.devices({"id": "d1", "name": "A phone", "last_seen_wall_ms": now})
        self.window.refresh_phones(now)
        self.devices(
            {"id": "d1", "name": "A phone", "last_seen_wall_ms": now},
            {"id": "d2", "name": "A tablet", "last_seen_wall_ms": now},
        )
        self.window.refresh_phones(now)
        self.assertEqual(len(self.window.phones_list.get_children()), 2)
        self.assertEqual(self.window.phones_title.get_text(), "2 phones")

    def test_forgetting_one_asks_the_daemon_to(self):
        from focus.reporting import DEVICES_URL

        self.window._forget_phone("d1", "A phone")
        self.assertIn(("DELETE", DEVICES_URL, {"id": "d1"}), self.asked)

    def test_a_forget_that_fails_is_not_silent(self):
        from focus.reporting import DEVICES_URL

        self.answers[DEVICES_URL] = OSError("connection refused")
        self.window._forget_phone("d1", "A phone")
        self.assertTrue(self.said)
        self.assertIn("could not forget A phone", self.said[0])

    def test_a_daemon_that_will_not_list_is_not_shouted_about(self):
        # Once a second, for something already said elsewhere.
        from focus.reporting import DEVICES_URL

        self.answers[DEVICES_URL] = OSError("connection refused")
        self.window.refresh_phones(self.overlay_module.now_wall_ms())
        self.assertEqual(self.said, [])


if __name__ == "__main__":
    unittest.main()
