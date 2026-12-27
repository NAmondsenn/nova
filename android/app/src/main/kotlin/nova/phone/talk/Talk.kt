package nova.phone.talk

import nova.phone.link.Message
import org.json.JSONObject
import kotlin.math.min

/** What the screen shows of Nova. */
enum class Face {
    IDLE, LISTENING, THINKING, SPEAKING,

    /** The brain can't be reached. */
    NO_LINK,

    /** The user tapped during a phone call, which Nova leaves alone. */
    IN_CALL,
}

// In milliseconds: how long a tap waits for a brain which isn't connected, how long the microphone
// may give nothing at all before a recording is given up, and how long a call is shown for.
private const val LINK_WAIT = 3000L
private const val NO_AUDIO = 3000L
private const val CALL_SHOWN = 3000L

// The longest one request is recorded for, in seconds, whatever the brain's setting says.
private const val MOST_SECONDS = 30.0

// 16-bit sound at 16 kHz, as the ear gives it.
private const val BYTES_A_SECOND = 32_000

/**
 * What a tap and each of the brain's messages do: the phone's version of what satellite.py does for
 * a satellite which is pressed to talk. voice_assistant/protocol.py says what each message means.
 * What plays is kept account of in [Sounds], and the rest is here.
 *
 * It has no threads or locks of its own, as all of it runs on one thread which the app gives it.
 * [tap], [take], [linked], [stopRing] and [quit] are called on that thread, and [inTurn] is asked
 * there. [take] and [linked] are called in the order the link said them. [later] runs something on it
 * after so many milliseconds, and with 0 as soon as whatever is running, and whatever was handed over
 * before, is done. The ear, the mouth and the room may call back from any thread and at any moment, as
 * each such call is handed over here with later(0). [onFace] and [onBusy] are called on Talk's thread.
 * It must not be Android's main one, which may not use the network, as [send] does.
 *
 * [onFace] is given each new face, from IDLE. [onBusy] is given true from a tap until its reply or
 * its conversation is over, and while anything the brain started plays here, so that nothing cuts
 * the link meanwhile.
 */
