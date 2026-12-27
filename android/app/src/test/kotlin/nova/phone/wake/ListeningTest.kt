package nova.phone.wake

import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.rules.Timeout
import java.io.File
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.sin
import kotlin.time.Duration.Companion.milliseconds

/** How long to wait for what should happen, in seconds: far longer than it takes, as GitHub's machines are slow and shared. */
private const val LIMIT = 10L

private const val CHUNK = WakeWord.CHUNK

/** A bar no score reaches. With one of 0 whatever is judged is a wake, so a test says when there is one. */
private const val NEVER = 2f

private val PAUSE = 20.milliseconds

/**
 * Each test plays the microphone, a chunk at a time, on Listening's own two threads. The models are
 * openWakeWord's own, and the bar decides what is a wake, as no recording of anyone is kept here.
 */
class ListeningTest {
    @get:Rule val folder = TemporaryFolder()

    // One which hangs fails its test and not the whole build.
    @get:Rule val longest: Timeout = Timeout.seconds(120)

    /** What the microphone hears at this place, which is another at each for two seconds, and never silence. */
    private fun sample(at: Int) = (at % 30_000 + 1).toShort()

    /** That from one place to another, as it is sent. */
    private fun heard(from: Int, to: Int, sound: (Int) -> Short = ::sample) = ByteArray((to - from) * 2) { byte ->
        (sound(from + byte / 2).toInt() shr (8 * (byte % 2))).toByte()
    }

    /** What is left of the sound at this place without Nova's voice, which is never what the microphone hears. */
    private fun cleaned(at: Int) = (-sample(at)).toShort()

    private class PretendMicrophone : Source {
        // What each read is to give, and null for one which fails.
        class Next(val sound: ShortArray?)

        val next = LinkedBlockingQueue<Next>()

        // One for each read which has begun. The one before it has then been seen to.
        val reads = Semaphore(0)
        val opened = AtomicInteger()
        @Volatile var open = false

        // How many times opening it is still to fail, and whether it always does.
        val refusals = AtomicInteger()
        @Volatile var gone = false
        @Volatile override var silenced = false

        override fun open(): Boolean {
            assertFalse("The microphone was opened twice", open)
            if (gone) return false
            opened.incrementAndGet()
            if (refusals.getAndUpdate { maxOf(0, it - 1) } > 0) return false
            open = true
            return true
        }

        override fun read(into: ShortArray): Boolean {
            reads.release()
            val sound = next.take().sound ?: return false
            sound.copyInto(into)
            return true
        }

        override fun close() {
            assertTrue("The microphone was closed twice", open)
            open = false
        }
    }

    /** What takes Nova's voice out: it gives what [without] says for the chunk which begins there. */
    private class PretendCleaner : Cleaner {
        val at = AtomicInteger()
        val resets = AtomicInteger()
        @Volatile var without: (Int) -> ShortArray? = { null }

        override fun clean(chunk: ShortArray, atNanos: Long): ShortArray? {
            // Heard by now, and the first of it no longer ago than the chunk is long and a slow machine takes.
            assertTrue("$atNanos", System.nanoTime() - atNanos in 80_000_000L..5_000_000_000L)
            return without(at.getAndAdd(chunk.size))
        }

        override fun reset() {
            at.set(0)
            resets.incrementAndGet()
        }
    }

    private val microphone = PretendMicrophone()
    private val cleaner = PretendCleaner()
    private var at = 0
    @Volatile private var usable = true
    private val loads = Semaphore(0)

    // How many scores there have been but for those which don't count, and which of them is a wake.
    private val scores = AtomicInteger()
    private val judged = Semaphore(0)
    @Volatile private var wakeAt = 0
    @Volatile private var onScore: () -> Unit = {}

    private val wakes = LinkedBlockingQueue<Woken>()
    private val hearing = LinkedBlockingQueue<Boolean>()
    private val pieces = LinkedBlockingQueue<ByteArray>()

    private fun word(): WakeWord? {
        loads.release()
        return if (usable) WakeWord(model("melspectrogram"), model("embedding_model"), model("hey_jarvis_v0.1")) else null
    }

