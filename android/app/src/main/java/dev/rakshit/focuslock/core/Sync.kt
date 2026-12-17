package dev.rakshit.focuslock.core

import org.json.JSONObject

/**
 * Deciding what to do about the PC's session, as pure functions.
 *
 * The phone and the PC enforce one session. Neither is in charge of it, but
 * only the PC can be reached over the network, so the phone is the side that
 * asks: it reads the PC's session, and either adopts it or offers its own.
 *
 * Nothing here opens a socket. Parsing a payload and deciding what it means
 * are both functions over values, which is what lets the awkward cases be
 * tested rather than discovered: a PC that is mid break, a session that has
 * finished but not been cleared, and both devices running different sessions
 * at once.
 */

/**
 * The protocol this build speaks. Matches PROTOCOL in desktop/focus/core/api.py.
 *
 * Two since the effort clock. remaining_ms kept its name and changed what it
 * counts, from time remaining to effort remaining, so a build of this app
 * that read it as time would unblock apps early against a current daemon.
 * The mismatch is refused outright rather than worked around, which leaves
 * each device enforcing its own copy until both halves are installed.
 */
const val SYNC_PROTOCOL = 2

/** What the PC said when asked about its session. */
data class RemoteSession(
    val settings: FocusSettings,
    val startWallMs: Long,
    val task: String,
    val blocking: List<String>,
    val phaseKind: PhaseKind?,
    val phaseIndex: Int,
    val totalPhases: Int,
    val remainingMs: Long,

    /**
     * The day's tasks as the PC had them when the session started.
     *
     * Empty when the PC sent none, which an older build will, so an empty
     * day means "no tasks to show" rather than "could not read the payload".
     * The allocations are not sent and are not stored: they are worked out
     * here from the tasks and the total, by the same rule, checked against
     * the same fixture.
     */
    val day: Day = Day(),

    /**
     * Today's figures from the PC, or null when it sent none.
     *
     * Null covers a PC too old to know about them, a timer that is not
     * running there, and a report the PC judged stale. All three mean the
     * same thing to a bar: the number is not known, which is a different
     * claim from zero and must be drawn differently.
     */
    val progress: ReportedProgress? = null,

    /**
     * The effort clock as the PC keeps it, or null when it sent none.
     *
     * Null is a real answer and not a zero. It means the PC is running a
     * session whose clock it has not written yet, which happens for the
     * first tick of one, and a phone that read that as "no effort banked"
     * would be right for a second and wrong for nothing. What it must never
     * do is read it as "start the plan again".
     *
     * This is what every phase on this phone is now derived from. The phase
     * fields above are the PC's own derivation of the same number, kept
     * because they are what the screens were written against and because a
     * payload that disagreed with itself is worth noticing.
     */
    val effort: RemoteEffort? = null,
) {
    /**
     * Whether a session is actually running there.
     *
     * A finished session the daemon has not cleared yet reports no phase, so
     * it reads as not running, which is right: there is nothing to adopt.
     */
    val isRunning: Boolean get() = phaseKind != null
}

/**
 * The effort clock as it travels, which is what the PC chose to say about it.
 *
 * Only what a reader needs. Not the credited total and not the bank: those
 * are the daemon's accounting, and a phone that could see them would be able
 * to reason about what it may spend, which is not its decision. Spending is
 * decided by root on the laptop, from spans it timed itself.
 */
data class RemoteEffort(
    val effectiveMs: Long,
    val focusWallMs: Long,
    val stalled: Boolean,
    val updatedWallMs: Long,
    val movedWallMs: Long,
) {
    /** The pair the bars and the badge want. */
    val pair: Effort get() = Effort(effectiveMs = effectiveMs, focusWallMs = focusWallMs)

    /**
     * Whether this is recent enough to believe, on the receiver's clock.
     *
     * Stale means the laptop stopped keeping the clock, not that the session
     * ended, and the two want different behaviour: a stale figure is still
     * the best thing this phone knows and it keeps blocking from it. What it
     * must not do is tell you it is current.
     */
    fun fresh(nowWallMs: Long, staleMs: Long = CLAIM_STALE_MS): Boolean {
        val age = nowWallMs - updatedWallMs
        return age in 0L..staleMs
    }
}

/** A session on this phone, reduced to the two facts it actually is. */
data class LocalSession(val start: SessionStart, val settings: FocusSettings)

/**
 * What is known about the PC, with "could not ask" as a value.
 *
 * This replaces a nullable [RemoteSession], where null had to mean both "the
 * PC has no session" and "the PC could not be reached". Those lead to
 * opposite behaviour: the first is a reason to offer this phone's session, the
 * second is a reason to change nothing at all.
 *
 * That conflation is the third time this exact mistake has been made in this
 * project. It cost the block screen two failed attempts, [ApiResult] exists
 * to prevent it at the HTTP layer, and then it reappeared here anyway, where
 * it reported a PC that had answered perfectly well as unreadable. Making it
 * a type rather than a convention is the only version of this that stays
 * fixed.
 */
