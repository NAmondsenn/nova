package nova.phone.talk

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTimestamp
import android.media.AudioTrack
import android.os.SystemClock
import nova.phone.link.Protocol
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.ConcurrentHashMap
import kotlin.concurrent.thread
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** What plays Nova's voice and its sounds, each under a number of its own. */
interface Mouth {
    /**
     * Plays one of Nova's own sounds, by the name of its file: all of it, or [length] seconds from
     * [start] seconds in, round and round. False, and no [onEnded], if it can't be played. [rings] is whether it is
     * of something which goes off by itself, a timer or an alarm, as [usageOf] has it.
     */
    fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean

    /** Starts one which arrives in pieces, 16-bit at [rate], or left [paused] until [set] plays it. [rings] is as for [sound]. */
    fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean)

    /** The next piece of one. */
    fun add(id: String, pcm: ByteArray)

    /** All of one has been added, so it is over once it has been played. */
    fun end(id: String)

    /** Changes what isn't null, the volume over [fade] seconds. */
    fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?)

    fun stop(id: String)

    /**
     * Pauses all which plays, and whatever is started meanwhile, and has each go on from where it was afterwards.
     * One which [set] has paused stays so.
     */
    fun hold(on: Boolean) {}

    /**
     * Called once for each sound which was started, as it ends or once it has been stopped, with
     * how much of it was played, in samples at 48 kHz. It may come from any thread.
     */
    var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit
}

/** 16-bit mono sound at [rate]. */
class Wav(val rate: Int, val pcm: ByteArray)

/** Reads a WAV file, or gives null for one which isn't 16-bit mono, as all of Nova's are. */
internal fun readWav(file: ByteArray): Wav? {
    val data = ByteBuffer.wrap(file).order(ByteOrder.LITTLE_ENDIAN)
    var rate: Int? = null
    // Past "RIFF", a size and "WAVE" come its parts: each a name, a size, and so many bytes.
    var at = 12
    while (at + 8 <= file.size) {
        val name = String(file, at, 4, Charsets.US_ASCII)
        val size = data.getInt(at + 4)
        val from = at + 8
        if (size < 0 || size > file.size - from) return null
        if (name == "fmt ") {
            if (size < 16 || data.getShort(from + 2).toInt() != 1 || data.getShort(from + 14).toInt() != 16) return null
            rate = data.getInt(from + 4)
        }
        if (name == "data") return rate?.let { Wav(it, file.copyOfRange(from, from + size)) }
        // Each starts at an even byte.
        at = from + size + size % 2
    }
    return null
}

/** [length] seconds of a sound from [start] seconds in, as if it went round and round, or without a length the rest of it. */
internal fun part(wav: Wav, start: Double, length: Double?): ByteArray {
    val samples = wav.pcm.size / 2
    if (samples == 0) return ByteArray(0)
    val from = (start * wav.rate).toLong().mod(samples)
    // The longest the brain asks for is a round of a timer's ringing, a few seconds.
    val count = if (length == null) samples - from else (length.coerceIn(0.0, 60.0) * wav.rate).toInt()
    return ByteArray(count * 2) { wav.pcm[(from * 2 + it) % (samples * 2)] }
}

/**
 * What Android is told a sound is, which settles whose volume it has. Nova's voice has that of
 * music and videos, which the volume keys change, and which may be turned right down for the night. It
 * isn't called an assistant's, as a phone's maker may give those a volume of their own, which the keys
 * leave alone and only the phone itself can change. What [rings], a timer or an alarm, has the alarms' own.
 *
 * Android plays an alarm through the phone's own speaker and whatever is connected by Bluetooth, both at once. [inCar]
 * that is an echo of what the car plays, so a ring is as Nova's voice is there, and comes from the car alone.
 *
 * While the headphones' microphone is taken, as [onHeadset] says, the phone plays to them as in a call, and that is the
 * one kind of sound which is sure to go there. So Nova's voice is of that kind then.
 */
internal fun usageOf(rings: Boolean, inCar: Boolean, onHeadset: Boolean = false) = when {
    rings && !inCar -> AudioAttributes.USAGE_ALARM
    onHeadset -> AudioAttributes.USAGE_VOICE_COMMUNICATION
    else -> AudioAttributes.USAGE_MEDIA
}

/** Told what is coming out: 16-bit mono sound at a rate, and when its first sample does, by System.nanoTime. */
typealias OnPlayed = (pcm: ShortArray, rate: Int, atNanos: Long) -> Unit

private const val NANOS = 1_000_000_000L

