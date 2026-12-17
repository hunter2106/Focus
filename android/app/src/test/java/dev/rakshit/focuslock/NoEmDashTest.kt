package dev.rakshit.focuslock

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The house style forbids the em dash. A rule with nothing checking it comes
 * back, so this runs as part of every `gradlew test` and blocks the build.
 * The character is built from its code point here so this file does not fail
 * itself.
 */
class NoEmDashTest {

    // Built from its code point so this file cannot contain the character it
    // forbids, and so no editor or tool can quietly rewrite an escape into
    // the literal. Writing it as a Kotlin escape did exactly that once.
    private val emDash = 0x2014.toChar()

    private val checkedExtensions = setOf(
        "kt", "kts", "java", "xml", "md", "toml", "properties", "pro", "txt", "sh", "yml", "yaml",
        "py", "json", "service", "cfg",
    )

    private val skippedDirs = setOf(
        ".git", "build", ".gradle", ".kotlin", ".idea", "gradle-wrapper",
        "__pycache__", ".pytest_cache", ".venv", "node_modules",
    )


    @Test
    fun `no em dash anywhere in the project sources`() {
        val repoRoot = repoRoot()
        val offenders = repoRoot.walkTopDown()
            .onEnter { it.name !in skippedDirs }
            .filter { it.isFile && it.extension.lowercase() in checkedExtensions }
            .flatMap { file ->
                file.readLines().withIndex()
                    .filter { (_, line) -> line.contains(emDash) }
                    .map { (index, line) ->
                        "${file.relativeTo(repoRoot)}:${index + 1}: ${line.trim()}"
                    }
            }
            .toList()

        assertTrue(
            "Em dash found. Use a comma, colon, semicolon, full stop, brackets, " +
                "or the middle dot separator instead:\n" + offenders.joinToString("\n"),
            offenders.isEmpty(),
        )
    }
}