    private fun made(load: () -> WakeWord?) = Listening(microphone, load, {
        val bar = if (scores.incrementAndGet() == wakeAt) 0f else NEVER
        judged.release()
        onScore()
        bar
    }, wakes::add, hearing::add, PAUSE, cleaner)

    private lateinit var listening: Listening

    @Before fun make() {
        listening = made(::word)
    }

    @After fun end() = stop()

    private fun start() {
        microphone.gone = false
        listening.start()
        awaitRead()
    }

    private fun stop() {
        // A real microphone gives something within a moment, which lets the reading end. This one fails instead.
        microphone.gone = true
        microphone.next.put(PretendMicrophone.Next(null))
        listening.stop()
        microphone.next.clear()
    }

    private fun awaitRead() = assertTrue("Nothing more was read", microphone.reads.tryAcquire(LIMIT, TimeUnit.SECONDS))

    /** Has the microphone hear so many chunks. All of each has been taken by the time this returns, if not judged. */
    private fun hear(chunks: Int, sound: (Int) -> Short = ::sample) = repeat(chunks) {
        val from = at
        at += CHUNK
        microphone.next.put(PretendMicrophone.Next(ShortArray(CHUNK) { sound(from + it) }))
        awaitRead()
    }

    private fun awaitJudged(chunks: Int) =
        assertTrue("Not all was judged", judged.tryAcquire(chunks, LIMIT, TimeUnit.SECONDS))

    private fun <T> LinkedBlockingQueue<T>.next(): T? = poll(LIMIT, TimeUnit.SECONDS)

    /** Starts it, and waits until it hears. */
    private fun begin() {
        start()
        hear(1)
        assertEquals(true, hearing.next())
    }

    /** All the recording was given so far. */
    private fun recorded() = pieces.fold(ByteArray(0)) { all, piece ->
        assertEquals(3200, piece.size)
        all + piece
    }

    @Test fun `what is given to Talk begins 300 ms before the wake`() {
        wakeAt = 20
        begin()
        hear(19)
        val woken = wakes.next()!!
        assertArrayEquals(heard(20 * CHUNK - 4800, 20 * CHUNK), woken.preRoll)
        assertTrue("${woken.score}", woken.score in 0f..1f)
    }

    @Test fun `while a recording is open its pieces are what the same microphone hears, with nothing lost between`() {
        wakeAt = 20
        begin()
        hear(19)
        assertNotNull(wakes.next())
        // What is said while Talk is still getting to it.
        hear(3)
        assertTrue(listening.open(pieces::add))
        hear(5)
        // Eight chunks since the wake are six whole pieces, and the start of another.
        assertArrayEquals(heard(20 * CHUNK, 20 * CHUNK + 6 * 1600), recorded())
        hear(2)
        assertArrayEquals(heard(20 * CHUNK, 28 * CHUNK + 2 * CHUNK), recorded())
        assertEquals(1, microphone.opened.get())

        listening.close()
        hear(5)
        assertEquals(8, pieces.size)
    }

    @Test fun `a recording has all since its wake, with the judging two seconds late and Talk nearly four`() {
        val hold = Semaphore(0)
        onScore = { hold.acquire() }
        wakeAt = 2
        begin()
        awaitJudged(1)
        hear(24)
        onScore = {}
        hold.release()
        assertArrayEquals(heard(0, 2 * CHUNK), wakes.next()!!.preRoll)
        hear(49)
        assertTrue(listening.open(pieces::add))
        hear(7)
        // 79 chunks, and the start of another piece.
        assertArrayEquals(heard(2 * CHUNK, 2 * CHUNK + 63 * 1600), recorded())
    }

    @Test fun `a recording which no wake has just begun has only what is heard from then on`() {
        wakeAt = 5
        begin()
        hear(4)
        // One which Talk did nothing about.
        assertNotNull(wakes.next())
        hear(51)
        assertTrue(listening.open(pieces::add))
        hear(5)
        assertArrayEquals(heard(56 * CHUNK, 61 * CHUNK), recorded())
    }

