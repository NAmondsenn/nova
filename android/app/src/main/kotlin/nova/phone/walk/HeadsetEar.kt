package nova.phone.walk

import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.AudioPlaybackConfiguration
import android.os.Handler
import android.os.Looper
import nova.phone.talk.CallMode
import nova.phone.talk.Ear
import nova.phone.talk.PIECE

/**
 * The microphone of the user's headphones, as Android has it. While it is taken, all the phone plays comes through
 * them at the quality of a call, so nobody may have it for longer than he talks. [take], [letGo] and [back] are for
 * one thread, and the rest for any.
 */
interface Headset {
    /** Whether headphones with a microphone are connected. The user's car never is any. */
    val there: Boolean

    /** Has Android bring it. False if it won't, and then nothing is taken. */
    fun take(): Boolean

    /** Whether it has come, and hasn't gone since. */
    val here: Boolean

    /** How long after it is [here] it is sure to be heard, in milliseconds, of one which Android says is here at once. */
    val settles: Long get() = 0

    /** Gives all of it back, whether it came or not, and whatever has become of it. */
    fun letGo()

    /** Whether what is played goes to the headphones as music does again, after [letGo]. */
    val back: Boolean

    /** Called when [here] may have changed. It mustn't wait. */
    var onChanged: () -> Unit
}

/** How long it may take to come, in milliseconds. It is about one second. */
private const val COMES_BY = 5000L

/** How often a piece of silence is given meanwhile. The brain takes a recording which gives nothing for two seconds for over. */
private const val ALIVE = 1000L

/** How often it is looked whether the way of the music is back, and for how long at most. */
private const val LOOK = 100L
private const val BACK_BY = 3000L

/** How long after that something played is sure to be heard from its start, as the headphones change over too. */
private const val SETTLED = 500L

/**
 * Talk's ear on a walk with headphones on: their own microphone, as the phone is in a pocket. It is only taken as he is
 * to be heard, and let go of in [close], or once it needn't be [keep]t any more, as it spoils the sound of everything.
 *
 * It takes a second to come, and so does the music's sound to be back after it. For both of those times [onTurning]
 * has whatever is to be played wait. A headset which doesn't come, or which goes, is done without: [instead], the
 * phone's own microphone, has the recording then, and those after it for as long as it would have been kept.
 *
 * [microphone] is the headset's, to be opened only while it is [Headset.here]. It stays open for as long as the headset
 * is kept, and what it hears goes nowhere while there is no recording: Android gives the headset to others after six
 * seconds in which nobody hears or says anything through it.
 *
 * All of it is for Talk's thread, on which [later] runs something after so many milliseconds. Only [taken] and [holds]
 * may be asked from any other.
 */
internal class HeadsetEar(
    private val headset: Headset, private val microphone: Ear, private val instead: Ear, private val later: (Long, () -> Unit) -> Unit,
) : Ear {
    private enum class State { AWAY, COMING, HERE, GOING }

    @Volatile private var state = State.AWAY

    // What the waits of the state are known by, as only those of the last one count.
    private var mark = Any()

    // The recording which is open here, by which the microphone's own thread gives its pieces. The lock is held through
    // each, so that nothing is given once close has returned.
    private val lock = Any()
    private var onPiece: ((ByteArray) -> Unit)? = null

    // Whether the phone's own microphone has the recording.
    private var insteadOpen = false

    // Whether it was asked for while it was still going, and is to be taken again once it has.
    private var again = false
    private var kept = false

    // What onTurning was last given.
    private var turning = false

    // Whether it has failed him, and isn't tried again until it is no longer to be kept.
    private var without = false

    /** Whether it is taken, or on its way: what is played now is played as a call is. */
    val taken get() = state == State.COMING || state == State.HERE

    /** Whether it is that, or the music's own way isn't back yet. Android's list of what is connected may lack the headphones. */
    val holds get() = state != State.AWAY

    override var onTurning: (Boolean) -> Unit = {}

    /** Called when it no longer [holds]. */
    @Volatile var onOver: () -> Unit = {}

    init {
        headset.onChanged = { later(0) { changed() } }
    }

    override fun fetch() {
        when {
            without || taken -> {}
            // Taken now, its going could be mistaken for the next one's.
            state == State.GOING -> again = true
            headset.there -> take()
        }
    }

    override fun open(onPiece: (ByteArray) -> Unit): Boolean {
        fetch()
        if (!taken && !again) {
            insteadOpen = instead.open(onPiece)
            return insteadOpen
        }
        synchronized(lock) { this.onPiece = onPiece }
        stayAlive(onPiece)
        return true
    }

    override fun close() {
        end()
        if (!kept) leave()
    }

    override fun keep(on: Boolean) {
        kept = on
        // A recording which isn't a conversation's has it until its own end.
        if (!on && !recording()) leave()
    }

    /** Lets go of it, whatever it is wanted for. */
    fun leave() {
        end()
        kept = false
        without = false
        again = false
        if (taken) letGo()
    }

    private fun recording() = insteadOpen || synchronized(lock) { onPiece != null }

    private fun end() {
        synchronized(lock) { onPiece = null }
        if (insteadOpen) {
            insteadOpen = false
            instead.close()
        }
    }

    private fun take() {
        if (!headset.take()) {
            doWithout()
            return
        }
        turn(State.COMING)
        if (headset.here) {
            come()
            return
        }
        val now = mark
        later(COMES_BY) { if (mark === now) doWithout() }
    }

    private fun changed() {
        if (state == State.COMING && headset.here) come()
        // Switched off, or a call has taken it.
        if (state == State.HERE && !headset.here) doWithout()
    }

    private fun come() {
        // The microphone first, so that he is heard from the sound on which tells him to speak.
        if (microphone.open { piece -> synchronized(lock) { onPiece?.invoke(piece) } }) turn(State.HERE) else doWithout()
    }

    private fun doWithout() {
        without = true
        again = false
        val current = synchronized(lock) { onPiece.also { onPiece = null } }
        // All of this one is over before the other microphone opens.
        if (taken) letGo()
        if (current != null) insteadOpen = instead.open(current)
        tellTurning()
    }

    private fun letGo() {
        try {
            microphone.close()
        } finally {
            // Whatever is wrong with that, or every app would sound as if from a telephone until the phone restarts.
            headset.letGo()
        }
        turn(State.GOING)
        lookBack(BACK_BY)
    }

    private fun lookBack(left: Long) {
        val now = mark
        later(LOOK) {
            when {
                mark !== now -> {}
                headset.back -> later(SETTLED) { if (mark === now) over() }
                left > LOOK -> lookBack(left - LOOK)
                else -> over()
            }
        }
    }

    private fun over() {
        turn(State.AWAY)
        onOver()
        if (!again) return
        again = false
        if (headset.there) take() else doWithout()
    }

    private fun turn(to: State) {
        state = to
        mark = Any()
        tellTurning()
    }

    private fun tellTurning() {
        // Between its going and its coming again there is no moment in which anything could be played.
        val now = state == State.COMING || state == State.GOING || again
        if (now == turning) return
        turning = now
        onTurning(now)
    }

    /** Has the recording go on at the brain until there is something to hear. It counts what it is given, so this is next to nothing. */
    private fun stayAlive(on: (ByteArray) -> Unit) {
        later(ALIVE) {
            if (state != State.HERE && synchronized(lock) { onPiece === on }) {
                on(ByteArray(PIECE))
                stayAlive(on)
            }
        }
    }
}

