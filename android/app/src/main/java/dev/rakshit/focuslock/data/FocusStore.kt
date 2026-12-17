package dev.rakshit.focuslock.data

import android.content.Context
import android.os.SystemClock
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import dev.rakshit.focuslock.core.ActivityRecord
import dev.rakshit.focuslock.core.FocusSettings
import dev.rakshit.focuslock.core.OpenTabs
import dev.rakshit.focuslock.core.openTabsToJson
import dev.rakshit.focuslock.core.parseOpenTabs
import dev.rakshit.focuslock.core.decodeRecords
import dev.rakshit.focuslock.core.encodeRecords
import dev.rakshit.focuslock.core.progressToJson
import dev.rakshit.focuslock.core.progressFromJson
import dev.rakshit.focuslock.core.dayToJson
import dev.rakshit.focuslock.core.dayFromJson
import dev.rakshit.focuslock.core.EffortClock
import dev.rakshit.focuslock.core.RemoteEffort
import dev.rakshit.focuslock.core.clockToJson
import dev.rakshit.focuslock.core.parseClock
import dev.rakshit.focuslock.core.startedClock
import dev.rakshit.focuslock.core.ReportedProgress
import dev.rakshit.focuslock.core.Session
import dev.rakshit.focuslock.core.parseEffort
import dev.rakshit.focuslock.core.Chosen
import dev.rakshit.focuslock.core.Day
import dev.rakshit.focuslock.core.SessionStart
import dev.rakshit.focuslock.core.blockedFor
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.focusDataStore: DataStore<Preferences> by preferencesDataStore(name = "focuslock")

/**
 * A running session carries its own copy of the settings it started with, so
 * editing the durations halfway through cannot rewrite a plan that is already
 * under way.
 */
data class ActiveSession(val start: SessionStart, val settings: FocusSettings)

/**
 * Whether the session has been read back from storage yet, said out loud.
 *
 * A bare nullable cannot carry this: null would have to mean both "no session"
 * and "not read yet", and a reader that guesses wrong acts on a session it only
 * thinks is absent.
 */
sealed interface SessionState {
    data object Loading : SessionState
    data class Loaded(val session: ActiveSession?) : SessionState
}

/**
 * Where the PC is and how to prove we are allowed to ask it.
 *
 * The address is remembered alongside the token so the phone can reach the PC
 * without discovery every time, and discovery is only needed when that
 * address stops answering. Addresses move, tokens do not.
 */
/**
 * Who is signed in, as this phone knows it.
 *
 * Separate from [Pairing] because the two are answers to different
 * questions and have different lifetimes. The pairing says which PC and
 * survives signing out; this says who is paying and survives forgetting
 * the PC. Folding them together would mean a laptop you could not reach
 * because you had not signed in to anything, which is exactly the thing
 * the local rungs exist to avoid.
 */
data class Account(
    val session: Session,
    /** Learnt from the project after signing in, so empty at first. */
    val email: String = "",
)

data class Pairing(
    val token: String = "",
    val host: String = "",
    val port: Int = 0,
    /**
     * The rendezvous, as a whole URL, or empty.
     *
     * Kept beside the address rather than inside it because it is a
     * different kind of thing: the address is where the PC was last seen on
     * a network this phone was also on, and this is where to leave a message
     * for it when it is not. Empty is the ordinary case and means the ladder
     * has three rungs instead of four.
     */
    val relay: String = "",
) {
    val isPaired: Boolean get() = token.isNotBlank()
    val hasAddress: Boolean get() = host.isNotBlank() && port > 0
}

class FocusStore(context: Context) {

    private val dataStore = context.applicationContext.focusDataStore

    private object Keys {
        val focus = intPreferencesKey("focus_minutes")
        val shortBreak = intPreferencesKey("short_break_minutes")
        val longBreak = intPreferencesKey("long_break_minutes")
        val blocks = intPreferencesKey("focus_blocks_per_set")
        val sets = intPreferencesKey("sets")
        val blockedPackages = stringSetPreferencesKey("blocked_packages")

