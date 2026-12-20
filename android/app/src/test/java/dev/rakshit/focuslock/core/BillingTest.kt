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
        assertFalse(got.canStop)
        assertTrue(got.showPrice)
    }

    @Test
    fun `an active subscription says when it renews`() {
        val got = shown("active")
        assertEquals("On", got.head)
        assertTrue(got.line.contains("Renews on"))
        assertFalse("it offered to sell something already owned", got.canSubscribe)
        assertTrue(got.canStop)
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

    // ------------------------------------------------- the saving

    private fun plan(minor: Int, period: String) =
        Plan("relay-$period", minor, "INR", period)

    /**
     * Figures other than the real ones on purpose: with ₹99 and ₹999 a
     * hardcoded 16 and a derived one agree, and the test proves nothing.
     */
    @Test
    fun `the saving is worked out from both prices`() {
        val monthly = plan(20_000, "month")   // ₹200 a month, ₹2400 a year
        val yearly = plan(120_000, "year")    // ₹1200, which is half
        assertEquals(50, saving(yearly, listOf(monthly, yearly)))
    }

    @Test
    fun `a different pair gives a different answer`() {
        val monthly = plan(10_000, "month")   // ₹1200 a year
        val yearly = plan(90_000, "year")     // ₹900, so a quarter off
        assertEquals(25, saving(yearly, listOf(monthly, yearly)))
    }

    @Test
    fun `the shorter term never claims a saving over itself`() {
        val monthly = plan(20_000, "month")
        assertEquals(0, saving(monthly, listOf(monthly)))
    }

    @Test
    fun `a yearly term that saves nothing says nothing`() {
        val monthly = plan(10_000, "month")
        assertEquals(0, saving(plan(130_000, "year"), listOf(monthly, plan(130_000, "year"))))
        assertEquals(0, saving(plan(120_000, "year"), listOf(monthly, plan(120_000, "year"))))
    }

    @Test
    fun `no monthly term to compare against is not a crash`() {
        val yearly = plan(99_900, "year")
        assertEquals(0, saving(yearly, listOf(yearly)))
        assertEquals(0, saving(yearly, emptyList()))
    }

    @Test
    fun `a free monthly term is not divided by`() {
        assertEquals(0, saving(plan(99_900, "year"), listOf(plan(0, "month"), plan(99_900, "year"))))
    }

    /**
     * The three screens must agree. The page works this out in
     * JavaScript, the window in Python and this in Kotlin, and the one
     * thing that would not show up until somebody complained is them
     * disagreeing by a percent.
     */
    @Test
    fun `all three screens work the saving out the same way`() {
        val source = File(repoRoot(), "desktop/focus/core/billing.py").readText()
        val page = File(repoRoot(), "docs/index.html").readText()
        for (place in listOf(source, page)) {
            assertTrue("a screen writes a discount down instead of deriving it",
                place.contains("* 12"))
        }
        // And the real pair lands on the same whole number everywhere.
        assertEquals(16, saving(plan(99_900, "year"),
            listOf(plan(9_900, "month"), plan(99_900, "year"))))
    }

    // --------------------------------------- set to stop

    private fun stopping(status: String, entitled: Boolean = true) = describeBilling(
        BillingRow(
            status = status, currentPeriodEnd = 1_900_000_000_000L,
            cancelAtPeriodEnd = true, entitled = entitled,
        ),
        onThe,
    )

    @Test
    fun `a subscription set to stop never says it renews`() {
        // The processor reports a cancelled-at-cycle-end subscription
        // as active with a flag raised. Reading only the status tells
        // somebody they renew on the very day they stop.
        val got = stopping("active")
        assertFalse("it says somebody renews on the day they stop",
            got.line.contains("Renews"))
        assertTrue(got.line.contains("keeps working until"))
        assertEquals("On, ending", got.head)
    }

    @Test
    fun `the flag is read whatever status it arrives on`() {
        // It can land on a trial or on a failed payment too, and asking
        // per status left those telling somebody the wrong thing.
        for (status in listOf("active", "trialing", "past_due", "paused")) {
            val got = stopping(status)
            assertFalse("$status set to stop offers a second cancel", got.canStop)
            assertFalse("$status set to stop is sold another", got.canSubscribe)
            assertTrue("$status set to stop does not say what is kept",
                got.line.contains("keeps working until"))
        }
    }

    @Test
    fun `a subscription that stopped and ran out can be bought again`() {
        val got = stopping("active", entitled = false)
        assertEquals("Off", got.head)
        assertTrue("there is no way back after it ends", got.canSubscribe)
        assertTrue(got.showPrice)
        assertFalse(got.canStop)
    }

    /**
     * canStop here and mayStop() in cloud/functions/billing/cancel.ts
     * decide the same thing in two languages. A button that offers a
     * cancel the relay refuses can only produce an error, and the only
     * way anybody finds out is by pressing it on their own
     * subscription.
     */
    @Test
    fun `stopping agrees with the relay`() {
        val cancel = File(repoRoot(), "cloud/functions/billing/cancel.ts").readText()
        val listed = cancel.substringAfter("ALREADY_OVER = [").substringBefore("]")
        val over = listed.split(",").map { it.trim().trim('"', '\'') }.filter { it.isNotEmpty() }
        assertTrue("ALREADY_OVER could not be read from cancel.ts", over.isNotEmpty())
        for (status in over) {
            assertFalse("$status is offered a cancel the relay refuses", shown(status).canStop)
        }
        assertTrue("the relay no longer refuses by the flag",
            cancel.contains("holding.cancel_at_period_end"))
    }

    @Test
    fun `nothing is both buyable and stoppable`() {
        val table = JSONObject(
            File(repoRoot(), "cloud/functions/billing/states.json").readText(),
        )
        val ours = table.getJSONArray("ours")
        for (i in 0 until ours.length()) {
            val status = ours.getString(i)
            for (flag in listOf(false, true)) {
                val got = describeBilling(
                    BillingRow(
                        status = status, currentPeriodEnd = 1_900_000_000_000L,
                        cancelAtPeriodEnd = flag, entitled = true,
                    ),
                    onThe,
                )
                assertFalse(
                    "$status is offered a subscription and a cancellation at once",
                    got.canSubscribe && got.canStop,
                )
            }
        }
    }
}