sealed interface RemoteState {
    /** The PC could not be asked, or refused the token. */
    data object Unknown : RemoteState

    /** The PC answered and has no session running. */
    data object Idle : RemoteState

    /** The PC answered and is running this. */
    data class Running(val session: RemoteSession) : RemoteState
}

/**
 * What an HTTP result says about the PC.
 *
 * A session that has finished but not been cleared counts as idle, because
 * there is nothing to adopt from it. A refused token is Unknown rather than
 * Idle: the PC may well have a session, this phone just is not allowed to see
 * it, and treating that as "nothing there" would have the phone offering to
 * replace a session it cannot read.
 */
fun remoteStateOf(result: ApiResult): RemoteState = when (result) {
    is ApiResult.Ok -> result.session.toRemoteState()
    is ApiResult.Conflict -> result.session.toRemoteState()
    ApiResult.Unauthorised -> RemoteState.Unknown
    is ApiResult.Failed -> RemoteState.Unknown
}

private fun RemoteSession?.toRemoteState(): RemoteState = when {
    this == null -> RemoteState.Idle
    isRunning -> RemoteState.Running(this)
    else -> RemoteState.Idle
}

enum class SyncAction {
    /** Nothing to do: neither side has a session, or the PC could not be read. */
    NOTHING,

    /** The PC has a session and this phone does not. Take it. */
    ADOPT,

    /** This phone has one and the PC does not. Offer it. */
    PUSH,

    /** Both have the same session. */
    IN_SYNC,

    /** Both have one, and they are not the same session. */
    CONFLICT,

    /**
     * The session the two were sharing is gone from the PC, so end it here.
     *
     * This exists because "the PC has no session" means two different
     * things, and treating them the same put a stopped session straight
     * back: the phone saw no session there, still had its own copy, and
     * offered it, so stopping on one device started it again on both.
     *
     * Absence is not the fact. Having once shared a session and then not
     * finding it is the fact, and it means ended.
     */
    END,
}

/**
 * Whether the app may do this by itself.
 *
 * Adopting and offering both end with the two devices running the one
 * session, which is the whole point, so neither is worth a button. A
 * conflict is not: two different sessions are running and agreeing means
 * throwing one away, which nothing here knows how to choose. Being in sync,
 * or having nothing to sync, is not an action at all.
 */
val SyncAction.isAutomatic: Boolean
    get() = this == SyncAction.ADOPT || this == SyncAction.PUSH ||
        this == SyncAction.END

/**
 * Whether two sessions are the one session.
 *
 * Compared exactly, with no tolerance for clock skew, and that is deliberate.
 * The start time travels between the devices as a number and is stored
 * verbatim by [adopt], so two devices sharing a session hold identical
 * values however far apart their clocks are. A tolerance would only serve to
 * hide a genuine divergence as an approximate match.
 *
 * It follows that a push has to carry the start time rather than let the PC
 * choose one. It used to stamp an accepted session with its own clock, which
 * put the two devices seconds apart on a session they had just agreed on;
 * the phone adopted the PC's newer time to get back out of [CONFLICT], and
 * what that looked like was the timer restarting. The time is sent now, and
 * the reply is still adopted for the one case the PC refuses to take as
 * given, a start in the future.
 */
fun isSameSession(local: LocalSession, remote: RemoteSession): Boolean =
    local.start.wallMs == remote.startWallMs

/**
 * What to do, given both sides and the time.
 *
 * [RemoteState.Unknown] changes nothing. A phone that cannot reach the PC
 * still enforces its own session, and treating silence as "the PC has
 * nothing" would have it offering a session to a machine it never spoke to.
 */
fun syncAction(
    local: LocalSession?,
    remote: RemoteState,
    localEffectiveMs: Long,
    lastSharedStartWallMs: Long? = null,
): SyncAction {
    // From the effort banked here, not from the time since it started. A
    // session nobody has worked is still running however long ago it began,
    // which is the point: this decides whether there is anything to adopt,
    // and a session that had merely outlived its plan on the clock would
    // have read as finished and been replaced.
    val localRunning = local != null && local.settings.buildPlan()
        .snapshotAt(localEffectiveMs) != null

    // Whether the session running here is one the PC was also running, as
    // far as this device has ever seen. That single bit is the difference
    // between a session this phone started alone, which is worth offering,
    // and one the two were sharing until the PC's went away, which was
    // ended and must not be offered back.
    val wasShared = localRunning && lastSharedStartWallMs == local.start.wallMs

    return when {
        remote is RemoteState.Unknown -> SyncAction.NOTHING
        remote is RemoteState.Running && !localRunning -> SyncAction.ADOPT
        remote is RemoteState.Running && isSameSession(local!!, remote.session) ->
            SyncAction.IN_SYNC
        remote is RemoteState.Running -> SyncAction.CONFLICT
        wasShared -> SyncAction.END
        localRunning -> SyncAction.PUSH
        else -> SyncAction.NOTHING
    }
}

