package dev.rakshit.focuslock.core

import dev.rakshit.focuslock.repoRoot
import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BillingTest {

    private val onThe: (Long) -> String = { "a date" }

    private fun shown(status: String, entitled: Boolean = true,
                      ends: Long? = 1_700_000_000_000L, grace: Long? = null) =
        describeBilling(
            BillingRow(status = status, currentPeriodEnd = ends,
                       graceUntil = grace, entitled = entitled),
            onThe,
        )

    // ---- money ---------------------------------------------------------

    @Test
    fun `minor units become money and are divided in one place`() {
        assertEquals("₹99", money(9900, "INR"))
        assertEquals("₹99.50", money(9950, "INR"))
        assertEquals("$4.99", money(499, "USD"))
        assertEquals("₹0", money(0, "INR"))
    }

    @Test
    fun `a currency nobody wrote a symbol for still reads as money`() {
        assertEquals("AUD 12", money(1200, "AUD"))
    }

    @Test
    fun `a price never loses its second decimal place`() {
        // 9905 as "₹99.5" would be five paise short of the truth and
        // looks like a rounding bug to anybody reading it.
        assertEquals("₹99.05", money(9905, "INR"))
    }

    // ---- what the screen says -------------------------------------------

    @Test
    fun `no row at all reads as no subscription, not as an error`() {
        val got = describeBilling(null, onThe)
        assertEquals("Off", got.head)
        assertTrue(got.canSubscribe)
        assertFalse(got.canManage)
        assertTrue(got.showPrice)
    }

    @Test
    fun `an active subscription says when it renews`() {
        val got = shown("active")
        assertEquals("On", got.head)
        assertTrue(got.line.contains("Renews on"))
        assertFalse("it offered to sell something already owned", got.canSubscribe)
        assertTrue(got.canManage)
    }

    @Test
    fun `an open ended subscription does not claim a renewal date`() {
        assertFalse(shown("active", ends = null).line.contains("Renews"))
    }

    @Test
    fun `a failed payment says it still works and until when`() {
        val got = shown("past_due", entitled = true, grace = 1_700_000_000_000L)
        assertTrue(got.line.contains("keeps working"))
        assertTrue("it does not say when it stops", got.line.contains("until"))
    }

    @Test
    fun `a failed payment past its grace says it has stopped`() {
        val got = shown("past_due", entitled = false)
        assertTrue(got.line.contains("has stopped"))
    }

    @Test
    fun `cancelling says what is left rather than that it is over`() {
        val got = shown("cancelled", entitled = true)
        assertEquals("On, ending", got.head)
        assertTrue(got.line.contains("keeps working until"))
    }

    @Test
    fun `a cancellation that has run out says so plainly`() {
        assertEquals("Off", shown("cancelled", entitled = false).head)
    }

    @Test
    fun `paused keeps what was paid for`() {
        assertTrue(shown("paused").line.contains("runs until"))
    }

    @Test
    fun `only the states that could buy are offered the price`() {
        for (status in listOf("none", "expired")) {
            assertTrue("$status was not offered the price", shown(status).showPrice)
            assertTrue("$status cannot subscribe", shown(status).canSubscribe)
        }
        for (status in listOf("trialing", "active", "past_due", "paused", "cancelled")) {
            assertFalse("$status was shown a price it cannot act on", shown(status).showPrice)
            assertFalse("$status was offered a second subscription", shown(status).canSubscribe)
        }
    }

    @Test
    fun `nothing here decides whether somebody is entitled`() {
        // entitled comes from the database, which is also what the relay
        // asks. Worked out again here, the two can disagree, and the day
        // they do somebody loses something they paid for.
        val source = File(
            repoRoot(),
            "android/app/src/main/java/dev/rakshit/focuslock/core/Billing.kt",
        ).readText()
        val body = source.substring(source.indexOf("fun describeBilling"))
        for (guess in listOf("System.currentTimeMillis", "currentPeriodEnd >", "graceUntil >")) {
            assertFalse("the words are deciding entitlement: $guess", body.contains(guess))
        }
        assertTrue(body.contains("row.entitled"))
    }

    // ---- the halves agree ------------------------------------------------

    @Test
    fun `every status the database can hold has words here`() {
        val table = JSONObject(
            File(repoRoot(), "cloud/functions/billing/states.json").readText(),
        )
        val ours = table.getJSONArray("ours")
        for (i in 0 until ours.length()) {
            val status = ours.getString(i)
            val got = describeBilling(BillingRow(status = status, entitled = false), onThe)
            assertTrue("$status has no words", got.head.isNotBlank() && got.line.isNotBlank())
        }
    }

    @Test
    fun `the phone and the page use the same headline for each status`() {
        // Two screens describing one account should not disagree about
        // what it is called.
        val page = File(repoRoot(), "docs/index.html").readText()
        val says = JSONObject(
            page.substringAfter("\"says\": ").substringBefore(",\n  \"_says_why\""),
        )
        for (status in says.keys()) {
            val head = describeBilling(
                BillingRow(status = status, entitled = status == "cancelled"), onThe,
            ).head
            assertEquals("the phone and the page disagree about $status", says.getString(status), head)
        }
    }
}
