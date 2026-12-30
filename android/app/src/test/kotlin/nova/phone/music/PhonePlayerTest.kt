package nova.phone.music

import android.app.Application
import android.content.ComponentName
import android.content.Intent
import android.media.session.MediaController
import android.media.session.PlaybackState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** What Symfonium is told, and what a session's word comes to. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class PhonePlayerTest {
    private val app = RuntimeEnvironment.getApplication()
    private val players = PhonePlayers(app)

    private fun sent(): List<Intent> = shadowOf(app).broadcastIntents

    private fun state(which: Int, position: Long, speed: Float = 1f, at: Long = 10_000) =
        PlaybackState.Builder().setState(which, position, speed, at).build()

    @Test fun `Symfonium is told by its own names, and by nobody else's ear`() {
        players.fetch()
        players.start("From Nova")
        val receiver = ComponentName(SYMFONIUM, "app.symfonium.remote.api.ApiReceiver")
        assertTrue(sent().all { it.component == receiver })
        assertEquals(List(5) { "app.symfonium.api.MEDIA_SYNC" } + "app.symfonium.api.MEDIA_START", sent().map { it.action })
        // A number, as it reads no other.
        assertEquals(listOf(1, 2, 3, 4, 5), sent().dropLast(1).map { it.getIntExtra("PROVIDER_ID", -1) })
        val start = sent().last()
        assertEquals("playlist" to "From Nova", start.getStringExtra("MEDIA_TYPE") to start.getStringExtra("NAME"))
        // The song it is to begin with is the first.
        assertTrue(start.hasExtra("SHUFFLE"))
        assertFalse(start.getBooleanExtra("SHUFFLE", true))
    }

    @Test fun `without access nothing is seen, and nothing goes wrong`() {
        players.watch(true)
        assertFalse(players.access)
        assertEquals(emptyList<Shown>(), players.all())
        players.press(SYMFONIUM, Press.PLAY)
        players.seek(SYMFONIUM, 1000)
        players.watch(false)
        assertFalse(players.symfonium)
    }

    @Test fun `a player which can't be held on to is ready at once, and let go of all the same`() {
        shadowOf(app).declareActionUnbindable("android.media.browse.MediaBrowserService")
        var ready = 0
        val letGo = players.wake { ready++ }
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(1, ready)
        letGo()
    }

    @Test fun `of an app with several sessions it is the one which plays, or else its first`() {
        val all = listOf("a" to false, "b" to false, "a" to true, "b" to false)
        assertEquals(listOf("a" to true, "b" to false), oneEach(all, { it.first }, { it.second }))
        assertEquals(emptyList<Pair<String, Boolean>>(), oneEach(emptyList<Pair<String, Boolean>>(), { it.first }, { it.second }))
    }

    @Test fun `what is played on another device isn't the phone's music`() {
        assertFalse(playsHere(MediaController.PlaybackInfo.PLAYBACK_TYPE_REMOTE))
        assertTrue(playsHere(MediaController.PlaybackInfo.PLAYBACK_TYPE_LOCAL))
        assertTrue(playsHere(null))
    }

    @Test fun `a session's place goes on from when it was said, for as long as it plays`() {
        assertEquals(35_000, placeOf(state(PlaybackState.STATE_PLAYING, 30_000), 15_000))
        assertEquals(37_500, placeOf(state(PlaybackState.STATE_PLAYING, 30_000, speed = 1.5f), 15_000))
        assertEquals(30_000, placeOf(state(PlaybackState.STATE_PAUSED, 30_000), 15_000))
        assertEquals(30_000, placeOf(state(PlaybackState.STATE_BUFFERING, 30_000), 15_000))
        assertEquals(0, placeOf(state(PlaybackState.STATE_PLAYING, PlaybackState.PLAYBACK_POSITION_UNKNOWN), 15_000))
        assertEquals(0, placeOf(null, 15_000))
    }

    @Test fun `music has been paused since its session last said where it is`() {
        assertEquals(5000L, pausedFor(state(PlaybackState.STATE_PAUSED, 30_000), 15_000))
        assertEquals(5000L, pausedFor(state(PlaybackState.STATE_STOPPED, 0), 15_000))
        assertEquals(0L, pausedFor(state(PlaybackState.STATE_PAUSED, 30_000, at = 15_001), 15_000))
        assertNull(pausedFor(state(PlaybackState.STATE_PLAYING, 30_000), 15_000))
        assertNull(pausedFor(state(PlaybackState.STATE_BUFFERING, 30_000), 15_000))
        assertNull(pausedFor(state(PlaybackState.STATE_PAUSED, 30_000, at = 0), 15_000))
        assertNull(pausedFor(null, 15_000))
    }

    @Test fun `what is about to play doesn't play yet`() {
        assertEquals(State.PLAYING, stateOf(state(PlaybackState.STATE_PLAYING, 0)))
        for (which in listOf(PlaybackState.STATE_BUFFERING, PlaybackState.STATE_CONNECTING, PlaybackState.STATE_SKIPPING_TO_NEXT)) {
            assertEquals(State.WAITING, stateOf(state(which, 0)))
        }
        for (which in listOf(PlaybackState.STATE_PAUSED, PlaybackState.STATE_STOPPED, PlaybackState.STATE_NONE, PlaybackState.STATE_ERROR)) {
            assertEquals(State.PAUSED, stateOf(state(which, 0)))
        }
        assertEquals(State.PAUSED, stateOf(null))
    }
}
