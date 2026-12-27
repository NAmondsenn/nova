package nova.phone.wake

import nova.phone.link.Message
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.security.MessageDigest

/** How much of a file the brain gives at a time. */
private const val PIECE = 262_144

private const val MEL = "melspectrogram.onnx"
private const val EMBEDDING = "embedding_model.onnx"
private const val WORD = "hey_nova.onnx"

/** Each test plays the brain, which has [brains] and is asked for pieces of them. */
class WakeFilesTest {
    @get:Rule val root = TemporaryFolder()
    private val folder by lazy { File(root.root, "wake") }

    private data class Asked(val name: String, val from: Int)

    private val asked = mutableListOf<Asked>()
    private var answered = 0

    // Whether what is sent goes.
    private var reachable = true

    private val files by lazy { read() }
    private var brains = mapOf(MEL to some(1, 10), EMBEDDING to some(2, 20), WORD to some(3, 30))

    private fun read() = WakeFiles(folder) { type, fields ->
        assertEquals("wake_file", type)
        assertEquals(setOf("name", "from"), fields.keys)
        if (reachable) asked += Asked(fields["name"] as String, fields["from"] as Int)
        reachable
    }

    private fun some(what: Int, size: Int) = ByteArray(size) { (it * 7 + what).toByte() }

    private fun sha256(of: ByteArray) = MessageDigest.getInstance("SHA-256").digest(of).toHexString()

    /** What the brain's state says of its files. */
    private fun listed(of: Map<String, ByteArray> = brains) = JSONObject(mapOf("word" to "Hey Nova",
        "files" to of.map { (name, bytes) -> mapOf("name" to name, "size" to bytes.size, "sha256" to sha256(bytes)) }))

    /** Answers the oldest question which hasn't been. */
    private fun answer() {
        val ask = asked[answered++]
        val file = brains.getValue(ask.name)
        files.take(Message("wake_file", JSONObject().put("name", ask.name).put("from", ask.from),
            file.copyOfRange(ask.from, minOf(ask.from + PIECE, file.size))))
    }

    private fun answerAll() {
        while (answered < asked.size) {
            assertEquals("More than one was asked for at once", answered + 1, asked.size)
            answer()
        }
    }

    private fun onPhone() = folder.listFiles().orEmpty().associate { it.name to it.readBytes().toList() }

    private fun assertHas(files: Map<String, ByteArray>) = assertEquals(files.mapValues { it.value.toList() }, onPhone())

    @Test fun `files come in pieces, are checked whole and only then replace the last ones`() {
        assertFalse(files.ready)
        files.wanted(listed())
        answerAll()
        assertTrue(files.ready)
        val last = brains
        assertHas(last)

        brains = mapOf(MEL to some(4, PIECE + 1), EMBEDDING to some(5, 2 * PIECE), WORD to some(6, 100))
        asked.clear()
        answered = 0
        files.wanted(listed())
        val pieces = listOf(Asked(MEL, 0), Asked(MEL, PIECE), Asked(EMBEDDING, 0), Asked(EMBEDDING, PIECE), Asked(WORD, 0))
        repeat(pieces.size) {
            assertEquals(pieces.take(it + 1), asked)
            assertHas(last)
            answer()
        }
        assertHas(brains)
        // All of it is there, so another state asks for nothing.
        files.wanted(listed())
        read().wanted(listed())
        assertEquals(pieces, asked)
    }

    @Test fun `only what has changed is fetched, and a brain with no files leaves the phone its own`() {
        files.wanted(listed())
        answerAll()
        asked.clear()
        answered = 0
        files.wanted(null)
        assertTrue(files.ready)
        assertHas(brains)
        brains += WORD to some(9, 40)
        files.wanted(listed())
        answerAll()
        assertEquals(listOf(Asked(WORD, 0)), asked)
        assertHas(brains)
    }

    @Test fun `a piece lost with the link is asked for again from where it was`() {
        brains += MEL to some(1, 3 * PIECE)
        files.wanted(listed())
        answer()
        assertEquals(Asked(MEL, PIECE), asked.last())
        // A state for something else, with that piece on its way.
        files.wanted(listed())
        assertEquals(2, asked.size)

        // The link was lost with it, and the next has a state of its own.
        answered++
        files.connected()
        files.wanted(listed())
        assertEquals(3, asked.size)
        assertEquals(Asked(MEL, PIECE), asked.last())

        // This time as the next was to be asked for.
        reachable = false
        answer()
        assertEquals(3, asked.size)
        reachable = true
        files.connected()
        files.wanted(listed())
        assertEquals(Asked(MEL, 2 * PIECE), asked.last())
        answerAll()
        assertHas(brains)
    }

