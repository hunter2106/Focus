package dev.rakshit.focuslock

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The account belongs in the bar, and in exactly one place.
 *
 * It started life buried in the PC tab's relay card, which is where it
 * made architectural sense and where nobody looks. Moving it to the bar
 * left a second copy behind for a while, and two controls for one
 * decision is how they end up disagreeing about whether somebody is
 * signed in.
 */
class AccountIsInTheBarTest {

    private fun ui(name: String) =
        File(repoRoot(), "android/app/src/main/java/dev/rakshit/focuslock/ui/$name").readText()

    @Test
    fun `the badge is in the bar's actions`() {
        val main = ui("MainActivity.kt")
        val bar = main.substring(main.indexOf("TopAppBar("), main.indexOf("bottomBar"))
        assertTrue("the account badge left the bar", bar.contains("AccountBadge(model)"))
        assertTrue("it is not in the actions slot", bar.contains("actions ="))
    }

    @Test
    fun `there is one control and it is the badge`() {
        val pc = ui("PcScreen.kt")
        assertFalse(
            "the PC tab grew a second sign in control",
            pc.contains("accountSignInUrl") || pc.contains("model.signOut()"),
        )
        assertEquals(
            "the badge should hold the only way in",
            1, ui("AccountBadge.kt").split("accountSignInUrl").size - 1,
        )
    }

    @Test
    fun `the bar shows a letter and the menu shows the address`() {
        val badge = ui("AccountBadge.kt")
        assertTrue("the bar does not shorten the address", badge.contains("email.take(1)"))
        assertTrue("the menu does not show the address", badge.contains("account?.email"))
        assertTrue("there is no menu to sign out from", badge.contains("DropdownMenu("))
    }

    @Test
    fun `signing in is not a door in front of the app`() {
        // Every other screen has to keep working signed out: the timer,
        // the blocking and both local ways to the PC need no account,
        // and a timer that asks for a Google account first is one nobody
        // should trust.
        val main = ui("MainActivity.kt")
        val gate = Regex("""if \(\s*(state\.)?account == null\s*\)\s*\{[^}]*return""")
        assertFalse("the app gates itself behind signing in", gate.containsMatchIn(main))
        for (screen in listOf("TimerScreen", "BlockedAppsScreen", "PcScreen", "SetupScreen")) {
            assertTrue("$screen stopped being reachable", main.contains("$screen()"))
        }
    }
}
