package nova.phone.walk

import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.AudioPlaybackConfiguration
import android.os.Handler
import android.os.Looper
import nova.phone.talk.CallMode
import nova.phone.talk.Comings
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

/** How long the end of the walk may take to be seen, if the music's way wasn't back as the headphones have gone. */
private const val GONE_BY = 1000L

/**
 * Talk's ear on a walk with headphones on: their own microphone, as the phone is in a pocket. It is only taken as he is
 * to be heard, and let go of in [close], or once it needn't be [keep]t any more, as it spoils the sound of everything.
 *
 * It takes a second to come, and so does the music's sound to be back after it, and whatever is to be played waits for
 * both. A headset which doesn't come is done without: [instead], the phone's own microphone, has the recording then. Not
 * so in a conversation, nor for a recording which had the headset already: he would talk to a phone in his pocket. So
 * that is said to be missing. Each recording tries the headset anew.
 *
 * **His press on the headphones' button** doesn't come from Android as a press while the headset is taken. For Android
 * and for the headphones that is a call, so the button hangs up, and the headset goes. So a headset which goes by itself,
 * with the headphones still connected, is his press. A short fault of Bluetooth's can't be told from that.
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

    // Whether it is to be kept from one recording to the next, and whether it has been here for this one or since then.
    private var kept = false
    private var had = false

    // Whether it can't be had for this recording.
    private var without = false

    // Whether its going is still waited for though its time is over, and whether nobody is to wait for it any more.
    private var lingers = false
    private var released = false

    // What the last piece of silence which is still to be given is known by.
    private var living: Any? = null

    // Who is told, and what they were last told of its turning.
    private var follower: Comings? = null
    private var turning = false

    /** Whether it is taken, or on its way: what is played now is played as a call is. */
    val taken get() = state == State.COMING || state == State.HERE

    /** Whether it is that, or the music's own way isn't back yet. Android's list of what is connected may lack the headphones. */
    val holds get() = state != State.AWAY

    /** Called when it no longer [holds]. */
    @Volatile var onOver: () -> Unit = {}

    init {
        headset.onChanged = { later(0) { changed() } }
    }

    override fun follow(who: Comings) {
        follower = who
    }

    override fun fetch() {
        released = false
        when {
            // Nor while the phone's own microphone has a recording, as with headphones put in half way through a
            // conversation: the next one is theirs.
            without || taken || insteadOpen -> {}
            // Taken now, its going could be mistaken for the next one's.
            state == State.GOING -> again = true
            headset.there -> take()
        }
        tellTurning()
    }

    override fun open(onPiece: (ByteArray) -> Unit): Boolean {
        fetch()
        if (!taken && !again && !had && !(kept && without)) {
            insteadOpen = instead.open(onPiece)
            return insteadOpen
        }
        synchronized(lock) { this.onPiece = onPiece }
        // Whoever opens it has yet to be done with that.
        if (taken || again) stayAlive(onPiece) else later(0) { if (synchronized(lock) { this.onPiece === onPiece }) follower?.missing() }
        return true
    }

    override fun close() {
        end()
        without = false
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
        had = false
        without = false
        again = false
        if (taken) letGo()
        tellTurning()
    }

    /** Nothing has to wait for it any more, until it is next asked for. */
    fun release() {
        released = true
        tellTurning()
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
            fail()
            return
        }
        turn(State.COMING)
        val now = mark
        later(COMES_BY) { if (mark === now) fail() }
        if (headset.here) come()
    }

    private fun changed() {
        if (state == State.COMING && headset.here) come()
        if (state == State.HERE && !headset.here) goneByItself()
    }

    private fun come() {
        val now = mark
        val settles = headset.settles
        if (settles > 0) later(settles) { if (mark === now && headset.here) arrive() } else arrive()
    }

    private fun arrive() {
        // The microphone first, so that he is heard from the sound on which tells him to speak.
        if (!microphone.open { piece -> synchronized(lock) { onPiece?.invoke(piece) } }) return fail()
        had = true
        turn(State.HERE)
    }

    private fun goneByItself() {
        letGo()
        // One which goes on takes it again, and has something to live on until then.
        synchronized(lock) { onPiece }?.let(::stayAlive)
        if (headset.there) {
            follower?.pressed()
        } else {
            // Switched off, most likely, which ends the walk. Android may only have left them out for a moment.
            again = recording()
            tellTurning()
        }
    }

    /** It can't be had. */
    private fun fail() {
        without = true
        again = false
        val current = synchronized(lock) { onPiece }
        // All of this one is over before the other microphone opens.
        if (taken) letGo()
        if (current != null) {
            if (had || kept) {
                follower?.missing()
            } else {
                synchronized(lock) { onPiece = null }
                insteadOpen = instead.open(current)
            }
        }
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
                headset.back -> later(SETTLED) { if (mark === now) over(back = true) }
                left > LOOK -> lookBack(left - LOOK)
                else -> over(back = false)
            }
        }
    }

    private fun over(back: Boolean) {
        // They may have been switched off, and what Nova says would go on aloud from the phone until that is seen.
        lingers = !back
        turn(State.AWAY)
        onOver()
        if (lingers) {
            val now = mark
            later(GONE_BY) {
                if (mark === now) {
                    lingers = false
                    tellTurning()
                }
            }
        }
        if (!again) return
        again = false
        if (headset.there) take() else fail()
    }

    private fun turn(to: State) {
        state = to
        mark = Any()
        if (to != State.AWAY) lingers = false
        tellTurning()
    }

    private fun tellTurning() {
        // Between its going and its coming again there is no moment in which anything could be played.
        val now = !released && (state == State.COMING || state == State.GOING || again || lingers)
        if (now == turning) return
        turning = now
        follower?.turning(now)
    }

    /** Has the recording go on at the brain until there is something to hear. It counts what it is given, so this is next to nothing. */
    private fun stayAlive(on: (ByteArray) -> Unit) {
        // The last one may still be waiting, as after a press within a second of the opening.
        val now = Any()
        living = now
        later(ALIVE) {
            if (living === now && state != State.HERE && synchronized(lock) { onPiece === on }) {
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
 * So taking them back changes nothing of a call's. [isUsers] is whether a device is a headset of the user's and not his
 * car, and [throughHeadphones] whether music goes to headphones now.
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

    private val look = Runnable { onCall() }
    private val playing = object : AudioManager.AudioPlaybackCallback() {
        override fun onPlaybackConfigChanged(configs: List<AudioPlaybackConfiguration>) {
            onCall()
            // One which began just after a sound of Nova's own can only be told from that once it has settled.
            main.removeCallbacks(look)
            main.postDelayed(look, CallMode.SETTLES + LOOK)
        }
    }

    override val there get() = headset() != null

    // Of Bluetooth's usual kind Android says so once it can be heard. Of its low energy it does as soon as it is asked for.
    override val settles: Long get() = if (wanted == AudioDeviceInfo.TYPE_BLE_HEADSET) SETTLED else 0L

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
