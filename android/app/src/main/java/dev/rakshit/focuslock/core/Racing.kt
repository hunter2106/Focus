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
): Reached? = coroutineScope {
    if (endpoints.isEmpty()) return@coroutineScope null

    val answered = CompletableDeferred<Reached>()
    val attempts = endpoints.map { endpoint ->
        async {
            val reached = Reached(endpoint, ask(endpoint))
            // Only the first to get here wins; complete() is false afterwards.
            if (reached.result.isAnswer) answered.complete(reached)
            reached
        }
    }
    val everything = async { attempts.awaitAll() }

    val outcome = select {
        answered.onAwait { it }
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
