package dev.rakshit.focuslock.ui

import android.app.Application
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import dev.rakshit.focuslock.core.ApiResult
import dev.rakshit.focuslock.core.LocalSession
import dev.rakshit.focuslock.core.Endpoint
import dev.rakshit.focuslock.core.cloudEndpoint
import dev.rakshit.focuslock.core.signInUrl
import dev.rakshit.focuslock.core.usable
import dev.rakshit.focuslock.core.worthRenewing
import dev.rakshit.focuslock.core.BillingRow
import dev.rakshit.focuslock.core.Plan
import dev.rakshit.focuslock.core.Renewal
import dev.rakshit.focuslock.core.renewable
import dev.rakshit.focuslock.core.ACCOUNT_PROJECT
import dev.rakshit.focuslock.data.Account
import dev.rakshit.focuslock.data.AccountApi
import dev.rakshit.focuslock.core.Reach
import dev.rakshit.focuslock.core.RemoteSession
import dev.rakshit.focuslock.core.isAutomatic
import dev.rakshit.focuslock.data.adoptRelay
import dev.rakshit.focuslock.core.CODE_DIGITS
import dev.rakshit.focuslock.core.PairResult
import dev.rakshit.focuslock.core.candidates
import dev.rakshit.focuslock.core.DEFAULT_PC_PORT
import dev.rakshit.focuslock.core.raceToAnswer
import dev.rakshit.focuslock.core.raceToReach
import dev.rakshit.focuslock.core.whyNothingToTry
import dev.rakshit.focuslock.core.RemoteState
import dev.rakshit.focuslock.core.remoteStateOf
import dev.rakshit.focuslock.core.SyncAction
import dev.rakshit.focuslock.core.adopt
import dev.rakshit.focuslock.core.chosenTask
import dev.rakshit.focuslock.core.cleanToken
import dev.rakshit.focuslock.core.dayStartWallMs
import dev.rakshit.focuslock.core.parseAddress
import dev.rakshit.focuslock.core.syncAction
import dev.rakshit.focuslock.data.FocusApi
import dev.rakshit.focuslock.data.FoundPc
import dev.rakshit.focuslock.data.Graph
import dev.rakshit.focuslock.data.Pairing
import dev.rakshit.focuslock.data.PcDiscovery
import dev.rakshit.focuslock.data.endpoints
import dev.rakshit.focuslock.service.Permissions
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** Everything the PC tab shows at once. */
data class PcUiState(
    val hasPermission: Boolean = false,
    /**
     * What this phone is paired with, or null until the store has said.
     *
     * Nullable on purpose. It arrives on a flow collected in init, so there
     * is a third state besides paired and unpaired: not read yet. Collapsing
     * that into Pairing() made the first poll of every launch read as
     * unpaired and get thrown away, leaving the screen ten seconds behind on
     * every launch for no reason at all. Null forces a reader to decide what
     * it means rather than letting it mean the wrong thing silently.
     *
     * For display, "not read yet" and "not paired" genuinely are the same
     * and read as unpaired for the moment it lasts. For a decision they are
     * not, and those read the store instead, which suspends until it knows.
     */
    val pairing: Pairing? = null,
    val busy: Boolean = false,
    val remote: RemoteState = RemoteState.Unknown,

    /**
     * Which way the last successful ask got through, or null.
     *
     * Shown because a user who cannot see which path worked has no way to
     * tell a setup that works from one that is working by luck. On a train
     * with the cable in, this is the only thing that explains it.
     */
    val reachedBy: Reach? = null,
    /**
     * Who is signed in, or null.
     *
     * Only the relay cares. Every other way to the PC works signed out,
     * and the screen has to keep saying so, because an app that asks for
     * a Google account before it will do anything looks like an app that
     * sends your day to somebody.
     */
    val account: Account? = null,

    /**
     * Whether the stored account has been looked at yet.
     *
     * Null means two different things for the first moment of a launch:
     * nobody is signed in, and nobody has read the file. Without this
     * the sign in screen flashes in front of somebody who is already
     * signed in, every single time they open the app.
     */
    val accountRead: Boolean = false,

    /** What the database says about billing, or null if it could not be asked. */
    val billing: BillingRow? = null,
    /** The plans on sale, so no price is ever typed into a screen. */
    val plans: List<Plan> = emptyList(),
    /** Which term is chosen, empty until the plans arrive. */
    val chosen: String = "",
    /** True while the relay is being asked for a payment link. */
    val starting: Boolean = false,
    /** True while a cancellation is in flight. */
    val stopping: Boolean = false,
    /** True while waiting for a payment to come back from the processor. */
    val confirming: Boolean = false,
    val action: SyncAction = SyncAction.NOTHING,
    val message: String = "",
    val asked: Boolean = false,
) {
    val canAsk: Boolean
        get() = hasPermission && pairing?.isPaired == true && pairing.hasAddress

    /** The PC's session, when there is one to show. */
    val remoteSession: RemoteSession? get() = (remote as? RemoteState.Running)?.session
}