        val startWall = longPreferencesKey("session_start_wall")
        val startRealtime = longPreferencesKey("session_start_realtime")
        val sessionFocus = intPreferencesKey("session_focus_minutes")
        val sessionShortBreak = intPreferencesKey("session_short_break_minutes")
        val sessionLongBreak = intPreferencesKey("session_long_break_minutes")
        val sessionBlocks = intPreferencesKey("session_blocks")
        val sessionSets = intPreferencesKey("session_sets")

        val pairToken = stringPreferencesKey("pair_token")
        val pairHost = stringPreferencesKey("pair_host")
        val pairPort = intPreferencesKey("pair_port")
        val pairRelay = stringPreferencesKey("pair_relay")

        // The account, which is a different thing from the pairing and is
        // kept apart from it on purpose. Forgetting a PC must not sign you
        // out, and signing out must not forget your PC: one is about
        // reaching a machine, the other is about who is paying.
        val acctAccess = stringPreferencesKey("account_access")
        val acctRefresh = stringPreferencesKey("account_refresh")
        val acctUntil = longPreferencesKey("account_until")
        val acctEmail = stringPreferencesKey("account_email")

        // The day and today's figures as the PC last reported them. Kept so
        // the bars survive the laptop sleeping: the phone draws from what it
        // was last told rather than from nothing, and the figures carry when
        // they were said so a stale one can be shown as stale.
        val dayJson = stringPreferencesKey("remote_day_json")
        val progressJson = stringPreferencesKey("remote_progress_json")

        //: This phone's effort clock, and whose session it belongs to.
        //
        // Its own clock rather than a copy of the laptop's. It advances here
        // from what this phone saw you do, and it is raised to the laptop's
        // figure whenever that one is larger: the same maximum the daemon
        // takes over its reporters, because the two are watching one person
        // and whichever saw more of you is the one to believe. It is never
        // lowered, so the two converge upward and the phase index cannot go
        // backwards.
        //
        // Two keys, and the second is what makes a leftover worthless. A
        // clock whose session is not the running one is ignored outright
        // rather than read, which is the rule the laptop keeps in the file
        // it writes: without it, a stale figure would give a fresh session
        // a head start, and the whole point of this number is that nothing
        // can hand you a block you did not work for.
        val effortJson = stringPreferencesKey("effort_clock_json")
        val effortStart = longPreferencesKey("effort_clock_start")

        // The start time of a session this phone and the PC were both in.
        // Absence of a remote session means two things, ended and never
        // existed, and this is what tells them apart.
        val sharedStart = longPreferencesKey("shared_session_start")

        //: What the PC is holding, in the PC's own names.
        //
        // Kept in its names rather than translated on arrival, because the
        // translation can improve between one release and the next and a
        // list stored already translated would keep whatever the old map
        // made of it. It is also what gets sent back when this phone offers
        // a session, so the PC gets process names it can actually freeze.
        val remoteFreeze = stringSetPreferencesKey("remote_freeze")

        // The task you said you are on, and when you said it.
        //
        // Two keys rather than one blob, because the timestamp is the part
        // that has to be readable on its own: it is what expires the choice
        // at midnight, and a stored name with no usable time is garbage
        // rather than a decision. An empty name with a good time is a real
        // answer, and means a deliberate "not a task" session.
        val choiceName = stringPreferencesKey("choice_name")
        val choiceSetWall = longPreferencesKey("choice_set_wall")

        //: The phone's own tracked hours, as the JSON in core/Activity.kt.
        //
        // One blob rather than a key per session, because it is read and
        // written whole and nothing ever asks for one session out of it. The
        // laptop keeps the same shape in a file in your home.
        val activityRecords = stringPreferencesKey("activity_records")

        //: The tabs the laptop last said were open, as the JSON in
        // core/Tabs.kt. Kept so the list survives the app being closed and
        // the laptop going to sleep, and stale-checked when it is shown
        // rather than when it is stored.
        val openTabs = stringPreferencesKey("open_tabs")