/**
 * Reads a /session payload, or returns null if it cannot be understood in full.
 *
 * Two answers only, the whole thing or nothing, for the same reason the
 * desktop's decode() has two: a half understood session would block the wrong
 * apps at the wrong time and look like the feature working.
 */
fun parseSessionPayload(json: String): RemoteSession? {
    val root = try {
        JSONObject(json)
    } catch (error: Exception) {
        return null
    }

    if (root.wholeNumberOrNull("protocol") != SYNC_PROTOCOL.toLong()) return null
    val session = root.optJSONObject("session") ?: return null

    val startWallMs = session.wholeNumberOrNull("start_wall_ms") ?: return null
    if (startWallMs < 0L) return null

    val settingsJson = session.optJSONObject("settings") ?: return null
    val defaults = FocusSettings()
    val settings = FocusSettings(
        focusMinutes = settingsJson.optInt("focus_minutes", defaults.focusMinutes),
        shortBreakMinutes = settingsJson.optInt("short_break_minutes", defaults.shortBreakMinutes),
        longBreakMinutes = settingsJson.optInt("long_break_minutes", defaults.longBreakMinutes),
        focusBlocksPerSet = settingsJson.optInt("focus_blocks_per_set", defaults.focusBlocksPerSet),
        sets = settingsJson.optInt("sets", defaults.sets),
    ).sanitized()

    val allowlist = root.optJSONObject("allowlist")
    val blocking = buildList {
        val freeze = allowlist?.optJSONArray("freeze")
        if (freeze != null) {
            for (index in 0 until freeze.length()) {
                freeze.optString(index, "").takeIf { it.isNotBlank() }?.let { add(it) }
            }
        }
    }

    val phase = root.optJSONObject("phase")
    return RemoteSession(
        effort = parseEffort(root.optJSONObject("effort")),
        day = parseDay(root.optJSONObject("day")),
        progress = parseProgress(root.optJSONObject("progress")),
        settings = settings,
        startWallMs = startWallMs,
        task = allowlist?.optString("task", "").orEmpty(),
        blocking = blocking,
        phaseKind = phase?.optString("kind")?.let(::phaseKindOf),
        phaseIndex = phase?.optInt("index", 0) ?: 0,
        totalPhases = phase?.optInt("total", 0) ?: 0,
        remainingMs = phase?.optLong("remaining_ms", 0L) ?: 0L,
    )
}

/**
 * The effort clock from a payload, or null.
 *
 * Null for anything not understood in full, like every other decoder here,
 * and the consequence of null is the safe one: with no clock to read, the
 * phone keeps the last one it stored and goes on blocking from that. A half
 * read clock that defaulted its fields to zero would restart the plan, which
 * is the one answer that must never come out of a parser.
 */
fun parseEffort(raw: JSONObject?): RemoteEffort? {
    if (raw == null) return null
    val effective = raw.wholeNumberOrNull("effective_ms") ?: return null
    val focusWall = raw.wholeNumberOrNull("focus_wall_ms") ?: return null
    val updated = raw.wholeNumberOrNull("updated_wall_ms") ?: return null
    if (effective < 0L || focusWall < 0L) return null
    return RemoteEffort(
        effectiveMs = effective,
        focusWallMs = focusWall,
        // Absent reads as not stalled, which is the modest claim: stalled is
        // only ever used to say something on screen, and saying nothing is
        // better than saying the wrong thing about a build that never sent it.
        stalled = raw.optBoolean("stalled", false),
        updatedWallMs = updated,
        movedWallMs = raw.wholeNumberOrNull("moved_wall_ms") ?: updated,
    )
}

/**
 * The effort clock as json, so the phone can keep it across a restart.
 *
 * The same shape the PC sends, so one parser reads both and a round trip
 * cannot drift from what arrives over the wire.
 */
fun effortToJson(effort: RemoteEffort): String = JSONObject()
    .put("effective_ms", effort.effectiveMs)
    .put("focus_wall_ms", effort.focusWallMs)
    .put("stalled", effort.stalled)
    .put("updated_wall_ms", effort.updatedWallMs)
    .put("moved_wall_ms", effort.movedWallMs)
    .toString()

