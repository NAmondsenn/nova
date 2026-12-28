package nova.phone.drive

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioDeviceInfo
import nova.phone.writeWhole
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.security.SecureRandom

/** The most devices the brain takes, and the longest name of one, as voice_assistant/protocol.py and remote.py have them. */
private const val MOST = 50
private const val LONGEST_NAME = 200

/** The size of the salt, in bytes, and how much of what comes of it and an address is the id, in hex digits. */
private const val SALT = 32
private const val ID = 16

/** A device the phone is paired with. Neither of the two is ever to be logged, so this has no text of its own. */
class Paired(val address: String, val name: String)

/**
 * What the brain knows a paired device by. The [salt] never leaves the phone, so that nobody can try all the
 * addresses there are until one of them gives this id.
 */
internal fun carId(salt: ByteArray, address: String): String =
    MessageDigest.getInstance("SHA-256").digest(salt + address.toByteArray()).toHexString().take(ID)

/**
 * Which of the paired devices is the user's car. He picks it on Nova's settings page, so the brain is given their
 * names, each with an id which only this phone can turn into an address again. What he picked is kept in [file]
 * with the salt of those ids, as a drive may start with no link.
 *
 * [unlocked] is whether the phone has been unlocked since it was turned on, before which the file isn't to be seen.
 * [paired] gives the devices, or null while they can't be told, and [send] sends the brain a list of them, or says
 * false if there is no link. It is called with this locked, so it mustn't wait. All here is for any thread.
 */
class Cars(
    private val file: File, private val unlocked: () -> Boolean, private val paired: () -> List<Paired>?,
    private val send: (ByteArray) -> Boolean,
) {
    // Null until they have been read or made.
    private var salt: ByteArray? = null
    private var car = ""

    // The list the brain was last given on this connection.
    private var told: String? = null

    /** Called when the car or the devices may have changed, from whichever thread that was on. It mustn't wait. */
    @Volatile var onChanged: () -> Unit = {}

    /** There is a new connection, on which the brain has been told nothing yet. */
    @Synchronized fun connected() {
        told = null
        tell()
    }

    /** The devices may be others now, or the permission to see them has been given. */
    fun changed() {
        synchronized(this) { tell() }
        onChanged()
    }

    /** The brain says which one the user has picked, by its id, or "" for none. It does so with every state. */
    fun picked(id: String) {
        synchronized(this) {
            if (salt() == null || id == car) return
            car = id
            save()
        }
        onChanged()
    }

    /** Whether that address is the car's. */
    @Synchronized fun isCar(address: String): Boolean {
        val salt = salt() ?: return false
        return car.isNotEmpty() && carId(salt, address) == car
    }

    /** The car's address, or null if there is none among the paired devices, or they can't be told now. */
    fun address(): String? = paired()?.firstOrNull { isCar(it.address) }?.address

    /** The same, where [last] was the car's before, which it stays while that can't be told. */
    fun addressAfter(last: String?): String? = address() ?: last.takeIf { any() }

    /**
     * Whether there is a car to drive with. One which the phone is no longer paired with is none, or every drive would
     * be a walk without a word of why. While that can't be told, as with Bluetooth off, what he picked is believed.
     */
    fun any(): Boolean {
        val devices = paired()
        return synchronized(this) {
            salt() != null && car.isNotEmpty() && (devices == null || devices.any { isCar(it.address) })
        }
    }

    // With this locked

    private fun tell() {
        val salt = salt() ?: return
        // In an order of their own, as Android gives them in any, which would look like a change.
        val devices = paired()?.filter { it.name.isNotBlank() }?.sortedWith(compareBy({ it.name }, { it.address })) ?: return
        val list = JSONArray()
        for (one in devices.take(MOST)) {
            list.put(JSONObject().put("id", carId(salt, one.address)).put("name", one.name.take(LONGEST_NAME)))
        }
        val text = list.toString()
        if (text != told && send(text.toByteArray())) told = text
    }

    /** The salt, with the car read as well, or null while neither can be. */
    private fun salt(): ByteArray? {
        salt?.let { return it }
        // Before the first unlock the file looks as if there were none, and another salt would make every id another.
        if (!unlocked()) return null
        if (file.exists()) {
            try {
                val saved = JSONObject(file.readText())
                val kept = saved.getString("salt").hexToByteArray()
                car = saved.getString("car")
                return kept.also { salt = it }
            } catch (e: IOException) {
                // For now only, perhaps.
                return null
            } catch (e: JSONException) {
                // It makes no sense, and never will. The user has to pick his car again.
            } catch (e: IllegalArgumentException) {
                // The same, of the salt.
            }
        }
        return ByteArray(SALT).also {
            SecureRandom().nextBytes(it)
            salt = it
            save()
        }
    }

    private fun save() = try {
        file.parentFile?.mkdirs()
        writeWhole(file, JSONObject().put("salt", salt!!.toHexString()).put("car", car).toString())
    } catch (e: IOException) {
        // The phone is full, say. It holds for as long as the app runs, and he may have to pick his car again after.
    }
}

/** Android's types of a device which plays over Bluetooth's low energy. */
private val LOW_ENERGY = setOf(AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_BLE_BROADCAST)

