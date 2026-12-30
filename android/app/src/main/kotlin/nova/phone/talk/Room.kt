package nova.phone.talk

import android.annotation.SuppressLint
import android.bluetooth.BluetoothClass
import android.bluetooth.BluetoothManager
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.AudioPlaybackConfiguration
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.VibratorManager

/**
 * In milliseconds: none of it, then on and off in turn. Two buzzes, as one is what a message does,
 * and after two seconds the same two again, for whoever missed the first in the middle of talking.
 */
private val BUZZ = longArrayOf(0, 400, 200, 400, 2000, 400, 200, 400)

/** The rest of the phone's sound: its calls, what it plays through, and the other apps. */
interface Room {
    /**
     * Whether a call is going on, another app's included, or is ringing aloud. One which rings on
     * vibrate or silent isn't noticed until it is answered.
     */
    val inCall: Boolean

    /** Whether what Nova says goes to the user's ears alone, so that the microphone can't hear it. */
    val headphones: Boolean

    /** Whether another app gives a direction aloud now. It is only known while [watchMap] has asked for it. */
    val mapSpeaking: Boolean get() = false

    /** Whether to look out for that. */
    fun watchMap(on: Boolean) {}

    /**
     * Whether another app plays music or speech now, directions apart, by what Android says of all which plays. It is
     * only known while [watchOthers] has asked for it. A radio in the car which isn't the phone's own is never known.
     */
    val othersPlaying: Boolean get() = false

    /** Whether to look out for that. As [watchMap], it is always called on the same thread. */
    fun watchOthers(on: Boolean) {}

    /** Asks other apps to stop playing, if they aren't being asked already. */
    fun quietOthers()

    /** Lets them carry on. */
    fun letOthersPlay()

    /**
     * Has the phone buzz, for what goes off in a call: the user feels it, and nobody else in the call hears it.
     * Says false, and doesn't, while the phone still rings for the call, whose own buzz would hide this one.
     */
    fun buzz(): Boolean

    /** Ends what is left of it, as whatever it was for has been stopped. */
    fun endBuzz()

    /** Called when [inCall], [headphones], [mapSpeaking] or [othersPlaying] may have changed. */
    var onChanged: () -> Unit

    /**
     * Called while others are asked to be quiet: with true as one of them, such as the map, speaks
     * all the same, and with false once it has finished.
     */
    var onInterrupted: (Boolean) -> Unit

    /** Another app has taken the sound for good, and others are no longer asked to be quiet. */
    var onTaken: () -> Unit
}

/**
 * Whether a device which plays sound is headphones, from Android's type for it and, for Bluetooth,
 * the class the device gives itself. A car and a Bluetooth speaker have the same type as headphones,
 * and only the class tells them apart. One taken for headphones would have Nova cut in on its own voice.
 * Some cars give the class of headphones, so the one which the user says [isCar] never is, whatever it says.
 */
fun isHeadphones(type: Int, bluetoothClass: Int?, isCar: Boolean = false): Boolean = !isCar && when (type) {
    AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET,
    AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID -> true
    AudioDeviceInfo.TYPE_BLUETOOTH_A2DP -> bluetoothClass == BluetoothClass.Device.AUDIO_VIDEO_HEADPHONES ||
        bluetoothClass == BluetoothClass.Device.AUDIO_VIDEO_WEARABLE_HEADSET
    else -> false
}

/**
 * Whether another app plays music or speech, from the usage and the content type of each sound which plays now.
 * Android tells an app neither whose each is nor what, only those two. Nova's own voice is played as speech, so what
 * is called music or a film is never hers, and of the speech [own] are.
 */
internal fun othersPlay(sounds: List<Pair<Int, Int>>, own: Int): Boolean {
    // An app which says nothing of what it plays has the unknown one. Notifications, alarms and calls have their own.
    val media = sounds.filter { it.first == AudioAttributes.USAGE_MEDIA || it.first == AudioAttributes.USAGE_UNKNOWN }
    val likeNova = media.count { it == AudioAttributes.USAGE_MEDIA to AudioAttributes.CONTENT_TYPE_SPEECH }
    return media.size > likeNova || likeNova > own
}

