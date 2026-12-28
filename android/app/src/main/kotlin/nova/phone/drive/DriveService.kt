package nova.phone.drive

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import nova.phone.Notice
import nova.phone.NovaApp
import nova.phone.R
import nova.phone.Waiting
import nova.phone.journeys.locationAllowed
import nova.phone.screen.showApp
import nova.phone.screen.showDrive
import kotlin.math.max

private const val CHANNEL = "driving"
private const val OVER = "Hands-free is off"

/** Longer than any drive, in milliseconds, so that the phone goes to sleep again whatever goes wrong. */
private const val AWAKE_LIMIT = 12 * 60 * 60_000L

/** The same for what is said as a drive pauses or ends, which is given up after 20 seconds, and for a car which comes back. */
private const val AWAKE_A_MOMENT = 30_000L

/**
 * For how long the phone is kept awake from now on, in milliseconds, or 0 to let it sleep. It is while there is a drive to
 * hear or time, and not through a stop. As that begins the brain has yet to hear of it, or big things would only
 * be locked there once the phone wakes up again.
 */
internal fun awakeFor(phase: Phase, parting: Parting): Long = when {
    phase == Phase.CAR || phase == Phase.WALK -> AWAKE_LIMIT
    parting != Parting.NONE -> AWAKE_A_MOMENT
    else -> 0
}

/**
 * The kinds of service a drive may have, the best first: one which also reads where the phone is, for journeys, if the
 * user allows that. Android refuses a kind whose permission is missing.
 */
internal fun kindsOfDrive(location: Boolean): List<Int> {
    val microphone = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
    return if (location) listOf(microphone or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION, microphone) else listOf(microphone)
}

/**
 * Does [start] with the first of [kinds] which Android takes, and gives that one. A location it won't have after all, as
 * one which is allowed no more or switched off, must never cost him the drive. It throws only if none is taken.
 */
internal fun firstTaken(kinds: List<Int>, start: (Int) -> Unit): Int {
    for (kind in kinds.dropLast(1)) {
        try {
            start(kind)
            return kind
        } catch (e: RuntimeException) {
            // The next has less in it to refuse.
        }
    }
    start(kinds.last())
    return kinds.last()
}

/** What the notification says, where [waiting] is what the phone waits for in the car, and [headphones] are on or not. */
internal fun noticeFor(phase: Phase, waiting: Waiting?, headphones: Boolean = false) = when (phase) {
    Phase.CAR -> when (waiting) {
        // Each comes from a thread of its own, so it may still be the last phase's.
        null, Waiting.FOR_WORD, Waiting.FOR_CAR -> "Listening for Hey Nova"
        else -> waiting.words
    }
    Phase.STOPPED -> Waiting.FOR_CAR.words
    Phase.WALK -> if (headphones) "Walking: press to talk" else "Walking: tap to talk"
    Phase.OFF -> OVER
}

/**
 * Lets a drive go on with the app away and the phone locked, as Android leaves the microphone to such an app only
 * while it has a service of this kind. It is started with the app in front and runs until the Switchboard no longer
 * holds the drive, through a stop too, as it couldn't be started again with the phone in a pocket.
 *
 * It looks out for the user's car and headphones meanwhile, keeps the phone awake where that is needed, and shows
 * how the drive stands, with a way to end it. Swiping the app away leaves the drive on.
 */
class DriveService : Service() {
    private val nova get() = application as NovaApp

