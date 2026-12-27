package nova.phone.wake

import ai.onnxruntime.OrtException
import nova.phone.talk.Ear
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlin.concurrent.withLock
import kotlin.math.max
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds

/**
 * A microphone which can stay open for hours, giving 16-bit mono sound at 16 kHz. All of it is for one thread.
 */
interface Source {
    /** Opens it, or gives false if it can't be had, and then there is nothing to close. */
    fun open(): Boolean

    /**
     * Waits until there is enough sound to fill [into], and does. False if the microphone has failed, as one
     * has which gives nothing for a second or so: [Listening.stop] waits for this, so it may never wait for ever.
     */
    fun read(into: ShortArray): Boolean

    /** Whether Android gives silence instead of what the microphone hears, as in a phone call. */
    val silenced: Boolean

    fun close()
}

/**
 * The wake word was said: how sure the model was, and the 300 ms before it was, as Talk sends sound. Said while
 * Nova speaks or just after, it is the second before, without her: so much more of it is needed to be understood.
 */
class Woken(val score: Float, val preRoll: ByteArray)

/** Samples in a second, and in the tenth of one which Talk is given at a time. */
private const val RATE = 16_000
private const val PIECE = RATE / 10

/** How much of the sound before a wake is given with it, as a satellite's usual pre_roll. */
private const val PRE_ROLL = 3 * RATE / 10

/** The same for a wake over Nova's own voice. */
private const val PRE_ROLL_OVER_HER = RATE

private const val NANOS = 1_000_000_000L

/** How much of the sound the judging may be behind before it leaves some out. */
private const val BEHIND = 2 * RATE

/**
 * How long after onWake was given a wake a recording still begins where that was. It is more than the three
 * seconds Talk waits for a brain it can't reach. A recording later than that is taken for one of its own.
 */
private const val FOR_TALK = 4 * RATE

/**
 * How much of the sound is kept. A wake can be the two seconds old which the judging is behind as it is given,
 * and another four as its recording begins, whose first pieces only go with the next chunk. The last second is
 * for that, and for a score which takes long.
 */
private const val KEPT = BEHIND + FOR_TALK + RATE

/** How many zeros in a row are no microphone's. */
private const val SILENCE = 3 * RATE

/** What hears the wake word, whose microphone is Talk's as well for as long as it runs. */
interface Listener : Ear {
    fun start()
    fun stop()

    /** Begins a recording of what is heard from now on, whatever wake there was. [open] has all since the last wake. */
    fun openNow(onPiece: (ByteArray) -> Unit): Boolean
}

/**
 * Hears the wake word, from [start] to [stop]. It is the one owner of the microphone meanwhile, so it is Talk's
 * [Ear] as well: a recording is of the same sound, and one which is opened by [open] within four seconds of a wake
 * being given has all of it from that wake on. A later one has only what is heard from then on, and so has any
 * which is opened by [openNow]. With no recording open the sound goes nowhere, and is forgotten within seconds.
 *
 * One thread reads the microphone and gives a recording its pieces, and another judges what was read. The
 * reading never waits for the judging. Judging which falls more than two seconds behind goes on from the newest,
 * as what was said before that is too old to answer. A microphone which fails is opened again after each [pause].
 *
 * With a [cleaner] what is given is without Nova's own voice, for as long as there is any of it to take out. What
 * is judged is then both, with her and without, as either may be the one it can be heard in.
 *
 * [load] is called on the judging thread, and again each second while it gives nothing. [bar] is how sure the
 * model has to be, asked for at each score. [onWake] is given each wake, on that thread too. [onHearing] is told
 * as it begins to hear and as it no longer does, from either thread: it hears while the microphone gives
 * something which can be sound and there is something to judge it with.
 *
 * [start] and [stop] are for one thread, and [open], [openNow] and [close] are for one, which may be another. None of the
 * callbacks, nor a recording's, may wait for a thread which calls any of them: they only hand things over.
 */
