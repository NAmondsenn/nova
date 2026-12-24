package nova.phone.alarms

import nova.phone.talk.number
import nova.phone.talk.text
import nova.phone.talk.volume
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import kotlin.math.roundToLong

/** How late one may be and still ring, in milliseconds, so that a phone turned on at noon doesn't ring the 7am alarm. */
const val GRACE = 600_000L

/** How long one rings if nobody dismisses it, in milliseconds, as the brain's do. */
const val RING_LIMIT = 600_000L

/**
 * One time a timer or an alarm rings: a repeating alarm has another [id] for each. [due] is in
 * milliseconds since 1970, [kind] is "timer" or "alarm", and [sound] is one of Nova's own files.
 */
data class Alarm(val id: String, val due: Long, val kind: String, val sound: String)

/** What rings for one whose own sound the app hasn't got. */
internal fun usualSound(kind: String) = if (kind == "alarm") "alarm_sound.wav" else "timer_beep.wav"

/** The entries of the brain's "alarms" message, without any which make no sense. */
fun alarmsIn(entries: JSONArray): List<Alarm> = (0 until entries.length()).mapNotNull { alarmIn(entries.opt(it)) }

private fun alarmIn(entry: Any?): Alarm? {
    val fields = entry as? JSONObject ?: return null
    val id = fields.text("id") ?: return null
    // In seconds, up to a few thousand years from now, so that sums with it can't overflow.
    val due = fields.number("due")?.takeIf { it in 0.0..1e11 } ?: return null
    val kind = if (fields.text("kind") == "alarm") "alarm" else "timer"
    return Alarm(id, (due * 1000).roundToLong(), kind, fields.text("sound")?.substringAfterLast('/') ?: usualSound(kind))
}

/**
 * The timers and alarms the brain last sent, what rang from them since, and how loud they ring: what
 * the phone needs to ring them without the brain. It is saved in [file] at each change, as Android
 * may end the app at any time and starts it again for the next alarm. This is AlarmCopy of
 * voice_assistant/fallback.py, and what each part is for is told there.
 *
 * It has no lock, and is only for the [Ringer], which has one.
 */
class AlarmCopy(private val file: File, private val now: () -> Long) {
    /** One whose ring isn't over, and when it began. */
    class Going(val alarm: Alarm, val since: Long)

    private var entries = listOf<Alarm>()

    // By their ids: what has rung and mustn't again, and what the brain has yet to be told of.
    private var rung = setOf<String>()
    private var rang = setOf<String>()
    private var dismissed = setOf<String>()

    private val going = LinkedHashMap<String, Going>()

    private var loudness = 1f

    /** From 0 to 1, as the brain last said, or as loud as can be if it never has. */
    var volume: Float
        get() = loudness
        set(new) {
            if (new == loudness) return
            loudness = new
            save()
        }

    init {
        load()
    }

    /** What the brain last sent. */
    val listed get() = entries

    /**
     * Takes the brain's latest. What rang stays rung for as long as the brain lists it, it still rings
     * here, or the brain has yet to hear that it was dismissed, as it may only list it then.
     */
    fun replace(new: List<Alarm>) {
        entries = new.associateBy { it.id }.values.toList()
        rung = rung.filter { id -> id in going || id in dismissed || entries.any { it.id == id } }.toSet()
        save()
    }

    /** What should be ringing and hasn't rung, with what comes due in the next [early] milliseconds. */
    fun due(early: Long = 0) = entries.filter { it.id !in rung && it.due - early <= now() && now() <= it.due + GRACE }

    /** When the next one which can still ring is due, but for those in [except], or null if there is none. */
    fun next(except: Set<String> = emptySet()): Long? =
        entries.filter { it.id !in rung && it.id !in except && now() <= it.due + GRACE }.minOfOrNull { it.due }

    /** One has started to ring here. The brain's latest may be without it, as one it only knows it missed. */
    fun rang(alarm: Alarm) {
        rung += alarm.id
        rang += alarm.id
        going.getOrPut(alarm.id) { Going(alarm, now()) }
        save()
    }

    /** The user has stopped one, whether it rang here or the brain rang it. */
    fun dismissed(id: String) {
        rung += id
        dismissed += id
        going -= id
        save()
    }

    /** One has rung out, or was stopped elsewhere. */
    fun ended(id: String) {
        going -= id
        save()
    }

    /** The brain rings one instead, so that it may ring here again if the brain is lost meanwhile. */
    fun takenOver(id: String) {
        rung -= id
        going -= id
        save()
    }

    fun going() = going.values.toList()

    /** What rang here and what was dismissed, for the brain to hear once it is back. */
    fun awayReport() = mapOf("rang" to rang.toList(), "dismissed" to dismissed.toList())

    /** Forgets what the brain now has, which is [sent] and not what was added to the report since. */
    fun settled(sent: Map<String, List<String>>) {
        rang -= sent.getValue("rang").toSet()
        dismissed -= sent.getValue("dismissed").toSet()
        save()
    }

    private fun load() {
        val saved = try {
            JSONObject(file.readText())
        } catch (e: IOException) {
            // There is no file before the brain has sent anything.
            return
        } catch (e: JSONException) {
            return
        }
        entries = alarmsIn(saved.list("entries"))
        rung = saved.list("rung").texts()
        val report = saved.optJSONObject("report") ?: JSONObject()
        rang = report.list("rang").texts()
        dismissed = report.list("dismissed").texts()
        val rings = saved.list("going")
        for (at in 0 until rings.length()) {
            val alarm = alarmIn(rings.opt(at)) ?: continue
            going[alarm.id] = Going(alarm, rings.getJSONObject(at).number("since")?.toLong() ?: continue)
        }
        loudness = saved.volume() ?: 1f
    }

    /** Leaves the old file or the new one, whole, should the phone die half way through. */
    private fun save() {
        val report = awayReport().mapValues { (_, ids) -> JSONArray(ids) }
        val all = JSONObject().put("entries", JSONArray(entries.map { json(it) })).put("rung", JSONArray(rung))
            .put("report", JSONObject(report)).put("volume", volume.toDouble())
            .put("going", JSONArray(going.values.map { json(it.alarm).put("since", it.since) }))
        val new = File("${file.path}.new")
        try {
            FileOutputStream(new).use {
                it.write(all.toString().toByteArray())
                it.fd.sync()
            }
            Files.move(new.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE)
        } catch (e: IOException) {
            // What is in memory still rings, for as long as Android leaves the app running.
        }
    }

    // As the brain sends one, so that both are read alike.
    private fun json(alarm: Alarm) = JSONObject().put("id", alarm.id).put("due", alarm.due / 1000.0)
        .put("kind", alarm.kind).put("sound", alarm.sound)
}

private fun JSONObject.list(name: String) = optJSONArray(name) ?: JSONArray()

private fun JSONArray.texts() = (0 until length()).mapNotNull { opt(it) as? String }.toSet()
