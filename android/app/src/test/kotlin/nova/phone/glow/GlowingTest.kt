package nova.phone.glow

import nova.phone.talk.Face
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Each test plays Talk, the user and Android, on a clock which only goes as it is told to. */
class GlowingTest {
    private class PretendAround : Around {
        override var own = false
        override var rings = false
        override var lit = true
        override var allowed = true
        var changed: (() -> Unit)? = null

        override fun watch(changed: (() -> Unit)?) {
            this.changed = changed
        }
    }

    /** What the user sees of the glow, and how often it was put up. */
    private class PretendPane : Pane {
        var face: Face? = null
        var going = false
        var refused = false
        var comes = 0

        override fun show(face: Face): Boolean {
            if (refused) return false
            if (this.face == null) comes++
            this.face = face
            going = false
            return true
        }

        override fun fade() {
            assertTrue("There is nothing to go", face != null)
            going = true
        }

        override fun remove() {
            face = null
            going = false
        }
    }

    private class Due(val at: Long, val what: () -> Unit)

    private val around = PretendAround()
    private val pane = PretendPane()
    private var now = 1000L
    private val due = mutableListOf<Due>()

    // Whether Talk still answers, and what it does if so.
    private var answers = true
    private var does: Face? = null
    private var asked = 0
    private val glowing: Glowing = Glowing(around, pane, { now }, { wait, what -> due += Due(now + wait, what) }) {
        asked++
        // As the switchboard has it: what she thinks about isn't said again.
        if (answers && (does == Face.LISTENING || does == Face.SPEAKING)) due += Due(now) { glowing().say(does) }
    }

    private fun glowing(): Glowing = glowing

    private fun pass(milliseconds: Long = 0) {
        val until = now + milliseconds
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            now = next.at
            next.what()
        }
        now = until
    }

    private fun say(face: Face?) {
        does = face
        glowing.say(face)
        pass()
    }

    /** That there is no window, nothing waits, and nothing is looked out for. */
    private fun assertNothing() {
        pass(60_000)
        assertNull(pane.face)
        assertNull(around.changed)
        assertEquals(0, due.size)
    }

    @Test fun `it is there from when she listens to the end of her answer, and then goes softly`() {
        for (face in listOf(Face.LISTENING, Face.THINKING, Face.SPEAKING)) {
            say(face)
            assertEquals(face, pane.face)
            assertFalse(pane.going)
            pass(5_000)
        }
        say(null)
        assertTrue(pane.going)
        pass(399)
        assertEquals(Face.SPEAKING, pane.face)
        pass(1)
        assertNull(pane.face)
        assertEquals(1, pane.comes)
        assertNothing()
    }

    @Test fun `with no talk there is nothing, whatever changes round it`() {
        around.own = true
        glowing.changed()
        around.own = false
        glowing.changed()
        say(null)
        assertEquals(0, asked)
        assertEquals(0, pane.comes)
        assertNothing()
    }

    @Test fun `it isn't there with Nova's own screen, a ring's or the lock screen, nor if he doesn't let it`() {
        val cases = listOf<Pair<String, (Boolean) -> Unit>>(
            "her own screen" to { around.own = it }, "a ring's screen" to { around.rings = it },
            "the lock screen" to { around.lit = !it }, "not allowed on top" to { around.allowed = !it })
        for ((name, set) in cases) {
            set(true)
            say(Face.LISTENING)
            assertNull(name, pane.face)
            // It comes in the middle of a talk, as when he leaves her screen.
            set(false)
            glowing.changed()
            pass()
            assertEquals(name, Face.LISTENING, pane.face)
            // And is gone at once, with nothing which goes slowly over what is there now.
            set(true)
            glowing.changed()
            assertNull(name, pane.face)
            say(Face.SPEAKING)
            assertNull(name, pane.face)
            set(false)
            say(null)
            assertNull(name, pane.face)
            assertNothing()
        }
    }

    @Test fun `while it goes it is taken away at once as her own screen comes`() {
        say(Face.SPEAKING)
        say(null)
        pass(100)
        around.own = true
        glowing.changed()
        assertNull(pane.face)
        assertNothing()
    }

    @Test fun `what is said while it goes has it stay`() {
        say(Face.SPEAKING)
        say(null)
        pass(200)
        say(Face.LISTENING)
        assertFalse(pane.going)
        pass(1_000)
        assertEquals(Face.LISTENING, pane.face)
        assertEquals(1, pane.comes)
        say(null)
        assertNothing()
    }

    @Test fun `while it is watched for the screen going dark, that takes it away and light brings it back`() {
        say(Face.SPEAKING)
        around.lit = false
        around.changed!!()
        assertNull(pane.face)
        // Long enough that what was said last no longer counts, but she still speaks.
        pass(120_000)
        around.lit = true
        around.changed!!()
        pass()
        assertEquals(Face.SPEAKING, pane.face)
        say(null)
        assertNothing()
    }

    @Test fun `it lasts through an article of many minutes`() {
        say(Face.SPEAKING)
        pass(10 * 60_000)
        assertEquals(Face.SPEAKING, pane.face)
        assertEquals(1, pane.comes)
        say(null)
        assertNothing()
    }

    @Test fun `with no word from Talk it is gone after thirty seconds, and after two minutes if she thinks`() {
        for ((face, limit) in listOf(Face.LISTENING to 30_000L, Face.THINKING to 120_000L, Face.SPEAKING to 30_000L)) {
            say(face)
            answers = false
            pass(limit - 1)
            assertEquals(face, pane.face)
            pass(1)
            assertNull(pane.face)
            pass(60_000)
            assertNull(pane.face)
            assertEquals("Nothing waits for it", 0, due.size)
            answers = true
            say(null)
            assertNothing()
        }
    }

    @Test fun `what she thinks about for too long doesn't keep it, and her answer brings it back`() {
        say(Face.THINKING)
        // He may wonder by then whether she is still there.
        pass(119_999)
        assertEquals(Face.THINKING, pane.face)
        pass(1)
        assertNull(pane.face)
        say(Face.SPEAKING)
        assertEquals(Face.SPEAKING, pane.face)
        say(null)
        assertNothing()
    }

    @Test fun `the permission taken away while it shows takes it away, with no word of it from Android`() {
        say(Face.SPEAKING)
        around.allowed = false
        pass(10_000)
        assertNull(pane.face)
        pass(60_000)
        assertNull(pane.face)
        say(null)
        assertNothing()
    }

    @Test fun `what Android won't have isn't there, and the next talk tries again`() {
        pane.refused = true
        say(Face.LISTENING)
        say(Face.SPEAKING)
        assertNull(pane.face)
        say(null)
        assertNothing()
        pane.refused = false
        say(Face.LISTENING)
        assertEquals(Face.LISTENING, pane.face)
        say(null)
        assertNothing()
    }
}