    @Test fun `a file with the wrong checksum is thrown away and asked for once more, not for ever`() {
        files.wanted(listed())
        answerAll()
        val last = brains
        asked.clear()
        answered = 0

        brains += WORD to some(8, 50)
        val wrong = listed(brains + (WORD to some(9, 50)))
        files.wanted(wrong)
        answerAll()
        files.connected()
        files.wanted(wrong)
        assertEquals(List(2) { Asked(WORD, 0) }, asked)
        assertHas(last)

        // One which came wrong only once, and another list, which starts afresh.
        val right = brains
        val next = listed()
        brains += WORD to some(9, 50)
        files.wanted(next)
        answer()
        brains = right
        answerAll()
        assertEquals(4, asked.size)
        assertHas(right)
    }

    @Test fun `what the brain no longer has is asked for as it next says what it has`() {
        files.wanted(listed())
        files.take(Message("wake_file", JSONObject().put("name", MEL).put("problem", "gone")))
        answered++
        assertEquals(1, asked.size)
        brains += MEL to some(7, 70)
        files.wanted(listed())
        answerAll()
        assertHas(brains)
    }

    @Test fun `a piece which wasn't asked for is passed over`() {
        val piece = JSONObject().put("name", MEL).put("from", 0)
        files.take(Message("wake_file", piece, some(1, 10)))
        files.wanted(listed())
        files.take(Message("wake_file", JSONObject().put("name", WORD).put("from", 0), some(3, 30)))
        files.take(Message("wake_file", JSONObject().put("name", MEL).put("from", 5), some(3, 30)))
        files.take(Message("wake_file", piece))
        files.take(Message("phrase", piece, some(3, 30)))
        assertEquals(1, asked.size)
        answerAll()
        assertHas(brains)
    }

    @Test fun `a list which isn't of the phone's three files is passed over`() {
        val other = brains - WORD
        for (list in listOf(listed(other), listed(other + ("../hey_nova.onnx" to some(3, 30))), JSONObject(),
                JSONObject(mapOf("files" to listOf(1, "a")))) + listOf(0, -1, 2_000_000_000, "30").map { size ->
                    listed().apply { getJSONArray("files").getJSONObject(2).put("size", size) }
                }) {
            files.wanted(list)
            assertEquals("$list", 0, asked.size)
        }
        assertEquals(emptyList<String>(), root.root.list()!!.toList())
        assertNull(files.load())
    }

    /** One thing of an ONNX file, by its number: a small one, or what others make up. */
    private fun field(number: Int, value: Int) = byteArrayOf((number shl 3).toByte(), value.toByte())
    private fun field(number: Int, vararg parts: ByteArray): ByteArray {
        val all = parts.fold(ByteArray(0)) { before, part -> before + part }
        check(all.size < 128)
        return byteArrayOf((number shl 3 or 2).toByte(), all.size.toByte()) + all
    }

    /** A model which takes what a wake word's does, and gives how big that was, in whole numbers. */
    private fun counting(): ByteArray {
        fun value(name: String, type: Int, vararg sizes: Int) = arrayOf(field(1, name.toByteArray()),
            field(2, field(1, field(1, type), field(2, *sizes.map { field(1, field(1, it)) }.toTypedArray()))))
        val node = field(1, field(1, "x".toByteArray()), field(2, "y".toByteArray()), field(4, "Shape".toByteArray()))
        val graph = field(7, node, field(2, "g".toByteArray()), field(11, *value("x", 1, 1, 16, 96)),
            field(12, *value("y", 7, 3)))
        return field(1, 8) + graph + field(8, field(2, 13))
    }

    @Test fun `it listens with the files once they are there, and never with some which can't be used`() {
        assertNull(files.load())
        val models = mapOf(MEL to model("melspectrogram"), EMBEDDING to model("embedding_model"), WORD to model("hey_jarvis_v0.1"))
        // No models at all, no wake word's, one which takes something else, and one which gives something else.
        for (bad in listOf(brains, models + (WORD to some(3, 30)), models + (WORD to model("embedding_model")),
                models + (WORD to counting()))) {
            brains = bad
            files.wanted(listed())
            answerAll()
            assertHas(bad)
            assertNull("${bad.getValue(WORD).size}", files.load())
            assertFalse(files.ready)
        }

        brains = models
        files.wanted(listed())
        answerAll()
        assertTrue(files.ready)
        files.load()!!.use { assertEquals(0f, it.score(ShortArray(WakeWord.CHUNK)), 0f) }
        assertArrayEquals(brains[WORD], File(folder, WORD).readBytes())
    }
}
