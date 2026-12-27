package nova.phone.drive

import android.media.AudioDeviceInfo
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

private const val CAR = "00:11:22:33:44:55"
private const val BUDS = "66:77:88:99:AA:BB"

class BluetoothTest {
    @get:Rule val folder = TemporaryFolder()

    private val file by lazy { File(folder.root, "app/bluetooth.json") }

    // What the phone is paired with, or null while Android won't say, and what was sent to the brain, if it is there.
    private var paired: List<Paired>? = listOf(Paired(CAR, "Example Car"), Paired(BUDS, "Zoé's earphones"))
    private var linked = false
    private val sent = mutableListOf<String>()
    private var unlocked = true
    private var changes = 0

    /** What the app does each time it starts. */
    private fun cars() = Cars(file, { unlocked }, { paired }, { list ->
        if (linked) sent += String(list)
        linked
    }).apply { onChanged = { changes++ } }

    private fun Cars.connect() {
        linked = true
        connected()
    }

    private fun ids(list: String) = JSONArray(list).let { all ->
        (0 until all.length()).associate { all.getJSONObject(it).getString("name") to all.getJSONObject(it).getString("id") }
    }

    @Test fun `an id is made of the salt and the address, as sixteen hex digits`() {
        val salt = ByteArray(32) { it.toByte() }
        assertEquals("cffafa39d557fcb8", carId(salt, CAR))
        assertNotEquals(carId(salt, CAR), carId(salt, BUDS))
        assertNotEquals(carId(salt, CAR), carId(ByteArray(32), CAR))
    }

    @Test fun `the salt is made once and kept, and each phone has its own`() {
        cars().connect()
        cars().connect()
        assertEquals(ids(sent[0]), ids(sent[1]))
        assertTrue(ids(sent[0]).values.all { Regex("[0-9a-f]{16}").matches(it) })
        file.delete()
        cars().connect()
        assertNotEquals(ids(sent[0]), ids(sent[2]))
    }

    @Test fun `the list goes out on each connection and as it changes, and not otherwise`() {
        val cars = cars()
        cars.changed()
        assertEquals(0, sent.size)
        cars.connect()
        assertEquals(setOf("Example Car", "Zoé's earphones"), ids(sent.single()).keys)
        // Android says that something is new for much which isn't, gives them in any order, and the brain says the
        // car with each state.
        cars.changed()
        paired = paired!!.reversed()
        cars.changed()
        cars.picked(ids(sent[0]).getValue("Example Car"))
        assertEquals(1, sent.size)
        paired = paired!! + Paired("12:34:56:78:9A:BC", "A watch")
        cars.changed()
        assertEquals(2, sent.size)
        cars.connect()
        assertEquals(sent[1], sent[2])
        assertEquals(3, sent.size)
    }

    @Test fun `without the permission nothing is sent, and the list is as soon as it is given`() {
        val given = paired
        paired = null
        val cars = cars()
        cars.connect()
        cars.changed()
        assertEquals(0, sent.size)
        paired = given
        cars.changed()
        assertEquals(2, ids(sent.single()).size)
    }

    @Test fun `a list which didn't get out goes on the next connection`() {
        val cars = cars()
        cars.connect()
        linked = false
        paired = listOf(Paired(CAR, "Example Car"))
        cars.changed()
        cars.connect()
        assertEquals(2, sent.size)
        assertEquals(setOf("Example Car"), ids(sent[1]).keys)
    }

    @Test fun `the brain gets no more than it takes, and no address`() {
        paired = (10..99).map { Paired("00:11:22:33:44:$it", "Device $it".padEnd(300, 'x')) } + Paired(CAR, " ")
        cars().connect()
        val names = ids(sent.single()).keys
        assertEquals(50, names.size)
        assertTrue(names.all { it.length == 200 })
        assertFalse("00:11" in sent.single())
        // Nor in what a log or a report of a crash would show of one.
        assertFalse("00:11" in Paired(CAR, "Example Car").toString() || "Car" in Paired(CAR, "Example Car").toString())
    }

