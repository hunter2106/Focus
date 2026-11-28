package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ApiResult
import dev.rakshit.focuslock.core.DEFAULT_PC_PORT
import dev.rakshit.focuslock.core.Endpoint
import dev.rakshit.focuslock.core.candidates
import dev.rakshit.focuslock.core.raceToReach

/**
 * Doing one thing to the PC, over whichever path answers first.
 *
 * This exists because two different parts of the app now have to reach the
 * PC: the PC tab, which asks what it is doing, and the service, which tells
 * it to stop when you end a session here. Each had its own copy of the
 * address list for about ten minutes, which is exactly the shape of mistake
 * that ends with the two disagreeing about which paths exist; and the one
 * that gets forgotten is always the cable, which is the only path that works
 * with no network at all.
 */

/**
 * Every way to reach the PC for this pairing, best first.
 *
 * The cable is in the list whether or not the PC has ever been found on
 * wifi, because a port forwarded to this phone answers on its own loopback.
 * Leaving it out unless an address was saved would make the one path that
 * always works the one path that is never tried.
 */
fun Pairing.endpoints(): List<Endpoint> = candidates(
    usbPort = DEFAULT_PC_PORT,
    savedHost = host,
    savedPort = port,
)

/**
 * Asks the PC to end its session. True when it answered and now has none.
 *
 * False covers a PC that could not be reached, one that refused the token,
 * and nothing to try, and the caller has to care about the difference
 * between that and success. A phone that ends a session here while the PC
 * never hears about it will find that session still running on the next
 * poll and adopt it straight back, which is the whole bug this was built to
 * fix. So a false answer is worth telling the user about rather than
 * letting the button look as though it worked.
 */
suspend fun endOnPc(pairing: Pairing): Boolean {
    if (!pairing.isPaired) return false
    val endpoints = pairing.endpoints()
    if (endpoints.isEmpty()) return false
    val reached = raceToReach(endpoints) { endpoint ->
        FocusApi(endpoint.host, endpoint.port, pairing.token).endSession()
    } ?: return false
    // Ok and nothing else. The PC answers a DELETE with a session payload
    // saying there is no session, so an Ok is it confirming that it has
    // nothing running, which is the whole of what was asked. Unauthorised is
    // an answer too, and not this one.
    return reached.result is ApiResult.Ok
}