        //: Whether this phone follows the laptop's active tab by opening it.
        // Off until you turn it on, and it stays that way: a setting that
        // takes over the screen is not one to arrive switched on.
        val mirroring = booleanPreferencesKey("mirror_tabs")
    }

    val settings: Flow<FocusSettings> = dataStore.data.map { it.readSettings() }

    /** The apps you picked on this phone, and only those. */
    val ownBlockedPackages: Flow<Set<String>> =
        dataStore.data.map { it[Keys.blockedPackages] ?: emptySet() }

    /** What the PC is holding, in its own process names. */
    val remoteFreeze: Flow<Set<String>> =
        dataStore.data.map { it[Keys.remoteFreeze] ?: emptySet() }

    /**
     * Everything to block during a focus phase: yours and the PC's.
     *
     * The blocker reads this one rather than [ownBlockedPackages], so a
     * session started on the laptop holds the same things here without
     * anyone picking them twice. The picker screen reads the other, so the
     * PC's list cannot end up saved as your own and outlive the session.
     */
    val blockedPackages: Flow<Set<String>> =
        dataStore.data.map {
            blockedFor(
                own = it[Keys.blockedPackages] ?: emptySet(),
                remoteFreeze = it[Keys.remoteFreeze] ?: emptySet(),
            )
        }

    val activeSession: Flow<ActiveSession?> = dataStore.data.map { it.readSession() }

    /** The task you said you are on, or null if you have not said. */
    val chosen: Flow<Chosen?> = dataStore.data.map { it.readChosen() }

    /** [activeSession], but a reader can tell "not read yet" from "no session". */
    val pairing: Flow<Pairing> = dataStore.data.map { it.readPairing() }

    /** The signed in account, or null if nobody is signed in. */
    val account: Flow<Account?> = dataStore.data.map { it.readAccount() }

    /** The day's tasks as the PC last described them, or an empty day. */
    val day: Flow<Day> = dataStore.data.map { dayFromJson(it[Keys.dayJson]) }

    /** Today's figures as the PC last reported them, or null. */
    val progress: Flow<ReportedProgress?> =
        dataStore.data.map { progressFromJson(it[Keys.progressJson]) }

    /**
     * This phone's own tracked hours, every session it has kept.
     *
     * Separate from [progress], which is what the laptop says about its own
     * hours. The two are never added together: a second spent at the desk
     * with the phone in your hand is one second, and summing two devices'
     * figures would turn it into two. Which one is shown is decided where it
     * is shown, in the bars.
     */
    val activityRecords: Flow<List<ActivityRecord>> =
        dataStore.data.map { decodeRecords(it[Keys.activityRecords]) }

    /** Whether to follow the laptop's active tab. Off unless turned on. */
    val mirroring: Flow<Boolean> = dataStore.data.map { it[Keys.mirroring] ?: false }

    /** What the laptop last said was open in its browser, or null. */
    val openTabs: Flow<OpenTabs?> =
        dataStore.data.map { raw -> raw[Keys.openTabs]?.let { parseOpenTabs(it) } }

    /**
     * The effort clock for the running session, or null.
     *
     * Null covers every way of not having one: no session, none kept yet, one
     * about some other session, and a stored value that could not be read.
     * They are deliberately one answer, because the phone does the same thing
     * in all of them, which is to treat the session as being at its
     * beginning: a focus phase, so blocked.
     *
     * What it must never do is read null as elapsed time. That would be the
     * escape hatch this design closes, since walking out of wifi would then
     * end a block.
     */
    val effort: Flow<EffortClock?> = dataStore.data.map { it.readEffort() }

    val sessionState: Flow<SessionState> =
        dataStore.data.map { SessionState.Loaded(it.readSession()) }

    suspend fun settingsNow(): FocusSettings = dataStore.data.first().readSettings()

    suspend fun activeSessionNow(): ActiveSession? = dataStore.data.first().readSession()

    suspend fun pairingNow(): Pairing = dataStore.data.first().readPairing()

    suspend fun dayNow(): Day = dayFromJson(dataStore.data.first()[Keys.dayJson])

    suspend fun chosenNow(): Chosen? = dataStore.data.first().readChosen()