    @Test fun `the car is known by its address once he has picked it, by the next run of the app too`() {
        val cars = cars()
        assertFalse(cars.any())
        assertNull(cars.address())
        cars.connect()
        cars.picked("")
        assertFalse(cars.any() || cars.isCar(CAR))
        cars.picked(ids(sent[0]).getValue("Example Car"))
        assertTrue(cars.any() && cars.isCar(CAR))
        assertFalse(cars.isCar(BUDS))
        assertEquals(CAR, cars.address())
        assertEquals(1, changes)
        linked = false
        val next = cars()
        assertEquals(CAR, next.address())
        assertTrue(next.any() && next.isCar(CAR))
        next.picked("")
        assertFalse(cars().any())
    }

    @Test fun `a car which the phone isn't paired with is none, unless that can't be told`() {
        val cars = cars()
        cars.connect()
        cars.picked("00112233445566aa")
        assertFalse(cars.any())
        assertNull(cars.address())
        // With Bluetooth off, say.
        paired = null
        assertTrue(cars.any())
        assertNull(cars.address())
    }

    @Test fun `before the first unlock nothing is read or made`() {
        cars().connect()
        val before = ids(sent.single())
        unlocked = false
        val cars = cars()
        cars.connect()
        cars.picked(before.getValue("Example Car"))
        assertFalse(cars.any() || cars.isCar(CAR))
        assertEquals(1, sent.size)
        unlocked = true
        cars.connect()
        assertEquals(before, ids(sent[1]))
    }

    @Test fun `a file which makes no sense is made anew`() {
        file.parentFile!!.mkdirs()
        for (text in listOf("", "{}", """{"salt": "no", "car": ""}""", """{"salt": "00ff"}""")) {
            file.writeText(text)
            sent.clear()
            cars().connect()
            cars().connect()
            assertEquals(text, 2, ids(sent[0]).size)
            assertEquals(text, sent[0], sent[1])
        }
    }

    // Whether the car is there

    private val told = mutableListOf<Boolean>()
    private val watch = CarWatch { told += it }

    // As which types Android lists it, if at all.
    private val classic = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO)
    private val low = setOf(AudioDeviceInfo.TYPE_BLE_HEADSET)
    private val none = emptySet<Int>()

    @Test fun `the car is there and gone as its Bluetooth says, however soon after one another`() {
        watch.link(up = true, low = false)
        watch.sound(classic)
        told.clear()
        // The engine starts, and Android takes a while to have it off its list of what plays.
        watch.link(up = false, low = false)
        watch.sound(classic)
        watch.link(up = true, low = false)
        assertEquals(listOf(false, true), told)
    }

    @Test fun `that it plays only counts as it changes, and that it no longer does isn't its going`() {
        watch.sound(none)
        assertEquals(0, told.size)
        watch.sound(classic)
        watch.sound(setOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP))
        assertEquals(listOf(true), told)
        // It has gone, and something else is plugged in before Android has noticed.
        watch.link(up = false, low = false)
        watch.sound(classic)
        watch.sound(none)
        assertEquals(listOf(true, false), told)
        watch.sound(classic)
        assertEquals(listOf(true, false, true), told)
    }

    @Test fun `earbuds which take the sound over leave the car where it is`() {
        for (types in listOf(classic, setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO), classic + low)) {
            watch.link(up = true, low = false)
            watch.sound(types)
            told.clear()
            // Android only lists the one which plays, and the car's link is still up.
            watch.sound(none)
            assertEquals("$types", 0, told.size)
            watch.link(up = false, low = false)
            assertEquals("$types", listOf(false), told)
        }
    }

    @Test fun `with Bluetooth turned off the car has gone, whatever it plays by`() {
        for (types in listOf(classic, low)) {
            watch.sound(types)
            told.clear()
            watch.off()
            assertEquals("$types", listOf(false), told)
            watch.sound(none)
        }
    }

    @Test fun `a link of low energy says nothing by itself`() {
        watch.link(up = true, low = true)
        assertEquals(0, told.size)
        watch.sound(low)
        watch.link(up = false, low = true)
        assertEquals(listOf(true), told)
        // What such a car plays with does.
        watch.sound(none)
        assertEquals(listOf(true, false), told)
    }
}