/** The longest a sound may take from Android to where it is heard, in nanoseconds. More is taken for a mistake. */
private const val LATEST = 3 * NANOS

/**
 * One sound at [rate] as it comes out. It keeps what Android was given of it, for up to [frames] of its samples,
 * until those are due. All places are in samples from the sound's start. [late] is how late the last sound was heard.
 */
internal class Outgoing(private val rate: Int, private val channels: Int, frames: Int, late: Long = 0) {
    private val kept = ShortArray(frames)

    // Up to where it was given, and up to where it has been told.
    private var end = 0L
    private var told = 0L

    // Up to where Android's playing had got at the last look.
    private var seen = 0L

    /** How much later a sample is heard than Android's own playing gets to it, in nanoseconds. */
    var late = late
        private set

    /** Android was given [count] samples of each channel, which are in [pcm] from byte [from] on, and in the sound from [at]. */
    fun gave(at: Long, pcm: ByteArray, from: Int, count: Int) {
        // Nobody wanted what came before.
        if (at != end) told = at
        end = at + count
        told = max(told, end - kept.size)
        for (index in 0 until count) {
            var sum = 0
            for (channel in 0 until channels) {
                val byte = from + (index * channels + channel) * 2
                sum += (pcm[byte].toInt() and 0xff) or (pcm[byte + 1].toInt() shl 8)
            }
            kept[((at + index) % kept.size).toInt()] = (sum / channels).toShort()
        }
    }

    /** Android's playing has got to [head] now, and it says that [frame] was heard [atNanos]. */
    fun stamped(frame: Long, atNanos: Long, head: Long, now: Long) {
        val says = atNanos + (head - frame) * NANOS / rate - now
        if (says in 0..LATEST) late = says
    }

    /** How much has come out and hasn't been told, once Android's playing has got to [head]. */
    fun untold(head: Long) = min(head, end) - told

    /**
     * Whether to tell of that now, as the playing has got to [head] at this look, of which there is one every 10 ms.
     * It is every 30 ms or so, as the user's car may play it no more than a tenth of a second after Android has, and it
     * is of no use once the microphone has heard it. [all] is whether to tell however little there is. So it is too
     * once the playing stands still: with a reply which has run dry, that would else be told as if it came after the gap.
     */
    fun due(head: Long, all: Boolean): Boolean {
        val stands = head == seen
        seen = head
        return untold(head) >= if (all || stands) 1 else rate / 40
    }

    /** Tells all of that, as loud as its [volume] makes it. */
    fun tell(head: Long, now: Long, volume: Float, onPlayed: OnPlayed) {
        val pcm = ShortArray(untold(head).toInt()) { (kept[((told + it) % kept.size).toInt()] * volume).roundToInt().toShort() }
        val at = now + late - (head - told) * NANOS / rate
        told += pcm.size
        onPlayed(pcm, rate, at)
    }
}

/** The phone's speaker, or whatever is connected to it. Everything but [onEnded] and [onPlayed] is for one thread. */
class PhoneMouth(context: Context) : Mouth {
    private val assets = context.assets
    private val voices = ConcurrentHashMap<String, Voice>()
    private var held = false

    @Volatile override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

    /**
     * Told all which comes out of here, every 30 ms or so just after it has, for whoever listens meanwhile.
     * It is called on the thread which plays the sound, so it may only hand over. Null for nobody, any time.
     */
    @Volatile var onPlayed: OnPlayed? = null

    /** Whether a ring is to come from the user's car now, which is asked as each begins, on the thread which has it played. */
    @Volatile var inCar: () -> Boolean = { false }

    /** Whether the headphones' microphone is taken now, which is asked as each sound begins, on the same thread. */
    @Volatile var onHeadset: () -> Boolean = { false }

    /** Told as a sound which plays as a call's does begins and ends to play, before the one and after the other, on any thread. */
    @Volatile var onPlaysAsCall: (Boolean) -> Unit = {}

    /** How many sounds Android plays from here now as it does another app's music, from any thread. */
    val asMusic get() = voices.values.count { it.asMusic }

    // How late the last sound was heard, in nanoseconds. Android only says it of one a while after that has begun, and
    // the next is most likely heard through the same loudspeaker.
    @Volatile private var late = 0L

    override fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean {
        val wav = load(name) ?: return false
        if (!begin(id, rings, wav.rate, 1, volume, paused = false)) return false
        add(id, part(wav, start, length))
        end(id)
        return true
    }

