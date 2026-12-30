package nova.phone

import android.Manifest
import android.app.Activity
import android.app.Application
import android.app.ForegroundServiceStartNotAllowedException
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.input.InputManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.os.UserManager
import android.view.WindowManager
import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.makeChannels
import nova.phone.alarms.showMissed
import nova.phone.alarms.wakeAt
import nova.phone.calls.Caller
import nova.phone.calls.PhoneHandset
import nova.phone.calls.makeCallChannel
import nova.phone.drive.Cars
import nova.phone.drive.DriveService
import nova.phone.drive.Fingerprint
import nova.phone.drive.PhoneKeys
import nova.phone.drive.hideOver
import nova.phone.drive.makeDriveChannel
import nova.phone.drive.pairedDevices
import nova.phone.drive.watchPaired
import nova.phone.glow.Glowing
import nova.phone.glow.PhoneAround
import nova.phone.glow.PhonePane
import nova.phone.journeys.Locating
import nova.phone.journeys.Opener
import nova.phone.journeys.PhoneDesk
import nova.phone.journeys.PhoneFinder
import nova.phone.journeys.PhoneNames
import nova.phone.journeys.Placing
import nova.phone.journeys.dropped
import nova.phone.journeys.fresh
import nova.phone.journeys.makeJourneyChannel
import nova.phone.journeys.wayIn
import nova.phone.link.Hello
import nova.phone.link.Link
import nova.phone.link.dial
import nova.phone.link.watchNetwork
import nova.phone.music.PhonePlayers
import nova.phone.music.Player
import nova.phone.screen.DriveActivity
import nova.phone.screen.MainActivity
import nova.phone.screen.OverScreen
import nova.phone.screen.PressActivity
import nova.phone.screen.RingActivity
import nova.phone.screen.appScreen
import nova.phone.screen.askFingerprint
import nova.phone.screen.driveScreen
import nova.phone.talk.PhoneEar
import nova.phone.talk.PhoneMouth
import nova.phone.talk.PhoneRoom
import nova.phone.talk.TalkService
import nova.phone.talk.callMode
import nova.phone.talk.makeTalkChannel
import nova.phone.talk.text
import nova.phone.wake.Listener
import nova.phone.wake.Listening
import nova.phone.wake.PhoneSource
import nova.phone.wake.VoiceRemover
import nova.phone.walk.PhoneHeadset
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList

/**
 * How many screens of one kind can be seen, which Android's words of each starting and stopping come to. [changed] is told
 * as the first of them is there, and once none is.
 */
internal class Screens(private val changed: (Boolean) -> Unit) {
    private var shown = 0

    // The next is started before the last is stopped, so that going from one to another isn't leaving.
    fun started() {
        if (shown++ == 0) changed(true)
    }

    fun stopped() {
        if (--shown == 0) changed(false)
    }
}

/**
 * The app itself, which Android starts before any part of it, and also when only an alarm has gone off.
 *
 * That may be before the phone's first unlock since it was turned on. Until then nothing in [getFilesDir]
 * can be read or written, what is there looks as if it weren't, and only what rings runs. The unlock
 * doesn't start the app anew, so what the user opens after it is this same one.
 */
class NovaApp : Application() {
    lateinit var switchboard: Switchboard
        private set
    val ringer get() = switchboard.ringer

    /** Which has to know the user's car, by its Bluetooth address, while there is a drive. */
    lateinit var room: PhoneRoom
        private set
    private lateinit var accounts: Accounts

    /** The devices the phone is paired with, and which is the user's car. */
    lateinit var cars: Cars
        private set

    // What asks for a fingerprint, over whichever screen is in front.
    private val questions: OverScreen<Activity> = Handler(Looper.getMainLooper()).let { main ->
        OverScreen({ wait, what -> main.postDelayed(what, wait) }, ::askFingerprint)
    }

    /** Each is called when the Ringer's state has changed, from any thread, for its service and its screen. None may wait. */
    val onRing = CopyOnWriteArrayList<() -> Unit>()

    /** The same for the drive and all the driving screen and its service show of it, and for the user's car. */
    val onDrive = CopyOnWriteArrayList<() -> Unit>()

    /** Called when the talk is over, on Talk's thread, for its service. */
    @Volatile var onTalkOver: () -> Unit = {}

    /** Whether Android wouldn't have the last drive's service, until the next is started or the app is left. */
    @Volatile var driveRefused = false

    /** Whether the user's car is connected, with a drive or without. */
    val carConnected get() = room.reaches(cars.address())

    /** Whether the drive's service may read where the phone is, whichever app is in front. */
    @Volatile var driveReadsPlace = false

