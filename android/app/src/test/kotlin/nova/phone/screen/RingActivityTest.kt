package nova.phone.screen

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class RingActivityTest {
    @Test fun `the glow is where the picture has it, in a window of the picture's size`() {
        val glow = glowFor(412f, 860f)
        // The orb at 2.1 times its full size, with its middle just under the window.
        assertEquals(2.1f * ORB, glow.across, 1f)
        assertEquals(868.6f, glow.top + glow.across / 2, 0.1f)
    }

    @Test fun `on its side the glow is as wide as the window, and shows round Stop`() {
        val glow = glowFor(860f, 412f)
        assertEquals(860f, glow.across, 0.1f)
        // The orb's body reaches 150 of its 526 dp from its middle, and Stop is 196 dp wide.
        assertTrue("${glow.across}", 2 * 150 * glow.across / ORB > 2 * 196)
    }

    @Test fun `in any window it rises from the bottom, whole across`() {
        for (width in 220..1040 step 20) for (height in 220..1040 step 20) {
            val glow = glowFor(width.toFloat(), height.toFloat())
            val of = "$width x $height: ${glow.across}, ${glow.top}"
            assertTrue(of, glow.across >= width)
            assertTrue(of, glow.top < height && glow.top + glow.across > height)
            assertEquals(of, 1.01f, (glow.top + glow.across / 2) / height, 0.001f)
        }
    }
}
