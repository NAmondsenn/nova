package nova.phone.screen

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test
import java.security.Signature

class UnlockTest {
    private class Due(val at: Long, val what: () -> Unit)

    private var now = 0L
    private val due = mutableListOf<Due>()

    // The screens it was asked over, what the last was given, and those which are still there.
    private val shown = mutableListOf<String>()
    private lateinit var done: (Signature?) -> Unit
    private val there = mutableListOf<String>()
    private val questions = OverScreen<String>({ wait, what -> due += Due(now + wait, what) }, { screen, _, done ->
        shown += screen
        there += screen
        this.done = done
        val takeAway = { there.remove(screen); Unit }
        takeAway
    })

    private val signer = Signature.getInstance("SHA256withECDSA")
    private val answers = mutableListOf<Signature?>()

    private fun pass(milliseconds: Long = 0) {
        val until = now + milliseconds
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            now = maxOf(now, next.at)
            next.what()
        }
        now = until
    }

    private fun ask() {
        questions.show(signer) { answers += it }
        pass()
    }

    @Test fun `it asks over the screen which is in front, and passes on what came of it`() {
        questions.front("first")
        questions.front(null)
        questions.front("driving")
        ask()
        assertEquals(listOf("driving"), shown)
        done(signer)
        assertSame(signer, answers.single())
        pass(60_000)
        assertEquals(1, answers.size)
    }

    @Test fun `with none in front it asks nothing, not even once there is one again`() {
        ask()
        pass(60_000)
        assertEquals(listOf<Signature?>(null), answers)
        questions.front("first")
        assertEquals(0, shown.size)
    }

    @Test fun `as one gives way to the other it waits for that, and asks once`() {
        questions.front("first")
        questions.front(null)
        ask()
        pass(300)
        questions.front("driving")
        questions.front(null)
        questions.front("driving")
        pass(60_000)
        assertEquals(listOf("driving"), shown)
        assertEquals(0, answers.size)
    }

    @Test fun `there is never a second beside the first, and none once it is taken away`() {
        questions.front("driving")
        ask()
        ask()
        assertEquals(2, shown.size)
        assertEquals(1, there.size)
        questions.close()
        pass()
        assertEquals(0, there.size)
        questions.front(null)
        ask()
        questions.close()
        pass()
        questions.front("first")
        assertEquals(2, shown.size)
    }
}
