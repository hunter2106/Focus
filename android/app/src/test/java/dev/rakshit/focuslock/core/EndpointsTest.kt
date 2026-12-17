package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class EndpointsTest {

    @Test
    fun `usb comes first because it needs no network at all`() {
        val found = candidates(
            usbPort = 46337,
            savedHost = "192.168.1.28",
            discovered = listOf("192.168.1.99" to 46337),
        )
        assertEquals(Reach.USB, found.first().how)
        assertEquals("127.0.0.1", found.first().host)
    }

    @Test
    fun `the saved address beats discovery, which costs seconds of mdns`() {
        val found = candidates(
            savedHost = "192.168.1.28",
            discovered = listOf("192.168.1.99" to 46337),
        )
        assertEquals(listOf(Reach.SAVED, Reach.DISCOVERED), found.map { it.how })
    }

    @Test
    fun `cloud is last because it is the only one that leaves the building`() {
        val found = candidates(
            usbPort = 46337,
            savedHost = "192.168.1.28",
            discovered = listOf("192.168.1.99" to 46337),
            cloud = "https://focus.example.com/relay/pc",
        )
        assertEquals(Reach.CLOUD, found.last().how)
    }

    @Test
    fun `the rendezvous is read out of the address somebody pasted`() {
        val found = cloudEndpoint("https://relay.example.com/relay/pc")!!
        assertEquals("relay.example.com", found.host)
        assertEquals(443, found.port, )
        assertEquals("/relay/pc", found.prefix)
        assertEquals("https://relay.example.com:443/relay/pc", found.baseUrl)
    }

    @Test
    fun `a rendezvous in the clear is no rendezvous at all`() {
        // The one rung that leaves the building, and the pairing token
        // travels on it. A phone that quietly raced it over http would look
        // exactly like one that had no relay configured, so it has none.
        assertEquals(null, cloudEndpoint("http://relay.example.com/relay/pc"))
        assertEquals(null, cloudEndpoint("relay.example.com"))
        assertEquals(null, cloudEndpoint(""))
    }

    @Test
    fun `a rendezvous on its own port and with no path still works`() {
        val ported = cloudEndpoint("https://relay.example.com:8443/relay/pc")!!
        assertEquals(8443, ported.port)
        val bare = cloudEndpoint("https://relay.example.com")!!
        assertEquals("", bare.prefix)
        assertEquals("https://relay.example.com:443", bare.baseUrl)
    }

    @Test
    fun `a port that is not a number is not a rendezvous`() {
        assertEquals(null, cloudEndpoint("https://relay.example.com:later/relay"))
        assertEquals(null, cloudEndpoint("https://relay.example.com:0/relay"))
    }

    @Test
    fun `only the rung that leaves the building is reached over https`() {
        val found = candidates(
            usbPort = 46337,
            savedHost = "192.168.1.28",
            cloud = "https://relay.example.com/relay/pc",
        )
        assertEquals(
            listOf("http", "http", "https"),
            found.map { it.scheme },
        )
    }

    @Test
    fun `a relay sharing a name with the pc is still its own candidate`() {
        // Same host, same port, different place on it. Collapsing these
        // would drop the only rung that works from outside the house.
        val found = candidates(
            savedHost = "mypc.example.com",
            savedPort = 443,
            cloud = "https://mypc.example.com/relay/pc",
        )
        assertEquals(2, found.size)
        assertEquals(listOf(Reach.SAVED, Reach.CLOUD), found.map { it.how })
    }

    @Test
    fun `the pc is believed about where its own rendezvous is`() {
        // The whole point: nobody types the address twice. The PC knows it,
        // the phone is already asking the PC what it is doing, so the phone
        // is told rather than asked.
        assertEquals(
            "https://relay.example.com/relay/pc",
            relayToAdopt("https://relay.example.com/relay/pc", stored = ""),
        )
        // And it wins over whatever was typed here, because it is its relay.
        assertEquals(
            "https://new.example.com/relay/pc",
            relayToAdopt("https://new.example.com/relay/pc", stored = "https://old.example.com/relay/pc"),
        )
    }

    @Test
    fun `a pc too old to have heard of this changes nothing`() {
        // Null is what a build from before the relay sends, which is to say
        // nothing at all. Reading that as "I have no relay" would wipe a
        // working address every time the phone talked to an old laptop.
        assertEquals(null, relayToAdopt(null, stored = "https://relay.example.com/relay/pc"))
    }

    @Test
    fun `a pc that says it has none clears what is stored`() {
        // Different from saying nothing, and it has to be: an address
        // nothing is listening at is worse than no address, because the
        // phone spends its last rung on it before reporting failure.
        assertEquals("", relayToAdopt("", stored = "https://relay.example.com/relay/pc"))
        assertEquals("", relayToAdopt("   ", stored = "https://relay.example.com/relay/pc"))
    }

    @Test
    fun `saying the same thing again is not a change`() {
        // Or the phone writes to its store on every poll for ever.
        val same = "https://relay.example.com/relay/pc"
        assertEquals(null, relayToAdopt(same, stored = same))
        assertEquals(null, relayToAdopt("  $same  ", stored = same))
    }

    @Test
    fun `an address that cannot be used is ignored rather than adopted`() {
        // And in particular it does not clear a good one. A typo at the
        // other end should not turn into a phone that can be reached from
        // nowhere.
        val good = "https://relay.example.com/relay/pc"
        assertEquals(null, relayToAdopt("http://relay.example.com/relay/pc", stored = good))
        assertEquals(null, relayToAdopt("relay.example.com", stored = good))
    }

    @Test
    fun `a pc that is both saved and discovered is raced once`() {
        val found = candidates(
            savedHost = "192.168.1.28",
            savedPort = 46337,
            discovered = listOf("192.168.1.28" to 46337, "192.168.1.99" to 46337),
        )
        assertEquals(2, found.size)
        assertEquals(Reach.SAVED, found.first().how, )
        assertEquals("192.168.1.99", found[1].host)
    }

    @Test
    fun `the same host in different case is still the same host`() {
        val found = candidates(
            savedHost = "MyPc.local",
            discovered = listOf("mypc.local" to DEFAULT_PC_PORT),
        )
        assertEquals(1, found.size)
    }

    @Test
    fun `a different port on the same host is a different address`() {
        val found = candidates(
            savedHost = "192.168.1.28",
            savedPort = 46337,
            discovered = listOf("192.168.1.28" to 9999),
        )
        assertEquals(2, found.size)
    }

    @Test
    fun `nothing configured is an empty list rather than a bad address`() {
        assertEquals(emptyList<Endpoint>(), candidates())
    }

    @Test
    fun `blank and impossible addresses are dropped`() {
        assertFalse(usable("", 46337))
        assertFalse(usable("   ", 46337))
        assertFalse(usable("host", 0))
        assertFalse(usable("host", 70_000))
        assertFalse(usable("host", -1))
        assertTrue(usable("host", 1))
        assertTrue(usable("host", 65535))
    }

    @Test
    fun `whitespace around a pasted address is trimmed`() {
        val found = candidates(savedHost = "  192.168.1.28  ")
        assertEquals("192.168.1.28", found.first().host)
    }

    @Test
    fun `an ipv6 address is bracketed for the url`() {
        val endpoint = Endpoint("fe80::1", 46337, Reach.SAVED)
        assertEquals("[fe80::1]", endpoint.authority)
        assertEquals("http://[fe80::1]:46337", endpoint.baseUrl)
    }

    @Test
    fun `an already bracketed address is not bracketed twice`() {
        assertEquals("[fe80::1]", Endpoint("[fe80::1]", 1, Reach.SAVED).authority)
    }

    @Test
    fun `an ipv4 address is left alone`() {
        assertEquals("http://192.168.1.28:46337", Endpoint("192.168.1.28", 46337, Reach.SAVED).baseUrl)
    }

    // -- the honest limits ---------------------------------------------

    @Test
    fun `with nothing paired it says so rather than blaming the network`() {
        assertEquals("Not paired with a PC yet.", whyNothingToTry(emptyList(), hasPairing = false))
    }

    @Test
    fun `paired but unreachable names both missing paths`() {
        val why = whyNothingToTry(emptyList(), hasPairing = true)
        assertTrue(why.contains("cable"))
        assertTrue(why.contains("network"))
    }

    @Test
    fun `with something to try there is nothing to explain`() {
        val found = candidates(savedHost = "192.168.1.28")
        assertEquals("", whyNothingToTry(found, hasPairing = true))
    }

    // -- what the user is told about how it connected ------------------

    @Test
    fun `every way of connecting has words for it`() {
        for (how in Reach.values()) {
            assertTrue("$how has no description", describeReach(how).isNotBlank())
        }
    }

    @Test
    fun `the cable is named as the cable`() {
        assertTrue(describeReach(Reach.USB).contains("cable"))
    }

    @Test
    fun `wifi and the cable do not read the same`() {
        assertTrue(describeReach(Reach.USB) != describeReach(Reach.SAVED))
    }

    // -- the cable is an address even with nothing saved ---------------

    @Test
    fun `a paired pc with no saved address is still reachable by cable`() {
        // The guard this replaced refused to try at all without a saved
        // address, which made the one path that always works the one path
        // that was never tried.
        val found = candidates(usbPort = DEFAULT_PC_PORT, savedHost = "", savedPort = 0)
        assertEquals(1, found.size)
        assertEquals(Reach.USB, found.first().how)
        assertEquals("", whyNothingToTry(found, hasPairing = true))
    }
}

