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
 * Whether a claim is about this session and recent enough to believe.
 *
 * Stale and mismatched claims are dropped rather than counted as zero. One
 * dead reporter must not hold the figure down, and one live reporter must not
 * raise it on behalf of a session that is over.
 */
fun counts(
    claim: Claim,
    sessionStartWallMs: Long,
    nowWallMs: Long,
    staleMs: Long = CLAIM_STALE_MS,
): Boolean {
    if (claim.sessionStartWallMs != sessionStartWallMs) return false
    return claim.fresh(nowWallMs, staleMs)
}

/**
 * How much of one source's cumulative claim has not been paid out yet.
 *
 * Never negative. A reinstalled phone arrives claiming less than it has
 * already been paid for, and the answer to that is to stall, not to rewind.
 */
fun unspent(claimedMs: Long, spentMs: Long): Long = maxOf(0L, claimedMs - spentMs)

/**
 * How much of this source's cumulative total has already been funded.
 *
 * Its own spent figure once it has one. Before that, whatever this session
 * has already paid out in total, capped at what the source claims.
 *
 * That default is the only honest reading of a reporter arriving part way
 * through. A phone that joins a session an hour in, or a laptop whose daemon
 * restarted, hands over a total covering work that was very likely credited
 * already, and nothing in the claim says which part. Assuming all of it was
 * is the conservative answer: it costs nothing at the start of a session,
 * where nothing has been paid out and the whole total is new, and it stops a
 * restart mid session from buying the session over again.
 */
fun baseline(
    source: String,
    claim: Claim,
    spent: Map<String, Long>,
    paidTotalMs: Long,
): Long = spent[source] ?: minOf(maxOf(0L, claim.workedMs), maxOf(0L, paidTotalMs))

/**
 * The largest unpaid backlog among the sources worth believing.
 *
 * Each source is netted against **its own** baseline, and the maximum is
 * taken over those differences rather than over the totals themselves. That
 * distinction is the whole of this function and it was got wrong once, in a
 * way no test caught and a live session found in twenty minutes.
 *
 * The totals cannot be compared with each other. Two devices watching one
 * person see overlapping minutes, so the sum would let a laptop and a phone
 * on one desk earn a block twice as fast as either alone; that is why the
 * maximum is right. But the totals are also *not* the same quantity: the
 * phone saw five minutes of a session the laptop saw two of, and the union of
 * those is neither five nor seven. A maximum over totals quietly assumes the
 * larger total contains the smaller one, and the moment it does not, the
 * smaller witness becomes dead weight for the rest of the session: its total
 * sits below everything already paid out, so nothing it ever reports can be
 * worth anything again.
 *
 * Read out of the real session that broke it: work five minutes on the phone,
 * then sit down at the laptop, and the laptop's own reporter cannot move the
 * clock until its own total passes the phone's. The block does not end.
 *
 * Netting per source fixes it because an increment is the same quantity
 * wherever it comes from. Two sources both watching you grow by the span, so
 * the maximum of their increments is one span and nothing is doubled. One
 * source watching you while the other sleeps grows alone, so its increment is
 * the span and the work counts. The clamps that bound forgery are untouched.
 */
fun outstanding(
    claims: Map<String, Claim>,
    spent: Map<String, Long>,
    paidTotalMs: Long,
    sessionStartWallMs: Long,
    nowWallMs: Long,
    staleMs: Long = CLAIM_STALE_MS,
): Long {
    var best = 0L
    for ((source, claim) in claims) {
        if (!counts(claim, sessionStartWallMs, nowWallMs, staleMs)) continue
        best = maxOf(best, unspent(claim.workedMs, baseline(source, claim, spent, paidTotalMs)))
    }
    return best
}

/**
 * The baselines after paying out [creditedMs] against every live source.
 *
 * Advanced by the credit rather than up to the claim, which is what keeps a
 * cumulative claim from being thrown away on an interval mismatch. The daemon
 * ticks once a second and a reporter speaks every five or fifteen, so a
 * baseline that jumped to the claim would spend one tick of each report and
 * discard the rest; this spends it a tick at a time until it is gone.
 *
 * Capped at the claim, so a source that has stopped growing stops paying.
 * That cap is what lets the quiet witness come back: its baseline cannot run
 * past its own total while somebody else is paying, so the moment it sees you
 * work again, the growth is worth something.
 *
 * And never lowered, which the cap alone does not give. A reporter claiming
 * less than it did before would otherwise have its baseline pulled down to
 * the smaller total and could earn that work a second time, by restarting or
 * by oscillating on purpose.
 *
 * Every live source pays, not only the one whose backlog decided the credit.
 * They are watching the same person, so leaving the others untouched would
 * let two reporters take turns funding the same second.
 */
