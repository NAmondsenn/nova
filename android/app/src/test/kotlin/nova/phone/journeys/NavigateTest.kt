package nova.phone.journeys

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

private fun way(name: String = "Work", mode: String = "driving", spot: Boolean = true) =
    Way(name, mode, if (spot) 55.25 else null, if (spot) 3.5 else null)

class NavigateTest {
    private class PretendDesk : Desk {
        var apps = setOf(MapApp.WAZE, MapApp.MAPS)
        override var seen = true
        override var inFront = true
        override var onTop = false
        var takes = setOf(MapApp.WAZE, MapApp.MAPS)
        var notifications = true
        val opened = mutableListOf<Pair<MapApp, String>>()
        val notified = mutableListOf<Pair<MapApp, String>>()

        override fun has(app: MapApp) = app in apps

        override fun open(app: MapApp, address: String): Boolean {
            if (app in takes) opened += app to address
            return app in takes
        }

        override fun notify(app: MapApp, name: String, address: String): Boolean {
            if (notifications) notified += app to name
            return notifications
        }
    }

    private val desk = PretendDesk()
    private var wanted = 0
    private val opener = Opener(desk) { wanted++ }

    private fun came(app: String, shown: String) = mapOf<String, Any?>("app" to app, "shown" to shown)

    @Test fun `each app is opened navigating there, by the address its maker gives`() {
        assertEquals("https://waze.com/ul?ll=55.250000,3.500000&navigate=yes", addressOf(MapApp.WAZE, way()))
        assertEquals("google.navigation:q=55.250000,3.500000&mode=w", addressOf(MapApp.MAPS, way(mode = "walking")))
        assertEquals("google.navigation:q=55.250000,3.500000&mode=b", addressOf(MapApp.MAPS, way(mode = "cycling")))
        assertEquals("google.navigation:q=55.250000,3.500000&mode=d", addressOf(MapApp.MAPS, way()))
        assertEquals("https://www.google.com/maps/dir/?api=1&destination=55.250000,3.500000&travelmode=transit&dir_action=navigate",
            addressOf(MapApp.MAPS, way(mode = "transit")))
    }

    @Test fun `a place with no more than a name goes by that, and nothing in one can add to the address`() {
        val pub = way("Fox & Hounds, 1/2 Main St?", "walking", spot = false)
        val name = "Fox%20%26%20Hounds%2C%201%2F2%20Main%20St%3F"
        assertEquals("google.navigation:q=$name&mode=w", addressOf(MapApp.MAPS, pub))
        assertEquals("https://waze.com/ul?q=$name&navigate=yes", addressOf(MapApp.WAZE, pub))
    }

    @Test fun `what the brain asks is read, and nothing which makes no sense`() {
        val (app, read) = wayIn(JSONObject("""{"app": "waze", "name": "Work", "mode": "driving", "latitude": 55.25, "longitude": 3.5}"""))!!
        assertEquals(listOf(MapApp.WAZE, "Work", "driving", 55.25, 3.5), listOf(app, read.name, read.mode, read.latitude, read.longitude))
        // Half a place is none, so it goes by its name.
        val (_, half) = wayIn(JSONObject("""{"app": "maps", "name": "the station", "mode": "transit", "latitude": 55}"""))!!
        assertNull(half.latitude)
        assertNull(half.metres)
        val (_, far) = wayIn(JSONObject("""{"app": "waze", "name": "the station", "mode": "driving", "metres": 10300}"""))!!
        assertEquals(10_300.0, far.metres!!, 0.0)
        for (wrong in listOf("0", "-5", "\"far\"", "null")) {
            assertNull(wayIn(JSONObject("""{"app": "waze", "name": "Work", "metres": $wrong}"""))!!.second.metres)
        }
        for (wrong in listOf("""{"name": "Work"}""", """{"app": "browser", "name": "Work"}""", """{"app": "waze", "name": " "}""", """{"app": "waze"}""")) {
            assertNull(wrong, wayIn(JSONObject(wrong)))
        }
    }

    @Test fun `with Nova in front, or allowed on top, it is opened`() {
        for ((front, top) in listOf(true to false, false to true, true to true)) {
            desk.inFront = front
            desk.onTop = top
            assertEquals(came("waze", "open"), opener.open(MapApp.WAZE, way()))
        }
        assertEquals(List(3) { MapApp.WAZE to addressOf(MapApp.WAZE, way()) }, desk.opened)
        assertEquals(0, desk.notified.size + wanted)
    }

    @Test fun `behind another app it is left in a notification, and that Nova could be on top is noted`() {
        desk.inFront = false
        assertEquals(came("waze", "notification") + ("on_top" to false), opener.open(MapApp.WAZE, way()))
        assertEquals(listOf(MapApp.WAZE to "Work"), desk.notified)
        assertEquals(1, wanted)
        assertEquals(0, desk.opened.size)
    }

    @Test fun `with the phone locked it is left in a notification, whatever is allowed`() {
        desk.seen = false
        for ((front, top) in listOf(false to false, false to true, true to false)) {
            desk.inFront = front
            desk.onTop = top
            // Being on top would change nothing, so nothing is said of it.
            assertEquals(came("waze", "notification"), opener.open(MapApp.WAZE, way()))
        }
        assertEquals(0, desk.opened.size + wanted)
    }

    @Test fun `without Waze it is Maps, with an address of its own, and without either nothing`() {
        desk.apps = setOf(MapApp.MAPS)
        assertEquals(came("maps", "open"), opener.open(MapApp.WAZE, way()))
        assertEquals(listOf(MapApp.MAPS to "google.navigation:q=55.250000,3.500000&mode=d"), desk.opened)
        desk.apps = setOf(MapApp.WAZE)
        assertEquals(came("maps", "none"), opener.open(MapApp.MAPS, way()))
        desk.apps = emptySet()
        assertEquals(came("waze", "none"), opener.open(MapApp.WAZE, way()))
        assertEquals(1, desk.opened.size + desk.notified.size)
    }

    @Test fun `where Waze is there and won't take the address it is Maps`() {
        desk.takes = setOf(MapApp.MAPS)
        assertEquals(came("maps", "open"), opener.open(MapApp.WAZE, way()))
        assertEquals(listOf(MapApp.MAPS to "google.navigation:q=55.250000,3.500000&mode=d"), desk.opened)
    }

    @Test fun `what can be neither opened nor shown is said to be neither`() {
        desk.takes = emptySet()
        assertEquals(came("waze", "none"), opener.open(MapApp.WAZE, way()))
        desk.inFront = false
        desk.notifications = false
        assertEquals(came("waze", "none"), opener.open(MapApp.WAZE, way()))
        assertEquals(0, wanted)
    }
}
