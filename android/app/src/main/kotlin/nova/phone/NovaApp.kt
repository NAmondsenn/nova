package nova.phone

import android.app.Application
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.SystemClock
import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.Ringer
import nova.phone.alarms.makeChannel
import nova.phone.alarms.showMissed
import nova.phone.alarms.wakeAt
import nova.phone.talk.PhoneMouth
import nova.phone.talk.PhoneRoom
import java.io.File

/** The app itself, which Android starts before any part of it, and also when only an alarm has gone off. */
class NovaApp : Application() {
    lateinit var ringer: Ringer
        private set

    /** Keeps the phone from sleeping while something rings, or is about to. */
    val awake: PowerManager.WakeLock by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:ring")
            .apply { setReferenceCounted(false) }
    }

    override fun onCreate() {
        super.onCreate()
        makeChannel(this)
        val thread = Handler(HandlerThread("ringer").apply { start() }.looper)
        ringer = Ringer(
            AlarmCopy(File(filesDir, "alarms.json"), System::currentTimeMillis),
            PhoneMouth(this), PhoneRoom(this, PhoneMouth.ALARM),
            now = System::currentTimeMillis, running = SystemClock::elapsedRealtime,
            later = { wait, what -> thread.postDelayed(what, wait) }, wakeAt = { wakeAt(this, it) },
            // Nothing makes a link yet, so whatever comes due rings from here.
            linked = { false }, tell = { false }, wantLink = {}, hushBrain = {},
            onMissed = { showMissed(this, it) },
        )
        ringer.set()
    }
}
