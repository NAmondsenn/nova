package nova.phone.drive

import nova.phone.link.Message
import nova.phone.talk.text
import nova.phone.writeWhole
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.Base64
import kotlin.math.max
import kotlin.math.min

private const val MINUTE = 60_000L

/** How soon after the start the link has to be there for a fingerprint to be asked for by itself, in milliseconds. */
private const val JUST_STARTED = 5000L

/** How soon after the start the car has to come for the question to be asked once more, as with the ignition turned on. */
private const val STILL_PARKED = MINUTE

/** How long the brain has for its challenge. One which comes later could have the user look at the phone as he drives. */
private const val CHALLENGE_WAIT = 5000L

/** How long the brain's answer to an end is waited for, and to a pause, which it needs no word of. */
private const val END_WAIT = 5000L
private const val PAUSE_WAIT = 1000L

/** The longest the link of a phase which is over is kept, whatever is still said on it. */
private const val LONGEST_PARTING = 20_000L

/** How long before a walk's end the user is asked whether to keep going. */
private const val ASK_BEFORE = 5 * MINUTE

/** How long a link can look alive after it has died: the 15 seconds of silence it takes, and the ping before them. */
private const val UNSEEN = 20_000L

/** The most minutes a limit may be: a day. */
private const val MOST_MINUTES = 24 * 60

/** The size of the brain's challenge, in bytes. */
private const val CHALLENGE = 32

/** How far a drive has got. [how] is what a link made in it tells the brain of it, or null for a link which is as with no drive. */
enum class Phase(val how: String? = null) {
    OFF,

    /** In the car, listening for the wake word. */
    CAR("car"),

    /** The car has gone and may be back, as after a petrol stop. */
    STOPPED,

    /** With no car, where the user presses to talk. */
    WALK("walk"),
}

/** What the link of a phase which is over is still kept for. */
enum class Parting {
    NONE,

    /** The brain's answer alone. Nova is not to be heard any more. */
    SILENT,

    /** Nova is to say that the drive is over. */
    TO_SAY,

    /** The brain says that it is over, and Nova may be saying the last of it. */
    SAID,
}

/** How long a stop and a walk may last, in minutes. */
data class Limits(val stopMinutes: Int, val walkMinutes: Int)

/** Until the brain has said others. */
private val USUAL = Limits(stopMinutes = 15, walkMinutes = 60)

/**
 * When a drive starts, pauses and ends, and what the brain is told of it: voice_assistant/protocol.py has each of
 * the messages. It knows nothing of the link, the microphone or Android, which follow its [phase].
 * The user knows a drive as hands-free, as it is for walks too, and big things unlocked on one as full access.
 *
 * All of it runs on one thread, by [later], which runs something there after so many milliseconds, and with 0 after
 * whatever was handed over before. [start], [car], [headset], [end], [unlock], [relock] and [key] may be called from any
 * thread, as is a challenge's answer, and only hand over. The rest are for that thread, on which every callback
 * comes too. [now] is a clock which goes on while the phone sleeps.
 *
 * [send] sends the brain a message on the connection which [connected] told of last, or says false if there is none.
 * [onPhase] is called with each new phase, with what the brain is told of it sent already. The link and what is
 * heard are to change with it: at once, or while there is a [parting] once [onParted] is called.
 *
 * [load] gives the limits which [keep] was last given, by an earlier run of the app too, or null.
 */
