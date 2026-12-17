package dev.rakshit.focuslock

import java.io.File

/**
 * The top of the repository, for the tests that read files rather than code.
 *
 * Found by walking up to the directory that holds .git, rather than by
 * counting ".." from the working directory: Gradle runs tests from the
 * module directory, and a relative path silently stopped covering the
 * repository root once the app moved into android/.
 *
 * One copy. There were two, each with the same comment explaining the
 * same trap, which is how a third gets written with the trap still in it.
 */
fun repoRoot(): File {
    var dir: File? = File(".").canonicalFile
    while (dir != null) {
        if (File(dir, ".git").exists()) return dir
        dir = dir.parentFile
    }
    error("No .git found above " + File(".").canonicalPath)
}
