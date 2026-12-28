package nova.phone.journeys

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The middle of the North Sea, and what the brain is told of it. */
private val SEA = Spot(55.5, 3.25, 12.5, 1.5)
private val AT_SEA = mapOf<String, Any?>("id" to "where-1", "latitude" to 55.5, "longitude" to 3.25, "accuracy" to 12.5, "age" to 1.5)

/** Each test plays the user, Android and the time. */
class LocatingTest {
    private class PretendFinder : Finder {
        override var on = true
        override var allowed = true
        override var now = true
        var latest: Spot? = null
        var looks = 0
        var lookedUp = 0

        // What Android calls back once it has found the phone, or its street, and how often a look was taken back.
        var found: (Spot?) -> Unit = {}
        var named: (PlaceName?) -> Unit = {}
        var takenBack = 0

        override fun last() = latest

        override fun find(found: (Spot?) -> Unit): () -> Unit {
            looks++
            this.found = found
            return { takenBack++ }
        }

        override fun name(spot: Spot, named: (PlaceName?) -> Unit) {
            lookedUp++
            this.named = named
        }
    }

    private class Due(val at: Long, val what: () -> Unit)

    private val due = mutableListOf<Due>()
    private var time = 0L

    private fun pass(milliseconds: Long = 0) {
        val until = time + milliseconds
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            time = maxOf(time, next.at)
            next.what()
        }
        time = until
    }

    private val finder = PretendFinder()
    private var mayAsk = false
    private var questions = 0
    private val said = mutableListOf<Map<String, Any?>>()
    private val locating = Locating(finder, { wait, what -> due += Due(time + wait, what) }, { mayAsk }, { questions++ })

    private fun where(id: String = "where-1", named: Boolean = false) {
        locating.where(id, named) { said += it }
        pass()
    }

    private fun problem(of: String, id: String = "where-1") = mapOf<String, Any?>("id" to id, "problem" to of)

    @Test fun `nothing is looked for until it is asked, and once it is, it is said once`() {
        pass(60_000)
        assertEquals(0, finder.looks)
        where()
        finder.found(SEA)
        pass(60_000)
        assertEquals(listOf(AT_SEA), said)
        assertEquals(1, finder.looks)
        // The street is looked up elsewhere, so only for the question which wants it.
        assertEquals(0, finder.lookedUp)
    }

    @Test fun `the street goes with it when it is wanted, and isn't waited for longer than the place would be`() {
        where(named = true)
        finder.found(SEA)
        pass()
        assertEquals(emptyList<Any>(), said)
        finder.named(PlaceName("Example Road, Sometown", "Sometown"))
        pass()
        assertEquals(listOf(AT_SEA + mapOf("place" to "Example Road, Sometown", "town" to "Sometown")), said)
        // A street of no town is sent as that, so that it isn't said as one.
        said.clear()
        where(named = true)
        finder.found(SEA)
        pass()
        finder.named(PlaceName("Example Road", null))
        pass()
        assertEquals(listOf(AT_SEA + ("place" to "Example Road")), said)

        for (slow in listOf(true, false)) {
            said.clear()
            where(named = true)
            finder.found(SEA)
            pass()
            if (!slow) finder.named(null)
            pass(if (slow) ANSWER_BY else 0)
            assertEquals(listOf(AT_SEA), said)
            finder.named(PlaceName("Example Road, Sometown", "Sometown"))
            pass()
            assertEquals(1, said.size)
        }
    }

    @Test fun `the brain is answered before it gives up, by the last place if that is fresh`() {
        assertTrue(ANSWER_BY < 4000)
        for ((latest, answer) in listOf(null to problem("none"), SEA.copy(age = 121.0) to problem("none"),
                SEA.copy(age = 119.0) to AT_SEA + ("age" to 119.0))) {
            said.clear()
            finder.latest = latest
            where()
            pass(ANSWER_BY - 1)
            assertEquals(emptyList<Any>(), said)
            pass(1)
            assertEquals(listOf(answer), said)
            // It is no longer looked for, and what is found after all goes nowhere.
            finder.found(SEA)
            pass(60_000)
            assertEquals(1, said.size)
        }
        assertEquals(3, finder.takenBack)
    }

    @Test fun `a place Android can't find is the last one, or none at once`() {
        where()
        finder.found(null)
        pass()
        assertEquals(listOf(problem("none")), said)
        finder.latest = SEA
        where()
        finder.found(null)
        pass()
        assertEquals(AT_SEA, said.last())
    }

    @Test fun `with location off, or none to be had with another app in front, it says so at once and asks nobody`() {
        mayAsk = true
        finder.on = false
        where()
        finder.on = true
        finder.now = false
        finder.latest = SEA
        where()
        // Not "refused", which would have Nova tell him to allow what he has allowed.
        assertEquals(listOf(problem("off"), problem("none")), said)
        assertEquals(0, questions + finder.looks)
    }

    @Test fun `on a drive he is asked nothing, and the brain is told that it isn't allowed`() {
        finder.allowed = false
        where()
        assertEquals(listOf(problem("refused")), said)
        assertEquals(0, questions + finder.looks)
    }

    @Test fun `with the app in front he is asked, and a yes in time is the answer to that journey`() {
        finder.allowed = false
        mayAsk = true
        where()
        assertEquals(1, questions)
        assertEquals(emptyList<Any>(), said)
        finder.allowed = true
        locating.answered()
        finder.found(SEA)
        pass(60_000)
        assertEquals(listOf(AT_SEA), said)
    }

    @Test fun `a no is told at once, and one he takes his time over doesn't keep the brain waiting`() {
        finder.allowed = false
        mayAsk = true
        where()
        locating.answered()
        pass()
        assertEquals(listOf(problem("refused")), said)
        where("where-2")
        pass(ANSWER_BY)
        // Not "refused", which has Nova tell him how to allow it, with the question still in front of him.
        assertEquals(problem("none", "where-2"), said.last())
        // His yes comes later, and looks for nothing: that journey has been worked out.
        finder.allowed = true
        locating.answered()
        pass(60_000)
        assertEquals(2, said.size)
        assertEquals(0, finder.looks)
        // The next is answered as any is.
        where("where-3")
        finder.found(SEA)
        pass()
        assertEquals(AT_SEA + ("id" to "where-3"), said.last())
    }

    @Test fun `a place is called by its street and town`() {
        assertEquals(PlaceName("Example Road, Sometown", "Sometown"), placeName("Example Road", "Sometown", "1 Example Road, Sometown, AB1 2CD"))
        assertEquals(PlaceName("Sometown", "Sometown"), placeName(" ", "Sometown", null))
        // Which of an address is the town can't be told.
        assertEquals(PlaceName("A1, Sometown", null), placeName(null, null, "A1, Sometown, AB1 2CD, UK"))
        assertEquals(PlaceName("Example Road", null), placeName("Example\nRoad", null, null))
        for (nothing in listOf(null, "", " , ")) assertNull(placeName(null, "", nothing))
        assertEquals(120, placeName("x".repeat(500), null, null)?.whole?.length)
    }
}
