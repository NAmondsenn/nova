package nova.phone

import nova.phone.alarms.Alarm
import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.RingState
import nova.phone.alarms.Ringer
import nova.phone.drive.Drive
import nova.phone.drive.Parting
import nova.phone.drive.Phase
import nova.phone.drive.limitsIn
import nova.phone.drive.readLimits
import nova.phone.drive.writeLimits
import nova.phone.link.Line
import nova.phone.link.LinkState
import nova.phone.link.Message
import nova.phone.music.GIVE_UP
import nova.phone.talk.Ear
import nova.phone.talk.Ears
import nova.phone.talk.Face
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import nova.phone.talk.Talk
import nova.phone.talk.number
import nova.phone.talk.text
import nova.phone.wake.Listener
import nova.phone.wake.USUAL_BAR
import nova.phone.wake.WakeFiles
import nova.phone.wake.WakeWord
import nova.phone.wake.Woken
import nova.phone.walk.Headset
import nova.phone.walk.HeadsetEar
import org.json.JSONObject
import java.io.File
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** How long the link outlasts the app being in front, and it and the service a talk, in milliseconds. */
private const val LINGER = 30_000L

/** What is waited beyond that before looking, as Android's two clocks can round a millisecond apart. */
private const val MARGIN = 100L

/** How long a playlist which begins keeps the link at most, as its answer should have come by then, in milliseconds. */
private const val BEGINS = GIVE_UP + 3000

/** How long nothing is heard on a drive before that is said, as a microphone and the models take a moment to begin. */
private const val DEAF = 3000L

/**
 * For how long after Nova's last word a tap on the orb over another app doesn't open her screen, in milliseconds. Whoever
 * taps then most likely meant to stop her and was a moment late, and while he drives her screen would cover his map.
 */
private const val JUST_SPOKE = 1000L

/** How sure the wake word may have to be, as satellite.py has it: near 0 any noise wakes it, and at 1 nothing does. */
private val BARS = 0.05..0.99

/**
 * Joins the link with the brain to [Talk], the [Ringer], [Whereabouts] and the [Drive], which know nothing of each
 * other. It decides when there is a link, passes what that says to them and what they send to it, in
 * the order each of them needs, and works out what a tap does and what the screen shows.
 *
 * There is a link while any of the app is in front and for 30 seconds after, while Talk is busy and for
 * 30 seconds after, while the Ringer is, and while a playlist begins which the brain asked for. With the app closed and
 * none of that, nothing runs.
 *
 * On a drive there is one for all of it, but for a stop, in which it is as with none. What the phone is to the
 * brain is settled as a link is made, so each phase of a drive which is another satellite has another link. The
 * last one's has first to say what Drive has it say, and nothing of a talk goes on from one to the next.
 *
 * **Which thread runs what**
 * - *The switchboard's own*, by [later]: all which decides whether there is a link, and the Drive. It alone
 *   makes, hurries and stops one.
 * - *The link's*, another for each: [stateIs] and [heard], in the order the brain said things.
 * - *Talk's*, by [talkLater]: everything of Talk's, taps, wake words, what listens for those, the service's
 *   start and end, and the look.
 * - *The sender's*, by [sender]: writes to the link and does nothing else, as a write can be stuck for
 *   15 seconds on a signal which has died. The microphone closes and a ring is silenced meanwhile.
 * - *The Ringer's own, the listening's, Android's main one and those of its callbacks* only hand things over here.
 *
 * **Which locks may be held when calling what**
 * Stopping a link waits for the callback it is in. That takes the Ringer's lock, then Whereabouts', and
 * [sending], one after another. So whoever stops a link holds none of the three, and whoever holds one
 * of them never waits for a link to stop, nor for a thread which may be stopping one:
 * - The Ringer and Whereabouts are locked through most of what they call here. That, and all else others
 *   call here, reads a volatile or hands something over, and returns.
 * - The sender has [sending] through a write. Whoever else takes it has first had the socket closed,
 *   which ends the write, and the sender takes no lock but the link's own.
 * - Talk has no lock. It may wait for the Ringer's, which is only ever held for as long as it takes to
 *   save a small file or start a sound.
 *
 * [makeLine] makes a link which isn't started yet, from an account and what it is to call back. [app] is
 * the app's own number. [load]
 * reads the account, on the switchboard's own thread: null if there is none, and it throws if that can't
 * be told for now.
 * [running] is a clock which goes on while the phone sleeps, where [later] and [talkLater] may not.
 * [mayListen] is whether the microphone is allowed, [startService] starts what lets the app be heard
 * and hear once it is no longer in front, or says false if Android won't have it, and [stopService]
 * ends that. All three are called on Talk's thread.
 */
