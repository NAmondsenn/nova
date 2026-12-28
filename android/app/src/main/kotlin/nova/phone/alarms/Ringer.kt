package nova.phone.alarms

import nova.phone.link.Message
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import nova.phone.talk.number
import nova.phone.talk.text
import nova.phone.talk.volume
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.max
import kotlin.math.min

/** How long the brain has to ring one itself, in milliseconds, from when it came due or the brain was reached. */
private const val BRAIN_WAIT = 4000L

/** The longest a ring here is put off for the brain, however often the link comes and goes meanwhile. */
private const val LONGEST_WAIT = 8000L

/** How long the brain is waited for once one is dismissed, and again on each link which comes meanwhile. */
private const val TELL_FOR = 8000L

/** How far ahead of the phone's clock the brain's may be. */
private const val SLACK = 2000L

/** How early Android's alarm can go off, as the phone's clock may be put right by less than this without it being set again. */
internal const val EARLY = 1000L

private const val MINUTE = 60_000L

/** How long a ring goes on with nobody stopping it before it counts as unanswered, in milliseconds. */
private const val UNANSWERED = 30_000L

/** How far ahead the phone's alarm is while anything rings, and how often it is put off again. */
private const val BACKSTOP = 60_000L
private const val RENEW = 30_000L

/** How often it looks at what is due to start or end, and whether a sound has to be played again. */
private const val TICK = 500L

/**
 * What the [Ringer] is doing, from the least to the most of it. [rings] is what the user is told rings, with
 * a Stop beside it, or null while nothing does.
 */
enum class RingState(val rings: String? = null) {
    NOTHING,

    /** One was stopped here, and the brain is given a moment to hear of it. */
    TELLING,

    /** One has come due, and the brain is given a moment to ring it. */
    WAITING,

    /** The brain rings a timer here, or is about to. */
    BRAINS_TIMER("Timer"),

    /** The brain rings an alarm here, perhaps with a timer. */
    BRAINS_ALARM("Alarm"),

    /** The phone rings a timer by itself. */
    TIMER("Timer"),

    /** The phone rings an alarm by itself, perhaps with a timer. */
    ALARM("Alarm"),
}

