package nova.phone.screen

import nova.phone.Added
import nova.phone.Look
import nova.phone.drive.Phase
import nova.phone.link.LinkState
import nova.phone.lookFor
import nova.phone.talk.Face
import nova.phone.waitingFor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StageTest {
    @Test fun `all is where the picture has it, in a window of the picture's size`() {
        // The large button is 72 dp tall and stands 20 above the system's bar.
        val places = placesFor(412f, 860f, bar = 24f + 92f, words = 30f)
        assertEquals(370f, places.middle, 0.1f)
        assertEquals(593f, places.words, 0.1f)
        assertEquals(1f, places.scale)
    }

    @Test fun `a taller phone has it as far down, and no larger`() {
        val places = placesFor(480f, 1040f, bar = 48f, words = 30f)
        assertEquals(0.43f, places.middle / 1040, 0.001f)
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
        // It takes 64 dp on top of the large button.
        val upright = placesFor(412f, 860f, bar = 24f + 92f + 64f, words = 30f)
        assertEquals(370f, upright.middle, 0.1f)
        assertEquals(593f, upright.words, 0.1f)
        assertEquals(1f, upright.scale)
        val side = sidePlacesFor(915f, 412f, bar = 44f, right = 8f, words = 30f, buttons = 72f + 64f)
        assertTrue("${side.words}", side.words + 30 <= side.buttons - 23.99f)
        assertEquals(1f, side.scale)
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

    @Test fun `on its side all is where the picture has it, with the orb beside the words`() {
        val places = sidePlacesFor(860f, 412f, bar = 44f, right = 8f, words = 30f, buttons = 72f)
        assertEquals(214f, places.middle, 0.1f)
        assertEquals(1f, places.scale)
        assertEquals(630f, places.column, 0.1f)
        assertEquals(380f, places.widest, 0.1f)
        assertEquals(133f, places.words, 0.1f)
        assertEquals(240f, places.buttons, 0.1f)
    }

    @Test fun `on its side the orb, the words and the buttons never meet, and stay in the window`() {
        for (width in 480..1040 step 20) for (height in 220..460 step 20) for (bar in listOf(20f, 44f, 68f)) {
            for (words in listOf(30f, 66f, 130f, 200f)) for (right in listOf(8f, 56f)) {
                val buttons = 72f
                if (height - bar - buttons < words + 40) continue
                val places = sidePlacesFor(width.toFloat(), height.toFloat(), bar, right, words, buttons)
                val of = "$width x $height, $bar, $words: ${places.scale}, ${places.words}, ${places.buttons}"
                assertTrue(of, 150 * places.scale <= minOf(places.middle, height / 2f) + 0.01f && places.scale > 0.5f)
                assertTrue(of, places.middle + 150 * places.scale <= places.column - places.widest / 2 + 0.01f)
                assertTrue(of, places.column + places.widest / 2 <= width - right + 0.01f && places.widest > 0)
                assertTrue(of, places.words >= 0 && places.words + words <= places.buttons - 23.99f)
                assertTrue(of, places.buttons + buttons <= height - bar + 0.01f)
            }
        }
    }

    // What it says on a drive

    private fun onDrive(phase: Phase, link: LinkState? = LinkState.CONNECTED, face: Face = Face.IDLE, ready: Boolean = true, deaf: Boolean = false) =
        lookFor(face, link, Added.YES, stops = false, refused = false, waiting = waitingFor(phase, ready, deaf, muted = false, inCall = false))

    @Test fun `each part of a drive has its words`() {
        assertEquals(Look(Face.IDLE, "Say Hey Nova"), onDrive(Phase.CAR))
        // In this version a walk is as with no drive.
        for (phase in listOf(Phase.WALK, Phase.OFF)) assertEquals(Look(Face.IDLE, "Tap to talk"), onDrive(phase, deaf = true, ready = false))
        for (link in listOf(LinkState.CONNECTED, LinkState.NO_ANSWER, null)) {
            assertEquals(Look(Face.NO_LINK, "Waiting for the car"), onDrive(Phase.STOPPED, link))
        }
    }

    @Test fun `with nobody to hear him the orb is grey, and the words say why`() {
        assertEquals(Look(Face.NO_LINK, "Not hearing anything"), onDrive(Phase.CAR, deaf = true))
        assertEquals(Look(Face.NO_LINK, "Can't listen yet"), onDrive(Phase.CAR, ready = false, deaf = true))
        for (phase in listOf(Phase.CAR, Phase.WALK)) {
            assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), onDrive(phase, LinkState.NO_ANSWER, ready = false, deaf = true))
        }
        // It hasn't been tried yet.
        for (link in listOf(null, LinkState.CONNECTING)) assertEquals("Say Hey Nova", onDrive(Phase.CAR, link, Face.NO_LINK).words)
        assertEquals("Nova doesn't know this phone. Add it again in settings.", onDrive(Phase.CAR, LinkState.UNKNOWN_NAME).words)
    }

    @Test fun `what Nova does is shown on a drive as ever`() {
        for (phase in Phase.entries) {
            assertEquals(Look(Face.LISTENING, "Listening"), onDrive(phase, face = Face.LISTENING, deaf = true))
            assertEquals(Look(Face.SPEAKING, ""), onDrive(phase, face = Face.SPEAKING))
            assertEquals(Look(Face.IN_CALL, "You're on a call"), onDrive(phase, face = Face.IN_CALL))
        }
    }
}
