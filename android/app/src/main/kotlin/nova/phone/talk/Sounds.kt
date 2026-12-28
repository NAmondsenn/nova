package nova.phone.talk

import org.json.JSONArray
import org.json.JSONObject

/** The rates a stream can sensibly have. */
internal val RATES = 4000..192_000

/**
 * The half of [Talk] which is about what plays: it does what the brain's messages say to a sound,
 * and keeps account of each from its start until it is over, when the brain is told, as it waits for
 * everything it starts to end. Taps, recordings and whose turn it is are Talk's.
 *
 * Like Talk it has no threads or locks, and all of it runs on Talk's thread. The mouth says from
 * others that a sound is over, which Talk hands over to [ended].
 */
internal class Sounds(private val mouth: Mouth, private val tell: (String, Map<String, Any?>) -> Unit) {
    /** Something being played. [spoken] is that it is Nova's voice, [brains] that the brain started it, and [rings] is as Mouth has it. */
    class Playing(
        val id: String, val kind: String, val spoken: Boolean, val brains: Boolean, var paused: Boolean, val rings: Boolean = false,
    ) {
        // From the moment it is told to stop, which is a little before it has.
        var stopped = false
    }

    private val playing = LinkedHashMap<String, Playing>()

    // The kinds of sound which are refused, until the brain allows them.
    private val silenced = mutableSetOf<String>()

    /** Whether another app, such as the map, is speaking, and everything here waits for it. */
    var interrupted = false
        private set

    fun any(which: (Playing) -> Boolean) = playing.values.any(which)

    /** Whether the brain is giving a reply, which a tap talks over. */
    fun replying() = any { it.brains && it.kind == "reply" && !it.stopped }

    /** Starts one of Nova's own, unless it is [refused] or a reply [overTap], which is while a tap is being recorded. */
    fun playSound(fields: JSONObject, refused: Boolean, overTap: Boolean) {
        play(fields, stream = false, refused, overTap) { id, rings, volume ->
            val name = fields.text("name")?.substringAfterLast('/')
            name != null && mouth.sound(id, name, rings, volume, fields.number("start") ?: 0.0, fields.number("length"))
        }
    }

    /** As [playSound], for one which arrives in pieces. True if Nova has started to speak. */
    fun playStream(fields: JSONObject, refused: Boolean, overTap: Boolean): Boolean {
        val new = play(fields, stream = true, refused, overTap) { id, rings, volume ->
            val rate = fields.opt("rate")
            val channels = fields.opt("channels") ?: 1
            if (rate !is Int || rate !in RATES || channels !is Int || channels !in 1..2) return@play false
            mouth.stream(id, rings, rate, channels, volume, fields.opt("paused") == true)
            true
        }
        return new?.spoken == true
    }

    private fun play(
        fields: JSONObject, stream: Boolean, refused: Boolean, overTap: Boolean, start: (String, Boolean, Float) -> Boolean,
    ): Playing? {
        val id = fields.text("id") ?: return null
        val kind = fields.text("kind") ?: "reply"
        // A brain from before it said so has every announcement be a ring.
        val rings = kind == "announcement" && fields.opt("ring") != false
        val cutOff = overTap && kind == "reply"
        if (cutOff || refused || kind in silenced || !start(id, rings, fields.volume() ?: 1f)) {
            // The brain waits for everything it starts to end.
            tell("played", mapOf("id" to id, "stopped" to cutOff, "position" to 0))
            return null
        }
        val spoken = stream && (kind == "reply" || kind == "announcement")
        return keep(Playing(id, kind, spoken, brains = true, paused = stream && fields.opt("paused") == true, rings = rings))
    }

    /** Keeps account of one which the mouth has started. */
    fun keep(new: Playing): Playing {
        playing[new.id] = new
        if (interrupted) mouth.set(new.id, paused = true, volume = null, fade = null)
        return new
    }

    fun ended(id: String, stopped: Boolean, position: Long) {
        val over = playing.remove(id) ?: return
        if (over.brains) tell("played", mapOf("id" to id, "stopped" to stopped, "position" to position))
    }

    /** The sound a message is about, unless it is over. */
    private fun named(fields: JSONObject): Playing? = fields.text("id")?.let { playing[it] }?.takeIf { !it.stopped }

    fun streamAudio(fields: JSONObject, pcm: ByteArray) {
        named(fields)?.let { mouth.add(it.id, pcm) }
    }

    fun streamEnd(fields: JSONObject) {
        named(fields)?.let { mouth.end(it.id) }
    }

    fun setPlayback(fields: JSONObject) {
        val which = named(fields) ?: return
        val paused = fields.opt("paused") as? Boolean
        if (paused != null) which.paused = paused
        mouth.set(which.id, paused?.let { it || interrupted }, fields.volume(), fields.number("fade"))
    }

    fun stopSounds(fields: JSONObject) {
        val kinds = fields.opt("kinds")
        when {
            fields.has("id") -> named(fields)?.let { one -> stop { it === one } }
            fields.isNull("kinds") -> stop { true }
            kinds is JSONArray -> stop { each -> (0 until kinds.length()).any { kinds.opt(it) == each.kind } }
        }
    }

    fun stop(which: (Playing) -> Boolean) {
        for (each in playing.values) {
            if (each.stopped || !which(each)) continue
            each.stopped = true
            mouth.stop(each.id)
        }
    }

    /** Stops a kind of sound, and refuses it until [allow]. */
    fun silence(kind: String) {
        silenced += kind
        stop { it.kind == kind }
    }

    fun allow(kind: String) {
        silenced -= kind
    }

    /** Refuses nothing any more, as the brain which would allow it has gone. */
    fun allowAll() = silenced.clear()

    /** Pauses everything while another app speaks, and has it carry on afterwards. */
    fun interrupt(on: Boolean) {
        interrupted = on
        for (each in playing.values) {
            if (!each.stopped) mouth.set(each.id, paused = each.paused || on, volume = null, fade = null)
        }
    }

    /** The brain is gone, and with it all it started. */
    fun forgetBrain() {
        allowAll()
        stop { it.brains }
        // Their ends are nobody's to hear, and the next brain may use the same numbers.
        playing.values.removeAll { it.brains }
    }
}

// What a field of a message says, or null if it is missing or makes no sense.

internal fun JSONObject.text(name: String) = opt(name) as? String

internal fun JSONObject.number(name: String) = (opt(name) as? Number)?.toDouble()?.takeIf { it.isFinite() }

internal fun JSONObject.volume(name: String = "volume") = number(name)?.coerceIn(0.0, 1.0)?.toFloat()
