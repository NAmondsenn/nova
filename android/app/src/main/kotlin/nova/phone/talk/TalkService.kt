package nova.phone.talk

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.os.PowerManager
import nova.phone.Notice
import nova.phone.NovaApp
import nova.phone.R
import nova.phone.screen.RingActivity
import nova.phone.screen.showApp

private const val CHANNEL = "talking"

/** Longer than a talk is likely to last, so that the phone goes to sleep again whatever goes wrong. */
private const val AWAKE_LIMIT = 2 * 60 * 60_000L

/**
 * Lets a talk go on once the app is no longer in front, as when the phone is locked: Android only
 * leaves the microphone and the sound to such an app while it has a service of this kind. The
 * Switchboard has it started at a tap and says when it is over.
 *
 * It keeps the phone awake as well, which being such a service doesn't. Android does so itself while
 * it records or plays, but not in between, as Nova thinks and in a conversation's silences. Then the
 * phone could sleep, and neither the reply nor what the user says next would get through.
 */
class TalkService : Service() {
    private val nova get() = application as NovaApp

    private val awake by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:talk")
            .apply { setReferenceCounted(false) }
    }

    // The number of the last start, so that stopping can't undo one which is on its way.
    private var started = 0

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        nova.onTalkOver = { mainExecutor.execute { stopSelf(started) } }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        started = startId
        try {
            startForeground(Notice.TALKING.number, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            awake.acquire(AWAKE_LIMIT)
        } catch (e: RuntimeException) {
            // Locked in the instant after the tap, perhaps: which of two it throws depends on why. The
            // microphone would be open and hear nothing.
            nova.switchboard.quit()
        }
        // Perhaps it was over before this had begun, and nobody will say so again.
        if (!nova.switchboard.serving) stopSelf(startId)
        // The microphone can't be had again without a tap, so there is nothing to start it again for.
        return START_NOT_STICKY
    }

    /**
     * The user has swiped the app away, and takes it for closed: Nova mustn't go on listening then. It is the
     * same as Stop, so what rings goes on, by RingService, which Android leaves running and keeps the app for.
     *
     * Not so the ring's own screen, which Android takes away by itself once the user has gone from it to the
     * home screen. The talk it came up over goes on.
     */
    override fun onTaskRemoved(rootIntent: Intent?) {
        if (rootIntent?.component?.className != RingActivity::class.java.name) nova.switchboard.quit()
    }

    override fun onDestroy() {
        nova.onTalkOver = {}
        awake.release()
    }

    private fun notification(): Notification {
        val stop = PendingIntent.getBroadcast(this, 0, Intent(this, TalkReceiver::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle("Talking to Nova")
            .setContentIntent(showApp(this))
            // All of it over the lock screen, with its button, and at once.
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null as Icon?, "Stop", stop).build())
            // It can be swiped away all the same, which would leave a talk with nothing to show or stop it.
            .setDeleteIntent(stop).build()
    }
}

/** Hears that "Stop" was pressed. */
class TalkReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = (context.applicationContext as NovaApp).switchboard.quit()
}

/** A notification kind of its own, which makes no sound and doesn't come up over anything. */
fun makeTalkChannel(context: Context) = context.getSystemService(NotificationManager::class.java)
    .createNotificationChannel(NotificationChannel(CHANNEL, "While you talk to Nova", NotificationManager.IMPORTANCE_LOW))