fun spend(
    claims: Map<String, Claim>,
    spent: Map<String, Long>,
    paidTotalMs: Long,
    creditedMs: Long,
    sessionStartWallMs: Long,
    nowWallMs: Long,
    staleMs: Long = CLAIM_STALE_MS,
): Map<String, Long> {
    val credit = maxOf(0L, creditedMs)
    val after = spent.toMutableMap()
    for ((source, claim) in claims) {
        if (!counts(claim, sessionStartWallMs, nowWallMs, staleMs)) continue
        val total = maxOf(0L, claim.workedMs)
        val was = baseline(source, claim, spent, paidTotalMs)
        after[source] = maxOf(was, minOf(total, was + credit))
    }
    return after
}

/**
 * How many milliseconds of a backlog may be spent on this span.
 *
 * Three clamps, and each one is load bearing:
 *
 * the span     a claim of an hour arriving inside a one second tick buys one
 *              second. This is the floor the whole design rests on.
 * the backlog  you cannot spend what has already been spent, which is what
 *              makes a cumulative claim safe to replay. Netting the claim
 *              against a baseline happens before this, in [unspent], because
 *              which baseline is right depends on how many witnesses there
 *              are: see [outstanding].
 * the bank     and you cannot spend an unbounded backlog all at once, so a
 *              reporter that was quiet for an hour, or lied about one, moves
 *              the clock by at most the bank before it has to speak again.
 */
fun creditable(
    unspentMs: Long,
    spanMs: Long,
    bankMs: Long = CLAIM_BANK_MS,
): Long = minOf(maxOf(0L, spanMs), maxOf(0L, unspentMs), maxOf(0L, bankMs))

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

/**
 * This phone's own effort clock: one accumulated number, and who it belongs to.
 *
 * The mirror of EffectiveClock in effort.py, with one difference that could
 * not be mirrored. The laptop tells a reboot from a long suspend by reading
 * /proc/sys/kernel/random/boot_id, which says so outright. Android has no
 * such file to read, so this infers it: elapsedRealtime is monotone within a
 * boot and restarts near zero at one, so a reading smaller than the stamp
 * means the phone restarted. Inference rather than a fact, and it can miss
 * the case of a phone that rebooted after only seconds of uptime; what that
 * costs is a span measured too short, which stalls the clock rather than
 * advancing it, and no activity survives a reboot to spend on it anyway.
 *
 * [sessionStartWallMs] is identity, not decoration. A clock whose session is
 * not the running one is worthless and is treated as no clock at all, which
 * is what stops a leftover giving a fresh session a head start.
 */
