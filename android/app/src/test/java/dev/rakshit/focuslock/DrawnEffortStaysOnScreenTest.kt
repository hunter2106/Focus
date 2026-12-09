package dev.rakshit.focuslock

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The drawn effort is for drawing, and this is what keeps it there.
 *
 * effortToDraw runs the clock forward from its last report so the countdown
 * on screen moves instead of stepping every five seconds. That figure is
 * ahead of what the two devices have agreed on, by design and by at most one
 * sampling interval. Anything that decides whether an app is held must read
 * the banked figure instead, because a block released on a prediction is the
 * one failure this project cannot have.
 *
 * A comment at each call site was the alternative, and comments do not fail
 * builds. So the rule is structural: three files may name it, and a fourth
 * that reaches for it has to come here and say why, which is exactly the
 * conversation worth forcing.
 */
class DrawnEffortStaysOnScreenTest {

    private val allowed = setOf(
        // Where it lives.
        "core/Effort.kt",
        // The one tick the timer screen draws from.
        "ui/SessionClock.kt",
    )

    private fun repoRoot(): File {
        var dir: File? = File(".").canonicalFile
        while (dir != null) {
            if (File(dir, ".git").exists()) return dir
            dir = dir.parentFile
        }
        throw IllegalStateException("no .git above ${File(".").canonicalPath}")
    }

    /**
     * The shipped code only. Tests may name the thing they are about, and
     * this file has to name it twice to state the rule at all, so a walk
     * that included them would be a rule about its own prose.
     */
    private fun sources(): List<File> {
        val main = File(repoRoot(), "android/app/src/main")
        return main.walkTopDown().filter { it.isFile && it.extension == "kt" }.toList()
    }

    private fun named(file: File): String =
        file.path.substringAfterLast("focuslock${File.separator}")

    @Test
    fun `only the drawing path names the drawn effort`() {
        val named = sources()
            .filter { it.readText().contains("effortToDraw") }
            .map { named(it) }
            .sorted()
        assertEquals(
            "Something outside the drawing path now reads the predicted " +
                "effort. If it decides whether an app is held it must read " +
                "the banked figure; if it only draws, add it above.",
            allowed.sorted(),
            named,
        )
    }

    @Test
    fun `the block screen reads the banked figure`() {
        // The other half of the same rule, stated positively: this screen is
        // the thing standing between you and the app, so it has to be asking
        // the question whose answer both devices share.
        val screen = File(
            repoRoot(),
            "android/app/src/main/java/dev/rakshit/focuslock/ui/BlockActivity.kt",
        )
        assertTrue("BlockActivity.kt is missing", screen.isFile)
        assertTrue(
            "The block screen should derive its phase from the banked clock",
            screen.readText().contains("phaseSnapshotBanked"),
        )
    }

    @Test
    fun `there is exactly one place the drawn figure is computed`() {
        // A second tick would be a second answer, and the two would differ by
        // whatever the scheduler gave them. This is the same argument the
        // tracker's single writer rests on.
        val computing = sources().count { it.readText().contains("fun drawnNow(") }
        assertEquals(1, computing)
    }
}
