package nova.phone.wake

/** Something which takes Nova's own voice out of what the microphone hears. All of it is for one thread. */
interface Cleaner {
    /**
     * What is left of the next [chunk] without her, and null while there is nothing of hers to take out.
     * [atNanos] is when its first sample was heard, by System.nanoTime, or later if it was only read then.
     */
    fun clean(chunk: ShortArray, atNanos: Long): ShortArray?

    /** Forgets all it has heard: the next chunk doesn't go on from the last. */
    fun reset()
}

/** Takes Nova's own voice, as the car plays it, out of what the phone's microphone hears. */
class VoiceRemover(private val fitting: (() -> Unit) -> Unit = { it() }) : Cleaner {
    fun played(pcm: ShortArray, rate: Int, atNanos: Long) {}

    override fun clean(chunk: ShortArray, atNanos: Long): ShortArray? = null

    override fun reset() {}
}