data class EffortClock(
    val sessionStartWallMs: Long,
    val effectiveMs: Long = 0L,
    val focusWallMs: Long = 0L,

    /**
     * Everything this clock has paid out of a claim, ever, for this session.
     *
     * On this phone it is also the baseline of the one witness there is: the
     * ledger's cumulative total minus this is exactly what it has left to
     * spend. On the laptop, where several reporters speak, the baselines are
     * per source and this is only the sum of what they bought. Reading it as
     * one source's baseline there is the bug [outstanding] describes.
     */
    val creditedTotalMs: Long = 0L,
    val updatedWallMs: Long = 0L,
    val updatedRealtimeMs: Long = 0L,
    val movedWallMs: Long = 0L,
) {
    fun belongsTo(sessionStartWallMs: Long): Boolean =
        this.sessionStartWallMs == sessionStartWallMs

    /** The pair a reader wants, so neither half can be read alone. */
    val pair: Effort get() = Effort(effectiveMs = effectiveMs, focusWallMs = focusWallMs)

    /**
     * How long since this clock was last moved, measured honestly.
     *
     * The realtime clock while the phone has not restarted, because it counts
     * sleep and cannot be wound. The wall clock across a restart, clamped at
     * zero so a backwards wall clock credits nothing rather than rewinding.
     *
     * A clock that was never stamped has no span. Zero is how the defaults
     * say "never stamped", which is safe only because a real stamp is an
     * epoch millisecond and cannot be zero.
     */
    fun spanSince(nowWallMs: Long, nowRealtimeMs: Long): Long {
        if (updatedWallMs <= 0L) return 0L
        if (nowRealtimeMs < updatedRealtimeMs) {
            return maxOf(0L, nowWallMs - updatedWallMs)
        }
        return maxOf(0L, nowRealtimeMs - updatedRealtimeMs)
    }

    /** How long since the clock last actually moved. Zero if it never has. */
    fun quietForMs(nowWallMs: Long): Long =
        if (movedWallMs <= 0L) 0L else maxOf(0L, nowWallMs - movedWallMs)

    /**
     * This clock, moved through the span since it was last moved.
     *
     * There is no input, no reading and no claim that makes effectiveMs
     * smaller, which is the invariant the phase index never going backwards
     * rests on.
     *
     * [unspentMs] is a backlog, already netted against a baseline by the
     * caller, exactly as it is on the laptop. This phone has one witness, its
     * own ledger, so the right baseline here is [creditedTotalMs] and the
     * netting is one call to [unspent] at the call site. It is not done in
     * here because the laptop has several witnesses and nets each against a
     * baseline of its own, and the two devices running visibly different
     * arithmetic at this point is how the netting got wrong once already.
     *
     * Every path out of here either leaves the clock where it was or moves it
     * forward. The clamps are creditable's, and they are the same three on
     * both devices.
     */
    fun advanced(
        plan: FocusPlan,
        nowWallMs: Long,
        nowRealtimeMs: Long,
        unspentMs: Long,
        bankMs: Long = CLAIM_BANK_MS,
    ): EffortClock {
        val span = spanSince(nowWallMs, nowRealtimeMs)
        val credited = creditable(unspentMs, span, bankMs)
        val moved = advance(effectiveMs, plan, span, credited)
        return copy(
            effectiveMs = moved.effectiveMs,
            focusWallMs = focusWallMs + moved.focusWallAddedMs,
            creditedTotalMs = creditedTotalMs + credited,
            updatedWallMs = nowWallMs,
            updatedRealtimeMs = nowRealtimeMs,
            movedWallMs =
                if (moved.effectiveMs != effectiveMs) nowWallMs else movedWallMs,
        )
    }

    /**
     * This clock raised to what the laptop says, if the laptop says more.
     *
     * The same maximum the daemon takes over its reporters, and for the same
     * reason: the two are watching one person, so the larger figure is the
     * one that saw more of you. Never lowered, because the laptop not having
     * heard about work done here is not evidence that it did not happen.
     *
     * The stamps come with the figure. Without that, the span since "last
     * moved" would be measured from a moment this clock never advanced in,
     * and the next tick would credit the gap twice over.
     */
    fun raisedTo(remote: RemoteEffort, nowWallMs: Long, nowRealtimeMs: Long): EffortClock {
        if (remote.effectiveMs <= effectiveMs && remote.focusWallMs <= focusWallMs) {
            return this
        }
        return copy(
            effectiveMs = maxOf(effectiveMs, remote.effectiveMs),
            focusWallMs = maxOf(focusWallMs, remote.focusWallMs),
            updatedWallMs = nowWallMs,
            updatedRealtimeMs = nowRealtimeMs,
            movedWallMs =
                if (remote.effectiveMs > effectiveMs) nowWallMs else movedWallMs,
        )
    }

    /**
     * Whether the clock is standing still because a focus phase is waiting on
     * you. False during a break and false once the plan is over, where
     * standing still is not stalling, it is finishing.
     */
    fun stalled(plan: FocusPlan): Boolean =
        plan.snapshotAt(effectiveMs)?.kind?.isFocus == true
}

/** A fresh clock for a session, at zero. Every session begins here. */
fun startedClock(
    sessionStartWallMs: Long,
    nowWallMs: Long,
    nowRealtimeMs: Long,
): EffortClock = EffortClock(
    sessionStartWallMs = sessionStartWallMs,
    updatedWallMs = nowWallMs,
    updatedRealtimeMs = nowRealtimeMs,
    // Stamped now, though nothing has moved yet: a session one second old
    // has not been sat through, and starting the quiet count at zero would
    // have every session open by announcing that it is waiting for you.
    movedWallMs = nowWallMs,
)

/**
 * The clock as json, so it survives this process being killed.
 *
 * Its own shape rather than the wire's. The wire carries what a reader needs
 * and deliberately leaves out the daemon's accounting; this is the
 * accounting, and the credited total is the field that makes a cumulative
 * figure safe to replay. A clock that lost it would re-credit everything
 * already spent the moment it was read back.
 */
fun clockToJson(clock: EffortClock): String = org.json.JSONObject()
    .put("session_start_wall_ms", clock.sessionStartWallMs)
    .put("effective_ms", clock.effectiveMs)
    .put("focus_wall_ms", clock.focusWallMs)
    .put("credited_total_ms", clock.creditedTotalMs)
    .put("updated_wall_ms", clock.updatedWallMs)
    .put("updated_realtime_ms", clock.updatedRealtimeMs)
    .put("moved_wall_ms", clock.movedWallMs)
    .toString()