    override fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean) {
        if (!begin(id, rings, rate, channels, volume, paused)) onEnded(id, false, 0)
    }

    override fun add(id: String, pcm: ByteArray) { voices[id]?.add(pcm) }

    override fun end(id: String) { voices[id]?.end() }

    override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) { voices[id]?.set(paused, volume, fade) }

    override fun stop(id: String) { voices[id]?.stop() }

    override fun hold(on: Boolean) {
        held = on
        for (voice in voices.values) voice.hold(on)
    }

    private fun load(name: String): Wav? = try {
        assets.open(name).use { readWav(it.readBytes()) }
    } catch (e: IOException) {
        null
    }

    private fun begin(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean): Boolean {
        val attributes = when (usageOf(rings, rings && inCar(), onHeadset())) {
            AudioAttributes.USAGE_ALARM -> ALARM
            AudioAttributes.USAGE_VOICE_COMMUNICATION -> IN_CALLS_WAY
            else -> VOICE
        }
        val track = makeTrack(attributes, rate, channels) ?: return false
        val voice = Voice(track, volume, paused, held, late, onPlaysAsCall.takeIf { attributes === IN_CALLS_WAY }) { onPlayed }
        voices[id] = voice
        thread(name = "mouth-$id") {
            voice.play()
            val position = voice.finish()
            voices.remove(id, voice)
            late = voice.late
            onEnded(id, voice.stopped, position)
        }
        return true
    }

    private fun makeTrack(attributes: AudioAttributes, rate: Int, channels: Int): AudioTrack? {
        val layout = if (channels == 2) AudioFormat.CHANNEL_OUT_STEREO else AudioFormat.CHANNEL_OUT_MONO
        val smallest = AudioTrack.getMinBufferSize(rate, layout, AudioFormat.ENCODING_PCM_16BIT)
        var made: AudioTrack? = null
        try {
            made = AudioTrack.Builder()
                .setAudioAttributes(attributes)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(rate)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(layout).build())
                .setTransferMode(AudioTrack.MODE_STREAM)
                // Half a second of it, so there is no gap while the phone is busy.
                .setBufferSizeInBytes(max(smallest, rate / 2 * channels * 2))
                .build()
            // Otherwise nothing is heard until all of that half second has come.
            made.setStartThresholdInFrames(rate / 10)
            return made
        } catch (e: RuntimeException) {
            // What Android throws when it has no more to give, or can't play sound like this.
            made?.release()
            return null
        }
    }

    companion object {
        /** Nova speaking, which is also what [PhoneRoom] asks the other apps to be quiet for. */
        val VOICE: AudioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()

        /** The same through a headset whose microphone is taken. */
        val IN_CALLS_WAY: AudioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()

        /** What goes off by itself, which the phone's silent mode leaves alone too. */
        val ALARM: AudioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
    }
}

/**
 * One sound being played. A thread of its own runs [play] and then [finish], and gives Android no
 * more at a time than it has room for, so that whoever adds a long reply never waits for it. [late] is as [Outgoing]
 * has it. [onPlays] is told as it begins and ends to play, paused or stopped as well.
 */
