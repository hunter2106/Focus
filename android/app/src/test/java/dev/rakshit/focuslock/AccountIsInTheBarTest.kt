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
    fun `the door is switched off while the app is being built`() {
        // Off, not gone. The gate is still wired and still tested; a
        // signed out phone simply opens onto the normal screen. One
        // line turns it back on.
        val account = File(
            repoRoot(),
            "android/app/src/main/java/dev/rakshit/focuslock/core/Account.kt",
        ).readText()
        assertTrue("the phone gate is on", account.contains("const val GATE = false"))

        val desktop = File(repoRoot(), "desktop/focus/core/account.py").readText()
        assertTrue(
            "the two apps disagree about whether the door is shut",
            desktop.contains("GATE = False"),
        )
    }

    @Test
    fun `the app is behind the door when the door is on`() {
        val main = ui("MainActivity.kt")
        assertTrue("nothing stands in front of the app", main.contains("SignInScreen(model)"))
        assertTrue(
            "the door does not turn on whether anybody is signed in",
            main.contains("state.account == null"),
        )
        assertTrue(
            "the door ignores the flag, so it cannot be switched off",
            main.contains("GATE && state.account == null"),
        )
        for (screen in listOf("TimerScreen", "BlockedAppsScreen", "PcScreen", "SetupScreen")) {
            assertTrue("$screen stopped being reachable", main.contains("$screen()"))
        }
    }

    @Test
    fun `the door waits until the account has been read`() {
        // The stored account arrives from a flow, so for the first frame
        // of every launch "nobody is signed in" and "nobody has looked"
        // are the same value. Without telling them apart, somebody who
        // is signed in watches the sign in screen flash past every time.
        val main = ui("MainActivity.kt")
        assertTrue("the door opens before the file is read", main.contains("state.accountRead"))
        assertTrue(
            "the read check has to come before the signed-in check",
            main.indexOf("accountRead") < main.indexOf("state.account == null"),
        )
    }

    @Test
    fun `the door says the blocking does not stop`() {
        // Somebody who signs out has not unblocked themselves: the
        // accessibility service covers a blocked app whether or not
        // anybody got past this screen. Saying otherwise, or saying
        // nothing, invites them to believe they have an off switch.
        val strings = File(
            repoRoot(), "android/app/src/main/res/values/strings.xml",
        ).readText()
        val note = Regex("""<string name="gate_note">([^<]+)</string>""")
            .find(strings)?.groupValues?.get(1)
        assertTrue("the door makes no claim about blocking", note != null)
        assertTrue(
            "the door does not say the blocking keeps running: $note",
            note!!.contains("Blocking keeps running"),
        )
    }
}
