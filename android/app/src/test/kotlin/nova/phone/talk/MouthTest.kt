package nova.phone.talk

import android.media.AudioAttributes
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.util.Properties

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

    @Test fun `what goes off by itself has the phone's alarm volume, and all else its media volume`() {
        // With the media turned down for the night, a ring of the brain's would otherwise be silent.
        assertEquals(AudioAttributes.USAGE_ALARM, usageOf("announcement"))
        for (kind in listOf("reply", "music", "something_new")) assertEquals(kind, AudioAttributes.USAGE_ASSISTANT, usageOf(kind))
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
}
