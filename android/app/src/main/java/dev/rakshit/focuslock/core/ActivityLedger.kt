package dev.rakshit.focuslock.core

/**
 * Turns readings into records, one sample at a time.
 *
 * The state machine only, with no clock, no store and no Android in it. What
 * is left outside is sequencing: reading how long since the last touch,
 * loading and saving the history, and deciding which task a span belongs to.
 * That split is the same one the laptop makes in desktop/focus/tracking.py,
 * and it is what lets a whole session be walked through in a test in
 * milliseconds.
 *
 * Two clocks are passed in, and they are not interchangeable. Spans are
 * measured on the monotonic one, because a wall clock that moves must not be
 * able to invent minutes of work. A session is identified by where it started
 * on the wall clock, because that is the one identity the laptop agrees with.
 */
class ActivityLedger(
    records: Collection<ActivityRecord> = emptyList(),
    thresholdMs: Long = IDLE_THRESHOLD_MS,
) {
    private val byStart: MutableMap<Long, ActivityRecord> =
        records.associateBy { it.startWallMs }.toMutableMap()

    val thresholdMs: Long = clampThreshold(thresholdMs)

    private var previous: Sample? = null

    /** Whether anything has changed since the last time it was saved. */
    var dirty: Boolean = false
        private set

    val records: List<ActivityRecord> get() = byStart.values.sortedBy { it.startWallMs }

    fun saved() {
        dirty = false
    }

    /**
     * One reading.
     *
     * Call it every few seconds from whatever is already awake. Calling it
     * more often changes no answer, because the credit is worked out from the
     * clock rather than from how many samples there were; it only locates the
     * moment you stopped more precisely.
     *
     * [idleMs] is null when there is no reading to be had, which is a third
     * thing distinct from zero and from a large number: the process has just
     * started and has never seen a touch. Every path below ends by
     * remembering the current sample, so a stretch with no reading leaves
     * nothing to measure the next span against and that span is dropped
     * rather than credited from the reading on the far side of it.
     */
    fun sample(
        session: LocalSession?,
        nowWallMs: Long,
        nowRealtimeMs: Long,
        idleMs: Long?,
        sessionTask: String = "",
        creditedTo: String = "",
    ): LiveActivity {
        val current = idleMs?.let { Sample(nowMs = nowRealtimeMs, idleMs = it) }
        val working = current != null && isWorking(current.idleMs, thresholdMs)
        val snapshot = session?.let {
            it.settings.buildPlan().snapshotAt(
                elapsedMs(it.start, nowWallMs, nowRealtimeMs),
            )
        }

        if (session == null || snapshot == null) {
            // Nothing running. Whatever the last session earned is already in
            // the map; the caller is told it is dirty and writes it out,
            // because the session is cleared the moment a plan finishes and
            // there is no later chance to notice.
            previous = current
            return live(current, working, null, nowWallMs, creditedTo)
        }

        val key = session.start.wallMs
        var record = byStart[key] ?: ActivityRecord(startWallMs = key, task = sessionTask)
        if (sessionTask.isNotEmpty() && record.task != sessionTask) {
            record = record.copy(task = sessionTask)
            dirty = true
        }

        val before = previous
        if (current != null && before != null && snapshot.kind.isFocus) {
            // A span is credited to the phase it ends in. At one sample every
            // few seconds that misplaces at most one interval either side of
            // a phase change, which is smaller than the thing being measured.
            val credit = creditMs(before, current, thresholdMs)
            if (credit.watchedMs > 0L) {
                record = record.plus(credit.workedMs, credit.watchedMs, task = creditedTo)
                dirty = true
            }
        }

        byStart[key] = record
        previous = current
        return live(
            current = current,
            working = working,
            studied = studiedFor(
                record,
                session.settings.buildPlan(),
                elapsedMs(session.start, nowWallMs, nowRealtimeMs),
            ),
            nowWallMs = nowWallMs,
            creditedTo = creditedTo,
        )
    }

    private fun live(
        current: Sample?,
        working: Boolean,
        studied: Studied?,
        nowWallMs: Long,
        creditedTo: String,
    ): LiveActivity {
        val since = dayStartWallMs(nowWallMs)
        return LiveActivity(
            tracking = current != null,
            working = working,
            studied = studied,
            workedTodayMs = workedSince(byStart.values, since),
            todayByTask = workedByTaskSince(byStart.values, since)
                .toList()
                .sortedBy { it.first },
            chosen = creditedTo,
        )
    }
}

