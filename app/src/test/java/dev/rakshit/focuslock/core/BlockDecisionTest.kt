package dev.rakshit.focuslock.core

import org.junit.Assert.assertEquals
import org.junit.Test

class BlockDecisionTest {

    /**
     * The regression this type exists for. Before the session has been read
     * back from storage the phase is unknown, and the block screen used to
     * treat that as focus being over and dismiss itself on its first frame.
     * The blocked app then simply opened.
     */
    @Test
    fun `nothing loaded yet is not a reason to dismiss`() {
        assertEquals(BlockDecision.WAITING, blockDecision(known = false, phase = null))
    }

    @Test
    fun `an unknown phase stays waiting even if focus is what arrives later`() {
        assertEquals(
            BlockDecision.WAITING,
            blockDecision(known = false, phase = PhaseKind.FOCUS),
        )
    }

    @Test
    fun `focus shows the block screen`() {
        assertEquals(BlockDecision.SHOW, blockDecision(known = true, phase = PhaseKind.FOCUS))
    }

    @Test
    fun `a break dismisses it`() {
        assertEquals(
            BlockDecision.DISMISS,
            blockDecision(known = true, phase = PhaseKind.SHORT_BREAK),
        )
        assertEquals(
            BlockDecision.DISMISS,
            blockDecision(known = true, phase = PhaseKind.LONG_BREAK),
        )
    }

    @Test
    fun `a finished plan dismisses it`() {
        assertEquals(BlockDecision.DISMISS, blockDecision(known = true, phase = null))
    }
}
