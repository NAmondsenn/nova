package nova.phone.journeys

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

// Made-up places, all of them out in the North Sea.
private val CITY = Candidate(55.5, 3.25, "Sometown", "Sometown", "Sometown, UK")
private val STREET = Candidate(56.1, 3.9, "Sometown Street", "Othertown", "Sometown St, Othertown AB1 2CD, UK")
private val SHOP = Candidate(55.51, 3.26, "Bigshop Extra", "Sometown", "1 Quay Road, Sometown, UK")
private val OTHER_SHOP = Candidate(55.9, 3.1, "Bigshop Metro", "Othertown", "2 High St, Othertown, UK")

class NamedTest {
    @Test fun `one place is the one, and so are two answers for it`() {
        assertSame(CITY, pick("Sometown", listOf(CITY)))
        assertSame(SHOP, pick("the Bigshop", listOf(SHOP, SHOP.copy(latitude = 55.512))))
        // As he says it and as an address has it aren't quite the same.
        val house = Candidate(55.5, 3.25, "1", "Sometown", "1 High St, Sometown AB1 2CD, UK")
        assertSame(house, pick("1 High Street, Sometown", listOf(house)))
        assertSame(house, pick("AB1 2CD", listOf(house)))
    }

    @Test fun `of several far apart it is the one whose name it is, or none`() {
        assertSame(CITY, pick("sometown", listOf(STREET, CITY)))
        assertSame(STREET, pick("Sometown Street", listOf(CITY, STREET)))
        assertNull(pick("Bigshop", listOf(SHOP, OTHER_SHOP)))
        // His own words tell them apart.
        assertSame(OTHER_SHOP, pick("Bigshop Othertown", listOf(SHOP, OTHER_SHOP)))
        assertSame(OTHER_SHOP, pick("the Bigshop in Othertown on the High St", listOf(SHOP, OTHER_SHOP)))
    }

    @Test fun `a place with hardly a word of it is another one`() {
        assertNull(pick("Fox and Hounds", listOf(CITY, SHOP)))
        assertNull(pick("the", listOf(CITY)))
        assertNull(pick("Sometown", emptyList()))
        val curly = CITY.copy(name = "Sam\u2019s Bay", town = null, address = null)
        assertSame(curly, pick("sam's bay", listOf(curly)))
        assertSame(curly, pick("Sams Bay", listOf(curly)))
    }

    @Test fun `the box is round the phone and doesn't say where in it that is`() {
        assertEquals(Box(54.5, 2.0, 56.5, 5.0), boxAround(55.5, 3.5))
        assertEquals(boxAround(55.4, 3.4), boxAround(55.6, 3.6))
        assertEquals(Box(88.5, 178.5, 90.0, 180.0), boxAround(89.4, 179.9))
    }

    // What was looked for, and what has yet to be found.
    private val looks = mutableListOf<Pair<Box?, (List<Candidate>) -> Unit>>()
    private val due = mutableListOf<Pair<Long, () -> Unit>>()
    private var near: Spot? = Spot(55.5, 3.5, 10.0, 600.0)
    private val opened = mutableListOf<Way>()
    private val placing = Placing({ _, box, found -> looks += box to found }, { wait, what -> due += wait to what }, { near })

    /** Runs what is due at once, and with [late] what waits too. */
    private fun pass(late: Boolean = false) {
        while (true) {
            val next = due.firstOrNull { it.first == 0L } ?: (if (late) due.firstOrNull() else null) ?: break
            due -= next
            next.second()
        }
    }

    private val asked = Way("Sometown", "driving", null, null)

    @Test fun `a name is looked for round about and everywhere, and opened at the point under its own name`() {
        placing.place(asked) { opened += it }
        assertEquals(listOf(Box(54.5, 2.0, 56.5, 5.0), null), looks.map { it.first })
        looks[0].second(listOf(STREET))
        pass()
        // The street round the corner isn't the city.
        assertEquals(0, opened.size)
        looks[1].second(listOf(CITY))
        pass(late = true)
        assertEquals(listOf(listOf("Sometown", "driving", 55.5, 3.25)), opened.map { listOf(it.name, it.mode, it.latitude, it.longitude) })
    }

    @Test fun `with no idea where the phone is it is only looked for everywhere`() {
        near = null
        placing.place(asked) { opened += it }
        assertEquals(listOf(null), looks.map { it.first })
        looks.single().second(listOf(CITY))
        pass()
        assertEquals(55.5, opened.single().latitude)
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

    @Test fun `a place whose point the brain gave isn't looked for`() {
        val work = Way("Work", "driving", 55.25, 3.5)
        placing.place(work) { opened += it }
        assertSame(work, opened.single())
        assertEquals(0, looks.size + due.size)
    }
}
