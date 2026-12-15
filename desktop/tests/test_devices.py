"""
Tests for the list of devices and the queue of ones asking to join it.

Two things are being got right here. The first is that "allow" answers a
question about a phone somebody can see: the fingerprint is shown on both
screens, so saying yes is not saying yes to whoever happened to ask.

The second is that the list is worth having. A single shared secret has no
idea what a device is, so forgetting a phone meant changing the token and
re-pairing everything. Each device has its own, so forgetting one is
forgetting one, and these check that it really stops working.
"""

import unittest

from focus.core.devices import (
    MAX_WAITING,
    REQUEST_MS,
    SEEN_RECENT_MS,
    Asking,
    approve,
    ask,
    clean_name,
    decode,
    deny,
    device_for,
    encode,
    find_request,
    forget,
    seen,
    waiting_now,
)

NOW = 1_700_000_000_000
PHONE = "Motorola edge 60 pro"


def one_waiting(name=PHONE, at=NOW, request_id="r1", fingerprint="7K2M", reach="wifi"):
    return ask((), name, at, request_id, fingerprint, reach)


class AskingToJoin(unittest.TestCase):
    def test_a_request_carries_what_the_pc_needs_to_show(self):
        _, asked = one_waiting()
        self.assertEqual(asked.name, PHONE)
        self.assertEqual(asked.fingerprint, "7K2M")
        self.assertEqual(asked.reach, "wifi", "nothing says how it got here")

    def test_a_request_is_gone_in_two_minutes(self):
        waiting, _ = one_waiting()
        self.assertEqual(len(waiting_now(waiting, NOW + REQUEST_MS - 1)), 1)
        self.assertEqual(len(waiting_now(waiting, NOW + REQUEST_MS)), 0)

    def test_asking_again_clears_out_the_ones_that_timed_out(self):
        old, _ = one_waiting()
        later, _ = ask(old, "Another", NOW + REQUEST_MS, "r2", "BCDF")
        self.assertEqual([one.id for one in later], ["r2"])

    def test_two_phones_can_wait_at_once_and_are_told_apart(self):
        first, _ = one_waiting()
        both, second = ask(first, "A tablet", NOW, "r2", "BCDF")
        self.assertEqual(len(both), 2)
        self.assertIsNotNone(find_request(both, "r1", NOW))
        self.assertEqual(find_request(both, "r2", NOW).name, "A tablet")

    def test_a_flood_cannot_push_out_the_one_about_to_be_allowed(self):
        # The newest fall off the front rather than the back, so a device
        # shouting cannot bury the request somebody is reaching for.
        waiting, _ = one_waiting()
        for n in range(MAX_WAITING * 2):
            waiting, _ = ask(waiting, f"Noise {n}", NOW, f"n{n}", "BCDF")
        self.assertEqual(len(waiting), MAX_WAITING)
        self.assertEqual([one.id for one in waiting][-1], f"n{MAX_WAITING * 2 - 1}")

    def test_a_name_from_another_device_is_not_trusted_to_be_tidy(self):
        # It ends up in a window and in a log, so it does not get to be a
        # novel or to contain the characters that would draw over either.
        self.assertEqual(clean_name("  a   phone \n"), "a phone")
        self.assertEqual(clean_name(""), "A device")
        self.assertEqual(clean_name(None), "A device")
        self.assertEqual(len(clean_name("x" * 200)), 40)
        self.assertNotIn("\x1b", clean_name("x\x1b[31m"))


