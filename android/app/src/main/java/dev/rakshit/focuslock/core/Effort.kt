package dev.rakshit.focuslock.core

/**
 * The clock that only runs while you are working, as pure functions.
 *
 * The mirror of desktop/focus/core/effort.py, pinned by
 * app/src/test/resources/effort.json. Change a judgement in one language and
 * the other goes red rather than drifting.
 *
 * A focus phase used to advance because time passed. It now advances because
 * you worked, and the number it advances by is E, the effort banked into the
 * session. [FocusPlan.snapshotAt] is untouched; only its input changed.
 *
 * ## What this file is for on the phone
 *
 * Three things, arriving in that order:
 *
 * The phone reads E off the wire and derives every phase from it, which is
 * all it does today. Offline it simply stops hearing, so E stands still and
 * the phone keeps blocking: behind is the safe direction, because the laptop
 * is the authority and a phone that is behind over-blocks rather than letting
 * you out early.
 *
 * Then it advances its own copy while the screen is on, so the phone alone is
 * a working session rather than a frozen one.
 *
 * Then it reports what it saw to the laptop, which is what makes "either
 * device counts" true.
 *
 * ## Why this file measures nothing
 *
 * It is handed spans and activity and returns arithmetic. The measuring is
 * done by whatever can see your hands: GNOME's idle monitor on the laptop,
 * the accessibility service here. Nothing in this file reads a clock, and the
 * daemon that decides what a claim buys believes nothing it cannot bound
 * itself. See the floor argument in effort.py, which is the whole reason root
 * is allowed to take this phone's word for anything.
 */

/** Matches CLAIM_BANK_MS in effort.py. */
const val CLAIM_BANK_MS = 30_000L

/** Matches CLAIM_STALE_MS in effort.py, which is REPORT_STALE_MS there. */
const val CLAIM_STALE_MS = REPORT_STALE_MS

/**
 * What a reader needs to know about the clock: the effort, and its cost.
 *
 * The two travel together because they are a fraction. [effectiveMs] is the
 * numerator of "how far through the plan", [focusWallMs] is the denominator
 * of "and how long that took", and a caller handed only the first would have
 * to guess the second. The old guess was focusElapsedMs(plan, E), which now
 * reads one hundred per cent for every session for ever: E advances by
 * exactly the effort credited, so comparing effort against itself can only
 * ever be total.
 */
data class Effort(
    val effectiveMs: Long = 0L,
    val focusWallMs: Long = 0L,
) {
    companion object {
        /**
         * The pair as it reads when nothing is keeping a clock: elapsed time
         * as the effort, and the focus part of that elapsed time as its cost.
         *
         * The behaviour the whole project had before the clock. It is here
         * rather than written out at each caller because it is the fallback
         * in one place and the starting point of most of the tests, and those
         * two agreeing is what makes the tests about anything.
         */
        fun fromElapsed(plan: FocusPlan, elapsedMs: Long): Effort {
            val elapsed = elapsedMs.coerceAtLeast(0L)
            return Effort(
                effectiveMs = elapsed,
                focusWallMs = focusElapsedMs(plan, elapsed),
            )
        }
    }
}

/**
 * One reporter's cumulative account of a session, as received.
 *
 * Cumulative, not per window, and that is load bearing. The daemon advances
 * about once a second and a reporter speaks every few seconds, so a figure
 * meaning "active milliseconds since I last spoke" would be clamped to the
 * one tick it happened to land on and almost all of it would vanish. A
 * running total is idempotent instead: it survives a dropped report, a
 * duplicated one and an out of order one, and it is the number both trackers
 * already keep.
 *
 * [sessionStartWallMs] makes a claim about a session that has since ended
 * worthless rather than dangerous.
 */
data class Claim(
    val sessionStartWallMs: Long,
    val workedMs: Long,
    val receivedWallMs: Long,
) {
    fun fresh(nowWallMs: Long, staleMs: Long = CLAIM_STALE_MS): Boolean {
        val age = nowWallMs - receivedWallMs
        // A claim from the future is not fresh, it is a broken clock.
        return age in 0L..staleMs
    }
}

/**
 * What the sources together say this session has earned, in total.
 *
 * The largest fresh claim, never the sum. Two devices watching one person are
 * overlapping observations of the same minutes, and adding them would let a
 * laptop and a phone on the same desk earn a block twice as fast as either
 * alone. The maximum is the honest reading of "either device counts":
 * whichever saw more of you is believed, and neither is doubled.
 *
 * Stale and mismatched claims are dropped rather than being treated as zero,
 * which matters because this is a maximum: one dead reporter must not be able
 * to hold the figure down, and one live one must not be able to raise it on
 * behalf of a session that is over.
 */