/**
 * A day as json, so the phone can keep it and draw bars with the PC asleep.
 *
 * The same shape the PC sends, so one parser reads both and a round trip
 * cannot drift from what arrives over the wire. The allocations are not
 * written: they are derived, and writing them would be the one thing the
 * whole design avoids.
 */
fun dayToJson(day: Day): String {
    val tasks = org.json.JSONArray()
    for (task in day.tasks) {
        val sites = JSONObject()
            .put("domains", org.json.JSONArray(task.domains))
            .put("urls", org.json.JSONArray(task.urls))
        tasks.put(JSONObject().put("name", task.name).put("sites", sites))
    }
    return JSONObject()
        .put("daily_minutes", day.dailyMinutes)
        .put("tasks", tasks)
        .toString()
}

/** Today's figures as json, in the shape [parseProgress] reads. */
fun progressToJson(progress: ReportedProgress): String {
    val byTask = JSONObject()
    for ((name, ms) in progress.byTask) byTask.put(name, ms)
    return JSONObject()
        .put("day_start_wall_ms", progress.dayStartWallMs)
        .put("worked_ms", progress.workedMs)
        .put("by_task", byTask)
        .put("reported_wall_ms", progress.reportedWallMs)
        .put("chosen", progress.chosen)
        .toString()
}

/** A day from stored json, or an empty one. Never raises. */
fun dayFromJson(text: String?): Day =
    if (text.isNullOrBlank()) Day()
    else try {
        parseDay(JSONObject(text))
    } catch (error: Exception) {
        Day()
    }

/** Today's figures from stored json, or null. Never raises. */
fun progressFromJson(text: String?): ReportedProgress? =
    if (text.isNullOrBlank()) null
    else try {
        parseProgress(JSONObject(text))
    } catch (error: Exception) {
        null
    }


/**
 * The day's tasks from a payload, or an empty day.
 *
 * Never throws and never refuses the whole payload. A session with tasks this
 * build cannot read is still a session that has to be enforced, so a bad day
 * costs the bars and nothing else. That is the opposite of the rule for the
 * session itself, which is all or nothing, and deliberately so: the session
 * decides whether apps are frozen and the bars decide what a progress bar
 * looks like.
 */
fun parseDay(json: JSONObject?): Day {
    if (json == null) return Day()
    val tasks = mutableListOf<Task>()
    val array = json.optJSONArray("tasks")
    if (array != null) {
        for (index in 0 until array.length()) {
            val entry = array.optJSONObject(index) ?: continue
            // Not filtered here. sanitized() below drops unnamed tasks,
            // trims the rest, removes duplicates and caps the list, and a
            // second copy of the first of those rules was a line no test
            // could ever fail on: removing it changed nothing, because the
            // real guard is downstream.
            val name = entry.optString("name", "")
            val sites = entry.optJSONObject("sites")
            tasks.add(
                Task(
                    name = name,
                    domains = stringsFrom(sites?.optJSONArray("domains")),
                    urls = stringsFrom(sites?.optJSONArray("urls")),
                    // Absent means "work it out", which is what every payload
                    // written before the asks existed says by saying nothing,
                    // and what junk says too: a number that cannot be read is
                    // not a task asking for none of the day. Negative is
                    // zero, as on the laptop. Without this line the two
                    // devices would divide the same day differently, which is
                    // the one thing a mirrored calculation must never do.
                    minutes = entry.wholeNumberOrNull("minutes")
                        ?.let { maxOf(0L, it).coerceAtMost(Int.MAX_VALUE.toLong()).toInt() },
                )
            )
        }
    }
    val minutes = json.optInt("daily_minutes", DEFAULT_DAILY_MINUTES)
    return Day(tasks, clampDailyMinutes(minutes)).sanitized()
}

/**
 * Today's figures from a payload, or null.
 *
 * Null rather than zeroes for anything unreadable, for the same reason the
 * bars distinguish the two: a malformed report means the figure is unknown,
 * and a zero would be a claim about the person reading it.
 *
 * A report claiming more task time than time worked is refused whole rather
 * than trimmed, because there is no honest way to tell which of the two
 * numbers is the wrong one.
 */
fun parseProgress(json: JSONObject?): ReportedProgress? {
    if (json == null) return null
    val dayStart = json.wholeNumberOrNull("day_start_wall_ms") ?: return null
    val worked = (json.wholeNumberOrNull("worked_ms") ?: return null).coerceAtLeast(0L)
    val reported = json.wholeNumberOrNull("reported_wall_ms") ?: return null

    val byTask = mutableMapOf<String, Long>()
    val tasks = json.optJSONObject("by_task")
    if (tasks != null) {
        for (name in tasks.keys()) {
            val trimmed = name.trim()
            if (trimmed.isEmpty()) continue
            val ms = tasks.wholeNumberOrNull(name) ?: continue
            if (ms > 0L) byTask[trimmed] = ms
        }
    }
    if (byTask.values.sum() > worked) return null

    return ReportedProgress(
        dayStartWallMs = dayStart,
        workedMs = worked,
        byTask = byTask,
        reportedWallMs = reported,
        // Absent on a report from an older PC, which has to keep working:
        // the figures are the point and the current task is a decoration on
        // top of them. Empty then reads as "no bar is current", which is the
        // same thing the field says when nothing is chosen.
        chosen = json.optString("chosen", "").trim(),
    )
}

