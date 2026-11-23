package dev.rakshit.focuslock.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import dev.rakshit.focuslock.core.FocusSettings
import dev.rakshit.focuslock.core.SessionStart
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
    }

    val settings: Flow<FocusSettings> = dataStore.data.map { it.readSettings() }

    val blockedPackages: Flow<Set<String>> =
        dataStore.data.map { it[Keys.blockedPackages] ?: emptySet() }

    val activeSession: Flow<ActiveSession?> = dataStore.data.map { it.readSession() }

    /** [activeSession], but a reader can tell "not read yet" from "no session". */
    val sessionState: Flow<SessionState> =
        dataStore.data.map { SessionState.Loaded(it.readSession()) }

    suspend fun settingsNow(): FocusSettings = dataStore.data.first().readSettings()

    suspend fun activeSessionNow(): ActiveSession? = dataStore.data.first().readSession()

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

    suspend fun clearSession() {
        dataStore.edit { prefs ->
            prefs.remove(Keys.startWall)
            prefs.remove(Keys.startRealtime)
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
