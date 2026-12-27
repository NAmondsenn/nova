package nova.phone.wake

import nova.phone.talk.Outgoing
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.zip.CRC32
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.sqrt

private const val RATE = 16_000
private const val CHUNK = WakeWord.CHUNK

/** How long a sample is, and when the first is heard: any time will do. */
private const val SAMPLE = 62_500L
private const val START = 5_000_000_000L

/** How long the made-up sounds are, in seconds. */
private const val LENGTH = 15

// The sounds

private class Piece(val pcm: ShortArray, val rate: Int, val atNanos: Long)

/** By how much of itself the car's clock is slower in the Python's sound. */
private const val DRIFT = 50e-6

private val HISS = noise(1, LENGTH * RATE + 2)
private val HISS_OF_HIS = noise(5, LENGTH * RATE + 2)

/** The car's own noise. */
private val road = noise(7, LENGTH * RATE).let { noise ->
    var last = 0.0
    DoubleArray(noise.size) {
        last = 0.9 * last + noise[it]
        0.1 * last
    }
}

private val NOVA = sound(::hers)

private fun square(sample: Double) = sample * sample

private fun rounded(sample: Double) = floor(sample + 0.5).toInt().toShort()

private fun sound(at: (Double) -> Double) = ShortArray(LENGTH * RATE) { rounded(at(it.toDouble() / RATE)) }

/** [every] so many milliseconds of it at a time. */
private fun pieces(sound: ShortArray, rate: Int = RATE, every: Int = 100) = (sound.indices step rate * every / 1000).map {
    Piece(sound.copyOfRange(it, minOf(it + rate * every / 1000, sound.size)), rate, START + it * 1_000_000_000L / rate)
}

private fun noise(seed: Long, count: Int): DoubleArray {
    var last = seed
    return DoubleArray(count) {
        last = (1103515245L * last + 12345L) % (1L shl 31)
        ((last shr 16) % 2001 - 1000).toDouble()
    }
}

private fun hers(seconds: Double) = voice(seconds, 120, HISS)

private fun voice(seconds: Double, pitch: Int, hiss: DoubleArray): Double {
    if (seconds <= 0) return 0.0
    val turns = pitch * seconds - 20 * cos(2 * PI * 0.4 * seconds) / (2 * PI * 0.4)
    var tones = 0.0
    for (k in 1..30) tones += sin(2 * PI * k * turns) / k
    val place = seconds * RATE
    val whole = floor(place).toInt()
    val part = place - whole
    val breath = hiss[whole] * (1 - part) + hiss[whole + 1] * part
    return max(0.0, sin(2 * PI * 2.3 * seconds) + 0.4) * (2500 * tones + breath)
}

private fun car(seconds: Double, drift: Double, voice: (Double) -> Double, lag: Double = 0.18): Double {
    val slower = seconds * (1 - drift)
    return 0.6 * voice(slower - lag) - 0.3 * voice(slower - (lag + 0.007)) + 0.2 * voice(slower - (lag + 0.025))
}

/** A made-up voice in a made-up car, as make_voice_expected.py makes the same two to the sample. No recording is kept here. */
class VoiceRemoverTest {
    // The fitting is done at once here, so that a test always comes to the same.
    private val remover = VoiceRemover { it() }

    /**
     * What [remover] makes of each chunk of [heard], with each of the [pieces] told of just before the chunk it
     * falls in. Each chunk is read as it has been heard, or when [readAt] says for its number.
     */
    private fun clean(
        heard: ShortArray, pieces: List<Piece>, remover: VoiceRemover = this.remover,
        readAt: (Int) -> Long = { START + it * CHUNK * SAMPLE },
    ): List<ShortArray?> {
        val left = ArrayDeque(pieces)
        return List(heard.size / CHUNK) { index ->
            val at = readAt(index)
            while (left.isNotEmpty() && left.first().atNanos < at + CHUNK * SAMPLE) {
                val piece = left.removeFirst()
                remover.played(piece.pcm, piece.rate, piece.atNanos)
            }
            remover.clean(part(heard, index), at)
        }
    }

