package nova.phone

import nova.phone.link.LinkState
import nova.phone.talk.Face
import org.junit.Assert.assertEquals
import org.junit.Test

private const val STRANGER = "Nova doesn't know this phone. Add it again in settings."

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
}
