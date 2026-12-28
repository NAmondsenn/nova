package nova.phone.walk

import nova.phone.talk.Ear

/**
 * The microphone of the user's headphones, as Android has it. While it is taken, all the phone plays comes through
 * them at the quality of a call, so nobody may have it for longer than he talks. [take], [letGo] and [back] are for
 * one thread, and the rest for any.
 */
interface Headset {
    /** Whether headphones with a microphone are connected. The user's car never is any. */
    val there: Boolean

    /** Has Android bring it. False if it won't, and then nothing is taken. */
    fun take(): Boolean

    /** Whether it has come, and hasn't gone since. */
    val here: Boolean

    /** Gives all of it back, whether it came or not, and whatever has become of it. */
    fun letGo()

    /** Whether what is played goes to the headphones as music does again, after [letGo]. */
    val back: Boolean

    /** Called when [here] may have changed. It mustn't wait. */
    var onChanged: () -> Unit
}

/** Talk's ear on a walk with headphones on: their own microphone, or [instead]. */
internal class HeadsetEar(
    private val headset: Headset, private val microphone: Ear, private val instead: Ear, private val later: (Long, () -> Unit) -> Unit,
) : Ear {
    val taken get() = false
    val holds get() = false
    var onOver: () -> Unit = {}

    override fun open(onPiece: (ByteArray) -> Unit) = instead.open(onPiece)
    override fun close() = instead.close()
}
