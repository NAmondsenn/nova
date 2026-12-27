package nova.phone.wake

import java.util.concurrent.ArrayBlockingQueue
import kotlin.concurrent.thread
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.roundToLong
import kotlin.math.sin

// All of these are in samples at 16 kHz, unless they say otherwise.
private const val RATE = 16_000
private const val NANOS = 1_000_000_000L

/** How often a filter is fitted, and how much of the past it is fitted to. */
private const val STEP = 8_000
private const val PAST = 96_000

/** The filter's length, and how much of that is before the lag, as the loudest way to the microphone isn't the first. */
private const val TAPS = 2_400
private const val BEFORE = 400

/** The longest lag there can be, and how often it is looked for in all of the past. */
private const val LONGEST_LAG = 24_000
private const val LOOK = 16_000

/** The least of Nova's voice a filter is fitted to, and how loud her last half second has to be, as a mean square. */
private const val LEAST = 12_000
private const val QUIET = 100.0

/** What the strength at no lag is raised by, which keeps the sums for a filter from having no one answer. */
private const val RAISED = 1.001

/**
 * The lag has changed if the last second and a half goes together with another more than so many times as well
 * as with any this near to the one there was. A voice goes nearly as well with itself a few milliseconds on.
 */
private const val NEWEST = 24_000
private const val NEAR = 80
private const val BETTER = 1.5

/** How many times the power of what was heard may be left. With the right filter it is hardly ever more. */
private const val LOUDER = 1.26

/** How long after Nova's last sound there is still something of hers to take out. */
private const val OVER = 3 * RATE

/**
 * How far the time of a piece may be from the end of the last and still be right after it. The times Android
 * gives are only so exact, and a sound cut up by that couldn't be taken out.
 */
private const val LOOSE = 800

/** For how long the soonest a chunk came is taken, as one which is read late doesn't say when it was heard. */
private const val SOONEST = 2 * RATE

/** How much of either sound is kept: what is looked back at, and what Mouth tells of before it is heard. */
private const val KEPT = 1 shl 18

/** How many pieces may wait for the next chunk: six seconds of them, as Mouth gives no more than one every 10 ms. */
private const val WAITING = 600

/** What a filter is transformed as, and the most it is put to at once, as the filter's length has to go in too. */
private const val BLOCK = 4_096
private const val PART = BLOCK - TAPS

/** Something which takes Nova's own voice out of what the microphone hears. All of it is for one thread. */
interface Cleaner {
    /**
     * What is left of the next [chunk] without her, and null while there is nothing of hers to take out.
     * [atNanos] is when its first sample was heard, by System.nanoTime, or later if it was only read then.
     */
    fun clean(chunk: ShortArray, atNanos: Long): ShortArray?

    /** Forgets all it has heard: the next chunk doesn't go on from the last. */
    fun reset()
}

/**
 * Takes Nova's own voice, as the car plays it, out of what the phone's microphone hears.
 *
 * It finds how much later the car plays than Android says, and every half second it fits a filter to the last six
 * seconds: the one which best makes what was heard of what was played, by least squares. What that makes of her
 * voice is taken out of what is heard next. So it follows whatever car it is in, and a voice which isn't hers,
 * or any other sound, stays.
 *
 * [played] may be called on any thread, and only hands over. The rest is for one thread, and is quick enough for
 * the one which reads the microphone. What takes long is given to [fitting] to run, one at a time, and the last
 * filter goes on being used until there is a newer one.
 */