private class Voice(
    private val track: AudioTrack, private var volume: Float, private var paused: Boolean, private var held: Boolean,
    late: Long, private val onPlays: ((Boolean) -> Unit)?, private val onPlayed: () -> OnPlayed?,
) {
    /** How late it was last heard, for the sound after it. */
    @Volatile var late = late
        private set

    // It only plays while neither has it wait.
    private val waits get() = paused || held

    // Asked once, as the track says it no more once it has been released.
    private val media = track.audioAttributes.usage == AudioAttributes.USAGE_MEDIA

    /** Whether Android counts it among the music which plays now, or is about to say that it does or doesn't. */
    val asMusic @Synchronized get() = media && !waits && !stopped && !released

    private val rate = track.sampleRate
    private val frame = track.channelCount * 2

    // What Android hasn't been given yet, and how many bytes of the first piece it has.
    private val pieces = ArrayDeque<ByteArray>()
    private var taken = 0

    // In samples: how many there are of the sound so far, and how many Android has been given.
    private var added = 0L
    private var given = 0L

    private var ended = false
    private var released = false

    /** Whether it was stopped before its end. */
    @Volatile var stopped = false
        private set

    // What onPlays was last told.
    private var plays = false

    // Where the volume is on its way to, and how far it goes in a millisecond.
    private var goal = volume
    private var speed = 0.0

    // When the last step was, and where and when the playing last moved on.
    private var stepped = SystemClock.elapsedRealtime()
    private var reached = 0L
    private var moved = stepped

    // What onPlayed is still to be told of, while there is one, and when the playing last began.
    private var outgoing: Outgoing? = null
    private val stamp = AudioTimestamp()
    private var resumed = System.nanoTime()

    init {
        track.setVolume(volume)
        tellPlays()
        if (!waits) track.play()
    }

    private fun tellPlays() {
        val now = !waits && !stopped && !released
        if (now == plays) return
        plays = now
        onPlays?.invoke(now)
    }

    @Synchronized fun add(pcm: ByteArray) {
        val whole = pcm.size - pcm.size % frame
        if (ended || whole == 0) return
        pieces += if (whole == pcm.size) pcm else pcm.copyOf(whole)
        added += whole / frame
    }

    @Synchronized fun end() {
        if (ended) return
        ended = true
        // Android only plays on while it has enough waiting, so the end of the sound needs something after it.
        pieces += ByteArray(rate * 2 / 5 * frame)
    }

    @Synchronized fun set(pause: Boolean?, to: Float?, fade: Double?) {
        if (stopped || released) return
        if (to != null) {
            goal = to
            if (fade != null && fade > 0) speed = abs(to - volume) / (fade * 1000) else turnTo(to)
        }
        if (pause != null) follow { paused = pause }
    }

    @Synchronized fun hold(on: Boolean) {
        if (!stopped && !released) follow { held = on }
    }

    /** Pauses it or lets it go on, if [change] makes that different. */
    private fun follow(change: () -> Unit) {
        val before = waits
        change()
        if (waits == before) return
        tellPlays()
        if (waits) track.pause() else track.play()
        resumed = System.nanoTime()
    }

    @Synchronized fun stop() {
        if (stopped || released) return
        stopped = true
        // At once, where the thread is a moment later.
        track.pause()
        tellPlays()
    }

    fun play() {
        while (step()) Thread.sleep(10)
    }

    /** Gives Android back what played it, and says how much was played, in samples at 48 kHz. */
    @Synchronized fun finish(): Long {
        val head = head()
        tell(head, all = true)
        val position = min(head, added) * Protocol.SAMPLE_RATE / rate
        released = true
        track.release()
        tellPlays()
        return position
    }

    /** Whether there is more to do. */
    @Synchronized private fun step(): Boolean {
        if (stopped) return false
        val now = SystemClock.elapsedRealtime()
        move(now - stepped)
        stepped = now
        if (!give()) return false
        val head = head()
        // What is left as it is paused would otherwise be told as if it came after the pause.
        tell(head, all = waits)
        if (waits || head != reached) {
            reached = head
            moved = now
        }
        // A tenth of a second past its end, as a headset plays it later than Android thinks.
        if (ended && head >= added + rate / 10) return false
        // Android has plenty to play and doesn't, so nobody would ever hear of its end.
        return given - head < rate / 5 || now - moved < 5000
    }

    /** Hands Android as much as it has room for. False if it takes no more, ever. */
    private fun give(): Boolean {
        while (pieces.isNotEmpty()) {
            val piece = pieces.first()
            val took = track.write(piece, taken, piece.size - taken, AudioTrack.WRITE_NON_BLOCKING)
            if (took < 0) return false
            if (took == 0) return true
            if (onPlayed() != null) {
                // All which Android has room for, and a second more for a step which is late.
                val to = outgoing ?: Outgoing(rate, track.channelCount, track.bufferSizeInFrames + rate, late).also { outgoing = it }
                to.gave(given, piece, taken, took / frame)
            }
            given += took / frame
            taken += took
            if (taken == piece.size) {
                pieces.removeFirst()
                taken = 0
            }
        }
        return true
    }

    /** Tells [onPlayed] what has come out since the last time, if [Outgoing.due]. */
    private fun tell(head: Long, all: Boolean) {
        val from = outgoing ?: return
        val onPlayed = onPlayed()
        if (onPlayed == null) {
            outgoing = null
            return
        }
        if (!from.due(head, all)) return
        val now = System.nanoTime()
        // One from before a pause knows nothing of it. Until there is a first, a sample comes out as Android takes it.
        if (track.getTimestamp(stamp) && stamp.nanoTime > resumed) from.stamped(stamp.framePosition, stamp.nanoTime, head, now)
        late = from.late
        from.tell(head, now, volume, onPlayed)
    }

    private fun move(milliseconds: Long) {
        if (volume == goal) return
        val step = speed * milliseconds
        turnTo(when {
            abs(goal - volume) <= step -> goal
            goal > volume -> volume + step.toFloat()
            else -> volume - step.toFloat()
        })
    }

    private fun turnTo(new: Float) {
        volume = new
        track.setVolume(new)
    }

    private fun head() = track.playbackHeadPosition.toLong() and 0xffffffffL
}
