"""
Tests for the mDNS advertisement.

The only decision in it is when to try again after the publisher stops, and
that one matters: getting it wrong means either a tight respawn loop or a
phone that cannot find this machine for fifteen seconds after avahi restarts.
Everything else is process plumbing.
"""

import unittest

from focus.mdns import (
    PUBLISHER,
    RETRY_SECONDS,
    SERVICE_TYPE,
    SETTLED_SECONDS,
    Advertiser,
    retry_delay,
    service_name,
)


class WhenToTryAgain(unittest.TestCase):
    def test_a_publisher_that_ran_a_while_is_replaced_at_once(self):
        # avahi being restarted underneath us should mean the phone can find
        # this machine again in a second, not in fifteen.
        for ran in (SETTLED_SECONDS, 60.0, 3600.0):
            with self.subTest(ran=ran):
                self.assertEqual(retry_delay(ran), 0.0)

    def test_a_publisher_that_failed_immediately_is_backed_off(self):
        for ran in (0.0, 0.5, SETTLED_SECONDS - 0.1):
            with self.subTest(ran=ran):
                self.assertEqual(retry_delay(ran), float(RETRY_SECONDS))

    def test_the_two_cases_are_genuinely_different(self):
        self.assertGreater(retry_delay(0.0), retry_delay(60.0))

    def test_the_threshold_and_delay_can_be_overridden(self):
        self.assertEqual(retry_delay(3.0, retry_seconds=2, settled=2.0), 0.0)
        self.assertEqual(retry_delay(1.0, retry_seconds=2, settled=2.0), 2.0)


class WhatItAdvertises(unittest.TestCase):
    def test_the_service_name_says_which_machine(self):
        self.assertEqual(service_name("laptop"), "Focus on laptop")

    def test_it_falls_back_to_this_machines_name(self):
        self.assertTrue(service_name().startswith("Focus on "))

    def test_the_command_carries_the_type_port_and_protocol(self):
        command = Advertiser(port=46337, name="Focus on x").command()
        self.assertEqual(command[0], PUBLISHER)
        self.assertEqual(command[1], "Focus on x")
        self.assertEqual(command[2], SERVICE_TYPE)
        self.assertEqual(command[3], "46337")
        self.assertIn("protocol=1", command)

    def test_the_service_type_is_the_one_the_phone_will_look_for(self):
        self.assertEqual(SERVICE_TYPE, "_focus._tcp")


class WhenAvahiIsMissing(unittest.TestCase):
    def test_it_says_so_and_does_not_pretend_to_advertise(self):
        advertiser = Advertiser(port=1, log=lambda message: logged.append(message))
        logged = []
        original = Advertiser.available
        Advertiser.available = staticmethod(lambda: False)
        self.addCleanup(setattr, Advertiser, "available", original)
        self.assertFalse(advertiser.start())
        self.assertTrue(any("not installed" in message for message in logged))

    def test_the_api_still_works_without_discovery(self):
        # Worth stating in the message, since a phone can always be given the
        # address by hand.
        logged = []
        advertiser = Advertiser(port=1, log=logged.append)
        original = Advertiser.available
        Advertiser.available = staticmethod(lambda: False)
        self.addCleanup(setattr, Advertiser, "available", original)
        advertiser.start()
        self.assertTrue(any("still works" in message for message in logged))

    def test_stopping_something_never_started_is_safe(self):
        Advertiser(port=1, log=lambda _: None).stop()


if __name__ == "__main__":
    unittest.main()
