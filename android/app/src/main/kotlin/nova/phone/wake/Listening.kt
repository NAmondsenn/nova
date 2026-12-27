package nova.phone.wake

import nova.phone.talk.Ear
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds

interface Source {
    fun open(): Boolean
    fun read(into: ShortArray): Boolean
    val silenced: Boolean
    fun close()
}

class Woken(val score: Float, val preRoll: ByteArray)

class Listening(
    private val source: Source, private val load: () -> WakeWord?, private val bar: () -> Float,
    private val onWake: (Woken) -> Unit, private val onHearing: (Boolean) -> Unit,
    private val pause: Duration = 1.seconds,
) : Ear {
    fun start() {}
    fun stop() {}
    override fun open(onPiece: (ByteArray) -> Unit) = false
    override fun close() {}
}