    /** All that is left of [heard], which is itself where there is nothing to take out. */
    private fun whole(chunks: List<ShortArray?>, heard: ShortArray) =
        chunks.flatMapIndexed { index, chunk -> (chunk ?: part(heard, index)).asList() }.toShortArray()

    private fun left(heard: ShortArray, pieces: List<Piece>) = whole(clean(heard, pieces), heard)

    private fun part(sound: ShortArray, index: Int) = sound.copyOfRange(index * CHUNK, (index + 1) * CHUNK)

    @Test fun `it leaves what the Python leaves, within 1 percent`() {
        val expected = JSONObject(javaClass.getResource("/voice_expected.json")!!.readText())
        val heard = sound { car(it, DRIFT, ::hers) + road[(it * RATE + 0.5).toInt()] }
        assertEquals("The voice isn't the Python's", expected.getLong("played"), checksum(NOVA))
        assertEquals("The car isn't the Python's", expected.getLong("heard"), checksum(heard))
        // What the last six seconds say of the lag, all until then does too, which only the Python can look at.
        val lags = ints(expected.getJSONArray("lags"))
        val ofAll = ints(expected.getJSONArray("lags_of_all"))
        for (index in lags.indices) assertTrue("${lags[index]} and ${ofAll[index]}", abs(lags[index] - ofAll[index]) <= 3)

        val left = left(heard, pieces(NOVA))
        val wanted = ints(expected.getJSONArray("left"))
        val share = expected.getInt("share")
        var wrong = 0.0
        var all = 0.0
        for ((index, sample) in wanted.withIndex()) {
            if (index * share >= left.size) break
            wrong += square(left[index * share] - sample.toDouble())
            all += square(sample.toDouble())
        }
        val apart = sqrt(wrong / all)
        assertTrue("$apart of it is wrong", apart < 0.01)
    }

    @Test fun `a voice of its own over Nova comes through no quieter than 1 dB`() {
        val his = sound { if (it < 8.5) 0.6 * voice(it - 7, 170, HISS_OF_HIS) else 0.0 }
        val without = inTheCar()
        val left = left(ShortArray(without.size) { (without[it] + his[it]).toShort() }, pieces(NOVA))
        val span = 7 * RATE until 17 * RATE / 2
        // How much of his there is in what is left.
        val share = span.sumOf { left[it].toDouble() * his[it] } / span.sumOf { square(his[it].toDouble()) }
        assertTrue("$share of it", share > 0.891)
        // And hers is no more there than before he spoke.
        val hers = ShortArray(left.size) { (left[it] - his[it]).toShort() }
        assertTrue("${quieter(hers, without, span)} dB", quieter(hers, without, span) > 10)
    }

    @Test fun `with nothing of Nova's playing the sound isn't touched and nothing is worked out`() {
        val remover = VoiceRemover { throw AssertionError("Something was worked out") }
        // She begins ten seconds in, and for the first second of hers there is nothing to work with yet.
        val heard = inTheCar().copyOf(137 * CHUNK)
        val first = Piece(NOVA.copyOf(1600), RATE, START + 125 * CHUNK * SAMPLE)
        for ((index, chunk) in clean(heard, listOf(first), remover).withIndex()) {
            if (index < 125) assertNull("$index", chunk) else assertArrayEquals("$index", part(heard, index), chunk)
        }
    }

    @Test fun `there is something to take out until three seconds after she is over`() {
        val left = clean(inTheCar(), pieces(NOVA.copyOf(2 * RATE)))
        for ((index, chunk) in left.withIndex()) {
            if ((index + 1) * CHUNK <= 5 * RATE) assertNotNull("$index", chunk) else assertNull("$index", chunk)
        }
    }

