package nova.phone

import nova.phone.drive.Phase
import nova.phone.link.LinkState
import nova.phone.talk.Face
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val STRANGER = "Nova doesn't know this phone. Add it again in settings."

private const val APK = "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"

class LookTest {
    private fun look(
        face: Face, link: LinkState? = LinkState.CONNECTED, added: Added = Added.YES,
        stops: Boolean = false, refused: Boolean = false,
    ) = lookFor(face, link, added, stops, refused)

    @Test fun `each face has its words`() {
        val words = mapOf(Face.IDLE to "Tap to talk", Face.LISTENING to "Listening", Face.THINKING to "", Face.SPEAKING to "",
            Face.IN_CALL to "You're on a call")
        for ((face, its) in words) assertEquals(Look(face, its), look(face))
        assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), look(Face.NO_LINK, LinkState.NO_ANSWER))
    }

    @Test fun `someone who can't see it hears the words, or what goes on without any`() {
        assertEquals("Tap to talk", look(Face.IDLE).spoken)
        assertEquals("Thinking", look(Face.THINKING).spoken)
        assertEquals("Nova is speaking", look(Face.SPEAKING).spoken)
        for (face in Face.entries) assertEquals("Tap to stop", look(face, stops = true).spoken)
    }

    @Test fun `the brain is only out of reach once it has been tried`() {
        for (link in listOf(null, LinkState.CONNECTING)) assertEquals(Look(Face.IDLE, "Tap to talk"), look(Face.NO_LINK, link))
        assertEquals(Look(Face.IDLE, "Tap to talk"), look(Face.IDLE, link = null, added = Added.UNREAD))
    }

    @Test fun `it is out of reach too while the account can't be read, which isn't to be added again`() {
        for (face in listOf(Face.IDLE, Face.NO_LINK)) {
            assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), look(face, link = null, added = Added.UNREADABLE))
        }
        assertEquals(Look(Face.THINKING, ""), look(Face.THINKING, link = null, added = Added.UNREADABLE))
    }

    @Test fun `a phone which Nova doesn't know says so, unless something goes on`() {
        for (face in listOf(Face.IDLE, Face.NO_LINK)) {
            assertEquals(Look(Face.NO_LINK, STRANGER), look(face, link = null, added = Added.NO))
            for (link in listOf(LinkState.UNKNOWN_NAME, LinkState.WRONG_PASSWORD)) {
                assertEquals(Look(Face.NO_LINK, STRANGER), look(face, link))
            }
        }
        assertEquals(Look(Face.IN_CALL, "You're on a call"), look(Face.IN_CALL, LinkState.UNKNOWN_NAME))
        assertEquals(Look(Face.THINKING, ""), look(Face.THINKING, LinkState.WRONG_PASSWORD))
    }

    @Test fun `while a tap would stop a ring the words are always that`() {
        for (face in Face.entries) assertEquals("Tap to stop", look(face, stops = true).words)
        // Nova may be speaking all the same.
        assertEquals(Face.SPEAKING, look(Face.SPEAKING, stops = true).face)
        assertEquals("Tap to stop", look(Face.IDLE, link = null, added = Added.NO, stops = true, refused = true).words)
    }

    @Test fun `a refused microphone is said while nothing goes on`() {
        val refused = "Nova isn't allowed to use the microphone."
        assertEquals(Look(Face.IDLE, refused), look(Face.IDLE, refused = true))
        assertEquals(Look(Face.NO_LINK, refused), look(Face.NO_LINK, LinkState.NO_ANSWER, refused = true))
        assertEquals("", look(Face.SPEAKING, refused = true).words)
        // Until it has been added there is nobody to talk to anyway.
        assertEquals(STRANGER, look(Face.IDLE, added = Added.NO, refused = true).words)
    }

    /** What the brain says for an app in its state, if anything. */
    private fun state(vararg app: Pair<String, Any?>) =
        JSONObject().put("app", JSONObject().apply { for ((name, value) in app) put(name, value) })

    @Test fun `on a drive the car waits for the wake word only if it can hear and heed one`() {
        fun car(ready: Boolean = true, deaf: Boolean = false, muted: Boolean = false, inCall: Boolean = false) =
            waitingFor(Phase.CAR, ready, deaf, muted, inCall)
        assertEquals(Waiting.FOR_WORD, car())
        assertEquals(Waiting.TO_HEAR, car(deaf = true))
        assertEquals(Waiting.MUTED, car(muted = true))
        assertEquals(Waiting.MUTED, car(muted = true, deaf = true))
        assertEquals(Waiting.FOR_FILES, car(ready = false, muted = true))
        // A call has the microphone, so nothing is heard as it should be.
        assertEquals(Waiting.IN_CALL, car(ready = false, deaf = true, muted = true, inCall = true))
        for (phase in listOf(Phase.OFF, Phase.WALK)) assertNull(waitingFor(phase, ready = false, deaf = true, muted = true, inCall = true))
        assertEquals(Waiting.FOR_CAR, waitingFor(Phase.STOPPED, ready = false, deaf = true, muted = true, inCall = true))
        assertEquals(Look(Face.NO_LINK, "Muted"),
            lookFor(Face.IDLE, LinkState.CONNECTED, Added.YES, stops = false, refused = false, waiting = Waiting.MUTED))
        assertEquals("Can't reach Nova",
            lookFor(Face.NO_LINK, LinkState.NO_ANSWER, Added.YES, stops = false, refused = false, waiting = Waiting.MUTED).words)
    }

    @Test fun `a newer app is one whose number is above this one's`() {
        assertEquals(APK, newerApp(state("newest" to 2, "get" to APK), app = 1))
        assertNull(newerApp(state("newest" to 2, "get" to APK), app = 2))
        // As with one built from work the brain hasn't been given yet.
        assertNull(newerApp(state("newest" to 2, "get" to APK), app = 3))
    }

    @Test fun `a brain which says nothing of a newer app, or no sense, has none`() {
        assertNull(newerApp(JSONObject(), app = 1))
        assertNull(newerApp(JSONObject().put("app", 7), app = 1))
        assertNull(newerApp(state("page" to ""), app = 1))
        assertNull(newerApp(state("newest" to 2), app = 1))
        assertNull(newerApp(state("get" to APK), app = 1))
        for (newest in listOf("2", true, 2.5, JSONObject.NULL)) assertNull(newerApp(state("newest" to newest, "get" to APK), app = 1))
        assertNull(newerApp(state("newest" to 2, "get" to 7), app = 1))
    }

    @Test fun `only GitHub is ever opened`() {
        for (get in listOf("", "http://github.com/a/b.apk", "https://github.com.example/a/b.apk", "https://example.com/https://github.com/",
            "https://github.com@example.com/b.apk", "intent://github.com/#Intent;end", "file:///sdcard/b.apk", " $APK")) {
            assertNull(get, newerApp(state("newest" to 2, "get" to get), app = 1))
            // Looked at once more as it is opened.
            assertFalse(get, onGitHub(get))
        }
        assertTrue(onGitHub(APK))
    }

    @Test fun `a newer app is shown whatever goes on`() {
        for (face in Face.entries) {
            assertEquals(APK, lookFor(face, LinkState.CONNECTED, Added.YES, stops = false, refused = false, newer = APK).newer)
        }
    }
}
