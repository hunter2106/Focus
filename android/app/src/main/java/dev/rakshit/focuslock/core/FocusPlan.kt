package dev.rakshit.focuslock.core

/**
 * The whole timer is derived from exactly two facts: the plan (an ordered list
 * of phases) and when the session started. How much time is left, which phase
 * is running, and whether apps are blocked are never stored anywhere, so they
 * cannot drift out of agreement with each other.
 *
 * Everything in this file is pure. No Android imports, no clock reads, no I/O.
 * Time is passed in. That is what makes it testable without a device.
 */

const val MINUTE_MS = 60_000L

enum class PhaseKind {
    FOCUS,
    SHORT_BREAK,
    LONG_BREAK;

    val isFocus: Boolean get() = this == FOCUS
    val isBreak: Boolean get() = !isFocus
}

data class Phase(val kind: PhaseKind, val durationMs: Long) {
    init {
        require(durationMs > 0) { "A phase must be longer than zero, got $durationMs ms" }
    }
}

data class FocusSettings(
    val focusMinutes: Int = 25,
    val shortBreakMinutes: Int = 5,
    val longBreakMinutes: Int = 15,
    val focusBlocksPerSet: Int = 4,
    val sets: Int = 1,
) {
    companion object {
        val FOCUS_RANGE = 5..180
        val SHORT_BREAK_RANGE = 1..60
        val LONG_BREAK_RANGE = 5..120
        val BLOCKS_RANGE = 1..12
        val SETS_RANGE = 1..6
    }

    /**
     * Clamps every field into a range the rest of the app can rely on, so an
     * out of range value written by an older build, a bad migration or a typo
     * cannot produce a zero length or absurd phase later.
     */
    fun sanitized(): FocusSettings = FocusSettings(
        focusMinutes = focusMinutes.coerceIn(FOCUS_RANGE),
        shortBreakMinutes = shortBreakMinutes.coerceIn(SHORT_BREAK_RANGE),
        longBreakMinutes = longBreakMinutes.coerceIn(LONG_BREAK_RANGE),
        focusBlocksPerSet = focusBlocksPerSet.coerceIn(BLOCKS_RANGE),
        sets = sets.coerceIn(SETS_RANGE),
    )
}

/**
 * Builds the phase list for one session. A set is a run of focus blocks
 * separated by short breaks and closed by a long break. The session
 * deliberately ends on a focus block rather than on a break, so finishing the
 * plan always means the work is done.
 */
fun FocusSettings.buildPlan(): FocusPlan {
    val s = sanitized()
    val phases = buildList {
        repeat(s.sets) { setIndex ->
            repeat(s.focusBlocksPerSet) { blockIndex ->
                add(Phase(PhaseKind.FOCUS, s.focusMinutes * MINUTE_MS))
                val lastBlockOfSet = blockIndex == s.focusBlocksPerSet - 1
                val lastSet = setIndex == s.sets - 1
                when {
                    lastBlockOfSet && lastSet -> Unit
                    lastBlockOfSet -> add(Phase(PhaseKind.LONG_BREAK, s.longBreakMinutes * MINUTE_MS))
                    else -> add(Phase(PhaseKind.SHORT_BREAK, s.shortBreakMinutes * MINUTE_MS))
                }
            }
        }
    }
    return FocusPlan(phases)
}

data class FocusPlan(val phases: List<Phase>) {
    init {
        require(phases.isNotEmpty()) { "A plan needs at least one phase" }
    }

    val totalMs: Long get() = phases.sumOf { it.durationMs }

    val focusMs: Long get() = phases.filter { it.kind.isFocus }.sumOf { it.durationMs }

    /** The elapsed offset at which the phase at [index] begins. */
    fun startOfPhaseMs(index: Int): Long = phases.take(index).sumOf { it.durationMs }