private fun stringsFrom(array: org.json.JSONArray?): List<String> {
    if (array == null) return emptyList()
    return buildList {
        for (index in 0 until array.length()) {
            array.optString(index, "").trim().takeIf { it.isNotEmpty() }?.let { add(it) }
        }
    }
}


/**
 * A field that is genuinely a whole number, or null.
 *
 * Not optInt or optLong, which both coerce: the string "1" becomes 1, and so
 * does 1.5. This parser promises either the whole payload or nothing, and a
 * field quietly accepted at the wrong type is how half of one gets through.
 * The desktop sends JSON integers, so anything else is a payload this build
 * should not be acting on.
 *
 * Internal rather than private since the effort clock, which is stored as
 * json of its own and has to be read back by the same rule. Copying four
 * lines into the other file would have been four lines that could come to
 * disagree about what a number is.
 */
internal fun JSONObject.wholeNumberOrNull(key: String): Long? = when (val value = opt(key)) {
    is Int -> value.toLong()
    is Long -> value
    else -> null
}

/**
 * The wire name of a phase, as a [PhaseKind].
 *
 * An unknown name is null rather than a guess. A newer PC inventing a phase
 * this build does not have should read as "nothing I can act on", not as
 * focus, which would hold apps for a reason this phone cannot explain.
 */
fun phaseKindOf(wire: String?): PhaseKind? = when (wire) {
    "focus" -> PhaseKind.FOCUS
    "short_break" -> PhaseKind.SHORT_BREAK
    "long_break" -> PhaseKind.LONG_BREAK
    else -> null
}

/** The wire name for a phase, so a push says the same words the PC uses. */
val PhaseKind.wireName: String
    get() = when (this) {
        PhaseKind.FOCUS -> "focus"
        PhaseKind.SHORT_BREAK -> "short_break"
        PhaseKind.LONG_BREAK -> "long_break"
    }

/**
 * What came back from the PC.
 *
 * A sealed type rather than a nullable session, because "there is no session
 * running on the PC" and "I could not ask" are different facts that lead to
 * different behaviour, and a null would make them the same. That is the
 * mistake the block screen made on the phone once already.
 */
sealed interface ApiResult {
    /**
     * The PC answered. [session] is null when it has no session running.
     *
     * [tabs] is carried beside it rather than inside it, because the tabs
     * are a fact about the browser and arrive whether or not a session is
     * running. Folding them into the session would lose them in exactly the
     * case they are most wanted: the laptop idle with an article open.
     */
    data class Ok(
        val session: RemoteSession?,
        val tabs: OpenTabs? = null,
        /**
         * The PC's rendezvous, beside the session for the same reason the
         * tabs are: it is a fact about that machine and arrives whether or
         * not a session is running.
         *
         * Null means the PC never mentioned it, which is what a build older
         * than the relay does. Empty means it mentioned it and has none.
         * The two are different instructions and [relayToAdopt] keeps them
         * apart: one changes nothing, the other clears what is stored.
         */
        val relay: String? = null,
    ) : ApiResult

    /** The token was wrong or missing. Pairing needs redoing. */
    data object Unauthorised : ApiResult

    /** The PC already has a session, so it would not take this one. */
    data class Conflict(val session: RemoteSession?) : ApiResult

    /** Anything else: no route to the host, a timeout, a reply in a shape this build cannot read. */
    data class Failed(val reason: String) : ApiResult
}

/**
 * Reads an HTTP status and body into a result, as a pure function.
 *
 * Worth separating from the socket work because the mapping is where the
 * meaning is. A 200 whose body cannot be parsed is a failure rather than an
 * empty session, since treating it as empty would have the phone quietly
 * adopt nothing and report success.
 */
/**
 * The rendezvous the PC named, or null if it named none.
 *
 * Null and empty are different answers and the caller acts on the
 * difference, so this does not flatten them: a PC older than the relay has
 * no such key and must not be read as one saying it has no relay.
 */
fun parseRelay(json: String): String? {
    val root = try {
        JSONObject(json)
    } catch (error: Exception) {
        return null
    }
    if (!root.has("relay") || root.isNull("relay")) return null
    return root.optString("relay", "").trim()
}

