package nova.phone

import android.Manifest
import android.app.Activity
import android.app.Application
import android.app.ForegroundServiceStartNotAllowedException
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.SystemClock
import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.Ringer
import nova.phone.alarms.makeChannel
import nova.phone.alarms.showMissed
import nova.phone.alarms.wakeAt
import nova.phone.link.Hello
import nova.phone.link.Link
import nova.phone.link.dial
import nova.phone.link.watchNetwork
import nova.phone.talk.PhoneEar
import nova.phone.talk.PhoneMouth
import nova.phone.talk.PhoneRoom
import nova.phone.talk.Talk
import nova.phone.talk.TalkService
import nova.phone.talk.makeTalkChannel
import java.io.File

/** The app itself, which Android starts before any part of it, and also when only an alarm has gone off. */
class NovaApp : Application() {
    lateinit var switchboard: Switchboard
        private set
    lateinit var ringer: Ringer
        private set
    private lateinit var accounts: Accounts

    /** Called when the Ringer's state has changed, from any thread, for its service. It mustn't wait for anything. */
    @Volatile var onRing: () -> Unit = {}

    /** Called when the talk is over, on Talk's thread, for its service. */
    @Volatile var onTalkOver: () -> Unit = {}

    /** Keeps the phone from sleeping while something rings, or is about to. */
    val awake: PowerManager.WakeLock by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:ring")
            .apply { setReferenceCounted(false) }
    }

    override fun onCreate() {
        super.onCreate()
        makeChannel(this)
        makeTalkChannel(this)
        accounts = Accounts(File(filesDir, "account.json"), ::phoneKey)
        // The Switchboard says what runs on each of these.
        val own = worker("switchboard")
        val sender = worker("sender")
        val app = packageManager.getPackageInfo(packageName, 0).longVersionCode.toInt()
        switchboard = Switchboard(
            // It never says that it stopped without being asked to, as Android ends apps all the time.
            makeLine = { account, onMessage, onState ->
                Link({ dial(account.address) }, Hello(account.name, Build.MODEL, app), account.password, onMessage, onState)
            },
            running = SystemClock::elapsedRealtime, later = own, talkLater = worker("talk"), sender = { sender(0, it) },
            mayListen = { checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED },
            startService = ::startTalkService, stopService = { onTalkOver() },
        )
        ringer = Ringer(
            AlarmCopy(File(filesDir, "alarms.json"), System::currentTimeMillis),
            PhoneMouth(this), PhoneRoom(this, PhoneMouth.ALARM),
            now = System::currentTimeMillis, running = SystemClock::elapsedRealtime,
            later = worker("ringer"), wakeAt = { wakeAt(this, it) },
            linked = { switchboard.linked }, tell = switchboard::tell, wantLink = switchboard::wantLink,
            hushBrain = switchboard::hushBrain, onMissed = { showMissed(this, it) },
        )
        ringer.onBusy = switchboard::ringing
        ringer.onChanged = {
            onRing()
            switchboard.ringChanged()
        }
        val whereabouts = Whereabouts(switchboard::atHome)
        switchboard.ringer = ringer
        switchboard.whereabouts = whereabouts
        switchboard.talk = Talk(switchboard::send, PhoneEar(this), PhoneMouth(this), PhoneRoom(this), switchboard::onTalk,
            switchboard::face, switchboard::talking)
        // First of all on that thread, which can wait for Android's keystore.
        own(0) { switchboard.use(accounts.load()) }
        ringer.set()
        watchAddresses(this, whereabouts::moved)
        watchNetwork(this, switchboard::network)
        registerActivityLifecycleCallbacks(Fronts())
    }

    /**
     * Has the phone be the satellite this says, from now on. Throws if it can't be saved, and then nothing
     * has changed. Not for Android's main thread.
     */
    fun add(account: Account) {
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

    /** Runs things after so many milliseconds, one at a time on a thread of its own, and in order those which are due together. */
    private fun worker(name: String): (Long, () -> Unit) -> Unit {
        val thread = Handler(HandlerThread(name).apply { start() }.looper)
        return { wait, what -> thread.postDelayed(what, wait) }
    }

    /** Tells the Switchboard as the first of the app's screens can be seen, and once none can. */
    private inner class Fronts : ActivityLifecycleCallbacks {
        private var seen = 0

        // The next is started before the last is stopped, so that going from one to another isn't leaving.
        override fun onActivityStarted(activity: Activity) {
            if (seen++ == 0) switchboard.front(true)
        }

        override fun onActivityStopped(activity: Activity) {
            if (--seen == 0) switchboard.front(false)
        }

        override fun onActivityCreated(activity: Activity, saved: Bundle?) {}
        override fun onActivityResumed(activity: Activity) {}
        override fun onActivityPaused(activity: Activity) {}
        override fun onActivitySaveInstanceState(activity: Activity, saved: Bundle) {}
        override fun onActivityDestroyed(activity: Activity) {}
    }
}