fun combine(
    claims: Iterable<Claim>,
    sessionStartWallMs: Long,
    nowWallMs: Long,
    staleMs: Long = CLAIM_STALE_MS,
): Long {
    var best = 0L
    for (claim in claims) {
        if (claim.sessionStartWallMs != sessionStartWallMs) continue
        if (!claim.fresh(nowWallMs, staleMs)) continue
        best = maxOf(best, maxOf(0L, claim.workedMs))
    }
    return best
}

/**
 * How many milliseconds of a claim may be spent on this span.
 *
 * Three clamps, and each one is load bearing:
 *
 * the span     a claim of an hour arriving inside a one second tick buys one
 *              second. This is the floor the whole design rests on.
 * the backlog  you cannot spend what has already been spent, which is what
 *              makes a cumulative claim safe to replay.
 * the bank     and you cannot spend an unbounded backlog all at once, so a
 *              reporter that was quiet for an hour, or lied about one, moves
 *              the clock by at most the bank before it has to speak again.
 *
 * A backlog that has gone backwards credits nothing rather than going
 * negative: a phone reinstalled mid session arrives claiming less than it
 * already spent, and the answer to that is to stall, not to rewind.
 */
fun creditable(
    totalClaimedMs: Long,
    creditedTotalMs: Long,
    spanMs: Long,
    bankMs: Long = CLAIM_BANK_MS,
): Long {
    val span = maxOf(0L, spanMs)
    val backlog = maxOf(0L, totalClaimedMs - creditedTotalMs)
    return minOf(span, backlog, maxOf(0L, bankMs))
}

/** What one span did to the clock: where it left E, and how much of it was focus. */
data class Advanced(val effectiveMs: Long, val focusWallAddedMs: Long)

/**
 * Move the clock through one span, and say how much of it was focus.
 *
 * A loop rather than a branch, because a span can cross a boundary and the
 * rule on each side of it is different. Inside a focus phase the clock moves
 * by the active part of the span only, so stillness stalls it. Inside a break
 * it moves by the whole span, because a break is rest and rest is measured in
 * time passing.
 *
 * Two judgements worth stating, since both are choices and both are the
 * conservative one:
 *
 * Activity is spent on the earliest part of the span. A span straddling a
 * focus to break boundary therefore misplaces at most one sampling interval,
 * which is the same tolerance the activity tracker already documents for
 * crediting a span to the phase it ends in.
 *
 * A break consumes the activity budget. Typing through your break does not
 * bank credit for the focus phase after it, which it otherwise would, and a
 * five minute break would start the next block already a third finished.
 *
 * [Advanced.focusWallAddedMs] is wall time spent inside a focus phase, idle
 * included, and it is not the same as the effort banked. It is the
 * denominator for "twenty-five minutes of work took forty-eight minutes of
 * clock". Deriving that from the plan and E instead would read one hundred
 * per cent for every session for ever, because E advances by exactly the
 * amount credited.
 */
fun advance(
    effectiveMs: Long,
    plan: FocusPlan,
    spanMs: Long,
    activeMs: Long,
): Advanced {
    var effective = maxOf(0L, effectiveMs)
    var real = maxOf(0L, spanMs)
    // Activity cannot exceed the span it was observed in. A reporter claiming
    // otherwise is clamped here rather than believed.
    var active = minOf(maxOf(0L, activeMs), real)
    var focusWall = 0L

    while (real > 0L) {
        // Past the end of the plan the rest of the span belongs to no phase,
        // so it is neither earned nor counted as focus.
        val snapshot = plan.snapshotAt(effective) ?: break

        if (snapshot.kind.isFocus) {
            val step = minOf(snapshot.remainingMs, active)
            if (step <= 0L) {
                // Nothing left to earn with. Everything still to come in this
                // span passed inside a focus phase without moving the clock,
                // which is the stall, and all of it counts as focus wall time
                // because that is exactly what the denominator is for.
                focusWall += real
                break
            }
            effective += step
            active -= step
            real -= step
            focusWall += step
        } else {
            // remainingMs is at least one inside a phase, because a boundary
            // belongs to the phase after it, so this always makes progress.
            val step = minOf(snapshot.remainingMs, real)
            effective += step
            real -= step
            active = maxOf(0L, active - step)
        }
    }

    return Advanced(effectiveMs = effective, focusWallAddedMs = focusWall)
}
