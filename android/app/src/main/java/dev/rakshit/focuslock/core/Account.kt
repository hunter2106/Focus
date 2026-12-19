package dev.rakshit.focuslock.core

/**
 * Signing in, as arithmetic.
 *
 * The account exists for one reason: the relay costs money to run, and
 * somebody has to be paying for it. Everything else in this app works
 * with no account at all, and has to keep working that way, because the
 * cable and your own wifi are offline paths and an offline path that
 * needs Google is not an offline path.
 *
 * None of this touches Android. Building the address to send a browser
 * to, reading what came back, and deciding whether a token is still worth
 * using are all decisions about strings and numbers, so they live here
 * where a test can reach them rather than inside a screen where the only
 * way to check them is to sign in and look.
 */

/**
 * Where Google sends you back to.
 *
 * A scheme of our own rather than a web address, so the browser hands
 * the answer straight to this app and nothing has to be hosted to catch
 * it. It is registered in the manifest and allowed by the project, and
 * those two have to agree with this one, which is what the tests hold.
 */
const val ACCOUNT_REDIRECT = "focus://auth"

/**
 * The project the account lives in.
 *
 * Fixed, unlike the relay address, which the user types: the relay is a
 * machine anybody could stand up for themselves, and this is where the
 * accounts and the subscriptions are. The key is the publishable one and
 * is meant to be in here; it names the project and opens nothing on its
 * own, which is what the row level policies are for.
 */
const val ACCOUNT_PROJECT = "https://cldgjoksfrezetafghct.supabase.co"
const val ACCOUNT_KEY = "sb_publishable_whnkB3RQzaA7NuqcpY0Fng_clIGR0VW"

/**
 * Whether signing in is required to open the app at all.
 *
 * Off while Focus itself is being built. The gate is still here, whole
 * and tested both ways: a signed out phone shows the normal screen
 * instead of the sign in one, and that is the only difference. Flip
 * this to true to put the door back.
 *
 * Nothing about the relay changes either way. The relay asks the
 * database who is entitled, and an unsigned phone has no token to send
 * it, so turning this off opens the app and not the relay.
 */
const val GATE = false

/** A signed in session, as much of one as this app ever holds. */
data class Session(
    val access: String,
    val refresh: String,
    /** Milliseconds, the same clock as everything else here. */
    val until: Long,
)

/**
 * What came of trying to renew a session.
 *
 * Three outcomes, not two, and the difference between the last two is
 * the whole point. Spent means the project says this token is dead, so
 * sign out. Unreachable means nothing answered, so wait and change
 * nothing. Treating them alike means a tunnel signs you out, and with a
 * door in front of the app a tunnel locks you out of your own timer.
 */
sealed interface Renewal {
    data class Renewed(val session: Session) : Renewal

    data object Spent : Renewal

    data object Unreachable : Renewal
}

/** What came back when the browser returned. */
sealed interface Returned {
    data class SignedIn(val session: Session) : Returned

    /** Google or the project said no, in words worth showing. */
    data class Refused(val why: String) : Returned

    /** Not a sign in at all: some other link opened the app. */
    data object NotOurs : Returned
}

/**
 * The address to open in a browser to sign in with Google.
 *
 * [base] is the project, with no trailing slash.
 */
fun signInUrl(base: String): String =
    base.trimEnd('/') + "/auth/v1/authorize?provider=google&redirect_to=" +
        encodeForUrl(ACCOUNT_REDIRECT)

/**
 * Read what the browser came back with.
 *
 * The tokens arrive in the fragment, after the hash, because that is the
 * part of an address a server never sees. A refusal arrives the same way,
 * and has to be told apart from a link that has nothing to do with us:
 * showing "sign in failed" because the user tapped some other link would
 * be a lie.
 */
fun readRedirect(uri: String, now: Long): Returned {
    if (!uri.startsWith(ACCOUNT_REDIRECT)) return Returned.NotOurs
    val fragment = uri.substringAfter('#', "")
    if (fragment.isEmpty()) return Returned.NotOurs
    val said = fieldsOf(fragment)

    val refused = said["error_description"] ?: said["error"]
    if (refused != null) return Returned.Refused(refused)

    val access = said["access_token"] ?: return Returned.NotOurs
    if (access.isBlank()) return Returned.NotOurs
    val lasts = said["expires_in"]?.toLongOrNull() ?: 3600L
    return Returned.SignedIn(
        Session(
            access = access,
            refresh = said["refresh_token"].orEmpty(),
            until = now + lasts * 1000L,
        ),
    )
}

/**
 * Is this session worth sending, or does it need renewing first?
 *
 * A minute of headroom. A token that expires while the request carrying
 * it is in the air reads to the relay as somebody who is not signed in,
 * and the phone would have no way to tell that apart from a real refusal.
 */
fun usable(session: Session?, now: Long): Boolean =
    session != null && session.access.isNotBlank() && session.until - now > 60_000L

/**
 * How long before expiry a session is worth renewing.
 *
 * Renewing only once a token has already expired is cutting it far too
 * fine. A refresh token can be used once, so every renewal has to land;
 * one attempted on a train, against a project that has already tidied
 * the session away, is a sign out rather than a retry. Ten minutes is
 * enough slack to catch a bad network two or three times before the
 * thing being renewed is gone.
 */
const val RENEW_BEFORE_MS = 600_000L

/**
 * Is it time to renew, while there is still room to fail and try again?
 *
 * Deliberately not the same question as [usable]. A session can be
 * perfectly usable and still be worth renewing, and waiting until it is
 * unusable means the first attempt is also the last.
 */
fun worthRenewing(session: Session?, now: Long): Boolean =
    session != null && session.access.isNotBlank() &&
        session.until - now < RENEW_BEFORE_MS

/** Can this session be renewed rather than signed in again? */
fun renewable(session: Session?): Boolean =
    session != null && session.refresh.isNotBlank()

private fun fieldsOf(fragment: String): Map<String, String> =
    fragment.split('&')
        .mapNotNull { part ->
            val name = part.substringBefore('=', "")
            if (name.isEmpty() || !part.contains('=')) null
            else name to decodeFromUrl(part.substringAfter('='))
        }
        .toMap()

/**
 * Percent encoding, by hand.
 *
 * java.net.URLEncoder turns a space into a plus, which is right for a
 * form and wrong for a redirect, and this is the only thing in the app
 * that needs any of it.
 */
internal fun encodeForUrl(text: String): String {
    val safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
    val out = StringBuilder()
    for (byte in text.toByteArray(Charsets.UTF_8)) {
        val char = byte.toInt().toChar()
        if (char in safe) out.append(char)
        else out.append('%').append("%02X".format(byte.toInt() and 0xFF))
    }
    return out.toString()
}

internal fun decodeFromUrl(text: String): String {
    if (!text.contains('%') && !text.contains('+')) return text
    val bytes = ArrayList<Byte>(text.length)
    var at = 0
    while (at < text.length) {
        when {
            text[at] == '%' && at + 2 < text.length -> {
                val pair = text.substring(at + 1, at + 3).toIntOrNull(16)
                if (pair == null) {
                    bytes.add(text[at].code.toByte()); at += 1
                } else {
                    bytes.add(pair.toByte()); at += 3
                }
            }
            text[at] == '+' -> { bytes.add(' '.code.toByte()); at += 1 }
            else -> {
                for (byte in text[at].toString().toByteArray(Charsets.UTF_8)) bytes.add(byte)
                at += 1
            }
        }
    }
    return String(bytes.toByteArray(), Charsets.UTF_8)
}
