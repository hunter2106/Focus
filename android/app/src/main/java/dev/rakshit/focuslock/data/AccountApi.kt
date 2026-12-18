package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ACCOUNT_KEY
import dev.rakshit.focuslock.core.ACCOUNT_PROJECT
import dev.rakshit.focuslock.core.Renewal
import dev.rakshit.focuslock.core.Session
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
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
