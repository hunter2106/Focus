package dev.rakshit.focuslock.core

/**
 * The single decision the accessibility service makes, as a pure function.
 *
 * [neverBlock] is checked before [blocked], so no bug in the app picker, no
 * bad value in storage and no future feature can block the launcher, Settings,
 * the dialer or this app itself. Locking yourself out of your own phone is the
 * one failure this app must make structurally impossible, not merely unlikely.
 */
fun shouldBlock(
    packageName: String,
    phase: PhaseKind?,
    blocked: Set<String>,
    neverBlock: Set<String>,
): Boolean {
    if (phase?.isFocus != true) return false
    if (packageName in neverBlock) return false
    return packageName in blocked
}
