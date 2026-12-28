package nova.phone.journeys

import android.content.Context
import android.location.Address
import android.location.Geocoder
import kotlin.math.PI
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

/** How well a place answers to what was [said], the least the best, or null if it doesn't. */
private fun missing(said: List<String>, place: Candidate): Int? {
    if (said == wordsOf(place.name) || said == wordsOf(place.town)) return -1
    val there = (wordsOf(place.name) + wordsOf(place.town) + wordsOf(place.address)).toSet()
    val left = said.count { it !in there }
    // "1 High Street, Sometown" is found as "1 High St", but a place which has hardly a word of it is another.
    return left.takeIf { it * 3 <= said.size }
}

private fun apart(one: Candidate, other: Candidate) = hypot((one.latitude - other.latitude) * DEGREE,
    (one.longitude - other.longitude) * DEGREE * cos(one.latitude * PI / 180))

/**
 * Which of the places found is the one that was [said], or null if none is, or more than one which are far apart and
 * answer to it as well as each other: then the map app is given the name, so that he picks.
 */
fun pick(said: String, found: List<Candidate>): Candidate? {
    val words = wordsOf(said)
    if (words.isEmpty()) return null
    val ranked = found.mapNotNull { place -> missing(words, place)?.let { it to place } }
    val best = ranked.minOfOrNull { it.first } ?: return null
    val places = ranked.filter { it.first == best }.map { it.second }
    return places.first().takeIf { first -> places.all { apart(first, it) <= SAME_PLACE } }
}

/** Android's looking up of names. */
fun interface Names {
    /** Looks for a name, in a [box] or anywhere for null, and calls [found] once, from any thread, with none if it can't. */
    fun look(name: String, box: Box?, found: (List<Candidate>) -> Unit)
}

/**
 * Finds where a place with no more than a name is, as Waze promises to navigate only to a point. It is looked for both
 * round about the phone, if it is known [near] where that is, and anywhere, so that a street round the corner isn't taken
 * for the city of its name, nor one shop of many for the only one.
 *
 * All of it runs on one thread, [later]'s, but for the looking itself.
 */
class Placing(private val names: Names, private val later: (Long, () -> Unit) -> Unit, private val near: () -> Spot?) {
    /** Calls [then] once, with the way to the point or, if there is none within [LOOK_FOR], to the name as it was. */
    fun place(way: Way, then: (Way) -> Unit) {
        if (way.latitude != null) return then(way)
        val boxes: List<Box?> = near()?.let { listOf(boxAround(it.latitude, it.longitude), null) } ?: listOf(null)
        val found = mutableListOf<Candidate>()
        var left = boxes.size
        var over = false
        fun end(place: Candidate?) {
            if (over) return
            over = true
            then(if (place == null) way else Way(way.name, way.mode, place.latitude, place.longitude))
        }
        later(LOOK_FOR) { end(null) }
        for (box in boxes) names.look(way.name, box) { some ->
            later(0) {
                found += some
                if (--left == 0) end(pick(way.name, found))
            }
        }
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
