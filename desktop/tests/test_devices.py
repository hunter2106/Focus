"""
Tests for the list of devices this machine has let in.

The point being made is that the list is worth having. A single shared
secret has no idea what a device is, so forgetting a phone meant changing
the token and re-pairing everything that used it. Each device has its own
here, so these mostly check that forgetting one really stops that one and
leaves the rest alone.

What lets a device in is the code, which is tested in test_pairing.py.
"""

import unittest

from focus.core.devices import (
    SEEN_RECENT_MS,
    Device,
    admit,
    clean_name,
    decode,
    device_for,
    encode,
    forget,
    seen,
)

NOW = 1_700_000_000_000
PHONE = "Motorola edge 60 pro"


def one(devices=(), name=PHONE, token="phone-token", at=NOW, id="d1", reach="wifi"):
    return admit(devices, name, token, at, id, reach)


class LettingOneIn(unittest.TestCase):
    def test_a_device_remembers_what_the_list_has_to_show(self):
        _, made = one()
        self.assertEqual(made.name, PHONE)
        self.assertEqual(made.last_reach, "wifi", "nothing says how it got here")
        self.assertEqual(made.added_wall_ms, NOW)
        self.assertEqual(made.last_seen_wall_ms, NOW, "it was heard from just now")

    def test_a_name_from_another_device_is_not_trusted_to_be_tidy(self):
        # It ends up in a window and in a log, so it does not get to be a
        # novel or to contain the characters that would draw over either.
        self.assertEqual(clean_name("  a   phone \n"), "a phone")
        self.assertEqual(clean_name(""), "A device")
        self.assertEqual(clean_name(None), "A device")
        self.assertEqual(len(clean_name("x" * 200)), 40)
        self.assertNotIn("\x1b", clean_name("x\x1b[31m"))

    def test_two_devices_with_the_same_name_are_still_two_devices(self):
        devices, _ = one()
        devices, _ = one(devices, token="second-token", id="d2")
        self.assertEqual(len(devices), 2)
        self.assertNotEqual(devices[0].id, devices[1].id)


class TheListIsWorthHaving(unittest.TestCase):
    def two(self):
        devices, _ = one()
        devices, _ = one(devices, name="A tablet", token="tablet-token", id="d2")
        return devices

    def test_a_token_names_the_device_it_belongs_to(self):
        self.assertEqual(device_for(self.two(), "phone-token").name, PHONE)
        self.assertIsNone(device_for(self.two(), "not-a-token"))
        self.assertIsNone(device_for(self.two(), ""))

    def test_forgetting_one_device_revokes_that_one_and_no_other(self):
        # The whole reason each gets its own token. With one shared secret
        # this was impossible: forgetting a phone meant re-pairing the lot.
        after = forget(self.two(), "d1")
        self.assertIsNone(device_for(after, "phone-token"), "a forgotten token still works")
        self.assertIsNotNone(device_for(after, "tablet-token"), "the wrong device was revoked")

    def test_forgetting_something_that_is_not_there_changes_nothing(self):
        devices = self.two()
        self.assertEqual(forget(devices, "nobody"), devices)

    def test_being_heard_from_updates_only_that_row(self):
        after = seen(self.two(), "d1", NOW + 90_000, reach="over the internet")
        heard = device_for(after, "phone-token")
        self.assertEqual(heard.last_seen_wall_ms, NOW + 90_000)
        self.assertEqual(heard.last_reach, "over the internet")
        self.assertEqual(device_for(after, "tablet-token").last_seen_wall_ms, NOW)

    def test_being_heard_from_with_no_route_keeps_the_last_one(self):
        # Rather than blanking the line under the name because one caller
        # happened not to say.
        after = seen(self.two(), "d1", NOW + 1000)
        self.assertEqual(device_for(after, "phone-token").last_reach, "wifi")

    def test_recently_is_a_question_the_row_can_answer(self):
        _, made = one()
        self.assertTrue(made.seen_recently(NOW + SEEN_RECENT_MS - 1))
        self.assertFalse(made.seen_recently(NOW + SEEN_RECENT_MS))

    def test_a_device_never_heard_from_is_not_recent(self):
        never = Device(id="d", name="n", token="t", added_wall_ms=NOW)
        self.assertFalse(never.seen_recently(NOW), "zero was read as a time")


class WhatIsOnDisk(unittest.TestCase):
    def test_a_list_survives_a_round_trip(self):
        devices, _ = one()
        self.assertEqual(decode(encode(devices)), devices)

    def test_nothing_in_the_file_can_make_this_raise(self):
        for raw in ("", "{", "null", "[]", '{"devices": null}', '{"devices": [1, 2]}'):
            with self.subTest(raw=raw):
                self.assertEqual(decode(raw), ())

    def test_a_row_that_could_not_be_acted_on_is_dropped(self):
        # No token means it cannot authenticate anything and no id means it
        # cannot be forgotten. Either way it is a row nothing can do
        # anything about, which is worse than no row.
        raw = '{"devices": [{"id": "a"}, {"token": "t"}, {"id": "b", "token": "t2"}]}'
        self.assertEqual([row.id for row in decode(raw)], ["b"])

    def test_a_name_out_of_the_file_is_tidied_too(self):
        raw = '{"devices": [{"id": "a", "token": "t", "name": "  two   words  "}]}'
        self.assertEqual(decode(raw)[0].name, "two words")


if __name__ == "__main__":
    unittest.main()