    @Test fun `a pause for the map, and a lag which changes, are found again within two seconds`() {
        // Short enough to go on from what there was, and so long that it begins anew. The car may take longer after it.
        for ((pause, lag) in listOf(2.5 to 0.18, 2.5 to 0.33, 4.0 to 0.18)) {
            val paused = { at: Double -> if (at < 5) hers(at) else if (at < 5 + pause) 0.0 else hers(at - pause) }
            val heard = sound { car(it, 0.0, paused, if (it < 5 + pause) 0.18 else lag) + road[(it * RATE + 0.5).toInt()] }
            val (before, after) = pieces(NOVA).partition { it.atNanos < START + 5 * RATE * SAMPLE }
            val later = after.map { Piece(it.pcm, it.rate, it.atNanos + (pause * RATE).toLong() * SAMPLE) }
            val left = left(heard, before + later)
            val from = ((7 + pause) * RATE).toInt()
            val gone = quieter(left, heard, from until from + 2 * RATE)
            assertTrue("$gone dB after $pause seconds, at $lag", gone > 9)
            remover.reset()
        }
        for (lag in listOf(0.12, 0.3, 1.2)) {
            val heard = sound { car(it, 0.0, ::hers, if (it < 6) 0.18 else lag) + road[(it * RATE + 0.5).toInt()] }
            val left = left(heard, pieces(NOVA))
            val gone = quieter(left, heard, 8 * RATE until 10 * RATE)
            assertTrue("$gone dB at $lag", gone > 7)
            // Until it is found, what is no longer there isn't put in instead.
            for (at in 6 * RATE until 8 * RATE step RATE / 4) {
                val louder = -quieter(left, heard, at until at + RATE / 4)
                assertTrue("$louder dB louder at $lag", louder < 1.1)
            }
            remover.reset()
        }
    }

    @Test fun `her voice is whole at any rate, though the times it comes with are only about right`() {
        val heard = inTheCar()
        for (rate in listOf(48_000, 22_050)) {
            val played = ShortArray(LENGTH * rate) { rounded(hers(it.toDouble() / rate)) }
            val pieces = pieces(played, rate).mapIndexed { index, piece ->
                // Up to 20 ms to either side, and the first two as before Android has said how late they are heard.
                val off = if (index < 2) -150 else (index * 7) % 41 - 20
                Piece(piece.pcm, rate, piece.atNanos + off * 1_000_000L)
            }
            val left = left(heard, pieces)
            val gone = quieter(left, heard, 3 * RATE until 14 * RATE)
            assertTrue("$gone dB at $rate", gone > 12)
            remover.reset()
        }
    }

