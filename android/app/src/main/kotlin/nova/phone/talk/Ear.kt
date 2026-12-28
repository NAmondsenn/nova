package nova.phone.talk

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import nova.phone.wake.Listener
import nova.phone.walk.HeadsetEar
import kotlin.concurrent.thread

/** The microphone. */
interface Ear {
    /**
     * Opens it, and gives [onPiece] what it hears a tenth of a second at a time, as 16-bit mono
     * sound at 16 kHz, until [close]. False if the microphone can't be had.
     */
    fun open(onPiece: (ByteArray) -> Unit): Boolean

    /**
     * As [open], for the recording which the wake word heard last is to begin: with all which was heard since that,
     * by an ear which hears one.
     */
    fun openWoken(onPiece: (ByteArray) -> Unit): Boolean = open(onPiece)

    /** Closes it, if it is open. Nothing more is given to onPiece once this has returned. */
    fun close()
}

/**
 * Talk's ear: the [phone]'s own microphone, or what listens for the wake word while that does. Only one of the two is
 * ever open. All of it is for Talk's thread, so that neither can begin while the other is being closed.
 */
internal class Ears(private val phone: Ear, private val listener: Listener?, private val headset: HeadsetEar? = null) : Ear {
    /** Whether there is a walk. */
    fun walk(on: Boolean) {}

    private var listening = false

    /** Has the wake word listened for, or no longer. It waits until that has begun or ended, and ends a recording. */
    fun listen(on: Boolean) {
        val listener = listener ?: return
        if (on == listening) return
        close()
        listening = on
        if (on) listener.start() else listener.stop()
    }

    override fun open(onPiece: (ByteArray) -> Unit) =
        if (listening) listener!!.openNow(onPiece) else phone.open(onPiece)

    /** False once it isn't listened for any more: the wake was the last thing heard. */
    override fun openWoken(onPiece: (ByteArray) -> Unit) = listening && listener!!.open(onPiece)

    override fun close() = if (listening) listener!!.close() else phone.close()
}

/** A tenth of a second, in bytes. */
private const val PIECE = 3200

/**
 * Opens the phone's own microphone, for 16-bit mono sound at 16 kHz, and starts it, or gives null if it can't
 * be had. Android keeps [buffer] bytes for a reader which is late. [prepare] is called before it starts.
 */
// Whether the user has allowed the microphone is the screen's to ask. Refused, build throws.
@SuppressLint("MissingPermission")
internal fun openMicrophone(audio: AudioManager, buffer: Int, prepare: (AudioRecord) -> Unit = {}): AudioRecord? {
    var made: AudioRecord? = null
    try {
        made = AudioRecord.Builder()
            .setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
            .setAudioFormat(AudioFormat.Builder().setSampleRate(16_000)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
            .setBufferSizeInBytes(buffer)
            .build()
        // Never a headset's, which would have Bluetooth play everything at the quality of a call.
        made.setPreferredDevice(audio.getDevices(AudioManager.GET_DEVICES_INPUTS)
            .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC })
        prepare(made)
        made.startRecording()
        if (made.recordingState == AudioRecord.RECORDSTATE_RECORDING) return made
    } catch (e: RuntimeException) {
        // What Android throws where it isn't allowed, or can't be had: which of several depends on why.
    }
    made?.release()
    return null
}

/** The phone's own microphone. [open] and [close] are for one thread, and each piece comes from another. */
class PhoneEar(context: Context) : Ear {
    private val audio = context.getSystemService(AudioManager::class.java)
    private var recorder: AudioRecord? = null
    private var reader: Thread? = null

    override fun open(onPiece: (ByteArray) -> Unit): Boolean {
        close()
        // A second of it, so none is lost while the phone is busy.
        val opened = openMicrophone(audio, 10 * PIECE) ?: return false
        recorder = opened
        reader = thread(name = "ear") { read(opened, onPiece) }
        return true
    }

    override fun close() {
        val open = recorder ?: return
        recorder = null
        try {
            // Has the read which is waiting for sound return with what there is, and the next with nothing.
            open.stop()
            reader?.join()
        } finally {
            open.release()
        }
    }

    private fun read(from: AudioRecord, onPiece: (ByteArray) -> Unit) {
        while (true) {
            val piece = ByteArray(PIECE)
            var filled = 0
            while (filled < PIECE) {
                val read = from.read(piece, filled, PIECE - filled)
                // Closed, or the microphone has died, which is noticed by there being no more pieces.
                if (read <= 0) return
                filled += read
            }
            onPiece(piece)
        }
    }
}