    suspend fun effortNow(): EffortClock? = dataStore.data.first().readEffort()

    /**
     * Writes this phone's clock down, if it is about the running session.
     *
     * The identity check is here rather than only on the way out, because a
     * clock written against a session that has already ended would sit in
     * storage waiting to be checked, and the fewer places a stale figure can
     * exist the better. Never lowered either: the stored figure wins if it is
     * larger, so two writers racing cannot move the phase backwards.
     */
    suspend fun saveEffortClock(clock: EffortClock) {
        dataStore.edit { prefs ->
            val session = prefs.readSession() ?: return@edit
            if (!clock.belongsTo(session.start.wallMs)) return@edit
            val stored = parseClock(prefs[Keys.effortJson])
                ?.takeIf { it.belongsTo(session.start.wallMs) }
            if (stored != null && stored.effectiveMs > clock.effectiveMs) return@edit
            prefs[Keys.effortJson] = clockToJson(clock)
            prefs[Keys.effortStart] = session.start.wallMs
        }
    }

    /**
     * How far through the plan the running session is, in milliseconds.
     *
     * The one place the phone turns "I have not been told" into a number,
     * and it turns it into zero: the beginning of the plan, which holds a
     * focus phase rather than releasing it. Reading elapsed time instead
     * would be the escape hatch this whole design closes, since walking out
     * of wifi would then end a block.
     */
    suspend fun effectiveNow(): Long = effortNow()?.effectiveMs ?: 0L

    /**
     * Records what you are working on.
     *
     * Not cleared when a session ends. The choice is a standing one and should
     * survive a session, a break and a walk to the kitchen; choiceState
     * expires it at the day boundary instead, because yesterday's choice is
     * not evidence about today.
     */
    suspend fun setChoice(chosen: Chosen) {
        dataStore.edit { prefs ->
            prefs[Keys.choiceName] = chosen.name.trim()
            prefs[Keys.choiceSetWall] = chosen.setWallMs
        }
    }

    suspend fun clearChoice() {
        dataStore.edit { prefs ->
            prefs.remove(Keys.choiceName)
            prefs.remove(Keys.choiceSetWall)
        }
    }

    suspend fun blockedPackagesNow(): Set<String> {
        val prefs = dataStore.data.first()
        return blockedFor(
            own = prefs[Keys.blockedPackages] ?: emptySet(),
            remoteFreeze = prefs[Keys.remoteFreeze] ?: emptySet(),
        )
    }

    /** What the PC is holding, to hand straight back when offering a session. */
    suspend fun remoteFreezeNow(): Set<String> =
        dataStore.data.first()[Keys.remoteFreeze] ?: emptySet()

    suspend fun updateSettings(transform: (FocusSettings) -> FocusSettings) {
        dataStore.edit { prefs ->
            val next = transform(prefs.readSettings()).sanitized()
            prefs[Keys.focus] = next.focusMinutes
            prefs[Keys.shortBreak] = next.shortBreakMinutes
            prefs[Keys.longBreak] = next.longBreakMinutes
            prefs[Keys.blocks] = next.focusBlocksPerSet
            prefs[Keys.sets] = next.sets
        }
    }

    suspend fun setBlockedPackages(packages: Set<String>) {
        dataStore.edit { it[Keys.blockedPackages] = packages }
    }

    /** Records the start of a session and freezes the settings it runs with. */
    suspend fun startSession(start: SessionStart) {
        dataStore.edit { prefs ->
            val current = prefs.readSettings()
            prefs[Keys.startWall] = start.wallMs
            prefs[Keys.startRealtime] = start.realtimeMs
            prefs[Keys.sessionFocus] = current.focusMinutes
            prefs[Keys.sessionShortBreak] = current.shortBreakMinutes
            prefs[Keys.sessionLongBreak] = current.longBreakMinutes
            prefs[Keys.sessionBlocks] = current.focusBlocksPerSet
            prefs[Keys.sessionSets] = current.sets
        }
    }