class AllowingOne(unittest.TestCase):
    def test_saying_yes_makes_a_device_with_its_own_token(self):
        waiting, _ = one_waiting()
        left, devices, made = approve(waiting, (), "r1", "a-token", NOW)
        self.assertEqual(left, (), "the request stayed in the queue")
        self.assertEqual(len(devices), 1)
        self.assertEqual(made.token, "a-token")
        self.assertEqual(made.name, PHONE)

    def test_saying_yes_twice_only_lets_one_in(self):
        waiting, _ = one_waiting()
        left, devices, _ = approve(waiting, (), "r1", "a-token", NOW)
        _, after, made = approve(left, devices, "r1", "another", NOW)
        self.assertIsNone(made, "a request was approved twice")
        self.assertEqual(len(after), 1)

    def test_an_expired_request_cannot_be_allowed(self):
        waiting, _ = one_waiting()
        _, devices, made = approve(waiting, (), "r1", "a-token", NOW + REQUEST_MS)
        self.assertIsNone(made)
        self.assertEqual(devices, (), "a device was let in on a stale request")

    def test_saying_no_is_only_forgetting_the_request(self):
        waiting, _ = one_waiting()
        self.assertEqual(deny(waiting, "r1", NOW), ())

    def test_allowing_one_leaves_the_others_waiting(self):
        first, _ = one_waiting()
        both, _ = ask(first, "A tablet", NOW, "r2", "BCDF")
        left, _, _ = approve(both, (), "r1", "a-token", NOW)
        self.assertEqual([one.id for one in left], ["r2"])


class TheListIsWorthHaving(unittest.TestCase):
    def test_a_token_names_the_device_it_belongs_to(self):
        _, devices, _ = approve(one_waiting()[0], (), "r1", "a-token", NOW)
        self.assertEqual(device_for(devices, "a-token").name, PHONE)
        self.assertIsNone(device_for(devices, "not-a-token"))
        self.assertIsNone(device_for(devices, ""))

    def test_forgetting_one_device_revokes_that_one_and_no_other(self):
        # The whole reason each gets its own token. With one shared secret
        # this was impossible: forgetting a phone meant re-pairing the lot.
        waiting, _ = one_waiting()
        _, devices, _ = approve(waiting, (), "r1", "phone-token", NOW)
        waiting2, _ = ask((), "A tablet", NOW, "r2", "BCDF")
        _, devices, _ = approve(waiting2, devices, "r2", "tablet-token", NOW)

        after = forget(devices, "r1")
        self.assertIsNone(device_for(after, "phone-token"), "a forgotten token still works")
        self.assertIsNotNone(device_for(after, "tablet-token"), "the wrong device was revoked")

    def test_being_heard_from_updates_only_that_row(self):
        waiting, _ = one_waiting()
        _, devices, _ = approve(waiting, (), "r1", "phone-token", NOW)
        waiting2, _ = ask((), "A tablet", NOW, "r2", "BCDF")
        _, devices, _ = approve(waiting2, devices, "r2", "tablet-token", NOW)

        after = seen(devices, "r1", NOW + 90_000, reach="over the internet")
        heard = device_for(after, "phone-token")
        self.assertEqual(heard.last_seen_wall_ms, NOW + 90_000)
        self.assertEqual(heard.last_reach, "over the internet")
        self.assertEqual(device_for(after, "tablet-token").last_seen_wall_ms, NOW)

    def test_recently_is_a_question_the_row_can_answer(self):
        _, devices, made = approve(one_waiting()[0], (), "r1", "a-token", NOW)
        self.assertTrue(made.seen_recently(NOW + SEEN_RECENT_MS - 1))
        self.assertFalse(made.seen_recently(NOW + SEEN_RECENT_MS))

    def test_a_device_never_heard_from_is_not_recent(self):
        from focus.core.devices import Device

        never = Device(id="d", name="n", token="t", added_wall_ms=NOW)
        self.assertFalse(never.seen_recently(NOW), "zero was read as a time")


class WhatIsOnDisk(unittest.TestCase):
    def test_a_list_survives_a_round_trip(self):
        _, devices, _ = approve(one_waiting()[0], (), "r1", "a-token", NOW)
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
        kept = decode(raw)
        self.assertEqual([one.id for one in kept], ["b"])

    def test_a_name_out_of_the_file_is_tidied_too(self):
        raw = '{"devices": [{"id": "a", "token": "t", "name": "  two   words  "}]}'
        self.assertEqual(decode(raw)[0].name, "two words")


if __name__ == "__main__":
    unittest.main()
