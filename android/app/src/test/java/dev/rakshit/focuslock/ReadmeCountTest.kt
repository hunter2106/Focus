package dev.rakshit.focuslock

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

/**
 * Keeps the README's claim about the phone's test count true.
 *
 * It said 251 while the suite grew past 300, because nothing checked it. The
 * PC half has had desktop/tests/test_readme.py for exactly this reason, and
 * the Android half is the half a Python test cannot count.
 *
 * Counting `@Test` methods rather than asking the test runner, because a test
 * cannot ask how many tests are in the run that contains it. The two agree as
 * long as nothing here is parameterised, and the numbers are compared, so the
 * day something is, this fails and says so.
 */
class ReadmeCountTest {

    private val stated = Regex("""testDebugUnitTest\s+#\s+(\d+)\s+unit tests""")


    @Test
    fun `the readme states the phone's test count and states the real one`() {
        val root = repoRoot()
        val readme = File(root, "README.md")
        val match = stated.find(readme.readText())
        assertNotNull(
            "The README should say how many phone tests there are, in the form " +
                "'./gw :app:testDebugUnitTest     # <n> unit tests'.",
            match,
        )

        val tests = File(root, "android/app/src/test").walkTopDown()
            .filter { it.isFile && it.extension == "kt" }
            .sumOf { file -> file.readLines().count { it.trim().startsWith("@Test") } }

        assertEquals(
            "The README says ${match!!.groupValues[1]} phone tests and there are " +
                "$tests. Update the README rather than this test.",
            tests,
            match.groupValues[1].toInt(),
        )
    }
}