/** Android's types of a headset with a microphone, the best first. Over Bluetooth the usual kind is its second one, for calls. */
private val KINDS = listOf(AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_WIRED_HEADSET,
    AudioDeviceInfo.TYPE_USB_HEADSET)

/**
 * Android's own way to one, as for a call: a phone mode, which [mode] is told of so that nobody takes it for one, and a
 * device to talk through. Both are this app's wish alone, which Android forgets if the app ends, and a call has its own.
 * So taking them back changes nothing of a call's. Which device is a headset, and not the user's car, [room] says.
 */
class PhoneHeadset(
    context: Context, private val mode: CallMode, private val isUsers: (AudioDeviceInfo) -> Boolean, private val throughHeadphones: () -> Boolean,
) : Headset {
    private val audio = context.getSystemService(AudioManager::class.java)
    private val main = Handler(Looper.getMainLooper())

    // The type of the one which is taken, or null, and whether the two below are with Android.
    @Volatile private var wanted: Int? = null
    private var told = false

    @Volatile override var here = false
        private set
    @Volatile override var onChanged: () -> Unit = {}

    /** Called on Android's main thread as another app's call may have begun while this has the phone's mode, of which that says nothing. */
    @Volatile var onCall: () -> Unit = {}

    private val route = AudioManager.OnCommunicationDeviceChangedListener { device ->
        here = device != null && device.type == wanted
        onChanged()
    }

    private val playing = object : AudioManager.AudioPlaybackCallback() {
        override fun onPlaybackConfigChanged(configs: List<AudioPlaybackConfiguration>) = onCall()
    }

    override val there get() = headset() != null

    private fun headset() = audio.availableCommunicationDevices.filter { it.type in KINDS && isUsers(it) }
        .minByOrNull { KINDS.indexOf(it.type) }

    override fun take(): Boolean {
        val device = headset() ?: return false
        try {
            // First, as whoever hears of the mode asks at once whether it is a call.
            mode.taken()
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            wanted = device.type
            // Then no change is coming, and waiting for one would look like a slow headset.
            here = audio.communicationDevice?.type == device.type
            told = true
            audio.addOnCommunicationDeviceChangedListener({ it.run() }, route)
            audio.registerAudioPlaybackCallback(playing, main)
            if (audio.setCommunicationDevice(device)) return true
        } catch (e: RuntimeException) {
            // Gone in this very moment, say, or a phone which won't have it.
        }
        letGo()
        return false
    }

    override fun letGo() {
        wanted = null
        here = false
        try {
            if (told) {
                told = false
                audio.unregisterAudioPlaybackCallback(playing)
                audio.removeOnCommunicationDeviceChangedListener(route)
            }
        } catch (e: RuntimeException) {
            // It never was with Android, as the taking failed before that.
        } finally {
            // Whatever went wrong, as every other app would sound as if from a telephone.
            try {
                audio.clearCommunicationDevice()
            } finally {
                audio.mode = AudioManager.MODE_NORMAL
                mode.given()
            }
        }
    }

    override val back get() = audio.communicationDevice?.type != AudioDeviceInfo.TYPE_BLUETOOTH_SCO && throughHeadphones()
}