class Talk(
    private val send: (String, Map<String, Any?>, ByteArray) -> Boolean,
    private val ear: Ear,
    private val mouth: Mouth,
    private val room: Room,
    private val later: (Long, () -> Unit) -> Unit,
    private val onFace: (Face) -> Unit,
    private val onBusy: (Boolean) -> Unit,
) {
    /**
     * One recording being sent to the brain. [tapped] is that a tap began it, and not the brain's
     * listen. An [open] one is a conversation's, which its replies play over and which only the
     * brain or a tap ends.
     */
    private class Recording(var id: String?, val tapped: Boolean, var open: Boolean) {
        // Every number the brain may stop it by, of which id is the latest.
        val ids = mutableSetOf(id)
        var bytes = 0L
    }

    // Null until the link has first said, and again from quit until the next one says.
    private var up: Boolean? = null

    // The recording being sent. The microphone is open while there is one, and at no other time.
    private var recording: Recording? = null

    private val sounds = Sounds(mouth) { type, fields -> send(type, fields, ByteArray(0)) }

    // The tap which is waiting for the brain to be reached.
    private var waiting: Any? = null

    // From a tap, or the brain listening by itself, until the brain's allow, which ends every turn.
    private var turn = false
    private var conversing = false

    /**
     * Whether a tap's turn or a conversation is going on, from the tap's wait for the brain to its end,
     * so that another tap is for that. It isn't while the brain only plays something.
     */
    val inTurn get() = waiting != null || turn || conversing

    // Whether a recording has ended for the brain to answer, and it has neither spoken nor ended the turn since.
    private var thinking = false

    private var inCall = room.inCall
    private var callShown: Any? = null

    // Whether other apps have been asked to be quiet.
    private var quieting = false

    // What the brain was last told of the headphones, and whether of a microphone which gave nothing.
    private var unheard: Boolean? = null
    private var micSilent = false

    // What the brain has said: full volume and ten seconds until it does, as satellite.py has them.
    private var general = 1f
    private var longestRequest = 10.0
    private var phrase: Pair<Int, ByteArray>? = null

    private var taps = 0
    private var ownSounds = 0

    // What onFace and onBusy were last given.
    private var face = Face.IDLE
    private var busy = false

    init {
        mouth.onEnded = { id, stopped, position ->
            later(0) {
                sounds.ended(id, stopped, position)
                settle()
            }
        }
        room.onChanged = { later(0) { roomChanged() } }
        room.onInterrupted = { on -> later(0) { if (quieting) sounds.interrupt(on) } }
        room.onTaken = { later(0) { soundTaken() } }
    }

    /** The user tapped: it starts a recording, or ends the one being made, or cuts in on a conversation's reply. */
    fun tap() {
        lookForCall()
        val current = recording
        when {
            inCall -> showCall()
            // Tapped again before the brain was reached, which gives the first tap up.
            waiting != null -> waiting = null
            current == null -> if (up == true) begin() else waitForBrain()
            current.open && sounds.replying() -> cutIn(current)
            else -> endRecording("pressed", answered = true)
        }
        settle()
    }

    /** Whether a wake word would be answered now. */
    fun hearsWake() = false

    /** The wake word was said, with [preRoll] as what was heard just before. */
    fun woken(preRoll: ByteArray) {}

    /** Whether there is a drive in the car or a walk. */
    fun driving(on: Boolean) {}

    /** The drive is over, and only what the brain says is still heard. */
    fun lastWords(hush: Boolean) {}

    /**
     * The brain was reached, or can't be. Each loss has to be told, even of a link which is about to
     * be replaced by another, as it may be all which closes the microphone.
     */
    fun linked(yes: Boolean) {
        up = yes
        if (yes) {
            tellOfHeadphones(connecting = true)
            if (micSilent) tell("microphone", "problem" to "mic_silent")
            if (waiting != null) {
                waiting = null
                begin()
            }
        } else {
            forgetBrain()
        }
        settle()
    }

    /**
     * The user said stop, on the notification. Whatever is going on here ends at once, with nothing
     * said, and nothing more is taken from this link, which the app then drops: only that ends a
     * conversation at the brain. A tap after it waits for the next link.
     */
    fun quit() {
        // Something the brain said before it knew would otherwise start things up again.
        if (up == true) up = null
        turn = false
        conversing = false
        thinking = false
        callShown = null
        endAll()
    }

    /**
     * The user stopped a ring, which [nova.phone.alarms.Ringer] has the brain told of. What the brain
     * plays of it ends at once, and whatever else is going on goes on.
     */
    fun stopRing() {
        sounds.stop { it.kind == "announcement" }
        settle()
    }

    /**
     * The brain sent a message. A field which is missing or makes no sense has it passed over, as the
     * brain may be newer. A sound isn't played if it is [refused], which the Ringer says of more of a
     * ring which was stopped.
     */
    fun take(message: Message, refused: Boolean) {
        // Left over from a connection known to be gone, a listen would open the microphone for nobody.
        if (up != true) return
        val fields = message.fields
        when (message.type) {
            "listen" -> listen(fields)
            "stop_listening" -> stopListening(fields)
            "conversation" -> (fields.opt("on") as? Boolean)?.let { converse(it) }
            "play_sound" -> sounds.playSound(fields, inCall || refused, recordingTap())
            "play_stream" -> if (sounds.playStream(fields, inCall || refused, recordingTap())) thinking = false
            "stream_audio" -> sounds.streamAudio(fields, message.payload)
            "stream_end" -> sounds.streamEnd(fields)
            "set_playback" -> sounds.setPlayback(fields)
            "stop" -> sounds.stopSounds(fields)
            "silence" -> fields.text("kind")?.let { sounds.silence(it) }
            "allow" -> fields.text("kind")?.let { allow(it) }
            "state" -> takeState(fields)
            "phrase" -> {
                val rate = fields.opt("rate")
                if (rate is Int && rate in RATES && message.payload.isNotEmpty()) phrase = rate to message.payload
            }
            // Anything else is for a computer, for another part of the app, or for an app newer than this.
        }
        settle()
    }

    private fun tell(type: String, vararg fields: Pair<String, Any?>) = send(type, mapOf(*fields), ByteArray(0))

    // Recording

    private fun waitForBrain() {
        // The last tap's answer, that the brain can't be reached.
        sounds.stop { it.kind == "reply" }
        quietOthers()
        val wait = Any()
        waiting = wait
        later(LINK_WAIT) {
            if (waiting === wait) {
                waiting = null
                sayCantReach()
                settle()
            }
        }
    }

    private fun begin() {
        val talkedOver = sounds.replying()
        sounds.stop { it.kind == "reply" }
        // Before the other apps are quietened, which lets out whatever waits here for the map.
        sounds.silence("announcement")
        quietOthers()
        turn = true
        val id = "wake-${++taps}"
        if (!tell("wake", "talked_over" to talkedOver, "pre_roll" to 0, "recording" to id, "pressed" to true)) {
            linked(false)
            return
        }
        playTapped()
        record(Recording(id, tapped = true, open = false))
    }

    /** A tap over a reply in a conversation: the recording goes on, as what the user says next is already in it. */
    private fun cutIn(current: Recording) {
        sounds.stop { it.kind == "reply" }
        quietOthers()
        if (tell("cut_in", "recording" to current.id)) playTapped() else linked(false)
    }

    private fun listen(fields: JSONObject) {
        val id = fields.text("recording")
        val open = fields.opt("open") == true
        val current = recording
        if (current != null) {
            // What is being sent already is the answer.
            if (id != null) {
                current.ids += id
                current.id = id
            }
            if (open) current.open = true
            return
        }
        // Left without an answer, which the brain waits two seconds for. Told at once that it was
        // over, a conversation would listen again at once, and go on so all through the call.
        if (inCall) return
        turn = true
        record(Recording(id, tapped = false, open = open))
    }

    /** The one place which opens the microphone. */
    private fun record(new: Recording) {
        recording = new
        val opened = ear.open { piece -> later(0) { heard(new, piece) } }
        // The brain's own listen is given the usual time to hear nothing in, as a conversation would
        // otherwise ask again and again without a pause.
        if (opened || !new.tapped) expectMore(new) else giveUp(new)
    }

    /** The one place which closes the microphone, before anything else which could go wrong. */
    private fun endRecording(reason: String?, answered: Boolean) {
        if (recording == null) return
        recording = null
        ear.close()
        if (answered) thinking = true
        if (reason != null) tell("audio_end", "reason" to reason)
    }

    private fun heard(from: Recording, piece: ByteArray) {
        // One which was on its way as its recording ended is no part of the next.
        if (recording !== from) return
        if (micSilent) {
            micSilent = false
            tell("microphone", "problem" to null)
        }
        if (!send("audio", emptyMap(), piece)) {
            linked(false)
            return
        }
        from.bytes += piece.size
        // A tap's turn of a conversation has the brain's own limit, which is far longer, for as long as that lasts.
        val limited = !from.open && !(from.tapped && conversing)
        if (limited && from.bytes >= longestRequest * BYTES_A_SECOND) {
            endRecording("limit", answered = true)
            settle()
        } else {
            expectMore(from)
        }
    }

    private fun expectMore(from: Recording) {
        val had = from.bytes
        later(NO_AUDIO) {
            if (recording === from && from.bytes == had) {
                giveUp(from)
                settle()
            }
        }
    }

    /** The microphone gave nothing: the brain is told, for its settings page, and asked to say so. */
    private fun giveUp(from: Recording) {
        endRecording("cancelled", answered = false)
        val known = micSilent
        micSilent = true
        // A conversation listens again as soon as a turn ends, and would say it every few seconds.
        if (known && !from.tapped) return
        tell("microphone", "problem" to "mic_silent")
        tell("say", "what" to "mic_silent")
    }

    private fun stopListening(fields: JSONObject) {
        val id = fields.text("recording")
        val current = recording ?: return
        // One for a recording which is over, crossing the next on its way, leaves that one going.
        if (id == null || id in current.ids) endRecording(null, answered = true)
    }

    /**
     * Whether a tap is being recorded. A reply would play into the microphone and come back as the
     * user's next request. A conversation's recording is meant to be played over, and so is the
     * answer to a question, by its chime.
     */
    private fun recordingTap() = recording?.let { it.tapped && !it.open } == true

    private fun converse(on: Boolean) {
        conversing = on
        if (on) turn = true else if (recording?.open == true) endRecording(null, answered = false)
    }

    // Nova's own sounds, which the brain knows nothing of

    /** The sound which answers a tap. It is over in a moment, so nothing keeps account of it. */
    private fun playTapped() {
        mouth.sound("own-${++ownSounds}", "listening.wav", "reply", general, 0.0, null)
    }

    private fun sayCantReach() {
        if (inCall) return
        val id = "own-${++ownSounds}"
        val words = phrase
        if (words != null) {
            mouth.stream(id, "reply", words.first, 1, general, paused = false)
            mouth.add(id, words.second)
            mouth.end(id)
        } else if (!mouth.sound(id, "cant_reach_server.wav", "reply", general, 0.0, null)) {
            return
        }
        sounds.keep(Sounds.Playing(id, "reply", spoken = true, brains = false, paused = false))
    }

    // The brain, the room and the screen

    /** The brain sends this as each turn ends, whatever came of it, and in a gap of a conversation. */
    private fun allow(kind: String) {
        sounds.allow(kind)
        thinking = false
        // With a recording going, it is the end of the turn before.
        if (recording == null && !conversing) turn = false
    }

    private fun takeState(fields: JSONObject) {
        fields.optJSONObject("volumes")?.volume("general")?.let { general = it }
        fields.number("longest_request")?.takeIf { it >= 1 }?.let { longestRequest = min(it, MOST_SECONDS) }
    }

    /** Ends all the brain was doing here, as nothing will now come to end it, and says so if the user was waiting for it. */
    private fun forgetBrain() {
        val waitedFor = turn || conversing
        endRecording(null, answered = false)
        thinking = false
        turn = false
        conversing = false
        sounds.forgetBrain()
        if (waitedFor) sayCantReach()
    }

    private fun roomChanged() {
        lookForCall()
        tellOfHeadphones()
        settle()
    }

    private fun lookForCall() {
        val before = inCall
        inCall = room.inCall
        if (inCall && !before) endAll()
    }

    /**
     * Ends whatever is recorded and played here. The brain is told last, as on a bad signal a send
     * can wait a long time, and Nova would talk on over a call meanwhile.
     */
    private fun endAll() {
        val recorded = recording != null
        waiting = null
        endRecording(null, answered = false)
        sounds.stop { true }
        settle()
        if (recorded) tell("audio_end", "reason" to "cancelled")
    }

    private fun showCall() {
        val shown = Any()
        callShown = shown
        later(CALL_SHOWN) {
            if (callShown === shown) {
                callShown = null
                settle()
            }
        }
    }

    /** With headphones on, the microphone hears nothing of Nova, so the user's voice may cut in on it. */
    private fun tellOfHeadphones(connecting: Boolean = false) {
        val on = room.headphones
        if (up != true || (on == unheard && !connecting)) return
        val told = if (on) tell("echo_ready", "ready" to true, "unheard" to true) else tell("echo_ready", "ready" to false)
        if (told) unheard = on
    }

    /**
     * Asked at each tap, too, as another app may have taken the sound for good since the last. One
     * which has it for a moment doesn't keep it from a tap: a voice message would play on into the
     * recording. Android only gives it back before that app has finished if it is let go of and
     * asked for afresh.
     */
    private fun quietOthers() {
        if (sounds.interrupted) {
            sounds.interrupt(false)
            room.letOthersPlay()
        }
        quieting = true
        room.quietOthers()
    }

    /** Another app has the sound for good: a video the user started, say. */
    private fun soundTaken() {
        sounds.stop { it.kind == "reply" }
        sounds.interrupt(false)
        settle()
    }

    /** Brings the other apps, the app's own keeping alive and the screen into line with all the above. */
    private fun settle() {
        val quiet = !inCall && (inTurn || sounds.any { it.kind == "reply" })
        if (quiet && !quieting) quietOthers()
        if (!quiet && quieting) {
            quieting = false
            // Nobody says when the map has finished once the sound isn't asked for.
            sounds.interrupt(false)
            room.letOthersPlay()
        }
        val busyNow = inTurn || sounds.any { true }
        if (busyNow != busy) {
            busy = busyNow
            onBusy(busyNow)
        }
        val faceNow = when {
            inCall && callShown != null -> Face.IN_CALL
            recording != null -> Face.LISTENING
            waiting != null -> Face.THINKING
            up == false -> Face.NO_LINK
            sounds.any { it.spoken && !it.stopped } -> Face.SPEAKING
            thinking -> Face.THINKING
            else -> Face.IDLE
        }
        if (faceNow != face) {
            face = faceNow
            onFace(faceNow)
        }
    }
}
