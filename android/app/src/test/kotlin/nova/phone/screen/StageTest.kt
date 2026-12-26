package nova.phone.screen

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StageTest {
    @Test fun `all is where the picture has it, in a window of the picture's size`() {
        val places = placesFor(412f, 860f, bar = 24f, words = 30f)
        assertEquals(387f, places.middle, 0.1f)
        assertEquals(613f, places.words, 0.1f)
        assertEquals(1f, places.scale)
    }

    @Test fun `a taller phone has it as far down, and no larger`() {
        val places = placesFor(480f, 1040f, bar = 48f, words = 30f)
        assertEquals(0.45f, places.middle / 1040, 0.001f)
        assertEquals(1f, places.scale)
    }

    @Test fun `the orb, its words and the edges never meet, in any window and with letters of any size`() {
        // From a small phone's half to a large one's whole, both ways up, and from one line to five large ones.
        for (width in 220..1040 step 20) for (height in 220..1040 step 20) for (bar in listOf(0f, 24f, 48f)) {
            for (words in listOf(30f, 66f, 102f, 250f)) {
                // Letters which take up a window by themselves leave no room for anything.
                if (height - bar < words + 80) continue
                val places = placesFor(width.toFloat(), height.toFloat(), bar, words)
                val of = "$width x $height, $bar, $words: ${places.middle}, ${places.scale}, ${places.words}"
                val body = 150 * places.scale
                assertTrue(of, body > 0 && body <= width / 2f + 0.01f)
                assertTrue(of, places.middle - body > 0)
                assertTrue(of, places.middle + body <= places.words - 15.99f)
                assertTrue(of, places.words + words <= height - bar - 23.99f)
            }
        }
    }

    @Test fun `word of a newer app moves nothing upright, and on its side the words stand above it`() {
        // It takes 72 dp on top of the bar.
        val upright = placesFor(412f, 860f, bar = 24f + 72f, words = 30f)
        assertEquals(387f, upright.middle, 0.1f)
        assertEquals(613f, upright.words, 0.1f)
        assertEquals(1f, upright.scale)
        val side = placesFor(915f, 412f, bar = 24f + 72f, words = 30f)
        assertTrue("${side.words}", side.words + 30 <= 412 - 96 - 23.99f)
        assertTrue("${side.scale}", side.scale > 0.5f)
    }

    @Test fun `the first opening is where its picture has it, and rises above the keyboard whole`() {
        // The orb is higher than when it is to be talked to, and still at its full size.
        val places = placesFor(412f, 860f, bar = 24f, words = 215f, first = true)
        assertEquals(232f, places.middle, 0.1f)
        assertEquals(440f, places.words, 0.1f)
        assertEquals(1f, places.scale)
        val above = placesFor(412f, 860f, bar = 320f, words = 215f, first = true)
        assertTrue("${above.words}", above.words + 215 <= 860 - 320)
        assertTrue("${above.scale}", above.scale > 0.6f && above.middle - 150 * above.scale > 0)
        assertTrue("${above.middle}", above.middle + 150 * above.scale < above.words)
    }

    @Test fun `on its side the orb is smaller, and still something to see and to press`() {
        val places = placesFor(915f, 412f, bar = 24f, words = 30f)
        assertTrue("${places.scale}", places.scale > 0.6f)
        // At its smallest too, on a small phone with the largest letters.
        assertTrue(300 * placesFor(640f, 360f, bar = 24f, words = 102f).scale > 100)
    }
}
