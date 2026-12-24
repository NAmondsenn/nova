package nova.phone.screen

import nova.phone.talk.Face
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone's orb beside the one voice_assistant/orb_drawing.py draws, as android/make_orb_expected.py wrote that down. */
class OrbMathTest {
    private val expected = javaClass.getResource("/orb_expected.txt")!!.readText().lines()
        .filter { it.isNotEmpty() && !it.startsWith("#") }.map { it.split(" ") }

    private fun numbers(line: List<String>, from: Int) = line.drop(from).map { it.toFloat() }.toFloatArray()

    private fun of(pose: Pose) = floatArrayOf(pose.x, pose.y, pose.turn, pose.across, pose.down, pose.opacity)

    private fun assertWhole(scale: Double, opacity: Double, grey: Double, orb: OrbMath) =
        assertArrayEquals(doubleArrayOf(scale, opacity, grey), doubleArrayOf(orb.scale, orb.opacity, orb.grey), 1e-6)

    @Test fun `every part is where the clock's orb has it, at each face's speeds`() {
        var orb = OrbMath()
        var looked = 0
        for (line in expected) {
            if (line[0] == "face") {
                val face = Face.valueOf(line[1])
                val seconds = line[2].toDouble()
                if (seconds == 0.0) orb = OrbMath().apply { settle(face) } else orb.move(face, seconds)
                assertEquals("$line", line[3].toDouble(), orb.scale, 1e-6)
            }
            if (line[0] == "pose") {
                assertArrayEquals("$line", numbers(line, 2), of(orb.poses[line[1].toInt()]), 0.001f)
                looked++
            }
        }
        assertEquals(4 * 3 * 8, looked)
    }

    @Test fun `every part has the clock's colours, as far out as it goes`() {
        var looked = 0
        for (line in expected) {
            if (line[0] == "gradient") {
                val part = PARTS[line[1].toInt()]
                assertArrayEquals("$line", numbers(line, 2), floatArrayOf(part.reach, part.reach * part.squash), 0.001f)
            }
            if (line[0] == "colour") {
                val part = PARTS[line[1].toInt()]
                // An alpha is a whole number of 255 here, which it isn't there.
                assertArrayEquals("$line", numbers(line, 3), colourAt(part, line[2].toFloat() * part.stops.last()), 0.003f)
                looked++
            }
        }
        assertEquals(8 * 7, looked)
    }

    /** What Android has a gradient be [at] that stop: it mixes its colours with their alpha multiplied in, as a page does. */
    private fun colourAt(part: Part, at: Float): FloatArray {
        val next = part.stops.indexOfFirst { it > at }
        val along = (at - part.stops[next - 1]) / (part.stops[next] - part.stops[next - 1])
        val (from, to) = listOf(next - 1, next).map { stop ->
            val colour = part.colours[stop]
            val alpha = (colour ushr 24) / 255f
            floatArrayOf((colour shr 16 and 255) / 255f * alpha, (colour shr 8 and 255) / 255f * alpha,
                (colour and 255) / 255f * alpha, alpha)
        }
        return FloatArray(4) { from[it] + (to[it] - from[it]) * along }
    }

    @Test fun `each face has the size and strength of the picture`() {
        val whole = mapOf(Face.IDLE to listOf(0.74, 0.78, 0.0), Face.IN_CALL to listOf(0.74, 0.78, 0.0),
            Face.LISTENING to listOf(1.0, 1.0, 0.0), Face.THINKING to listOf(0.82, 1.0, 0.0),
            Face.SPEAKING to listOf(1.0, 1.0, 0.0), Face.NO_LINK to listOf(0.74, 0.34, 0.9))
        for (face in Face.entries) {
            val (scale, opacity, grey) = whole[face]!!
            assertWhole(scale, opacity, grey, OrbMath().apply { settle(face) })
        }
    }

    @Test fun `a change of face moves nothing at once, and is over in less than half a second`() {
        val orb = OrbMath()
        orb.settle(Face.LISTENING)
        orb.move(Face.LISTENING, 3.3)
        val before = orb.poses.map { of(it) }
        orb.move(Face.IDLE, 0.0)
        for ((was, pose) in before.zip(orb.poses)) assertArrayEquals(was, of(pose), 0f)
        assertWhole(1.0, 1.0, 0.0, orb)
        orb.move(Face.IDLE, 0.2)
        assertWhole(0.87, 0.89, 0.0, orb)
        // Another change halfway goes on from there, too.
        orb.move(Face.SPEAKING, 0.0)
        assertWhole(0.87, 0.89, 0.0, orb)
        orb.move(Face.SPEAKING, 0.2)
        assertWhole(0.935, 0.945, 0.0, orb)
        orb.move(Face.SPEAKING, 0.2)
        assertWhole(1.0, 1.0, 0.0, orb)
    }

    @Test fun `with no link it fades to grey and is still, and goes on from there`() {
        val orb = OrbMath()
        orb.settle(Face.SPEAKING)
        orb.move(Face.SPEAKING, 1.1)
        assertTrue(orb.moves)
        val before = orb.poses.map { of(it) }
        orb.move(Face.NO_LINK, 0.2)
        assertWhole(0.87, 0.67, 0.45, orb)
        assertTrue(orb.moves)
        orb.move(Face.NO_LINK, 0.3)
        assertWhole(0.74, 0.34, 0.9, orb)
        assertFalse(orb.moves)
        for ((was, pose) in before.zip(orb.poses)) assertArrayEquals(was, of(pose), 0f)
        // It wasn't drawn for as long as there was no link, so the next frame comes after all of that.
        orb.move(Face.IDLE, 60.0)
        for ((was, pose) in before.zip(orb.poses)) assertArrayEquals(was, of(pose), 0f)
        assertWhole(0.74, 0.34, 0.9, orb)
        orb.move(Face.IDLE, 0.2)
        assertWhole(0.74, 0.56, 0.45, orb)
    }
}
