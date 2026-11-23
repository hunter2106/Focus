package dev.rakshit.focuslock.core

/**
 * What the block screen should be doing.
 *
 * [WAITING] exists because "we do not know the phase yet" is a real state and
 * has to be writable as itself. Folding it into [DISMISS] is what once made the
 * block screen call finish() on its very first frame, before stored state had
 * loaded, so a blocked app opened normally while the timer insisted focus was
 * running.
 */
enum class BlockDecision { WAITING, SHOW, DISMISS }

/**
 * @param known whether the stored session has loaded yet. False means nothing
 *   has been read back from storage, not that there is no session.
 * @param phase the phase that is running, or null once the plan is over.
 */
fun blockDecision(known: Boolean, phase: PhaseKind?): BlockDecision = when {
    !known -> BlockDecision.WAITING
    phase == PhaseKind.FOCUS -> BlockDecision.SHOW
    else -> BlockDecision.DISMISS
}