    /**
     * Records a session that began on the PC, with the PC's settings rather
     * than this phone's.
     *
     * Separate from [startSession] on purpose. That one freezes whatever is
     * configured here, which is right for a session this phone started and
     * wrong for one it is adopting: the plan has to be the plan the other
     * device is already running, or the two will disagree about when a break
     * starts while both insisting they are in sync.
     */
    suspend fun adoptSession(
        start: SessionStart,
        settings: FocusSettings,
        effort: RemoteEffort? = null,
    ) {
        val frozen = settings.sanitized()
        dataStore.edit { prefs ->
            // Adopted with the session, and this is the biggest behavioural
            // change in the sync path. A session is two numbers and the
            // effort banked into it; adopting the first two and not the
            // third would restart a plan the laptop is an hour into, so the
            // phone would hold a focus phase the laptop had long finished.
            if (effort == null) {
                prefs.remove(Keys.effortJson)
                prefs.remove(Keys.effortStart)
            } else {
                prefs[Keys.effortJson] = clockToJson(
                    startedClock(start.wallMs, start.wallMs, start.realtimeMs)
                        .raisedTo(effort, System.currentTimeMillis(), SystemClock.elapsedRealtime())
                )
                prefs[Keys.effortStart] = start.wallMs
            }
            prefs[Keys.startWall] = start.wallMs
            prefs[Keys.startRealtime] = start.realtimeMs
            prefs[Keys.sessionFocus] = frozen.focusMinutes
            prefs[Keys.sessionShortBreak] = frozen.shortBreakMinutes
            prefs[Keys.sessionLongBreak] = frozen.longBreakMinutes
            prefs[Keys.sessionBlocks] = frozen.focusBlocksPerSet
            prefs[Keys.sessionSets] = frozen.sets
        }
    }

    /**
     * Remember what the PC said, so the bars work with it asleep.
     *
     * A day with no tasks is still written, because the PC having no tasks
     * is a fact worth keeping: not writing it would leave yesterday's list
     * on screen after it was cleared on the other machine.
     */
    suspend fun rememberRemote(
        day: Day,
        progress: ReportedProgress?,
        freeze: Collection<String> = emptyList(),
        effort: RemoteEffort? = null,
        effortSessionStartWallMs: Long = 0L,
        nowWallMs: Long = System.currentTimeMillis(),
        nowRealtimeMs: Long = SystemClock.elapsedRealtime(),
    ) {
        dataStore.edit { prefs ->
            prefs[Keys.dayJson] = dayToJson(day)
            // Raised, never overwritten. The laptop not having heard about
            // work done on this phone is not evidence that it did not
            // happen, so a smaller figure from there leaves this clock
            // alone; a larger one is believed, because it saw more of you.
            //
            // Only ever with the session it is about. A clock with no
            // session named is one that cannot be checked, so it is not kept
            // at all, and a report that carried none must not erase the last
            // good figure.
            if (effort != null && effortSessionStartWallMs > 0L) {
                val mine = parseClock(prefs[Keys.effortJson])
                    ?.takeIf { it.belongsTo(effortSessionStartWallMs) }
                    ?: startedClock(effortSessionStartWallMs, nowWallMs, nowRealtimeMs)
                prefs[Keys.effortJson] =
                    clockToJson(mine.raisedTo(effort, nowWallMs, nowRealtimeMs))
                prefs[Keys.effortStart] = effortSessionStartWallMs
            }
            // Written even when empty, which is the case that matters: a PC
            // holding nothing has to clear this, or the phone keeps holding
            // whatever the last session held.
            prefs[Keys.remoteFreeze] = freeze.filter { it.isNotBlank() }.toSet()
            if (progress == null) {
                prefs.remove(Keys.progressJson)
            } else {
                prefs[Keys.progressJson] = progressToJson(progress)
            }
        }
    }

    /** The session this phone and the PC were last both in, or null. */
    suspend fun setMirroring(on: Boolean) {
        dataStore.edit { it[Keys.mirroring] = on }
    }

    suspend fun mirroringNow(): Boolean = dataStore.data.first()[Keys.mirroring] ?: false

