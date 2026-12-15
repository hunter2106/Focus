package dev.rakshit.focuslock.core

/**
 * Every way this phone might reach the PC, in the order worth trying them.
 *
 * Pure: hosts and ports in, an ordered list out. No sockets, no Android, no
 * clock. The racing itself lives in the data layer and is three lines; which
 * addresses exist and which to believe first is the part with judgement in it,
 * so it is the part with a test.
 *
 * The order is not a preference, it is a latency ranking. They are all tried
 * at once and the first to answer wins, but the list order decides which reply
 * is kept when two arrive in the same instant, and it decides which address is
 * reported to the user as the one that worked.
 */

/** How a candidate address reaches the PC. Shown to the user, so it is named. */
enum class Reach {
    /** Through a USB cable, via a port the PC forwarded to this phone. */
    USB,

    /** The address saved when pairing. */
    SAVED,

    /** Found on this network by mDNS. */
    DISCOVERED,

    /** A rendezvous somewhere on the internet. */
    CLOUD,
}

/** One address to try. */
data class Endpoint(
    val host: String,
    val port: Int,
    val how: Reach,
    /**
     * Whatever comes before the PC's own paths, for a rung where the PC is
     * not the thing answering the socket. Empty for all three local ones,
     * because there the PC is. The relay mounts the PC's API under a prefix
     * of its own, so /session is asked for at /relay/pc/session, and this is
     * the only difference between asking it over wifi and over the internet.
     */
    val prefix: String = "",
) {
    /**
     * The authority for a URL, bracketing IPv6.
     *
     * fe80::1 has to become [fe80::1] or the colon before the port is read as
     * part of the address. Done here rather than at the call site because
     * every caller would otherwise have to remember it, and one would not.
     */
    val authority: String
        get() = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host

    /**
     * Plain http on your own network, which is what server.py serves, and
     * https for the one rung that leaves it. Derived from the rung rather
     * than stored, so there is no way to write down a cloud endpoint that is
     * reached in the clear.
     */
    val scheme: String get() = if (how == Reach.CLOUD) "https" else "http"

    val baseUrl: String get() = "$scheme://$authority:$port$prefix"
}

/** Ports a PC could be listening on. Matches DEFAULT_PORT in server.py. */
const val DEFAULT_PC_PORT = 46337

/**
 * Whether an address is worth putting in the list at all.
 *
 * A blank host and a port outside the legal range are both the same mistake
 * made in different places: something was not configured. Dropping them here
 * means the racer never has to think about it.
 */
fun usable(host: String, port: Int): Boolean =
    host.isNotBlank() && port in 1..65535

/**
 * Every address to try, best first, with duplicates removed.
 *
 * USB comes first because it is the only one that needs no network of any
 * kind: the PC forwards a port to the phone over the cable, so the phone
 * talks to its own loopback and the packets never touch wifi. On a train with
 * no signal it is the only one that can work, and when wifi is present it is
 * still the fastest, because there is no router in the path.
 *
 * The saved address comes before discovery because discovery costs seconds of
 * mDNS and the saved one costs a connect attempt. Cloud is last because it is
 * the only one that leaves the building.
 *
 * Duplicates are removed by address, keeping the first, so a PC that is both
 * saved and discovered is raced once by its better name rather than twice.
 */
fun candidates(
    usbPort: Int? = null,
    savedHost: String = "",
    savedPort: Int = DEFAULT_PC_PORT,
    discovered: List<Pair<String, Int>> = emptyList(),
    cloud: String = "",
): List<Endpoint> {
    val found = mutableListOf<Endpoint>()

    if (usbPort != null && usable("127.0.0.1", usbPort)) {
        found.add(Endpoint("127.0.0.1", usbPort, Reach.USB))
    }
    if (usable(savedHost, savedPort)) {
        found.add(Endpoint(savedHost.trim(), savedPort, Reach.SAVED))
    }
    for ((host, port) in discovered) {
        if (usable(host, port)) found.add(Endpoint(host.trim(), port, Reach.DISCOVERED))
    }
    cloudEndpoint(cloud)?.let { found.add(it) }

    // By authority and prefix rather than by host, or a relay and a PC that
    // happened to share a name would collapse into one candidate.
    return found.distinctBy { Triple(it.host.lowercase(), it.port, it.prefix) }
}

