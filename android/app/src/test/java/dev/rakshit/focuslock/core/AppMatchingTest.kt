package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The same distraction, named twice.
 *
 * A desktop blocks `discord` and a phone blocks `com.discord`, and without a
 * translation the two devices enforce two different lists. That is the thing
 * the project is against: block Slack on the laptop, pick up the phone, and
 * Slack opens.
 */
class DesktopProgramNameTest {

    @Test
    fun `a plain name is itself`() {
        assertEquals("discord", desktopProgramName("discord"))
    }

    @Test
    fun `case does not matter`() {
        assertEquals("discord", desktopProgramName("Discord"))
        assertEquals("vlc", desktopProgramName("VLC"))
    }

    @Test
    fun `the desktop suffix comes off`() {
        // What a real freeze list on this machine actually contains.
        assertEquals("telegram", desktopProgramName("telegram-desktop"))
    }

    @Test
    fun `a flatpak or snap reverse domain name keeps only the program`() {
        assertEquals("discord", desktopProgramName("com.discordapp.Discord"))
        assertEquals("vlc", desktopProgramName("org.videolan.VLC"))
    }

    @Test
    fun `a path keeps only the last part`() {
        assertEquals("slack", desktopProgramName("/usr/bin/slack"))
    }

    @Test
    fun `other packaging suffixes come off too`() {
        assertEquals("firefox", desktopProgramName("firefox-bin"))
        assertEquals("brave", desktopProgramName("Brave.AppImage"))
    }

    @Test
    fun `a name that is only a suffix never becomes empty`() {
        // An empty name would match the empty key and block whatever that
        // mapped to, so the guard is that something is always left.
        assertTrue(desktopProgramName("-bin").isNotEmpty())
        assertTrue(desktopProgramName(".exe").isNotEmpty())
    }

    @Test
    fun `blank in, blank out`() {
        assertEquals("", desktopProgramName("   "))
    }
}

class PackagesForADesktopListTest {

    @Test
    fun `the real freeze list on this machine translates`() {
        val found = packagesForDesktop(listOf("discord", "telegram-desktop", "slack", "vlc"))
        assertEquals(
            setOf("com.discord", "org.telegram.messenger", "org.telegram.plus",
                  "com.Slack", "org.videolan.vlc"),
            found,
        )
    }

    @Test
    fun `a program with no phone app is dropped rather than guessed at`() {
        // Nothing on Android is nautilus, and a guess here would either fail
        // to block something you asked for or block something you did not.
        assertEquals(emptySet<String>(), packagesForDesktop(listOf("nautilus", "gedit")))
    }

    @Test
    fun `one program with two builds gives both`() {
        assertTrue(packagesForDesktop(listOf("telegram")).size >= 2)
    }

    @Test
    fun `an empty list gives nothing`() {
        assertEquals(emptySet<String>(), packagesForDesktop(emptyList()))
    }

    @Test
    fun `with an installed set only what is on the phone comes back`() {
        val found = packagesForDesktop(
            listOf("discord", "slack"),
            installed = setOf("com.discord"),
        )
        assertEquals(setOf("com.discord"), found)
    }

    @Test
    fun `without an installed set nothing is filtered`() {
        // The blocker wants this: blocking a package that is not installed
        // costs nothing, and an app installed mid session should be caught.
        assertEquals(setOf("com.discord", "com.Slack"),
                     packagesForDesktop(listOf("discord", "slack")))
    }

    @Test
    fun `the names that could not be matched are reported`() {
        assertEquals(listOf("nautilus"),
                     unmatchedDesktopNames(listOf("discord", "nautilus")))
    }

    @Test
    fun `blank entries are not reported as unmatched`() {
        assertEquals(emptyList<String>(), unmatchedDesktopNames(listOf("", "  ")))
    }
}

class WhatThisPhoneBlocksTest {

    @Test
    fun `your own picks survive a session from the pc`() {
        // A union rather than a replacement: the phone has distractions a
        // laptop does not.
        val found = blockedFor(own = setOf("com.instagram.android"),
                               remoteFreeze = listOf("discord"))
        assertTrue("com.instagram.android" in found)
        assertTrue("com.discord" in found)
    }

    @Test
    fun `the pc's list needs no second picking here`() {
        val found = blockedFor(own = emptySet(), remoteFreeze = listOf("slack"))
        assertEquals(setOf("com.Slack"), found)
    }

    @Test
    fun `with no session it is just your own picks`() {
        val own = setOf("com.reddit.frontpage")
        assertEquals(own, blockedFor(own = own, remoteFreeze = emptyList()))
    }

    @Test
    fun `an app on both lists appears once`() {
        val found = blockedFor(own = setOf("com.discord"), remoteFreeze = listOf("discord"))
        assertEquals(setOf("com.discord"), found)
    }
}