/**
 * A clock from storage, or null.
 *
 * Null for anything not understood in full, and the consequence of null is
 * the safe one: no clock means the session is at its beginning, which means
 * a focus phase is held. A half read clock that defaulted its fields would
 * be a focus phase skipped.
 */
fun parseClock(raw: String?): EffortClock? {
    if (raw.isNullOrBlank()) return null
    val json = try {
        org.json.JSONObject(raw)
    } catch (error: Exception) {
        return null
    }
    val session = json.wholeNumberOrNull("session_start_wall_ms") ?: return null
    val effective = json.wholeNumberOrNull("effective_ms") ?: return null
    val focusWall = json.wholeNumberOrNull("focus_wall_ms") ?: return null
    val credited = json.wholeNumberOrNull("credited_total_ms") ?: return null
    val updatedWall = json.wholeNumberOrNull("updated_wall_ms") ?: return null
    val updatedRealtime = json.wholeNumberOrNull("updated_realtime_ms") ?: return null
    if (effective < 0L || focusWall < 0L || credited < 0L) return null
    return EffortClock(
        sessionStartWallMs = session,
        effectiveMs = effective,
        focusWallMs = focusWall,
        creditedTotalMs = credited,
        updatedWallMs = updatedWall,
        updatedRealtimeMs = updatedRealtime,
        movedWallMs = json.wholeNumberOrNull("moved_wall_ms") ?: updatedWall,
    )
}

/**
 * The effort to draw at this instant: what is banked, plus what the seconds
 * since the last report have visibly earned.
 *
 * For drawing, and for nothing else. Every decision that holds an app reads
 * the banked figure, because this one is ahead of what any device has agreed
 * to and a block released on a prediction is the one failure this project
 * cannot have. A test walks the sources to keep the block screen away from
 * it.
 *
 * Why it exists: the service samples every five seconds, so the countdown it
 * writes moves in five second steps and a screen being watched showed one
 * step, then nothing, then another step. The arithmetic here is the ledger's
 * own, run forward from the clock's stamp with the live idle reading, so it
 * agrees with the next report rather than guessing at it, and a figure drawn
 * this way is reached and overwritten rather than corrected.
 *
 * The clamp at the end is the whole safety argument, and it stops one
 * millisecond short of the boundary rather than on it. A sweep over every
 * instant of a plan found the difference: landing exactly on the boundary is
 * landing in the next phase, with nothing elapsed in it, so a prediction that
 * reached it would flip the screen to a break while the banked figure, which
 * is what holds the apps, still said focus. One millisecond short is
 * invisible on a ring and leaves the phase index where it belongs, in the
 * hands of the figure both devices have agreed on.
 */
fun effortToDraw(
    clock: EffortClock?,
    plan: FocusPlan,
    nowWallMs: Long,
    nowRealtimeMs: Long,
    idleMs: Long?,
    thresholdMs: Long = IDLE_THRESHOLD_MS,
    maxGapMs: Long = MAX_GAP_MS,
): Long {
    if (clock == null) return 0L
    val banked = clock.effectiveMs
    // Over means over. There is no phase left to fill, and the only honest
    // reading of a finished plan is the figure that finished it.
    val snapshot = plan.snapshotAt(banked) ?: return banked
    val span = clock.spanSince(nowWallMs, nowRealtimeMs)
    // A span nobody watched is not evidence of work, and a clock that was
    // never stamped has no span at all. Both draw what is banked, which is
    // why a dead service freezes the countdown rather than running it on.
    if (span <= 0L || span > maxGapMs) return banked
    val earned = if (!snapshot.kind.isFocus) {
        // A break runs on the ordinary clock, so every millisecond counts and
        // no reading of your hands is involved.
        span
    } else if (idleMs == null) {
        // No reading is a third answer, distinct from "you were away". It
        // credits nothing, exactly as the ledger treats it.
        0L
    } else {
        // previous carries the instant only. creditMs works from the later
        // sample's last input, so the earlier sample's own idle figure is not
        // part of the arithmetic and inventing one would suggest it was.
        creditMs(
            previous = Sample(nowRealtimeMs - span, 0L),
            current = Sample(nowRealtimeMs, idleMs),
            thresholdMs = thresholdMs,
            maxGapMs = maxGapMs,
        ).workedMs
    }
    return banked + minOf(earned, maxOf(0L, snapshot.remainingMs - 1L))
}