/**
 * The rendezvous as an address to race, or null when there is not one.
 *
 * It arrives as a whole URL because that is what a person is given to paste,
 * and because a host and a port alone cannot say which path on that host the
 * PC's API is mounted under.
 *
 * Only https. This is the one rung that leaves the building and the pairing
 * token travels on it, so an http address is treated as no rendezvous at all
 * rather than as a worse one: there is no honest way to race a secret over
 * the internet in the clear, and a phone that silently did would look exactly
 * like one that did not.
 */
fun cloudEndpoint(url: String): Endpoint? {
    val text = url.trim().trimEnd('/')
    if (!text.startsWith("https://")) return null
    val after = text.removePrefix("https://")
    val authority = after.substringBefore('/')
    val prefix = after.substringAfter('/', "").let { if (it.isEmpty()) "" else "/$it" }
    // An IPv6 literal keeps its brackets while the port is split off, and
    // loses them again on the way in, because Endpoint puts them back.
    val host = if (authority.startsWith("[")) authority.substringBefore(']').removePrefix("[")
    else authority.substringBefore(':')
    val portText = if (authority.startsWith("[")) authority.substringAfter("]:", "")
    else authority.substringAfter(':', "")
    val port = if (portText.isEmpty()) 443 else portText.toIntOrNull() ?: return null
    if (!usable(host, port)) return null
    return Endpoint(host, port, Reach.CLOUD, prefix)
}

/**
 * What to store when the PC says where its rendezvous is, or null to leave
 * what is stored alone.
 *
 * The point of this is that nobody types the address twice. The PC is the
 * machine that knows its own, and the two are already talking every time
 * they are on the same network, so the phone is told rather than asked and
 * the field in the app is for the case where they never meet locally.
 *
 * Four answers, because there are four things the PC can be saying:
 *
 *  - it said nothing, being older than the idea: change nothing.
 *  - it said the same thing again: change nothing, and in particular do not
 *    write to the store on every poll.
 *  - it said it has none: clear what is stored, because a stale address
 *    nothing is listening at is worse than no address.
 *  - it said something usable: take it. The PC wins over whatever was
 *    typed here, because it is the PC's relay.
 *
 * Something unusable is treated as nothing said rather than as a clearing.
 * Wiping a working address because the other end sent a typo would turn a
 * small mistake there into a phone that cannot be reached from anywhere.
 */
fun relayToAdopt(said: String?, stored: String): String? {
    if (said == null) return null
    val trimmed = said.trim()
    if (trimmed == stored.trim()) return null
    if (trimmed.isEmpty()) return ""
    if (cloudEndpoint(trimmed) == null) return null
    return trimmed
}

/**
 * Why there is nothing to try, in words, or empty when there is.
 *
 * "It should not have any reason to not connect" is the goal, and this is the
 * honest list of the reasons that remain. None of them is a bug: a phone with
 * no cable, no shared network and no rendezvous has no path to the PC, and
 * saying so is better than retrying forever and calling it connecting.
 */
fun whyNothingToTry(candidates: List<Endpoint>, hasPairing: Boolean): String = when {
    candidates.isNotEmpty() -> ""
    !hasPairing -> "Not paired with a PC yet."
    else -> "No way to reach your PC: no cable, and nothing found on this network."
}

/**
 * How a connection got through, in words, for the line under the status.
 *
 * Worth showing rather than hiding. When the phone is on the train and still
 * reaching the PC, the only thing that explains it is the cable, and a user
 * who cannot see which path worked has no way to tell a working setup from a
 * lucky one.
 */
fun describeReach(how: Reach): String = when (how) {
    Reach.USB -> "over the cable"
    Reach.SAVED -> "over wifi"
    Reach.DISCOVERED -> "found on this network"
    Reach.CLOUD -> "over the internet"
}