    suspend fun openTabsNow(): OpenTabs? =
        dataStore.data.first()[Keys.openTabs]?.let { parseOpenTabs(it) }

    suspend fun rememberOpenTabs(tabs: OpenTabs) {
        val encoded = openTabsToJson(tabs)
        dataStore.edit { it[Keys.openTabs] = encoded }
    }

    suspend fun activityRecordsNow(): List<ActivityRecord> =
        decodeRecords(dataStore.data.first()[Keys.activityRecords])

    /**
     * Writes the tracked hours back.
     *
     * Whole rather than merged, because the tracker holds the authoritative
     * copy in memory while a session runs and two writers would be two
     * answers. Nothing else writes this key.
     */
    suspend fun saveActivityRecords(records: Collection<ActivityRecord>) {
        val encoded = encodeRecords(records)
        dataStore.edit { it[Keys.activityRecords] = encoded }
    }

    suspend fun lastSharedStartNow(): Long? =
        dataStore.data.first()[Keys.sharedStart]

    suspend fun rememberSharedSession(startWallMs: Long) {
        dataStore.edit { it[Keys.sharedStart] = startWallMs }
    }

    suspend fun forgetSharedSession() {
        dataStore.edit { it.remove(Keys.sharedStart) }
    }

    /**
     * Drops the PC's blocklist, because the session that brought it is over.
     *
     * Bounded to the session on purpose. Keeping it would mean a session
     * started here tomorrow, with the laptop shut, silently enforcing
     * whatever the laptop was holding last week.
     */
    suspend fun forgetRemoteFreeze() {
        dataStore.edit { it.remove(Keys.remoteFreeze) }
    }

    suspend fun setPairing(pairing: Pairing) {
        dataStore.edit { prefs ->
            prefs[Keys.pairToken] = pairing.token.trim()
            prefs[Keys.pairHost] = pairing.host.trim()
            prefs[Keys.pairPort] = pairing.port
        }
    }

    /**
     * Remembers the rendezvous, without touching the token.
     *
     * Its own writer rather than a field of setPairing, so pasting a fresh
     * token does not silently drop it. Addresses and tokens are set at
     * different moments by different people: the token comes off the PC, and
     * this comes from whoever stood up the relay.
     */
    suspend fun setRelay(url: String) {
        dataStore.edit { prefs -> prefs[Keys.pairRelay] = url.trim() }
    }

    /** Remembers where the PC answered, without touching the token. */
    suspend fun setPairedAddress(host: String, port: Int) {
        dataStore.edit { prefs ->
            prefs[Keys.pairHost] = host.trim()
            prefs[Keys.pairPort] = port
        }
    }

    /** What is known about who is signed in. */
    suspend fun accountNow(): Account? = dataStore.data.first().readAccount()

    /** Remembers a sign in. The email is learnt separately and later. */
    suspend fun setAccount(session: Session) {
        dataStore.edit { prefs ->
            prefs[Keys.acctAccess] = session.access
            prefs[Keys.acctRefresh] = session.refresh
            prefs[Keys.acctUntil] = session.until
        }
    }

    /** Remembers whose account it is, once the project has said. */
    suspend fun setAccountEmail(email: String) {
        dataStore.edit { prefs -> prefs[Keys.acctEmail] = email.trim() }
    }

    /**
     * Signs out, and touches nothing else.
     *
     * In particular not the pairing: a phone that is signed out is still
     * this person's phone and still reaches their PC on the cable and on
     * their own wifi, which is most of what the app does.
     */
    suspend fun clearAccount() {
        dataStore.edit { prefs ->
            prefs.remove(Keys.acctAccess)
            prefs.remove(Keys.acctRefresh)
            prefs.remove(Keys.acctUntil)
            prefs.remove(Keys.acctEmail)
        }
    }

    suspend fun clearPairing() {
        dataStore.edit { prefs ->
            prefs.remove(Keys.pairToken)
            prefs.remove(Keys.pairHost)
            prefs.remove(Keys.pairPort)
            // Forgetting a PC forgets every way to it, including the one
            // that would otherwise sit there pointing at the internet after
            // the phone has been told to let go.
            prefs.remove(Keys.pairRelay)
        }
    }