class Switchboard(
    private val makeLine: (Account, (Message) -> Unit, (LinkState) -> Unit) -> Line,
    private val app: Int,
    private val load: () -> Account?,
    private val running: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val talkLater: (Long, () -> Unit) -> Unit,
    private val sender: (() -> Unit) -> Unit,
    private val mayListen: () -> Boolean,
    private val startService: () -> Boolean,
    private val stopService: () -> Unit,
) {
    /** One connection, from CONNECTED until it is lost. A [line] makes one after another, all of them [driving] or not. */
    private class Connection(val line: Line, val driving: Boolean)

    /** A playlist which is beginning, which keeps the link [until] then at most. */
    private class Beginning(val until: Long)

    /** The [network] the phone uses, or null for none, and what carries it. */
    private class Way(val network: Any?, val carriers: Set<Int>)

    // Made by join, before anything else here is called.
    lateinit var ringer: Ringer
        private set
    lateinit var whereabouts: Whereabouts
        private set
    lateinit var drive: Drive
        private set
    private lateinit var talk: Talk
    private lateinit var room: Room
    private lateinit var ears: Ears
    private var headsetEar: HeadsetEar? = null
    private var wakeFiles: WakeFiles? = null

    // The connection there is. Set on the link's thread, and once that link is stopped by whoever stopped it.
    @Volatile private var up: Connection? = null

    // What the link last said, or null while there is none.
    @Volatile private var state: LinkState? = null

    // The account in use. Only set on the switchboard's own thread.
    @Volatile private var account: Account? = null

    // Where a newer app is fetched from, as the brain last said, or null for none. It outlasts the link, as
    // it is as true without one.
    @Volatile private var newer: String? = null

    // Held by the sender from its look at whether the connection is still there until it has written to it.
    private val sending = ReentrantLock()

    // From here to the next blank line, for the switchboard's own thread alone.
    private var line: Line? = null
    private var way: Way? = null
    private var front = false
    private var talking = false
    private var rings = false
    private var until = 0L

    // The playlist which is just beginning, or null, from the brain's asking until its answer has gone out.
    private var beginning: Beginning? = null

    // The connection the Drive has been told of, which is the only one it can send on.
    private var drivesOn: Connection? = null

    // What a link now is to tell the brain of a drive, and whether the one there is, and Talk, are still the last phase's.
    private var how: String? = null
    private var parting = false

    // From here on, for Talk's thread alone. The connection Talk has been told of, which is the only one
    // it can send on: what it still has to do as another comes was meant for the last.
    private var talksOn: Connection? = null

    // Whether Talk has quit and the link it had is still to be dropped, so that it hears no more of that.
    private var quitting = false

    // Whether Talk is only there for what Nova says of a drive which is over.
    private var lastWords = false

    // What the listening there is now is known by, or null for none.
    @Volatile private var listensAs: Any? = null
    private var busy = false
    private var ending: Any? = null
    private var face = Face.IDLE
    private var refused = false

    // Since when nothing is heard on a drive in the car, or null, and whether there was a connection as the screen
    // was last looked at.
    private var deafFrom: Long? = null
    private var shownLinked = false

    // What the glow over other apps was last to show, or null, and Nova's face then.
    private var glow: Face? = null
    private var glowsFace = Face.IDLE

    // Whether Nova spoke as that was last looked at, and when she was last heard to end, or null if she hasn't been.
    private var spoke = false
    private var spokeUntil: Long? = null

    /** Whether the phone has been added to Nova, from any thread. As it turns out not to have been, [look] changes too. */
    @Volatile var added = Added.UNREAD
        private set

    /** The brain's full name, and the one this phone was added by, from any thread, or null while there is no account. */
    val address get() = account?.address
    val name get() = account?.name

    /**
     * Whether the brain refused this phone the last time it answered, by its name or its password, from any
     * thread. It is not so before the brain has answered at all, nor of an account which was only just added.
     */
    @Volatile var stranger = false
        private set

    /** Whether the service is to run, which it looks at as it starts. Only changed on Talk's thread. */
    @Volatile var serving = false
        private set

    /** What the screen is to show, from any thread. */
    @Volatile var look = Look(Face.IDLE, "Tap to talk")
        private set

    /**
     * Whether nothing goes on which the user could be here for, from any thread: no talk nor the thirty seconds
     * after one, no word from Nova, nothing which rings or is about to, and no drive.
     */
    val quiet get() = !serving && !holding && look.face in setOf(Face.IDLE, Face.NO_LINK) && ringer.state < RingState.WAITING

    /** What the phone waits for on a drive, from any thread, or null for nothing but a tap. */
    @Volatile var waiting: Waiting? = null
        private set

    /** Whether what listens for the wake word hears anything, from any thread. */
    @Volatile var hearing = false
        private set

    /** How sure the wake word has to be, from any thread. */
    @Volatile var bar = USUAL_BAR
        private set

    /** Whether there is a drive, or the brain is still told that it is over, for which the app has to go on running. */
    val holding get() = drive.on || drive.parting != Parting.NONE

    /**
     * Whether what rings is to come from the car alone, from any thread. It isn't once it has rung for a while with
     * nobody stopping it: the car may be on its radio, and then only the phone's own speaker is heard.
     */
    val ringsInCar get() = drive.phase == Phase.CAR && !ringer.unanswered

    /** Whether the microphone of the user's headphones is taken, and all which plays goes there as in a call, from any thread. */
    val onHeadset get() = headsetEar?.taken == true

    /** Whether it is that, or the headphones are still changing back. They may look as if they were gone meanwhile. */
    val headsetHeld get() = headsetEar?.holds == true

    /**
     * Called when [holding], [hearing], [waiting], [linked] or anything of the drive has changed, and once the headset is
     * no longer [headsetHeld]. It may come from any thread, and mustn't wait.
     */
    @Volatile var onDrive: () -> Unit = {}

    /** Called at each connection, on the link's thread, once something can be sent on it. It mustn't wait. */
    @Volatile var onConnected: () -> Unit = {}

    /** Told which of the paired devices the user has chosen as the car, by its id, or "" for none, on the link's thread. */
    @Volatile var onCar: (String) -> Unit = {}

    /**
     * Called with what the brain asks about where the phone is and a journey to open, on the link's thread, and with what
     * sends the answer. That goes on the same connection or, once it is gone, nowhere. It mustn't wait.
     */
    @Volatile var onJourney: (Message, (String, Map<String, Any?>) -> Unit) -> Unit = { _, _ -> }

    /** The same for a number to call. */
    @Volatile var onCall: (Message, (String, Map<String, Any?>) -> Unit) -> Unit = { _, _ -> }

    /** The same for what the brain asks and says of the music on the phone. */
    @Volatile var onPlayer: (Message, (String, Map<String, Any?>) -> Unit) -> Unit = { _, _ -> }

    /** Called as a connection is gone, from any thread, and maybe once more with none since. It mustn't wait. */
    @Volatile var onLost: () -> Unit = {}

    /**
     * Called as the user speaks to Nova, by a tap, a press or the wake word, on Talk's thread: with true as he begins to,
     * and with false as a tap or a press ends what he says. It mustn't wait.
     */
    @Volatile var onSpeaks: (Boolean) -> Unit = {}

    /**
     * Told what a glow over other apps is to show, on Talk's thread: that Nova listens, thinks or speaks here, or null. It
     * is told as that or her face changes, and when [askGlow] asks. It mustn't wait.
     */
    @Volatile var onGlow: (Face?) -> Unit = {}

    /** Called when [look] has changed, on Talk's thread. */
    @Volatile var onLook: () -> Unit = {}

    /**
     * Makes the three which this joins, each with what it needs of the others. It is called once, as the
     * app starts and before anything else here, by the app and by the tests alike, so that nothing can be
     * joined in the one and not in the other. The account is read first of all.
     *
     * [ear], [voice] and [room] are Talk's. [bell], [bellsRoom], [now], [ringerLater], [wakeAt] and
     * [onMissed] are the Ringer's, with [alarms], and [onRing] is called as its state changes, from any
     * thread. It mustn't wait for anything.
     *
     * [listener] hears the wake word in the car, and calls [woken] and [hears]. [files] is the folder in which what
     * it listens with and the brain's limits for a drive are kept. Without the two there are only a drive's links.
     * [headset] is the microphone of the user's headphones for a walk, and [headsetsEar] hears by it once it is there.
     */
    fun join(
        ear: Ear, voice: Mouth, room: Room, alarms: AlarmCopy, bell: Mouth, bellsRoom: Room, now: () -> Long,
        ringerLater: (Long, () -> Unit) -> Unit, wakeAt: (Long?) -> Unit, onMissed: (Alarm) -> Unit, onRing: () -> Unit,
        listener: Listener? = null, files: File? = null, headset: Headset? = null, headsetsEar: Ear? = null,
    ) {
        this.room = room
        // Before the others, as whatever runs on Talk's thread looks at it, which may be as soon as there is a Talk.
        val limits = files?.let { File(it, "drive.json") }
        drive = Drive(running, later, { type, fields -> send(drivesOn, type, fields) }, ::phaseIs, ::letGo,
            load = { limits?.let(::readLimits) }, keep = { new -> limits?.let { writeLimits(it, new) } })
        drive.onChanged = {
            onDrive()
            // What the screen says on a walk goes by whether headphones are on.
            onTalk {}
        }
        ringer = Ringer(alarms, bell, bellsRoom, now, running, ringerLater, wakeAt, linked = { linked },
            tell = { report -> send(up, "away", report.fields()) }, wantLink = ::wantLink,
            hushBrain = { onTalk { talk.stopRing() } }, onMissed = onMissed)
        ringer.onBusy = { on -> event { rings = on } }
        ringer.onChanged = {
            onRing()
            // With it, what a tap does may have changed.
            onTalk {}
        }
        whereabouts = Whereabouts { home -> send(up, "at_home", mapOf("home" to home)) }
        if (headset != null && headsetsEar != null) {
            headsetEar = HeadsetEar(headset, headsetsEar, instead = ear, ::onTalk).also { it.onOver = { onDrive() } }
        }
        ears = Ears(ear, listener, headsetEar)
        talk = Talk(::send, ears, voice, room, ::onTalk, onFace = { face = it }, onBusy = ::talkBusy)
        // In a conversation, for which any other tap is. What the brain rings then goes on.
        talk.pressStops = { ringer.ringing.also { if (it) ringer.dismiss() else speaks() } }
        wakeFiles = files?.let { WakeFiles(File(it, "wake")) { type, fields -> send(up, type, fields) } }
        event { read() }
    }

    /** What to listen for the wake word with, or null while there is nothing. It takes a moment. */
    fun wakeWord(): WakeWord? = wakeFiles?.load()

    /**
     * The wake word was heard. What rings is stopped by it as at a Pi: one the brain rings is quiet at once, and what
     * the user says of it is the brain's to act on, and one the phone rings by itself is over. So it is with the
     * ring's own screen up as well, as the user can't touch the Stop there while he drives.
     */
    fun woken(wake: Woken) {
        val heardBy = listensAs
        // The drive has gone on to something else since. The microphone may have been closed and opened again.
        onTalk { if (heardBy != null && heardBy === listensAs) wakenBy { talk.woken(wake.preRoll) } }
    }

    private fun wakenBy(wake: () -> Unit) {
        when {
            drive.phase != Phase.CAR -> {}
            // A conversation has all he says already, and yet a map which is about to open isn't what he wants now.
            !talk.hearsWake() -> if (talk.heardAlready()) onSpeaks(true)
            ringer.ringing -> ringer.dismiss()
            else -> {
                speaks()
                wake()
                if (!linked) event { hurry() }
            }
        }
    }

    /**
     * The user pressed his headphones, or the car's own button for talking. On a walk it is a tap, and in the car it is
     * as "Hey Nova". At any other time it is nothing here, as he isn't to be heard then.
     */
    fun pressed() = onTalk {
        when (drive.phase) {
            // He was asked for the microphone before the walk could begin.
            Phase.WALK -> tapped {}
            Phase.CAR -> wakenBy { talk.woken(ByteArray(0), pressed = true) }
            Phase.OFF, Phase.STOPPED -> {}
        }
    }

    /** Whether the wake word is listened for with something to hear. */
    fun hears(yes: Boolean) {
        if (yes == hearing) return
        hearing = yes
        onDrive()
        onTalk { hearsNow(yes) }
    }

    /** What the screen says of that, on Talk's thread. */
    private fun hearsNow(yes: Boolean) {
        if (yes) {
            deafFrom = null
        } else if (deafFrom == null) {
            deafFrom = running()
            onTalk(DEAF + MARGIN) {}
        }
    }

    /** Gives the brain the devices the phone is paired with, as Cars has them. False if there is no connection. */
    fun tellPaired(list: ByteArray): Boolean = send(up, "bluetooth", emptyMap(), list)

    /** Nova is about to have another app's music begin, which takes the sound from her. */
    fun startsMusic() = onTalk { talk.startsMusic() }

    // From the app and its screen

    /** The account to use from now on, which has been saved. A link is made afresh with it. */
    fun use(new: Account) = event {
        // In this order: the link may still say, until it has been stopped, that the brain refuses the account
        // before, and nobody is to be told that of the new one.
        drop()
        stranger = false
        have(new)
    }

    /** The phone has been unlocked for the first time since it was turned on, from when the account can be read. */
    fun unlocked() = event { if (added == Added.UNREADABLE) read() }

    /** Whether any of the app is in front, each time that changes. */
    fun front(yes: Boolean) = event {
        front = yes
        if (yes) hurry() else linger()
    }

    /**
     * Which network the phone uses, or null for none, and what carries it, such as WiFi, each time Android
     * says. It says so once as the app starts, too.
     *
     * A connection over a network which is no longer used can look alive for 15 seconds after it has died,
     * so another is made. With Tailscale on, though, the network is Tailscale's, which stays the same from
     * WiFi to mobile, and by its own account carries the connections over it along. So then a talk is
     * left to go on, and another connection is only made when there is none to cut off, as while a tap
     * still waits for one.
     */
    fun network(now: Any?, carriers: Set<Int>) = event {
        val before = way
        way = Way(now, carriers)
        when {
            before == null -> hurry()
            before.network != now -> drop()
            before.carriers != carriers && !(talking && linked) -> drop()
        }
    }

    /**
     * The user tapped. [ask] is called on Talk's thread if the microphone isn't allowed, with whether
     * the user has said no since the app started.
     */
    fun tap(ask: (Boolean) -> Unit) = onTalk { tapped(ask) }

    /** He taps, presses or says the wake word, for Nova and not for something which rings. */
    private fun speaks() = onSpeaks(!talk.beingHeard)

    private fun tapped(ask: (Boolean) -> Unit) {
        // What he says now is for the next link, which needn't wait for the last words on this one.
        if (lastWords) quitTalk()
        if (drive.parting != Parting.NONE) event { drive.leave() }
        val stops = tapStops()
        if (!stops) speaks()
        when {
            stops -> ringer.dismiss()
            added == Added.NO -> {}
            !mayListen() -> ask(refused)
            // Talk only says so. Nothing is recorded, so no notification is to say that the user is talking.
            room.inCall -> talk.tap()
            // Before the microphone is opened, as Android closes it to an app which is no longer in front
            // and has no such service. One which can't be started has the user gone already. A drive has its own.
            serving || drive.phase.how != null || serve() -> {
                talk.tap()
                endLater()
                val on = busy
                event {
                    // Straight after a Stop, Talk was busy all along and doesn't say it again.
                    if (on) talking = true
                    hurry()
                }
            }
        }
    }

    /**
     * A tap on the orb over another app: as on Nova's own screen it stops her while she speaks, and she listens. While she
     * listens or thinks it is to [open] that screen, on Talk's thread.
     *
     * It goes by what the glow shows, as he does. She may just have finished, and her screen over the map is the last
     * thing he meant then: so for [JUST_SPOKE] a tap does nothing where it would open that. With no glow any more the tap
     * was on its way as that ended, and is nothing either.
     */
    fun tapOver(open: () -> Unit) = onTalk {
        val late = spokeUntil.let { it != null && running() - it < JUST_SPOKE }
        if (glow == Face.SPEAKING || talk.speaks) tapped { open() } else if (glow != null && !late) open()
    }

    /** Has [onGlow] told once more, if Nova still hears or speaks. What she thinks about for long may never come. */
    fun askGlow() = onTalk { if (face == Face.LISTENING || talk.speaks) glow?.let(onGlow) }

    /** The user was asked for the microphone and said no. */
    fun refused() = onTalk { refused = true }

    /** The user said stop on the talk's notification: all of it ends, here and at the brain. */
    fun quit() = onTalk {
        quitTalk()
        later(0) { dropTalk() }
    }

    private fun quitTalk() {
        lastWords = false
        talk.quit()
        quitting = true
        end()
    }

    /** Drops the link of a talk which has quit, and makes another if there is still to be one. */
    private fun dropTalk() {
        drop()
        // Not even for 30 seconds more, unless the app is in front or something rings. What Talk has
        // stopped takes a moment to be over, until when it goes on calling itself busy.
        talking = false
        until = 0
        // Before anything of the next link's.
        onTalk { quitting = false }
        follow()
    }

    // A drive's phases, on the switchboard's own thread

    /** The drive is in another phase, and what the brain is to hear of it first is with the sender already. */
    private fun phaseIs(now: Phase) {
        // In a stop and with no drive the phone is the same satellite, so a talk goes on.
        if (now.how != how) {
            how = now.how
            parting = true
            val words = drive.parting
            onTalk { turnTo(now, words) }
            if (words == Parting.NONE) letGo()
        }
        follow()
    }

    /** Has Talk and the microphone follow the phase, on Talk's thread. */
    private fun turnTo(now: Phase, words: Parting) {
        if (words == Parting.TO_SAY || words == Parting.SAID) {
            lastWords = true
            talk.lastWords(hush = words == Parting.TO_SAY)
            end()
        } else {
            quitTalk()
        }
        // Before the microphone is closed or opened, as what was heard until then is for what is over.
        listensAs = if (now == Phase.CAR) Any() else null
        // After all of the above, as both wait for the microphone. In this order, so that the headset is let go of first.
        ears.walk(now == Phase.WALK)
        ears.listen(now == Phase.CAR)
        // Whatever was heard, or wasn't, before this.
        deafFrom = null
        if (now == Phase.CAR) hearsNow(hearing)
        room.watchMap(now.how != null)
        talk.driving(now.how != null)
    }

    /** Nothing is left to be said on the last phase's link. */
    private fun letGo() {
        if (parting) {
            parting = false
            onTalk { if (lastWords) quitTalk() }
            dropTalk()
        }
        follow()
    }

    // What the Ringer and Talk are made with

    /** Whether there is a connection. */
    val linked get() = up != null

    /** Has a connection made afresh, for the Ringer. */
    internal fun wantLink() {
        val stale = up
        event {
            // One which has come up by now will do, and so will one which is still being made.
            if (stale != null && up === stale) drop() else hurry()
        }
    }

    /** Sends what Talk says, on the connection it has been told of. False if that is no longer there. */
    internal fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean =
        send(talksOn, type, fields, payload)

    /** Whether Talk is busy, each time that changes. On its thread. */
    private fun talkBusy(on: Boolean) {
        busy = on
        event {
            if (talking && !on) linger()
            talking = on
            drive.talking(on)
        }
        if (!on) endLater()
    }

    /** Runs something on Talk's thread, after so many milliseconds. Talk's own waits come this way too. */
    internal fun onTalk(wait: Long = 0, what: () -> Unit) = talkLater(wait) {
        what()
        // After all which runs there, as what a tap does can change with no change of face.
        show()
    }

    // Whether there is a link, on the switchboard's own thread

    private fun read() {
        try {
            have(load())
        } catch (e: Exception) {
            // Whatever it is mustn't end the app, which has alarms to ring.
            added = Added.UNREADABLE
        }
    }

    private fun have(new: Account?) {
        account = new
        added = if (new == null) Added.NO else Added.YES
    }

    /** Something has changed which may bear on whether there is to be a link. */
    private fun event(what: () -> Unit) = later(0) {
        // As things were, first: a phone which slept through the end of a link's time still has it, long dead.
        follow()
        what()
        follow()
        // The screen, too.
        onTalk {}
    }

    /** Brings the link into line with all the above. */
    private fun follow() {
        val wanted = front || talking || rings || running() < until || running() < (beginning?.until ?: 0L) || how != null ||
            drive.parting != Parting.NONE
        val use = account
        if (use == null || !wanted) drop() else if (line == null) connect(use)
    }

    /** The brain is wanted now. */
    private fun hurry() {
        if (added == Added.UNREADABLE) read()
        line?.hurry()
    }

    private fun linger() {
        until = running() + LINGER
        later(LINGER + MARGIN) { follow() }
    }

    private fun connect(account: Account) {
        lateinit var new: Line
        val driving = how != null
        new = makeLine(account, ::heard) { stateIs(new, driving, it) }
        line = new
        new.start()
    }

    /** Ends the link, and tells everyone, as it doesn't say so itself. */
    private fun drop() {
        val old = line ?: return
        line = null
        // Nothing is called back once this has returned, so all below comes before anything of the next one's.
        old.stop()
        state = null
        lost()
        onTalk { talkLost() }
    }

    // What the link says, on its own thread

    private fun stateIs(from: Line, driving: Boolean, now: LinkState) {
        state = now
        if (now == LinkState.UNKNOWN_NAME || now == LinkState.WRONG_PASSWORD) stranger = true
        if (now == LinkState.CONNECTED) {
            stranger = false
            val new = Connection(from, driving)
            up = new
            // The first thing on each connection, as the brain waits two seconds for it.
            send(new, "away", ringer.connected().fields())
            whereabouts.connected()
            wakeFiles?.connected()
            onConnected()
            later(0) {
                if (new === up) {
                    drivesOn = new
                    drive.connected(driving)
                }
            }
            onTalk {
                // Gone already, it would have a tap which waits for the brain think that it can't be reached.
                if (quitting || new !== up) return@onTalk
                talksOn = new
                talk.linked(true)
            }
        } else {
            lost()
            onTalk { if (now != LinkState.CONNECTING) talkLost() }
        }
        // The look at the end of its time waits while the phone sleeps, and it may be word of this which has
        // woken it. A link whose time is over would connect again and again otherwise, with the app closed.
        later(0) { follow() }
    }

    private fun heard(message: Message) {
        val on = up
        val refused = ringer.take(message)
        whereabouts.take(message)
        // Shown by what is handed to Talk's thread below.
        if (message.type == "state") {
            newer = newerApp(message.fields, app)
            takeDrives(message.fields, on)
        }
        wakeFiles?.take(message)
        if (message.type == "where" || message.type == "open_journey") onJourney(message) { type, fields -> send(on, type, fields) }
        if (message.type == "call") onCall(message) { type, fields -> send(on, type, fields) }
        if (message.type.startsWith("player")) takePlayer(message, on)
        if (message.type.startsWith("drive")) later(0) { if (on != null && on === up && on === drivesOn) drive.take(message) }
        // Nothing starts for a connection which is gone already, only to end again at once.
        onTalk { if (on === up) talk.take(message, refused) }
    }

    /**
     * What the brain asks or says of the music. A playlist takes some seconds to begin, and the link stays meanwhile whatever
     * else is over: without it the player is stopped again, as the music may go on elsewhere. With the link lost it is tried
     * for again meanwhile, as the brain has the music go on once it is back.
     */
    private fun takePlayer(message: Message, on: Connection?) {
        val mine = if (message.type == "player_play") Beginning(running() + BEGINS) else null
        if (mine != null) {
            later(0) { beginning = mine }
            later(BEGINS + MARGIN) { follow() }
        }
        onPlayer(message) { type, fields ->
            val sent = send(on, type, fields)
            // By way of the sender, so that the answer has gone out before the link may go.
            if (sent && mine != null && type == "player_done") sender { later(0) { over(mine) } }
        }
    }

    /** The answer about a playlist has gone out. Another may be beginning by now. */
    private fun over(playlist: Beginning) {
        if (beginning === playlist) beginning = null
        follow()
    }

    /** What a [state] of the brain's says that a drive needs, which it says with no drive too. */
    private fun takeDrives(state: JSONObject, on: Connection?) {
        // Off a drive that is a satellite's in a room, where a film may be playing.
        val confidence = state.number("wake_confidence")
        if (on?.driving == true && confidence != null && confidence in BARS) bar = confidence.toFloat()
        val needs = state.optJSONObject("app")?.optJSONObject("drive") ?: return
        wakeFiles?.wanted(needs.optJSONObject("wake"))
        needs.text("car")?.let { onCar(it) }
        limitsIn(needs)?.let { later(0) { drive.limits(it.stopMinutes, it.walkMinutes) } }
    }

    /**
     * The connection is gone, if there was one, and its socket is closed. This is on the switchboard's own
     * thread as well, once the link is stopped.
     */
    private fun lost() {
        up = null
        // Nothing which was queued for it goes out from here on, not even what the sender is in the middle of.
        sending.withLock {}
        ringer.lost()
        whereabouts.lost()
        onLost()
        later(0) {
            if (drivesOn != null && drivesOn !== up) {
                drivesOn = null
                drive.lost()
            }
        }
    }

    // What is sent

    private fun send(on: Connection?, type: String, fields: Map<String, Any?>, payload: ByteArray = ByteArray(0)): Boolean {
        if (on == null || on !== up) return false
        sender { sending.withLock { if (on === up) on.line.send(type, fields, payload) } }
        return true
    }

    // The service, the tap and the screen, on Talk's thread

    private fun talkLost() {
        talksOn = null
        // It has closed everything already, and would show the loss as a fault.
        if (!quitting) talk.linked(false)
    }

    private fun serve(): Boolean {
        serving = true
        if (!startService()) serving = false
        return serving
    }

    /**
     * Ends the service in 30 seconds, unless Talk is busy then or there has been another tap. The link's own
     * time is looked at first if both began with the end of the talk, as the phone may go to sleep as soon as
     * the service is gone. An app closed only after that keeps the link for longer, so then the service goes
     * first, and the phone may sleep with the link up. The look at each change of the link's state puts that right.
     */
    private fun endLater() {
        val wait = Any()
        ending = wait
        // From the same thread as that, and after it has begun to wait.
        later(0) { later(LINGER + MARGIN) { onTalk { if (ending === wait && !busy) end() } } }
    }

    private fun end() {
        if (!serving) return
        serving = false
        stopService()
    }

    /** Whether a tap stops a ring. The Ringer has the rest done, and no recording is started. */
    private fun tapStops() = ringer.ringing || (ringer.ringsHere && !talk.inTurn)

    /** What the glow over other apps is to show in a [phase]. It is for a talk alone: a stop, a call and no link have none. */
    private fun glowFor(phase: Phase): Face? {
        val shows = when {
            // Without a link there may not even be a Talk yet.
            !linked || phase == Phase.STOPPED -> null
            talk.speaks -> Face.SPEAKING
            face == Face.LISTENING || face == Face.THINKING -> face
            // Between two turns, in which she is about to listen again.
            talk.conversing -> Face.LISTENING
            // Between two things she says, and from the last until the brain ends the turn.
            talk.inTurn -> glow
            else -> null
        }
        // Only then, as it asks Android.
        return shows?.takeUnless { room.inCall }
    }

    private fun show() {
        val phase = drive.phase
        // The rest is looked at in the car alone, by when there is a Talk.
        val inCar = phase == Phase.CAR
        val waits = waitingFor(phase, ready = !inCar || wakeFiles?.ready != false,
            deaf = deafFrom.let { it != null && running() - it >= DEAF }, muted = inCar && talk.muted, inCall = inCar && room.inCall)
        val on = linked
        if (waits != waiting || on != shownLinked) {
            waiting = waits
            shownLinked = on
            onDrive()
        }
        val speaks = on && talk.speaks
        if (spoke && !speaks) spokeUntil = running()
        spoke = speaks
        val glows = glowFor(phase)
        if (glows != glow || face != glowsFace) {
            glow = glows
            glowsFace = face
            onGlow(glows)
        }
        // A tap would say so. In the car nobody taps, and that nothing is heard then is as it should be.
        val now = if (waits == Waiting.IN_CALL && (face == Face.IDLE || face == Face.NO_LINK)) Face.IN_CALL else face
        val new = lookFor(now, state, added, stops = tapStops(), refused = refused && !mayListen(), newer = newer, waiting = waits,
            press = phase == Phase.WALK && drive.headset)
        if (new == look) return
        look = new
        onLook()
    }
}