/**
 * Whether a ring as loud as the media [volume] of at most [most] would be heard. Below a quarter it hardly is over a
 * car's engine, and it is an alarm then, with the volume of those.
 */
internal fun loudEnough(volume: Int, most: Int) = volume * 4 >= most

/**
 * Whether a device is a headset with a microphone which the user may talk to Nova through, as [isHeadphones] has it. What
 * Android calls a call's kind of Bluetooth is any which can hold one, so the class tells it from a car or a watch.
 */
internal fun isHeadset(type: Int, bluetoothClass: Int?, isCar: Boolean): Boolean = when (type) {
    AudioDeviceInfo.TYPE_BLUETOOTH_SCO -> isHeadphones(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, bluetoothClass, isCar)
    AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_BLE_HEADSET -> !isCar
    else -> false
}

/** How long after Nova has given the phone's mode back Android may still say that, in milliseconds. */
private const val MODE_LAGS = 2000L

/**
 * Whether the phone is in a call, by its [mode], which every kind of call has. While Nova has a headset's microphone she
 * has the mode of other apps' calls herself, from [taken] to [given], and must neither take that for a call nor miss one
 * which begins meanwhile: the mode stays as it is then. So she goes by [sounds] too, the usage and the content type of
 * all which plays now: with more of a call's than she [plays] herself there is one. [now] is any clock in milliseconds. All of it is for any thread.
 */
class CallMode(private val mode: () -> Int, private val sounds: () -> List<Pair<Int, Int>>, private val now: () -> Long) {
    @Volatile private var own = false
    @Volatile private var lags: Long? = null

    // How many sounds of Nova's own play as a call's do, and when those which no longer do ended. Guarded by the second.
    private var playing = 0
    private val ended = ArrayDeque<Long>()

    /** Nova begins a sound of her own which plays as a call's does, or has ended or paused one. She says the first before she does it. */
    fun plays(on: Boolean) {
        synchronized(ended) {
            playing += if (on) 1 else -1
            if (!on) ended.addLast(now())
        }
    }

    /** How many of all such sounds may be hers. Android goes on naming one for a moment after its end. */
    private fun hers() = synchronized(ended) {
        while (ended.isNotEmpty() && now() - ended.first() >= SETTLES) ended.removeFirst()
        playing + ended.size
    }

    /** Nova is about to ask for the mode. */
    fun taken() {
        own = true
        lags = null
    }

    /** Nova has given it back. */
    fun given() {
        if (own) lags = now() + MODE_LAGS
        own = false
    }

    val inCall: Boolean
        get() {
            when (mode()) {
                AudioManager.MODE_NORMAL -> {
                    // From here on it is a call's.
                    if (!own) lags = null
                    return false
                }
                AudioManager.MODE_IN_COMMUNICATION -> {}
                else -> return true
            }
            val mine = own || lags.let { it != null && now() < it }
            return !mine || sounds().count { it.first in CALLS } > hers()
        }

    companion object {
        /** How long after the end of a sound of Nova's Android may still name it, in milliseconds. */
        const val SETTLES = 1000L

        /** The usages of a call's sounds, and of Nova's own while she plays them in its way. */
        private val CALLS = setOf(AudioAttributes.USAGE_VOICE_COMMUNICATION, AudioAttributes.USAGE_VOICE_COMMUNICATION_SIGNALLING)
    }
}

/** The usage and the content type of each sound, as Android has them. */
private fun kindsOf(configs: List<AudioPlaybackConfiguration>) = configs.map { it.audioAttributes.usage to it.audioAttributes.contentType }

/** The phone's own, of which there is one for the whole app. */
fun callMode(context: Context): CallMode {
    val audio = context.getSystemService(AudioManager::class.java)
    return CallMode({ audio.mode }, { kindsOf(audio.activePlaybackConfigurations) }, SystemClock::elapsedRealtime)
}

/** How long after a change of what plays it is looked at again, in milliseconds - see [PhoneRoom.own]. */
private const val SETTLED = 500L

