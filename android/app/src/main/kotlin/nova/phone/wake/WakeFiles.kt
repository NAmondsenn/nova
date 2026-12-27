package nova.phone.wake

import ai.onnxruntime.OrtException
import nova.phone.link.Message
import nova.phone.talk.text
import nova.phone.writeWhole
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** openWakeWord's two models, which every wake word needs, and the wake word's own, as [WakeWord] takes them. */
private val NAMES = listOf("melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx")

/** The most one of them may be, in bytes: far more than any is, so that a mistake can't use up the phone's memory. */
private const val LARGEST = 20_000_000

/**
 * What the phone listens for its wake word with. The brain says which files those are in its state's
 * app.drive.wake, and gives them a piece at a time, as voice_assistant/protocol.py has it. They are kept in
 * [folder], so that a drive needs no link to begin. They are fetched into memory, and only once all which are
 * new are there and are what the brain said do they take the places of the last ones.
 *
 * [connected], [wanted] and [take] are for the link's thread, in the order the link said things, and [send] is
 * called on it, giving false if there is no link. [load] and [ready] are for any thread.
 */
class WakeFiles(private val folder: File, private val send: (String, Map<String, Any?>) -> Boolean) {
    private data class Wanted(val size: Int, val sha256: String)

    // From here to the next blank line, for the link's thread alone. What the brain last said it has, or nothing.
    private var wanted = mapOf<String, Wanted>()

    // Those of them which are here whole, and what there is of the next.
    private val fetched = mutableMapOf<String, ByteArray>()
    private val part = ByteArrayOutputStream()

    // Whether a piece has been asked for which hasn't come. One at a time, as each holds the brain up from
    // saying anything else to this phone.
    private var asked = false

    // The files which came with the wrong checksum, and whether these are given up until the brain has others.
    private val wrong = mutableSetOf<String>()
    private var givenUp = false

    // The checksum of each file in the folder, or null until it has been looked at.
    private var kept: Map<String, String?>? = null

    // Held while the folder's files are replaced, and while they are read to listen with.
    private val disk = ReentrantLock()

    // Whether what is in the folder turned out not to be models which can be used, which another look wouldn't change.
    @Volatile private var useless = false

    /** Whether there is all it takes to listen. */
    val ready get() = !useless && NAMES.all { File(folder, it).isFile }

    /** The link was made anew: what was asked for on the last one won't come. To be called before that link's first state. */
    fun connected() {
        asked = false
    }

    /** The brain's state has come, with [files] as its app.drive.wake, or null for none, which leaves the phone what it has. */
    fun wanted(files: JSONObject?) {
        val list = listIn(files)
        if (list != wanted) {
            wanted = list
            fetched.clear()
            part.reset()
            wrong.clear()
            asked = false
            givenUp = false
        }
        goOn()
    }

    /** The brain sent a message, of which only wake_file is for this. */
    fun take(message: Message) {
        if (message.type != "wake_file") return
        val name = next() ?: return
        if (message.fields.text("name") != name) return
        if (message.fields.has("problem")) {
            // The brain's files have changed, and its next state says what they are now.
            asked = false
            return
        }
        // One asked for of an earlier list, say.
        if (message.fields.opt("from") != part.size() || message.payload.isEmpty()) return
        asked = false
        part.writeBytes(message.payload)
        val file = wanted.getValue(name)
        if (part.size() >= file.size) {
            val whole = part.toByteArray()
            part.reset()
            if (sha256(whole) == file.sha256) {
                fetched[name] = whole
            } else if (!wrong.add(name)) {
                // A second time isn't chance, and it would go on for ever.
                giveUp()
            }
        }
        goOn()
    }

    /** What to listen with, or null if there is nothing which can be used. It reads some megabytes, and takes a moment. */
    fun load(): WakeWord? = disk.withLock {
        if (!ready) return null
        try {
            val (melspectrogram, embedding, wakeWord) = NAMES.map { File(folder, it).readBytes() }
            WakeWord(melspectrogram, embedding, wakeWord)
        } catch (e: IOException) {
            null
        } catch (e: OrtException) {
            useless = true
            null
        } catch (e: RuntimeException) {
            // They are models, and one gives something else than the next can take.
            useless = true
            null
        }
    }

    /** The first file which isn't here yet as the brain has it, or null if there is none to fetch. */
    private fun next(): String? {
        if (givenUp || wanted.isEmpty()) return null
        val has = kept ?: NAMES.associateWith(::checksum).also { kept = it }
        return NAMES.firstOrNull { it !in fetched && has[it] != wanted.getValue(it).sha256 }
    }

    /** Asks for the next piece, or once there is none left puts the new files in their places. */
    private fun goOn() {
        if (asked) return
        val name = next()
        if (name != null) {
            asked = send("wake_file", mapOf("name" to name, "from" to part.size()))
        } else if (fetched.isNotEmpty()) {
            replace()
        }
    }

    private fun replace() {
        // To be looked at again, so that what is there is known and not supposed.
        kept = null
        try {
            disk.withLock {
                folder.mkdirs()
                for ((name, bytes) in fetched) writeWhole(File(folder, name), bytes)
                useless = false
            }
            fetched.clear()
        } catch (e: IOException) {
            // The phone is full, say. Each state would have it all fetched again, only for the same to happen.
            giveUp()
        }
    }

    private fun giveUp() {
        givenUp = true
        fetched.clear()
    }

    private fun checksum(name: String): String? = try {
        sha256(File(folder, name).readBytes())
    } catch (e: IOException) {
        // It isn't there, or can't be read, and either way has to be fetched.
        null
    }

    private fun sha256(of: ByteArray) = MessageDigest.getInstance("SHA-256").digest(of).toHexString()

    /**
     * What the brain says of the phone's files, by their names, or nothing unless it says it of all of them.
     * A name of the brain's is only ever compared with those, and never made into a path.
     */
    private fun listIn(files: JSONObject?): Map<String, Wanted> {
        val list = files?.optJSONArray("files") ?: return emptyMap()
        val found = mutableMapOf<String, Wanted>()
        for (at in 0 until list.length()) {
            val one = list.optJSONObject(at) ?: continue
            val name = one.text("name") ?: continue
            val size = one.opt("size")
            val sha256 = one.text("sha256")
            if (name in NAMES && size is Int && size in 1..LARGEST && sha256 != null) found[name] = Wanted(size, sha256)
        }
        return if (found.size == NAMES.size) found else emptyMap()
    }
}
