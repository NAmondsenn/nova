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

/** Told by an ear which comes and goes, as a headset does, on the thread which has it open and close. */
interface Comings {
    /** It begins to come or to go, or with false it has. Whatever is played meanwhile may not be heard, so it has to wait. */
    fun turning(on: Boolean)

    /** The user pressed the button of his headphones while it was here. It is on its way out, and only stays with [Ear.fetch]. */
    fun pressed()

    /** It couldn't be had again for the recording which is open, and there is no other to go on with. */
    fun missing()
}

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

    /** Has it be there for a recording which is about to be opened, for one which takes a while to come. */
    fun fetch() {}

    /** Whether it is to stay there from one recording to the next, as through a conversation. */
    fun keep(on: Boolean) {}

    /** Has [who] told of its comings and goings, of which most ears have none. */
    fun follow(who: Comings) {}
}

/**
 * Talk's ear: the [phone]'s own microphone, what listens for the wake word while that does, or on a walk the [headset]'s,
 * which is the phone's by itself where there is none. Only one of them is ever open. All of it is for Talk's
 * thread, so that none can begin while another is being closed.
 */
internal class Ears(private val phone: Ear, private val listener: Listener?, private val headset: HeadsetEar? = null) : Ear {
    private var listening = false
    private var walking = false

    /** Has the wake word listened for, or no longer. It waits until that has begun or ended, and ends a recording. */
    fun listen(on: Boolean) {
        val listener = listener ?: return
        if (on == listening) return
        close()
        listening = on
        // In the car nothing is heard by the headphones, so nothing has to wait for them to change back.
        if (on) headset?.release()
        if (on) listener.start() else listener.stop()
    }

    /** Whether there is a walk. As one begins or ends that ends a recording, and lets go of the headset. */
    fun walk(on: Boolean) {
        if (on == walking) return
        close()
        headset?.leave()
        walking = on
    }

    // Which of them a recording is made with, but for the one which listens.
    private val usual get() = if (walking && headset != null) headset else phone

    override fun fetch() = usual.fetch()

    override fun keep(on: Boolean) = usual.keep(on)

    override fun follow(who: Comings) {
        headset?.follow(who)
    }

    override fun open(onPiece: (ByteArray) -> Unit) =
        if (listening) listener!!.openNow(onPiece) else usual.open(onPiece)

    /** False once it isn't listened for any more: the wake was the last thing heard. */
    override fun openWoken(onPiece: (ByteArray) -> Unit) = listening && listener!!.open(onPiece)

    override fun close() = if (listening) listener!!.close() else usual.close()
}

/** A tenth of a second, in bytes. */
internal const val PIECE = 3200

/**
 * Opens the phone's own microphone, for 16-bit mono sound at 16 kHz, and starts it, or gives null if it can't
 * be had. Android keeps [buffer] bytes for a reader which is late. [prepare] is called before it starts.
 *
 * With [headset] it is the one the phone talks through now, as in a call, which has to be a headset's by then. Android
 * takes Nova's phone mode away from her after six seconds without a microphone of this very kind.
 */
// Whether the user has allowed the microphone is the screen's to ask. Refused, build throws.
@SuppressLint("MissingPermission")
internal fun openMicrophone(audio: AudioManager, buffer: Int, headset: Boolean = false, prepare: (AudioRecord) -> Unit = {}): AudioRecord? {
    var made: AudioRecord? = null
    try {
        made = AudioRecord.Builder()
            .setAudioSource(if (headset) MediaRecorder.AudioSource.VOICE_COMMUNICATION else MediaRecorder.AudioSource.VOICE_RECOGNITION)
            .setAudioFormat(AudioFormat.Builder().setSampleRate(16_000)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
            .setBufferSizeInBytes(buffer)
            .build()
        // Otherwise never a headset's, which would have Bluetooth play everything at the quality of a call.
        if (!headset) made.setPreferredDevice(audio.getDevices(AudioManager.GET_DEVICES_INPUTS)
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

/**
 * The phone's own microphone, or as [openMicrophone] has it a [headset]'s. [open] and [close] are for one thread, and each
 * piece comes from another.
 */
class PhoneEar(context: Context, private val headset: Boolean = false) : Ear {
    private val audio = context.getSystemService(AudioManager::class.java)
    private var recorder: AudioRecord? = null
    private var reader: Thread? = null

    override fun open(onPiece: (ByteArray) -> Unit): Boolean {
        close()
        // A second of it, so none is lost while the phone is busy.
        val opened = openMicrophone(audio, 10 * PIECE, headset) ?: return false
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
