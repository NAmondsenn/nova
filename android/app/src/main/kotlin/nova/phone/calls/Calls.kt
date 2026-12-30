package nova.phone.calls

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.telecom.TelecomManager
import nova.phone.Notice
import nova.phone.R
import nova.phone.journeys.screenLit
import nova.phone.talk.number
import nova.phone.talk.text
import org.json.JSONObject

private const val CHANNEL = "calls"

/** How long the notification waits to be tapped, in milliseconds. By then he has called, or doesn't want to. */
private const val STANDS = 10 * 60_000L

/**
 * How long he has to allow calls, in milliseconds, as he is asked for that at the first one. Allowed later than that nothing
 * is called: his yes was to a question he may have forgotten. The brain waits a little longer.
 */
const val ALLOW_BY = 20_000L

/**
 * How long after a call was begun the brain is told, in milliseconds. It ends the turn then, upon which his music comes back,
 * and by then the call has the sound.
 */
const val BEGINS = 1500L

/**
 * How much longer a call is waited for which hasn't begun by then, in milliseconds: with no signal, or in aeroplane mode, none
 * ever does, and Android tells the app nothing of it.
 */
const val STARTS = 3500L

/** For how long after he begins to speak to Nova a call which comes is let go of, in milliseconds, as with a journey's way. */
private const val ON_ITS_WAY = 800L

// As phone_numbers.py has them, which says what each is: this is the app's own look, whatever the brain sends.
private val MAY_CALL = Regex("01[1-9][0-9]{8}|02[03489][0-9]{8}|03[0347][0-9]{8}|07[1-57-9][0-9]{8}|080[08][0-9]{7}|0800[0-9]{6}")
private val NOT_THE_UK = Regex("(?:01(?:481|534|624)|07(?:509|781|797|829|839|924|937|4184|452[0-6]|4576|700[378]|911[17])).*")

/**
 * Whether the app may ever call a [number]: an ordinary UK one, by its digits as they are dialled there, and in no other form.
 * Never 999, a premium number or one abroad. The examples the brain is held to hold this to the same.
 */
fun mayCall(number: String) = MAY_CALL.matches(number) && !NOT_THE_UK.matches(number)

/** What Android lets the app do about a call, each asked as it is needed. */
interface Handset {
    /** Whether the user lets the app call by itself. */
    val allowed: Boolean

    /** Whether a call goes on, or the phone rings for one. */
    val inCall: Boolean

    /** Whether the phone app may be opened now, which Android lets only an app do which is in front or may be on top. */
    val mayOpen: Boolean

    /** Begins a call. False if Android won't have it. */
    fun call(number: String): Boolean

    /** Opens the phone app with the number in, for the user to press call. False if there is none. */
    fun dial(number: String): Boolean

    /** Puts up a notification which does that when it is tapped. False if the user has none of Nova's. */
    fun notify(number: String, name: String?): Boolean
}

/**
 * Calls a number the user has said yes to at the brain, or leaves it in his phone app or a notification for want of being
 * allowed to, and tells the brain which.
 *
 * All of it runs on one thread, [later]'s, which runs things there after so many milliseconds. [now] is the time in
 * milliseconds since 1970, by the phone's clock, as the alarms' is. [mayAsk] is whether he can be
 * asked for the permission now: with the app's first screen in front and never on a drive. [ask] does so, and [answered] is
 * called once he has said.
 */
