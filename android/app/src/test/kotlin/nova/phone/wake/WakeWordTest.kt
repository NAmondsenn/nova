package nova.phone.wake

import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import kotlin.math.PI
import kotlin.math.floor
import kotlin.math.sin

/** One of openWakeWord's own models, which the workflow fetches. The wake word's is "Hey Jarvis", as anyone may have that. */
internal fun model(name: String) = File(System.getProperty("models")!!, "$name.onnx").readBytes()

/** The phone's copy of openWakeWord beside openWakeWord itself, as android/make_wake_expected.py wrote that down. */
class WakeWordTest {
    private val wake = WakeWord(model("melspectrogram"), model("embedding_model"), model("hey_jarvis_v0.1"))
    private val expected = JSONObject(javaClass.getResource("/wake_expected.json")!!.readText())
    private val chunks = signal().asList().chunked(WakeWord.CHUNK).map { it.toShortArray() }

    @After fun close() = wake.close()

    @Test fun `it makes of a sound what openWakeWord makes of it`() {
        val scores = chunks.map { wake.score(it) }
        val wanted = expected.getJSONArray("scores")
        // To a share of each, as nothing here is like the wake word: the highest is 0.0001. With its features the
        // wrong way round, the model gives some of them a twentieth of what they are, and others three times that.
        for (i in 30 until 50) {
            val score = wanted.getDouble(i).toFloat()
            assertEquals("score $i", score, scores[i], score / 20)
        }
        val features = wake.features()
        assertEquals(16, features.size)
        for (row in 0 until 16) {
            assertArrayEquals("features $row", floats(expected.getJSONArray("features").getJSONArray(row)), features[row], 0.01f)
        }
    }

    @Test fun `it is sure of nothing until it has heard enough`() {
        repeat(5) { assertEquals(0f, wake.score(ShortArray(WakeWord.CHUNK)), 0f) }
    }

    @Test fun `a chunk of another size is refused`() {
        assertThrows(IllegalArgumentException::class.java) { wake.score(ShortArray(1000)) }
    }

    @Test fun `a reset forgets what it heard, and it hears the same again`() {
        val first = chunks.map { wake.score(it) }
        wake.reset()
        assertTrue(wake.features().isEmpty())
        assertEquals(first, chunks.map { wake.score(it) })
    }

    @Test fun `its twin goes on from what it has heard, and each then hears its own sound`() {
        val scores = chunks.map { wake.score(it) }
        wake.reset()
        for (chunk in chunks.take(25)) wake.score(chunk)
        val twin = wake.twin()
        // The one hears the rest, and the other silence in between.
        val rest = chunks.drop(25).map {
            wake.score(ShortArray(WakeWord.CHUNK))
            twin.score(it)
        }
        assertEquals(scores.drop(25), rest)
    }

    private fun floats(row: JSONArray) = FloatArray(row.length()) { row.getDouble(it).toFloat() }

    /** The sound make_wake_expected.py makes, the same to the sample. */
    private fun signal(): ShortArray {
        var s = 1L
        return ShortArray(4 * 16_000) { i ->
            val t = i / 16_000.0
            s = (1103515245L * s + 12345L) % (1L shl 31)
            val noise = (s shr 16) % 2001 - 1000
            (floor(6000 * sin(2 * PI * (200 + 300 * t) * t) + 0.5).toLong() + noise).toShort()
        }
    }
}