fun readSessionResponse(status: Int, body: String): ApiResult = when (status) {
    200 -> {
        val parsed = parseSessionPayload(body)
        // Read from the same body either way, and never from the session.
        val tabs = parseOpenTabs(body)
        val relay = parseRelay(body)
        when {
            parsed != null -> ApiResult.Ok(parsed, tabs, relay)
            // A deliberate "nothing here" says so in the payload, and that is
            // the one case where failing to parse a session is not an error.
            looksLikeNoSession(body) -> ApiResult.Ok(null, tabs, relay)
            else -> ApiResult.Failed("the reply could not be read")
        }
    }
    401, 403 -> ApiResult.Unauthorised
    409 -> ApiResult.Conflict(parseSessionPayload(body))
    405 -> ApiResult.Failed("the PC refused that; ending a session needs root on it")
    // The PC was offered a session whose plan had already run out. It can
    // only happen with a long gap between the two devices, and saying so is
    // the honest answer: nothing is running there, and this phone's own copy
    // is about to finish for the same reason.
    410 -> ApiResult.Failed("that session had already finished, so the PC did not take it")
    in 500..599 -> ApiResult.Failed("the PC reported an error ($status)")
    else -> ApiResult.Failed("unexpected reply from the PC ($status)")
}

/**
 * Whether a 200 body is the PC saying it has no session, as opposed to
 * something this build cannot read.
 *
 * Checked positively, by finding the protocol and an explicitly null session,
 * rather than by failing to parse. Anything else that happens not to parse is
 * a failure, not an empty answer.
 */
fun looksLikeNoSession(body: String): Boolean {
    val root = try {
        JSONObject(body)
    } catch (error: Exception) {
        return false
    }
    val protocol = root.opt("protocol")
    if (protocol !is Int && protocol !is Long) return false
    if ((protocol as Number).toInt() != SYNC_PROTOCOL) return false
    return root.has("session") && root.isNull("session")
}

/**
 * How often this phone tells the laptop what it has watched you do.
 *
 * Fifteen seconds, three samples apart, because every one of these is a radio
 * wake on a phone in your pocket and the sample itself is not. Nothing is
 * lost by the wider interval: the claim is the total since the session began,
 * so sending it less often sends the same number later rather than a smaller
 * one. What it costs is the laptop's copy of the clock trailing the phone's
 * by up to this much, which shows as a block boundary reached on the laptop a
 * few seconds after the phone reached it.
 */
const val CLAIM_EVERY_MS = 15_000L

/**
 * What this phone has told the laptop about this session so far.
 *
 * A value rather than three fields on the service, because the decision it
 * carries is the whole of the sending policy and every part of it is wrong in
 * a way nothing would report. Sending too often costs the radio. Sending an
 * unchanged total does something worse than waste a request: it keeps this
 * phone's claim fresh, and freshness is how the laptop tells a device that is
 * watching you from one you put face down on the desk. A phone that has seen
 * nothing for two minutes is supposed to drop out of the maximum rather than
 * hold it up.
 *
 * [claimedMs] starts below zero on purpose. Zero is a real total, the one a
 * session has before you have touched anything, and a session that starts
 * paired should say so once rather than waiting to have earned something.
 */
data class Claiming(
    val sessionStartWallMs: Long = 0L,
    val claimedMs: Long = -1L,
    val attemptedAtMs: Long = 0L,
) {

    /**
     * This, or a clean one when the session is not the one it is about.
     *
     * Without the reset a new session would be held back until it had earned
     * more than the last one did, which for a long first session is most of
     * an afternoon.
     */
    fun forSession(sessionStartWallMs: Long): Claiming =
        if (sessionStartWallMs == this.sessionStartWallMs) this
        else Claiming(sessionStartWallMs = sessionStartWallMs)

    /**
     * Whether there is anything worth sending, this long after booting.
     *
     * [nowRealtimeMs] is elapsedRealtime, so the interval is measured on a
     * clock that cannot be wound. The first claim of a session goes at once:
     * nothing has been attempted, so there is no interval to be inside yet.
     */
    fun worthSending(
        witnessedMs: Long,
        nowRealtimeMs: Long,
        everyMs: Long = CLAIM_EVERY_MS,
    ): Boolean {
        if (witnessedMs <= claimedMs) return false
        if (attemptedAtMs == 0L) return true
        return nowRealtimeMs - attemptedAtMs >= everyMs
    }

    /**
     * Attempted, whether or not it lands.
     *
     * Recorded before the request rather than after it, so a laptop that is
     * switched off is asked again at the interval rather than on every
     * sample. Retrying every five seconds through an afternoon of no laptop
     * is the radio bill with none of the benefit, and the claim being
     * cumulative is what makes the wait free.
     */
    fun attempted(nowRealtimeMs: Long): Claiming = copy(attemptedAtMs = nowRealtimeMs)

    /** Taken by the laptop, so this total need not be sent again. */
    fun took(witnessedMs: Long): Claiming = copy(claimedMs = maxOf(claimedMs, witnessedMs))
}

