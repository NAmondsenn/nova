package nova.phone.wake

class WakeWord(melspectrogram: ByteArray, embedding: ByteArray, wakeWord: ByteArray) : AutoCloseable {
    fun score(chunk: ShortArray): Float = -1f
    internal fun features(): Array<FloatArray> = arrayOf(FloatArray(0))
    fun reset() {}
    override fun close() {}

    companion object {
        const val CHUNK = 1280
    }
}