    @Test fun `a tap soon after a wake which Talk did nothing about begins from the tap`() {
        wakeAt = 5
        begin()
        hear(4)
        assertNotNull(wakes.next())
        hear(10)
        assertTrue(listening.openNow(pieces::add))
        hear(5)
        assertArrayEquals(heard(15 * CHUNK, 20 * CHUNK), recorded())
        // That wake is over for whatever comes next as well.
        listening.close()
        pieces.clear()
        assertTrue(listening.open(pieces::add))
        hear(5)
        assertArrayEquals(heard(20 * CHUNK, 25 * CHUNK), recorded())
    }

    @Test fun `what is given is whole wherever the sound is kept`() {
        // It is kept in the same seven seconds again and again, which end within this wake's 300 ms, and
        // for the second time within the recording.
        wakeAt = 88
        begin()
        awaitJudged(1)
        for (chunks in listOf(20, 20, 20, 20, 7)) {
            hear(chunks)
            awaitJudged(chunks)
        }
        assertArrayEquals(heard(88 * CHUNK - 4800, 88 * CHUNK), wakes.next()!!.preRoll)
        assertTrue(listening.open(pieces::add))
        hear(95)
        assertArrayEquals(heard(88 * CHUNK, 183 * CHUNK), recorded())
    }

    @Test fun `a wake during a recording leaves it as it is, and has the next begin no earlier`() {
        wakeAt = 10
        begin()
        awaitJudged(1)
        assertTrue(listening.open(pieces::add))
        hear(9)
        assertNotNull(wakes.next())
        hear(1)
        assertArrayEquals(heard(CHUNK, 11 * CHUNK), recorded())
        listening.close()
        pieces.clear()
        assertTrue(listening.open(pieces::add))
        hear(5)
        assertArrayEquals(heard(11 * CHUNK, 16 * CHUNK), recorded())
    }

    @Test fun `judging which falls behind never holds up the microphone, and goes on from what is heard now`() {
        val hold = Semaphore(0)
        onScore = { hold.acquire() }
        wakeAt = 2
        begin()
        awaitJudged(1)
        assertTrue(listening.open(pieces::add))
        hear(60)
        assertArrayEquals(heard(CHUNK, 61 * CHUNK), recorded())
        hold.release(2)
        assertArrayEquals(heard(61 * CHUNK - 4800, 61 * CHUNK), wakes.next()!!.preRoll)
        onScore = {}
    }

    @Test fun `a microphone which fails is opened again each second, and hearing is false meanwhile`() {
        begin()
        microphone.refusals.set(3)
        val failed = System.nanoTime()
        microphone.next.put(PretendMicrophone.Next(null))
        assertEquals(false, hearing.next())
        awaitRead()
        assertEquals(1 + 3 + 1, microphone.opened.get())
        // Each after a pause, which is a second on a phone.
        assertTrue(System.nanoTime() - failed >= 4 * PAUSE.inWholeNanoseconds)
        // Only what it hears says that it does.
        assertNull(hearing.poll())
        hear(1)
        assertEquals(true, hearing.next())
    }

    @Test fun `three seconds of zeros is not hearing`() {
        begin()
        hear(37) { 0 }
        assertNull(hearing.poll())
        hear(1) { 0 }
        assertEquals(false, hearing.poll())
        hear(1) { 0 }
        assertNull(hearing.poll())
        hear(1)
        assertEquals(true, hearing.poll())
    }

    @Test fun `silence which Android gives instead of the microphone is not hearing`() {
        begin()
        microphone.silenced = true
        hear(1)
        assertEquals(false, hearing.poll())
        microphone.silenced = false
        hear(1)
        assertEquals(true, hearing.poll())
    }

    @Test fun `with no files at all it never says it hears, and begins by itself once they have come`() {
        usable = false
        start()
        hear(1)
        assertTrue(loads.tryAcquire(LIMIT, TimeUnit.SECONDS))
        // A second later it looks again. A tap is recorded all the same.
        assertTrue(listening.open(pieces::add))
        hear(13)
        assertTrue(loads.tryAcquire(LIMIT, TimeUnit.SECONDS))
        assertEquals(10, pieces.size)
        assertNull(hearing.poll())
        usable = true
        hear(13)
        assertEquals(true, hearing.next())
        assertEquals(1, microphone.opened.get())
    }

