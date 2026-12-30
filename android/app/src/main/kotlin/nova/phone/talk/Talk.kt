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

// The same wait for a wake word. The brain gives up on three seconds of silence, and this is part of them.
private const val WAKE_WAIT = 1500L

// How long the brain's quiet counts without being told again, and for how long after it is over, as satellite.py
// has them: the last of what is said elsewhere may still be heard.
private const val QUIET_MOST = 60_000L
private const val QUIET_AFTER = 500L

// The longest a direction of the map's is waited for, and for how long after Android has played it, as a car
// plays it a moment later.
private const val MAP_MOST = 10_000L
private const val MAP_AFTER = 500L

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
 * [tap], [woken], [take], [linked], [stopRing], [startsMusic], [driving], [lastWords] and [quit] are called on that thread, and
 * [inTurn], [conversing], [speaks], [muted] and [hearsWake] are asked there. [take] and [linked] are called in the
 * order the link said them.
 * [later] runs something on it after so many milliseconds, and with 0 as soon as whatever is running, and
 * whatever was handed over before, is done. The ear, the mouth and the room may call back from any thread and at any moment, as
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
     * One recording being sent to the brain. [tapped] is that a tap or a wake word began it, and not the
     * brain's listen. An [open] one is a conversation's, which its replies play over and which only the
     * brain or a tap ends.
     */
    private class Recording(var id: String?, val tapped: Boolean, var open: Boolean) {
        // Every number the brain may stop it by, of which id is the latest.
        val ids = mutableSetOf(id)
        var bytes = 0L
    }

    /**
     * One wake word, or with [pressed] a press which does the same. [overMap] is that the map has spoken since, or in the
     * moment before it which goes with it.
     */
    private class Wake(val preRoll: ByteArray, val pressed: Boolean, var overMap: Boolean)

    // Null until the link has first said, and again from quit until the next one says.
    private var up: Boolean? = null

    /** Asked at a press on the headphones which the ear heard of, whether it has stopped something else, such as a ring. */
    var pressStops: () -> Boolean = { false }

    // The recording being sent. The microphone is open while there is one, and at no other time.
    private var recording: Recording? = null

    private val sounds = Sounds(mouth) { type, fields -> send(type, fields, ByteArray(0)) }

    // The tap which is waiting for the brain to be reached, or the Wake.
    private var waiting: Any? = null

    // From a tap, or the brain listening by itself, until the brain's allow, which ends every turn.
    private var turn = false

    /** Whether there is a conversation, with what goes on between its turns. */
    var conversing = false
        private set

    /**
     * Whether a tap's turn or a conversation is going on, from the tap's wait for the brain to its end,
     * so that another tap is for that. It isn't while the brain only plays something.
     */
    val inTurn get() = waiting != null || turn || conversing

    // Whether a recording has ended for the brain to answer, and it has neither spoken nor ended the turn since.
    private var thinking = false

    // Whether there is a drive, or a walk, and whether it is over and this link only still there for that to be said.
    private var driving = false
    private var parting = false

    /** Whether the brain has muted this phone, as far as it has said on this drive. That is for wake words alone. */
    var muted = false
        private set

    // What the brain's quiet is known by while it counts, which is for those too.
    private var quieted: Any? = null

    // Whether the ear, and with it the way of all which plays, is on its way to the headphones or back.
    private var turning = false

    // Whether the map speaks, on a drive, and what its direction is known by while that is waited for.
    private var mapSpeaks = false
    private var direction: Any? = null

    // The last time another app took the sound for a moment, or gave it back.
    private var interruption: Any? = null

    // Whether another app only has the sound for a moment, however long that is: what plays here waits for it only so long.
    private var borrowed = false

    // Whether it has been said that the brain can't be reached, since it last was.
    private var saidAway = false

    private var inCall = room.inCall
    private var callShown: Any? = null

    // Whether other apps have been asked to be quiet.
    private var quieting = false

    // Whether Nova has had another app's music begin since then, and whether that has taken the sound from her.
    private var startsMusic = false
    private var musicTook = false

    // What the brain was last told of the headphones, and whether of a microphone which gave nothing.
    private var unheard: Boolean? = null
    private var micSilent = false

    // Whether the room looks out for another app's music, and whether the brain was last told that some plays.
    private var watchesOthers = false
    private var othersTold = false

    // What the brain has said: full volume and ten seconds until it does, as satellite.py has them.
    private var general = 1f
    private var longestRequest = 10.0
    private var phrase: Pair<Int, ByteArray>? = null

    private var taps = 0
    private var ownSounds = 0

    // The number of the last sound which answered a tap or a wake word.
    private var answer = ""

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
        room.onInterrupted = { on -> later(0) { if (quieting) interrupted(on) } }
        room.onTaken = { later(0) { soundTaken() } }
        ear.follow(object : Comings {
            override fun turning(on: Boolean) {
                turning = on
                holdMouth()
                // Whatever has it turn may not have finished.
                later(0) { settle() }
            }

            override fun pressed() {
                // With something else stopped by it, what goes on here goes on as it was.
                if (pressStops()) ear.fetch() else act(early = false)
            }

            override fun missing() {
                // Which has the brain end a conversation on a walk, as he has said nothing in it.
                endRecording("pressed", answered = false)
                settle()
            }
        })
    }

    /**
     * The user tapped: it starts a recording, or ends the one being made, or cuts in on a conversation's reply. A press on
     * the headphones does the same, whether that comes here or by the ear.
     */
    fun tap() = act(early = turning)

    /** With [early], nothing is heard yet of what he has yet to begin to say, and he only presses again. */
    private fun act(early: Boolean) {
        lookForCall()
        val current = recording
        when {
            inCall -> showCall()
            // Tapped again before the brain was reached, which gives the first tap up.
            waiting != null -> waiting = null
            current == null -> if (up == true) begin() else waitForBrain()
            current.open && sounds.replying() -> cutIn(current)
            early -> {}
            else -> endRecording("pressed", answered = true)
        }
        settle()
    }

    /**
     * Whether a wake word is for Nova now. It isn't in a call, while what the user says is being recorded already,
     * while a tap or another waits for the brain, nor while the brain has said to leave them.
     */
    fun hearsWake() = takesWakes() && !beingHeard

    /** Whether a wake word is only not for Nova because what the user says is being recorded already. */
    fun heardAlready() = takesWakes() && beingHeard

    /** Whether what the user says is being recorded, so that a tap ends it. Over a reply of a conversation one cuts in. */
    val beingHeard get() = recording.let { it != null && !(it.open && sounds.replying()) }

    /**
     * Whether Nova speaks, and a tap would stop her. Over the recording of a conversation she does so too, for which
     * the face is that she listens. One the brain has wait isn't heard.
     */
    val speaks get() = up == true && !beingHeard && sounds.any { it.spoken && !it.stopped && !it.paused }

    private fun takesWakes(): Boolean {
        lookForCall()
        return !inCall && !parting && !muted && quieted == null && waiting == null
    }

    /**
     * The wake word was said, and [preRoll] is what was heard just before. It does what a tap does, except that it
     * ends no recording, and that what the user says is sent from the wake on. Nothing unless [hearsWake]. With [pressed]
     * it was a press on the headphones or in the car instead, and nothing before it was for Nova.
     */
    fun woken(preRoll: ByteArray, pressed: Boolean = false) {
        if (!hearsWake()) return
        val current = recording
        val wake = Wake(preRoll, pressed, overMap = direction != null)
        if (current != null) cutIn(current) else if (up == true) begin(wake) else waitForBrain(wake)
        settle()
    }

    /** Whether there is a drive in the car or a walk now, as each begins and ends. */
    fun driving(on: Boolean) {
        driving = on
        // The brain lets go of a mute as a drive begins, and says so once there is a link.
        muted = false
        // What was said of that before this drive was to a tap, or to another one.
        saidAway = false
        lookAtMap()
        tellOfOthers()
    }

    /**
     * The drive is over, and the link is only kept until Nova has said so. Nothing is recorded any more, whatever the
     * brain asks for, and what it says is heard. What plays now ends if [hush]. It lasts until [quit] or [linked].
     */
    fun lastWords(hush: Boolean) {
        parting = true
        turn = false
        conversing = false
        thinking = false
        endAll(hush)
    }

    /**
     * The brain was reached, or can't be. Each loss has to be told, even of a link which is about to
     * be replaced by another, as it may be all which closes the microphone.
     */
    fun linked(yes: Boolean) {
        up = yes
        parting = false
        if (yes) {
            saidAway = false
            tellOfHeadphones(connecting = true)
            // Which begins with nobody else playing.
            othersTold = false
            if (micSilent) tell("microphone", "problem" to "mic_silent")
            val waited = waiting
            if (waited != null) {
                waiting = null
                begin(waited as? Wake)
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
        parting = false
        turn = false
        conversing = false
        thinking = false
        callShown = null
        // Nothing of this link's will say when either is over, and the next brain would be neither heard nor woken.
        quieted = null
        sounds.allowAll()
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
     * Nova is about to have another app's music begin, by the user's word, and that takes the sound for good. Then a reply
     * which comes after it asks for the sound again, so that the music waits for that one as for any other.
     */
    fun startsMusic() {
        startsMusic = quieting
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
            "conversation" -> (fields.opt("on") as? Boolean)?.let { converse(it && !parting) }
            "play_sound" -> sounds.playSound(fields, inCall || refused, recordingTap())
            "play_stream" -> if (sounds.playStream(fields, inCall || refused, recordingTap())) thinking = false
            "stream_audio" -> sounds.streamAudio(fields, message.payload)
            "stream_end" -> sounds.streamEnd(fields)
            "set_playback" -> sounds.setPlayback(fields)
            "stop" -> sounds.stopSounds(fields)
            "silence" -> fields.text("kind")?.let { sounds.silence(it) }
            "allow" -> fields.text("kind")?.let { allow(it) }
            "quiet" -> beQuiet(fields.opt("on") == true)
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

    private fun waitForBrain(wake: Wake? = null) {
        // The last tap's answer, that the brain can't be reached.
        sounds.stop { it.kind == "reply" }
        quietOthers()
        val wait = wake ?: Any()
        waiting = wait
        later(if (wake == null) LINK_WAIT else WAKE_WAIT) {
            if (waiting === wait) {
                waiting = null
                // Once is enough for whoever drives through a valley with no signal. A tap is always answered.
                if (wake == null || !saidAway) sayCantReach()
                settle()
            }
        }
    }

    /** A tap's recording, or the [wake]'s. */
    private fun begin(wake: Wake? = null) {
        val talkedOver = sounds.replying()
        sounds.stop { it.kind == "reply" }
        // Before the other apps are quietened, which lets out whatever waits here for the map.
        sounds.silence("announcement")
        quietOthers()
        turn = true
        val id = "wake-${++taps}"
        val told = if (wake == null || wake.pressed) {
            tell("wake", "talked_over" to talkedOver, "pre_roll" to 0, "recording" to id, "pressed" to true)
        } else {
            // In samples, and sent as the recording's first piece.
            tell("wake", "talked_over" to talkedOver, "pre_roll" to wake.preRoll.size / 2, "recording" to id) &&
                send("audio", emptyMap(), if (wake.overMap) ByteArray(wake.preRoll.size) else wake.preRoll)
        }
        if (!told) {
            linked(false)
            return
        }
        // Before the sound, which is to be heard where that is, and not before it is there.
        ear.fetch()
        // The brain has one played after a wake, which comes too late over a phone's link, and is refused as a reply.
        playTapped()
        record(Recording(id, tapped = true, open = false), wake)
    }

    /** A tap over a reply in a conversation: the recording goes on, as what the user says next is already in it. */
    private fun cutIn(current: Recording) {
        sounds.stop { it.kind == "reply" }
        quietOthers()
        // A press on the headphones has let go of them.
        ear.fetch()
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
        if (inCall || parting) return
        turn = true
        record(Recording(id, tapped = false, open = open))
    }

    /** The one place which opens the microphone. A [wake]'s has all since that, unless the map is in it. */
    private fun record(new: Recording, wake: Wake? = null) {
        recording = new
        val onPiece: (ByteArray) -> Unit = { piece -> later(0) { heard(new, piece) } }
        val opened = if (wake != null && !wake.overMap && !wake.pressed) ear.openWoken(onPiece) else ear.open(onPiece)
        if (!opened && wake != null) {
            // It has stopped listening since, as the drive goes on to something else, and there is nothing wrong with it.
            endRecording("cancelled", answered = false)
            return
        }
        // The brain's own listen is given the usual time to hear nothing in, as a conversation would
        // otherwise ask again and again without a pause.
        if (opened || !new.tapped) expectMore(new) else giveUp(new)
    }

    /** The one place which closes the microphone, before anything else which could go wrong. */
    private fun endRecording(reason: String?, answered: Boolean) {
        if (recording == null) return
        recording = null
        val waits = direction != null || turning
        ear.close()
        // Still waiting for the map or the headphones, it would say that Nova listens once nothing does.
        if (waits) mouth.stop(answer)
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
        // The map's words are never taken for the user's, and the brain still hears that the recording goes on.
        if (!send("audio", emptyMap(), if (direction != null) ByteArray(piece.size) else piece)) {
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

    /** The sound which answers a tap. It is over in a moment, so nothing keeps account of it but for the map's sake. */
    private fun playTapped() {
        answer = "own-${++ownSounds}"
        mouth.sound(answer, "listening.wav", rings = false, general, 0.0, null)
    }

    private fun sayCantReach() {
        if (inCall) return
        val id = "own-${++ownSounds}"
        val words = phrase
        if (words != null) {
            mouth.stream(id, rings = false, words.first, 1, general, paused = false)
            mouth.add(id, words.second)
            mouth.end(id)
        } else if (!mouth.sound(id, "cant_reach_server.wav", rings = false, general, 0.0, null)) {
            return
        }
        sounds.keep(Sounds.Playing(id, "reply", spoken = true, brains = false, paused = false))
        saidAway = true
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
        (fields.opt("muted") as? Boolean)?.let { muted = it }
    }

    /** The brain has Nova speak on another satellite, whose words the wake word may be. A tap is meant all the same. */
    private fun beQuiet(on: Boolean) {
        if (!on && quieted == null) return
        val quiet = Any()
        quieted = quiet
        later(if (on) QUIET_MOST else QUIET_AFTER) { if (quieted === quiet) quieted = null }
    }

    /** Ends all the brain was doing here, as nothing will now come to end it, and says so if the user was waiting for it. */
    private fun forgetBrain() {
        val waitedFor = turn || conversing
        // Nobody would say when that is over.
        quieted = null
        endRecording(null, answered = false)
        thinking = false
        turn = false
        conversing = false
        sounds.forgetBrain()
        if (waitedFor) sayCantReach()
    }

    private fun roomChanged() {
        lookForCall()
        lookAtMap()
        tellOfHeadphones()
        settle()
    }

    private fun lookForCall() {
        val before = inCall
        inCall = room.inCall
        if (inCall && !before) endAll()
    }

    /**
     * On a drive the map comes first. While it speaks, all which plays here waits, and what is heard is kept from the
     * brain. Off one it is left to what other apps ask for the sound with, as it always was.
     */
    private fun lookAtMap() {
        val now = driving && room.mapSpeaking
        if (now == mapSpeaks) return
        mapSpeaks = now
        // One which seemed never to end is waited for no longer, whenever it does.
        if (!now && direction == null) return
        val current = Any()
        direction = current
        holdMouth()
        if (now) (waiting as? Wake)?.overMap = true
        later(if (now) MAP_MOST else MAP_AFTER) {
            if (direction === current) {
                direction = null
                holdMouth()
            }
        }
    }

    /** All which plays here waits for the map, and while the headphones change over, which would swallow the start of it. */
    private fun holdMouth() = mouth.hold(direction != null || turning)

    /** Another app, such as the map, has taken the sound for a moment, or given it back. */
    private fun interrupted(on: Boolean) {
        sounds.interrupt(on)
        borrowed = on
        tellOfOthers()
        val current = Any()
        interruption = current
        // On a drive nobody looks why Nova has gone quiet, so that isn't waited for without an end either.
        if (on && driving) later(MAP_MOST) { if (interruption === current && sounds.interrupted) sounds.interrupt(false) }
    }

    /**
     * Ends whatever is recorded here, and with [hush] whatever is played. The brain is told last, as on a bad
     * signal a send can wait a long time, and Nova would talk on over a call meanwhile.
     */
    private fun endAll(hush: Boolean = true) {
        val recorded = recording != null
        waiting = null
        endRecording(null, answered = false)
        if (hush) sounds.stop { true }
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
     * Tells the brain as another app begins or ends to play music or speech, on a drive and in a conversation, as the
     * user may have turned from Nova to that. One which has the sound only for a moment isn't meant, such as a map
     * which gives its directions as if they were music.
     */
    private fun tellOfOthers() {
        val watches = driving || conversing
        if (watches != watchesOthers) {
            watchesOthers = watches
            room.watchOthers(watches)
        }
        val play = watches && room.othersPlaying && !borrowed
        if (up == true && play != othersTold && tell("playing", "on" to play)) othersTold = play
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
            borrowed = false
            room.letOthersPlay()
        }
        quieting = true
        musicTook = false
        room.quietOthers()
    }

    /** Another app has the sound for good: a video the user started, say. */
    private fun soundTaken() {
        musicTook = startsMusic
        startsMusic = false
        sounds.stop { it.kind == "reply" }
        sounds.interrupt(false)
        borrowed = false
        settle()
    }

    /** Brings the other apps, the app's own keeping alive and the screen into line with all the above. */
    private fun settle() {
        // Between his words of a conversation the ear is still there, or he would wait a second for it each time.
        ear.keep(conversing && !inCall)
        // On a drive or a walk all Nova says has the volume of his music, or comes with it by the same headphones, so
        // that waits for what she says by herself too, as for the phone's own rings, to the last word of a drive which is
        // over. And music which came back as the headphones change over could come from the phone's own speaker.
        val quiet = !inCall && (inTurn || (turning && quieting) ||
            sounds.any { it.kind == "reply" || ((driving || parting) && it.kind == "announcement") })
        if (quiet && (!quieting || (musicTook && sounds.any { it.kind == "reply" && !it.stopped }))) quietOthers()
        if (!quiet && quieting) {
            quieting = false
            startsMusic = false
            musicTook = false
            // Nobody says when the map has finished once the sound isn't asked for.
            sounds.interrupt(false)
            borrowed = false
            room.letOthersPlay()
        }
        tellOfOthers()
        val busyNow = inTurn || sounds.any { true }
        if (busyNow != busy) {
            busy = busyNow
            onBusy(busyNow)
        }
        val faceNow = when {
            inCall && callShown != null -> Face.IN_CALL
            recording != null && !turning -> Face.LISTENING
            recording != null || waiting != null -> Face.THINKING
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
