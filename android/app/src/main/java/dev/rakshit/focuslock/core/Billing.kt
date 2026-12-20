package dev.rakshit.focuslock.core

/**
 * What the billing screen says, as arithmetic.
 *
 * The same seven statuses the database can hold, turned into the words
 * and the buttons for each one. None of it needs Android, a network or
 * a clock it was not handed, so none of it is inside a composable where
 * the only way to check it is to buy a subscription and look.
 *
 * One thing is deliberately absent: any opinion about whether somebody
 * is entitled. That is [BillingRow.entitled], which came from the
 * database, which is also what the relay asks. A second copy of that
 * rule here would be a second copy to disagree with, and the day they
 * disagree somebody is locked out of something they paid for.
 */

/** The plan on sale, read from the database rather than typed in. */
data class Plan(
    val code: String,
    val minorUnits: Int,
    val currency: String,
    val period: String,
)

/** A checkout that was asked for: exactly one field is filled. */
data class Started(
    val url: String = "",
    val trouble: String = "",
)

/**
 * What a longer term saves, as a whole percent, worked out rather than
 * written down.
 *
 * A discount typed beside a price is a claim that stops being true the
 * first time either figure changes, and nothing errors when it does.
 * Zero means there is nothing worth saying, which is also the answer
 * when the shorter term is missing or free.
 */
fun saving(plan: Plan, among: List<Plan>): Int {
    if (plan.period != "year") return 0
    val monthly = among.firstOrNull { it.period == "month" } ?: return 0
    if (monthly.minorUnits <= 0) return 0
    val full = monthly.minorUnits * 12
    if (full <= plan.minorUnits) return 0
    return Math.round((1 - plan.minorUnits.toDouble() / full) * 100).toInt()
}

/** What `my_billing()` returned, or null when there is no row at all. */
data class BillingRow(
    val status: String,
    val planCode: String = "",
    /** Milliseconds, or null for an open ended subscription. */
    val currentPeriodEnd: Long? = null,
    val cancelAtPeriodEnd: Boolean = false,
    val graceUntil: Long? = null,
    /** The database's answer, never worked out again here. */
    val entitled: Boolean = false,
)

/** What to put on the screen. */
data class BillingShown(
    val head: String,
    val line: String,
    val canSubscribe: Boolean,
    /**
     * Whether there is anything left to cancel. Mirrors mayStop() in
     * cloud/functions/billing/cancel.ts, and a test holds them to each
     * other: a button that offers to cancel something already
     * cancelled is a button that can only produce an error.
     */
    val canStop: Boolean,
    val showPrice: Boolean,
)

/**
 * The price, from minor units.
 *
 * Divided by a hundred here and nowhere else: the database stores 9900,
 * and every other place that wanted to show it would do its own
 * division and one of them would get it wrong.
 */
fun money(minorUnits: Int, currency: String): String {
    val symbol = when (currency.uppercase()) {
        "INR" -> "₹"
        "USD" -> "$"
        "EUR" -> "€"
        "GBP" -> "£"
        else -> "$currency "
    }
    val whole = minorUnits / 100
    val part = minorUnits % 100
    return if (part == 0) "$symbol$whole" else "$symbol$whole.%02d".format(part)
}

/** "a month" or "a year", for the line under the price. */
fun per(period: String): String = if (period == "year") "a year" else "a month"

/**
 * What the screen shows for a billing row.
 *
 * [onThe] turns a timestamp into words, and is passed in rather than
 * reached for, so a test can read the dates without a locale deciding
 * what the assertion should be.
 */
fun describeBilling(row: BillingRow?, onThe: (Long) -> String): BillingShown {
    if (row == null || row.status == "none") {
        return BillingShown(
            head = "Off",
            line = "No subscription. Everything on your own network still works.",
            canSubscribe = true, canStop = false, showPrice = true,
        )
    }
    val ends = row.currentPeriodEnd?.let(onThe)

    // Set to stop, whatever the status says.
    //
    // Checked once, here, rather than inside each status: the processor
    // reports a cancelled-at-cycle-end subscription as active with a
    // flag raised, and the same flag can arrive on a trial or on a
    // failed payment. Asking per status left three of them telling
    // somebody they renew on the day they stop, and offering a cancel
    // the relay then refused.
    if (row.cancelAtPeriodEnd) {
        return BillingShown(
            head = if (row.entitled) "On, ending" else "Off",
            line = if (row.entitled) {
                ends?.let { "Cancelled. It keeps working until $it." }
                    ?: "Cancelled. It keeps working until the end of this period."
            } else {
                "Cancelled. Everything on your own network still works."
            },
            canSubscribe = !row.entitled, canStop = false, showPrice = !row.entitled,
        )
    }

    return when (row.status) {
        "trialing" -> BillingShown(
            head = "On, on trial",
            line = ends?.let { "Your trial runs until $it." } ?: "Your trial is running.",
            canSubscribe = false, canStop = true, showPrice = false,
        )
        "active" -> BillingShown(
            head = "On",
            line = ends?.let { "Renews on $it." }
                ?: "Your phone can reach your PC from anywhere.",
            canSubscribe = false, canStop = true, showPrice = false,
        )
        // Still working, saying why, and saying until when. A bare
        // "payment failed" leaves somebody guessing how long they have,
        // which is the one thing they actually want to know.
        "past_due" -> BillingShown(
            head = "On, payment failed",
            line = if (row.entitled) {
                val until = row.graceUntil?.let(onThe)
                "The last payment did not go through. The relay keeps working" +
                    (until?.let { " until $it" } ?: "") + " while that is sorted out."
            } else {
                "The last payment did not go through and the relay has stopped."
            },
            canSubscribe = false, canStop = true, showPrice = false,
        )
        "paused" -> BillingShown(
            head = "Paused",
            line = ends?.let { "Paused. What you have paid for runs until $it." } ?: "Paused.",
            canSubscribe = false, canStop = true, showPrice = false,
        )
        // Nothing left to stop. The processor is explicit about this:
        // "Once cancelled, you cannot renew or reactivate it."
        "cancelled" -> BillingShown(
            head = if (row.entitled) "On, ending" else "Off",
            line = if (row.entitled && ends != null) {
                "Cancelled. It keeps working until $ends."
            } else {
                "Cancelled. Everything on your own network still works."
            },
            canSubscribe = false, canStop = false, showPrice = false,
        )
        else -> BillingShown(
            head = "Off",
            line = "That subscription has run out. Everything on your own network still works.",
            canSubscribe = true, canStop = false, showPrice = true,
        )
    }
}
