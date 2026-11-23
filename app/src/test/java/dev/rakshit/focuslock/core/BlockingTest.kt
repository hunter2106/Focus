package dev.rakshit.focuslock.core

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BlockingTest {

    private val blocked = setOf("com.instagram.android", "com.google.android.youtube")
    private val neverBlock = setOf(
        "dev.rakshit.focuslock",
        "com.android.settings",
        "com.motorola.launcher3",
    )

    @Test
    fun `a blocked app is blocked during focus`() {
        assertTrue(shouldBlock("com.instagram.android", PhaseKind.FOCUS, blocked, neverBlock))
    }

    @Test
    fun `the same app is allowed during both kinds of break`() {
        assertFalse(shouldBlock("com.instagram.android", PhaseKind.SHORT_BREAK, blocked, neverBlock))
        assertFalse(shouldBlock("com.instagram.android", PhaseKind.LONG_BREAK, blocked, neverBlock))
    }

    @Test
    fun `nothing is blocked when no session is running`() {
        assertFalse(shouldBlock("com.instagram.android", null, blocked, neverBlock))
    }

    @Test
    fun `an app that was never picked is allowed during focus`() {
        assertFalse(shouldBlock("com.whatsapp", PhaseKind.FOCUS, blocked, neverBlock))
    }

    @Test
    fun `the never block list wins even if an app is on both lists`() {
        // This is the lockout case. Settings must stay reachable even if it
        // somehow ends up in the blocked set.
        val bothLists = blocked + "com.android.settings" + "com.motorola.launcher3" + "dev.rakshit.focuslock"
        for (pkg in neverBlock) {
            assertFalse(
                "$pkg was blocked despite being on the never block list",
                shouldBlock(pkg, PhaseKind.FOCUS, bothLists, neverBlock),
            )
        }
    }
}