    /**
     * Whether Nova was to open a map app and could only leave it in a notification, for want of being allowed on top. It
     * is kept, as the app may be ended before he next opens it.
     */
    var wantsTop: Boolean
        get() = getSharedPreferences("journeys", MODE_PRIVATE).getBoolean("wants top", false)
        private set(yes) = getSharedPreferences("journeys", MODE_PRIVATE).edit().putBoolean("wants top", yes).apply()

    /** The same of music on the phone, which Nova was to see or begin and may not see. */
    var wantsPlayers: Boolean
        get() = getSharedPreferences("music", MODE_PRIVATE).getBoolean("wants access", false)
        private set(yes) = getSharedPreferences("music", MODE_PRIVATE).edit().putBoolean("wants access", yes).apply()

    // Whether one of the two screens which ask for a fingerprint is in front.
    @Volatile private var inFront = false

    // Whether any of the app's screens can be seen, and the first one while it is in front, which alone asks for the place.
    @Volatile private var seen = false
    @Volatile private var firstScreen: MainActivity? = null

    // Whether a ring's screen can be seen. This and the glow over other apps are for Android's main thread alone.
    private var ringing = false
    private lateinit var glowing: Glowing

    // Tells the brain where the phone is, on a thread of its own.
    private lateinit var locating: Locating
    private lateinit var journeys: (Long, () -> Unit) -> Unit

    // Calls a number for him, on the same thread.
    private lateinit var caller: Caller

    // The music on the phone, on a thread of its own as well.
    private lateinit var player: Player
    private lateinit var music: (Long, () -> Unit) -> Unit

