package nova.phone.alarms

import nova.phone.talk.number
import nova.phone.talk.text
import nova.phone.talk.volume
import nova.phone.writeWhole
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import kotlin.math.roundToLong

/** How late one may be and still ring, in milliseconds, so that a phone turned on at noon doesn't ring the 7am alarm. */
const val GRACE = 600_000L

/** How long one rings if nobody dismisses it, in milliseconds, as the brain's do. */
const val RING_LIMIT = 600_000L

/** How long a snooze lasts if the brain has never said, and the longest its setting can be, in minutes. */
private const val SNOOZE = 10
private const val LONGEST_SNOOZE = 60

/**
 * One time a timer or an alarm rings: a repeating alarm has another [id] for each. [due] is in
 * milliseconds since 1970, [kind] is "timer" or "alarm", and [sound] is one of Nova's own files. The
 * brain's of one which was snoozed on this phone has an id of its own, with the one it had as [snoozedFrom].
 */
data class Alarm(val id: String, val due: Long, val kind: String, val sound: String, val snoozedFrom: String? = null)

/**
 * What the phone did by itself, for the brain to hear in "away", by the ids of the brain's copy: what
 * [rang] and what the user [dismissed], what is [ringing] now, and when each one [snoozed] is to ring
 * again, in milliseconds since 1970.
 */
data class Report(
    val rang: Set<String> = emptySet(), val dismissed: Set<String> = emptySet(),
    val ringing: Set<String> = emptySet(), val snoozed: Map<String, Long> = emptyMap(),
) {
    /** As the message has it, with its times in seconds. */
    fun fields() = mapOf("rang" to rang.toList(), "dismissed" to dismissed.toList(), "ringing" to ringing.toList(),
        "snoozed" to snoozed.mapValues { (_, due) -> due / 1000.0 })
}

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
    return Alarm(id, (due * 1000).roundToLong(), kind, fields.text("sound")?.substringAfterLast('/') ?: usualSound(kind),
        fields.text("snoozed_from"))
}

/**
 * The timers and alarms the brain last sent, what rang from them since, and how loud they ring: what
 * the phone needs to ring them without the brain. It is saved in [file] at each change, as Android
 * may end the app at any time and starts it again for the next alarm. The file is kept where it can be
 * read before the phone has been unlocked, so nothing is to go in it which ringing can do without. This
 * is AlarmCopy of voice_assistant/fallback.py, and what each part is for is told there, but for snoozing,
 * which only the phone has a button for.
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

    // What was snoozed here, each due as it is to ring again, by the id it had. It rings by this until the brain
    // has said that it has it, and by then the brain's copy has one of its own for it.
    private var snoozed = mapOf<String, Alarm>()

    /** How long a snooze lasts, in minutes, as the brain last said. */
    var snoozeMinutes = SNOOZE
        private set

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
     * Takes the brain's latest, and [snooze], how many minutes a snooze lasts, if it said. What rang stays rung
     * for as long as the brain lists it, it still rings here, or the brain has yet to hear that it was
     * dismissed or snoozed, as it may only list it then.
     */
    fun replace(new: List<Alarm>, snooze: Int? = null) {
        entries = new.associateBy { it.id }.values.toList()
        rung = rung.filter { id -> id in going || id in dismissed || id in snoozed || entries.any { it.id == id } }.toSet()
        if (snooze != null) snoozeMinutes = snooze.coerceIn(1, LONGEST_SNOOZE)
        save()
    }

    /**
     * What is still to ring, however late. The brain's own of one which was snoozed here isn't among them until it
     * has said that it has it, or both would ring if the link were lost in between.
     */
    private fun ahead() = entries.filter { it.id !in rung && it.snoozedFrom !in rung } +
        snoozed.values.filter { it.id !in going }

    /** What should be ringing and hasn't rung, with what comes due in the next [early] milliseconds. */
    fun due(early: Long = 0) = ahead().filter { it.due - early <= now() && now() <= it.due + GRACE }

    /** When the next one which can still ring is due, but for those in [except], or null if there is none. */
    fun next(except: Set<String> = emptySet()): Long? =
        ahead().filter { it.id !in except && now() <= it.due + GRACE }.minOfOrNull { it.due }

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
        snoozed -= id
        going -= id
        save()
    }

    /** The user has stopped one, whether it rang here or the brain rang it, to ring again at [until]. */
    fun snoozed(alarm: Alarm, until: Long) {
        rung += alarm.id
        snoozed += alarm.id to alarm.copy(due = until)
        going -= alarm.id
        save()
    }

    /** One has rung out, or was stopped elsewhere. */
    fun ended(id: String) {
        snoozed -= id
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

    /** What rang here and what was dismissed or snoozed, for the brain to hear once it is back. */
    fun awayReport() = Report(rang, dismissed, snoozed = snoozed.mapValues { (_, alarm) -> alarm.due })

    /** Forgets what the brain now has, which is [sent] and not what was added to the report since. */
    fun settled(sent: Report) {
        rang -= sent.rang
        dismissed -= sent.dismissed
        // One snoozed again since then rings here until the brain has that too.
        val has = snoozed.filter { (id, alarm) -> sent.snoozed[id] == alarm.due }.keys
        snoozed -= has
        // From here on the brain's own of each may ring.
        rung -= has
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
        snoozed = alarmsIn(saved.list("snoozed")).associateBy { it.id }
        saved.number("snooze_minutes")?.let { snoozeMinutes = it.toInt().coerceIn(1, LONGEST_SNOOZE) }
        loudness = saved.volume() ?: 1f
    }

    private fun save() {
        val report = JSONObject().put("rang", JSONArray(rang)).put("dismissed", JSONArray(dismissed))
        val all = JSONObject().put("entries", JSONArray(entries.map { json(it) })).put("rung", JSONArray(rung))
            .put("report", report).put("volume", volume.toDouble())
            .put("going", JSONArray(going.values.map { json(it.alarm).put("since", it.since) }))
            .put("snoozed", JSONArray(snoozed.values.map { json(it) })).put("snooze_minutes", snoozeMinutes)
        try {
            writeWhole(file, all.toString())
        } catch (e: IOException) {
            // What is in memory still rings, for as long as Android leaves the app running.
        }
    }

    // As the brain sends one, so that both are read alike.
    private fun json(alarm: Alarm) = JSONObject().put("id", alarm.id).put("due", alarm.due / 1000.0)
        .put("kind", alarm.kind).put("sound", alarm.sound).putOpt("snoozed_from", alarm.snoozedFrom)
}

private fun JSONObject.list(name: String) = optJSONArray(name) ?: JSONArray()

private fun JSONArray.texts() = (0 until length()).mapNotNull { opt(it) as? String }.toSet()
