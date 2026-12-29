package nova.phone.journeys

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

// Made-up places, all of them out in the North Sea. The phone is 11 km south of the city, whose journey is 15 km.
private val HERE = Spot(55.4, 3.25, 10.0, 5.0)
private const val JOURNEY = 15_000.0
private val CITY = Candidate(55.5, 3.25, "Sometown", "Sometown", "Sometown, UK")
private val STATION = Candidate(55.5, 3.26, "Harbour Lane Station", "Sometown", "Harbour Lane Station, Sometown, UK")
private val PUB = Candidate(53.1, 3.2, "The Station", "Faraway", "The Station, Faraway, UK")

private fun pick(said: String, vararg found: Candidate, metres: Double = JOURNEY) = pick(said, metres, HERE, found.toList())

class NamedTest {
    @Test fun `a far one of exactly the name is never taken for the one the journey goes to`() {
        assertSame(STATION, pick("the station", PUB, STATION))
        // Nor when it is all that was found, as when the look round about has failed.
        assertNull(pick("the station", PUB))
        // Where it is the one he means, the journey is as long.
        assertSame(PUB, pick("the station", STATION, PUB, metres = 300_000.0))
    }

    @Test fun `one round the corner isn't the city of its name`() {
        val street = Candidate(55.401, 3.25, "Sometown Street", "Othertown", "Sometown St, Othertown, UK")
        assertSame(CITY, pick("Sometown", street, CITY))
        assertNull(pick("Sometown", street))
        assertSame(street, pick("Sometown Street", CITY, street, metres = 150.0))
    }

    @Test fun `the straight line is no longer than the journey, and no less than a tenth of it`() {
        // It is 11,132 metres to the city.
        for ((metres, found) in listOf(11_100.0 to false, 11_200.0 to true, 111_000.0 to true, 112_000.0 to false)) {
            assertEquals("$metres", found, pick("Sometown", CITY, metres = metres) != null)
        }
    }

    @Test fun `two which could both be it are left to him, unless they are one place`() {
        val other = STATION.copy(latitude = 55.48, name = "Market Lane Station")
        assertNull(pick("the station", STATION, other))
        assertSame(STATION, pick("the station", STATION, STATION.copy(latitude = 55.505)))
    }

    @Test fun `a place with hardly a word of it is another one`() {
        val house = Candidate(55.5, 3.25, "1", "Sometown", "1 High St, Sometown AB1 2CD, UK")
        // As he says it and as an address has it aren't quite the same.
        assertSame(house, pick("1 High Street, Sometown", house))
        assertSame(house, pick("AB1 2CD", house))
        assertNull(pick("Fox and Hounds", CITY, STATION))
        assertNull(pick("the", CITY))
        assertNull(pick("Sometown"))
        val curly = CITY.copy(name = "Sam\u2019s Bay", town = null, address = null)
        assertSame(curly, pick("Sams Bay", curly))
    }

    @Test fun `the box is round the phone and doesn't say where in it that is`() {
        assertEquals(Box(54.5, 2.0, 56.5, 5.0), boxAround(55.5, 3.5))
        assertEquals(boxAround(55.4, 3.4), boxAround(55.6, 3.6))
        assertEquals(Box(88.5, 178.5, 90.0, 180.0), boxAround(89.4, 179.9))
    }

    // What was looked for, and what has yet to be found.
    private val looks = mutableListOf<Pair<Box?, (List<Candidate>) -> Unit>>()
    private val due = mutableListOf<Pair<Long, () -> Unit>>()
    private var near: Spot? = HERE
    private val opened = mutableListOf<Way?>()
    private val placing = Placing({ _, box, found -> looks += box to found }, { wait, what -> due += wait to what }, { near })

    /** Runs what is due at once, and with [late] what waits too. */
    private fun pass(late: Boolean = false) {
        while (true) {
            val next = due.firstOrNull { it.first == 0L } ?: (if (late) due.firstOrNull() else null) ?: break
            due -= next
            next.second()
        }
    }

    private val asked = Way("Sometown", "driving", null, null, JOURNEY)

    @Test fun `a name is looked for round about and everywhere, and opened at the point under its own name`() {
        placing.place(asked) { opened += it }
        assertEquals(listOf(boxAround(HERE.latitude, HERE.longitude), null), looks.map { it.first })
        looks[0].second(emptyList())
        pass()
        assertEquals(0, opened.size)
        looks[1].second(listOf(PUB, CITY))
        pass(late = true)
        assertEquals(listOf(listOf("Sometown", "driving", 55.5, 3.25)), opened.map { listOf(it!!.name, it.mode, it.latitude, it.longitude) })
    }

    @Test fun `with no idea where the phone is or how long the journey, it goes by its name and nobody is asked`() {
        near = null
        placing.place(asked) { opened += it }
        near = HERE
        val unknown = Way("Sometown", "driving", null, null)
        placing.place(unknown) { opened += it }
        assertEquals(listOf(asked, unknown), opened)
        assertEquals(0, looks.size + due.size)
    }

    @Test fun `not found, or not in time, it goes by its name, and once`() {
        assertTrue(LOOK_FOR <= 3000)
        placing.place(asked) { opened += it }
        for (look in looks) look.second(emptyList())
        pass()
        assertSame(asked, opened.single())
        looks.clear()
        placing.place(asked) { opened += it }
        looks[1].second(listOf(CITY))
        pass(late = true)
        looks[0].second(listOf(CITY))
        pass(late = true)
        assertEquals(listOf(asked, asked), opened)
    }

    @Test fun `once he begins to say something else nothing is opened`() {
        placing.callOff()
        placing.place(asked) { opened += it }
        placing.callOff()
        assertEquals(listOf(null), opened)
        for (look in looks) look.second(listOf(CITY))
        pass(late = true)
        placing.callOff()
        assertEquals(1, opened.size)
        assertEquals(mapOf("app" to "waze", "shown" to "dropped"), dropped(MapApp.WAZE))
        // The next is looked for as any is.
        looks.clear()
        placing.place(asked) { opened += it }
        for (look in looks) look.second(listOf(CITY))
        pass()
        assertEquals(55.5, opened.last()?.latitude)
    }

    @Test fun `one which was on its way as he began to speak isn't opened either, and one he asks for then is`() {
        val work = Way("Work", "driving", 55.25, 3.5)
        placing.callOff(begins = true)
        for (way in listOf(asked, work)) placing.place(way) { opened += it }
        assertEquals(listOf(null, null), opened)
        assertEquals(0, looks.size)
        // What he says takes longer than that, with the pause after it.
        assertTrue(due.single().first <= 1000)
        pass(late = true)
        placing.place(work) { opened += it }
        assertSame(work, opened.last())
        // What he has just finished saying may be the yes to it.
        placing.callOff()
        placing.place(work) { opened += it }
        assertSame(work, opened.last())
        assertEquals(4, opened.size)
    }

    @Test fun `a place whose point the brain gave isn't looked for`() {
        val work = Way("Work", "driving", 55.25, 3.5)
        placing.place(work) { opened += it }
        assertSame(work, opened.single())
        assertEquals(0, looks.size + due.size)
    }
}
