package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ACCOUNT_KEY
import dev.rakshit.focuslock.core.ACCOUNT_PROJECT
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

    /** The email on the account, or null if the token is no good. */
    suspend fun emailOf(access: String): String? = withContext(Dispatchers.IO) {
        val said = call("GET", "/auth/v1/user", access, null) ?: return@withContext null
        JSONObject(said).optString("email").takeIf { it.isNotBlank() }
    }

    /** A renewed session, or null if the refresh token is spent. */
    suspend fun renew(refresh: String, now: Long): Session? = withContext(Dispatchers.IO) {
        val asked = JSONObject().put("refresh_token", refresh).toString()
        val said = call("POST", "/auth/v1/token?grant_type=refresh_token", null, asked)
            ?: return@withContext null
        val got = JSONObject(said)
        val access = got.optString("access_token")
        if (access.isBlank()) return@withContext null
        Session(
            access = access,
            // A project may hand back a new refresh token or keep the old
            // one. Dropping the old one when it does not is how an account
            // signs itself out an hour later for no visible reason.
            refresh = got.optString("refresh_token").takeIf { it.isNotBlank() } ?: refresh,
            until = now + (got.optLong("expires_in", 3600L) * 1000L),
        )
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

    private fun call(method: String, path: String, access: String?, body: String?): String? =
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
                    if (responseCode !in 200..299) null
                    else inputStream.bufferedReader().use { it.readText() }
                } finally {
                    disconnect()
                }
            }
        } catch (error: Exception) {
            null
        }
}
