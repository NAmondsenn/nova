package nova.phone.alarms

import android.app.AlarmManager
import android.app.ForegroundServiceStartNotAllowedException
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
import android.text.format.DateFormat
import nova.phone.NovaApp
import nova.phone.R
import nova.phone.screen.showApp
import java.util.Date

private const val GONE_OFF = "nova.phone.GONE_OFF"
private const val STOP = "nova.phone.STOP"

private const val CHANNEL = "alarms"

// The notifications' numbers.
private const val RINGING = 1
private const val MISSED = 2

/**
 * Longer than one can last, so that the phone goes to sleep again whatever goes wrong: the brain gives
 * an alarm up after a quarter of an hour, and a conversation may hold each round of it back for a minute.
 */
private const val AWAKE_LIMIT = 30 * 60_000L

/**
 * Keeps the app going and the phone awake from when a timer comes due until the [Ringer] has nothing
 * left to do, whether the brain rings it or the phone, and shows what rings, with a way to stop it. The
 * Ringer decides everything, and is told from here that the phone's alarm has gone off.
 */
class RingService : Service() {
    private val nova get() = application as NovaApp

    // The number of the last start, so that stopping can't undo one which is on its way.
    private var started = 0

    // What rings, as the notification has it, or null while it says that the brain is being looked for.
    private var shown: String? = null

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        nova.onRing = { mainExecutor.execute { show() } }
    }

    /** [intent] is null if Android had ended the app and starts it again, for a ring to carry on. */
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        started = startId
        nova.awake.acquire(AWAKE_LIMIT)
        shown = whatRings()
        // First, and at every start, or Android ends the app.
        try {
            startForeground(RINGING, notification(shown), ServiceInfo.FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED)
        } catch (e: RuntimeException) {
            // Android can refuse it when it has started this again itself, with the app in the background, and
            // that would end the app. The Ringer isn't told, so the alarm it has set still goes off and starts
            // this anew, which is allowed: within seconds for a ring which was cut short with the app, and
            // within a minute for one which goes on.
            stopSelf(startId)
            return START_NOT_STICKY
        }
        nova.ringer.goneOff()
        show()
        return START_STICKY
    }

    override fun onDestroy() {
        nova.onRing = {}
        nova.awake.release()
    }

    private fun whatRings() = when (nova.ringer.state) {
        RingState.ALARM, RingState.BRAINS_ALARM -> "Alarm"
        RingState.TIMER, RingState.BRAINS_TIMER -> "Timer"
        RingState.WAITING, RingState.TELLING, RingState.NOTHING -> null
    }

    private fun show() {
        when (nova.ringer.state) {
            RingState.NOTHING -> stopSelf(started)
            RingState.TELLING -> stopForeground(STOP_FOREGROUND_REMOVE)
            // Only as it changes, as Android brings it up over the screen each time.
            else -> {
                val rings = whatRings()
                if (rings != shown) post(this, RINGING, notification(rings))
                shown = rings
            }
        }
    }

    private fun notification(rings: String?): Notification {
        if (rings == null) {
            return Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
                .setContentTitle("Looking for Nova").setOnlyAlertOnce(true)
                // Android holds it back for about ten seconds, by when the brain rings or the phone does.
                .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED).build()
        }
        val stop = broadcast(this, STOP)
        return Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle(rings)
            .setContentIntent(showApp(this))
            .setCategory(Notification.CATEGORY_ALARM)
            // All of it over the lock screen, with its button.
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null as Icon?, "Stop", stop).build())
            // It can be swiped away all the same, which would leave a ring with nothing to stop it.
            .setDeleteIntent(stop).build()
    }
}

/**
 * Hears that the phone's alarm has gone off, that "Stop" was pressed, and what loses the phone's alarm
 * or changes which is next: the phone restarted, the app updated or the clock put right.
 *
 * Android tells of a restart twice: as the phone has started, so that it rings before anyone has unlocked it,
 * and after the first unlock. By then something may ring already, to which setting the alarm again does nothing.
 */
class RingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ringer = (context.applicationContext as NovaApp).ringer
        // What has come due starts the service, as setting the alarm for the past does.
        if (intent.action == STOP) ringer.dismiss() else ringer.set()
    }
}

/** Sets the phone's one alarm for [at], or for never. For a time which has come, the service starts right away. */
fun wakeAt(context: Context, at: Long?) {
    val alarms = context.getSystemService(AlarmManager::class.java)
    val goneOff = broadcast(context, GONE_OFF)
    if (at == null) {
        alarms.cancel(goneOff)
        return
    }
    // Then too, as the service may not be allowed to start: this goes off five seconds later, and allows it.
    alarms.setAlarmClock(AlarmManager.AlarmClockInfo(at, showApp(context)), goneOff)
    if (at > System.currentTimeMillis() + EARLY) return
    try {
        context.startForegroundService(Intent(context, RingService::class.java))
    } catch (e: ForegroundServiceStartNotAllowedException) {
        return
    }
    // Until the service has begun, as the phone may sleep again the moment its alarm has been heard.
    (context.applicationContext as NovaApp).awake.acquire(AWAKE_LIMIT)
}

/** One notification kind for all of this. It makes no sound, as the ring is Nova's own. */
fun makeChannel(context: Context) {
    // High enough to come up over whatever is on the screen, a phone call included.
    val channel = NotificationChannel(CHANNEL, "Timers and alarms", NotificationManager.IMPORTANCE_HIGH)
    channel.setSound(null, null)
    context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
}

/** Says that one ran out in a phone call, where it makes no sound. It stays until it is tapped or swiped away. */
fun showMissed(context: Context, alarm: Alarm) {
    val time = DateFormat.getTimeFormat(context).format(Date(alarm.due))
    val what = if (alarm.kind == "alarm") "An alarm" else "A timer"
    post(context, MISSED, Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.star)
        .setContentTitle("$what went off at $time").setContentText("Nova is silent during calls.")
        .setContentIntent(showApp(context)).setAutoCancel(true)
        .setCategory(Notification.CATEGORY_ALARM).setVisibility(Notification.VISIBILITY_PUBLIC).build(), alarm.id)
}

private fun post(context: Context, number: Int, notification: Notification, tag: String? = null) =
    context.getSystemService(NotificationManager::class.java).notify(tag, number, notification)

private fun broadcast(context: Context, action: String): PendingIntent {
    val intent = Intent(action, null, context, RingReceiver::class.java)
    return PendingIntent.getBroadcast(context, 0, intent, PendingIntent.FLAG_IMMUTABLE)
}
