package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ApiResult
import dev.rakshit.focuslock.core.PairResult
import dev.rakshit.focuslock.core.readPairResponse
import org.json.JSONObject
import dev.rakshit.focuslock.core.Endpoint
import dev.rakshit.focuslock.core.Reach
import dev.rakshit.focuslock.core.Day
import dev.rakshit.focuslock.core.FocusSettings
import dev.rakshit.focuslock.core.HistoryReport
import dev.rakshit.focuslock.core.parseHistoryReport
import dev.rakshit.focuslock.core.effortClaimBody
import dev.rakshit.focuslock.core.readSessionResponse
import dev.rakshit.focuslock.core.startRequestBody
import java.io.IOException
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Talking to the PC's session API.
 *
 * HttpURLConnection rather than a library, because the whole protocol is two
 * requests and the app otherwise has no networking dependency at all. What a
 * reply means lives in core/Sync.kt as a pure function; this only moves bytes.
 *
 * Timeouts are short on purpose. The PC is on the same wifi or it is not, and
 * a phone waiting thirty seconds to find out has already made the user think
 * the app is broken.
 */
class FocusApi(
    /**
     * Everything before the PC's own paths: scheme, authority, and whatever
     * prefix the way in needs. [Endpoint.baseUrl] builds it, which is where
     * the bracketing of an IPv6 literal lives and where the one rung that
     * leaves the building becomes https. This used to take a host and a port
     * and build the URL again, which meant two places knew how, and only one
     * of them could be taught about the relay.
     */
    private val base: String,
    private val token: String,
    private val connectTimeoutMs: Int = 2_000,
    private val readTimeoutMs: Int = 3_000,
) {

    private fun url(path: String): URL = URL("$base$path")

    private fun open(path: String, method: String): HttpURLConnection =
        (url(path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
            instanceFollowRedirects = false
            setRequestProperty(TOKEN_HEADER, token)
            setRequestProperty("Accept", "application/json")
        }

    private fun HttpURLConnection.readBody(): String =
        try {
            (if (responseCode in 200..299) inputStream else errorStream)
                ?.bufferedReader()?.use { it.readText() }.orEmpty()
        } catch (error: IOException) {
            ""
        }

    /** The PC's session, or what went wrong trying to ask. */
    /**
     * Offers a code and takes the token if the PC accepts it.
     *
     * No token on this one, which is the whole point: it is the request a
     * phone makes before it has one. What stands in for it is at the other
     * end, in core/pairing.py.
     */
    suspend fun pair(code: String, name: String = ""): PairResult = withContext(Dispatchers.IO) {
        val connection = try {
            open("/pair", "POST")
        } catch (error: Exception) {
            return@withContext PairResult.Failed(describe(error))
        }
        try {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            connection.outputStream.use {
                it.write(
                    JSONObject().put("code", code).put("name", name)
                        .toString().toByteArray(),
                )
            }
            readPairResponse(connection.responseCode, connection.readBody())
        } catch (error: Exception) {
            PairResult.Failed(describe(error))
        } finally {
            connection.disconnect()
        }
    }

    suspend fun session(): ApiResult = withContext(Dispatchers.IO) {
        val connection = try {
            open("/session", "GET")
        } catch (error: Exception) {
            return@withContext ApiResult.Failed(describe(error))
        }
        try {
            readSessionResponse(connection.responseCode, connection.readBody())
        } catch (error: Exception) {
            ApiResult.Failed(describe(error))
        } finally {
            connection.disconnect()
        }
    }

    /**
     * The PC's day by day chart, or null.
     *
     * Null covers every way this can fail and does so on purpose. The screen
     * that asks has this phone's own records to fall back on, and "the laptop
     * is asleep", "the laptop is an older build with no such endpoint" and
     * "nothing has been reported yet" all want the same answer from here: use
     * what you have. The 404 the daemon returns when it holds no chart is
     * therefore not an error worth distinguishing.
     *
     * It is a request of its own rather than a field on the session, because
     * the session is polled every five seconds to follow the laptop's tabs
     * and thirty days of figures have no business on that poll.
     */
    suspend fun history(nowWallMs: Long): HistoryReport? = withContext(Dispatchers.IO) {
        val connection = try {
            open("/history", "GET")
        } catch (error: Exception) {
            return@withContext null
        }
        try {
            if (connection.responseCode !in 200..299) return@withContext null
            parseHistoryReport(connection.readBody(), nowWallMs)
        } catch (error: Exception) {
            null
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Offers this phone's session to the PC.
     *
     * The start time goes with it, so the PC joins the session already under
     * way instead of beginning the plan again: the few seconds this request
     * takes used to be enough to see the timer jump back to zero. The reply
     * still carries the session as the PC recorded it and the caller is still
     * expected to adopt it, because the PC has the last word on the one case
     * it refuses to take as given, a start time in the future.
     */
    suspend fun startSession(
        settings: FocusSettings,
        startWallMs: Long,
        task: String,
        blocking: Collection<String>,
        day: Day = Day(),
    ): ApiResult = withContext(Dispatchers.IO) {
        val body = startRequestBody(settings, startWallMs, task, blocking, day).toByteArray()
        val connection = try {
            open("/session", "POST").apply {
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                setFixedLengthStreamingMode(body.size)
            }
        } catch (error: Exception) {
            return@withContext ApiResult.Failed(describe(error))
        }
        try {
            connection.outputStream.use { it.write(body) }
            readSessionResponse(connection.responseCode, connection.readBody())
        } catch (error: Exception) {
            ApiResult.Failed(describe(error))
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Asks the PC to end its session.
     *
     * The reply is a session payload saying there is no session, so it reads
     * with the same parser a GET uses: an Ok here is the PC confirming it
     * has nothing running, which is exactly what was asked for.
     *
     * For most of this project's life the PC had no such verb, deliberately,
     * so that ending early stayed behind sudo. It has one now because the
     * phone's End session button could not work without it: it ended the
     * phone's own copy, the PC never heard, and the next poll adopted the
     * still running session straight back.
     */
    suspend fun endSession(): ApiResult = withContext(Dispatchers.IO) {
        val connection = try {
            open("/session", "DELETE")
        } catch (error: Exception) {
            return@withContext ApiResult.Failed(describe(error))
        }
        try {
            readSessionResponse(connection.responseCode, connection.readBody())
        } catch (error: Exception) {
            ApiResult.Failed(describe(error))
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Tells the PC how much of this session this phone has watched you work.
     *
     * True only when the daemon took it. False covers every way it can come
     * to nothing, and the caller treats them all alike on purpose: the claim
     * is cumulative, so the next one says the same total and nothing is
     * lost by a request that failed. There is no retry here for that reason.
     *
     * A boolean rather than a session payload, because the reply says
     * nothing this phone does not already know. What the claim is worth is
     * decided on the laptop, against a span it timed itself, and the phone
     * learns the result on the next poll like any other reader.
     */
    suspend fun claimEffort(
        sessionStartWallMs: Long,
        workedMs: Long,
    ): Boolean = withContext(Dispatchers.IO) {
        val body = effortClaimBody(sessionStartWallMs, workedMs).toByteArray()
        val connection = try {
            open("/progress", "POST").apply {
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                setFixedLengthStreamingMode(body.size)
            }
        } catch (error: Exception) {
            return@withContext false
        }
        try {
            connection.outputStream.use { it.write(body) }
            connection.responseCode in 200..299
        } catch (error: Exception) {
            false
        } finally {
            connection.disconnect()
        }
    }

    /** Whether something at this address is a Focus daemon, without a token. */
    suspend fun reachable(): Boolean = withContext(Dispatchers.IO) {
        val connection = try {
            open("/health", "GET")
        } catch (error: Exception) {
            return@withContext false
        }
        try {
            connection.responseCode == 200 && connection.readBody().contains("\"focus\"")
        } catch (error: Exception) {
            false
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        const val TOKEN_HEADER = "X-Focus-Token"
        const val DEFAULT_PORT = 46337

        /**
         * A reason fit to show someone.
         *
         * Exception class names and stack traces say nothing useful to the
         * person holding the phone, and the common failures here all have a
         * plain description.
         */
        fun describe(error: Throwable): String = when (error) {
            is java.net.SocketTimeoutException -> "the PC did not answer in time"
            is java.net.ConnectException -> "nothing answered at that address"
            is java.net.UnknownHostException -> "that address could not be found"
            is java.net.NoRouteToHostException -> "no route to the PC; is it on the same wifi?"
            is SecurityException ->
                "the app is not allowed on the local network yet"
            else -> error.message?.takeIf { it.isNotBlank() } ?: error::class.java.simpleName
        }

        fun of(address: InetAddress, port: Int, token: String): FocusApi =
            FocusApi(
                Endpoint(address.hostAddress ?: address.hostName, port, Reach.SAVED).baseUrl,
                token,
            )
    }
}