/** How long after the start of a drive, and after the car is off Android's list, that is looked at, in milliseconds. */
private const val LOOK = 10_000L

/**
 * Whether the car is there, by the two things Android says of it: that its Bluetooth has connected or gone, and that
 * the phone can play through it. The first is the sooner. The second is known at the start of a drive as well, but a
 * car which can't be played through needn't have gone: of all there is on Bluetooth Android lists only the one which
 * plays, which is a passenger's earbuds as soon as they connect. So it says that a car has gone only of one which plays
 * over low energy, of which there is nothing else: that kind of link comes and goes by itself, as with a car which is
 * parked outside, so on its own it says nothing.
 *
 * What is told is passed on at once, by [tell]. A car can go and come within a second as its engine starts, and the
 * drive then pauses and carries on by itself, with what was unlocked as it was. Waiting to see whether the car
 * comes back would keep the microphone open after the user has got out.
 *
 * It may have gone with nobody told: in the moment before the drive began, or with word that it plays coming after that
 * of its going. So [LOOK] after either could show, it is looked at whether anything which plays is connected by
 * Bluetooth at all, as [unplugged] says, by when an engine has long started. With earbuds connected that can't tell.
 *
 * For one thread, on which [later] runs something after so many milliseconds. It gives what takes that back.
 */
class CarWatch(
    private val later: (Long, () -> Unit) -> (() -> Unit), private val unplugged: () -> Boolean, private val tell: (Boolean) -> Unit,
) {
    private var plays = false

    // Whether it last did so over low energy alone.
    private var low = false

    // Takes back the look which is to come.
    private var takeBack: () -> Unit = {}

    /** A drive starts. */
    fun begin() = lookLater()

    /**
     * The user has picked another car, which the phone can play through as [types], or none at all. Nobody says any
     * more of the last one that it goes, so whether there is a car is told anew.
     */
    fun picked(types: Set<Int>) {
        plays = types.isNotEmpty()
        low = plays && LOW_ENERGY.containsAll(types)
        tell(plays)
        lookLater()
    }

    /** The drive is over, and nothing is looked at any more. */
    fun over() = takeBack()

    private fun lookLater() {
        takeBack()
        takeBack = later(LOOK) {
            // A car which plays over low energy isn't among what that knows of, and is off the list as it goes.
            if (!low && unplugged()) tell(false)
        }
    }

    /** The phone's Bluetooth is off, of which a link needn't say anything as it goes. */
    fun off() = tell(false)

    /** The car's Bluetooth is [up] or gone, by a link which is of low energy or not. */
    fun link(up: Boolean, low: Boolean) {
        if (low) return
        // Its going will be heard from here on, and what it plays by may take longer than its link to be back.
        if (up) takeBack()
        tell(up)
    }

    /**
     * As which of Android's [types] the phone can play through the car now, or none. Only a change counts, as Android
     * takes it off its list a while after the car has gone, and says what is on it whenever anything else comes or goes.
     */
    fun sound(types: Set<Int>) {
        val here = types.isNotEmpty()
        if (here) low = LOW_ENERGY.containsAll(types)
        if (here == plays) return
        plays = here
        if (here || low) tell(here) else lookLater()
    }
}

/** Whether the phone's Bluetooth is on. That is for anyone to know, unlike what it is connected to. */
fun bluetoothOn(context: Context) = context.getSystemService(BluetoothManager::class.java)?.adapter?.isEnabled == true

/** The devices the phone is paired with, or null while that can't be told: without the permission, or with Bluetooth off. */
@SuppressLint("MissingPermission")
fun pairedDevices(context: Context): List<Paired>? = try {
    val adapter = context.getSystemService(BluetoothManager::class.java)?.adapter
    // While it is off, Android says that there are none.
    if (adapter == null || !adapter.isEnabled) null
    else adapter.bondedDevices?.map { Paired(it.address, it.alias ?: it.name ?: "") }
} catch (e: SecurityException) {
    null
}

/** Whether nothing which plays or hears is connected by the usual kind of Bluetooth. False if that can't be told. */
@SuppressLint("MissingPermission")
fun nothingPlugged(context: Context): Boolean = try {
    val adapter = context.getSystemService(BluetoothManager::class.java)?.adapter
    adapter != null && listOf(BluetoothProfile.A2DP, BluetoothProfile.HEADSET).all {
        adapter.getProfileConnectionState(it) == BluetoothProfile.STATE_DISCONNECTED
    }
} catch (e: SecurityException) {
    false
}

/** Has [changed] called on Android's main thread when any of that may have changed, for as long as the app runs. */
fun watchPaired(context: Context, changed: () -> Unit) {
    val what = IntentFilter().apply {
        addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED)
        addAction(BluetoothDevice.ACTION_ALIAS_CHANGED)
        addAction(BluetoothDevice.ACTION_NAME_CHANGED)
        addAction(BluetoothAdapter.ACTION_STATE_CHANGED)
    }
    val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = changed()
    }
    // Bluetooth is an app of its own to Android, which one that isn't exported wouldn't hear. No other may send these.
    context.registerReceiver(receiver, what, Context.RECEIVER_EXPORTED)
}
