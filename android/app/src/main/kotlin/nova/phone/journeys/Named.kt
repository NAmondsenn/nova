package nova.phone.journeys

import android.content.Context
import android.location.Address
import android.location.Geocoder
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.round

/** How long is taken over where a name is, in milliseconds. The brain waits four seconds for all of an opening. */
const val LOOK_FOR = 3000L

/** How far apart two points may be and still be the same place, in metres. */
private const val SAME_PLACE = 1000.0

/** The metres in a degree of latitude. */
private const val DEGREE = 111_320.0

/** Somewhere a name may mean: its own [name], such as "Leeds" or "Sometown Station", and its [town] and whole [address]. */
data class Candidate(val latitude: Double, val longitude: Double, val name: String?, val town: String?, val address: String?)

/** The part of the earth between two latitudes and two longitudes. */
data class Box(val south: Double, val west: Double, val north: Double, val east: Double)

/**
 * The land some 100 km round a place, to look for a name in. Its edges are to the half degree, so that whoever does the
 * looking isn't told where the middle of it is.
 */
fun boxAround(latitude: Double, longitude: Double): Box {
    val up = round(latitude * 2) / 2
    val across = round(longitude * 2) / 2
    return Box((up - 1).coerceAtLeast(-90.0), (across - 1.5).coerceAtLeast(-180.0), (up + 1).coerceAtMost(90.0),
        (across + 1.5).coerceAtMost(180.0))
}

/** Which tell nothing of one place from another. */
private val LITTLE_WORDS = setOf("the", "a", "in", "on", "at", "of", "and", "to", "by", "near")

private fun wordsOf(text: String?): List<String> =
    Regex("""[\p{L}\p{N}]+""").findAll(text.orEmpty().lowercase().replace(Regex("['\u2019]"), "")).map { it.value }
        .filter { it !in LITTLE_WORDS }.toList()

/**
 * Whether a place has what was [said] in it. "1 High Street, Sometown" is found as "1 High St", but one which has hardly
 * a word of it is another.
 */
private fun has(said: List<String>, place: Candidate): Boolean {
    val there = (wordsOf(place.name) + wordsOf(place.town) + wordsOf(place.address)).toSet()
    return said.count { it !in there } * 3 <= said.size
}

/** How far it is between two points in a straight line, in metres, near enough for a country. */
private fun apart(latitude: Double, longitude: Double, place: Candidate): Double {
    val across = abs(longitude - place.longitude).let { if (it > 180) 360 - it else it }
    return hypot((latitude - place.latitude) * DEGREE, across * DEGREE * cos((latitude + place.latitude) / 2 * PI / 180))
}

/**
 * Which of the places found is the one that was [said] and that the journey of so many [metres] goes to from where the
 * phone is, at [from]. No journey is shorter than the straight line, nor is one ten times as long. Null if none is, or
 * if several are which aren't one place: then the map app is given the name, so that he picks. However well a name fits,
 * it isn't enough by itself, as "The Station" may be a pub at the other end of the country.
 */
fun pick(said: String, metres: Double, from: Spot, found: List<Candidate>): Candidate? {
    val words = wordsOf(said).ifEmpty { return null }
    val places = found.filter { has(words, it) && apart(from.latitude, from.longitude, it) in metres / 10..metres }
    return places.firstOrNull()?.takeIf { first -> places.all { apart(first.latitude, first.longitude, it) <= SAME_PLACE } }
}

/**
 * For how long after he begins to speak a journey which comes isn't opened, in milliseconds: the brain sent it before it
 * knew. One which is the answer to what he says takes longer, by the pause in which the brain takes him to have finished.
 */
private const val ON_ITS_WAY = 800L

/** Android's looking up of names. */
fun interface Names {
    /** Looks for a name, in a [box] or anywhere for null, and calls [found] once, from any thread, with none if it can't. */
    fun look(name: String, box: Box?, found: (List<Candidate>) -> Unit)
}

/**
 * Finds where a place with no more than a name is, as Waze promises to navigate only to a point. It is looked for both
 * round about the phone and anywhere, and told from others of its name by how long the journey there is. Without that, or
 * without knowing [near] where the phone is now, nothing is looked for, as nothing would tell a right one from a wrong.
 *
 * All of it runs on one thread, [later]'s, but for the looking itself.
 */
class Placing(private val names: Names, private val later: (Long, () -> Unit) -> Unit, private val near: () -> Spot?) {
    // Ends the look there is with nothing to open.
    private var drop: () -> Unit = {}

    // What the moment is known by in which nothing which comes is opened, or null outside one.
    private var speaking: Any? = null

    /**
     * Calls [then] once, with the way to the point or, if there is none within [LOOK_FOR], to the name as it was. With
     * null if it was called off meanwhile.
     */
    fun place(way: Way, then: (Way?) -> Unit) {
        if (speaking != null) return then(null)
        val from = near()
        if (way.latitude != null || way.metres == null || from == null) return then(way)
        val found = mutableListOf<Candidate>()
        val boxes = listOf(boxAround(from.latitude, from.longitude), null)
        var left = boxes.size
        var over = false
        fun end(to: Way?) {
            if (over) return
            over = true
            // With it goes where the phone was.
            drop = {}
            then(to)
        }
        drop = { end(null) }
        later(LOOK_FOR) { end(way) }
        for (box in boxes) names.look(way.name, box) { some ->
            later(0) {
                found += some
                if (--left == 0) {
                    val place = pick(way.name, way.metres, from, found)
                    end(if (place == null) way else Way(way.name, way.mode, place.latitude, place.longitude))
                }
            }
        }
    }

    /**
     * The user says something else to Nova, so nothing is opened any more. If he only [begins] to, that goes for what is
     * on its way here as well. Otherwise he has just finished, and what comes next may be what he asked for.
     */
    fun callOff(begins: Boolean = false) {
        drop()
        if (!begins) return
        val now = Any()
        speaking = now
        later(ON_ITS_WAY) { if (speaking === now) speaking = null }
    }
}

/** Android's own, which asks Google on nearly every phone. */
class PhoneNames(private val context: Context) : Names {
    override fun look(name: String, box: Box?, found: (List<Candidate>) -> Unit) {
        if (!Geocoder.isPresent()) return found(emptyList())
        val answer = object : Geocoder.GeocodeListener {
            override fun onGeocode(addresses: MutableList<Address>) = found(addresses.filter { it.hasLatitude() && it.hasLongitude() }
                .map { Candidate(it.latitude, it.longitude, it.featureName, it.locality, it.getAddressLine(0)) })

            override fun onError(why: String?) = found(emptyList())
        }
        try {
            val by = Geocoder(context)
            if (box == null) by.getFromLocationName(name, MOST, answer)
            else by.getFromLocationName(name, MOST, box.south, box.west, box.north, box.east, answer)
        } catch (e: RuntimeException) {
            found(emptyList())
        }
    }

    private companion object {
        /** Enough to see that there is more than one. */
        const val MOST = 5
    }
}
