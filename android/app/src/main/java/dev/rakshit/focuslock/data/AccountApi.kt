package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ACCOUNT_KEY
import dev.rakshit.focuslock.core.ACCOUNT_PROJECT
import dev.rakshit.focuslock.core.BillingRow
import dev.rakshit.focuslock.core.Plan
import dev.rakshit.focuslock.core.Started
import dev.rakshit.focuslock.core.Renewal
import dev.rakshit.focuslock.core.Session
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * The three calls an account needs, and no library to make them.
 *
 * Who you are, renew this, and sign out. Everything that decides anything
 * is in core/Account.kt; this reaches the network and parses, and returns
 * null for every kind of failure because the screen does the same thing
 * with all of them: say it could not reach the account.
 */
object AccountApi {

    private const val TIMEOUT_MS = 10_000

    /** The email on the account, or null if it could not be had. */
    suspend fun emailOf(access: String): String? = withContext(Dispatchers.IO) {
        val said = call("GET", "/auth/v1/user", access, null).body ?: return@withContext null
        JSONObject(said).optString("email").takeIf { it.isNotBlank() }
    }

    /**
     * Renew a session, and say which of the three things happened.
     *
     * The caller has to tell a spent token from an unreachable project,
     * because one means sign out and the other means wait. This used to
     * return null for both, so a lost network looked exactly like a
     * revoked account, and with the sign in screen in front of the app
     * that is the difference between a stale token and being locked out
     * of your own timer on a train.
     */
    suspend fun renew(refresh: String, now: Long): Renewal = withContext(Dispatchers.IO) {
        val asked = JSONObject().put("refresh_token", refresh).toString()
        val answer = call("POST", "/auth/v1/token?grant_type=refresh_token", null, asked)
        if (!answer.reached) return@withContext Renewal.Unreachable
        // A 5xx is the project having a bad minute, not a verdict on the token.
        if (answer.status >= 500) return@withContext Renewal.Unreachable
        val said = answer.body ?: return@withContext Renewal.Spent
        val got = JSONObject(said)
        val access = got.optString("access_token")
        if (access.isBlank()) return@withContext Renewal.Spent
        Renewal.Renewed(Session(
            access = access,
            // A project may hand back a new refresh token or keep the old
            // one. Dropping the old one when it does not is how an account
            // signs itself out an hour later for no visible reason.
            refresh = got.optString("refresh_token").takeIf { it.isNotBlank() } ?: refresh,
            until = now + (got.optLong("expires_in", 3600L) * 1000L),
        ))
    }

    /**
     * What the database says about this account's billing.
     *
     * One call to a function that answers only about whoever is asking.
     * The phone does not work out entitlement from a status and a date:
     * that rule is in the database, the relay asks it too, and a second
     * copy here is a second copy to disagree with.
     *
     * Null means it could not be asked, which is not the same as having
     * no subscription and must not be shown as one.
     */
    suspend fun billing(access: String): BillingRow? = withContext(Dispatchers.IO) {
        val answer = call("POST", "/rest/v1/rpc/my_billing", access, "{}")
        if (!answer.reached || answer.status !in 200..299) return@withContext null
        val rows = JSONArray(answer.body ?: "[]")
        // No row is what an account that has never subscribed looks
        // like, and it means exactly what "none" means.
        if (rows.length() == 0) return@withContext BillingRow(status = "none")
        val row = rows.getJSONObject(0)
        BillingRow(
            status = row.optString("status", "none"),
            planCode = row.optString("plan_code", ""),
            currentPeriodEnd = whenOf(row, "current_period_end"),
            cancelAtPeriodEnd = row.optBoolean("cancel_at_period_end", false),
            graceUntil = whenOf(row, "grace_until"),
            entitled = row.optBoolean("entitled", false),
        )
    }

    /**
     * The plans on sale, so a price is never typed into a screen.
     *
     * A list, not one row. The moment a second term existed, a lookup
     * that took the first row started quietly hiding the other one, and
     * nothing would have said so.
     */
    suspend fun plans(access: String): List<Plan> = withContext(Dispatchers.IO) {
        val answer = call(
            "GET",
            "/rest/v1/plans?select=code,name,minor_units,currency,period" +
                "&active=is.true&order=sort.asc",
            access, null,
        )
        if (!answer.reached || answer.status !in 200..299) return@withContext emptyList()
        val rows = JSONArray(answer.body ?: "[]")
        (0 until rows.length()).map { at ->
            val row = rows.getJSONObject(at)
            Plan(
                code = row.optString("code"),
                minorUnits = row.optInt("minor_units"),
                currency = row.optString("currency"),
                period = row.optString("period"),
            )
        }
    }