/**
 * Today's figures as this phone's own measurement, in the shape the bars read.
 *
 * The bars already draw from a [ReportedProgress], because until now the only
 * figures either device had were the laptop's. This lets the phone's own
 * measurement go in the same slot rather than teaching the bars a second way
 * to be told the same thing.
 *
 * reportedWallMs is now, because this is not a report that travelled: it was
 * measured here, this instant, and the freshness rule exists to catch a sender
 * that has stopped sending.
 *
 * Null when this phone has measured nothing today, and that is the important
 * case rather than a tidy edge. This phone only measures during a session, so
 * "nothing measured here" is not the same claim as "nothing worked today": the
 * laptop may have had three hours of it and then been shut. Returning a zero
 * would put that zero in front of you as a fact, and the bars would read
 * 0.00% where they used to say, honestly, that they did not know.
 */
fun ownProgress(
    records: Collection<ActivityRecord>,
    nowWallMs: Long,
    chosen: String = "",
): ReportedProgress? {
    val since = dayStartWallMs(nowWallMs)
    val worked = workedSince(records, since)
    val byTask = workedByTaskSince(records, since)
    if (worked <= 0L && byTask.isEmpty()) return null
    return ReportedProgress(
        dayStartWallMs = since,
        workedMs = worked,
        byTask = byTask,
        reportedWallMs = nowWallMs,
        chosen = chosen,
    )
}

/**
 * Which figures the bars should draw: the laptop's, or this phone's own.
 *
 * Never both, and never the sum. A second spent at the desk with the phone in
 * your hand is one second, and adding two devices' totals would make the day
 * add up to more than the day. The laptop wins while its report is fresh and
 * about today, because it is where the work is done; this phone's own
 * measurement is what fills the gap when the laptop is shut, which until now
 * was an empty set of bars.
 *
 * The honest cost, said out loud rather than hidden: work done on the phone
 * while the laptop is awake and reporting is not counted. Undercounting is the
 * safe direction. A figure that is too high would make every bar a flattering
 * lie, and there is no way to take the union of two devices' minutes without
 * sending the minutes themselves.
 */
fun figuresToDraw(
    remote: ReportedProgress?,
    own: ReportedProgress?,
    nowWallMs: Long,
): ReportedProgress? {
    val dayStart = dayStartWallMs(nowWallMs)
    if (remote != null && remote.fresh(nowWallMs) && remote.covers(dayStart)) return remote
    return own ?: remote
}

/**
 * The same answer as a ledger, for a reader that must not write.
 *
 * The screen uses this. Only one thing may add up the time and it is the
 * foreground service, so everything else reads what that has written down.
 * Nothing here can double count because nothing here counts.
 *
 * Mirrors read_only_live in desktop/focus/tracking.py, with one difference
 * worth naming: [idleMs] is a parameter, and the screen can actually supply it
 * because it runs in the same process as the thing watching for taps. On the
 * laptop the equivalent reader is focusctl, in a different process with no way
 * to ask, so it reports working as false and says so.
 */
fun readOnlyLive(
    records: Collection<ActivityRecord>,
    session: LocalSession?,
    nowWallMs: Long,
    nowRealtimeMs: Long,
    idleMs: Long? = null,
    chosen: String = "",
    thresholdMs: Long = IDLE_THRESHOLD_MS,
): LiveActivity {
    val since = dayStartWallMs(nowWallMs)
    val workedToday = workedSince(records, since)
    val byTask = workedByTaskSince(records, since).toList().sortedBy { it.first }
    val working = idleMs != null && isWorking(idleMs, clampThreshold(thresholdMs))
    if (session == null) {
        return LiveActivity(
            tracking = idleMs != null,
            working = working,
            studied = null,
            workedTodayMs = workedToday,
            todayByTask = byTask,
            chosen = chosen,
        )
    }
    return LiveActivity(
        tracking = idleMs != null,
        working = working,
        studied = studiedFor(
            recordFor(records, session.start.wallMs),
            session.settings.buildPlan(),
            elapsedMs(session.start, nowWallMs, nowRealtimeMs),
        ),
        workedTodayMs = workedToday,
        todayByTask = byTask,
        chosen = chosen,
    )
}