    /**
     * Which phase is running after [elapsedMs] of session time, or null once
     * the plan has run out. Negative input is treated as the start, never as
     * an error, because a clock that moves backwards must not crash a session.
     */
    fun snapshotAt(elapsedMs: Long): PhaseSnapshot? {
        val elapsed = elapsedMs.coerceAtLeast(0L)
        var consumed = 0L
        phases.forEachIndexed { index, phase ->
            if (elapsed < consumed + phase.durationMs) {
                return PhaseSnapshot(
                    index = index,
                    kind = phase.kind,
                    elapsedInPhaseMs = elapsed - consumed,
                    phaseDurationMs = phase.durationMs,
                    totalPhases = phases.size,
                )
            }
            consumed += phase.durationMs
        }
        return null
    }

    /**
     * The elapsed offset of the next phase change, or null if the plan is
     * already finished. This is the only thing the alarm needs to know, which
     * is why the service never has to tick once per second.
     */
    fun nextBoundaryMs(elapsedMs: Long): Long? {
        val snapshot = snapshotAt(elapsedMs) ?: return null
        return startOfPhaseMs(snapshot.index) + snapshot.phaseDurationMs
    }
}

data class PhaseSnapshot(
    val index: Int,
    val kind: PhaseKind,
    val elapsedInPhaseMs: Long,
    val phaseDurationMs: Long,
    val totalPhases: Int,
) {
    val remainingMs: Long get() = (phaseDurationMs - elapsedInPhaseMs).coerceAtLeast(0L)

    /**
     * How far through this phase, in double precision.
     *
     * The ring wants a Float and Compose takes one, but the block strip is
     * checked against a fixture generated from the Python, whose arithmetic is
     * double throughout. Computing it once here and narrowing below means the
     * two readings cannot differ: a Float division and a double division of
     * the same two numbers disagree in the seventh decimal, which is nothing
     * on screen and enough to fail a contract test for the wrong reason.
     */
    val fraction: Double
        get() = (elapsedInPhaseMs.toDouble() / phaseDurationMs.toDouble()).coerceIn(0.0, 1.0)

    val fractionDone: Float get() = fraction.toFloat()

    /** For display: phase 3 of 7 rather than index 2. */
    val humanIndex: Int get() = index + 1
}

/**
 * When a session began, recorded twice on purpose.
 *
 * [realtimeMs] is milliseconds since boot, which cannot be changed by editing
 * the system clock, so it is the honest source while the phone stays up.
 * [wallMs] is the normal clock, which survives a reboot. Preferring realtime
 * and falling back to wall means winding the clock forward does not buy an
 * early end to a focus phase.
 */
data class SessionStart(val wallMs: Long, val realtimeMs: Long)

fun elapsedMs(start: SessionStart, nowWallMs: Long, nowRealtimeMs: Long): Long {
    val rebooted = nowRealtimeMs < start.realtimeMs
    val raw = if (rebooted) nowWallMs - start.wallMs else nowRealtimeMs - start.realtimeMs
    return raw.coerceAtLeast(0L)
}

/**
 * Rebuilds a [SessionStart] for this device from a session that began on
 * another one.
 *
 * Only the wall clock can cross between devices, because [SessionStart.realtimeMs]
 * counts from this phone's own boot and means nothing elsewhere. The local
 * value is reconstructed by subtracting the session's age, so a session
 * adopted ten minutes in is ten minutes in here too, and is tamper resistant
 * locally from then on.
 *
 * [wallMs] is kept exactly as it arrived rather than recomputed, which is what
 * lets the two devices compare sessions for equality instead of guessing at a
 * tolerance for clock skew.
 *
 * This mirrors `adopt()` in desktop/focus/core/plan.py. Change one and change
 * the other in the same commit.
 */
fun adopt(startWallMs: Long, nowWallMs: Long, nowRealtimeMs: Long): SessionStart {
    val age = (nowWallMs - startWallMs).coerceAtLeast(0L)
    return SessionStart(wallMs = startWallMs, realtimeMs = nowRealtimeMs - age)
}