class VoiceRemover(
    private val fitting: (() -> Unit) -> Unit = { thread(name = "fitting", block = it) },
) : Cleaner {
    private class Piece(val pcm: ShortArray, val rate: Int, val atNanos: Long)

    private val pieces = ArrayBlockingQueue<Piece>(WAITING)

    // Every place in either sound is by how many samples had been heard before it, and this is now.
    private var heard = 0L
    private val microphone = ShortArray(KEPT)

    // When the first sample was heard, and when the chunks of these two seconds say it was, at the soonest.
    private var start: Long? = null
    private var soonest = Long.MAX_VALUE

    private var speech: Speech? = null

    // Made as Nova first speaks. Any thread may use them.
    private val large by lazy { Fourier(1 shl 17) }
    private val medium by lazy { Fourier(1 shl 16) }
    private val small by lazy { Fourier(BLOCK) }
    private val real = DoubleArray(BLOCK)
    private val imaginary = DoubleArray(BLOCK)

    /**
     * What is coming out: 16-bit mono sound at [rate], whose first sample does [atNanos], by System.nanoTime.
     * It isn't copied, so nothing may change it any more. Where two sounds come out at once the later told of
     * is taken for all there is.
     */
    fun played(pcm: ShortArray, rate: Int, atNanos: Long) {
        val piece = Piece(pcm, rate, atNanos)
        // With nobody cleaning for so long, the oldest is of no use any more.
        while (!pieces.offer(piece)) pieces.poll()
    }

    override fun clean(chunk: ShortArray, atNanos: Long): ShortArray? {
        val from = heard
        val start = startBy(atNanos, chunk.size)
        for (sample in chunk) microphone[(heard++).mod(KEPT)] = sample
        while (true) place(pieces.poll() ?: break, start)

        val speech = speech ?: return null
        if (heard - speech.end > OVER) {
            this.speech = null
            return null
        }
        val cleaned = chunk.copyOf()
        var at = from
        while (at < heard) {
            if (at % STEP == 0L) fit(speech, at)
            val to = minOf(heard, at + STEP - at % STEP, at + PART)
            speech.fit.filter?.let { takeOut(speech, it, at, cleaned, (at - from).toInt(), (to - from).toInt()) }
            at = to
        }
        return cleaned
    }

    override fun reset() {
        pieces.clear()
        heard = 0
        start = null
        soonest = Long.MAX_VALUE
        speech = null
    }

    /** When the first sample was heard, now that the next [size] say when they were. */
    private fun startBy(atNanos: Long, size: Int): Long {
        val says = atNanos - heard * NANOS / RATE
        soonest = min(soonest, says)
        var now = min(start ?: says, says)
        // What is read late is only so for a moment. If all of these were late, sound was lost, or the clocks differ.
        if (heard % SOONEST < size) {
            now = soonest
            soonest = Long.MAX_VALUE
        }
        start = now
        return now
    }

    private fun place(piece: Piece, start: Long) {
        val at = ((piece.atNanos - start) * RATE / NANOS.toDouble()).roundToLong()
        val going = speech?.takeIf { at in it.begin..it.end + OVER } ?: Speech(at)
        going.add(piece.pcm, piece.rate, at)
        speech = going
    }

    /** Has a filter fitted to what there was up to now, unless the last is still being worked out. */
    private fun fit(speech: Speech, now: Long) {
        if (speech.fitting || now - speech.fit.since < LOOK) return
        val heard = speech.heard
        for (index in heard.indices) heard[index] = microphone[(now - heard.size + index).mod(KEPT)].toFloat()
        val played = speech.played
        for (index in played.indices) played[index] = speech.at(now - played.size + index)
        speech.fitting = true
        fitting {
            speech.fit = Fitter(speech, now).fit()
            speech.fitting = false
        }
    }

    /** Takes what [filter] makes of Nova's voice from [at] on out of [sound], from one place in that to another. */
    private fun takeOut(speech: Speech, filter: Filter, at: Long, sound: ShortArray, from: Int, to: Int) {
        val before = TAPS - 1
        real.fill(0.0)
        imaginary.fill(0.0)
        for (index in 0 until before + to - from) real[index] = speech.at(at - filter.delay - before + index).toDouble()
        small.transform(real, imaginary)
        for (index in 0 until BLOCK) {
            val both = real[index] * filter.real[index] - imaginary[index] * filter.imaginary[index]
            imaginary[index] = real[index] * filter.imaginary[index] + imaginary[index] * filter.real[index]
            real[index] = both
        }
        // The other way round, which goes back.
        small.transform(imaginary, real)

        var was = 0.0
        var left = 0.0
        for (index in from until to) {
            val sample = sound[index].toDouble()
            real[before + index - from] = sample - real[before + index - from]
            was += sample * sample
            left += real[before + index - from] * real[before + index - from]
        }
        // Then she isn't where the filter has her any more, and it would only put in what it means to take out.
        if (left > LOUDER * was) return
        for (index in from until to) {
            sound[index] = real[before + index - from].roundToInt().coerceIn(-32768, 32767).toShort()
        }
    }

    /** All that is known of Nova's voice, from the sample which came out at [begin] to three seconds of nothing. */
    private class Speech(val begin: Long) {
        var end = begin
            private set
        private val voice = FloatArray(KEPT)
        private var resampler: Resampler? = null

        // What was heard and played as a fit was begun, for that alone.
        val heard = FloatArray(PAST)
        val played = FloatArray(PAST + LONGEST_LAG)

        // Whether one is being worked out, and what the last one was.
        @Volatile var fitting = false
        @Volatile var fit = Fit(null, max(begin, 0L), null)

        /** Puts the next piece where it says, or right after the last if that is about where. */
        fun add(pcm: ShortArray, rate: Int, at: Long) {
            if (abs(at - end) > LOOSE) {
                while (end < at) voice[(end++).mod(KEPT)] = 0f
                end = at
                resampler = null
            }
            val to16k = resampler?.takeIf { it.rate == rate } ?: Resampler(rate)
            resampler = to16k
            for (sample in to16k.next(pcm)) voice[(end++).mod(KEPT)] = sample
        }

        fun at(place: Long): Float = if (place >= begin && place < end && place >= end - KEPT) voice[place.mod(KEPT)] else 0f
    }

    /** Nova's voice through the car, as the transform of its taps, the first of which is [delay] late. */
    private class Filter(val delay: Int, val real: DoubleArray, val imaginary: DoubleArray)

    /** What was last worked out, from [since] on, as another lag may have gone before. While Nova is quiet there is no filter. */
    private class Fit(val lag: Int?, val since: Long, val filter: Filter?)

    /** Works out the next fit from what [speech] has of the time up to [now]. */
    private inner class Fitter(private val speech: Speech, private val now: Long) {
        fun fit(): Fit {
            var lag = speech.fit.lag
            var since = speech.fit.since
            if (lag == null || now % LOOK == 0L) lag = loudest(strengths(large, max(since, now - PAST)))
            // With her quiet, as in a pause for the map, whatever is heard goes with that a little.
            if (now - since >= NEWEST && !quiet(lag)) {
                val strengths = strengths(medium, now - NEWEST)
                val newest = loudest(strengths)
                val near = (max(0, lag - NEAR)..min(LONGEST_LAG, lag + NEAR)).maxOf { strengths[it] }
                if (strengths[newest] > BETTER * near) {
                    lag = newest
                    since = now - NEWEST
                }
            }
            return Fit(lag, since, if (quiet(lag)) null else filter(lag, since))
        }

        /** The first tap's lag. */
        private fun delay(lag: Int) = max(0, lag - BEFORE)

        /** Whether what was heard in the last half second has as good as nothing of her voice in it. */
        private fun quiet(lag: Int): Boolean {
            val end = now - delay(lag)
            return (end - STEP until end).sumOf { played(it) * played(it) } < QUIET * STEP
        }

        private fun loudest(strengths: DoubleArray) = strengths.indices.maxBy { strengths[it] }

        /** How well what was heard from there on goes with what was played, for each lag. */
        private fun strengths(fourier: Fourier, from: Long): DoubleArray {
            val count = (now - from).toInt()
            val first = DoubleArray(fourier.size)
            val second = DoubleArray(fourier.size)
            for (index in 0 until count) first[index] = heard(from + index)
            for (index in 0 until count + LONGEST_LAG) second[index] = played(from - LONGEST_LAG + index)
            fourier.correlate(first, second)
            return DoubleArray(LONGEST_LAG + 1) { abs(second[LONGEST_LAG - it]) }
        }

        private fun filter(lag: Int, since: Long): Filter? {
            val delay = delay(lag)
            val from = maxOf(speech.begin + delay, now - PAST, since)
            val count = (now - from).toInt()
            if (count < LEAST) return null
            val first = DoubleArray(large.size)
            val second = DoubleArray(large.size)
            for (index in 0 until count) {
                first[index] = played(from - delay + index)
                second[index] = heard(from + index)
            }
            large.correlate(first, second)
            first[0] *= RAISED
            val real = solve(first, second).copyOf(BLOCK)
            // The transform there and back makes it so many times as large.
            for (index in 0 until TAPS) real[index] /= BLOCK.toDouble()
            val imaginary = DoubleArray(BLOCK)
            small.transform(real, imaginary)
            return Filter(delay, real, imaginary)
        }

        private fun heard(place: Long) = speech.heard[(place - now).toInt() + PAST].toDouble()

        private fun played(place: Long) = speech.played[(place - now).toInt() + PAST + LONGEST_LAG].toDouble()
    }
}

