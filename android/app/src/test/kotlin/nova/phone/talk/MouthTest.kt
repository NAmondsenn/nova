package nova.phone.talk

import android.media.AudioAttributes
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.util.Properties

/** In nanoseconds. */
private const val MILLISECOND = 1_000_000L

class MouthTest {
    @Test fun `every sound of Nova's is in the app and can be read`() {
        // Where the build put what goes into the app, which Gradle writes down for tests.
        val config = Properties().apply { load(MouthTest::class.java.getResourceAsStream("/com/android/tools/test_config.properties")) }
        val inTheApp = File(config.getProperty("android_merged_assets"))
        val names = File("../../sounds").list()!!.filter { it.endsWith(".wav") }
        assertTrue("listening.wav" in names && "cant_reach_server.wav" in names)
        for (name in names) {
            val wav = readWav(File(inTheApp, name).readBytes())!!
            assertTrue(name, wav.rate in listOf(22_050, 48_000) && wav.pcm.size > wav.rate / 5)
        }
    }

    @Test fun `a ring has the phone's alarm volume, and all else its media volume`() {
        // With the media turned down for the night, a ring of the brain's would otherwise be silent.
        assertEquals(AudioAttributes.USAGE_ALARM, usageOf(rings = true, inCar = false))
        assertEquals(AudioAttributes.USAGE_MEDIA, usageOf(rings = false, inCar = false))
    }

    @Test fun `in the car a ring is played as the voice, or the phone's own speaker would echo it`() {
        for (rings in listOf(true, false)) assertEquals(AudioAttributes.USAGE_MEDIA, usageOf(rings, inCar = true))
    }

    @Test fun `while the headphones' microphone is taken the voice goes there as in a call, and a ring stays one`() {
        assertEquals(AudioAttributes.USAGE_VOICE_COMMUNICATION, usageOf(rings = false, inCar = false, onHeadset = true))
        assertEquals(AudioAttributes.USAGE_ALARM, usageOf(rings = true, inCar = false, onHeadset = true))
    }

    @Test fun `part of a sound is taken as if it went round and round`() {
        // Five samples at five a second.
        val wav = Wav(5, byteArrayOf(0, 0, 1, 1, 2, 2, 3, 3, 4, 4))
        assertArrayEquals(wav.pcm, part(wav, 0.0, null))
        assertArrayEquals(byteArrayOf(3, 3, 4, 4), part(wav, 0.6, null))
        assertArrayEquals(byteArrayOf(4, 4, 0, 0, 1, 1), part(wav, 5.8, 0.6))
        assertEquals(0, part(wav, 0.0, 0.0).size)
        // No sound of Nova's is played for longer than a minute at a time.
        assertEquals(600, part(wav, 1e300, 1e300).size)
    }

    /** What a sound at 1000 samples a second is told of as, each at a time in milliseconds. */
    private class Told {
        val pieces = mutableListOf<Pair<List<Int>, Long>>()

        fun by(sound: Outgoing, head: Long, atMillis: Long, volume: Float = 1f) =
            sound.tell(head, atMillis * MILLISECOND, volume) { pcm, rate, atNanos ->
                assertEquals(1000, rate)
                pieces += pcm.map { it.toInt() } to atNanos / MILLISECOND
            }
    }

    /** 16-bit sound, as Android is given it. */
    private fun pcm(vararg samples: Int) = ByteArray(samples.size * 2) { (samples[it / 2] shr (8 * (it % 2))).toByte() }

    @Test fun `what is played is told of once it has come out, whole and at the time it did`() {
        val sound = Outgoing(1000, 1, 10)
        val told = Told()
        sound.gave(0, pcm(1, -2, 300, -400, 5), 0, 5)
        assertEquals(0L, sound.untold(0))
        assertEquals(3L, sound.untold(3))
        // Until Android says how late it is heard, that is as its playing gets there.
        told.by(sound, 3, 5000)
        assertEquals(listOf(1, -2, 300) to 4997L, told.pieces.last())
        // Then sample 1 was heard at 5050, which its playing had got to at 5000.
        sound.stamped(1, 5050 * MILLISECOND, 4, 5003 * MILLISECOND)
        sound.gave(5, pcm(0, 0, 6, 7, 8, 9), 4, 4)
        told.by(sound, 9, 5008)
        assertEquals(listOf(-400, 5, 6, 7, 8, 9) to 5052L, told.pieces.last())
        assertEquals(0L, sound.untold(9))
        // Android's playing goes no further than what it was given.
        assertEquals(0L, sound.untold(12))
    }