/**
 * The PC tab's work, off the main thread and out of the composables.
 *
 * Every decision it makes comes from core/Sync.kt, which is pure and tested.
 * What is left here is sequencing: ask, then act on the answer, then tell the
 * screen. The one rule worth stating is that a push ends by adopting what the
 * PC returns. The start time now travels with the offer, so in the ordinary
 * case that adoption changes nothing; it is there for the one thing the PC
 * will not take as given, a start time in the future.
 */
class PcViewModel(application: Application) : AndroidViewModel(application) {

    private val store = Graph.store(application)
    private val _state = MutableStateFlow(PcUiState())
    val state: StateFlow<PcUiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            store.pairing.collectLatest { pairing ->
                _state.value = _state.value.copy(pairing = pairing)
            }
        }
        viewModelScope.launch {
            store.account.collectLatest { account ->
                _state.value = _state.value.copy(account = account, accountRead = true)
            }
        }
        refreshPermission()
        freshenAccount()
    }

    /**
     * Where to send the browser. The screen opens it; this builds it.
     *
     * Named apart from the core function it calls rather than overloading
     * it: two things called signInUrl in one file, one of which calls the
     * other, is a stack overflow waiting for somebody to change an
     * argument list.
     */
    fun accountSignInUrl(): String = signInUrl(ACCOUNT_PROJECT)

    /**
     * Keeps the stored session alive, and learns the email once.
     *
     * Run on opening rather than when the relay is next used, so that a
     * session that quietly expired shows as signed out on the screen that
     * says whether it is signed in, instead of the first time somebody is
     * away from home and needs it.
     */
    fun freshenAccount() {
        viewModelScope.launch {
            val held = store.accountNow() ?: return@launch
            val now = System.currentTimeMillis()
            var session = held.session
            // Renewed before it expires, not after. Waiting until the
            // token is unusable makes the first attempt the last one,
            // and a refresh token can only be spent once.
            if (worthRenewing(session, now)) {
                if (!renewable(session)) {
                    store.clearAccount()
                    return@launch
                }
                when (val renewal = AccountApi.renew(session.refresh, now)) {
                    is Renewal.Renewed -> {
                        session = renewal.session
                        store.setAccount(session)
                    }
                    // Kept, not forgotten. The token is stale and the
                    // relay will refuse it, which is recoverable; being
                    // signed out because the wifi dropped is not, and
                    // with the sign in screen in front of the app it
                    // would shut somebody out of their own timer.
                    Renewal.Unreachable -> return@launch
                    Renewal.Spent -> {
                        store.clearAccount()
                        return@launch
                    }
                }
            }
            if (held.email.isBlank()) {
                AccountApi.emailOf(session.access)?.let { store.setAccountEmail(it) }
            }
            loadBilling(session.access)
        }
    }

    /** The billing state and the price, from the database. */
    private suspend fun loadBilling(access: String) {
        val row = AccountApi.billing(access)
        val plans = _state.value.plans.ifEmpty { AccountApi.plans(access) }
        // A null row means it could not be asked, which is not the same
        // as having no subscription. Keeping what was last known beats
        // telling somebody their subscription has vanished because a
        // request timed out.
        _state.value = _state.value.copy(
            billing = row ?: _state.value.billing,
            plans = plans,
            chosen = _state.value.chosen.ifBlank { plans.firstOrNull()?.code.orEmpty() },
        )
    }

    /** Which term the screen is offering to buy. */
    fun chooseplan(code: String) {
        _state.value = _state.value.copy(chosen = code)
    }

    /**
     * Ask the relay to start a subscription, then open the link to pay.
     *
     * The app never builds the payment URL itself. It asks, and the
     * relay either returns a link or says why not; an app that
     * assembles its own checkout address is an app that can send
     * somebody to a page for the wrong plan, or the wrong account.
     *
     * Hosted by the processor, always. A card number should never
     * touch this app, and the cheapest way to be out of scope for all
     * of that is to never be in the path.
     */
    fun openCheckout(context: android.content.Context) {
        val wanted = _state.value.chosen
        if (wanted.isBlank()) {
            say("Choose a plan first.")
            return
        }
        if (_state.value.starting) return
        _state.value = _state.value.copy(starting = true)
        viewModelScope.launch {
            val held = store.accountNow()
            if (held == null) {
                _state.value = _state.value.copy(starting = false)
                say("Sign in first.")
                return@launch
            }
            val started = AccountApi.startCheckout(held.session.access, wanted)
            _state.value = _state.value.copy(starting = false)
            if (started.trouble.isNotBlank()) {
                say(started.trouble)
                return@launch
            }
            leaveFor(context, started.url)
        }
    }

    /**
     * Cancel, at the end of what was paid for.
     *
     * Razorpay publishes no page a customer can be sent to, so this is
     * ours to run rather than a link. The screen asks first: cancelling
     * is the one thing here the processor will not undo, in its own
     * words, "Once cancelled, you cannot renew or reactivate it."
     */
    fun stopSubscription() {
        if (_state.value.stopping) return
        _state.value = _state.value.copy(stopping = true)
        viewModelScope.launch {
            val held = store.accountNow()
            if (held == null) {
                _state.value = _state.value.copy(stopping = false)
                say("Sign in first.")
                return@launch
            }
            val trouble = AccountApi.stopSubscription(held.session.access)
            _state.value = _state.value.copy(stopping = false)
            if (trouble.isNotBlank()) {
                say(trouble)
                return@launch
            }
            // The webhook writes the row, not this. Asking again is how
            // the screen catches up, and it is the same path every
            // other refresh takes rather than a second idea of what the
            // row now says.
            loadBilling(held.session.access)
        }
    }

    /**
     * Open a link the relay gave us.
     *
     * No account id is appended any more. It is already inside the
     * subscription the relay created, in the one field the processor
     * sends back on every webhook, which is a better place for it than
     * a query string somebody could edit on the way to paying.
     */
    private fun leaveFor(context: android.content.Context, where: String) {
        if (where.isBlank()) {
            say("There was no link to open.")
            return
        }
        context.startActivity(
            android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(where))
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    /** Asked for by the screen, after coming back from the processor. */
    fun refreshBilling() {
        viewModelScope.launch {
            val held = store.accountNow() ?: return@launch
            loadBilling(held.session.access)
        }
    }

    /**
     * Waits for a payment to reach us, after the processor sent them back.
     *
     * The redirect home and the webhook are two separate journeys and
     * the redirect usually wins. Showing somebody who has just paid
     * that they have no subscription is the oldest bug in checkout.
     */
    fun confirmPayment() {
        viewModelScope.launch {
            val held = store.accountNow() ?: return@launch
            _state.value = _state.value.copy(confirming = true)
            val until = System.currentTimeMillis() + 60_000
            while (System.currentTimeMillis() < until) {
                val row = AccountApi.billing(held.session.access)
                if (row != null && row.entitled) {
                    _state.value = _state.value.copy(billing = row, confirming = false)
                    return@launch
                }
                kotlinx.coroutines.delay(3_000)
            }
            _state.value = _state.value.copy(confirming = false)
            say("That payment is taking a while to confirm. It will appear on its own.")
        }
    }

    /**
     * Signs out here first, then tells the project.
     *
     * That order on purpose: the button promised this phone would forget,
     * and it should not depend on the internet to keep that promise.
     */
    fun signOut() {
        viewModelScope.launch {
            val held = store.accountNow()
            store.clearAccount()
            say("Signed out. Your PC is still paired.")
            held?.let { AccountApi.signOut(it.session.access) }
        }
    }

    fun refreshPermission() {
        _state.value = _state.value.copy(
            hasPermission = Permissions.hasLocalNetworkAccess(getApplication()),
        )
    }

    /**
     * What to call this phone in the PC's list.
     *
     * The name you gave the device if there is one, because that is what
     * you will recognise, and the model if there is not. Never a serial or
     * an id: the list is read by a person deciding which row to forget.
     */
    private fun thisDevice(): String {
        val named = try {
            android.provider.Settings.Global.getString(
                getApplication<android.app.Application>().contentResolver, "device_name",
            )
        } catch (error: Exception) {
            null
        }
        return named?.takeIf { it.isNotBlank() }
            ?: "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim()
    }

    private fun api(pairing: Pairing) =
        FocusApi(Endpoint(pairing.host, pairing.port, Reach.SAVED).baseUrl, pairing.token)

    private fun say(message: String) {
        _state.value = _state.value.copy(message = message, busy = false, asked = true)
    }

    /** Saves whatever was typed, after making sense of it. */
    fun save(tokenText: String, addressText: String) {
        val token = cleanToken(tokenText)
        if (token.isEmpty()) {
            say("Paste the token that focusctl pair printed.")
            return
        }
        val address = parseAddress(addressText, FocusApi.DEFAULT_PORT)
        if (address == null) {
            say("That address could not be read. An address like 192.168.1.28 is enough.")
            return
        }
        viewModelScope.launch {
            store.setPairing(Pairing(token = token, host = address.host, port = address.port))
            say("Saved. Checking the PC.")
            check()
        }
    }

    /**
     * Saves the rendezvous, or forgets it when the field is emptied.
     *
     * Emptying is how it is turned off, so there is no switch beside the
     * field saying the same thing twice. An address that cannot be used is
     * refused rather than stored and quietly skipped later, because a
     * setting that looks saved and does nothing is worse than one that
     * would not save.
     */
    fun saveRelay(text: String) {
        val typed = text.trim()
        if (typed.isNotEmpty() && cloudEndpoint(typed) == null) {
            say("That address cannot be used. It has to start with https://.")
            return
        }
        viewModelScope.launch {
            store.setRelay(typed)
            say(
                if (typed.isEmpty()) "Forgotten. Your PC is reachable on this network only."
                else "Saved. Your PC can be reached from outside this network now.",
            )
        }
    }

    /**
     * Trades six digits for the token, which is what pairing now is.
     *
     * The phone looks for the PC the same way it always does, so this works
     * over the cable, over a saved address and over something mDNS just
     * found. The relay is not in that list and cannot be: pairing is the
     * one thing the PC refuses from outside its own network, because it is
     * the thing that hands the token out.
     */
    fun pairWithCode(typed: String) {
        val code = typed.filter { it.isDigit() }
        if (code.length != CODE_DIGITS) {
            say("The code is $CODE_DIGITS digits, the ones your PC is showing.")
            return
        }
        _state.value = _state.value.copy(busy = true, message = "Asking your PC.")
        viewModelScope.launch {
            // No pairing yet, so there is nothing saved to race except what
            // the cable and a look round this network turn up.
            val saved = store.pairingNow()
            val found = if (saved.hasAddress) null else PcDiscovery.find(getApplication())
            val endpoints = candidates(
                usbPort = DEFAULT_PC_PORT,
                savedHost = found?.host ?: saved.host,
                savedPort = found?.port ?: saved.port,
            )
            if (endpoints.isEmpty()) {
                say("No way to reach your PC: no cable, and nothing found on this network.")
                return@launch
            }
            // The first PC to answer at all, refusal included, because a
            // refusal is an answer: it means that PC heard the code and
            // said no, and racing on would report the wrong problem.
            val reached = raceToAnswer(endpoints, { it !is PairResult.Failed }) { endpoint ->
                FocusApi(endpoint.baseUrl, "").pair(code, thisDevice())
            }
            when (val answer = reached?.value) {
                is PairResult.Ok -> {
                    store.setPairing(
                        Pairing(
                            token = answer.token,
                            host = reached.endpoint.host,
                            port = reached.endpoint.port,
                        ),
                    )
                    say("Paired. Your PC and this phone are one session now.")
                    check()
                }
                is PairResult.Refused -> say(answer.why.replaceFirstChar { it.uppercase() } + ".")
                else -> say("No PC answered. Is the daemon running, and are you on the same wifi?")
            }
        }
    }

    fun forget() {
        viewModelScope.launch {
            store.clearPairing()
            _state.value = _state.value.copy(
                remote = RemoteState.Unknown, action = SyncAction.NOTHING,
                message = "Forgotten.", asked = false,
            )
        }
    }

    /** Looks for the PC on the network and remembers where it answered. */
    fun discover() {
        _state.value = _state.value.copy(busy = true, message = "Looking for your PC.")
        viewModelScope.launch {
            val found: FoundPc? = PcDiscovery.find(getApplication())
            if (found == null) {
                say(
                    if (!Permissions.hasLocalNetworkAccess(getApplication())) {
                        "Allow local network access first, then look again."
                    } else {
                        "No PC answered. Is the daemon running, and are you on the same wifi?"
                    },
                )
                return@launch
            }
            store.setPairedAddress(found.host, found.port)
            // Read back rather than trusting the copy in state, which the
            // flow collector has not necessarily updated yet.
            val paired = store.pairingNow().isPaired
            if (!paired) {
                // Without this, check() runs next and replaces a message
                // saying the PC was found with one complaining about the
                // token, so a search that worked looks like one that failed.
                // That is exactly how it read on the device.
                say("Found ${found.name} at ${found.host}. Now paste the token and press Save.")
                return@launch
            }
            say("Found ${found.name} at ${found.host}.")
            check()
        }
    }

    /**
     * The same ask, on a timer, while the app is in front of you.
     *
     * Skipped while a check is already in flight, so a slow reply cannot
     * pile requests up behind it, and skipped entirely when unpaired, where
     * the answer would be the same sentence every few seconds.
     *
     * Deliberately the same call rather than a quieter one. A poll that hid
     * its failures would leave the screen showing figures from ten minutes
     * ago with nothing to say they were stale, which is the one outcome
     * worth avoiding.
     */
    fun poll() {
        if (_state.value.busy) return
        viewModelScope.launch {
            // Read from the store rather than from the copy in state.
            //
            // That copy arrives on a flow collected in init, so for the first
            // moments after launch it is the default Pairing, which reads as
            // not paired. The timer fires its first ask immediately, lost
            // that race every time, and threw the ask away: the screen then
            // sat ten seconds behind on every single launch. Reading the
            // store suspends until there is an answer, so there is no race
            // left to lose rather than a longer delay to hope through.
            if (!store.pairingNow().isPaired) return@launch
            check()
        }
    }

    /**
     * Asks the PC what it is doing, and then makes the two agree.
     *
     * Acting rather than offering a button is a deliberate reversal. The
     * original design said nothing happens automatically, which is the right
     * default for a tool that freezes your applications; it is the wrong one
     * for two devices that are meant to be one. A session you have to adopt
     * by hand is a session the phone is not in, and the phone not being in it
     * is the hole the whole feature exists to close.
     *
     * A conflict is still a button. Two different sessions running at once is
     * the one case where picking for you means throwing one of them away, and
     * nothing here knows which one you meant.
     */
    fun check() = refresh(andAct = true)

    /**
     * The same ask without acting on the answer.
     *
     * Used after adopting or pushing, which already changed what is true and
     * only need the screen to catch up. Without this they would call check(),
     * which would act again, which would call them.
     */
    private fun refresh(andAct: Boolean) {
        // No check for a saved address any more. The cable is an address in
        // its own right: a port forwarded to this phone answers on its own
        // loopback, so a PC that has never been found on wifi is still
        // reachable. Refusing to try would make the one path that always
        // works the one path that is never tried.
        _state.value = _state.value.copy(busy = true)
        viewModelScope.launch {
            // The store again, and for the same reason as in poll: the copy
            // in state is empty for the first moments after launch, and this
            // is exactly when the first ask happens. Fixing only poll would
            // have left the ask getting this far and being refused here.
            val pairing = store.pairingNow()
            if (!pairing.isPaired) {
                say("Paste the token first.")
                return@launch
            }
            val endpoints = pairing.endpoints()
            val nothingToTry = whyNothingToTry(endpoints, pairing.isPaired)
            if (nothingToTry.isNotEmpty()) {
                _state.value = _state.value.copy(
                    remote = RemoteState.Unknown, action = SyncAction.NOTHING, busy = false,
                )
                say(nothingToTry)
                return@launch
            }

            val reached = raceToReach(endpoints) { endpoint ->
                FocusApi(endpoint.baseUrl, pairing.token).session()
            }
            _state.value = _state.value.copy(reachedBy = reached?.endpoint?.how)
            // Whatever rung this came in on, the PC has just said where its
            // rendezvous is, so the next time none of the local ones work
            // there is a fourth to try without anybody having typed it.
            adoptRelay(store, pairing, reached?.result)
            // Kept so the Timer tab can draw the bars with the PC asleep,
            // and only from an answer: a failure tells us nothing new about
            // the day, and overwriting what we knew with nothing would make
            // the bars vanish every time wifi hiccuped.
            // Kept whether or not a session is running, and only from an
            // answer. The laptop idle with an article open is the case these
            // exist for, and that is a reply with no session in it.
            (reached?.result as? ApiResult.Ok)?.tabs?.let { store.rememberOpenTabs(it) }
            (reached?.result as? ApiResult.Ok)?.session?.let { session ->
                // The freeze list travels with the day. Without it the two
                // devices enforce two different lists, which is the thing
                // this project is against: block Slack on the laptop, pick
                // up the phone, and Slack opens.
                store.rememberRemote(
                    session.day,
                    session.progress,
                    session.blocking,
                    // The effort, keyed to the session it is about. This is
                    // the poll that keeps the phone's phase moving: every
                    // five seconds the laptop says where the clock is, and
                    // between those the phone holds still rather than
                    // guessing forward.
                    effort = session.effort,
                    effortSessionStartWallMs = session.startWallMs,
                )
                // Seeing the PC running the same session this phone is in is
                // what makes it a shared one. Without recording that, the
                // phone cannot later tell "the PC ended it" from "the PC
                // never had it", and offers a stopped session straight back.
                val here = store.activeSessionNow()
                if (session.isRunning && here != null &&
                    here.start.wallMs == session.startWallMs
                ) {
                    store.rememberSharedSession(session.startWallMs)
                }
            }
            when (val result = reached?.result ?: ApiResult.Failed("nothing to try")) {
                is ApiResult.Ok, is ApiResult.Conflict -> describe(remoteStateOf(result))
                ApiResult.Unauthorised -> {
                    _state.value = _state.value.copy(
                        remote = RemoteState.Unknown, action = SyncAction.NOTHING,
                    )
                    say("The PC refused the token. Run focusctl pair again and paste the new one.")
                }
                is ApiResult.Failed -> {
                    _state.value = _state.value.copy(
                        remote = RemoteState.Unknown, action = SyncAction.NOTHING,
                    )
                    say(result.reason.replaceFirstChar { it.uppercase() } + ".")
                }
            }

            val decided = _state.value.action
            if (andAct && decided.isAutomatic) {
                when (decided) {
                    SyncAction.ADOPT -> adoptRemote()
                    SyncAction.PUSH -> pushLocal()
                    SyncAction.END -> endLocal()
                    else -> Unit
                }
            }
        }
    }

    private suspend fun describe(remote: RemoteState) {
        val local = store.activeSessionNow()?.let { LocalSession(it.start, it.settings) }
        val action = syncAction(
            local = local,
            remote = remote,
            localEffectiveMs = store.effectiveNow(),
            lastSharedStartWallMs = store.lastSharedStartNow(),
        )
        _state.value = _state.value.copy(remote = remote, action = action, busy = false, asked = true)
        _state.value = _state.value.copy(
            message = when (action) {
                SyncAction.IN_SYNC -> "In sync with your PC."
                SyncAction.ADOPT -> "Your PC has a session running."
                SyncAction.PUSH -> "This phone has a session your PC does not."
                SyncAction.CONFLICT -> "Both are running different sessions."
                SyncAction.END -> "Your PC ended the session, so this phone did too."
                // Reached only when the PC answered, so nothing here means
                // nothing on either side. Saying "could not read the PC"
                // because the session was absent is what made a request that
                // returned 200 look like a failure.
                SyncAction.NOTHING ->
                    if (remote is RemoteState.Unknown) "Could not read the PC."
                    else "Nothing running on either."
            },
        )
    }

    /** Takes on the PC's session, settings and all. */
    /**
     * End the session here because it ended on the PC.
     *
     * Not a stop in its own right: the plan is already over on the other
     * device and this is the phone catching up. The shared marker is
     * cleared with it, so the next session starts with no history and can
     * be offered normally.
     */
    private fun endLocal() {
        viewModelScope.launch {
            store.clearSession()
            store.forgetSharedSession()
            store.forgetRemoteFreeze()
            say("Your PC ended the session, so this phone did too.")
            refresh(andAct = false)
        }
    }

    fun adoptRemote() {
        val remote = _state.value.remoteSession ?: return
        _state.value = _state.value.copy(busy = true)
        viewModelScope.launch {
            store.adoptSession(
                start = adopt(
                    startWallMs = remote.startWallMs,
                    nowWallMs = System.currentTimeMillis(),
                    nowRealtimeMs = SystemClock.elapsedRealtime(),
                ),
                settings = remote.settings,
                // The effort comes with it. A session is two numbers and the
                // work banked into it, and adopting the first two alone would
                // put this phone at the start of a plan the laptop is an hour
                // into: it would hold a focus phase the laptop had finished,
                // and nothing you did on the phone could end it.
                effort = remote.effort,
            )
            store.rememberSharedSession(remote.startWallMs)
            say("Adopted your PC's session.")
            refresh(andAct = false)
        }
    }

    /**
     * Offers this phone's session to the PC, then adopts what comes back.
     *
     * The second half is not politeness. The two devices have to hold the
     * same start time for the same session or they read as a conflict for the
     * rest of it, and the PC has the last word on what that time is. It takes
     * the one sent here as given, which is the whole point of sending it, but
     * it will not accept a start in the future, so the reply is what decides.
     */
    fun pushLocal() {
        _state.value = _state.value.copy(busy = true)
        viewModelScope.launch {
            // The store, like poll and refresh. The copy in state is for the
            // screen to draw; a decision about where to send a session is
            // not something to make from a cache that may not have arrived.
            val pairing = store.pairingNow()
            val local = store.activeSessionNow()
            if (local == null) {
                say("There is no session on this phone to offer.")
                return@launch
            }
            // The PC's own names, handed straight back. Sending this
            // phone's package names instead was quietly useless: the
            // desktop freezer matches process names, and nothing on Linux
            // is called com.discord, so a phone started session held
            // nothing at all on the laptop.
            val blocked = store.remoteFreezeNow()
            // The day travels with the session. The PC cannot read the task
            // list out of your home as root, so a pushed session used to
            // arrive with none and both devices then drew bars saying no
            // tasks were set. What the phone sends back is the PC's own
            // list, which the PC gave it in the first place.
            val day = store.dayNow()
            // The task this phone insisted on before it would start. The PC
            // takes it as its own standing choice, so the hours land on the
            // same task on both machines; sending nothing is what had a
            // phone started session tracked against nothing at all. Empty
            // when None was chosen, which is also the honest answer.
            val task = chosenTask(
                day = day,
                chosen = store.chosenNow(),
                dayStartWallMs = dayStartWallMs(System.currentTimeMillis()),
            )?.name.orEmpty()
            val result = api(pairing).startSession(
                settings = local.settings,
                // The session this phone is already in, at the time it
                // actually began. Letting the PC stamp its own clock on it
                // is what had a session started here restart a few seconds
                // later, once the push got through.
                startWallMs = local.start.wallMs,
                task = task,
                blocking = blocked,
                day = day,
            )
            when (result) {
                is ApiResult.Ok -> {
                    val accepted = result.session
                    if (accepted != null) {
                        store.adoptSession(
                            start = adopt(
                                startWallMs = accepted.startWallMs,
                                nowWallMs = System.currentTimeMillis(),
                                nowRealtimeMs = SystemClock.elapsedRealtime(),
                            ),
                            settings = accepted.settings,
                        )
                    }
                    say("Your PC took the session.")
                    refresh(andAct = false)
                }
                is ApiResult.Conflict -> {
                    say("Your PC already had one, so it kept that.")
                    refresh(andAct = false)
                }
                ApiResult.Unauthorised -> say("The PC refused the token.")
                is ApiResult.Failed -> say(result.reason.replaceFirstChar { it.uppercase() } + ".")
            }
        }
    }
}