class Caller(
    private val handset: Handset, private val later: (Long, () -> Unit) -> Unit, private val now: () -> Long,
    private val mayAsk: () -> Boolean, private val ask: () -> Unit,
) {
    private class Wanted(val number: String, val name: String?, val answer: (String) -> Unit)

    // The one which waits for him to allow it.
    private var waiting: Wanted? = null

    // What the moment is known by in which a call which comes is let go of, or null outside one.
    private var speaking: Any? = null

    /** Does as a call of the brain's [fields] says, and gives [answer] once what came of it, but for a brain which is gone. */
    fun take(fields: JSONObject, answer: (String) -> Unit) {
        val number = fields.text("number")
        val until = fields.number("until")
        val wanted = Wanted(number.orEmpty(), fields.text("name")?.takeIf { it.isNotBlank() }, answer)
        letGo()
        when {
            number == null || !mayCall(number) -> answer("refused")
            // Held up on its way, as in a tunnel. Whoever it calls would be rung long after his yes.
            until == null || now() > until * 1000 -> answer("late")
            speaking != null -> answer("dropped")
            handset.inCall -> answer("none")
            handset.allowed -> call(wanted)
            mayAsk() -> {
                waiting = wanted
                later(ALLOW_BY) { if (waiting === wanted) end("none") }
                ask()
            }
            else -> leave(wanted)
        }
    }

    /** The user has been asked, and has said yes or no. */
    fun answered() {
        val wanted = waiting ?: return
        waiting = null
        if (handset.inCall) wanted.answer("none") else if (handset.allowed) call(wanted) else leave(wanted)
    }

    /** The user says something else to Nova, so nothing is called any more. If he [begins] to, nor is what is on its way here. */
    fun callOff(begins: Boolean) {
        letGo()
        if (!begins) return
        val now = Any()
        speaking = now
        later(ON_ITS_WAY) { if (speaking === now) speaking = null }
    }

    /** The brain is gone, and with it whoever would hear what came of it. */
    fun lost() {
        waiting = null
    }

    private fun letGo() {
        if (waiting != null) end("dropped")
    }

    private fun end(did: String) {
        val wanted = waiting
        waiting = null
        wanted?.answer?.invoke(did)
    }

    private fun call(wanted: Wanted) {
        if (!handset.call(wanted.number)) return leave(wanted)
        later(BEGINS) {
            if (handset.inCall) wanted.answer("calling")
            else later(STARTS) { wanted.answer(if (handset.inCall) "calling" else "none") }
        }
    }

    private fun leave(wanted: Wanted) = wanted.answer(when {
        handset.mayOpen && handset.dial(wanted.number) -> "dialler"
        handset.notify(wanted.number, wanted.name) -> "notification"
        else -> "none"
    })
}

/** Android's own. [front] is whether one of the app's screens can be seen, and [busy] whether there is a call. */
class PhoneHandset(private val context: Context, private val front: () -> Boolean, private val busy: () -> Boolean) : Handset {
    private val notifications = context.getSystemService(NotificationManager::class.java)

    override val allowed
        get() = context.checkSelfPermission(Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
    override val inCall get() = busy()
    override val mayOpen get() = screenLit(context) && (front() || Settings.canDrawOverlays(context))

    // Not by opening a screen, which Android keeps from an app that isn't in front: the phone's own app shows the call.
    @SuppressLint("MissingPermission")
    override fun call(number: String): Boolean {
        val telecom = context.getSystemService(TelecomManager::class.java) ?: return false
        return try {
            telecom.placeCall(address(number), Bundle())
            // One which still waits is for a call before this.
            notifications.cancel(Notice.CALL.number)
            true
        } catch (e: RuntimeException) {
            false
        }
    }

    override fun dial(number: String) = try {
        context.startActivity(dialler(number))
        notifications.cancel(Notice.CALL.number)
        true
    } catch (e: ActivityNotFoundException) {
        false
    } catch (e: SecurityException) {
        false
    }

    override fun notify(number: String, name: String?): Boolean {
        val off = notifications.getNotificationChannel(CHANNEL)?.importance == NotificationManager.IMPORTANCE_NONE
        if (off || !notifications.areNotificationsEnabled()) return false
        val tapped = PendingIntent.getActivity(context, 0, dialler(number),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        notifications.notify(Notice.CALL.number, Notification.Builder(context, CHANNEL).setSmallIcon(R.drawable.star)
            .setContentTitle("Call ${name ?: number}").setContentText(number)
            .setContentIntent(tapped).setAutoCancel(true).setTimeoutAfter(STANDS).build())
        return true
    }

    private fun dialler(number: String) = Intent(Intent.ACTION_DIAL, address(number)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}

/** A number for Android, with the country's code, so that it is the same one with the phone abroad. */
fun dialled(number: String) = "+44" + number.drop(1)

private fun address(number: String) = Uri.fromParts("tel", dialled(number), null)

/** A notification kind of its own, which comes up over what is there, to be tapped, and makes no sound: Nova says it is there. */
fun makeCallChannel(context: Context) = context.getSystemService(NotificationManager::class.java).createNotificationChannel(
    NotificationChannel(CHANNEL, "Numbers to call", NotificationManager.IMPORTANCE_HIGH).apply {
        setSound(null, null)
        enableVibration(false)
    })
