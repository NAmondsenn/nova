package nova.phone.talk

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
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

/** What plays Nova's voice and its sounds, each under a number of its own. */
interface Mouth {
    /**
     * Plays one of Nova's own sounds, by the name of its file: all of it, or [length] seconds from
     * [start] seconds in, round and round. False, and no [onEnded], if it can't be played.
     */
    fun sound(id: String, name: String, kind: String, volume: Float, start: Double, length: Double?): Boolean

    /** Starts one which arrives in pieces, 16-bit at [rate], or left [paused] until [set] plays it. */
    fun stream(id: String, kind: String, rate: Int, channels: Int, volume: Float, paused: Boolean)

    /** The next piece of one. */
    fun add(id: String, pcm: ByteArray)

    /** All of one has been added, so it is over once it has been played. */
    fun end(id: String)

    /** Changes what isn't null, the volume over [fade] seconds. */
    fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?)

    fun stop(id: String)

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
 * What Android is told a [kind] of sound is, which settles whose volume it has. Nova's voice has that of
 * music and videos, which the volume keys change, and which may be turned right down for the night. It
 * isn't called an assistant's, as a phone's maker may give those a volume of their own, which the keys
 * leave alone and only the phone itself can change. An announcement goes off by itself, a timer or an
 * alarm most of all, so it has the alarms' own.
 */
internal fun usageOf(kind: String) = if (kind == "announcement") AudioAttributes.USAGE_ALARM else AudioAttributes.USAGE_MEDIA

/** Told what is coming out: 16-bit mono sound at a rate, and when its first sample does, by System.nanoTime. */
typealias OnPlayed = (pcm: ShortArray, rate: Int, atNanos: Long) -> Unit

/** One sound at [rate] as it comes out. */
internal class Outgoing(private val rate: Int, private val channels: Int, frames: Int) {
    fun gave(at: Long, pcm: ByteArray, from: Int, count: Int) {}

    fun stamped(frame: Long, atNanos: Long, head: Long, now: Long) {}

    fun untold(head: Long) = 0L

    fun tell(head: Long, now: Long, volume: Float, onPlayed: OnPlayed) = onPlayed(ShortArray(0), rate, now)
}

/** The phone's speaker, or whatever is connected to it. Everything but [onEnded] is for one thread. */
class PhoneMouth(context: Context) : Mouth {
    private val assets = context.assets
    private val voices = ConcurrentHashMap<String, Voice>()

    @Volatile override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

    override fun sound(id: String, name: String, kind: String, volume: Float, start: Double, length: Double?): Boolean {
        val wav = load(name) ?: return false
        if (!begin(id, kind, wav.rate, 1, volume, paused = false)) return false
        add(id, part(wav, start, length))
        end(id)
        return true
    }

    override fun stream(id: String, kind: String, rate: Int, channels: Int, volume: Float, paused: Boolean) {
        if (!begin(id, kind, rate, channels, volume, paused)) onEnded(id, false, 0)
    }

    override fun add(id: String, pcm: ByteArray) { voices[id]?.add(pcm) }

    override fun end(id: String) { voices[id]?.end() }

    override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) { voices[id]?.set(paused, volume, fade) }

    override fun stop(id: String) { voices[id]?.stop() }

    private fun load(name: String): Wav? = try {
        assets.open(name).use { readWav(it.readBytes()) }
    } catch (e: IOException) {
        null
    }

    private fun begin(id: String, kind: String, rate: Int, channels: Int, volume: Float, paused: Boolean): Boolean {
        val track = makeTrack(if (usageOf(kind) == AudioAttributes.USAGE_ALARM) ALARM else VOICE, rate, channels) ?: return false
        val voice = Voice(track, volume, paused)
        voices[id] = voice
        thread(name = "mouth-$id") {
            voice.play()
            val position = voice.finish()
            voices.remove(id, voice)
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

        /** What goes off by itself, which the phone's silent mode leaves alone too. */
        val ALARM: AudioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
    }
}

/**
 * One sound being played. A thread of its own runs [play] and then [finish], and gives Android no
 * more at a time than it has room for, so that whoever adds a long reply never waits for it.
 */
private class Voice(private val track: AudioTrack, private var volume: Float, private var paused: Boolean) {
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

    // Where the volume is on its way to, and how far it goes in a millisecond.
    private var goal = volume
    private var speed = 0.0

    // When the last step was, and where and when the playing last moved on.
    private var stepped = SystemClock.elapsedRealtime()
    private var reached = 0L
    private var moved = stepped

    init {
        track.setVolume(volume)
        if (!paused) track.play()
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
        if (pause != null && pause != paused) {
            paused = pause
            if (pause) track.pause() else track.play()
        }
    }

    @Synchronized fun stop() {
        if (stopped || released) return
        stopped = true
        // At once, where the thread is a moment later.
        track.pause()
    }

    fun play() {
        while (step()) Thread.sleep(10)
    }

    /** Gives Android back what played it, and says how much was played, in samples at 48 kHz. */
    @Synchronized fun finish(): Long {
        val position = min(head(), added) * Protocol.SAMPLE_RATE / rate
        released = true
        track.release()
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
        if (paused || head != reached) {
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
            given += took / frame
            taken += took
            if (taken == piece.size) {
                pieces.removeFirst()
                taken = 0
            }
        }
        return true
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