    @Test fun `chunks which are read late are still taken for what was heard when they were due`() {
        val heard = inTheCar()
        // The phone was busy for the eighth second, and then reads all there is.
        val left = clean(heard, pieces(NOVA)) { START + (if (it in 88..99) 100 else it) * CHUNK * SAMPLE }
        val gone = quieter(whole(left, heard), heard, 7 * RATE until 10 * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `a car which plays her a tenth of a second after the phone does is soon enough for what Mouth tells`() {
        val heard = sound { car(it, 0.0, ::hers, lag = 0.1) + road[(it * RATE + 0.5).toInt()] }
        // Android is given it all, and plays it, and is looked at every 10 ms, about.
        val playing = Outgoing(RATE, 1, NOVA.size)
        playing.gave(0, ByteArray(NOVA.size * 2) { (NOVA[it / 2].toInt() shr (8 * (it % 2))).toByte() }, 0, NOVA.size)
        var looked = 0L
        val left = whole(List(heard.size / CHUNK) { index ->
            val read = START + (index + 1) * CHUNK * SAMPLE
            while (START + looked < read) {
                val head = looked / SAMPLE
                if (playing.due(head, all = false)) playing.tell(head, START + looked, 1f, remover::played)
                looked += 10_300_000
            }
            remover.clean(part(heard, index), START + index * CHUNK * SAMPLE)
        }, heard)
        val gone = quieter(left, heard, 3 * RATE until 14 * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `none of what Mouth tells is lost while the phone is too busy to listen`() {
        val heard = inTheCar()
        // Five seconds of it, as short as the pieces of any of Nova's sounds get.
        val (first, rest) = pieces(NOVA, every = 10).partition { it.atNanos < START + 5 * RATE * SAMPLE }
        for (piece in first) remover.played(piece.pcm, piece.rate, piece.atNanos)
        val gone = quieter(left(heard, rest), heard, 3 * RATE until 14 * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `she is taken out as well after a long while of nothing but the road`() {
        // So long that what is kept of either sound begins again at its start while she speaks.
        val quiet = 12
        val heard = ShortArray((quiet + LENGTH) * RATE) { rounded(car(it.toDouble() / RATE - quiet, 0.0, ::hers) + road[it % road.size]) }
        val left = left(heard, pieces(NOVA).map { Piece(it.pcm, it.rate, it.atNanos + quiet * RATE * SAMPLE) })
        val gone = quieter(left, heard, (quiet + 3) * RATE until (quiet + 14) * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `a reset while a filter is being worked out leaves nothing of it to what is heard after`() {
        val waiting = mutableListOf<() -> Unit>()
        var held = true
        val remover = VoiceRemover { if (held) waiting += it else it() }
        val heard = inTheCar()
        // Another car, whose filter would be wrong in this one.
        clean(sound { car(it, 0.0, ::hers, lag = 0.4) }.copyOf(3 * RATE), pieces(NOVA), remover)
        assertEquals(1, waiting.size)
        remover.reset()
        held = false
        val left = clean(heard, pieces(NOVA), remover) {
            if (it == 60) waiting.single()()
            START + it * CHUNK * SAMPLE
        }
        val gone = quieter(whole(left, heard), heard, 3 * RATE until 14 * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `while a filter is still being worked out the last one goes on, and only one is at a time`() {
        val waiting = mutableListOf<() -> Unit>()
        var fits = 0
        // The first is at the end of the first second, and so the ninth at five seconds.
        val remover = VoiceRemover { if (++fits > 9) waiting.add(it) else it() }
        val heard = inTheCar()
        val left = whole(clean(heard, pieces(NOVA), remover), heard)
        assertEquals(1, waiting.size)
        val gone = quieter(left, heard, 6 * RATE until 14 * RATE)
        assertTrue("$gone dB", gone > 12)
    }

    @Test fun `on a thread of its own the fitting is found too, however far that has got`() {
        val heard = inTheCar()
        val left = clean(heard, pieces(NOVA), VoiceRemover()) {
            // Eight times as fast as it is heard, which leaves out some of the fits.
            Thread.sleep(10)
            START + it * CHUNK * SAMPLE
        }
        val gone = quieter(whole(left, heard), heard, 10 * RATE until 14 * RATE)
        assertTrue("$gone dB", gone > 6)
    }

    @Test fun `half a second takes under 50 ms to work out on the build machine`() {
        val heard = inTheCar()
        val times = mutableListOf<Double>()
        var began = 0L
        clean(heard, pieces(NOVA)) {
            // Each seven chunks are a bit more than half a second, and have a fit in them.
            if (it % 7 == 0) {
                times += (System.nanoTime() - began) / 1e6
                began = System.nanoTime()
            }
            START + it * CHUNK * SAMPLE
        }
        // The best of those with six seconds to look back at, as the machine does other work at the same time.
        val best = times.drop(15).sorted()
        assertTrue("%.1f ms at best, %.1f in the middle and %.1f at worst".format(best.first(), best[best.size / 2], best.last()),
            best.first() < 50)
    }

    private fun inTheCar() = sound { car(it, 0.0, ::hers) + road[(it * RATE + 0.5).toInt()] }

    /** How many decibels quieter [left] is than [heard] over [span]. */
    private fun quieter(left: ShortArray, heard: ShortArray, span: IntProgression) =
        10 * log10(span.sumOf { square(heard[it].toDouble()) } / span.sumOf { square(left[it].toDouble()) })

    private fun ints(all: JSONArray) = IntArray(all.length()) { all.getInt(it) }

    private fun checksum(sound: ShortArray): Long = CRC32().run {
        for (sample in sound) {
            update(sample.toInt())
            update(sample.toInt() shr 8)
        }
        value
    }
}