    /** Keeps the phone from sleeping while something rings, or is about to. */
    val awake: PowerManager.WakeLock by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:ring")
            .apply { setReferenceCounted(false) }
    }

    override fun onCreate() {
        super.onCreate()
        makeChannels(this)
        makeTalkChannel(this)
        makeDriveChannel(this)
        makeJourneyChannel(this)
        makeCallChannel(this)
        val user = getSystemService(UserManager::class.java)
        accounts = Accounts(File(filesDir, "account.json"), { user.isUserUnlocked }, ::phoneKey)
        // The Switchboard says what runs on each of these.
        val sender = worker("sender")
        val app = packageManager.getPackageInfo(packageName, 0).longVersionCode.toInt()
        switchboard = Switchboard(
            // It never says that it stopped without being asked to, as Android ends apps all the time.
            makeLine = { account, onMessage, onState ->
                // On the switchboard's own thread, which the phase is changed on as well.
                val hello = Hello(account.name, Build.MODEL, app, drive = switchboard.drive.phase.how)
                Link({ dial(account.address) }, hello, account.password, onMessage, onState)
            },
            app = app, load = accounts::load, running = SystemClock::elapsedRealtime,
            later = worker("switchboard"), talkLater = worker("talk"), sender = { sender(0, it) },
            mayListen = { checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED },
            startService = ::startTalkService, stopService = { onTalkOver() },
        )
        // Before the account is first read, so that no unlock is missed between the two. Android only tells
        // this to an app which runs.
        registerReceiver(object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) = switchboard.unlocked()
        }, IntentFilter(Intent.ACTION_USER_UNLOCKED), Context.RECEIVER_NOT_EXPORTED)
        val voice = PhoneMouth(this)
        val bell = PhoneMouth(this)
        val mode = callMode(this)
        room = PhoneRoom(this, mode)
        val bellsRoom = PhoneRoom(this, mode, PhoneMouth.ALARM)
        val headset = PhoneHeadset(this, mode, room::isUsersHeadset, { room.throughHeadphones })
        headset.onCall = {
            room.onChanged()
            bellsRoom.onChanged()
        }
        room.headsetHeld = { switchboard.headsetHeld }
        room.own = { voice.asMusic + bell.asMusic }
        // Both, as the phone rings by itself with no link.
        for (mouth in listOf(voice, bell)) mouth.inCar = { switchboard.ringsInCar && room.playsInCar }
        voice.onHeadset = { switchboard.onHeadset }
        voice.onPlaysAsCall = mode::plays
        switchboard.join(PhoneEar(this), voice, room,
            // Where it can be read before the first unlock, for what rings then. Nothing else is kept there.
            AlarmCopy(File(createDeviceProtectedStorageContext().filesDir, "alarms.json"), System::currentTimeMillis),
            bell, bellsRoom, now = System::currentTimeMillis,
            ringerLater = worker("ringer"), wakeAt = { wakeAt(this, it) }, onMissed = { showMissed(this, it) },
            onRing = { for (each in onRing) each() }, listener = listener(voice, bell), files = filesDir,
            headset = headset, headsetsEar = PhoneEar(this, headset = true))
        ringer.set()
        joinDrives { user.isUserUnlocked }
        joinJourneys()
        joinCalls()
        joinMusic(bellsRoom)
        joinGlow()
        watchAddresses(this, switchboard.whereabouts::moved)
        watchNetwork(this, switchboard::network)
        registerActivityLifecycleCallbacks(Fronts())
    }

    /**
     * Has the phone be the satellite this says, from now on. Throws if it can't be saved, and then nothing
     * has changed. Not for Android's main thread.
     */
    @Synchronized fun add(account: Account) {
        accounts.save(account)
        switchboard.use(account)
    }

    /** Joins the drive to the phone: its Bluetooth, its key and its screens. */
    private fun joinDrives(unlocked: () -> Boolean) {
        val drive = switchboard.drive
        val work = worker("key")
        val fingerprint = Fingerprint(PhoneKeys(), questions, name = { switchboard.name }, sendKey = drive::key,
            work = { work(0, it) })
        drive.onChallenge = fingerprint::challenged
        drive.onNoKey = fingerprint::noKey
        drive.inFront = { inFront }
        cars = Cars(File(filesDir, "bluetooth.json"), unlocked, { pairedDevices(this) }, switchboard::tellPaired)
        val changed = { for (each in onDrive) each() }
        cars.onChanged = changed
        switchboard.onDrive = {
            fingerprint.drives(drive.phase.how)
            changed()
        }
        switchboard.onConnected = cars::connected
        switchboard.onCar = cars::picked
        watchPaired(this, cars::changed)
    }

    /** Joins what the brain asks of where the phone is, and of journeys to open, to Android's own of both. */
    private fun joinJourneys() {
        journeys = worker("journeys")
        val finder = PhoneFinder(this) { seen || driveReadsPlace }
        // Never on a drive, when he may be at the wheel. Nor over another screen, as the settings.
        locating = Locating(finder, journeys, mayAsk = { firstScreen != null && !switchboard.drive.on },
            ask = { firstScreen?.askForPlace() })
        val opener = Opener(PhoneDesk(this) { seen }, wantsTop = { wantsTop = true })
        // It was looked for a moment ago, for the journey's time, so there is a fresh one.
        val placing = Placing(PhoneNames(this), journeys, near = { if (finder.allowed && finder.now) finder.fresh() else null })
        switchboard.onSpeaks = { begins ->
            journeys(0) {
                placing.callOff(begins)
                caller.callOff(begins)
            }
        }
        switchboard.onJourney = { message, answer ->
            val id = message.fields.text("id")
            if (id != null) journeys(0) {
                if (message.type == "where") {
                    locating.where(id, message.fields.optBoolean("name")) { answer("here", it) }
                } else {
                    wayIn(message.fields)?.let { (app, way) ->
                        placing.place(way) { to ->
                            answer("journey_opened", mapOf("id" to id) + (if (to != null) opener.open(app, to) else dropped(app)))
                        }
                    }
                }
            }
        }
    }

    /** Joins the numbers the brain asks to have called, each once the user has said yes to it, to Android's own calling. */
    private fun joinCalls() {
        // As with the place.
        caller = Caller(PhoneHandset(this, front = { seen }, busy = { room.inCall }), journeys, System::currentTimeMillis,
            mayAsk = { firstScreen != null && !switchboard.drive.on }, ask = { firstScreen?.askForCalls() })
        switchboard.onCall = { message, answer ->
            val id = message.fields.text("id")
            if (id != null) journeys(0) { caller.take(message.fields) { answer("call_done", mapOf("id" to id, "did" to it)) } }
        }
    }

    /** Joins what the brain asks and says of the music on the phone to Android's own of that. */
    private fun joinMusic(bellsRoom: PhoneRoom) {
        music = worker("music")
        player = Player(PhonePlayers(this), music, SystemClock::elapsedRealtime,
            // As with the place, and he may be about to drive off.
            mayAsk = { firstScreen != null && !switchboard.drive.on && !carConnected },
            ask = {
                // Until he has answered.
                wantsPlayers = true
                firstScreen?.askForPlayers()
            },
            wants = { wantsPlayers = true }, onStarts = switchboard::startsMusic)
        switchboard.onPlayer = { message, answer -> music(0) { player.take(message, answer) } }
        switchboard.onLost = {
            music(0) { player.lost() }
            journeys(0) { caller.lost() }
        }
        // Either of the two pauses what plays.
        val held = {
            val voice = room.holds
            val on = voice || bellsRoom.holds
            music(0) { player.hold(on, rings = !voice) }
        }
        room.onHeld = held
        bellsRoom.onHeld = held
    }

    /** Joins what Nova does to the glow over other apps, which shows it while none of her own screens does. */
    private fun joinGlow() {
        val main = Handler(Looper.getMainLooper())
        val pane = PhonePane(this, getSystemService(WindowManager::class.java),
            getSystemService(InputManager::class.java).maximumObscuringOpacityForTouch) {
            switchboard.tapOver {
                // Which Android lets an app do from anywhere that may appear on top.
                startActivity((if (switchboard.drive.on) driveScreen(this) else appScreen(this)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
        glowing = Glowing(PhoneAround(this, front = { seen }, ringing = { ringing }), pane, SystemClock::elapsedRealtime,
            later = { wait, what -> main.postDelayed(what, wait) }, ask = switchboard::askGlow)
        switchboard.onGlow = { face -> main.post { glowing.say(face) } }
    }

    /** The user may have been to Android's page with the switch for what plays. */
    fun lookAtPlayers() = music(0) { player.look() }

    /** The user has said whether the app may read where the phone is. */
    fun placeAnswered() = journeys(0) { locating.answered() }

    /** The user has said whether the app may call. */
    fun callsAnswered() = journeys(0) { caller.answered() }

    /** Starts a drive, for which the app has to be in front. False if Android won't have its service, and there is none then. */
    fun startDrive(): Boolean {
        driveRefused = false
        try {
            startForegroundService(Intent(this, DriveService::class.java))
        } catch (e: ForegroundServiceStartNotAllowedException) {
            driveRefused = true
            return false
        }
        room.car = cars.address()
        val drive = switchboard.drive
        // Before the start, as only headphones which were there can end a walk by going.
        drive.headset(room.headphonesThere)
        // The service only looks at whether there is a drive after this.
        drive.start(carHere = room.carThere)
        hideOver(this)
        return true
    }

    /** What hears the wake word in the car, without what the phone itself plays meanwhile. */
    private fun listener(vararg mouths: PhoneMouth): Listener {
        val remover = VoiceRemover()
        val listening = Listening(PhoneSource(this), { switchboard.wakeWord() }, { switchboard.bar },
            { switchboard.woken(it) }, { switchboard.hears(it) }, cleaner = remover)
        // Only then, as what is played is copied for it.
        return object : Listener by listening {
            override fun start() {
                for (mouth in mouths) mouth.onPlayed = remover::played
                listening.start()
            }

            override fun stop() {
                listening.stop()
                for (mouth in mouths) mouth.onPlayed = null
            }
        }
    }

    /** False if Android won't have it, as the app is no longer in front. */
    private fun startTalkService() = try {
        startForegroundService(Intent(this, TalkService::class.java))
        true
    } catch (e: ForegroundServiceStartNotAllowedException) {
        false
    }

    /** Runs things after so many milliseconds, on a thread of its own, and those which are due together in their order. */
    private fun worker(name: String): (Long, () -> Unit) -> Unit {
        val thread = Handler(HandlerThread(name).apply { start() }.looper)
        return { wait, what -> thread.postDelayed(what, wait) }
    }

    /**
     * Tells the Switchboard as the first of the app's screens can be seen, and once none can. The ring's isn't
     * one of them: it comes by itself, with the phone locked, and what rings has the link for as long as it needs.
     * Nor is a press's, which nobody sees.
     */
    private inner class Fronts : ActivityLifecycleCallbacks {
        private val own = Screens { there ->
            seen = there
            glowing.changed()
            // He has seen it, and may be back tomorrow.
            if (!there) driveRefused = false
            switchboard.front(there)
        }
        private val rings = Screens { there ->
            ringing = there
            glowing.changed()
        }

        private fun screensOf(activity: Activity) = when (activity) {
            is RingActivity -> rings
            is PressActivity -> null
            else -> own
        }

        override fun onActivityStarted(activity: Activity) {
            screensOf(activity)?.started()
        }

        override fun onActivityStopped(activity: Activity) {
            screensOf(activity)?.stopped()
        }

        // Going from one to another, the last is paused before the next is resumed.
        override fun onActivityResumed(activity: Activity) {
            if (activity !is MainActivity && activity !is DriveActivity) return
            inFront = true
            firstScreen = activity as? MainActivity
            questions.front(activity)
        }

        override fun onActivityPaused(activity: Activity) {
            inFront = false
            firstScreen = null
            questions.front(null)
        }

        override fun onActivityCreated(activity: Activity, saved: Bundle?) {}
        override fun onActivitySaveInstanceState(activity: Activity, saved: Bundle) {}
        override fun onActivityDestroyed(activity: Activity) {}
    }
}
