package nova.phone.link

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.File
import java.io.InputStream

private const val REFUSED = "{\"type\": \"refused\"}"

class ProtocolTest {
    // What tests/test_protocol.py holds the brain to as well.
    private val examples = JSONObject(File(System.getProperty("protocol.examples")!!).readText())

    private fun list(name: String): List<JSONObject> {
        val all = examples.getJSONArray(name)
        return (0 until all.length()).map { all.getJSONObject(it) }
    }

    private fun from(side: String) = list("messages").filter { it.getString("from") == side }

    private fun example(type: String) = list("messages").first { it.getString("type") == type }

    private fun payloadOf(one: JSONObject) = one.getString("payload_hex").hexToByteArray()

    /** Said where the workflow counts it, so the number read is seen without signing in to GitHub. */
    private fun counted(all: List<JSONObject>) = println("Examples read: ${all.size}")

    /**
     * JSON as Kotlin's own maps and lists, so two pieces of it can be compared. A whole number is
     * never equal to one with a point, as the brain takes only the first for a sample rate.
     */
    private fun fields(json: JSONObject): Map<String, Any?> = json.keys().asSequence().associateWith { plain(json.get(it)) }

    private fun plain(value: Any?): Any? = when (value) {
        JSONObject.NULL -> null
        is JSONObject -> fields(value)
        is JSONArray -> (0 until value.length()).map { plain(value.get(it)) }
        is Int -> value.toLong()
        is Long -> value
        is Number -> value.toDouble()
        else -> value
    }

    private fun input(vararg lines: String) = ByteArrayInputStream(lines.joinToString("") { "$it\n" }.toByteArray())

    /** What was sent, a line at a time, for messages with no audio. */
    private fun sent(out: ByteArrayOutputStream) = String(out.toByteArray()).lines().dropLast(1).map { fields(JSONObject(it)) }

    // The phone of the examples, whose brain knows this password and made this challenge.
    private val hello = Hello("phone", "Beyoncé's phone", app = 1)
    private val password = list("proofs").first().getString("password")
    private val nonce = example("hello").getJSONObject("fields").getString("nonce")
    private val challenge = example("challenge").getString("line")
    private val ready = example("ready").getString("line")

    @Test fun `everything the brain sends in the examples is read as it was meant`() {
        val all = from("brain")
        val everything = ByteArrayOutputStream()
        for (one in all) everything.write("${one.getString("line")}\n".toByteArray() + payloadOf(one))
        // One after another as they come over the connection, so none may read into the next.
        val input = ByteArrayInputStream(everything.toByteArray())
        for (one in all) {
            val message = Protocol.read(input)
            assertEquals(one.getString("type"), message.type)
            assertEquals(message.type, fields(one.getJSONObject("fields")), fields(message.fields))
            assertArrayEquals(message.type, payloadOf(one), message.payload)
        }
        assertEquals(-1, input.read())
        counted(all)
    }

    @Test fun `everything the phone sends in the examples is written as the brain reads it`() {
        val all = from("phone")
        for (one in all) {
            val type = one.getString("type")
            val payload = payloadOf(one)
            val out = ByteArrayOutputStream()
            Protocol.write(out, type, fields(one.getJSONObject("fields")), payload)
            val bytes = out.toByteArray()
            val end = bytes.indexOf('\n'.code.toByte())
            assertTrue(type, end in 1..Protocol.MAX_LINE)
            assertEquals(type, fields(JSONObject(one.getString("line"))), fields(JSONObject(String(bytes, 0, end))))
            assertArrayEquals(type, payload, bytes.copyOfRange(end + 1, bytes.size))
        }
        counted(all)
    }

    @Test fun `each proof is the one the brain makes`() {
        val all = list("proofs")
        for (one in all) {
            val made = Protocol.proof(one.getString("password"), one.getString("role"), one.getString("first"), one.getString("second"))
            assertEquals(one.getString("proof"), made)
        }
        counted(all)
    }

    @Test fun `a line longer than the limit is refused`() {
        val start = "{\"type\":\"pong\",\"x\":\""
        fun line(length: Int) = start + "x".repeat(length - start.length - 2) + "\"}"
        assertEquals("pong", Protocol.read(input(line(Protocol.MAX_LINE))).type)
        assertThrows(ProtocolError::class.java) { Protocol.read(input(line(Protocol.MAX_LINE + 1))) }

        // Refused at the limit, not at the line's end, as this one has none.
        var given = 0
        val endless = object : InputStream() {
            override fun read(): Int {
                given++
                return 'x'.code
            }
        }
        assertThrows(ProtocolError::class.java) { Protocol.read(endless) }
        assertEquals(Protocol.MAX_LINE + 1, given)
    }

    @Test fun `what isn't a message is refused`() {
        for (line in listOf("not a message", "[\"ping\"]", "{\"kind\": \"ping\"}", "{\"type\": 5}", "{\"type\": \"ping\"",
                "{\"type\":\"pong\"}rubbish",
                "{\"type\": \"phrase\", \"bytes\": ${Protocol.MAX_AUDIO + 1}}", "{\"type\": \"phrase\", \"bytes\": 99999999999}",
                "{\"type\": \"phrase\", \"bytes\": -1}", "{\"type\": \"phrase\", \"bytes\": true}")) {
            assertThrows(line, ProtocolError::class.java) { Protocol.read(input(line)) }
        }
        // Cut short before its end is no message either.
        assertThrows(ProtocolError::class.java) { Protocol.read(ByteArrayInputStream("{\"type\": \"pong\"}".toByteArray())) }
    }

