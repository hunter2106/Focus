package dev.rakshit.focuslock.core

/**
 * The two numbers the countdown alone cannot tell you, as pure values.
 *
 * A mirror of the parts of OverlayState in desktop/focus/core/display.py that
 * the phone was missing. The clock says how long this block has left; these
 * say when the whole plan is over, breaks included, and how far through it you
 * are. They are different questions, and the second is the one you ask when
 * deciding whether to start something else.
 *
 * The wording is deliberately identical to the laptop's, down to the middle
 * dots. Change one and change the other in the same commit.
 */
data class TimerFace(
    /** "3 of 7", or empty with nothing running. */
    val phaseOf: String = "",
    /** Milliseconds until the last phase ends, breaks included. */
    val sessionRemainingMs: Long = 0L,
    /** That same instant as a wall clock time, "19:42", or empty. */
    val finishAt: String = "",
    /** How far through the whole plan, breaks included, from 0 to 1. */
    val sessionFraction: Double = 0.0,
) {
    /**
     * "1 h 20 min left · ends 19:42", or empty.
     *
     * A duration answers how long and a time answers when. Both are here
     * because the second is the one you compare against everything else in
     * your day without doing arithmetic, and the first is the one that makes
     * it obvious the session is nearly over.
     */
    val remainder: String
        get() = if (finishAt.isEmpty()) ""
        else "${formatLive(sessionRemainingMs)} of work left · $finishAt earliest"
}

/**
 * The whole plan's figures at this instant.
 *
 * An empty face for no session and for a finished one alike, because the
 * question here is only what to draw. Everywhere a caller has to tell those
 * apart, the distinction is kept elsewhere.
 */
fun timerFace(
    session: LocalSession?,
    effectiveMs: Long,
    nowWallMs: Long,
    zone: java.time.ZoneId = java.time.ZoneId.systemDefault(),
): TimerFace {
    if (session == null) return TimerFace()
    val plan = session.settings.buildPlan()
    // The effort banked, not the time since it started. The one is handed
    // in because only the laptop measures it; the other is a clock reading
    // this file could have taken for itself, which is exactly why the
    // parameter changed shape rather than gaining a default.
    val snapshot = plan.snapshotAt(effectiveMs) ?: return TimerFace()

    val doneMs = plan.startOfPhaseMs(snapshot.index) + snapshot.elapsedInPhaseMs
    val remaining = (plan.totalMs - doneMs).coerceAtLeast(0L)
    return TimerFace(
        phaseOf = "${snapshot.humanIndex} of ${snapshot.totalPhases}",
        sessionRemainingMs = remaining,
        finishAt = formatTimeOfDay(nowWallMs + remaining, zone),
        sessionFraction =
            if (plan.totalMs > 0L) (doneMs.toDouble() / plan.totalMs).coerceIn(0.0, 1.0)
            else 0.0,
    )
}
