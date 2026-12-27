package nova.phone.link

import org.json.JSONException
import org.json.JSONObject
import org.json.JSONTokener
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** One message. [fields] is all its line says but its type and how much audio follows, which is [payload]. */
class Message(val type: String, val fields: JSONObject, val payload: ByteArray = ByteArray(0))

/** Something arrived which isn't a message, or isn't the one it had to be. */
class ProtocolError(why: String) : IOException(why)

/** The brain has no satellite of the name this phone gave. */
class UnknownSatellite : IOException()

/** The phone's password isn't the one the brain has for it, whichever of them found that out. */
class WrongPassword : IOException()

/**
 * What this phone says of itself. [app] is the app's own number, and [unclean] is that it stopped without being
 * asked to. [drive] is "car" or "walk" on a drive, for as long as the link lasts.
 */
data class Hello(
    val name: String, val hostname: String, val app: Int, val unclean: Boolean = false, val drive: String? = null,
)

/**
 * How the phone and Nova's brain talk: the phone's half of voice_assistant/protocol.py, which says
 * what each message means. Both are held to tests/fixtures/protocol_examples.json.
 */
object Protocol {
    /** The longest a line of JSON may be, so neither side can be kept reading for ever. */
    const val MAX_LINE = 4096

    /** The most audio one message may carry, in bytes: the brain drops the connection over any more. */
    const val MAX_AUDIO = 320_000

    /** What the phone listens for on a drive in the car. */
    private const val WAKE_WORD = "Hey Nova"

    /** What the phone plays at, and so what the place it has got to in a sound is counted in. */
    const val SAMPLE_RATE = 48_000

    /** Sends one message. A field which is null is sent as null, not left out, as the two can mean different things. */
    fun write(out: OutputStream, type: String, fields: Map<String, Any?> = emptyMap(), payload: ByteArray = ByteArray(0)) {
        val json = JSONObject().put("type", type)
        // Wrapped, as a bare null would take the field out, and a list would be sent as text.
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        if (payload.isNotEmpty()) json.put("bytes", payload.size)
        out.write("$json\n".toByteArray() + payload)
        out.flush()
    }

    /**
     * Waits for the next message. [input] is read a byte at a time up to the end of the line, so it
     * should be a buffered one, and the same one for as long as the connection lasts.
     *
     * Throws [ProtocolError] for what isn't a message, and [EOFException] once the brain has gone.
     * Whatever it throws ends the connection, a read which timed out part way too: the half of the
     * message already read is lost, so there is nothing to carry on from.
     */
    fun read(input: InputStream): Message {
        val line = ByteArrayOutputStream()
        while (true) {
            val byte = input.read()
            if (byte == '\n'.code) break
            if (byte < 0 && line.size() == 0) throw EOFException("The connection was closed")
            if (byte < 0 || line.size() == MAX_LINE) throw ProtocolError("A message was too long, or cut short")
            line.write(byte)
        }
        val text = String(line.toByteArray())
        val json = parse(text) ?: throw ProtocolError("Not a message: ${text.take(80)}")
        val type = json.remove("type") as? String ?: throw ProtocolError("Not a message: ${text.take(80)}")
        val size = json.remove("bytes") ?: 0
        if (size !is Int || size !in 0..MAX_AUDIO) throw ProtocolError("Can't take $size bytes of audio in one message")
        val payload = input.readNBytes(size)
        if (payload.size != size) throw EOFException("The connection was closed part way through a message")
        return Message(type, json, payload)
    }

    /** The JSON object which is the whole of [text], or null for anything else. */
    private fun parse(text: String): JSONObject? = try {
        val rest = JSONTokener(text)
        // JSONObject stops at its closing brace, where the brain refuses a line which goes on after it.
        JSONObject(rest).takeIf { rest.nextClean() == '\u0000' }
    } catch (e: JSONException) {
        null
    } catch (e: StackOverflowError) {
        // Android's reads a list in a list by calling itself, and a line has room for thousands of them.
        null
    }

    /**
     * Proves the password without sending it. [role] is who is proving it, "brain" or "satellite",
     * so that one side's proof can't be sent back to it as the other's. [first] is the nonce of
     * whoever is being proved to, and [second] of whoever is proving.
     */
    fun proof(password: String, role: String, first: String, second: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(password.toByteArray(), "HmacSHA256"))
        return mac.doFinal("$role|$first|$second".toByteArray()).toHexString()
    }

    /**
     * The phone's side of the handshake. Returning is being let in.
     *
     * Throws [UnknownSatellite] when the brain doesn't know the name, and [WrongPassword] when the
     * brain's proof is wrong, in which case it has been given nothing made from the password, or
     * when it says the phone's is. [ProtocolError] and [EOFException] are as [read] throws them.
     * In the car it is a satellite which listens for its wake word, and otherwise one which is pressed, a walk's too.
     * An empty [password] throws IllegalArgumentException, which is no IOException: Java makes no
     * key of nothing.
     */
    fun greet(input: InputStream, out: OutputStream, hello: Hello, password: String, nonce: String = newNonce()) {
        val drive = when (hello.drive) {
            null -> mapOf("push_to_talk" to true)
            "car" -> mapOf("drive" to "car", "wake_word" to WAKE_WORD)
            else -> mapOf("push_to_talk" to true, "drive" to hello.drive)
        }
        write(out, "hello", mapOf("name" to hello.name, "hostname" to hello.hostname, "sample_rate" to SAMPLE_RATE,
            "unclean" to hello.unclean, "nonce" to nonce, "machine" to "phone",
            "conversations" to true, "app" to hello.app) + drive)
        // A hello is refused only for its name, as the brain has seen nothing of the password yet.
        val challenge = answer(input, "challenge", ::UnknownSatellite).fields
        val brainsNonce = challenge.opt("nonce")
        val brainsProof = challenge.opt("proof")
        if (brainsNonce !is String || brainsProof !is String) throw ProtocolError("The brain's challenge has no nonce or proof")
        val expected = proof(password, "brain", nonce, brainsNonce)
        if (!MessageDigest.isEqual(expected.toByteArray(), brainsProof.toByteArray())) throw WrongPassword()
        write(out, "proof", mapOf("proof" to proof(password, "satellite", brainsNonce, nonce)))
        answer(input, "ready", ::WrongPassword)
    }

    /** The next message, which has to be of this type. [refused] is what the brain refusing instead means here. */
    private fun answer(input: InputStream, type: String, refused: () -> IOException): Message {
        val message = read(input)
        if (message.type == "refused") throw refused()
        if (message.type != type) throw ProtocolError("Expected $type, not ${message.type}")
        return message
    }

    /** 32 hex digits which have never been used before, as the brain wants a nonce to be. */
    private fun newNonce() = ByteArray(16).also { SecureRandom().nextBytes(it) }.toHexString()
}