    /**
     * Ask the relay to start a subscription, and get back a link to pay.
     *
     * Returns the link, or the trouble to show. The account id is not
     * sent: the relay works it out from the token, because a caller who
     * could name the owner could buy a subscription for somebody else,
     * or attach their own payment to another account, and this phone is
     * a caller like any other.
     */
    suspend fun startCheckout(access: String, planCode: String): Started =
        withContext(Dispatchers.IO) {
            val answer = call(
                "POST", "/functions/v1/billing/checkout", access,
                JSONObject().put("plan", planCode).toString(),
            )
            if (!answer.reached) {
                return@withContext Started(
                    trouble = "Could not reach the payment service. Nothing has been charged.",
                )
            }
            val said = try {
                JSONObject(answer.body ?: "{}")
            } catch (error: Exception) {
                JSONObject()
            }
            val url = said.optString("url")
            if (answer.status in 200..299 && url.isNotBlank()) {
                return@withContext Started(url = url)
            }
            // The relay passes the processor's own sentence through,
            // which tells somebody what to do in a way a status code
            // never does.
            Started(
                trouble = said.optString("error").ifBlank {
                    "That could not be started. Nothing has been charged."
                },
            )
        }

    /**
     * Ask the relay to cancel, at the end of what was paid for.
     *
     * Returns the trouble to show, or empty when it stopped. The
     * subscription is never named from here: the relay finds it from
     * the token, because a caller who could name a subscription could
     * cancel somebody else's.
     */
    suspend fun stopSubscription(access: String): String = withContext(Dispatchers.IO) {
        val answer = call("POST", "/functions/v1/billing/cancel", access, "{}")
        if (!answer.reached) {
            return@withContext "Could not reach the payment service. Nothing has changed."
        }
        if (answer.status in 200..299) return@withContext ""
        val said = try {
            JSONObject(answer.body ?: "{}")
        } catch (error: Exception) {
            JSONObject()
        }
        said.optString("error").ifBlank {
            "That could not be cancelled. Nothing has changed."
        }
    }

    /**
     * An ISO timestamp from PostgREST, in milliseconds, or null.
     *
     * Null stays null rather than becoming the epoch: a zero here reads
     * as 1970, which is long expired, which is the opposite of the open
     * ended subscription it actually means.
     */
    private fun whenOf(row: JSONObject, name: String): Long? {
        val said = row.optString(name, "")
        if (said.isBlank() || said == "null") return null
        return try {
            java.time.Instant.parse(
                if (said.endsWith("Z") || said.contains("+")) said else said + "Z",
            ).toEpochMilli()
        } catch (error: Exception) {
            null
        }
    }

    /**
     * Tells the project to forget this session.
     *
     * Best effort on purpose. The phone has already forgotten it by the
     * time this runs, and that is what the button promised.
     */
    suspend fun signOut(access: String) {
        withContext(Dispatchers.IO) { call("POST", "/auth/v1/logout", access, "") }
    }

    /** Whether anything answered, with what status, and what it said. */
    data class Answer(val reached: Boolean, val status: Int, val body: String?)

    private fun call(method: String, path: String, access: String?, body: String?): Answer =
        try {
            val link = URL(ACCOUNT_PROJECT + path)
            (link.openConnection() as HttpURLConnection).run {
                requestMethod = method
                connectTimeout = TIMEOUT_MS
                readTimeout = TIMEOUT_MS
                setRequestProperty("apikey", ACCOUNT_KEY)
                if (access != null) setRequestProperty("Authorization", "Bearer $access")
                if (body != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                    outputStream.use { it.write(body.toByteArray()) }
                }
                try {
                    // It answered, so the status is a verdict even when
                    // there is no body worth reading.
                    if (responseCode !in 200..299) Answer(true, responseCode, null)
                    else Answer(true, responseCode, inputStream.bufferedReader().use { it.readText() })
                } finally {
                    disconnect()
                }
            }
        } catch (error: Exception) {
            Answer(false, 0, null)
        }
}