/**
 * The taps of a filter, from how the sound which goes into it goes with itself and with what is to come out, each
 * so many samples later. It is Levinson's way for such even sums: with each tap more, those there are only need
 * so much of [behind] added, which is what foretells a sample from those after it.
 */
private fun solve(itself: DoubleArray, wanted: DoubleArray): DoubleArray {
    val taps = DoubleArray(TAPS)
    val behind = DoubleArray(TAPS)
    behind[0] = 1.0
    var left = itself[0]
    taps[0] = wanted[0] / left
    for (size in 1 until TAPS) {
        var sum = itself[size]
        for (index in 1 until size) sum += behind[index] * itself[size - index]
        val share = -sum / left
        // Each half needs the other as it was, so the two are done together, from both ends.
        var low = 1
        var high = size - 1
        while (low <= high) {
            val one = behind[low]
            val other = behind[high]
            behind[low] = one + share * other
            behind[high] = other + share * one
            low++
            high--
        }
        behind[size] = share
        left *= 1 - share * share

        var missing = wanted[size]
        for (index in 0 until size) missing -= taps[index] * itself[size - index]
        val more = missing / left
        for (index in 0 until size) taps[index] += more * behind[size - index]
        taps[size] = more
    }
    return taps
}

/** How far a sample is spread to each side as the rate is changed, in samples of the lower one, and how finely that is kept. */
private const val WINGS = 16
private const val FINE = 256

