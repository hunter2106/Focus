package dev.rakshit.focuslock.core

/**
 * The same distraction, named twice.
 *
 * A desktop blocks processes and a phone blocks packages, and the two have
 * nothing in common as strings: Linux sees `discord`, Android sees
 * `com.discord`. Without a translation between them the two devices enforce
 * two different lists, which is the thing the whole project is against: you
 * block Slack on the laptop, pick up the phone, and Slack opens.
 *
 * Everything here is pure. No Android, no package manager, no I/O, so the
 * awkward cases are tested rather than discovered: a process named for its
 * binary, a flatpak's reverse domain name, and a program that has no phone
 * app at all.
 *
 * The map is deliberately small and deliberately not clever. Guessing from
 * the name would be worse than useless here, because a wrong guess either
 * fails to block something you asked to be blocked, or blocks something you
 * did not: `telegram-desktop` and `org.telegram.messenger` share no
 * substring, while `maps` would match both a map app and nothing you meant.
 */

/**
 * What a desktop process is called on Android, best known first.
 *
 * More than one package where a program genuinely has more than one build.
 * Telegram ships an official client and a popular fork; someone blocking
 * Telegram means both.
 */
val DESKTOP_TO_ANDROID: Map<String, List<String>> = mapOf(
    "discord" to listOf("com.discord"),
    "slack" to listOf("com.Slack"),
    "telegram" to listOf("org.telegram.messenger", "org.telegram.plus"),
    "whatsapp" to listOf("com.whatsapp", "com.whatsapp.w4b"),
    "signal" to listOf("org.thoughtcrime.securesms"),
    "element" to listOf("im.vector.app"),
    "thunderbird" to listOf("net.thunderbird.android"),
    "spotify" to listOf("com.spotify.music"),
    "vlc" to listOf("org.videolan.vlc"),
    "steam" to listOf("com.valvesoftware.android.steam.community"),
    "chrome" to listOf("com.android.chrome"),
    "chromium" to listOf("org.chromium.chrome"),
    "firefox" to listOf("org.mozilla.firefox"),
    "brave" to listOf("com.brave.browser"),
    "youtube" to listOf("com.google.android.youtube"),
    "netflix" to listOf("com.netflix.mediaclient"),
    "reddit" to listOf("com.reddit.frontpage"),
    "twitter" to listOf("com.twitter.android"),
    "x" to listOf("com.twitter.android"),
    "instagram" to listOf("com.instagram.android"),
    "facebook" to listOf("com.facebook.katana"),
    "messenger" to listOf("com.facebook.orca"),
    "tiktok" to listOf("com.zhiliaoapp.musically"),
    "teams" to listOf("com.microsoft.teams"),
    "zoom" to listOf("us.zoom.videomeetings"),
    "skype" to listOf("com.skype.raider"),
    "notion" to listOf("notion.id"),
    "obsidian" to listOf("md.obsidian"),
)

/**
 * The bare program name inside whatever a desktop happens to call it.
 *
 * Four shapes all mean the same program, and all four turn up in a real
 * freeze list: `discord`, `Discord`, `discord-desktop`, and the reverse
 * domain name a flatpak or snap uses, `com.discordapp.Discord`. A list of
 * every spelling would be a list that goes stale the first time a packager
 * renames something.
 *
 * The reverse domain case takes the last part, which is the program; the
 * rest is the vendor. Then the common packaging suffixes come off, and what
 * is left is lowercased.
 */
fun desktopProgramName(raw: String): String {
    var name = raw.trim().lowercase()
    if (name.isEmpty()) return ""
    // A path, if someone put one in the list.
    name = name.substringAfterLast('/')
    // A reverse domain name: com.discordapp.Discord, org.videolan.VLC.
    if (name.count { it == '.' } >= 2) {
        name = name.substringAfterLast('.')
    }
    for (suffix in SUFFIXES) {
        if (name.length > suffix.length && name.endsWith(suffix)) {
            name = name.dropLast(suffix.length)
            break
        }
    }
    return name.trim('-', '_', ' ')
}

private val SUFFIXES = listOf("-desktop", "-bin", "-stable", ".exe", ".appimage", "-nightly")

/**
 * The packages to block on this phone, for a desktop freeze list.
 *
 * Unknown names are dropped rather than guessed at. A program with no phone
 * app is the common case, not an error: nothing on Android is `nautilus`.
 *
 * With [installed] given, only packages actually on the phone come back, so
 * the screen can say what will really be blocked instead of listing apps you
 * do not have. Passing null skips that filter, which is what the blocker
 * itself wants: blocking a package that is not installed costs nothing, and
 * an app installed after the session started should still be caught.
 */
fun packagesForDesktop(
    freeze: Collection<String>,
    installed: Set<String>? = null,
): Set<String> {
    val found = linkedSetOf<String>()
    for (raw in freeze) {
        val packages = DESKTOP_TO_ANDROID[desktopProgramName(raw)] ?: continue
        for (name in packages) {
            if (installed == null || name in installed) found.add(name)
        }
    }
    return found
}

/**
 * Everything this phone should block during a focus phase.
 *
 * The union of what you picked here and what the PC is holding, because the
 * two devices are meant to be one session. Picking an app on the phone that
 * the PC has never heard of still blocks it; so does the PC's list, without
 * you having to pick it here a second time.
 *
 * A union rather than a replacement, and that is the deliberate choice. The
 * phone has distractions a laptop does not, and a session adopted from the
 * PC should add to your list rather than quietly throw it away.
 */
fun blockedFor(own: Set<String>, remoteFreeze: Collection<String>): Set<String> =
    own + packagesForDesktop(remoteFreeze)

/**
 * The names in a freeze list that have no phone app, for saying so.
 *
 * Worth showing rather than hiding. "Your PC also holds nautilus and
 * thunar, which have nothing to block here" is the difference between a
 * list that looks incomplete and one that is explained.
 */
fun unmatchedDesktopNames(freeze: Collection<String>): List<String> =
    freeze.filter { it.isNotBlank() && desktopProgramName(it) !in DESKTOP_TO_ANDROID }
        .distinct()
