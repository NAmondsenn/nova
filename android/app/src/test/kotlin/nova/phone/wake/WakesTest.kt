package nova.phone.wake

import org.junit.Assert.assertEquals
import org.junit.Test

class WakesTest {
    private var bar = USUAL_BAR
    private val wakes = Wakes { bar }

    /** Which of these scores, one after another, are wakes. */
    private fun hear(vararg scores: Float) = scores.filter { wakes.heard(it) }

    @Test fun `one Hey Nova is one wake, and another two seconds later is another`() {
        assertEquals(listOf(0.6f), hear(0f, 0.2f, 0.6f, 0.9f, 0.9f, 0.3f, 0f))
        // The 25 which don't count, with the four above.
        assertEquals(emptyList<Float>(), hear(*FloatArray(21) { 0.8f }))
        assertEquals(listOf(0.7f), hear(0.7f))
    }

    @Test fun `the bar is the brain's, and a change is used at once`() {
        assertEquals(listOf(0.5f), hear(0.49f, 0.5f))
        hear(*FloatArray(25))
        bar = 0.75f
        assertEquals(emptyList<Float>(), hear(0.74f))
        bar = 0.3f
        assertEquals(listOf(0.3f), hear(0.3f))
    }
}