class Drive(
    private val now: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val send: (String, Map<String, Any?>) -> Boolean,
    private val onPhase: (Phase) -> Unit,
    private val onParted: () -> Unit,
    private val load: () -> Limits?,
    private val keep: (Limits) -> Unit,
) {
    /** From any thread, as the four after it. */
    @Volatile var phase = Phase.OFF
        private set

    /** Whether there is a drive, a stop in one included. It is so from the moment [start] is called. */
    val on get() = starting != null || phase != Phase.OFF

    /** Whether the brain has been given a key which the user has yet to approve or refuse. */
    @Volatile var keyWaits = false
        private set

    /** Whether the phone believes that big things are unlocked, which only the brain's word makes so. */
    @Volatile var big = false
        private set

    @Volatile var parting = Parting.NONE
        private set

    /** Whether headphones are connected, as far as it has been told. */
    @Volatile var headset = false
        private set

    /** Called when any of those has changed. */
    @Volatile var onChanged: () -> Unit = {}

    /**
     * Asks the user for his fingerprint, to sign the brain's [challenge] for a drive which is "car" or "walk". It is
     * only called just after he has started the drive or pressed to unlock, and mustn't wait: the signature, which is
     * DER, is given to answer, from any thread, or null once there will be none. Without one big things stay locked.
     */
    @Volatile var onChallenge: (how: String, challenge: ByteArray, answer: (ByteArray?) -> Unit) -> Unit = { _, _, _ -> }

    /** The brain was asked for a challenge, and has no [key] of this phone's to check the answer with. */
    @Volatile var onNoKey: () -> Unit = {}

    /** Asked whether one of the app's screens is in front of the user now. Without, he is never asked anything again. */
    @Volatile var inFront: () -> Boolean = { false }

    /** Whether the last drive ended by itself, as its stop ran out. */
    @Volatile var ranOut = false
        private set

    // The last start which was asked for, until it has been dealt with.
    @Volatile private var starting: Any? = null

    // Null until they are loaded, and while there are none.
    private var limits: Limits? = null

    // When the drive started, and whether it has yet to have a connection.
    private var startedAt = 0L
    private var fresh = false

    // When the car went, and when the walk began, with how many times its length it has. Then when he was
    // asked about the end it has now, or null.
    private var stoppedAt = 0L
    private var walkFrom = 0L
    private var lengths = 1
    private var asked: Long? = null

    // What he is being asked for his fingerprint for, or null, and when the car joined a walk in the middle of that.
    private var question: Any? = null
    private var joinedAt: Long? = null

    // Whether the brain has yet to say that it knows of the last drive's end.
    private var owed = false

    // From here to the next blank line, for the connection there is, which this one stands for, or null for none:
    // whether it was told of that end, how many answers of the brain's are still to come, and when a challenge was
    // last asked for if it hasn't been dealt with.
    private var connection: Any? = null
    private var endTold = false
    private var awaited = 0
    private var askedAt: Long? = null

    // For how long the link is kept: until the brain has answered and Nova isn't talking, or a while without either.
    private var answered = false
    private var talking = false
    private var partingWait = 0L
    private var partBy = 0L
    private var partAnyway = 0L

    // What the last look at each of the two times is known by, as only that goes on.
    private var timer: Any? = null
    private var partingTimer: Any? = null

    // From the app

    /** The user starts one, and [carHere] is whether the car is connected. Nothing if there is one, or a stop in one. */
    fun start(carHere: Boolean) {
        val mark = Any()
        starting = mark
        hand {
            if (phase == Phase.OFF) begin(carHere)
            // From here on the phase says so. There may have been another meanwhile.
            if (starting === mark) starting = null
        }
    }

    /** The car's Bluetooth has connected, or has gone. */
    fun car(here: Boolean) = hand {
        // The phone may have slept through the end of a stop.
        look()
        if (here) {
            // He tapped before he turned the ignition on, and that takes the question away with the walk's link.
            if (phase == Phase.WALK && !big && (question != null || askedAt != null)) joinedAt = now()
            if (phase == Phase.STOPPED || phase == Phase.WALK) go(Phase.CAR)
        } else if (phase == Phase.CAR) {
            stoppedAt = now()
            if (ask("drive_pause")) part(Parting.SILENT, PAUSE_WAIT)
            go(Phase.STOPPED)
        }
    }

    /** The headphones have connected, or have gone. A walk which had none from its start isn't ended by that. */
    fun headset(here: Boolean) = hand {
        val gone = headset && !here
        val changed = here != headset
        headset = here
        if (changed) onChanged()
        look()
        // He may have taken them off anywhere, so nothing is said aloud.
        if (gone && phase == Phase.WALK) over(aloud = false)
    }

    /** The user ends it. */
    fun end() = hand { if (phase != Phase.OFF) over(aloud = true) }

    /** The user wants big things unlocked now, with his fingerprint. */
    fun unlock() = hand { if (phase.how != null) askForChallenge() }

    /** The user wants them locked again. The brain says nothing of it, as he did that himself. */
    fun relock() = hand {
        if (phase.how == null) return@hand
        // Here first, so that they stay locked whatever becomes of the link.
        lock(false)
        ask("drive_resume", "big" to false)
    }

    /** Gives the brain the [public] half of the key this phone signs with, as DER, for the user to approve. */
    fun key(public: ByteArray) = hand {
        if (send("drive_key", mapOf("key" to Base64.getEncoder().encodeToString(public)))) waitForKey(true)
    }

    // From the link

    /** There is a new connection, made as one on a drive or not. */
    fun connected(driving: Boolean) {
        forgetConnection()
        connection = Any()
        // Before all else, so that it can't end a drive which has begun since.
        if (owed) endTold = ask("drive_end", "aloud" to false)
        if (!driving || phase.how == null) return
        val since = now() - startedAt
        val first = fresh && since <= JUST_STARTED
        fresh = false
        val again = joinedAt.let { it != null && now() - it <= JUST_STARTED && since <= STILL_PARKED && inFront() }
        joinedAt = null
        if (first || again) askForChallenge() else ask("drive_resume", "big" to big)
        // The end of a walk may have come close with no link to ask on.
        look()
    }

    /** That connection has gone. */
    fun lost() {
        forgetConnection()
        // It may never have got through. While the brain does ask, it passes a second one over.
        if (asked.let { it != null && now() - it <= UNSEEN }) asked = null
        leave()
    }

    private fun forgetConnection() {
        connection = null
        endTold = false
        awaited = 0
        askedAt = null
        waitForKey(false)
    }

    private fun waitForKey(yes: Boolean) {
        if (keyWaits == yes) return
        keyWaits = yes
        onChanged()
    }

    /** A message of the brain's on that connection, of which only those about a drive are for this. */
    fun take(message: Message) {
        val fields = message.fields
        when (message.type) {
            "drive" -> (fields.opt("on") as? Boolean)?.let { told(it, fields.opt("big") == true, fields.text("why")) }
            "drive_challenge" -> challenged(fields.text("challenge"))
            "drive_longer" -> longer()
        }
    }

    /** The brain's limits, as it has them now. They count for the drive which is on as well. */
    fun limits(stopMinutes: Int, walkMinutes: Int) {
        val new = Limits(stopMinutes, walkMinutes)
        if (limits == null) limits = load()
        if (new == limits) return
        limits = new
        keep(new)
        look()
    }

    /** The user wants the walk to last as long again. */
    fun longer() {
        if (phase != Phase.WALK) return
        lengths++
        look()
    }

    /** Whether Talk is busy, each time that changes. */
    fun talking(on: Boolean) {
        // The brain says that it is over once Nova has.
        if (talking && !on) partBy = max(partBy, now() + partingWait)
        talking = on
        lookAtParting()
    }

    /** The link of a phase which is over isn't kept any longer. */
    fun leave() {
        if (parting == Parting.NONE) return
        parting = Parting.NONE
        onParted()
        onChanged()
    }

    // What goes on

    private fun hand(what: () -> Unit) = later(0, what)

    private fun begin(carHere: Boolean) {
        if (limits == null) limits = load()
        startedAt = now()
        fresh = true
        joinedAt = null
        ranOut = false
        walkFrom = startedAt
        lengths = 1
        asked = null
        go(if (carHere) Phase.CAR else Phase.WALK)
    }

    /** Says something the brain answers, with how the drive stands or with a challenge. False if there is no link. */
    private fun ask(type: String, vararg fields: Pair<String, Any?>): Boolean {
        val sent = send(type, mapOf(*fields))
        if (sent) awaited++
        return sent
    }

    private fun askForChallenge() {
        // The brain locks them as it is asked.
        lock(false)
        if (ask("drive_ask")) askedAt = now()
    }

    private fun lock(unlocked: Boolean) {
        if (big == unlocked) return
        big = unlocked
        onChanged()
    }

    private fun go(to: Phase) {
        phase = to
        // Whoever asks it takes it away.
        question = null
        if (to == Phase.OFF) big = false
        // Its link is another one, so nothing more is waited for on the last.
        if (to.how != null) parting = Parting.NONE
        onPhase(to)
        onChanged()
        look()
    }

    private fun over(aloud: Boolean) {
        owed = true
        endTold = ask("drive_end", "aloud" to aloud)
        if (endTold) part(if (aloud) Parting.TO_SAY else Parting.SILENT, END_WAIT)
        go(Phase.OFF)
    }

    /** Sees whether a stop or a walk is over, or nearly, and looks again when it next may be. */
    private fun look() {
        val limits = limits ?: USUAL
        val at = now()
        val left = when (phase) {
            Phase.STOPPED -> stoppedAt + limits.stopMinutes * MINUTE - at
            Phase.WALK -> walkFrom + lengths * limits.walkMinutes * MINUTE - at
            else -> null
        }
        timer = null
        if (left == null) return
        if (left <= 0) {
            ranOut = phase == Phase.STOPPED
            over(aloud = phase == Phase.WALK)
            return
        }
        var wait = left
        if (phase == Phase.WALK) {
            // Given longer since, he is asked again before that is over.
            if (left > ASK_BEFORE) {
                asked = null
                wait = left - ASK_BEFORE
            } else if (asked == null && send("drive_ending", emptyMap())) {
                asked = at
            }
        }
        val new = Any()
        timer = new
        later(wait) { if (timer === new) look() }
    }

    // What the brain says

    private fun told(on: Boolean, nowBig: Boolean, why: String?) {
        // The user's own word for it at the brain is never an answer to anything said here.
        val said = why == "said"
        val answer = !said && awaited > 0
        if (answer) awaited--
        if (askedAt != null && awaited == 0) {
            askedAt = null
            if (why == "no_key") onNoKey()
        }
        // Whatever else it says unasked while a key waits is that the user has settled that.
        if (!answer && !said && keyWaits) {
            waitForKey(false)
        }
        if (!on && endTold) {
            // The answer to the end it was told of, which isn't that of a drive which has begun since.
            endTold = false
            owed = false
            partAnswered()
        } else if (!on && phase != Phase.OFF) {
            // What was on its way as the brain said so has begun another there.
            owed = awaited > 0
            part(Parting.SAID, END_WAIT)
            go(Phase.OFF)
            partAnswered()
        } else if (phase.how != null) {
            // With another answer still to come this one is of how things were before what he has done since.
            if (!nowBig || awaited == 0) lock(nowBig)
        } else if (phase == Phase.STOPPED) {
            // It calls them locked through a stop, and has them as they were after it.
            partAnswered()
        }
    }

    private fun challenged(text: String?) {
        val at = askedAt
        val how = phase.how
        if (awaited > 0) awaited--
        val challenge = try {
            Base64.getDecoder().decode(text ?: return)
        } catch (e: IllegalArgumentException) {
            return
        }
        if (at == null || how == null || challenge.size != CHALLENGE) return
        askedAt = null
        if (now() - at > CHALLENGE_WAIT) return
        val on = connection
        val new = Any()
        question = new
        var signed = false
        onChallenge(how, challenge) { signature ->
            hand {
                if (question === new) question = null
                // The brain takes one answer, for the phase it was asked in, and has locked everything on another connection.
                if (signature != null && !signed && connection === on && phase.how == how) {
                    signed = true
                    ask("drive_start", "how" to how, "signature" to Base64.getEncoder().encodeToString(signature))
                }
            }
        }
    }

    // What the link is still kept for

    private fun part(what: Parting, wait: Long) {
        parting = what
        answered = false
        partingWait = wait
        partBy = now() + wait
        partAnyway = now() + LONGEST_PARTING
        lookAtParting()
    }

    private fun partAnswered() {
        answered = true
        lookAtParting()
    }

    private fun lookAtParting() {
        partingTimer = null
        if (parting == Parting.NONE) return
        val at = now()
        if (at >= partAnyway || (!talking && (answered || at >= partBy))) {
            leave()
            return
        }
        val new = Any()
        partingTimer = new
        later((if (talking) partAnyway else min(partBy, partAnyway)) - at) { if (partingTimer === new) lookAtParting() }
    }
}

/** What [from] says of the two, or null unless it says both and they make sense. It is the brain's state's, and the file's. */
internal fun limitsIn(from: JSONObject): Limits? {
    val stop = from.opt("stop_minutes") as? Int ?: return null
    val walk = from.opt("walk_minutes") as? Int ?: return null
    return Limits(stop, walk).takeIf { stop in 1..MOST_MINUTES && walk in 1..MOST_MINUTES }
}

/** Those kept in [file], or null if there are none which can be read. */
internal fun readLimits(file: File): Limits? = try {
    limitsIn(JSONObject(file.readText()))
} catch (e: IOException) {
    null
} catch (e: JSONException) {
    null
}

/** Keeps them in [file], for a drive which starts with no link. */
internal fun writeLimits(file: File, limits: Limits) = try {
    writeWhole(file, JSONObject().put("stop_minutes", limits.stopMinutes).put("walk_minutes", limits.walkMinutes).toString())
} catch (e: IOException) {
    // The phone is full, say. They count for as long as the app runs, and the brain says them again.
}
