package nova.phone.drive

import java.io.File

/** A device the phone is paired with. Neither of the two is ever to be logged, so this has no text of its own. */
class Paired(val address: String, val name: String)

internal fun carId(salt: ByteArray, address: String): String = ""

class Cars(
    private val file: File, private val unlocked: () -> Boolean, private val paired: () -> List<Paired>?,
    private val send: (ByteArray) -> Boolean,
) {
    @Volatile var onChanged: () -> Unit = {}
    fun connected() {}
    fun changed() {}
    fun picked(id: String) {}
    fun isCar(address: String): Boolean = false
    fun address(): String? = null
    fun any(): Boolean = false
}

class CarWatch(private val tell: (Boolean) -> Unit) {
    fun link(up: Boolean, low: Boolean) {}
    fun sound(here: Boolean) {}
}
