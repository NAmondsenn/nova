package nova.phone.wake

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer

/**
 * Listens for a wake word with openWakeWord's models, as its own Python does (utils.py,
 * _streaming_features, version 0.6.0), so that a model which works at a Pi scores the same here.
 *
 * Each 80 ms of sound becomes rows of a mel spectrogram, the newest 76 rows become one set of 96
 * features, and the newest 16 sets are what the wake word's own model judges.
 *
 * It is made of what is in openWakeWord's melspectrogram.onnx and embedding_model.onnx and in the wake
 * word's own model. Made of anything else, or of models which don't fit each other, it throws an OrtException
 * or a RuntimeException: which of the two depends on what is wrong. It is for one thread at a time.
 */
class WakeWord private constructor(private val models: List<OrtSession>) : AutoCloseable {
    // The newest samples, as many as the next chunk's spectrogram needs of the sound before it.
    private var recent = ShortArray(0)
    private val rows = ArrayDeque<FloatArray>()
    private val features = ArrayDeque<FloatArray>()

    constructor(melspectrogram: ByteArray, embedding: ByteArray, wakeWord: ByteArray) :
            this(sessions(listOf(melspectrogram, embedding, wakeWord))) {
        try {
            tryOut()
        } catch (e: Exception) {
            close()
            throw e
        }
    }

    /**
     * Another, which has heard what this has so far and judges another sound from here on. It takes next to no
     * memory, as it uses this one's models: closing either closes both, and it is for the same thread.
     */
    fun twin() = WakeWord(models).also {
        it.recent = recent
        it.rows += rows
        it.features += features
    }

    /**
     * Hears the next 80 ms, which is [CHUNK] samples at 16 kHz. Gives how sure the model is that the wake
     * word has just been said, from 0 to 1, and 0 until it has heard the second and a bit it judges by.
     */
    fun score(chunk: ShortArray): Float {
        require(chunk.size == CHUNK) { "A chunk is $CHUNK samples, not ${chunk.size}" }
        val sound = recent + chunk
        recent = sound.copyOfRange(maxOf(0, sound.size - BEFORE), sound.size)

        addRows(sound)
        addFeatures()
        return if (features.size < SETS) 0f else judge()
    }

    /** The newest sets of features, oldest first: 16 at most, and fewer until enough has been heard. */
    internal fun features(): Array<FloatArray> = features.toTypedArray()

    /** Forgets everything heard so far. */
    fun reset() {
        recent = ShortArray(0)
        features.clear()
        rows.clear()
        repeat(WINDOW) { rows.addLast(FloatArray(BANDS) { 1f }) }
    }

    override fun close() {
        for (model in models) model.close()
    }

    /** Runs each model once, on silence: the last would else first run after a second, and only then be found not to fit. */
    private fun tryOut() {
        reset()
        score(ShortArray(CHUNK))
        while (features.size < SETS) features.addLast(features.last())
        judge()
        reset()
    }

    private fun addRows(sound: ShortArray) {
        val samples = FloatArray(sound.size) { sound[it].toFloat() }
        val spectrogram = run(models[0], samples, longArrayOf(1, sound.size.toLong()))
        for (start in spectrogram.indices step BANDS) {
            // The scaling openWakeWord puts on what this model says, for the next one.
            rows.addLast(FloatArray(BANDS) { spectrogram[start + it] / 10 + 2 })
        }
        while (rows.size > WINDOW) rows.removeFirst()
    }

    private fun addFeatures() {
        features.addLast(run(models[1], joined(rows, BANDS), longArrayOf(1, WINDOW.toLong(), BANDS.toLong(), 1)))
        while (features.size > SETS) features.removeFirst()
    }

    private fun judge() = run(models[2], joined(features, FEATURES), longArrayOf(1, SETS.toLong(), FEATURES.toLong()))[0]

    private fun joined(parts: Collection<FloatArray>, size: Int): FloatArray {
        val whole = FloatArray(parts.size * size)
        parts.forEachIndexed { index, part -> part.copyInto(whole, index * size) }
        return whole
    }

    /** Gives a model its one input, and takes its one output as a plain list of numbers. */
    private fun run(model: OrtSession, values: FloatArray, shape: LongArray): FloatArray =
        OnnxTensor.createTensor(OrtEnvironment.getEnvironment(), FloatBuffer.wrap(values), shape).use { input ->
            model.run(mapOf(model.inputNames.first() to input)).use { result ->
                val output = (result[0] as OnnxTensor).floatBuffer
                FloatArray(output.remaining()).also { output.get(it) }
            }
        }

    companion object {
        /** The samples in a chunk: 80 ms at 16 kHz. */
        const val CHUNK = 1280

        /** The samples of the sound just before a chunk which its spectrogram needs. */
        private const val BEFORE = 480
        private const val BANDS = 32
        private const val WINDOW = 76
        private const val FEATURES = 96
        private const val SETS = 16

        /** What runs each of the [models], in their order. */
        private fun sessions(models: List<ByteArray>): List<OrtSession> {
            val made = mutableListOf<OrtSession>()
            try {
                for (model in models) made += session(model)
            } catch (e: Exception) {
                for (session in made) session.close()
                throw e
            }
            return made
        }

        // One thread each: they are small, and run twelve times a second for hours on a phone's battery.
        private fun session(model: ByteArray): OrtSession = OrtSession.SessionOptions().use { options ->
            options.setIntraOpNumThreads(1)
            options.setInterOpNumThreads(1)
            OrtEnvironment.getEnvironment().createSession(model, options)
        }
    }
}
