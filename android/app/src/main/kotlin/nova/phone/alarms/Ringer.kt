package nova.phone.alarms

import nova.phone.link.Message
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import nova.phone.talk.text
import nova.phone.talk.volume
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.min

/** How long the brain has to ring one itself, in milliseconds, from when it came due or the brain was reached. */
private const val BRAIN_WAIT = 4000L

/** The longest a ring here is put off for the brain, however often the link comes and goes meanwhile. */
private const val LONGEST_WAIT = 8000L

/** How long the brain is waited for once one is dismissed. */
private const val TELL_FOR = 8000L

/** How far apart the brain's clock and the phone's may be. */
private const val SLACK = 2000L

/** How early Android's alarm can go off, as the phone's clock may be put right by less than this without it being set again. */
internal const val EARLY = 1000L

/** How often it looks at what is due to start or end, and whether a sound has to be played again. */
private const val TICK = 500L

/** What the [Ringer] is doing, from the least to the most of it. */
enum class RingState {
    NOTHING,

    /** One was dismissed here, and the brain is given a moment to hear of it. */
    TELLING,

    /** One has come due, and the brain is given a moment to ring it. */
    WAITING,

    /** The brain rings a timer here, or is about to. */
    BRAINS_TIMER,

    /** The brain rings an alarm here, perhaps with a timer. */
    BRAINS_ALARM,

    /** The phone rings a timer by itself. */
    TIMER,

    /** The phone rings an alarm by itself, perhaps with a timer. */
    ALARM,
}

/**
 * Rings the timers and alarms of the [copy] when the brain doesn't.
 *
 * The brain rings this phone's timers over the link, and only what it leaves is rung from here. So
 * one which comes due waits a few seconds, link or no link, as a link can look alive for a while
 * after it has died: the brain may ring it, or say that it was cancelled at the PC an hour ago.
 *
 * [now] is the phone's clock, which can be changed at any time, and [running] one which can't and
 * goes on while the phone sleeps. [later] runs something after so many milliseconds, one at a time on
 * a thread of its own. [wakeAt] has [goneOff] called at a time of the phone's clock, even if the app
 * is closed by then, or at no time. [linked] is whether the phone seems to be connected, and
 * [wantLink] asks for a connection made afresh, as the brain only hears [connected]'s report on a new
 * one: it is called on [later]'s thread, and a ring waits while it holds that up. [onMissed] is told
 * of one which ran out in a phone call, where it makes no sound.
 *
 * Its functions can be called from any thread. Those of [mouth] and [room] are called one at a time.
 */