class Listening(
    private val source: Source, private val load: () -> WakeWord?, private val bar: () -> Float,
    private val onWake: (Woken) -> Unit, private val onHearing: (Boolean) -> Unit,
    private val pause: Duration = 1.seconds, private val cleaner: Cleaner? = null,
) : Listener {
    private var threads = listOf<Thread>()

    // Guards all below it. The reading takes it at each chunk, so it is never held through what can take time.
    private val lock = ReentrantLock()
    private val changed = lock.newCondition()

    @Volatile private var running = false

    // The last seconds heard, where the sample after so many others is at their number's remainder, and how many
    // samples have been heard since the start. That number is what every place in the sound is said by.
    private val sound = ShortArray(KEPT)
    private var heard = 0L

    // The same without Nova's voice, and from where to where she last spoke. All else is the same in both.
    private val cleaned = ShortArray(KEPT)
    private var overFrom = 0L
    private var overTo = 0L

    // How many of the last of them were zeros, one after another.
    private var zeros = 0L

    // What makes up whether it hears, and what onHearing was last told of that.
    private var microphone = false
    private var judging = false
    private var hearing = false

    // The recording which is open, and up to where it has been given the sound.
    private var onPiece: ((ByteArray) -> Unit)? = null
    private var given = 0L

    // Where the last wake was, for the recording it is to begin, and up to where in the sound it may begin it.
    private var wokenAt: Long? = null
    private var wokenUntil = 0L

    /** Opens the microphone and listens, until [stop]. Nothing if it does already. */
    override fun start() {
        if (threads.isNotEmpty()) return
        lock.withLock {
            running = true
            heard = 0
            zeros = 0
            overFrom = 0
            overTo = 0
            wokenAt = null
        }
        threads = listOf(thread(name = "listening") { listen() }, thread(name = "judging") { judge() })
    }

    /** Closes the microphone, and ends a recording which is open. Nothing is called back once this has returned. */
    override fun stop() {
        lock.withLock {
            running = false
            onPiece = null
            changed.signalAll()
        }
        for (each in threads) each.join()
        threads = emptyList()
    }

    /** Begins a recording, at the last wake if that was just now. False only if it isn't listening, as a microphone which has failed is soon opened again. */
    override fun open(onPiece: (ByteArray) -> Unit): Boolean = lock.withLock {
        if (!running) return false
        given = wokenAt?.takeIf { heard <= wokenUntil } ?: heard
        wokenAt = null
        this.onPiece = onPiece
        true
    }

    override fun openNow(onPiece: (ByteArray) -> Unit): Boolean = lock.withLock {
        // One which Talk did nothing about, that is, or it would have begun a recording already.
        wokenAt = null
        open(onPiece)
    }

    /** Ends the recording. The microphone stays open. */
    override fun close() = lock.withLock { onPiece = null }

    // The reading

    private fun listen() {
        val chunk = ShortArray(WakeWord.CHUNK)
        while (running) {
            if (source.open()) {
                cleaner?.reset()
                while (running && source.read(chunk)) {
                    // It has just been heard, so its first sample was as long ago as it takes.
                    take(chunk, cleaner?.clean(chunk, System.nanoTime() - chunk.size * NANOS / RATE))
                }
                source.close()
            }
            lock.withLock {
                microphone = false
                tellHearing()
                var left = pause.inWholeNanoseconds
                while (running && left > 0) left = changed.awaitNanos(left)
            }
        }
    }

    private fun take(chunk: ShortArray, without: ShortArray?) = lock.withLock {
        if (without != null) {
            if (overTo != heard) overFrom = heard
            overTo = heard + chunk.size
        }
        for (index in chunk.indices) {
            val place = (heard++ % KEPT).toInt()
            sound[place] = chunk[index]
            cleaned[place] = (without ?: chunk)[index]
        }
        // No room is so quiet that a microphone gives nothing but these, so it is Android which does.
        zeros = if (chunk.all { it.toInt() == 0 }) zeros + chunk.size else 0
        microphone = !source.silenced && zeros < SILENCE
        tellHearing()
        while (heard - given >= PIECE) {
            val recording = onPiece ?: break
            given += PIECE
            recording(between(given - PIECE, given))
        }
        changed.signalAll()
    }

    // The judging

    private fun judge() {
        val wakes = Wakes(bar)
        val chunk = ShortArray(WakeWord.CHUNK)
        val without = ShortArray(WakeWord.CHUNK)
        var word: WakeWord? = null
        // What judges the sound without Nova's voice, only while there is any of it.
        var twin: WakeWord? = null
        // Up to where it has judged, and from where on it may look for something to judge with.
        var at = 0L
        var loadAt = 0L
        try {
            while (true) {
                val overHer = lock.withLock {
                    while (running && heard - at < chunk.size) changed.await()
                    if (!running) return
                    if (heard - at > BEHIND) at = heard - chunk.size
                    for (index in chunk.indices) {
                        val place = ((at + index) % KEPT).toInt()
                        chunk[index] = sound[place]
                        without[index] = cleaned[place]
                    }
                    at += chunk.size
                    over(at)
                }
                if (word == null && at >= loadAt) {
                    word = load()
                    loadAt = at + RATE
                    judgesNow(word != null)
                }
                val score = try {
                    val judge = word ?: continue
                    // Up to here the two sounds were the same, so it has heard what it needs already.
                    twin = if (overHer) twin ?: judge.twin() else null
                    max(judge.score(chunk), twin?.score(without) ?: 0f)
                } catch (e: OrtException) {
                    // A model of another shape than openWakeWord's. The files may yet be replaced.
                    word?.close()
                    word = null
                    twin = null
                    judgesNow(false)
                    continue
                }
                if (wakes.heard(score)) onWake(wake(at, score))
            }
        } finally {
            word?.close()
            judgesNow(false)
        }
    }

    private fun judgesNow(yes: Boolean) = lock.withLock {
        judging = yes
        tellHearing()
    }

    private fun wake(at: Long, score: Float) = lock.withLock {
        // A recording which is going on has it all already.
        if (onPiece == null) {
            wokenAt = at
            wokenUntil = heard + FOR_TALK
        }
        Woken(score, between(at - if (over(at)) PRE_ROLL_OVER_HER else PRE_ROLL, at))
    }

    // Both threads', with the lock held

    /** Whether Nova was speaking, or just had been, in the chunk which ends there. */
    private fun over(at: Long) = at > overFrom && at <= overTo

    /** Says so if whether it hears has changed. With the lock held, so that the last which was said is how it is. */
    private fun tellHearing() {
        val now = microphone && judging
        if (now == hearing) return
        hearing = now
        onHearing(now)
    }

    /** The sound without Nova's voice, from one place to another as Talk sends it, or as much of that as there is. */
    private fun between(from: Long, to: Long): ByteArray {
        val first = maxOf(from, heard - KEPT, 0)
        val bytes = ByteArray(2 * maxOf(to - first, 0).toInt())
        for (index in 0 until bytes.size / 2) {
            val sample = cleaned[((first + index) % KEPT).toInt()].toInt()
            bytes[2 * index] = sample.toByte()
            bytes[2 * index + 1] = (sample shr 8).toByte()
        }
        return bytes
    }
}
