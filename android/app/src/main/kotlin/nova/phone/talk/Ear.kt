package nova.phone.talk

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import kotlin.concurrent.thread

/** The microphone. */
interface Ear {
    /**
     * Opens it, and gives [onPiece] what it hears a tenth of a second at a time, as 16-bit mono
     * sound at 16 kHz, until [close]. False if the microphone can't be had.
     */
    fun open(onPiece: (ByteArray) -> Unit): Boolean

    /** Closes it, if it is open. Nothing more is given to onPiece once this has returned. */
    fun close()
}

/** A tenth of a second, in bytes. */
private const val PIECE = 3200

/** The phone's own microphone. [open] and [close] are for one thread, and each piece comes from another. */
class PhoneEar(context: Context) : Ear {
    private val audio = context.getSystemService(AudioManager::class.java)
    private var recorder: AudioRecord? = null
    private var reader: Thread? = null

    override fun open(onPiece: (ByteArray) -> Unit): Boolean {
        close()
        val opened = start() ?: return false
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

    // Whether the user has allowed the microphone is the screen's to ask. Refused, build throws.
    @SuppressLint("MissingPermission")
    private fun start(): AudioRecord? {
        var made: AudioRecord? = null
        try {
            made = AudioRecord.Builder()
                .setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(16_000)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                // A second of it, so none is lost while the phone is busy.
                .setBufferSizeInBytes(10 * PIECE)
                .build()
            // Never a headset's, which would have Bluetooth play everything at the quality of a call.
            made.setPreferredDevice(audio.getDevices(AudioManager.GET_DEVICES_INPUTS)
                .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC })
            made.startRecording()
            if (made.recordingState == AudioRecord.RECORDSTATE_RECORDING) return made
        } catch (e: RuntimeException) {
            // What Android throws where it isn't allowed, or can't be had: which of several depends on why.
        }
        made?.release()
        return null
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