class Ringer(
    private val copy: AlarmCopy,
    private val mouth: Mouth,
    private val room: Room,
    private val now: () -> Long,
    private val running: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val wakeAt: (Long?) -> Unit,
    private val linked: () -> Boolean,
    private val wantLink: () -> Unit,
    private val onMissed: (Alarm) -> Unit,
) {
    private class Waiting(val alarm: Alarm, val began: Long, var until: Long)

    private class Ring(val alarm: Alarm, val until: Long) {
        // Whether the brain was told that it rings, the last time the link came up.
        var told = false

        // The number of its sound, while that plays, and how loud it is.
        var playing: String? = null
        var volume = 0f
    }

    // By their ids. One is only ever in one of the first two.
    private val waiting = LinkedHashMap<String, Waiting>()
    private val rings = LinkedHashMap<String, Ring>()

    // The ids of those the brain rings, or is sure to, for as long as the link lasts.
    private val brains = mutableSetOf<String>()

    // When the link came up, by the phone's clock, or null while there is none.
    private var connectedAt: Long? = null

    // What the brain was told on this connection, until it has saved it, and whether it has.
    private var report: Map<String, List<String>>? = null
    private var settled = false

    private var tellUntil: Long? = null
    private var ticking = false
    private var quieting = false
    private var sounds = 0

    /** Called when [state] has changed, from any thread. It mustn't wait for anything. */
    @Volatile var onChanged: () -> Unit = {}

    /** Given true while there is anything to do, for which the link has to last. As with [onChanged], it mustn't wait. */
    @Volatile var onBusy: (Boolean) -> Unit = {}

    @Volatile var state = RingState.NOTHING
        private set

    /** Whether one rings here, so that a tap means [dismiss]. */
    val ringing get() = state >= RingState.TIMER

    init {
        mouth.onEnded = { id, _, _ -> ended(id) }
    }

    /** Sets the phone's alarm for whatever is next. Called as the app starts, and once the phone's clock has been changed. */
    @Synchronized fun set() {
        // One which rang as the app was ended carries on at once.
        val cutShort = copy.going().any { it.alarm.id !in rings }
        wakeAt(if (cutShort) now() else copy.next(except = waiting.keys + rings.keys + brains))
    }

    /** The phone's alarm has gone off. It returns with [state] saying whether there is anything to do. */
    @Synchronized fun goneOff() {
        for (each in copy.going()) {
            if (each.alarm.id in rings) continue
            // Never more than a whole ring, even if the phone's clock has been put back since.
            val left = min(RING_LIMIT, each.since + RING_LIMIT - now())
            if (left > 0) rings[each.alarm.id] = Ring(each.alarm, running() + left) else copy.ended(each.alarm.id)
        }
        val new = copy.due(EARLY).filter { it.id !in waiting && it.id !in rings && it.id !in brains }
        for (alarm in new) waiting[alarm.id] = Waiting(alarm, running(), running() + BRAIN_WAIT)
        if (new.isNotEmpty() && !linked()) askForLink()
        set()
        update()
    }

    /** The user has stopped what rings. One nobody has heard yet still will. */
    @Synchronized fun dismiss() {
        if (rings.isEmpty()) return
        for (ring in rings.values.toList()) {
            drop(ring)
            copy.dismissed(ring.alarm.id)
        }
        tellUntil = running() + TELL_FOR
        askForLink()
        update()
    }

    /** The link is up. Returns what the brain is to be told in "away", the first thing on each connection. */
    @Synchronized fun connected(): Map<String, List<String>> {
        lost()
        connectedAt = now()
        for (each in waiting.values) each.until = min(each.began + LONGEST_WAIT, running() + BRAIN_WAIT)
        for (ring in rings.values) ring.told = true
        // With those which wait, as a brain which was off as one came due only knows that it missed it.
        return (copy.awayReport() + ("ringing" to (rings.keys + waiting.keys).toList())).also { report = it }
    }

    /** The link is down, or was never up: this may be called at any time. */
    @Synchronized fun lost() {
        connectedAt = null
        report = null
        settled = false
        // Whatever the brain was ringing, it can't ring here any more.
        brains.clear()
        set()
    }

    /** One message from the brain, in the order it sent them. Those which aren't about alarms are passed over. */
    @Synchronized fun take(message: Message) {
        val fields = message.fields
        when (message.type) {
            "alarms" -> (fields.opt("entries") as? JSONArray)?.let { takeCopy(alarmsIn(it)) }
            "away_settled" -> takeOver()
            "state" -> (fields.opt("volumes") as? JSONObject)?.volume("alarm")?.let { copy.volume = it }
            "play_sound" -> if (fields.text("kind") == "announcement") heardBrain(fields.text("name")?.substringAfterLast('/'))
        }
    }

    private fun takeCopy(entries: List<Alarm>) {
        copy.replace(entries)
        val since = connectedAt
        if (since != null && !room.inCall) {
            // The brain was here as it came due and still lists it afterwards, so it rings it, if
            // perhaps not aloud yet: in a conversation it waits for a gap.
            leaveToBrain(entries.filter { since <= it.due && isDue(it) })
        }
        val ids = entries.map { it.id }.toSet()
        waiting.keys.retainAll(ids)
        brains.retainAll(ids)
        dropUnlisted()
        set()
        update()
    }

    /** The brain has saved what it was told, and rings what rang here as it was told. */
    private fun takeOver() {
        copy.settled(report ?: return)
        report = null
        settled = true
        tellUntil = null
        // In a call the brain's own ring wouldn't be heard, nor seen.
        if (!room.inCall) hand(rings.values.filter { it.told }.map { it.alarm })
        dropUnlisted()
        set()
        update()
    }

    /** The brain plays one of Nova's sounds here, and a ring is known by its sound. */
    private fun heardBrain(sound: String?) {
        // In a call it is refused, so nobody hears it.
        if (room.inCall) return
        hand(copy.listed.filter { it.sound == sound && isDue(it) })
        set()
        update()
    }

    private fun isDue(alarm: Alarm) = alarm.due - SLACK <= now()

    private fun leaveToBrain(alarms: List<Alarm>) {
        for (alarm in alarms) {
            waiting -= alarm.id
            brains += alarm.id
        }
    }

    /** Leaves these to the brain, and ends their rings here. */
    private fun hand(alarms: List<Alarm>) {
        leaveToBrain(alarms)
        for (ring in alarms.mapNotNull { rings[it.id] }) {
            drop(ring)
            copy.takenOver(ring.alarm.id)
        }
    }

    /**
     * Ends the rings of what was dismissed or cancelled elsewhere. Until the brain has saved what it
     * was told it may not list one which rings here, as it only knows that it missed it.
     */
    private fun dropUnlisted() {
        if (!settled) return
        for (ring in rings.values.filter { ring -> copy.listed.none { it.id == ring.alarm.id } }) {
            drop(ring)
            copy.ended(ring.alarm.id)
        }
    }

    private fun drop(ring: Ring) {
        rings -= ring.alarm.id
        hush(ring)
    }

    /** Not from here, as whoever is asked may be waiting for the Ringer. */
    private fun askForLink() = later(0) { wantLink() }

    @Synchronized private fun tick() {
        val at = running()
        for (each in waiting.values.filter { at >= it.until }) {
            waiting -= each.alarm.id
            copy.rang(each.alarm)
            rings[each.alarm.id] = Ring(each.alarm, at + RING_LIMIT)
        }
        for (ring in rings.values.filter { at >= it.until }) {
            drop(ring)
            copy.ended(ring.alarm.id)
            if (room.inCall) onMissed(ring.alarm)
        }
        if (tellUntil?.let { at >= it } == true) tellUntil = null
        sound()
        ticking = false
        update(TICK)
    }

    /**
     * Has what is heard follow what rings. Only ever from [tick], as starting a sound takes a moment
     * and the rest is called on threads which have none to spare. A sound which has ended is
     * started again here too, so that one which can't be played isn't tried without a pause.
     */
    private fun sound() {
        // How loud a ring is, or null for silence, which is what a phone call gets.
        val volume = if (room.inCall) null else copy.volume
        quietOthers(volume != null && rings.isNotEmpty())
        for (ring in rings.values) {
            val playing = ring.playing
            if (volume == null) {
                hush(ring)
            } else if (playing == null) {
                play(ring, volume)
            } else if (volume != ring.volume) {
                ring.volume = volume
                mouth.set(playing, paused = null, volume = volume, fade = null)
            }
        }
    }

    private fun play(ring: Ring, volume: Float) {
        val id = "ring-${++sounds}"
        // Before it starts, as it may be over before the mouth has answered.
        ring.playing = id
        ring.volume = volume
        val names = listOf(ring.alarm.sound, usualSound(ring.alarm.kind))
        if (names.none { mouth.sound(id, it, "announcement", volume, 0.0, null) }) ring.playing = null
    }

    private fun hush(ring: Ring) {
        val playing = ring.playing ?: return
        ring.playing = null
        mouth.stop(playing)
    }

    @Synchronized private fun ended(id: String) {
        rings.values.find { it.playing == id }?.playing = null
    }

    /** Once for each time, so that an app the user starts over a ring keeps its sound. */
    private fun quietOthers(on: Boolean) {
        if (on == quieting) return
        quieting = on
        if (on) room.quietOthers() else room.letOthersPlay()
    }

    /** What follows any change: other apps, [state], and a [tick] in [wait] for as long as there is something to do. */
    private fun update(wait: Long = 0) {
        if (rings.isEmpty()) quietOthers(false)
        val new = when {
            rings.values.any { it.alarm.kind == "alarm" } -> RingState.ALARM
            rings.isNotEmpty() -> RingState.TIMER
            waiting.isNotEmpty() -> RingState.WAITING
            tellUntil != null -> RingState.TELLING
            else -> RingState.NOTHING
        }
        if (new != state) {
            state = new
            onChanged()
        }
        if (state == RingState.NOTHING || ticking) return
        ticking = true
        later(wait) { tick() }
    }
}
