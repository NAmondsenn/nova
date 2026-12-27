package nova.phone.wake

import android.content.Context
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import nova.phone.talk.openMicrophone

/** Two seconds of the sound, in bytes. */
private const val BUFFER = 64_000

// In milliseconds: the least which is waited for more sound, as it comes in bits of about this, and how long
// a microphone may give nothing before it is taken to have failed.
private const val LEAST_WAIT = 10L
private const val NO_SOUND = 1000L

/**
 * Fills [into] by [read], which puts what sound there is at a place in it, no more than so many samples, and
 * gives how many that was, or less than none for a fault. False if there is one, or no sound for a second.
 *
 * It asks for what there is and does the waiting itself, by [rest], as Android's own read waits for ever for
 * a microphone which gives nothing. Each wait is for as long as the missing sound takes, so there is hardly
 * more than one for each chunk.
 */
internal fun fill(into: ShortArray, read: (Int, Int) -> Int, rest: (Long) -> Unit): Boolean {
    var filled = 0
    var waited = 0L
    while (true) {
        val got = read(filled, into.size - filled)
        if (got < 0) return false
        filled += got
        if (filled == into.size) return true
        if (got > 0) waited = 0
        if (waited >= NO_SOUND) return false
        // There are 16 samples in a millisecond.
        val wait = maxOf(LEAST_WAIT, (into.size - filled) / 16L)
        rest(wait)
        waited += wait
    }
}

/** The phone's own microphone, for as long as a drive lasts. */
class PhoneSource(private val context: Context) : Source {
    private val audio = context.getSystemService(AudioManager::class.java)
    private var recorder: AudioRecord? = null

    @Volatile override var silenced = false
        private set

    private val silence = object : AudioManager.AudioRecordingCallback() {
        override fun onRecordingConfigChanged(configs: List<AudioRecordingConfiguration>) {
            silenced = configs.any { it.isClientSilenced }
        }
    }

    override fun open(): Boolean {
        silenced = false
        recorder = openMicrophone(audio, BUFFER) { it.registerAudioRecordingCallback(context.mainExecutor, silence) }
        return recorder != null
    }

    override fun read(into: ShortArray): Boolean {
        val from = recorder ?: return false
        return fill(into, { at, size -> from.read(into, at, size, AudioRecord.READ_NON_BLOCKING) }, Thread::sleep)
    }

    override fun close() {
        val open = recorder ?: return
        recorder = null
        open.unregisterAudioRecordingCallback(silence)
        open.release()
    }
}