/**
 * Rings the timers and alarms of the [copy] when the brain doesn't, and keeps the app going while it does.
 *
 * The brain rings this phone's timers over the link, where [nova.phone.talk.Talk] plays them, and only
 * what it leaves is rung from here. So one which comes due waits a few seconds, link or no link, as a
 * link can look alive for a while after it has died: the brain may ring it, or say that it was
 * cancelled at the PC an hour ago. One the brain rings stays here until the brain's copy is without it,
 * through the minutes in which an alarm is silent too. Android stops an app which has nothing to do
 * within seconds, and nobody would hear the brain's next round.
 *
 * [now] is the phone's clock, which can be changed at any time, and [running] one which can't and
 * goes on while the phone sleeps. [later] runs something after so many milliseconds, one at a time on
 * a thread of its own. [wakeAt] has [goneOff] called at a time of the phone's clock, even if the app
 * is closed by then, or at no time. [tell] sends the brain "away" with the report it is given on the
 * link there is, or says false if it can't, and [wantLink] asks for a connection made afresh. Both are
 * called on [later]'s thread, and a ring waits while they hold that up. [linked] is whether the phone
 * seems to be connected, and [hushBrain] has Talk stop what the brain is playing of a ring. Both are
 * called with this locked, so they mustn't wait. [onMissed] is told of one whose end came in a phone
 * call, where it makes no sound.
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
    private val tell: (Report) -> Boolean,
    private val wantLink: () -> Unit,
    private val hushBrain: () -> Unit,
    private val onMissed: (Alarm) -> Unit,
) {
    private enum class By { NOBODY, BRAIN, PHONE }

    /**
     * One which has come due and isn't over. [since] is when it came due, by the clock which can't be
     * changed, or when the brain began it if that was later. [by] is who rings it, [began] when the
     * wait for the brain did, and [until] when that ends, or the ring here.
     */
    private class Due(
        val alarm: Alarm, var since: Long, val began: Long, var until: Long = began + BRAIN_WAIT, var by: By = By.NOBODY,
    ) {
        // The number of its sound, while that plays here, and how loud it is.
        var playing: String? = null
        var volume = 0f

        // Since when the user can have heard it, or felt it in a call, by the clock which can't be changed.
        var noticedAt: Long? = null
    }

    /** One connection to the brain, up since [since] by the phone's clock. Whatever is only true of it ends with it. */
    private class Connection(val since: Long) {
        // What the brain has been told and has yet to say that it has saved. It is only told one thing
        // at a time, as its answer doesn't say what it is to.
        var report: Report? = null

        // Whether it has saved the first of them.
        var settled = false

        // Whether what it says next goes with the sound of one which was stopped here.
        var refusing = false
    }

    /** The wait for the brain to hear what was dismissed, and whether a fresh link has been made or asked for since. */
    private class Telling(val until: Long, val afresh: Boolean)

    // By their ids.
    private val here = LinkedHashMap<String, Due>()

    // Whether the service runs in the foreground, which goneOff says. It leaves that by itself once nothing is due.
    private var attended = false

    // Null while there is none.
    private var connection: Connection? = null
    private var telling: Telling? = null

    // What was stopped or snoozed here since the brain last had it all, as its copy can be without one of them.
    private var stopped = listOf<Alarm>()

    private var alarmSet = 0L
    private var ticking = false
    private var quieting = false

    // Whether the phone has buzzed for what rings, the last of which may be yet to come.
    private var buzzed = false
    private var sounds = 0

    /** Called when [state] has changed, from any thread. It mustn't wait for anything. */
    @Volatile var onChanged: () -> Unit = {}

    /** Given true while there is anything to do, for which the link has to last. As with [onChanged], it mustn't wait. */
    @Volatile var onBusy: (Boolean) -> Unit = {}

    @Volatile var state = RingState.NOTHING
        private set

    /** Whether the phone rings one by itself, so that a tap means [dismiss], whatever else is going on. */
    val ringing get() = state >= RingState.TIMER

    /**
     * Whether one rings here, whoever rings it. A tap means [dismiss] then too, as the user can't tell
     * the two apart, but not while [nova.phone.talk.Talk.inTurn], as then it is for Talk. Talk's own
     * tap wouldn't stop it: it starts a recording, and the ring comes back if nothing is said.
     */
    val ringsHere get() = state >= RingState.BRAINS_TIMER

    /**
     * Whether anything has rung here for [UNANSWERED] with nobody stopping it, whoever rings it. It is the one who knows of
     * the brain's rings and the phone's own, and it counts the silence between the brain's rounds too.
     */
    val unanswered: Boolean
        @Synchronized get() = here.values.any { each -> each.noticedAt.let { it != null && running() - it >= UNANSWERED } }

    init {
        mouth.onEnded = { id, _, _ -> ended(id) }
    }

    /** Sets the phone's alarm for whatever is next. Called as the app starts, and once the phone's clock has been changed. */
    @Synchronized fun set() {
        // One which rang as the app was ended carries on at once.
        val cutShort = copy.going().any { it.alarm.id !in here }
        val next = copy.next(except = here.keys)
        alarmSet = running()
        wakeAt(when {
            cutShort || (here.isNotEmpty() && !attended) -> now()
            here.isEmpty() -> next
            // Should Android end the app all the same, this brings it back, and what rang is found again.
            else -> min(next ?: Long.MAX_VALUE, now() + BACKSTOP)
        })
    }

    /** The phone's alarm has gone off, and the service runs. It returns with [state] saying whether there is anything to do. */
    @Synchronized fun goneOff() {
        attended = true
        for (each in copy.going()) {
            if (each.alarm.id in here) continue
            // Never more than a whole ring, even if the phone's clock has been put back since.
            val left = min(RING_LIMIT, each.since + RING_LIMIT - now())
            if (left <= 0) copy.ended(each.alarm.id)
            else here[each.alarm.id] = newDue(each.alarm).apply {
                until = began + left
                by = By.PHONE
                noticedAt = cameDue(each.since)
            }
        }
        val new = copy.due(EARLY).filter { it.id !in here }
        for (alarm in new) here[alarm.id] = newDue(alarm)
        if (new.isNotEmpty() && !linked()) askForLink()
        update()
    }

    private fun newDue(alarm: Alarm) = Due(alarm, cameDue(alarm), running())

    /** When it came due, by the clock which can't be changed. Asked at once, as the phone's may be changed later. */
    private fun cameDue(alarm: Alarm) = cameDue(alarm.due)
    private fun cameDue(at: Long) = running() - max(0L, now() - at)

    /** The user has stopped what rings, whoever rings it. One nobody has heard yet still will. */
    @Synchronized fun dismiss() = stop { copy.dismissed(it.id) }

    /** The user has put off what rings, whoever rings it, for as long as the brain last said a snooze lasts. */
    @Synchronized fun snooze() {
        val until = now() + copy.snoozeMinutes * MINUTE
        stop { copy.snoozed(it, until) }
    }

    private fun stop(noted: (Alarm) -> Unit) {
        val rings = here.values.filter { it.by != By.NOBODY }
        if (rings.isEmpty()) return
        val link = connection
        if (rings.any { it.by == By.BRAIN }) {
            link?.refusing = true
            hushBrain()
        }
        for (each in rings) {
            drop(each)
            noted(each.alarm)
        }
        stopped += rings.map { it.alarm }
        if (link == null) {
            tellAfresh()
        } else {
            telling = Telling(running() + TELL_FOR, afresh = false)
            tellBrain(link)
        }
        update()
    }

    /**
     * Says on the [link] there is what was stopped. While the brain has yet to settle what it was told
     * before, this waits for that, as [takeOver] comes back to it.
     */
    private fun tellBrain(link: Connection) {
        if (link.report != null) return
        val new = newReport()
        link.report = new
        later(0) {
            // On a link made since, the brain has been told already.
            if (awaited(new) && !tell(new)) tellAfresh()
        }
    }

    /** Has the brain told on a new link, which begins with all it hasn't said that it has. */
    @Synchronized private fun tellAfresh() {
        telling = Telling(running() + TELL_FOR, afresh = true)
        askForLink()
    }

    @Synchronized private fun awaited(which: Report) = connection?.report === which

    /**
     * All the brain is to hear, as it stands. What is here is in it even if nobody rings it yet, as a
     * brain which was off as one came due only knows that it missed it.
     */
    private fun newReport() = copy.awayReport().copy(ringing = here.keys.toSet())

    /** The link is up. Returns what the brain is to be told in "away", the first thing on each connection. */
    @Synchronized fun connected(): Report {
        forgetLink()
        val link = Connection(now())
        connection = link
        // The brain has the phone to catch up first, so this link isn't given up for another meanwhile.
        if (telling != null) telling = Telling(running() + TELL_FOR, afresh = true)
        for (each in here.values) {
            if (each.by == By.NOBODY) each.until = min(each.began + LONGEST_WAIT, running() + BRAIN_WAIT)
        }
        update()
        return newReport().also { link.report = it }
    }

    /** The link is down, or was never up: this may be called at any time. */
    @Synchronized fun lost() {
        if (forgetLink() && !linked()) askForLink()
        update()
    }

    /** The brain can't ring here any more. What it rang waits for it again, and this says whether anything does. */
    private fun forgetLink(): Boolean {
        connection = null
        // One which came due too long ago isn't made up for, as it wouldn't be by an app which had been closed.
        val (again, over) = here.values.filter { it.by == By.BRAIN }.partition { running() - it.since <= GRACE }
        for (each in again) here[each.alarm.id] = Due(each.alarm, each.since, running()).apply { noticedAt = each.noticedAt }
        for (each in over) drop(each)
        return again.isNotEmpty()
    }

    /**
     * One message from the brain, in the order it sent them. Those which aren't about alarms are passed
     * over. Gives whether it is more of a ring which was stopped here, by a brain which has yet to hear
     * of that, for Talk to refuse.
     */
    @Synchronized fun take(message: Message): Boolean {
        val fields = message.fields
        when (message.type) {
            "alarms" -> (fields.opt("entries") as? JSONArray)?.let {
                takeCopy(alarmsIn(it), fields.number("snooze_minutes")?.toInt())
            }
            "away_settled" -> takeOver()
            "state" -> (fields.opt("volumes") as? JSONObject)?.volume("alarm")?.let { copy.volume = it }
            "play_sound" -> if (fields.text("kind") == "announcement") {
                val refused = heardBrain(fields.text("name")?.substringAfterLast('/'))
                connection?.refusing = refused
                return refused
            }
            // The words which follow a ring's sound don't say what they are about.
            "play_stream" -> return connection?.refusing == true && fields.text("kind") == "announcement"
        }
        return false
    }

    private fun takeCopy(entries: List<Alarm>, snooze: Int?) {
        val before = copy.listed.associate { it.id to it.due }
        copy.replace(entries, snooze)
        // The brain lists what it rings as due from when it began, which is late for one it was off for.
        // Never earlier than it was, as the phone's clock may have been put forward since.
        for (alarm in copy.listed) here[alarm.id]?.let { it.since = max(it.since, cameDue(alarm)) }
        val since = connection?.since
        if (since != null && !room.inCall) {
            // The brain was here as it came due and still lists it afterwards, so it rings it, if
            // perhaps not aloud yet: in a conversation it waits for a gap. A brain whose clock is
            // ahead says so before its time here, but by then it lists it as due from when it began.
            for (alarm in copy.due(SLACK).filter { it in copy.listed }) {
                val began = alarm.due <= now() || before[alarm.id]?.let { it != alarm.due } == true
                if (began && since <= alarm.due) leaveToBrain(alarm)
            }
        }
        dropUnlisted()
        update()
    }

    /** The brain has saved what it was told, and rings what it was told of as the link came up. */
    private fun takeOver() {
        val link = connection ?: return
        val report = link.report ?: return
        copy.settled(report)
        link.report = null
        val first = !link.settled
        link.settled = true
        if (stoppedHere().isEmpty()) {
            telling = null
            link.refusing = false
            stopped = emptyList()
        } else {
            // One was stopped since then.
            tellBrain(link)
        }
        for (id in report.snoozed.keys - stoppedHere()) handOver(id)
        dropUnlisted()
        // In a call the brain's own ring wouldn't be heard, nor seen.
        if (first && !room.inCall) {
            for (each in here.values.filter { it.alarm.id in report.ringing }) leaveToBrain(each.alarm)
        }
        update()
    }

    /** What the user stopped or snoozed here which the brain hasn't said that it has. */
    private fun stoppedHere() = copy.awayReport().let { it.dismissed + it.snoozed.keys }

    /**
     * The brain has the one which was snoozed here as [id]. If it has come due again meanwhile, what is here
     * of it goes on as the brain's own, which has another id and which it rings at once.
     */
    private fun handOver(id: String) {
        val each = here[id] ?: return
        drop(each)
        copy.ended(id)
        val brains = copy.listed.find { it.snoozedFrom == id } ?: return
        leaveToBrain(brains)
        here.getValue(brains.id).noticedAt = each.noticedAt
    }

    /**
     * The brain plays one of Nova's sounds here, and a ring is known by its sound. Gives whether it is
     * only of one which was stopped here, which goes on at the brain until it has heard.
     */
    private fun heardBrain(sound: String?): Boolean {
        // In a call it is refused, so nobody hears it.
        if (room.inCall) return false
        val over = stoppedHere()
        // One which is here has come due, though the phone's clock may have been put back since.
        val rings = copy.listed.filter {
            it.sound == sound && it.id !in over && it.snoozedFrom !in over && (it.id in here || it.due - SLACK <= now())
        }
        for (alarm in rings) {
            leaveToBrain(alarm)
            notice(here.getValue(alarm.id))
        }
        update()
        // One still to ring here has perhaps yet to be listed, by a brain which was off as it came due.
        val another = rings.isNotEmpty() || here.values.any { it.alarm.sound == sound }
        return !another && (copy.listed + stopped).any { it.sound == sound && (it.id in over || it.snoozedFrom in over) }
    }

    /** The user hears or feels it, from now if he hasn't yet. */
    private fun notice(each: Due) {
        if (each.noticedAt == null) each.noticedAt = running()
    }

    /** The brain rings this one, so it doesn't here. */
    private fun leaveToBrain(alarm: Alarm) {
        val each = here.getOrPut(alarm.id) { newDue(alarm) }
        if (each.by == By.PHONE) {
            hush(each)
            copy.takenOver(alarm.id)
        }
        each.by = By.BRAIN
    }

    /**
     * Ends those which are over at the brain. Until it has saved what it was told it may not list one
     * which is due here, as it only knows that it missed it.
     */
    private fun dropUnlisted() {
        if (connection?.settled != true) return
        // One snoozed here is the phone's own until the brain has it, and never listed by the id it has here.
        val own = copy.awayReport().snoozed.keys
        for (each in here.values.filter { each -> each.alarm.id !in own && copy.listed.none { it.id == each.alarm.id } }) {
            drop(each)
            copy.ended(each.alarm.id)
            // It was dismissed elsewhere or it rang out, which can't be told apart, and nothing else says that it went off.
            if (each.by == By.PHONE && room.inCall) onMissed(each.alarm)
        }
    }

    private fun drop(each: Due) {
        here -= each.alarm.id
        hush(each)
    }

    /** Not from here, as whoever is asked may be waiting for the Ringer. One which has come up by then will do. */
    private fun askForLink() {
        val old = connection
        later(0) { if (!anotherThan(old)) wantLink() }
    }

    @Synchronized private fun anotherThan(old: Connection?) = connection != null && connection !== old

    @Synchronized private fun tick() {
        val at = running()
        val before = here.size
        for (each in here.values.toList()) {
            when (each.by) {
                By.NOBODY -> if (at >= each.until) ring(each)
                // Its rounds are refused in a call, so that nobody would know of it if it didn't ring here.
                By.BRAIN -> if (room.inCall) ring(each)
                By.PHONE -> if (at >= each.until) {
                    drop(each)
                    copy.ended(each.alarm.id)
                    if (room.inCall) onMissed(each.alarm)
                }
            }
        }
        val wait = telling
        if (wait != null && at >= wait.until) {
            // The link may have died without a word, so it is given up for another, once.
            if (wait.afresh) telling = null else tellAfresh()
        }
        sound()
        if (here.size != before || (here.isNotEmpty() && at >= alarmSet + RENEW)) set()
        ticking = false
        follow(TICK)
    }

    private fun ring(each: Due) {
        copy.rang(each.alarm)
        each.by = By.PHONE
        each.until = running() + RING_LIMIT
    }

    /**
     * Has what is heard follow what rings. Only ever from [tick], as starting a sound takes a moment
     * and the rest is called on threads which have none to spare. A sound which has ended is
     * started again here too, so that one which can't be played isn't tried without a pause.
     */
    private fun sound() {
        // How loud a ring is, or null for silence, which is what a phone call gets, after one buzz.
        val volume = if (room.inCall) null else copy.volume
        val rings = here.values.filter { it.by == By.PHONE }
        quietOthers(volume != null && rings.isNotEmpty())
        // One buzz does for all of them. One which couldn't be felt is tried again.
        val felt = volume == null && rings.any { it.noticedAt == null } && room.buzz()
        if (felt) buzzed = true
        for (ring in rings) {
            if (volume != null || felt) notice(ring)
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

    private fun play(ring: Due, volume: Float) {
        val id = "ring-${++sounds}"
        // Before it starts, as it may be over before the mouth has answered.
        ring.playing = id
        ring.volume = volume
        val names = listOf(ring.alarm.sound, usualSound(ring.alarm.kind))
        if (names.none { mouth.sound(id, it, rings = true, volume, 0.0, null) }) ring.playing = null
    }

    private fun hush(ring: Due) {
        val playing = ring.playing ?: return
        ring.playing = null
        mouth.stop(playing)
    }

    @Synchronized private fun ended(id: String) {
        here.values.find { it.playing == id }?.playing = null
    }

    /** Once for each time, so that an app the user starts over a ring keeps its sound. */
    private fun quietOthers(on: Boolean) {
        if (on == quieting) return
        quieting = on
        if (on) room.quietOthers() else room.letOthersPlay()
    }

    /** What follows any change but those of [tick]. */
    private fun update() {
        set()
        follow(0)
    }

    /** Brings the other apps and [state] into line with what is here, and looks again in [wait] if there is anything to do. */
    private fun follow(wait: Long) {
        val rings = here.values.filter { it.by == By.PHONE }
        val brains = here.values.filter { it.by == By.BRAIN }
        if (rings.isEmpty()) {
            quietOthers(false)
            // Or it would come after Stop, as if that had done nothing.
            if (buzzed) room.endBuzz()
            buzzed = false
        }
        val new = when {
            rings.any { it.alarm.kind == "alarm" } -> RingState.ALARM
            rings.isNotEmpty() -> RingState.TIMER
            brains.any { it.alarm.kind == "alarm" } -> RingState.BRAINS_ALARM
            brains.isNotEmpty() -> RingState.BRAINS_TIMER
            here.isNotEmpty() -> RingState.WAITING
            telling != null -> RingState.TELLING
            else -> RingState.NOTHING
        }
        val before = state
        state = new
        // The service has left the foreground by itself, or is about to.
        if (new <= RingState.TELLING) attended = false
        if (new != before) onChanged()
        if ((new == RingState.NOTHING) != (before == RingState.NOTHING)) onBusy(new != RingState.NOTHING)
        if (new == RingState.NOTHING || ticking) return
        ticking = true
        later(wait) { tick() }
    }
}