/**
 * The phone's own, for sound of these [attributes], where [mode] tells whether there is a call. It lasts as long as the
 * app does. Its calls back come on Android's main thread.
 */
class PhoneRoom(context: Context, private val mode: CallMode, private val attributes: AudioAttributes = PhoneMouth.VOICE) : Room {
    private val audio = context.getSystemService(AudioManager::class.java)
    private val bluetooth = context.getSystemService(BluetoothManager::class.java)?.adapter
    private val buzzer = context.getSystemService(VibratorManager::class.java).defaultVibrator
    private val main = Handler(Looper.getMainLooper())

    // What other apps are being asked to be quiet with.
    @Volatile private var held: AudioFocusRequest? = null

    /** The Bluetooth address of the user's car, as Android has it, or null for none. From any thread. */
    @Volatile var car: String? = null
        set(new) {
            field = new
            onChanged()
        }

    /**
     * How many of Nova's own sounds Android plays now as it does music. It may be ahead of what Android says of all
     * that plays, or behind it, so each change is looked at again once it has settled.
     */
    @Volatile var own: () -> Int = { 0 }

    /** Whether other apps are being asked to be quiet. */
    val holds get() = held != null

    /** Called when that has changed, and as it begins just before they are asked. It may come from any thread, and mustn't wait. */
    @Volatile var onHeld: () -> Unit = {}

    // Whether the map is watched for, and the other apps, and whether Android tells of what plays for either.
    @Volatile private var watchesMap = false
    @Volatile private var watchesOthers = false
    private var told = false

    // Which only Android's main thread sets.
    @Volatile override var mapSpeaking = false
        private set
    @Volatile override var othersPlaying = false
        private set

    private val again = Runnable { look(audio.activePlaybackConfigurations) }
    private val playing = object : AudioManager.AudioPlaybackCallback() {
        override fun onPlaybackConfigChanged(configs: List<AudioPlaybackConfiguration>) {
            look(configs)
            main.removeCallbacks(again)
            main.postDelayed(again, SETTLED)
        }
    }

    @Volatile override var onChanged: () -> Unit = {}
    @Volatile override var onInterrupted: (Boolean) -> Unit = {}
    @Volatile override var onTaken: () -> Unit = {}

