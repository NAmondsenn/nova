package nova.phone.journeys

import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import nova.phone.Notice
import nova.phone.R
import nova.phone.talk.number
import nova.phone.talk.text
import org.json.JSONObject
import java.net.URLEncoder
import java.util.Locale

private const val CHANNEL = "journeys"

/** How long the notification waits to be tapped, in milliseconds. By then he has gone, one way or another. */
private const val STANDS = 10 * 60_000L

/** The apps a journey is opened in. The brain knows each by its [word], he by its [title] and Android by its [id]. */
enum class MapApp(val word: String, val title: String, val id: String) {
    WAZE("waze", "Waze", "com.waze"),
    MAPS("maps", "Maps", "com.google.android.apps.maps"),
}

/**
 * The way to a place, called [name], by [mode]: at a [latitude] and [longitude] or, with neither, wherever the name is.
 * [metres] is then how long the journey there from the phone is, or null if that isn't known.
 */
class Way(val name: String, val mode: String, val latitude: Double?, val longitude: Double?, val metres: Double? = null)

/** What the brain asked to have opened, or null if that makes no sense. */
fun wayIn(fields: JSONObject): Pair<MapApp, Way>? {
    val app = MapApp.entries.firstOrNull { it.word == fields.text("app") } ?: return null
    val name = fields.text("name")?.takeIf { it.isNotBlank() } ?: return null
    val latitude = fields.number("latitude")
    val longitude = fields.number("longitude")
    return app to Way(name, fields.text("mode") ?: "driving", latitude.takeIf { longitude != null }, longitude.takeIf { latitude != null },
        fields.number("metres")?.takeIf { it > 0 })
}

/**
 * The address which opens an app already navigating there, as its maker has it: Waze's deep links, Google Maps'
 * intents and, for public transport, which those know nothing of, its web addresses.
 */
fun addressOf(app: MapApp, way: Way): String {
    val spot = if (way.latitude != null && way.longitude != null) "%.6f,%.6f".format(Locale.ROOT, way.latitude, way.longitude) else null
    val to = spot ?: URLEncoder.encode(way.name, "UTF-8").replace("+", "%20")
    return when {
        app == MapApp.WAZE -> "https://waze.com/ul?${if (spot != null) "ll" else "q"}=$to&navigate=yes"
        way.mode == "transit" -> "https://www.google.com/maps/dir/?api=1&destination=$to&travelmode=transit&dir_action=navigate"
        else -> "google.navigation:q=$to&mode=" + when (way.mode) {
            "walking" -> "w"
            "cycling" -> "b"
            else -> "d"
        }
    }
}

/** What Android lets the app do about another, each asked as it is needed. */
interface Desk {
    /** Whether the phone has the app. */
    fun has(app: MapApp): Boolean

    /** Whether somebody could see it: the screen is lit and the phone isn't locked. */
    val seen: Boolean

    /** Whether one of Nova's own screens is in front, from where another app may be opened. */
    val inFront: Boolean

    /** Whether Nova may appear on top, with which another app may be opened from anywhere. */
    val onTop: Boolean

    /** Opens the app at that address. False if there is nothing which takes it. */
    fun open(app: MapApp, address: String): Boolean

    /** Puts up a notification which opens it when it is tapped. False if the user has none of Nova's. */
    fun notify(app: MapApp, name: String, address: String): Boolean
}

/**
 * Opens the way to a place in a map app, or leaves it in a notification where Android won't let that come up by itself,
 * and gives what the brain is told of it. Never a question of Android's: that he could let Nova appear on top is noted
 * by [wantsTop], for the next time he opens the app.
 */
class Opener(private val desk: Desk, private val wantsTop: () -> Unit) {
    fun open(wanted: MapApp, way: Way): Map<String, Any?> {
        // Maps where there is no Waze, or where Waze won't take the address.
        val apps = listOf(wanted, MapApp.MAPS).distinct().filter(desk::has)
        val app = apps.firstOrNull() ?: return came(wanted, "none")
        val seen = desk.seen
        if (seen && (desk.inFront || desk.onTop)) {
            val opened = apps.firstOrNull { desk.open(it, addressOf(it, way)) }
            return came(opened ?: app, if (opened != null) "open" else "none")
        }
        if (!desk.notify(app, way.name, addressOf(app, way))) return came(app, "none")
        if (!seen || desk.onTop) return came(app, "notification")
        wantsTop()
        return came(app, "notification") + ("on_top" to false)
    }

    private fun came(app: MapApp, shown: String): Map<String, Any?> = mapOf("app" to app.word, "shown" to shown)
}

/** What the brain is told of one which was let go of before it was opened, as he had begun to say something else. */
fun dropped(app: MapApp): Map<String, Any?> = mapOf("app" to app.word, "shown" to "dropped")

/** Whether the user can see his apps: the screen is lit and the phone isn't locked. */
fun screenLit(context: Context) = context.getSystemService(PowerManager::class.java).isInteractive &&
    !context.getSystemService(KeyguardManager::class.java).isKeyguardLocked

/** Android's own. [front] is whether one of the app's screens can be seen. */
class PhoneDesk(private val context: Context, private val front: () -> Boolean) : Desk {
    private val notifications = context.getSystemService(NotificationManager::class.java)

    // Which the manifest says the app asks of, as Android doesn't tell of others.
    override fun has(app: MapApp) = try {
        context.packageManager.getApplicationInfo(app.id, 0).enabled
    } catch (e: PackageManager.NameNotFoundException) {
        false
    }

    override val seen get() = screenLit(context)
    override val inFront get() = front()
    override val onTop get() = Settings.canDrawOverlays(context)

    override fun open(app: MapApp, address: String) = try {
        context.startActivity(intent(app, address))
        // One which still waits is for a journey before this.
        notifications.cancel(Notice.JOURNEY.number)
        true
    } catch (e: ActivityNotFoundException) {
        false
    } catch (e: SecurityException) {
        false
    }

    override fun notify(app: MapApp, name: String, address: String): Boolean {
        val off = notifications.getNotificationChannel(CHANNEL)?.importance == NotificationManager.IMPORTANCE_NONE
        if (off || !notifications.areNotificationsEnabled()) return false
        // Android opens it as he taps it, whatever Nova may do by itself.
        val tapped = PendingIntent.getActivity(context, 0, intent(app, address),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        notifications.notify(Notice.JOURNEY.number, Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle("Open ${app.title}: to $name")
            .setContentIntent(tapped).setAutoCancel(true).setTimeoutAfter(STANDS).build())
        return true
    }

    private fun intent(app: MapApp, address: String) =
        Intent(Intent.ACTION_VIEW, Uri.parse(address)).setPackage(app.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}

/** A notification kind of its own, which comes up over what is there, to be tapped, and makes no sound: Nova says it is there. */
fun makeJourneyChannel(context: Context) = context.getSystemService(NotificationManager::class.java).createNotificationChannel(
    NotificationChannel(CHANNEL, "Journeys to open", NotificationManager.IMPORTANCE_HIGH).apply {
        setSound(null, null)
        enableVibration(false)
    })