    @Test fun `the most audio a message may carry is read whole`() {
        val audio = ByteArray(Protocol.MAX_AUDIO) { it.toByte() }
        val line = "{\"type\": \"phrase\", \"rate\": 22050, \"bytes\": ${audio.size}}\n"
        assertArrayEquals(audio, Protocol.read(ByteArrayInputStream(line.toByteArray() + audio)).payload)
    }

    @Test fun `a payload cut short is the connection closing, not a message`() {
        val cut = "{\"type\": \"stream_audio\", \"id\": \"3\", \"bytes\": 4}\n".toByteArray() + byteArrayOf(1, 2)
        assertThrows(EOFException::class.java) { Protocol.read(ByteArrayInputStream(cut)) }
        // As the connection closing between two messages is.
        assertThrows(EOFException::class.java) { Protocol.read(input()) }
    }

    @Test fun `the phone is let in by the examples' handshake, word for word`() {
        val out = ByteArrayOutputStream()
        val input = input(challenge, ready, example("away_settled").getString("line"))
        Protocol.greet(input, out, hello, password, nonce)
        assertEquals(listOf("hello", "proof").map { fields(JSONObject(example(it).getString("line"))) }, sent(out))
        // What the brain says next is left for whoever reads on.
        assertEquals("away_settled", Protocol.read(input).type)
    }

    @Test fun `a brain which cannot prove the password is never sent our proof`() {
        val out = ByteArrayOutputStream()
        assertThrows(WrongPassword::class.java) { Protocol.greet(input(challenge, ready), out, hello, "another password", nonce) }
        assertEquals(listOf("hello"), sent(out).map { it["type"] })

        // Nor is one which sends back the phone's own proof, or a proof made for another nonce.
        val ours = example("proof").getJSONObject("fields").getString("proof")
        val theirs = example("challenge").getJSONObject("fields").getString("nonce")
        val mirrored = "{\"type\": \"challenge\", \"nonce\": \"$theirs\", \"proof\": \"$ours\"}"
        for ((said, asked) in listOf(mirrored to nonce, challenge to theirs)) {
            val again = ByteArrayOutputStream()
            assertThrows(WrongPassword::class.java) { Protocol.greet(input(said, ready), again, hello, password, asked) }
            assertEquals(listOf("hello"), sent(again).map { it["type"] })
        }
    }

    @Test fun `refused after the hello is an unknown satellite, refused after the proof a wrong password`() {
        assertThrows(UnknownSatellite::class.java) { Protocol.greet(input(REFUSED), ByteArrayOutputStream(), hello, password, nonce) }
        assertThrows(WrongPassword::class.java) { Protocol.greet(input(challenge, REFUSED), ByteArrayOutputStream(), hello, password, nonce) }
    }

    @Test fun `a brain which answers with anything else is refused`() {
        val pong = example("pong").getString("line")
        for (said in listOf(input(pong), input("{\"type\": \"challenge\", \"nonce\": \"$nonce\"}"), input(challenge, pong))) {
            assertThrows(ProtocolError::class.java) { Protocol.greet(said, ByteArrayOutputStream(), hello, password, nonce) }
        }
    }

    @Test fun `the hello says what this phone is and nothing it cannot do`() {
        val out = ByteArrayOutputStream()
        Protocol.greet(input(challenge, ready), out, Hello("kitchen", "tablet", app = 7, unclean = true), password, nonce)
        val said = sent(out).first()
        assertEquals(mapOf("type" to "hello", "name" to "kitchen", "hostname" to "tablet", "sample_rate" to 48000L,
                "unclean" to true, "nonce" to nonce, "machine" to "phone", "push_to_talk" to true, "conversations" to true,
                "app" to 7L), said)
        for (cannot in listOf("version", "updates", "fresh", "opens", "saves_notes", "feishin", "approves")) {
            assertFalse(cannot, cannot in said)
        }
    }

    @Test fun `the hello of a drive is the examples', which listens for the wake word in the car alone`() {
        val drives = list("messages").filter { it.getString("type") == "hello" && it.getJSONObject("fields").has("drive") }
        assertEquals(listOf("car", "walk"), drives.map { it.getJSONObject("fields").getString("drive") })
        for (one in drives) {
            val said = one.getJSONObject("fields")
            val out = ByteArrayOutputStream()
            // The brain has yet to answer.
            assertThrows(EOFException::class.java) {
                Protocol.greet(input(), out, Hello(said.getString("name"), said.getString("hostname"), said.getInt("app"),
                    drive = said.getString("drive")), password, said.getString("nonce"))
            }
            assertEquals(fields(JSONObject(one.getString("line"))), sent(out).single())
        }
    }

    @Test fun `every hello has a nonce of its own, as the brain wants one`() {
        val nonces = List(2) {
            val out = ByteArrayOutputStream()
            assertThrows(EOFException::class.java) { Protocol.greet(input(), out, hello, password) }
            sent(out).single().getValue("nonce") as String
        }
        assertTrue("$nonces", nonces.all { Regex("[0-9a-f]{32}").matches(it) })
        assertNotEquals(nonces[0], nonces[1])
    }
}