    init {
        audio.addOnModeChangedListener(context.mainExecutor) { onChanged() }
        audio.registerAudioDeviceCallback(object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>?) = onChanged()
            override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>?) = onChanged()
        }, main)
    }

    // WhatsApp's calls and other apps' have a mode of their own, and so has a phone which rings aloud.
    // On vibrate or silent it has none, and seeing it ring would take the permission to look at the
    // phone's calls. It is done without, as answering it ends whatever Nova is doing.
    override val inCall get() = mode.inCall

    /**
     * Whether the headphones' microphone is taken, or their usual sound isn't back after that, from any thread. Android
     * may not list them meanwhile, or not as headphones, and they are there all the same.
     */
    @Volatile var headsetHeld: () -> Boolean = { false }

    override val headphones get() = headsetHeld() || throughHeadphones

    /** Whether what is played goes to headphones now, as music does. */
    val throughHeadphones: Boolean
        get() {
            val through = audio.getAudioDevicesForAttributes(attributes)
            return through.isNotEmpty() && through.all { isHeadphones(it.type, classOf(it), isCar = it.address == car) }
        }

    /** Whether a device is a headset which the user may talk through, and not his car. */
    fun isUsersHeadset(device: AudioDeviceInfo) = isHeadset(device.type, classOf(device), isCar = device.address == car)

    /** As which of Android's types the phone could play through the user's car now, whatever it does play through. */
    val carTypes get() = car.let { car -> if (car == null) emptySet() else outputs().filter { it.address == car }.map { it.type }.toSet() }

    /** Whether the phone could play through the device of that [address], whichever it is, such as his car with no drive. */
    fun reaches(address: String?) = address != null && outputs().any { it.address == address }

    /** Whether it could at all. */
    val carThere get() = carTypes.isNotEmpty()

    /** The same of any headphones. */
    val headphonesThere
        get() = headsetHeld() || outputs().any { isHeadphones(it.type, classOf(it), isCar = it.address == car) || isUsersHeadset(it) }

    private fun outputs() = audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)

    /**
     * Whether what is played as music now comes from the user's car, and from there alone, and is [loudEnough] for
     * a ring to be played so.
     */
    val playsInCar: Boolean
        get() {
            val through = audio.getAudioDevicesForAttributes(attributes)
            return through.isNotEmpty() && through.all { it.address == car } &&
                loudEnough(audio.getStreamVolume(AudioManager.STREAM_MUSIC), audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC))
        }

    override fun watchMap(on: Boolean) {
        if (on == watchesMap) return
        watchesMap = on
        watch()
    }

    override fun watchOthers(on: Boolean) {
        if (on == watchesOthers) return
        watchesOthers = on
        watch()
    }

    private fun watch() {
        val wanted = watchesMap || watchesOthers
        if (wanted != told) {
            told = wanted
            if (wanted) audio.registerAudioPlaybackCallback(playing, main) else audio.unregisterAudioPlaybackCallback(playing)
        }
        // Android only says the changes, so as it is now is looked at here, in its turn among those.
        main.post(again)
    }

    /** On Android's main thread alone, so that an older look never comes after a newer one. */
    private fun look(configs: List<AudioPlaybackConfiguration>) {
        val sounds = kindsOf(configs)
        // What was on its way as it was no longer watched for is of nothing which is waited for.
        val map = watchesMap && sounds.any { it.first == AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE }
        val others = watchesOthers && othersPlay(sounds, own())
        if (map == mapSpeaking && others == othersPlaying) return
        mapSpeaking = map
        othersPlaying = others
        onChanged()
    }

    override fun quietOthers() {
        if (held != null) return
        lateinit var request: AudioFocusRequest
        request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes)
            // Otherwise Android only turns Nova down while the map speaks, and says nothing of it.
            .setWillPauseWhenDucked(true)
            // Android says a call is over a moment before the call lets go of the sound, and until
            // then would refuse this for good: music would come back over a conversation. Like this
            // it is only put off, and held all the same.
            .setAcceptsDelayedFocusGain(true)
            .setOnAudioFocusChangeListener({ change -> changed(request, change) }, main)
            .build()
        // Before it is asked for, as it can be lost again before the answer has been looked at.
        held = request
        onHeld()
        if (audio.requestAudioFocus(request) == AudioManager.AUDIOFOCUS_REQUEST_FAILED) {
            held = null
            onHeld()
        }
    }

    override fun letOthersPlay() {
        val request = held ?: return
        held = null
        audio.abandonAudioFocusRequest(request)
        onHeld()
    }

    // As an alarm's, or Android keeps it from an app which isn't in front, and from a phone on silent.
    override fun buzz(): Boolean {
        if (audio.mode == AudioManager.MODE_RINGTONE) return false
        buzzer.vibrate(VibrationEffect.createWaveform(BUZZ, -1),
            VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        return true
    }

    override fun endBuzz() = buzzer.cancel()

    private fun changed(request: AudioFocusRequest, change: Int) {
        // Word of one which has been let go of since says nothing about the map.
        if (held !== request) return
        when (change) {
            AudioManager.AUDIOFOCUS_GAIN -> onInterrupted(false)
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT, AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> onInterrupted(true)
            AudioManager.AUDIOFOCUS_LOSS -> {
                held = null
                onHeld()
                onTaken()
            }
        }
    }

    /** The class a Bluetooth device gives itself, or null for one which can't be told, or isn't one. */
    @SuppressLint("MissingPermission")
    private fun classOf(device: AudioDeviceInfo): Int? = try {
        bluetooth?.bondedDevices?.firstOrNull { it.address == device.address }?.bluetoothClass?.deviceClass
    } catch (e: SecurityException) {
        // The user hasn't let the app look at Bluetooth devices, so none counts as headphones.
        null
    }
}
