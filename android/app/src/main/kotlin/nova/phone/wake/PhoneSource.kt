package nova.phone.wake

import android.content.Context
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import nova.phone.talk.openMicrophone

/** Two seconds of the sound, in bytes. */
private const val BUFFER = 64_000

internal fun fill(into: ShortArray, read: (Int, Int) -> Int, rest: (Long) -> Unit): Boolean {
    var filled = 0
    while (filled < into.size) {
        val read = read(filled, into.size - filled)
        if (read <= 0) return false
        filled += read
    }
    return true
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
        return fill(into, { at, size -> from.read(into, at, size) }, Thread::sleep)
    }

    override fun close() {
        val open = recorder ?: return
        recorder = null
        open.unregisterAudioRecordingCallback(silence)
        open.release()
    }
}