    suspend fun clearSession() {
        dataStore.edit { prefs ->
            prefs.remove(Keys.startWall)
            prefs.remove(Keys.startRealtime)
            // The clock goes with the session it belonged to. The identity
            // check would make it worthless anyway, which is why it is safe
            // to forget here rather than being the thing safety rests on.
            prefs.remove(Keys.effortJson)
            prefs.remove(Keys.effortStart)
        }
    }

    private fun Preferences.readSettings(): FocusSettings {
        val defaults = FocusSettings()
        return FocusSettings(
            focusMinutes = this[Keys.focus] ?: defaults.focusMinutes,
            shortBreakMinutes = this[Keys.shortBreak] ?: defaults.shortBreakMinutes,
            longBreakMinutes = this[Keys.longBreak] ?: defaults.longBreakMinutes,
            focusBlocksPerSet = this[Keys.blocks] ?: defaults.focusBlocksPerSet,
            sets = this[Keys.sets] ?: defaults.sets,
        ).sanitized()
    }

    /**
     * The stored choice, or null.
     *
     * The timestamp decides whether there is a choice at all. A name with no
     * time cannot be expired at the day boundary, so it would be a choice that
     * never ran out, which is the one thing the timestamp exists to prevent. A
     * time with no name is a deliberate none and is kept.
     */
    private fun Preferences.readChosen(): Chosen? {
        val setWall = this[Keys.choiceSetWall] ?: return null
        if (setWall < 0L) return null
        return Chosen(name = this[Keys.choiceName].orEmpty().trim(), setWallMs = setWall)
    }

    private fun Preferences.readAccount(): Account? {
        val access = this[Keys.acctAccess].orEmpty()
        if (access.isBlank()) return null
        return Account(
            session = Session(
                access = access,
                refresh = this[Keys.acctRefresh].orEmpty(),
                until = this[Keys.acctUntil] ?: 0L,
            ),
            email = this[Keys.acctEmail].orEmpty(),
        )
    }

    private fun Preferences.readPairing(): Pairing = Pairing(
        token = this[Keys.pairToken].orEmpty(),
        host = this[Keys.pairHost].orEmpty(),
        port = this[Keys.pairPort] ?: 0,
        relay = this[Keys.pairRelay].orEmpty(),
    )

    /**
     * The stored clock, if it belongs to the stored session.
     *
     * The identity check is the whole of it. Everything else here is
     * decoding, and decoding that fails reads as null, which the callers
     * treat as the beginning of the plan.
     */
    private fun Preferences.readEffort(): EffortClock? {
        val session = readSession() ?: return null
        if (this[Keys.effortStart] != session.start.wallMs) return null
        return parseClock(this[Keys.effortJson])
            ?.takeIf { it.belongsTo(session.start.wallMs) }
    }

    private fun Preferences.readSession(): ActiveSession? {
        val wall = this[Keys.startWall] ?: return null
        val realtime = this[Keys.startRealtime] ?: return null
        val defaults = FocusSettings()
        val frozen = FocusSettings(
            focusMinutes = this[Keys.sessionFocus] ?: defaults.focusMinutes,
            shortBreakMinutes = this[Keys.sessionShortBreak] ?: defaults.shortBreakMinutes,
            longBreakMinutes = this[Keys.sessionLongBreak] ?: defaults.longBreakMinutes,
            focusBlocksPerSet = this[Keys.sessionBlocks] ?: defaults.focusBlocksPerSet,
            sets = this[Keys.sessionSets] ?: defaults.sets,
        ).sanitized()
        return ActiveSession(SessionStart(wallMs = wall, realtimeMs = realtime), frozen)
    }
}

/** One store for the whole process, shared by the UI, the service and the blocker. */
object Graph {
    @Volatile
    private var store: FocusStore? = null

    fun store(context: Context): FocusStore =
        store ?: synchronized(this) {
            store ?: FocusStore(context).also { store = it }
        }
}
