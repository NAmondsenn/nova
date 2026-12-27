package nova.phone.wake

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** How a chunk is read from a microphone which gives what it has, here a certain number of samples at each look. */
class PhoneSourceTest {
    private val chunk = ShortArray(1280)
    private var looks = 0
    private var waited = 0L

    private fun fill(gives: (Int) -> Int) = fill(chunk, { from, size ->
        val given = minOf(gives(looks++), size)
        for (at in from until from + maxOf(given, 0)) chunk[at] = (at + 1).toShort()
        given
    }, { waited += it })

    @Test fun `a chunk is filled as the sound comes`() {
        // Nothing yet, then a part, nothing again, and more than is wanted.
        assertTrue(fill { listOf(0, 320, 0, 5000)[it] })
        assertArrayEquals(ShortArray(1280) { (it + 1).toShort() }, chunk)
        // The 80 ms it takes to hear it, and then the 60 which are missing, but never much more than there is to wait for.
        assertTrue("$waited", waited in 100..300)
    }

    @Test fun `what is there already is taken with no wait`() {
        assertTrue(fill { 1280 })
        assertEquals(0L, waited)
    }

    @Test fun `a microphone which gives nothing for a second has failed`() {
        assertFalse(fill { if (it == 0) 100 else 0 })
        assertTrue("$waited", waited in 1000..1200)
    }

    @Test fun `one which says that it has failed is believed at once`() {
        assertFalse(fill { if (it == 0) 100 else -6 })
        assertTrue("$waited", waited < 100)
    }

    @Test fun `one which is slow hasn't failed`() {
        // A sample at a time takes it far longer than a second.
        assertTrue(fill { 1 })
        assertTrue("$waited", waited > 2000)
    }
}