/**
 * The body to send when telling the PC what this phone has watched you do.
 *
 * One block and nothing else. The route it goes to also takes the day's
 * figures, and the daemon refuses those from anything but its own machine, so
 * sending them would be sending something certain to be thrown away. What
 * this carries is the narrow thing a phone is genuinely the authority on:
 * what happened on the phone.
 *
 * Cumulative since the session began, never a figure for the last window.
 * The daemon subtracts what it has already credited, so a request that is
 * dropped, duplicated or delivered out of order costs nothing: the next one
 * says the same total and the arithmetic lands in the same place. A
 * per-window figure would need every window to arrive exactly once, which is
 * not a promise a phone on wifi can keep.
 *
 * Keyed by the session's start time, which is identity on both devices. A
 * claim about a session the PC is not running is dropped there rather than
 * being argued about here.
 *
 * Clamped at zero because a negative total is not a smaller claim, it is a
 * broken one, and the clamp is cheaper than reasoning about what the daemon
 * would do with it. The daemon clamps too, and has to: it does not trust
 * this phone, and this is not where that trust is established.
 */
fun effortClaimBody(sessionStartWallMs: Long, workedMs: Long): String = JSONObject()
    .put(
        "effort",
        JSONObject()
            .put("session_start_wall_ms", sessionStartWallMs)
            .put("worked_ms", maxOf(0L, workedMs)),
    )
    .toString()

/** The body to send when offering this phone's session to the PC. */
fun startRequestBody(
    settings: FocusSettings,
    /**
     * When this session actually began, in wall clock milliseconds.
     *
     * Not optional, and not defaulted to the current time, because leaving
     * it out is precisely the bug this closes: the PC used to stamp an
     * arriving session with its own clock, so the few seconds it takes to
     * reach the PC were thrown away and the plan began again from zero in
     * front of you. A caller that has a session has its start time; there is
     * nothing here for a default to stand in for.
     */
    startWallMs: Long,
    /**
     * The task this session claims, or empty for one that claims none.
     *
     * The PC takes this as its own standing choice through adopt_choice, so
     * the hours land on the same task on both machines. Sending nothing here
     * is what made a phone started session tracked against nothing at all.
     */
    task: String,
    blocking: Collection<String>,
    day: Day = Day(),
): String {
    val s = settings.sanitized()
    val settingsJson = JSONObject()
        .put("focus_minutes", s.focusMinutes)
        .put("short_break_minutes", s.shortBreakMinutes)
        .put("long_break_minutes", s.longBreakMinutes)
        .put("focus_blocks_per_set", s.focusBlocksPerSet)
        .put("sets", s.sets)
    val allowlistJson = JSONObject()
        .put("task", task)
        .put("freeze", org.json.JSONArray(blocking.toList()))
    return JSONObject()
        .put("settings", settingsJson)
        .put("allowlist", allowlistJson)
        // The one fact that makes this a shared session rather than a new
        // one. The PC honours it through offered_start, refusing only a time
        // in the future, so adopting the reply afterwards lands on the same
        // start rather than a later one.
        .put("start_wall_ms", startWallMs)
        // The day goes with it, always, even when it is empty. The daemon
        // runs as root and cannot read the config in your home: sudo
        // focusctl resolves that through SUDO_USER and a service started at
        // boot has no such thing. So a session started from the phone
        // carries the task list the phone was given by the PC in the first
        // place, and without it the bars on both devices read "no tasks
        // set" until the next session started from the PC.
        .put("day", JSONObject(dayToJson(day)))
        .toString()
}

/** A host and port, as something to connect to. */
data class AddressParts(val host: String, val port: Int)

/**
 * Makes sense of whatever gets pasted as the PC's address.
 *
 * `focusctl pair` prints an address on one line and a port on another, and a
 * curl command containing both, so what arrives here could reasonably be any
 * of them. Refusing anything but a bare host would be technically defensible
 * and annoying.
 *
 * Handled: a bare host or IPv4 literal, host:port, a bracketed IPv6 literal
 * with or without a port, a bare IPv6 literal, and any of those wrapped in a
 * http:// URL with a trailing path. Returns null when there is no host left
 * after all that, rather than an empty one.
 */