    @Test fun `with the files kept from before it listens with no link`() {
        for ((name, of) in listOf("melspectrogram" to "melspectrogram", "embedding_model" to "embedding_model",
                "hey_nova" to "hey_jarvis_v0.1")) {
            File(folder.root, "$name.onnx").writeBytes(model(of))
        }
        val files = WakeFiles(folder.root) { _, _ -> throw AssertionError("There is nobody to ask") }
        assertTrue(files.ready)
        listening = made(files::load)
        wakeAt = 2
        begin()
        hear(1)
        assertNotNull(wakes.next())
    }

    @Test fun `once stopped the microphone is closed and nothing more is said, and it can start again`() {
        assertFalse(listening.open(pieces::add))
        begin()
        assertTrue(listening.open(pieces::add))
        stop()
        assertFalse(microphone.open)
        assertEquals(false, hearing.poll())
        assertFalse(listening.open(pieces::add))
        assertEquals(0, pieces.size)

        // From the start, with nothing left of what it heard before.
        at = 0
        scores.set(0)
        wakeAt = 1
        begin()
        assertArrayEquals(heard(0, CHUNK), wakes.next()!!.preRoll)
        assertEquals(2, microphone.opened.get())
        assertEquals(0, pieces.size)
    }

    @Test fun `said over Nova, what is sent begins a second before the wake and is the cleaned sound`() {
        // She speaks from the sixth chunk to the thirtieth, and there is still some of her until the thirty-third.
        cleaner.without = { from -> if (from / CHUNK in 5 until 33) ShortArray(CHUNK) { cleaned(from + it) } else null }
        wakeAt = 25
        begin()
        hear(24)
        assertArrayEquals(heard(25 * CHUNK - 16_000, 25 * CHUNK, ::cleaned), wakes.next()!!.preRoll)
        hear(3)
        assertTrue(listening.open(pieces::add))
        hear(12)
        // It goes on where that ended, without her for as long as she is there, and has all of what comes then.
        assertArrayEquals(heard(25 * CHUNK, 33 * CHUNK, ::cleaned) + heard(33 * CHUNK, 40 * CHUNK), recorded())
        assertEquals(1, cleaner.resets.get())
    }

    @Test fun `once she has been quiet for a while a wake is as any other`() {
        cleaner.without = { from -> if (from / CHUNK < 5) ShortArray(CHUNK) { cleaned(from + it) } else null }
        wakeAt = 20
        begin()
        hear(19)
        assertArrayEquals(heard(20 * CHUNK - 4800, 20 * CHUNK), wakes.next()!!.preRoll)
    }

    @Test fun `both sounds are judged and either may wake it`() {
        // A tone and silence, of which the model is not as sure. Nothing here is much like the wake word.
        val sounds = listOf<(Int) -> Short>({ (6000 * sin(it * 0.2)).toInt().toShort() }, { 1 })
        // As many as the judging may be behind, so that none is left out.
        val chunks = 25
        val highest = sounds.map { sound ->
            word()!!.use { word -> (0 until chunks).maxOf { at -> word.score(ShortArray(CHUNK) { sound(at * CHUNK + it) }) } }
        }
        val bar = (highest[0] + highest[1]) / 2
        val more = sounds[if (highest[0] > highest[1]) 0 else 1]
        val less = sounds[if (highest[0] > highest[1]) 1 else 0]

        fun check(heard: (Int) -> Short, left: (Int) -> Short, wakes: Boolean) {
            cleaner.without = { from -> ShortArray(CHUNK) { left(from + it) } }
            judged.drainPermits()
            at = 0
            listening = Listening(microphone, ::word, { bar.also { judged.release() } }, this.wakes::add, {}, PAUSE, cleaner)
            start()
            hear(chunks, heard)
            if (wakes) assertNotNull(this.wakes.next()) else awaitJudged(chunks)
            stop()
            // Said once, it is one wake, though both have it.
            assertEquals(0, this.wakes.size)
        }
        check(less, less, wakes = false)
        check(more, less, wakes = true)
        check(less, more, wakes = true)
        check(more, more, wakes = true)
    }
}