/** How a sample is spread: what lets through all below nearly half the rate, faded out to the sides. */
private val SPREAD = DoubleArray(WINGS * FINE + 2) {
    val place = it.toDouble() / FINE
    val angle = PI * 0.94 * place
    val fade = if (place < WINGS) 0.5 + 0.5 * cos(PI * place / WINGS) else 0.0
    0.94 * (if (it == 0) 1.0 else sin(angle) / angle) * fade
}

/** Makes 16 kHz of sound at [rate], which comes in pieces, with no seam between them. */
private class Resampler(val rate: Int) {
    private val step = rate.toDouble() / RATE
    private val wide = max(1.0, step)
    private val reach = ceil(WINGS * wide).toInt()

    // What the next samples still need of the sound so far, and where in that the next one is.
    private var rest = FloatArray(reach)
    private var next = reach.toDouble()

    fun next(pcm: ShortArray): FloatArray {
        if (rate == RATE) return FloatArray(pcm.size) { pcm[it].toFloat() }
        val sound = rest.copyOf(rest.size + pcm.size)
        for (index in pcm.indices) sound[rest.size + index] = pcm[index].toFloat()
        val count = max(0, ceil((sound.size - reach - next) / step).toInt())
        val made = FloatArray(count) {
            val place = next + it * step
            val middle = floor(place).toInt()
            var sum = 0.0
            for (index in middle - reach + 1..middle + reach) sum += sound[index] * spread(abs(index - place) / wide)
            (sum / wide).toFloat()
        }
        next += count * step
        val done = next.toInt() - reach
        rest = sound.copyOfRange(done, sound.size)
        next -= done
        return made
    }

    private fun spread(away: Double): Double {
        if (away >= WINGS) return 0.0
        val place = away * FINE
        val index = place.toInt()
        return SPREAD[index] + (SPREAD[index + 1] - SPREAD[index]) * (place - index)
    }
}
