package dev.rakshit.focuslock.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.selects.select

/**
 * Asking every address at once and keeping the first real answer.
 *
 * The asking is injected, so this file has no sockets in it and the awkward
 * cases are tested rather than discovered: every address failing, a slow
 * address that works while a fast one refuses, and an address that answers
 * with a refusal, which is still an answer.
 *
 * Sequential attempts were the alternative and are worse in the case that
 * actually happens. A phone that has left the house still has the home
 * address saved, and connecting to it fails by timeout rather than by
 * refusal, so trying addresses one at a time costs the full timeout for each
 * one before reaching the cable that was plugged in the whole time.
 */

/** Which address answered, and what it said. */
data class Reached(val endpoint: Endpoint, val result: ApiResult)

/** Which address answered, and whatever it answered with. */
data class Got<T>(val endpoint: Endpoint, val value: T)

/**
 * Whether a result is the PC answering, as opposed to not being found.
 *
 * Unauthorised counts as an answer, which is the part worth saying out loud.
 * A refused token means the PC is right there and pairing is stale, so
 * racing on to other addresses would waste time and then report the wrong
 * problem. Conflict likewise: that is a PC with opinions, not a missing one.
 */
val ApiResult.isAnswer: Boolean get() = this !is ApiResult.Failed

/**
 * Ask them all; return the first whose answer counts, or the first attempt.
 *
 * The same race as [raceToReach] over anything, because not every ask of the
 * PC comes back as an [ApiResult]. The chart comes back as a report or as
 * null, and giving that its own copy of this would be a second place for the
 * cancellation to be got wrong.
 *
 * [answered] decides what counts. Everything else is sequencing, and it is
 * the sequencing that is worth having in one place: the losers are cancelled,
 * because a phone that has left the house is still carrying the home address
 * and that attempt is sitting on a full connect timeout.
 */
suspend fun <T> raceToAnswer(
    endpoints: List<Endpoint>,
    answered: (T) -> Boolean,
    ask: suspend (Endpoint) -> T,
): Got<T>? = coroutineScope {
    if (endpoints.isEmpty()) return@coroutineScope null

    val winner = CompletableDeferred<Got<T>>()
    val attempts = endpoints.map { endpoint ->
        async {
            val got = Got(endpoint, ask(endpoint))
            // Only the first to get here wins; complete() is false afterwards.
            if (answered(got.value)) winner.complete(got)
            got
        }
    }
    val everything = async { attempts.awaitAll() }

    val outcome = select {
        winner.onAwait { it }
        // Reached only when none of them answered, because any answer
        // completes the deferred above first.
        everything.onAwait { all -> all.first() }
    }

    // The losers are no longer interesting and may be waiting on a timeout
    // that outlasts the screen the user is looking at.
    attempts.forEach { it.cancel() }
    everything.cancel()
    outcome
}

/**
 * Ask them all; return the first that answers, or the best failure.
 *
 * "Best failure" is the first in the list, because the list is ordered by how
 * likely each address is to be the right one, and the message the user sees
 * should be about their cable or their wifi rather than about whichever
 * timeout happened to expire last.
 *
 * Null only when there was nothing to try. That is a different state from
 * everything failing and the caller has to tell them apart: one needs
 * pairing or a cable, the other needs the PC switched on.
 */
suspend fun raceToReach(
    endpoints: List<Endpoint>,
    ask: suspend (Endpoint) -> ApiResult,
): Reached? = raceToAnswer(endpoints, { it.isAnswer }, ask)
    ?.let { Reached(it.endpoint, it.value) }