    private val awake by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:drive")
            .apply { setReferenceCounted(false) }
    }
    private val audio by lazy { getSystemService(AudioManager::class.java) }
    private val main = Handler(Looper.getMainLooper())
    private val watch = CarWatch({ wait, what ->
        val look = Runnable(what)
        main.postDelayed(look, wait)
        val takeBack = { main.removeCallbacks(look) }
        takeBack
    }, { nothingPlugged(this) }) { nova.switchboard.drive.car(it) }

    // The number of the last start, so that stopping can't undo one which is on its way.
    private var started = 0

    // What the notification says, or null while there is none.
    private var shown: String? = null

    // Whether this is over. What was handed over before that may still come, with another drive on by then, and
    // would have the phone kept awake by one nobody ends any more.
    private var gone = false

    private val changed = { mainExecutor.execute { show() } }

    /** The car's Bluetooth, and the phone's own. The car's address goes no further than this. */
    private val links = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == BluetoothAdapter.ACTION_STATE_CHANGED) {
                val state = intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, BluetoothAdapter.ERROR)
                if (state != BluetoothAdapter.STATE_TURNING_OFF && state != BluetoothAdapter.STATE_OFF) return
                stayAwake(AWAKE_A_MOMENT)
                watch.off()
                return
            }
            val device = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java) ?: return
            if (!nova.cars.isCar(device.address)) return
            // In a stop the phone could sleep again before anything of this has been done.
            stayAwake(AWAKE_A_MOMENT)
            val kind = intent.getIntExtra(BluetoothDevice.EXTRA_TRANSPORT, BluetoothDevice.TRANSPORT_AUTO)
            watch.link(up = intent.action == BluetoothDevice.ACTION_ACL_CONNECTED, low = kind == BluetoothDevice.TRANSPORT_LE)
        }
    }

    /** What the phone can play through. Android says all there is as this begins, too. */
    private val sounds = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>?) = lookAtSounds()
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>?) = lookAtSounds()
    }

    override fun onBind(intent: Intent?) = null

    override fun onCreate() {
        nova.onDrive += changed
        val what = IntentFilter(BluetoothDevice.ACTION_ACL_CONNECTED).apply {
            addAction(BluetoothDevice.ACTION_ACL_DISCONNECTED)
            addAction(BluetoothAdapter.ACTION_STATE_CHANGED)
        }
        // From Bluetooth, which is an app of its own to Android. No other may send these.
        registerReceiver(links, what, RECEIVER_EXPORTED)
        audio.registerAudioDeviceCallback(sounds, main)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        started = startId
        try {
            hold(words())
        } catch (e: RuntimeException) {
            // Locked in the instant after the tap, perhaps, and the microphone would hear nothing.
            nova.driveRefused = true
            nova.switchboard.drive.end()
            stopSelf(startId)
            return START_NOT_STICKY
        }
        watch.begin()
        // It may be over already, of which nobody will say more.
        show()
        // The microphone can't be had again without the user, so there is nothing to start this again for.
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        gone = true
        watch.over()
        nova.onDrive -= changed
        unregisterReceiver(links)
        audio.unregisterAudioDeviceCallback(sounds)
        // With no drive the phone is as it always was, where a car which calls itself headphones is taken for them.
        nova.room.car = null
        nova.driveReadsPlace = false
        awake.release()
    }

    private fun show() {
        if (gone) return
        if (!nova.switchboard.holding) {
            watch.over()
            // Nobody was there to be told, and he may think that it still waits for the car.
            if (nova.switchboard.drive.ranOut) showOver()
            stopSelf(started)
            return
        }
        // He may have picked another or none, or turned Bluetooth on only now.
        val car = nova.cars.addressAfter(nova.room.car)
        if (car != nova.room.car) {
            nova.room.car = car
            watch.picked(nova.room.carTypes)
            lookAtSounds()
        }
        // Once their microphone has been let go of, nobody else may say whether the headphones are still there.
        nova.switchboard.drive.headset(nova.room.headphonesThere)
        stayAwake()
        val words = words()
        if (shown != null && words != shown) {
            getSystemService(NotificationManager::class.java).notify(Notice.DRIVING.number, notification(words))
            shown = words
        }
    }

    private fun lookAtSounds() {
        val room = nova.room
        nova.switchboard.drive.headset(room.headphonesThere)
        watch.sound(room.carTypes)
    }

    /** As [awakeFor] has it, and for [least] milliseconds in any case. */
    private fun stayAwake(least: Long = 0) {
        val drive = nova.switchboard.drive
        val wanted = max(least, awakeFor(drive.phase, drive.parting))
        // It takes the place of the time there was.
        if (wanted > 0) awake.acquire(wanted) else awake.release()
    }

    private fun words(): String {
        val drive = nova.switchboard.drive
        // The start is still on its way, and what there is before it is said of a drive which is over.
        return if (drive.on && drive.phase == Phase.OFF) "Starting" else noticeFor(drive.phase, nova.switchboard.waiting, drive.headset)
    }

    private fun hold(words: String) {
        val kind = firstTaken(kindsOfDrive(locationAllowed(this))) { startForeground(Notice.DRIVING.number, notification(words), it) }
        nova.driveReadsPlace = kind and ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION != 0
        shown = words
    }

    /** Says that the drive is over, quietly and until it is tapped or swiped away. */
    private fun showOver() = getSystemService(NotificationManager::class.java).notify(Notice.DRIVE_OVER.number,
        Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle(OVER)
            .setContentIntent(showApp(this)).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC).build())

    private fun notification(words: String): Notification {
        val end = PendingIntent.getBroadcast(this, 0, Intent(this, DriveReceiver::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle(words)
            .setContentIntent(showDrive(this))
            // All of it over the lock screen, with its button, and at once.
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null as Icon?, "End hands-free", end).build())
            // It can be swiped away all the same, which would leave a drive with nothing to show or end it.
            .setDeleteIntent(end).build()
    }
}

/** Hears that "End hands-free" was pressed. */
class DriveReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = (context.applicationContext as NovaApp).switchboard.drive.end()
}

/** Takes away the word of a last drive's end, as there is another. */
fun hideOver(context: Context) = context.getSystemService(NotificationManager::class.java).cancel(Notice.DRIVE_OVER.number)

/** A notification kind of its own, which makes no sound and doesn't come up over anything. */
fun makeDriveChannel(context: Context) = context.getSystemService(NotificationManager::class.java)
    .createNotificationChannel(NotificationChannel(CHANNEL, "Hands-free", NotificationManager.IMPORTANCE_LOW))
