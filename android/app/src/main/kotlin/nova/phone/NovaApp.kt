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
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.SystemClock
import android.os.UserManager
import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.makeChannels
import nova.phone.alarms.showMissed
import nova.phone.alarms.wakeAt
import nova.phone.link.Hello
import nova.phone.link.Link
import nova.phone.link.dial
import nova.phone.link.watchNetwork
import nova.phone.screen.RingActivity
import nova.phone.talk.PhoneEar
import nova.phone.talk.PhoneMouth
import nova.phone.talk.PhoneRoom
import nova.phone.talk.TalkService
import nova.phone.talk.makeTalkChannel
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList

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
    private lateinit var accounts: Accounts

    /** Each is called when the Ringer's state has changed, from any thread, for its service and its screen. None may wait. */
    val onRing = CopyOnWriteArrayList<() -> Unit>()

    /** Called when the talk is over, on Talk's thread, for its service. */
    @Volatile var onTalkOver: () -> Unit = {}

    /** Keeps the phone from sleeping while something rings, or is about to. */
    val awake: PowerManager.WakeLock by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:ring")
            .apply { setReferenceCounted(false) }
    }

    override fun onCreate() {
        super.onCreate()
        makeChannels(this)
        makeTalkChannel(this)
        val user = getSystemService(UserManager::class.java)
        accounts = Accounts(File(filesDir, "account.json"), { user.isUserUnlocked }, ::phoneKey)
        // The Switchboard says what runs on each of these.
        val sender = worker("sender")
        val app = packageManager.getPackageInfo(packageName, 0).longVersionCode.toInt()
        switchboard = Switchboard(
            // It never says that it stopped without being asked to, as Android ends apps all the time.
            makeLine = { account, onMessage, onState ->
                Link({ dial(account.address) }, Hello(account.name, Build.MODEL, app), account.password, onMessage, onState)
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
        switchboard.join(PhoneEar(this), PhoneMouth(this), PhoneRoom(this),
            // Where it can be read before the first unlock, for what rings then. Nothing else is kept there.
            AlarmCopy(File(createDeviceProtectedStorageContext().filesDir, "alarms.json"), System::currentTimeMillis),
            PhoneMouth(this), PhoneRoom(this, PhoneMouth.ALARM), now = System::currentTimeMillis,
            ringerLater = worker("ringer"), wakeAt = { wakeAt(this, it) }, onMissed = { showMissed(this, it) },
            onRing = { for (each in onRing) each() })
        ringer.set()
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
     */
    private inner class Fronts : ActivityLifecycleCallbacks {
        private var seen = 0

        // The next is started before the last is stopped, so that going from one to another isn't leaving.
        override fun onActivityStarted(activity: Activity) {
            if (activity !is RingActivity && seen++ == 0) switchboard.front(true)
        }

        override fun onActivityStopped(activity: Activity) {
            if (activity !is RingActivity && --seen == 0) switchboard.front(false)
        }

        override fun onActivityCreated(activity: Activity, saved: Bundle?) {}
        override fun onActivityResumed(activity: Activity) {}
        override fun onActivityPaused(activity: Activity) {}
        override fun onActivitySaveInstanceState(activity: Activity, saved: Bundle) {}
        override fun onActivityDestroyed(activity: Activity) {}
    }
}
