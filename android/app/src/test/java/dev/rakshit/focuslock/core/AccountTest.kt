package dev.rakshit.focuslock.core

import dev.rakshit.focuslock.repoRoot
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AccountTest {

    private val now = 1_700_000_000_000L

    // ---- where we send people ------------------------------------------

    @Test
    fun `the sign in address asks google and says where to come back to`() {
        val url = signInUrl("https://project.supabase.co")
        assertTrue(url.startsWith("https://project.supabase.co/auth/v1/authorize"))
        assertTrue(url.contains("provider=google"))
        // Encoded, not raw: a colon and two slashes in a query value is
        // how you get an address that works everywhere except one browser.
        assertTrue(url.contains("redirect_to=focus%3A%2F%2Fauth"))
    }

    @Test
    fun `a trailing slash on the project does not double up`() {
        assertFalse(signInUrl("https://project.supabase.co/").contains("co//auth"))
    }

    // ---- what comes back ------------------------------------------------

    @Test
    fun `a signed in return carries the tokens and when they run out`() {
        val got = readRedirect(
            "$ACCOUNT_REDIRECT#access_token=abc&refresh_token=def&expires_in=3600",
            now,
        )
        val session = (got as Returned.SignedIn).session
        assertEquals("abc", session.access)
        assertEquals("def", session.refresh)
        assertEquals(now + 3_600_000L, session.until)
    }

    @Test
    fun `a refusal is shown rather than swallowed`() {
        val got = readRedirect(
            "$ACCOUNT_REDIRECT#error=access_denied&error_description=You+said+no",
            now,
        )
        // Spaces come back as spaces. A message reading "You+said+no" is
        // the kind of thing nobody notices until a user sends a photo.
        assertEquals("You said no", (got as Returned.Refused).why)
    }

    @Test
    fun `some other link opening the app is not a failed sign in`() {
        // The difference that matters: showing "sign in failed" to
        // somebody who never tried to sign in.
        for (other in listOf(
            "https://example.com/#access_token=abc",
            "focus://something-else#access_token=abc",
            "$ACCOUNT_REDIRECT",
            "$ACCOUNT_REDIRECT#",
            "$ACCOUNT_REDIRECT#state=xyz",
            "$ACCOUNT_REDIRECT#access_token=",
        )) {
            assertEquals(other, Returned.NotOurs, readRedirect(other, now))
        }
    }

    @Test
    fun `a return with no stated life still gets a sensible one`() {
        val got = readRedirect("$ACCOUNT_REDIRECT#access_token=abc", now)
        assertEquals(now + 3_600_000L, (got as Returned.SignedIn).session.until)
    }

    // ---- when to use it, and when to renew it ---------------------------

    @Test
    fun `a token about to expire is not worth sending`() {
        // The window this guards: a token that dies in the air arrives at
        // the relay as somebody signed out, which is indistinguishable
        // from a real refusal and would read to the user as being thrown
        // out mid session.
        val nearly = Session("abc", "def", now + 30_000L)
        assertFalse(usable(nearly, now))
        assertTrue(usable(Session("abc", "def", now + 600_000L), now))
        assertFalse(usable(null, now))
        assertFalse(usable(Session("", "def", now + 600_000L), now))
    }

    @Test
    fun `a session with no refresh token cannot be renewed`() {
        assertFalse(renewable(Session("abc", "", now)))
        assertFalse(renewable(null))
        assertTrue(renewable(Session("abc", "def", now)))
    }

    // ---- the three places this address is written -----------------------

    @Test
    fun `the manifest catches the address this code sends people to`() {
        // Three files have to agree: this one, the manifest, and the
        // project's own list of allowed addresses. Two of them are here.
        // A drift means sign in completes and the app never hears about
        // it, which looks like nothing happening at all.
        val manifest = File(repoRoot(), "android/app/src/main/AndroidManifest.xml").readText()
        val scheme = ACCOUNT_REDIRECT.substringBefore("://")
        val host = ACCOUNT_REDIRECT.substringAfter("://")
        assertTrue(
            "the manifest does not catch $ACCOUNT_REDIRECT",
            manifest.contains("android:scheme=\"$scheme\"") &&
                manifest.contains("android:host=\"$host\""),
        )
    }

    @Test
    fun `the readme tells the truth about what the account is for`() {
        val readme = File(repoRoot(), "cloud/README.md").readText()
        assertTrue(
            "the cloud readme no longer mentions the phone's redirect",
            readme.contains(ACCOUNT_REDIRECT),
        )
    }
}
