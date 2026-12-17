package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.DEFAULT_PC_PORT
import dev.rakshit.focuslock.core.Reach
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The one address list, which two parts of the app now share.
 *
 * It was two copies for about ten minutes, which is long enough: the PC tab
 * asks what the PC is doing and the service tells it to stop, and two lists
 * would eventually disagree about which paths exist.
 */
class PcLinkTest {

    @Test
    fun `the cable is tried first`() {
        val found = Pairing(token = "t", host = "192.168.1.28", port = 46337).endpoints()
        assertEquals(Reach.USB, found.first().how)
        assertEquals(DEFAULT_PC_PORT, found.first().port)
    }

    @Test
    fun `the saved address is tried as well`() {
        val found = Pairing(token = "t", host = "192.168.1.28", port = 46337).endpoints()
        assertTrue(found.any { it.how == Reach.SAVED && it.host == "192.168.1.28" })
    }

    @Test
    fun `the relay is the last thing tried and only when there is one`() {
        val near = Pairing(token = "t", host = "192.168.1.28", port = 46337)
        assertTrue(near.endpoints().none { it.how == Reach.CLOUD })

        val far = near.copy(relay = "https://relay.example.com/relay/pc")
        val found = far.endpoints()
        assertEquals(Reach.CLOUD, found.last().how)
        assertEquals("https://relay.example.com:443/relay/pc", found.last().baseUrl)
        // And it did not take the place of anything that was already there.
        assertEquals(found.size, near.endpoints().size + 1)
    }

    @Test
    fun `a relay that is not https is no relay at all`() {
        // The pairing token travels on this one. A phone that quietly raced
        // it in the clear would look exactly like one with no relay set, so
        // it has none, and the field refuses to save it in the first place.
        val far = Pairing(token = "t", relay = "http://relay.example.com/relay/pc")
        assertTrue(far.endpoints().none { it.how == Reach.CLOUD })
    }

    @Test
    fun `a pairing with nothing but a relay still has one way through`() {
        // No address was ever saved and nothing is on this network. This is
        // the case the rung exists for.
        val found = Pairing(token = "t", relay = "https://relay.example.com/relay/pc").endpoints()
        assertEquals(listOf(Reach.USB, Reach.CLOUD), found.map { it.how })
    }

    @Test
    fun `a pairing with no address still has the cable to try`() {
        // The reason this is not "no address, nothing to do". A port
        // forwarded over USB answers on this phone's own loopback, so a PC
        // that has never been found on wifi is still reachable, and on a
        // train it is the only thing that is.
        val found = Pairing(token = "t").endpoints()
        assertEquals(listOf(Reach.USB), found.map { it.how })
    }
}
