package nova.phone.drive

import nova.phone.link.Message
import org.json.JSONObject
import java.io.File

/** How far a drive has got. [how] is what a link made in it tells the brain of it, or null for a link which is as with no drive. */
enum class Phase(val how: String? = null) {
    OFF,

    /** In the car, listening for the wake word. */
    CAR("car"),

    /** The car has gone and may be back, as after a petrol stop. */
    STOPPED,

    /** With no car, where the user presses to talk. */
    WALK("walk"),
}

/** What the link of a phase which is over is still kept for. */
enum class Parting {
    NONE,

    /** The brain's answer alone. Nova is not to be heard any more. */
    SILENT,

    /** Nova is to say that the drive is over. */
    TO_SAY,

    /** The brain says that it is over, and Nova may be saying the last of it. */
    SAID,
}

/** How long a stop and a walk may last, in minutes. */
data class Limits(val stopMinutes: Int, val walkMinutes: Int)

/**
 * When a drive starts, pauses and ends, and what the brain is told of it.
 */
class Drive(
    private val now: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val send: (String, Map<String, Any?>) -> Boolean,
    private val onPhase: (Phase) -> Unit,
    private val onParted: () -> Unit,
    private val load: () -> Limits?,
    private val keep: (Limits) -> Unit,
) {
    @Volatile var phase = Phase.OFF
        private set

    @Volatile var big = false
        private set

    @Volatile var parting = Parting.NONE
        private set

    @Volatile var onChanged: () -> Unit = {}
    @Volatile var onChallenge: (how: String, challenge: ByteArray, answer: (ByteArray) -> Unit) -> Unit = { _, _, _ -> }
    @Volatile var onNoKey: () -> Unit = {}
    @Volatile var onKeyKept: () -> Unit = {}

    fun start(carHere: Boolean) {}
    fun car(here: Boolean) {}
    fun headset(here: Boolean) {}
    fun end() {}
    fun unlock() {}
    fun key(public: ByteArray) {}
    fun connected(driving: Boolean) {}
    fun lost() {}
    fun take(message: Message) {}
    fun limits(stopMinutes: Int, walkMinutes: Int) {}
    fun longer() {}
    fun talking(on: Boolean) {}
    fun leave() {}
}

/** What [from] says of the two, or null unless it says both and they make sense. */
internal fun limitsIn(from: JSONObject): Limits? = null

/** Those kept in [file], or null if there are none. */
internal fun readLimits(file: File): Limits? = null

internal fun writeLimits(file: File, limits: Limits) {}