fun parseAddress(text: String, defaultPort: Int = 46337): AddressParts? {
    var rest = text.trim().trim('"', '\'')
    if (rest.isEmpty()) return null

    // A scheme and anything after the authority are both noise here.
    rest = rest.substringAfter("://", rest)
    rest = rest.substringBefore('/')
    if (rest.isEmpty()) return null

    if (rest.startsWith('[')) {
        val closing = rest.indexOf(']')
        if (closing <= 1) return null
        val host = rest.substring(1, closing)
        val tail = rest.substring(closing + 1)
        val port = if (tail.startsWith(':')) tail.drop(1).toIntOrNull() ?: return null else defaultPort
        return finish(host, port)
    }

    // An unbracketed IPv6 literal has several colons, so a trailing :port
    // cannot be told apart from part of the address. Treated as a bare host.
    if (rest.count { it == ':' } > 1) return finish(rest, defaultPort)

    val host = rest.substringBefore(':')
    val portText = rest.substringAfter(':', "")
    val port = if (portText.isEmpty()) defaultPort else portText.toIntOrNull() ?: return null
    return finish(host, port)
}

private fun finish(host: String, port: Int): AddressParts? {
    if (host.isBlank()) return null
    if (port !in 1..65535) return null
    return AddressParts(host.trim(), port)
}

/**
 * Tidies a pasted token.
 *
 * Pasting from a terminal brings along quotes and newlines often enough to be
 * worth handling here rather than letting it fail as a wrong token, which is
 * the least informative way for this to go wrong.
 */
fun cleanToken(text: String): String = text.trim().trim('"', '\'').trim()

/**
 * One address a service answered with, reduced to what matters for choosing.
 *
 * Flags rather than an InetAddress, so picking between them is a function
 * over values and the awkward cases can be written down. The awkward cases
 * are real: avahi advertises on loopback as well, and 127.0.0.1 found over
 * the network means this phone rather than the PC.
 */
data class AddressCandidate(
    val literal: String,
    val isIpv4: Boolean,
    val isLoopback: Boolean = false,
    val isLinkLocal: Boolean = false,
    val isAnyLocal: Boolean = false,
) {
    val isUsable: Boolean get() = literal.isNotBlank() && !isLoopback && !isAnyLocal && !isLinkLocal
}

/**
 * The address worth trying, out of everything a service offered.
 *
 * IPv4 is preferred over IPv6, which is not a statement about the protocols.
 * It is that a home router hands out IPv4 that works and IPv6 that sometimes
 * does, and this choice was made after watching the phone resolve the PC's
 * IPv6 address first and then fail to connect, because the daemon was bound
 * to 0.0.0.0 and refused it. The daemon serves both families now, so this is
 * no longer load bearing for that case, and it is still the right order: a
 * phone that picks the address more likely to answer asks fewer questions of
 * whoever is holding it.
 *
 * Loopback, link local and wildcard addresses are dropped outright. A link
 * local IPv6 address needs a scope id to be usable at all, and loopback found
 * over the network is this device.
 */
fun preferredAddress(candidates: List<AddressCandidate>): String? {
    val usable = candidates.filter { it.isUsable }
    return usable.firstOrNull { it.isIpv4 }?.literal ?: usable.firstOrNull()?.literal
}

// -- pairing with a code ---------------------------------------------------

/**
 * How many digits a pairing code has. DIGITS in core/pairing.py, and the
 * two are checked against each other by a test, because a phone that asks
 * for five would refuse every code a PC ever shows.
 */
const val CODE_DIGITS = 6

/**
 * What came back from offering a code to a PC.
 *
 * [Refused] is kept apart from [Failed] because they send a person to
 * different places. Refused means the PC answered and said no, and its
 * words say which no it was: nobody opened a window, the code has expired,
 * that is not the code. Failed means nothing answered, which is a question
 * about cables and wifi and not about what was typed.
 */
sealed interface PairResult {
    data class Ok(val token: String) : PairResult
    data class Refused(val why: String) : PairResult
    data class Failed(val why: String) : PairResult
}

/** The PC's answer to a code, as a value. */
fun readPairResponse(status: Int, body: String): PairResult = when (status) {
    200 -> {
        val token = try {
            JSONObject(body).optString("token", "").trim()
        } catch (error: Exception) {
            ""
        }
        if (token.isEmpty()) PairResult.Failed("the PC's answer could not be read")
        else PairResult.Ok(token)
    }
    // Every refusal is a 403 and the words carry which one, on purpose: a
    // status that told a guesser apart from a latecomer would be free help.
    403 -> {
        val why = try {
            JSONObject(body).optString("error", "").trim()
        } catch (error: Exception) {
            ""
        }
        PairResult.Refused(why.ifEmpty { "that code was not accepted" })
    }
    404, 405 -> PairResult.Failed("that PC is too old to pair with a code")
    else -> PairResult.Failed("unexpected reply from the PC ($status)")
}
