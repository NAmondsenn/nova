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
import nova.phone.Notice
import nova.phone.NovaApp
import nova.phone.R
import nova.phone.screen.showApp
import nova.phone.screen.showRing
import java.util.Date

private const val GONE_OFF = "nova.phone.GONE_OFF"
private const val STOP = "nova.phone.STOP"
private const val SNOOZE = "nova.phone.SNOOZE"

private const val CHANNEL = "alarms"
private const val LOOKING_CHANNEL = "looking"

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

    // The notification which keeps this in the foreground, or null while none does. A start is on its way
    // then, if anything has come due.
    private var held: Notice? = null

    private val changed = { mainExecutor.execute { show() } }

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        nova.onRing += changed
    }

    /** [intent] is null if Android had ended the app and starts it again, for a ring to carry on. */
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        started = startId
        nova.awake.acquire(AWAKE_LIMIT)
        // First, and at every start, or Android ends the app.
        try {
            hold(nova.ringer.state.rings)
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
        nova.onRing -= changed
        nova.awake.release()
    }

    private fun hold(rings: String?) {
        val notice = if (rings == null) Notice.LOOKING else Notice.RINGING
        // Android takes the one before away, if it was the other.
        startForeground(notice.number, notification(rings), ServiceInfo.FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED)
        held = notice
        shown = rings
    }

    private fun show() {
        when (nova.ringer.state) {
            RingState.NOTHING -> stopSelf(started)
            RingState.TELLING -> {
                stopForeground(STOP_FOREGROUND_REMOVE)
                held = null
            }
            // Only as it changes, as Android brings it up over the screen each time.
            else -> {
                val notice = held ?: return
                val rings = nova.ringer.state.rings
                if (rings == shown) return
                try {
                    hold(rings)
                } catch (e: RuntimeException) {
                    // Android may ask again whether an app in the background can have this. The notification
                    // which is there can always be changed, which is all but as good: its Stop comes up over
                    // the screen, only without the ring's own.
                    post(this, notice, notification(rings))
                    shown = rings
                }
            }
        }
    }

    private fun notification(rings: String?): Notification {
        if (rings == null) {
            return Notification.Builder(this, LOOKING_CHANNEL).setSmallIcon(R.drawable.star)
                .setContentTitle("Looking for Nova")
                // Android holds it back for about ten seconds, by when the brain rings or the phone does.
                .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED).build()
        }
        val stop = broadcast(this, STOP)
        return Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle(rings)
            .setContentIntent(showApp(this))
            .setCategory(Notification.CATEGORY_ALARM)
            // All of it over the lock screen, with its buttons, where the phone shows more there than an icon.
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            // The ring's own screen. While the phone is in use Android brings this up over the screen instead.
            .setFullScreenIntent(showRing(this), true)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null as Icon?, "Stop", stop).build())
            .addAction(Notification.Action.Builder(null as Icon?, "Snooze", broadcast(this, SNOOZE)).build())
            // It can be swiped away all the same, which would leave a ring with nothing to stop it.
            .setDeleteIntent(stop).build()
    }
}

/**
 * Hears that the phone's alarm has gone off, that "Stop" or "Snooze" was pressed, and what loses the phone's alarm
 * or changes which is next: the phone restarted, the app updated or the clock put right.
 *
 * Android tells of a restart twice: as the phone has started, so that it rings before anyone has unlocked it,
 * and after the first unlock. By then something may ring already, to which setting the alarm again does nothing.
 */
class RingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ringer = (context.applicationContext as NovaApp).ringer
        // What has come due starts the service, as setting the alarm for the past does.
        when (intent.action) {
            STOP -> ringer.dismiss()
            SNOOZE -> ringer.snooze()
            else -> ringer.set()
        }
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

/** The notification kinds of all this. They make no sound, as the ring is Nova's own. */
fun makeChannels(context: Context) {
    // High enough to come up over whatever is on the screen, a phone call included.
    val rings = NotificationChannel(CHANNEL, "Timers and alarms", NotificationManager.IMPORTANCE_HIGH)
    rings.setSound(null, null)
    // It can come between two rings, or in the middle of one whose link to the brain is lost, and only has to be there.
    val looking = NotificationChannel(LOOKING_CHANNEL, "Looking for Nova", NotificationManager.IMPORTANCE_LOW)
    context.getSystemService(NotificationManager::class.java).createNotificationChannels(listOf(rings, looking))
}

/** Says that one ran out in a phone call, where there is only a buzz as it goes off. It stays until it is tapped or swiped away. */
fun showMissed(context: Context, alarm: Alarm) {
    val time = DateFormat.getTimeFormat(context).format(Date(alarm.due))
    val what = if (alarm.kind == "alarm") "An alarm" else "A timer"
    post(context, Notice.MISSED, Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.star)
        .setContentTitle("$what went off at $time").setContentText("Nova only buzzes during calls.")
        .setContentIntent(showApp(context)).setAutoCancel(true)
        .setCategory(Notification.CATEGORY_ALARM).setVisibility(Notification.VISIBILITY_PUBLIC).build(), alarm.id)
}

private fun post(context: Context, notice: Notice, notification: Notification, tag: String? = null) =
    context.getSystemService(NotificationManager::class.java).notify(tag, notice.number, notification)

private fun broadcast(context: Context, action: String): PendingIntent {
    val intent = Intent(action, null, context, RingReceiver::class.java)
    return PendingIntent.getBroadcast(context, 0, intent, PendingIntent.FLAG_IMMUTABLE)
}
