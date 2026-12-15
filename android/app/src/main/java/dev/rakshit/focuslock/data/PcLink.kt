package dev.rakshit.focuslock.data

import dev.rakshit.focuslock.core.ApiResult
import dev.rakshit.focuslock.core.DEFAULT_PC_PORT
import dev.rakshit.focuslock.core.Endpoint
import dev.rakshit.focuslock.core.HistoryReport
import dev.rakshit.focuslock.core.candidates
import dev.rakshit.focuslock.core.raceToAnswer
import dev.rakshit.focuslock.core.raceToReach
import dev.rakshit.focuslock.core.relayToAdopt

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
    cloud = relay,
)

/**
 * Takes the PC's word for where its rendezvous is.
 *
 * One function rather than the same three lines at each place that asks the
 * PC what it is doing, because the two callers would otherwise be free to
 * disagree about when the address is adopted, and the one that got it wrong
 * would be the one running in the background where nobody is looking.
 *
 * [relayToAdopt] holds the rule and has the tests; this is the write.
 */
suspend fun adoptRelay(store: FocusStore, pairing: Pairing, result: ApiResult?) {
    val said = (result as? ApiResult.Ok)?.relay ?: return
    relayToAdopt(said, pairing.relay)?.let { store.setRelay(it) }
}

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
        FocusApi(endpoint.baseUrl, pairing.token).endSession()
    } ?: return false
    // Ok and nothing else. The PC answers a DELETE with a session payload
    // saying there is no session, so an Ok is it confirming that it has
    // nothing running, which is the whole of what was asked. Unauthorised is
    // an answer too, and not this one.
    return reached.result is ApiResult.Ok
}

/**
 * The last few weeks as the PC has them, or null.
 *
 * Null covers every way this can come to nothing: not paired, no address to
 * try, nothing answering, a token the PC refused, and a PC whose own copy has
 * gone stale (it answers 404 rather than handing over month old bars). The
 * caller is expected to draw this phone's own records instead, which is what
 * chartToDraw is for, so one null is as good as another here.
 *
 * Raced over every address like everything else. The chart is the one thing
 * you might open with the laptop asleep and the cable in, and a sequential
 * walk down the saved wifi address would spend the whole connect timeout
 * before trying it.
 */
suspend fun historyFromPc(pairing: Pairing, nowWallMs: Long): HistoryReport? {
    if (!pairing.isPaired) return null
    val endpoints = pairing.endpoints()
    if (endpoints.isEmpty()) return null
    return raceToAnswer(endpoints, { it != null }) { endpoint ->
        FocusApi(endpoint.baseUrl, pairing.token).history(nowWallMs)
    }?.value
}

/**
 * Tells the PC what this phone has watched you work. True when it took it.
 *
 * This is the request that makes "either device counts" true rather than a
 * promise. Without it the laptop credits only what its own reporter saw, so
 * an afternoon of reading on the phone with the laptop idle earned nothing
 * there, and the two devices sat in different phases until one of them was
 * restarted.
 *
 * Raced over every address like everything else, and the cable matters here
 * more than anywhere: the phone on the desk with the laptop asleep on wifi
 * is exactly the case where the forwarded port is the only path that works.
 *
 * False for not paired, nothing to try, nothing answering and a refused
 * token alike. The caller is not expected to tell them apart: the claim is
 * cumulative, so the next one says the same total, and a claim that never
 * arrives costs a longer focus phase rather than a wrong one.
 */
suspend fun claimEffortOnPc(
    pairing: Pairing,
    sessionStartWallMs: Long,
    workedMs: Long,
): Boolean {
    if (!pairing.isPaired) return false
    val endpoints = pairing.endpoints()
    if (endpoints.isEmpty()) return false
    return raceToAnswer(endpoints, { it }) { endpoint ->
        FocusApi(endpoint.baseUrl, pairing.token)
            .claimEffort(sessionStartWallMs, workedMs)
    }?.value ?: false
}