    @Test fun `what is told is as loud as it comes out, and both channels in one`() {
        val sound = Outgoing(1000, 2, 10)
        val told = Told()
        sound.gave(0, pcm(1000, 3000, -32768, -32768), 0, 2)
        told.by(sound, 2, 1000, volume = 0.5f)
        assertEquals(listOf(1000, -16384), told.pieces.single().first)
    }

    @Test fun `a time of Android's which can't be is left alone`() {
        val sound = Outgoing(1000, 1, 10)
        val told = Told()
        sound.gave(0, pcm(1, 2, 3, 4), 0, 4)
        sound.stamped(1, 1019 * MILLISECOND, 2, 1000 * MILLISECOND)
        // As one from before a pause, and one which is no time at all.
        sound.stamped(1, 900 * MILLISECOND, 2, 1000 * MILLISECOND)
        sound.stamped(1, 9000 * MILLISECOND, 2, 1000 * MILLISECOND)
        told.by(sound, 2, 1000)
        assertEquals(1018L, told.pieces.single().second)
    }

    /** One look at a sound at 1000 samples a second, of which there is one every 10 ms. */
    private fun Told.look(sound: Outgoing, head: Long, atMillis: Long) {
        if (sound.due(head, all = false)) by(sound, head, atMillis)
    }

    @Test fun `it is told every 30 ms at the latest, which is sooner than a car plays it`() {
        val sound = Outgoing(1000, 1, 1000)
        val told = Told()
        sound.gave(0, pcm(*IntArray(200) { it }), 0, 200)
        for (at in 10L..200L step 10) {
            told.look(sound, at, at)
            assertTrue("${sound.untold(at)} at $at", sound.untold(at) < 30)
        }
        assertEquals((0 until 180).toList(), told.pieces.flatMap { it.first })
        for ((pcm, at) in told.pieces) assertEquals(pcm.first().toLong(), at)
    }

    @Test fun `what is left as a reply runs dry is told before the gap and not after it`() {
        val sound = Outgoing(1000, 1, 1000)
        val told = Told()
        sound.gave(0, pcm(*IntArray(70) { it }), 0, 70)
        for (at in 10L..500L step 10) told.look(sound, minOf(at, 70), at)
        assertEquals((0 until 70).toList(), told.pieces.flatMap { it.first })
        // Up to the one look later than it was heard.
        assertTrue("${told.pieces.last()}", told.pieces.last().let { (pcm, at) -> at - pcm.first() in 0..10 })
        told.pieces.clear()
        // The rest of it comes.
        sound.gave(70, pcm(*IntArray(100) { 70 + it }), 0, 100)
        for (at in 510L..600L step 10) told.look(sound, at - 430, at)
        assertEquals(500L, told.pieces.first().second)
        assertEquals(70, told.pieces.first().first.first())
    }

    @Test fun `a new sound begins as late as the last one was heard`() {
        val told = Told()
        val first = Outgoing(1000, 1, 10)
        first.gave(0, pcm(1, 2, 3, 4), 0, 4)
        first.stamped(1, 1119 * MILLISECOND, 2, 1000 * MILLISECOND)
        assertEquals(120 * MILLISECOND, first.late)
        val next = Outgoing(1000, 1, 10, first.late)
        next.gave(0, pcm(5, 6), 0, 2)
        told.by(next, 2, 2000)
        assertEquals(listOf(5, 6) to 2118L, told.pieces.single())
    }

    @Test fun `one who begins to listen in the middle of a sound is told of what is given from then on`() {
        val sound = Outgoing(1000, 1, 4)
        val told = Told()
        sound.gave(100, pcm(1, 2, 3), 0, 3)
        assertTrue(sound.untold(90) < 0)
        // With no room for more, it is the oldest which is let go of.
        sound.gave(103, pcm(4, 5, 6), 0, 3)
        told.by(sound, 106, 1000)
        assertEquals(listOf(3, 4, 5, 6) to 996L, told.pieces.single())
    }
}
