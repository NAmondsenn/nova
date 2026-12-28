package nova.phone.journeys

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Address
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import android.location.LocationRequest
import android.os.CancellationSignal
import android.os.SystemClock
import java.io.IOException
import java.util.function.Consumer

/** How long the brain is kept waiting for where the phone is, in milliseconds. It gives up half a second after this. */
const val ANSWER_BY = 3500L

/** How old the last place Android knows may be to do in place of a new one, in seconds. */
private const val FRESH = 120.0

/** The longest name of a place, as the brain takes no longer one. */
private const val LONGEST_NAME = 120

/** A place on the earth, which the phone was within [accuracy] metres of so many seconds ago, its [age]. */
data class Spot(val latitude: Double, val longitude: Double, val accuracy: Double?, val age: Double)

/** Android's own finding of the phone. Its functions are called on one thread, and what they call back may come on any. */
interface Finder {
    /** Whether location is switched on for the phone. */
    val on: Boolean

    /** Whether the user lets the app read it, roughly or to the metre. */
    val allowed: Boolean

    /** Whether Android would tell the app now: only with it in front, or by a drive's service which began with it there. */
    val now: Boolean

    /** The last place Android knows, or null. */
    fun last(): Spot?

    /** Finds the phone, and calls [found] once, with null if it can't be. It gives what takes that back. */
    fun find(found: (Spot?) -> Unit): () -> Unit

    /** Looks up the street and the town, and calls [named] once, with null for none. */
    fun name(spot: Spot, named: (String?) -> Unit)
}

/**
 * Tells the brain where the phone is, each time something which was said needs it, and at no other time. A place is
 * given in the one answer and then let go of: it is in no file and no log, and isn't kept for the next question.
 *
 * All of it runs on one thread, [later]'s, which runs things there after so many milliseconds. [mayAsk] is whether the
 * user can be asked for the permission now: with the app's first screen in front and never on a drive, as he may be
 * at the wheel. [ask] does so, and [answered] is called when he has said.
 */
class Locating(
    private val finder: Finder, private val later: (Long, () -> Unit) -> Unit,
    private val mayAsk: () -> Boolean, private val ask: () -> Unit,
) {
    private class Question(val id: String, val named: Boolean, val answer: (Map<String, Any?>) -> Unit) {
        var over = false

        // Found, while its name is looked for.
        var spot: Spot? = null
        var takeBack: () -> Unit = {}
    }

    // Those which wait for the user to allow it.
    private val waiting = mutableListOf<Question>()

    /** Answers the brain's question [id] by [answer], once and within [ANSWER_BY]. [named] is whether it wants the street too. */
    fun where(id: String, named: Boolean, answer: (Map<String, Any?>) -> Unit) {}

    /** The user has been asked, and has said yes or no. */
    fun answered() {}
}

/** What a place is called, by its [street] and [town], or by the first of its whole [address] where it has neither. */
fun placeName(street: String?, town: String?, address: String?): String? {
    return null
}

/** Android's finding, by the phone itself and without Google's library. [now] is as [Finder] has it. */
class PhoneFinder(private val context: Context, private val reads: () -> Boolean) : Finder {
    private val manager = context.getSystemService(LocationManager::class.java)

    override val on get() = manager.isLocationEnabled
    override val allowed get() = locationAllowed(context)
    override val now get() = reads()

    // Which joins the satellites to the networks round about. A phone without it has one of those.
    private val provider get() = listOf(LocationManager.FUSED_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER)
        .firstOrNull(manager::hasProvider)

    override fun last(): Spot? = try {
        provider?.let(manager::getLastKnownLocation)?.let(::spotOf)
    } catch (e: SecurityException) {
        // No longer allowed since it was looked at.
        null
    }

    override fun find(found: (Spot?) -> Unit): () -> Unit {
        val by = provider
        if (by == null) {
            found(null)
            return {}
        }
        val stop = CancellationSignal()
        val request = LocationRequest.Builder(0).setQuality(LocationRequest.QUALITY_HIGH_ACCURACY).setDurationMillis(ANSWER_BY).build()
        try {
            manager.getCurrentLocation(by, request, stop, { it.run() }, Consumer { found(it?.let(::spotOf)) })
        } catch (e: RuntimeException) {
            found(null)
        }
        return stop::cancel
    }

    override fun name(spot: Spot, named: (String?) -> Unit) {
        if (!Geocoder.isPresent()) return named(null)
        try {
            Geocoder(context).getFromLocation(spot.latitude, spot.longitude, 1, object : Geocoder.GeocodeListener {
                override fun onGeocode(addresses: MutableList<Address>) = named(addresses.firstOrNull()?.let {
                    placeName(it.thoroughfare, it.locality ?: it.subLocality, it.getAddressLine(0))
                })

                override fun onError(why: String?) = named(null)
            })
        } catch (e: IOException) {
            named(null)
        } catch (e: RuntimeException) {
            named(null)
        }
    }

    private fun spotOf(location: Location) = Spot(location.latitude, location.longitude,
        if (location.hasAccuracy()) location.accuracy.toDouble() else null,
        ((SystemClock.elapsedRealtimeNanos() - location.elapsedRealtimeNanos) / 1e9).coerceAtLeast(0.0))
}

/** Whether the user lets the app read where the phone is, roughly at least. */
fun locationAllowed(context: Context) = PLACE_PERMISSIONS.any {
    context.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED
}

/** What Android asks him for, both at once, as it lets him choose between the two. */
val PLACE_PERMISSIONS = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
