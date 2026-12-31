package nova.phone

import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.RingState
import nova.phone.drive.Parting
import nova.phone.drive.Phase
import nova.phone.link.Line
import nova.phone.link.LinkState
import nova.phone.link.Message
import nova.phone.talk.Ear
import nova.phone.talk.Face
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import nova.phone.wake.Listener
import nova.phone.wake.USUAL_BAR
import nova.phone.wake.Woken
import nova.phone.walk.Headset
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.net.InetAddress
import java.security.KeyStoreException
import java.util.concurrent.ConcurrentHashMap

/** The phone's own time as each test begins, in milliseconds. */
private const val NOW = 1_798_135_200_000L

private const val MINUTE = 60_000L

/** From when nothing goes on any more until the link has gone. */
private const val AFTER = 30_100L

private val ACCOUNT = Account("brain.example", "phone", "a password for the tests")

/** A loudspeaker which plays each sound until the test has it over. */
internal class PretendMouth : Mouth {
    // What is heard now, by its number.
    val heard = ConcurrentHashMap<String, String>()
    @Volatile override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

    override fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean {
        heard[id] = name
        return true
    }

    override fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean) {
        heard[id] = "Nova's voice"
    }

    override fun add(id: String, pcm: ByteArray) {}
    override fun end(id: String) {}
    override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) {}

    override fun stop(id: String) {
        heard -= id
        onEnded(id, true, 0)
    }

    /** Everything which is heard has been played to its end. */
    fun finish() {
        for (id in heard.keys) if (heard.remove(id) != null) onEnded(id, false, 48_000)
    }
}

/** A room with nobody else in it. */
internal class PretendRoom : Room {
    @Volatile override var inCall = false
    @Volatile override var mapSpeaking = false
    override val headphones = false
    override var onChanged: () -> Unit = {}
    override var onInterrupted: (Boolean) -> Unit = {}
    override var onTaken: () -> Unit = {}
    override fun quietOthers() {}
    override fun letOthersPlay() {}
    override fun buzz() = true
    override fun endBuzz() {}
}

/**
 * Each test plays the user, Android, the brain and the network, with the real Talk, Ringer and
 * Whereabouts, on pretend threads: whatever is handed to one runs when the test lets time pass, in the
 * order it was handed over. One which is held is in the middle of something long, and the rest go on.
 */
class SwitchboardTest {
    @get:Rule val folder = TemporaryFolder()

    private class Worker(private val name: String) {
        var held = false
        override fun toString() = name
    }

    private val own = Worker("the switchboard's thread")
    private val talks = Worker("Talk's thread")
    private val ringers = Worker("the Ringer's thread")
    private val sender = Worker("the sender's thread")
    private val workers = listOf(own, talks, ringers, sender)

    // The one which runs now, or null for a link's thread or Android's main one, which the test plays.
    private var on: Worker? = null

    private class Due(val at: Long, val worker: Worker, val what: () -> Unit)

    private val due = mutableListOf<Due>()

    // The clock threads wait by, which stands still while the phone sleeps, and how long it has slept.
    private var awake = 0L
    private var slept = 0L
    private val running get() = awake + slept
    private val now get() = NOW + running

    private fun by(worker: Worker): (Long, () -> Unit) -> Unit = { wait, what -> due += Due(awake + wait, worker, what) }

    private class Sent(val type: String, val fields: Map<String, Any?>)

    /** A link as [nova.phone.link.Link] promises to be, which says only what the test has it say. */
    private inner class PretendLine(
        val account: Account, private val onMessage: (Message) -> Unit, private val onState: (LinkState) -> Unit,
    ) : Line {
        // What it says of a drive, as NovaApp has it say.
        val how = switchboard.drive.phase.how
        var started = false
        var stopped = false
        var hurried = 0
        val sent = mutableListOf<Sent>()

        // The callback it is in the middle of as it is stopped, which that waits for.
        var lastWord: () -> Unit = {}
        private var connected = false
        private var fresh = false

        override fun start() {
            assertSame(own, on)
            started = true
        }

        override fun stop() {
            assertSame(own, on)
            log += "link stops"
            // A callback may be waiting for either.
            assertFalse(Thread.holdsLock(ringer))
            assertFalse(Thread.holdsLock(whereabouts))
            lastWord()
            stopped = true
        }

        override fun hurry() {
            assertSame(own, on)
            hurried++
        }

        override fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean {
            assertSame(sender, on)
            if (stopped || !connected) return false
            if (fresh) assertEquals("The brain hangs up without this first", "away", type)
            fresh = false
            sent += Sent(type, fields)
            return true
        }

        fun says(state: LinkState) {
            assertFalse(stopped)
            connected = state == LinkState.CONNECTED
            fresh = connected
            onState(state)
        }

        /** The brain says something on it. */
        fun say(type: String, vararg fields: Pair<String, Any?>) {
            assertFalse(stopped)
            val json = JSONObject()
            for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
            onMessage(Message(type, json))
        }

        fun types() = sent.map { it.type }
    }

    private val lines = mutableListOf<PretendLine>()
    private val line get() = lines.last()
    private val open get() = lines.filter { !it.stopped }

    // Run as each link is made.
    private var making: (PretendLine) -> Unit = {}

    // What happened to the microphone, the service and the link, in that order.
    private val log = mutableListOf<String>()

    /** The headphones, which Android brings as soon as it is asked, or once the test says so if [slow]. */
    private inner class PretendHeadset : Headset {
        override var there = false
        override var here = false
        override var back = true
        override var onChanged: () -> Unit = {}
        var taken = false
        var slow = false

        override fun take(): Boolean {
            assertSame(talks, on)
            log += "headset taken"
            taken = true
            here = !slow
            return true
        }

        override fun letGo() {
            assertSame(talks, on)
            log += "headset let go"
            taken = false
            here = false
        }
    }

    private inner class PretendEar : Ear {
        var opened = 0
        var open: ((ByteArray) -> Unit)? = null

        override fun open(onPiece: (ByteArray) -> Unit): Boolean {
            assertSame(talks, on)
            assertFalse("Two microphones at once", listener.running || ear.open != null || headsetsEar.open != null)
            log += "ear opens"
            opened++
            open = onPiece
            return true
        }

        override fun close() {
            assertSame(talks, on)
            open = null
        }
    }

    /** What listens for the wake word in the car, whose recording begins at the last one if [fromWake]. */
    private inner class PretendListener : Listener {
        var running = false
        var starts = 0
        var open: ((ByteArray) -> Unit)? = null
        var fromWake = false

        override fun start() {
            assertSame(talks, on)
            assertFalse("Started twice", running)
            assertNull("Two microphones at once", ear.open ?: headsetsEar.open)
            assertFalse("The headphones are still taken", headset.taken)
            log += "listening starts"
            running = true
            starts++
        }

        override fun stop() {
            assertSame(talks, on)
            log += "listening stops"
            running = false
            open = null
        }

        override fun open(onPiece: (ByteArray) -> Unit) = record(onPiece, wake = true)
        override fun openNow(onPiece: (ByteArray) -> Unit) = record(onPiece, wake = false)

        private fun record(onPiece: (ByteArray) -> Unit, wake: Boolean): Boolean {
            assertSame(talks, on)
            if (!running) return false
            open = onPiece
            fromWake = wake
            return true
        }

        override fun close() {
            assertSame(talks, on)
            open = null
        }
    }

    private val ear: PretendEar = PretendEar()
    private val headset = PretendHeadset()
    private val headsetsEar: PretendEar = PretendEar()
    private val listener: PretendListener = PretendListener()

    // How often the ring's own screen was told of a change, which closes once nothing rings.
    private var rang = 0
    private val voice = PretendMouth()
    private val bell = PretendMouth()
    private val room = PretendRoom()

    // Whether the microphone is allowed, and what the screen was told each time it was to ask for it.
    private var mayListen = true
    private val asked = mutableListOf<Boolean>()

    // Reads the account which was saved, if any was.
    private var load: () -> Account? = { null }

    // Whether TalkService runs, and whether Android would let it start.
    private var service = false
    private var serviceAllowed = true

    private lateinit var switchboard: Switchboard
    private val ringer get() = switchboard.ringer
    private val whereabouts get() = switchboard.whereabouts

    /** What NovaApp does as the app starts. */
    @Before fun make() {
        switchboard = Switchboard(
            makeLine = { account, onMessage, onState ->
                assertSame(own, on)
                assertEquals("Two links at once", 0, open.size)
                PretendLine(account, onMessage, onState).also {
                    making(it)
                    lines += it
                }
            },
            app = 1,
            load = {
                assertSame(own, on)
                load()
            },
            running = { running }, later = by(own), talkLater = by(talks), sender = { by(sender)(0, it) },
            mayListen = { mayListen },
            startService = {
                assertSame(talks, on)
                log += "service starts"
                service = serviceAllowed
                serviceAllowed
            },
            stopService = {
                assertSame(talks, on)
                log += "service ends"
                service = false
            },
        )
        switchboard.join(ear, voice, room, AlarmCopy(File(folder.root, "alarms.json")) { now }, bell, PretendRoom(), { now },
            ringerLater = by(ringers), wakeAt = {}, onMissed = {}, onRing = { rang++ }, listener = listener, files = folder.root,
            headset = headset, headsetsEar = headsetsEar)
    }

    private fun pass(milliseconds: Long = 0) {
        val until = awake + milliseconds
        while (true) {
            // The first of those due at the same moment, as they were handed over in that order.
            val next = due.filter { !it.worker.held && it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            awake = maxOf(awake, next.at)
            on = next.worker
            next.what()
            on = null
        }
        awake = until
        if (workers.any { it.held }) return
        assertTrue("The microphone is open and nobody is listened to", ear.open == null || switchboard.linked)
        assertTrue("It listens and nobody is listened to", listener.open == null || switchboard.linked)
        assertEquals(switchboard.drive.phase == Phase.CAR, listener.running)
        assertTrue("The headphones are taken off a walk", !headset.taken || switchboard.drive.phase == Phase.WALK)
        assertEquals(switchboard.serving, service)
    }

    private fun use(account: Account) {
        switchboard.use(account)
        pass()
    }

    private fun front(yes: Boolean = true) {
        switchboard.front(yes)
        pass()
    }

    private fun network(name: String?, vararg carriers: Int) {
        switchboard.network(name, carriers.toSet())
        pass()
    }

    private fun connect() {
        line.says(LinkState.CONNECTED)
        pass()
    }

    private fun lose() {
        line.says(LinkState.NO_ANSWER)
        pass()
    }

    private fun say(type: String, vararg fields: Pair<String, Any?>) {
        line.say(type, *fields)
        pass()
    }

    private fun tap() {
        switchboard.tap { asked += it }
        pass()
    }

    private fun quit() {
        switchboard.quit()
        pass()
    }

    private fun hear() {
        ear.open!!(ByteArray(3200))
        pass()
    }

    /** The phone has been added and the app is in front, over WiFi, with the brain reached. */
    private fun begin() {
        use(ACCOUNT)
        network("wifi", 1)
        front()
        connect()
    }

    private fun converse() {
        tap()
        say("conversation", "on" to true)
        say("listen", "recording" to "listen-1", "open" to true)
    }

    /** The brain has heard the user out, and has nothing to say to it. */
    private fun endTurn() {
        say("stop_listening")
        say("allow", "kind" to "announcement")
    }

    private fun brainReplies() =
        say("play_stream", "id" to "14", "rate" to 22050, "channels" to 1, "volume" to 0.5, "kind" to "reply", "paused" to false)

    private fun alarm(due: Long = now) =
        mapOf("id" to "alarm-1@1", "due" to due / 1000.0, "kind" to "alarm", "sound" to "alarm_sound.b.wav")

    private fun copy(vararg entries: Map<String, Any?>) = say("alarms", "entries" to entries.toList())

    private fun brainPlays() =
        say("play_sound", "id" to "71", "name" to "alarm_sound.b.wav", "volume" to 1.0, "kind" to "announcement")

    /** An alarm has come due while the brain was connected, which rings it here. */
    private fun brainRings() {
        copy(alarm())
        say("away_settled")
        brainPlays()
        assertEquals(RingState.BRAINS_ALARM, ringer.state)
    }

    /** The brain has the phone know of an alarm, and it comes due with the app closed. */
    private fun comeDue(ringersHeld: Boolean = false) {
        begin()
        copy(alarm(due = now + 2 * MINUTE))
        say("away_settled")
        front(false)
        pass(2 * MINUTE)
        assertEquals(0, open.size)
        ringers.held = ringersHeld
        ringer.goneOff()
        pass()
    }

    /**
     * As [comeDue], but the phone has restarted meanwhile, and nobody has unlocked it since. The account
     * can't be read before that, and the phone rings by itself.
     */
    private fun comeDueLocked() {
        begin()
        copy(alarm(due = now + 2 * MINUTE))
        say("away_settled")
        front(false)
        pass(AFTER)
        due.clear()
        lines.clear()
        load = { error("The phone hasn't been unlocked yet") }
        make()
        ringer.set()
        pass(2 * MINUTE - AFTER)
        assertEquals(Added.UNREADABLE, switchboard.added)
        ringer.goneOff()
        pass(3999)
        assertEquals(RingState.WAITING, ringer.state)
        pass(1)
        assertEquals(RingState.ALARM, ringer.state)
    }

    private fun away() = line.sent.last { it.type == "away" }.fields

    /** The app is closed, and not a thread has anything left to do. */
    private fun assertNothingRuns() {
        pass(MINUTE)
        assertEquals(0, open.size)
        assertFalse(switchboard.linked)
        assertFalse(service)
        assertNull(ear.open)
        assertEquals(0, due.size)
    }

    // When there is a link

    @Test fun `there is a link while the app is in front and for thirty seconds after`() {
        use(ACCOUNT)
        network("wifi", 1)
        pass(10 * MINUTE)
        assertEquals(0, lines.size)
        front()
        assertTrue(line.started)
        assertSame(ACCOUNT, line.account)
        connect()
        assertTrue(switchboard.linked)
        pass(10 * MINUTE)
        front(false)
        pass(AFTER - 1)
        assertFalse(line.stopped)
        pass(1)
        assertTrue(line.stopped)
        assertNothingRuns()
        assertEquals(1, lines.size)
    }

    @Test fun `a playlist which is just beginning keeps its link until its answer has gone out, and no longer`() {
        begin()
        val asked = mutableListOf<(String, Map<String, Any?>) -> Unit>()
        switchboard.onPlayer = { message, answer -> if (message.type == "player_play") asked += answer }
        front(false)
        // The link's time is up in four seconds, and the playlist takes six.
        pass(AFTER - 4_000)
        say("player_play", "id" to "player-1")
        pass(6_000)
        assertFalse(line.stopped)
        val old = line
        sender.held = true
        asked.single()("player_done", mapOf("id" to "player-1", "ok" to true))
        pass(1_000)
        assertFalse(old.stopped)
        sender.held = false
        pass()
        assertEquals("player_done", old.types().last())
        assertTrue(old.stopped)
        assertNothingRuns()
    }

    @Test fun `of two playlists it is the last one's answer which counts, and one with none doesn't keep a link for good`() {
        begin()
        val asked = mutableListOf<(String, Map<String, Any?>) -> Unit>()
        switchboard.onPlayer = { message, answer -> if (message.type == "player_play") asked += answer }
        front(false)
        pass(AFTER - 1_000)
        say("player_play", "id" to "player-1")
        pass(2_000)
        say("player_play", "id" to "player-2")
        asked[0]("player_done", mapOf("id" to "player-1", "ok" to false, "problem" to "dropped"))
        pass(5_000)
        assertFalse(line.stopped)
        // Nothing comes of it, which mustn't be.
        pass(20_000)
        assertTrue(line.stopped)
        assertNothingRuns()
    }

    @Test fun `with the app in front a playlist changes nothing about the link`() {
        begin()
        say("player_play", "id" to "player-1")
        pass(MINUTE)
        assertFalse(line.stopped)
        front(false)
        pass(AFTER)
        assertTrue(line.stopped)
        assertNothingRuns()
    }

    @Test fun `the app which comes back within the thirty seconds has its link still, and hurries it`() {
        begin()
        front(false)
        pass(20_000)
        val before = line.hurried
        front()
        assertEquals(before + 1, line.hurried)
        pass(MINUTE)
        front(false)
        pass(20_000)
        front()
        front(false)
        // The time it was given as the app was first left is up, but not that of the last.
        pass(20_000)
        assertEquals(1, open.size)
        assertEquals(1, lines.size)
        pass(AFTER - 20_000)
        assertNothingRuns()
    }

    @Test fun `a phone which slept through the thirty seconds doesn't go on with the link it had`() {
        begin()
        front(false)
        pass(5_000)
        slept += 60 * MINUTE
        front()
        assertEquals(2, lines.size)
        assertTrue(lines[0].stopped)
        // Not on the one which has long died.
        tap()
        assertEquals(0, ear.opened)
        connect()
        assertEquals(1, ear.opened)
    }

    @Test fun `a link the phone fell asleep with isn't made again and again as it wakes`() {
        begin()
        front(false)
        pass(5_000)
        slept += 60 * MINUTE
        // The brain has given it up, and says so, which can wake the phone.
        lose()
        assertTrue(line.stopped)
        assertNothingRuns()
        assertEquals(1, lines.size)
        // Nor is one kept which was still being made, and comes up by itself.
        front()
        front(false)
        pass(5_000)
        slept += 60 * MINUTE
        connect()
        assertTrue(line.stopped)
        assertNothingRuns()
        assertEquals(2, lines.size)
    }

    @Test fun `the service outlasts the link, as the phone may sleep once it is gone`() {
        begin()
        tap()
        front(false)
        endTurn()
        assertNothingRuns()
        assertEquals(listOf("service starts", "ear opens", "link stops", "service ends"), log)
    }

    @Test fun `a talk goes on with the app closed, and has thirty seconds after it as well`() {
        begin()
        tap()
        front(false)
        pass(5 * MINUTE)
        assertFalse(line.stopped)
        assertTrue(service)
        endTurn()
        pass(29_999)
        assertTrue(service)
        assertFalse(line.stopped)
        pass(AFTER - 29_999)
        assertFalse(service)
        assertNothingRuns()
        assertEquals(1, lines.size)
    }

    @Test fun `with no account no link is ever tried, and one is as soon as there is one`() {
        assertEquals(Added.UNREAD, switchboard.added)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        front()
        assertEquals(Added.NO, switchboard.added)
        network("wifi", 1)
        tap()
        network("mobile", 0)
        pass(MINUTE)
        assertEquals(0, lines.size)
        assertFalse(service)
        assertEquals(Look(Face.NO_LINK, "Nova doesn't know this phone. Add it again in settings."), switchboard.look)
        use(ACCOUNT)
        assertEquals(1, open.size)
        assertEquals(Added.YES, switchboard.added)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        connect()
        // Another is used from then on, and the link of the old one is gone.
        val other = Account("other.example", "phone", "another password")
        use(other)
        assertEquals(listOf(line), open)
        assertSame(other, line.account)
        assertFalse(switchboard.linked)
    }

    @Test fun `which satellite the phone is, and of which brain, is there for the settings page`() {
        front()
        assertNull(switchboard.address)
        assertNull(switchboard.name)
        use(ACCOUNT)
        assertEquals("brain.example", switchboard.address)
        assertEquals("phone", switchboard.name)
        use(Account("other.example", "phone-2", "another password"))
        assertEquals("other.example", switchboard.address)
        assertEquals("phone-2", switchboard.name)
    }

    @Test fun `whether the brain refused the phone is there for the settings page, until it is let in or added again`() {
        use(ACCOUNT)
        front()
        line.says(LinkState.CONNECTING)
        // The brain hasn't answered yet, which is nothing against the phone.
        assertFalse(switchboard.stranger)
        for (why in listOf(LinkState.WRONG_PASSWORD, LinkState.UNKNOWN_NAME)) {
            line.says(why)
            assertTrue("$why", switchboard.stranger)
            // As the user goes to the settings it is tried again, and there may be no link for a while.
            line.says(LinkState.CONNECTING)
            line.says(LinkState.NO_ANSWER)
            front(false)
            pass(AFTER)
            front()
            line.says(LinkState.CONNECTING)
            assertTrue("$why", switchboard.stranger)
            connect()
            assertFalse("$why", switchboard.stranger)
            // One which was let in is no stranger once the connection is gone, either.
            lose()
            assertFalse("$why", switchboard.stranger)
        }
        line.says(LinkState.UNKNOWN_NAME)
        use(Account("brain.example", "phone-2", "another password"))
        assertFalse(switchboard.stranger)
        // Nor does what was said of the last account count against it.
        line.says(LinkState.CONNECTING)
        assertFalse(switchboard.stranger)
        line.says(LinkState.WRONG_PASSWORD)
        assertTrue(switchboard.stranger)
    }

    @Test fun `what the brain has against the last account is never said of the new one`() {
        use(ACCOUNT)
        front()
        val first = line
        // What the settings page would be told if it asked just then: which satellite the phone is, and
        // whether the brain refused it.
        val told = mutableListOf<Pair<String?, Boolean>>()
        first.lastWord = {
            first.says(LinkState.UNKNOWN_NAME)
            told += switchboard.name to switchboard.stranger
        }
        use(Account("brain.example", "phone-2", "another password"))
        assertEquals(listOf("phone" to true), told)
        assertEquals("phone-2", switchboard.name)
        assertFalse(switchboard.stranger)
    }

    @Test fun `an account which can't be read is read again as the app comes to the front`() {
        load = { throw KeyStoreException("Busy") }
        front()
        assertEquals(Added.UNREADABLE, switchboard.added)
        assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), switchboard.look)
        assertEquals(0, lines.size)
        front(false)
        load = { ACCOUNT }
        front()
        assertEquals(Added.YES, switchboard.added)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        assertSame(ACCOUNT, line.account)
        // Once it has been read it isn't again.
        load = { throw KeyStoreException("Busy") }
        front(false)
        front()
        assertEquals(1, open.size)
    }

    @Test fun `an account which can't be read is read again as the user taps, too`() {
        load = { throw KeyStoreException("Busy") }
        front()
        load = { ACCOUNT }
        tap()
        connect()
        assertEquals(1, ear.opened)
    }

    @Test fun `the phone's first unlock has the account read, if it couldn't be before`() {
        load = { error("The phone hasn't been unlocked yet") }
        pass()
        assertEquals(Added.UNREADABLE, switchboard.added)
        load = { null }
        switchboard.unlocked()
        pass()
        assertEquals(Added.NO, switchboard.added)
        // Android tells of it after an app which has started meanwhile has read it, too.
        load = { error("Read once more") }
        switchboard.unlocked()
        pass()
        assertEquals(Added.NO, switchboard.added)
        assertEquals(0, lines.size)
    }

    // A ring with the app closed

    @Test fun `before the phone's first unlock it rings by itself, and has no link to look for the brain with`() {
        comeDueLocked()
        assertEquals(listOf("alarm_sound.b.wav"), bell.heard.values.toList())
        assertEquals("Tap to stop", switchboard.look.words)
        ringer.dismiss()
        // The brain isn't waited for any longer than with no signal.
        pass(MINUTE)
        assertEquals(RingState.NOTHING, ringer.state)
        assertEquals(0, bell.heard.size)
        assertEquals(0, lines.size)
    }

    @Test fun `what was stopped before the first unlock is told after it, by an app which knows the phone`() {
        comeDueLocked()
        ringer.dismiss()
        pass(MINUTE)
        load = { ACCOUNT }
        switchboard.unlocked()
        pass()
        assertEquals(Added.YES, switchboard.added)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        // Nothing wants the brain yet.
        assertEquals(0, lines.size)
        front()
        connect()
        assertEquals(listOf("alarm-1@1"), away()["dismissed"])
    }

    @Test fun `the first unlock during a ring has the brain looked for, and the phone rings on meanwhile`() {
        comeDueLocked()
        load = { ACCOUNT }
        switchboard.unlocked()
        pass()
        assertEquals(1, open.size)
        assertEquals(listOf("alarm_sound.b.wav"), bell.heard.values.toList())
        connect()
        assertEquals(listOf("alarm-1@1"), away()["ringing"])
        assertEquals(RingState.ALARM, ringer.state)
    }

    @Test fun `a ring with the app closed has a link from the asking until the brain has heard that it was stopped`() {
        comeDue()
        assertEquals(2, lines.size)
        connect()
        assertEquals(listOf("alarm-1@1"), away()["ringing"])
        copy(alarm())
        say("away_settled")
        brainPlays()
        assertEquals(listOf("alarm_sound.b.wav"), voice.heard.values.toList())
        // It is silent for minutes at a time, and the brain's next round has to come through.
        voice.finish()
        pass(5 * MINUTE)
        assertFalse(line.stopped)
        brainPlays()
        ringer.dismiss()
        pass()
        assertEquals(0, voice.heard.size)
        assertEquals(listOf("alarm-1@1"), away()["dismissed"])
        copy()
        say("away_settled")
        assertEquals(RingState.NOTHING, ringer.state)
        // What the brain played was Talk's, which has its thirty seconds.
        pass(AFTER)
        assertNothingRuns()
        assertEquals(2, lines.size)
        assertEquals(0, bell.heard.size)
    }

    @Test fun `the brain is told in seconds when one snoozed here is to ring again`() {
        comeDue()
        connect()
        copy(alarm())
        say("away_settled")
        brainPlays()
        val until = now + 10 * MINUTE
        ringer.snooze()
        pass()
        assertEquals(0, voice.heard.size)
        assertEquals(mapOf("alarm-1@1" to until / 1000.0), away()["snoozed"])
        assertEquals(emptyList<String>(), away()["dismissed"])
    }

    @Test fun `one the phone rings has the brain tried all the while, and until it has heard`() {
        comeDue()
        lose()
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), bell.heard.values.toList())
        pass(MINUTE)
        val before = line.hurried
        ringer.dismiss()
        pass()
        assertEquals(0, bell.heard.size)
        assertEquals(before + 1, line.hurried)
        assertEquals(2, lines.size)
        connect()
        assertEquals(listOf("alarm-1@1"), away()["dismissed"])
        assertEquals(1, open.size)
        say("away_settled")
        // Nothing has thirty seconds after it here.
        assertEquals(0, open.size)
        assertNothingRuns()
    }

    @Test fun `a brain which doesn't say that it has heard is told on a link made afresh, with the app closed`() {
        comeDue()
        connect()
        copy(alarm())
        say("away_settled")
        ringer.dismiss()
        pass(9000)
        assertEquals(3, lines.size)
        assertEquals(1, open.size)
        connect()
        assertEquals(listOf("alarm-1@1"), away()["dismissed"])
        say("away_settled")
        assertNothingRuns()
    }

    @Test fun `a link which is wanted afresh is made afresh once, unless it already is`() {
        begin()
        switchboard.wantLink()
        pass()
        assertTrue(lines[0].stopped)
        assertEquals(2, lines.size)
        // One which is still being made will do.
        val before = line.hurried
        switchboard.wantLink()
        pass()
        assertEquals(2, lines.size)
        assertEquals(before + 1, line.hurried)
        // So will one which has come up since it was asked for.
        own.held = true
        switchboard.wantLink()
        line.says(LinkState.CONNECTED)
        own.held = false
        pass()
        assertFalse(line.stopped)
        own.held = true
        switchboard.wantLink()
        line.says(LinkState.NO_ANSWER)
        line.says(LinkState.CONNECTED)
        own.held = false
        pass()
        assertFalse(line.stopped)
        assertEquals(2, lines.size)
    }

    @Test fun `one which came up before the Ringer's thread got to asking for it will do`() {
        comeDue(ringersHeld = true)
        assertEquals(2, lines.size)
        connect()
        ringers.held = false
        pass()
        assertEquals(2, lines.size)
        assertFalse(line.stopped)
        assertTrue(switchboard.linked)
    }

    // The network

    @Test fun `each other network has the link made afresh, and the same one doesn't`() {
        use(ACCOUNT)
        front()
        val before = line.hurried
        // Android says which there is as the app starts, too.
        network("wifi", 1)
        assertEquals(1, lines.size)
        assertEquals(before + 1, line.hurried)
        connect()
        // The signal's strength changed.
        network("wifi", 1)
        assertEquals(1, lines.size)
        network("mobile", 0)
        assertEquals(2, lines.size)
        assertTrue(lines[0].stopped)
        assertFalse(switchboard.linked)
        connect()
        network(null)
        assertEquals(3, lines.size)
        network("mobile", 0)
        assertEquals(4, lines.size)
        assertEquals(1, open.size)
        front(false)
        pass(AFTER)
        network("wifi", 1)
        assertEquals(4, lines.size)
        assertNothingRuns()
    }

    @Test fun `of two changes at once only the last one's link is left`() {
        begin()
        // The first one's comes up as the second stops it.
        making = { it.lastWord = { it.says(LinkState.CONNECTED) } }
        switchboard.network("tailscale", setOf(1))
        switchboard.network("mobile", setOf(0))
        pass()
        assertEquals(3, lines.size)
        assertEquals(listOf(lines[2]), open)
        assertFalse(switchboard.linked)
        assertEquals(0, lines[1].sent.size)
        connect()
        tap()
        assertEquals(1, ear.opened)
        assertEquals(listOf("away", "echo_ready", "wake"), line.types())
    }

    @Test fun `what carries the same network has the link made afresh too, but doesn't cut off a talk`() {
        begin()
        network("tailscale", 1)
        assertEquals(2, lines.size)
        network("tailscale", 0)
        assertEquals(3, lines.size)
        connect()
        converse()
        network("tailscale", 1)
        assertEquals(3, lines.size)
        assertNotNull(ear.open)
        // Tailscale was turned off, so nothing carries the talk any more.
        network("mobile", 0)
        assertEquals(4, lines.size)
        assertNull(ear.open)
    }

    @Test fun `a tap which waits for the brain has the link made afresh as well`() {
        begin()
        network("tailscale", 1)
        tap()
        network("tailscale", 0)
        assertEquals(3, lines.size)
        connect()
        assertNotNull(ear.open)
    }

    @Test fun `a tap hurries the link`() {
        begin()
        lose()
        val before = line.hurried
        tap()
        assertEquals(before + 1, line.hurried)
    }

    // A link which goes, and the next

    @Test fun `all are told that a link is gone before the next one is made`() {
        begin()
        brainRings()
        var seen: Pair<Boolean, RingState>? = null
        making = { seen = switchboard.linked to ringer.state }
        network("mobile", 0)
        // The Ringer waits for the brain again, and rings itself if that doesn't come.
        assertEquals(false to RingState.WAITING, seen)
        assertEquals(0, voice.heard.size)
        pass(4000)
        assertEquals(RingState.ALARM, ringer.state)
    }

    @Test fun `a link which comes up as it is being stopped leaves nothing of it behind`() {
        use(ACCOUNT)
        network("wifi", 1)
        front()
        val first = line
        first.lastWord = {
            first.says(LinkState.CONNECTED)
            first.say("listen", "recording" to "listen-1", "open" to true)
        }
        // The user has just tapped, which waits for the next one then.
        tap()
        network("mobile", 0)
        assertFalse(switchboard.linked)
        assertEquals(0, ear.opened)
        assertEquals(0, first.sent.size)
        connect()
        assertNotNull(ear.open)
        assertEquals(0, first.sent.size)
        assertEquals(listOf("away", "echo_ready", "wake"), line.types())
        assertFalse("cant_reach_server.wav" in voice.heard.values)
    }

    @Test fun `a link which comes up as it is stopped for good leaves nothing running`() {
        use(ACCOUNT)
        front()
        val only = line
        only.lastWord = {
            only.says(LinkState.CONNECTED)
            only.say("listen", "recording" to "listen-1", "open" to true)
        }
        front(false)
        pass(AFTER)
        assertEquals(0, ear.opened)
        assertEquals(0, only.sent.size)
        assertNothingRuns()
        assertEquals(1, lines.size)
    }

    @Test fun `what a link said before it was stopped doesn't reach into the next one`() {
        begin()
        val first = line
        // Talk is behind with everything.
        talks.held = true
        first.say("conversation", "on" to true)
        first.say("listen", "recording" to "listen-1", "open" to true)
        network("mobile", 0)
        connect()
        talks.held = false
        pass()
        assertEquals(0, ear.opened)
        assertEquals(listOf("away", "echo_ready"), line.types())
        assertEquals(Face.IDLE, switchboard.look.face)
    }

    @Test fun `what Talk still has to send as another connection comes is not for that one`() {
        begin()
        tap()
        talks.held = true
        ear.open!!(ByteArray(3200))
        line.sent.clear()
        // The same link lost its connection and has another already.
        line.says(LinkState.NO_ANSWER)
        line.says(LinkState.CONNECTED)
        talks.held = false
        pass()
        assertEquals(listOf("away", "echo_ready"), line.types())
        assertNull(ear.open)
    }

    @Test fun `what was waiting to be written for one connection never goes out on the next`() {
        begin()
        // A write is stuck on a signal which has died.
        sender.held = true
        tap()
        hear()
        network("mobile", 0)
        connect()
        sender.held = false
        pass()
        assertEquals(listOf("away", "echo_ready"), lines[0].types())
        assertEquals(listOf("away", "echo_ready"), lines[1].types())
        // Nor on the next of the same link.
        sender.held = true
        tap()
        line.says(LinkState.NO_ANSWER)
        line.says(LinkState.CONNECTED)
        sender.held = false
        pass()
        assertEquals(listOf("away", "echo_ready", "away", "echo_ready"), line.types())
    }

    @Test fun `whether the phone is at home is told on each connection, after what rang`() {
        begin()
        say("state", "app" to mapOf("home_network" to "192.168.1.0/24"))
        whereabouts.moved(listOf(InetAddress.getByName("192.168.1.5")))
        pass()
        assertEquals(mapOf("home" to true), line.sent.last().fields)
        network("mobile", 0)
        whereabouts.moved(listOf(InetAddress.getByName("192.168.2.5")))
        connect()
        assertEquals(listOf("away", "at_home", "echo_ready"), line.types())
        assertEquals(mapOf("home" to false), line.sent[1].fields)
    }

    @Test fun `a newer app is shown as soon as the brain says so, and goes when it no longer does`() {
        val get = "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"
        begin()
        assertNull(switchboard.look.newer)
        say("state", "app" to mapOf("page" to "", "newest" to 2, "get" to get))
        assertEquals(get, switchboard.look.newer)
        // It is still so with the brain away, and what else the brain says has nothing to do with it.
        say("pong")
        lose()
        assertEquals(get, switchboard.look.newer)
        connect()
        say("state", "app" to mapOf("page" to ""))
        assertNull(switchboard.look.newer)
    }

    // Stop, on the talk's notification

    @Test fun `Stop with the app closed ends it all at once, with nothing said`() {
        begin()
        converse()
        voice.finish()
        // Nova is speaking, and it takes a moment to be told that this is over.
        brainReplies()
        front(false)
        pass(1000)
        quit()
        assertEquals(1, lines.size)
        assertEquals(0, open.size)
        assertFalse(service)
        assertEquals(0, voice.heard.size)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        assertNothingRuns()
        assertEquals(1, lines.size)
    }

    @Test fun `Stop with the app in front has a new link made, for the next tap`() {
        begin()
        converse()
        quit()
        assertTrue(lines[0].stopped)
        assertEquals(listOf(line), open)
        assertEquals(2, lines.size)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        connect()
        assertEquals(1, ear.opened)
        tap()
        assertEquals(2, ear.opened)
        assertEquals(listOf("away", "echo_ready", "wake"), line.types())
        // The next one's state is told as any other's is.
        quit()
        lose()
        assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), switchboard.look)
    }

    @Test fun `a tap straight after Stop has its link for as long as it takes`() {
        begin()
        converse()
        brainReplies()
        switchboard.quit()
        tap()
        connect()
        assertEquals(2, ear.opened)
        front(false)
        pass(5 * MINUTE)
        assertEquals(listOf(line), open)
        assertTrue(service)
        endTurn()
        pass(AFTER)
        assertNothingRuns()
        assertEquals(2, lines.size)
    }

    @Test fun `Stop with a write stuck closes the microphone and has the link dropped`() {
        begin()
        converse()
        front(false)
        sender.held = true
        hear()
        quit()
        assertNull(ear.open)
        assertFalse(service)
        assertTrue(line.stopped)
        sender.held = false
        assertNothingRuns()
        assertFalse("audio_end" in line.types())
    }

    @Test fun `what comes from the brain as the user presses Stop opens nothing`() {
        begin()
        tap()
        val first = line
        first.lastWord = {
            first.say("conversation", "on" to true)
            first.say("listen", "recording" to "listen-1", "open" to true)
        }
        quit()
        assertEquals(1, ear.opened)
        // Nor does the brain itself, reached before that link has been dropped.
        tap()
        own.held = true
        quit()
        line.says(LinkState.CONNECTED)
        say("listen", "recording" to "listen-1", "open" to true)
        own.held = false
        pass()
        assertEquals(1, ear.opened)
        assertEquals(3, lines.size)
        pass(10_000)
        assertEquals(0, voice.heard.values.count { it == "cant_reach_server.wav" })
        connect()
        assertEquals(1, ear.opened)
    }

    @Test fun `Stop on a talk while something rings leaves that its link`() {
        comeDue()
        connect()
        copy(alarm())
        say("away_settled")
        quit()
        assertEquals(3, lines.size)
        assertEquals(1, open.size)
        assertEquals(RingState.WAITING, ringer.state)
    }

    @Test fun `Stop on a talk the brain rings in ends the talk, and the phone rings on if the brain doesn't`() {
        begin()
        converse()
        say("allow", "kind" to "announcement")
        brainRings()
        // As when the app is swiped away, which does the same as Stop.
        front(false)
        quit()
        assertNull(ear.open)
        assertFalse(service)
        assertEquals(RingState.WAITING, ringer.state)
        assertEquals(1, open.size)
        pass(4000)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals(listOf("alarm_sound.b.wav"), bell.heard.values.toList())
    }

    // What a tap does

    @Test fun `a tap stops a ring of the brain's, and starts no recording`() {
        mayListen = false
        begin()
        brainRings()
        assertEquals("Tap to stop", switchboard.look.words)
        // Even with a write stuck.
        sender.held = true
        tap()
        assertEquals(0, voice.heard.size)
        assertEquals("Tap to talk", switchboard.look.words)
        sender.held = false
        pass()
        assertEquals(listOf("alarm-1@1"), away()["dismissed"])
        assertEquals(0, ear.opened)
        assertFalse(service)
        // The microphone isn't needed for that, so it isn't asked for.
        assertEquals(0, asked.size)
    }

    @Test fun `in a conversation a tap is for that, and the ring goes on`() {
        begin()
        converse()
        // In a gap of it.
        say("allow", "kind" to "announcement")
        brainRings()
        assertEquals("Listening", switchboard.look.words)
        tap()
        assertEquals("audio_end", line.sent.last().type)
        assertEquals(RingState.BRAINS_ALARM, ringer.state)
        assertTrue("alarm_sound.b.wav" in voice.heard.values)
    }

    @Test fun `a ring of the phone's own is stopped by a tap whatever else goes on`() {
        comeDue()
        front()
        lose()
        pass(3500)
        // This one waits for the brain, for three seconds.
        tap()
        pass(500)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals("Tap to stop", switchboard.look.words)
        tap()
        assertEquals(0, bell.heard.size)
        assertEquals("", switchboard.look.words)
    }

    @Test fun `the microphone is asked for at the first tap, and settings are opened once it is refused`() {
        mayListen = false
        begin()
        assertEquals(0, asked.size)
        tap()
        assertEquals(listOf(false), asked)
        assertEquals("Tap to talk", switchboard.look.words)
        switchboard.refused()
        pass()
        assertEquals("Nova isn't allowed to use the microphone.", switchboard.look.words)
        tap()
        assertEquals(listOf(false, true), asked)
        assertEquals(0, log.size)
        assertEquals(listOf("away", "echo_ready"), line.types())
        // Allowed in the settings, from which the user comes back.
        mayListen = true
        front(false)
        front()
        assertEquals("Tap to talk", switchboard.look.words)
        tap()
        assertEquals(1, ear.opened)
    }

    // The service

    @Test fun `the service starts before the microphone opens, once, and ends thirty seconds after`() {
        begin()
        tap()
        assertEquals(listOf("service starts", "ear opens"), log)
        endTurn()
        pass(20_000)
        tap()
        endTurn()
        // The first one's thirty seconds are up, and not the second's.
        pass(20_000)
        assertTrue(service)
        assertEquals(1, log.count { it == "service starts" })
        pass(AFTER - 20_000)
        assertFalse(service)
        pass(MINUTE)
        assertEquals(1, log.count { it == "service ends" })
        tap()
        assertTrue(service)
        assertNotNull(ear.open)
    }

    @Test fun `a tap in a call only says so`() {
        begin()
        room.inCall = true
        tap()
        assertEquals("You're on a call", switchboard.look.words)
        pass(3_000)
        assertEquals("Tap to talk", switchboard.look.words)
        // Neither the microphone nor a notification which says that the user is talking to Nova.
        assertEquals(0, log.size)
    }

    @Test fun `a tap which comes to nothing has the service ended too`() {
        begin()
        tap()
        // It was given up before the brain had heard.
        lose()
        voice.finish()
        pass(AFTER)
        assertFalse(service)
    }

    @Test fun `with no service the microphone stays closed`() {
        serviceAllowed = false
        begin()
        tap()
        assertEquals(0, ear.opened)
        assertEquals(listOf("away", "echo_ready"), line.types())
        assertFalse(switchboard.serving)
        serviceAllowed = true
        tap()
        assertEquals(1, ear.opened)
    }

    // When the user isn't here for anything yet

    @Test fun `it is quiet but for a talk, the thirty seconds after one and what Nova says unasked`() {
        begin()
        assertTrue(switchboard.quiet)
        tap()
        assertFalse(switchboard.quiet)
        // The next turn of it may come yet, and nothing on the screen says so.
        endTurn()
        assertEquals(Face.IDLE, switchboard.look.face)
        assertFalse(switchboard.quiet)
        pass(AFTER)
        assertTrue(switchboard.quiet)
        brainReplies()
        assertFalse(switchboard.quiet)
    }

    @Test fun `it isn't quiet from when something comes due until it no longer rings`() {
        comeDue()
        assertEquals(RingState.WAITING, ringer.state)
        assertFalse(switchboard.quiet)
        lose()
        pass(4000)
        assertEquals(RingState.ALARM, ringer.state)
        assertFalse(switchboard.quiet)
        ringer.dismiss()
        pass()
        assertTrue(switchboard.quiet)
    }

    // What the screen shows

    @Test fun `the screen is told of each new face, with its words`() {
        begin()
        val looks = mutableListOf<Look>()
        switchboard.onLook = {
            assertSame(talks, on)
            looks += switchboard.look
        }
        tap()
        hear()
        tap()
        brainReplies()
        voice.finish()
        pass()
        say("allow", "kind" to "announcement")
        assertEquals(listOf(Look(Face.LISTENING, "Listening"), Look(Face.THINKING, ""), Look(Face.SPEAKING, ""),
            Look(Face.IDLE, "Tap to talk")), looks)
        looks.clear()
        lose()
        line.says(LinkState.WRONG_PASSWORD)
        pass()
        line.says(LinkState.CONNECTING)
        pass()
        line.says(LinkState.UNKNOWN_NAME)
        pass()
        val stranger = Look(Face.NO_LINK, "Nova doesn't know this phone. Add it again in settings.")
        assertEquals(listOf(Look(Face.NO_LINK, "Can't reach Nova"), stranger, Look(Face.IDLE, "Tap to talk"), stranger), looks)
    }

    @Test fun `the brain isn't said to be out of reach before it has been tried`() {
        begin()
        front(false)
        pass(AFTER)
        val looks = mutableListOf<Look>()
        switchboard.onLook = { looks += switchboard.look }
        front()
        line.says(LinkState.CONNECTING)
        pass()
        network("mobile", 0)
        connect()
        assertEquals(emptyList<Look>(), looks)
        network("wifi", 1)
        lose()
        assertEquals(listOf(Look(Face.NO_LINK, "Can't reach Nova")), looks)
    }

    // On a drive

    private fun startDrive(carHere: Boolean = true) {
        switchboard.drive.start(carHere)
        pass()
    }

    private fun car(here: Boolean) {
        switchboard.drive.car(here)
        pass()
    }

    private fun endDrive() {
        switchboard.drive.end()
        pass()
    }

    /** The app is in the user's pocket, and a drive goes on in the car, with big things unlocked. */
    private fun drive() {
        begin()
        startDrive()
        connect()
        say("drive", "on" to true, "big" to true)
        front(false)
        line.sent.clear()
    }

    private fun woken() = switchboard.woken(Woken(0.9f, ByteArray(9600) { 1 }))

    private fun wake() {
        woken()
        pass()
    }

    private fun call(on: Boolean) {
        room.inCall = on
        room.onChanged()
        pass()
    }

    private fun wakes() = line.types().count { it == "wake" }

    @Test fun `starting and ending connect again, as a wake word satellite in the car and pressed otherwise`() {
        begin()
        assertNull(line.how)
        startDrive()
        assertTrue(lines[0].stopped)
        assertEquals("car", line.how)
        // The app listens before there is a link.
        assertTrue(listener.running)
        assertTrue(switchboard.holding)
        connect()
        assertEquals(listOf("away", "drive_ask", "echo_ready"), line.types())
        front(false)
        pass(30 * MINUTE)
        assertEquals(listOf(line), open)
        assertEquals(2, lines.size)

        endDrive()
        assertFalse(listener.running)
        assertEquals("drive_end", line.types().last())
        assertEquals(mapOf("aloud" to true), line.sent.last().fields)
        // It has to last until Nova has said so.
        assertFalse(line.stopped)
        assertTrue(switchboard.holding)
        say("drive", "on" to false, "big" to false)
        assertTrue(line.stopped)
        assertFalse(switchboard.holding)
        pass(MINUTE)
        assertEquals(0, open.size)
        assertEquals(2, lines.size)

        front()
        assertNull(line.how)
        connect()
        startDrive(carHere = false)
        assertEquals("walk", line.how)
        connect()
        front(false)
        pass(10 * MINUTE)
        assertFalse(line.stopped)
        // It is tapped, or pressed, as with no drive.
        tap()
        assertEquals(1, ear.opened)
        assertEquals(true, line.sent.last { it.type == "wake" }.fields["pressed"])
        car(true)
        assertEquals("car", line.how)
        assertNull(ear.open)
        assertEquals(5, lines.size)
    }

    @Test fun `a link which is lost on a drive is the same drive's as it comes back`() {
        drive()
        lose()
        pass(20 * MINUTE)
        assertFalse(line.stopped)
        connect()
        assertEquals(listOf("away", "drive_resume", "echo_ready"), line.types())
        assertEquals(mapOf("big" to true), line.sent[1].fields)
        // On another network it is another link.
        line.sent.clear()
        network("mobile", 0)
        assertEquals("car", line.how)
        connect()
        assertEquals("drive_resume", line.types()[1])
        assertEquals(1, listener.starts)
    }

    @Test fun `the car going closes the microphone and says drive_pause at once, and says nothing aloud`() {
        drive()
        wake()
        say("stop_listening")
        voice.finish()
        brainReplies()
        log.clear()
        car(false)
        assertEquals(Phase.STOPPED, switchboard.drive.phase)
        assertEquals("listening stops", log.single())
        assertEquals("drive_pause", line.types().last { it != "audio_end" && it != "played" })
        assertEquals(0, voice.heard.size)
        assertTrue(switchboard.holding)
        say("drive", "on" to true, "big" to false)
        assertTrue(line.stopped)
        pass(5 * MINUTE)
        // With the app closed there is no link, and nothing was said of its going.
        assertEquals(0, open.size)
        assertEquals(0, voice.heard.size)
        assertTrue(switchboard.holding)
        // In the stop it is as with no drive.
        front()
        assertNull(line.how)
        connect()
        tap()
        assertEquals(1, ear.opened)
        assertTrue(service)
        front(false)
        car(true)
        assertNull(ear.open)
        assertFalse(service)
        assertEquals("car", line.how)
        assertEquals(1, open.size)
        connect()
        assertEquals(listOf("away", "drive_resume", "echo_ready"), line.types())
        assertEquals(mapOf("big" to true), line.sent[1].fields)
        assertEquals(0, voice.heard.count { it.value == "cant_reach_server.wav" })
    }

    @Test fun `with a write stuck the car going closes the microphone all the same, and the link a second later`() {
        drive()
        sender.held = true
        wake()
        car(false)
        assertFalse(listener.running)
        assertNull(listener.open)
        pass(1000)
        assertTrue(line.stopped)
        sender.held = false
        pass()
        assertFalse("drive_pause" in line.types())
        car(true)
        connect()
        // The brain takes the link's end for a pause as well.
        assertEquals(listOf("away", "drive_resume", "echo_ready"), line.types())
    }

    @Test fun `a wake is sent on the drive's link, from where it was said`() {
        drive()
        wake()
        assertEquals(listOf("wake", "audio"), line.types())
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 4800, "recording" to "wake-1"), line.sent[0].fields)
        assertTrue(listener.fromWake)
        listener.open!!(ByteArray(3200))
        pass()
        assertEquals(listOf("wake", "audio", "audio"), line.types())
        // The drive's own service lets it hear and be heard.
        assertFalse(service)
        endTurn()
        // As does a tap, which begins as it is made.
        tap()
        assertFalse(listener.fromWake)
        assertNotNull(listener.open)
        assertEquals(0, ear.opened)
        assertFalse(service)
    }

    @Test fun `a wake during a call or a recording does nothing, and over a ring of the brain's is for the brain`() {
        drive()
        call(true)
        wake()
        call(false)
        assertEquals(0, wakes())
        brainRings()
        // As at a Pi, the ring is quiet at once, and what he says goes to the brain: "stop", or "snooze".
        wake()
        assertEquals(1, wakes())
        assertFalse(voice.heard.containsKey("71"))
        wake()
        assertEquals(1, wakes())
        endTurn()
        // Which has it over here as well, and its screen closes.
        val before = rang
        copy()
        assertNull(ringer.state.rings)
        assertTrue(rang > before)
    }

    @Test fun `a ring of the phone's own is stopped by a wake, and nothing is recorded`() {
        drive()
        copy(alarm(due = now + 2 * MINUTE))
        say("away_settled")
        lose()
        pass(2 * MINUTE)
        ringer.goneOff()
        pass(8000)
        assertEquals(RingState.ALARM, ringer.state)
        call(true)
        wake()
        call(false)
        assertTrue(ringer.ringing)
        val before = rang
        wake()
        assertFalse(ringer.ringing)
        // Its own screen closes with it.
        assertNull(ringer.state.rings)
        assertTrue(rang > before)
        pass(2000)
        assertNull(listener.open)
        assertEquals(0, voice.heard.size)
    }

    @Test fun `after a call it listens again by itself`() {
        drive()
        wake()
        brainReplies()
        voice.finish()
        call(true)
        assertNull(listener.open)
        wake()
        assertEquals(1, wakes())
        call(false)
        wake()
        assertEquals(2, wakes())
        assertNotNull(listener.open)
        assertEquals(1, listener.starts)
    }

    @Test fun `a wake with no link hurries it`() {
        drive()
        lose()
        val before = line.hurried
        wake()
        assertEquals(before + 1, line.hurried)
        pass(1000)
        connect()
        assertEquals(1, wakes())
        assertNotNull(listener.open)
    }

    @Test fun `a wake as the drive goes on to something else is nobody's`() {
        // Whichever of the two is first.
        for (first in listOf(true, false)) {
            make()
            drive()
            val before = line
            talks.held = true
            if (first) woken()
            switchboard.drive.car(false)
            pass()
            if (!first) woken()
            talks.held = false
            pass()
            assertFalse("wake" in before.types())
            assertEquals(0, voice.heard.size)
            due.clear()
            lines.clear()
            listener.running = false
        }
        make()
        drive()
        // The car was gone for a moment, and what heard this has been stopped since.
        talks.held = true
        switchboard.drive.car(false)
        pass()
        woken()
        switchboard.drive.car(true)
        pass()
        talks.held = false
        pass()
        connect()
        assertFalse("wake" in line.types())
        // With no drive there is none at all.
        endDrive()
        say("drive", "on" to false, "big" to false)
        front()
        connect()
        wake()
        assertEquals(0, wakes())
    }

    @Test fun `the link lasts until Nova has said that the drive is over, and no longer`() {
        drive()
        wake()
        voice.finish()
        val last = line
        endDrive()
        assertNull(listener.open)
        // What was being recorded is over before that.
        say("listen", "recording" to "listen-1", "open" to true)
        assertNull(ear.open)
        say("allow", "kind" to "announcement")
        say("play_stream", "id" to "20", "rate" to 22050, "kind" to "announcement")
        assertEquals(1, voice.heard.size)
        pass(7000)
        assertFalse(last.stopped)
        voice.finish()
        pass()
        say("drive", "on" to false, "big" to false)
        assertTrue(last.stopped)
        assertEquals(0, voice.heard.size)
        // It isn't kept for thirty seconds after that either.
        assertEquals(0, open.size)
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        pass(MINUTE)
        assertEquals(1 + 1, lines.size)
    }

    @Test fun `an end which the brain doesn't answer is said again on the next link of any kind`() {
        drive()
        front()
        endDrive()
        pass(4999)
        assertFalse(line.stopped)
        pass(1)
        assertTrue(lines[1].stopped)
        assertNull(line.how)
        connect()
        assertEquals(listOf("away", "drive_end", "echo_ready"), line.types())
        assertEquals(mapOf("aloud" to false), line.sent[1].fields)
        say("drive", "on" to false, "big" to false)
        network("mobile", 0)
        connect()
        assertEquals(listOf("away", "echo_ready"), line.types())
    }

    @Test fun `a tap while the drive is still said to be over is for the next link`() {
        drive()
        front()
        endDrive()
        val last = line
        last.sent.clear()
        tap()
        assertTrue(last.stopped)
        assertFalse("wake" in last.types())
        connect()
        assertEquals(1, ear.opened)
        assertEquals(1, wakes())
        pass(MINUTE)
        assertEquals(listOf(line), open)
    }

    @Test fun `the brain's word that a drive is over ends it, by an old connection's not`() {
        drive()
        val before = line
        before.lastWord = { before.say("drive", "on" to false, "big" to false) }
        network("mobile", 0)
        connect()
        assertEquals(Phase.CAR, switchboard.drive.phase)
        say("drive", "on" to false, "big" to false, "why" to "said")
        assertEquals(Phase.OFF, switchboard.drive.phase)
        assertFalse(listener.running)
        assertEquals(0, open.size)
    }

    @Test fun `a stop which runs out leaves a talk alone`() {
        drive()
        car(false)
        say("drive", "on" to true, "big" to false)
        front()
        connect()
        converse()
        assertEquals(1, ear.opened)
        // Said all the while.
        repeat(16 * 60) {
            hear()
            pass(1000)
        }
        assertEquals(Phase.OFF, switchboard.drive.phase)
        assertFalse(line.stopped)
        assertNotNull(ear.open)
        assertEquals(1, line.types().count { it == "drive_end" })
    }

    @Test fun `a challenge goes to whoever asks for the fingerprint, and the answer back`() {
        val asked = mutableListOf<Pair<String, (ByteArray) -> Unit>>()
        begin()
        switchboard.drive.onChallenge = { how, _, answer -> asked += how to answer }
        startDrive()
        connect()
        say("drive_challenge", "challenge" to "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=")
        assertEquals("car", asked.single().first)
        asked.single().second(byteArrayOf(1, 2, 3))
        pass()
        assertEquals("drive_start", line.types().last())
        assertEquals(mapOf("how" to "car", "signature" to "AQID"), line.sent.last().fields)
    }

    private fun driveState(stop: Int, confidence: Double) = say("state", "wake_confidence" to confidence, "app" to mapOf(
        "drive" to mapOf("car" to "00112233445566aa", "stop_minutes" to stop, "walk_minutes" to 60, "wake" to mapOf(
            "word" to "Hey Nova", "files" to listOf("melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx").map {
                mapOf("name" to it, "size" to 4, "sha256" to "1a".repeat(32))
            }))))

    @Test fun `what the brain says a drive needs is taken with no drive too, and its files asked for on each connection`() {
        val cars = mutableListOf<String>()
        begin()
        switchboard.onCar = { cars += it }
        driveState(stop = 1, confidence = 0.75)
        assertEquals(listOf("00112233445566aa"), cars)
        // What it is off a drive is a satellite's in a room, where something may be playing.
        assertEquals(USUAL_BAR, switchboard.bar)
        driveState(stop = 1, confidence = 0.75)
        assertEquals(1, line.types().count { it == "wake_file" })
        assertEquals(mapOf("name" to "melspectrogram.onnx", "from" to 0), line.sent.last().fields)
        startDrive()
        connect()
        driveState(stop = 1, confidence = 0.6)
        assertEquals(1, line.types().count { it == "wake_file" })
        assertEquals(0.6f, switchboard.bar)
        for (senseless in listOf(0.0, 1.0, -1.0)) driveState(stop = 1, confidence = senseless)
        assertEquals(0.6f, switchboard.bar)

        // Started again, and with no link, the app knows how long a stop may last.
        due.clear()
        lines.clear()
        listener.running = false
        load = { ACCOUNT }
        make()
        startDrive()
        car(false)
        pass(MINUTE - 1)
        assertEquals(Phase.STOPPED, switchboard.drive.phase)
        pass(1)
        assertEquals(Phase.OFF, switchboard.drive.phase)
        assertEquals(Parting.NONE, switchboard.drive.parting)
    }

    @Test fun `the screen and the service hear of each change of the drive`() {
        begin()
        val seen = mutableListOf<Triple<Phase, Boolean, Boolean>>()
        switchboard.onDrive = { seen += Triple(switchboard.drive.phase, switchboard.hearing, switchboard.holding) }
        startDrive()
        switchboard.hears(true)
        connect()
        endDrive()
        switchboard.hears(false)
        say("drive", "on" to false, "big" to false)
        assertEquals(listOf(Triple(Phase.CAR, false, true), Triple(Phase.CAR, true, true), Triple(Phase.OFF, true, true),
            Triple(Phase.OFF, false, true), Triple(Phase.OFF, false, false)), seen.distinct())
    }

    @Test fun `a ring is heard after the car has gone in the middle of a turn`() {
        drive()
        wake()
        // He has asked for a timer, and turns the engine off before Nova has answered.
        say("stop_listening")
        car(false)
        say("drive", "on" to true, "big" to false)
        voice.finish()
        front()
        connect()
        brainRings()
        assertEquals("alarm_sound.b.wav", voice.heard["71"])
    }

    @Test fun `the screen says what the drive waits for`() {
        begin()
        startDrive()
        connect()
        // The brain has yet to give the phone what it listens with.
        assertEquals(Look(Face.NO_LINK, "Can't listen yet"), switchboard.look)
        assertEquals(Waiting.FOR_FILES, switchboard.waiting)
        File(folder.root, "wake").mkdirs()
        for (name in listOf("melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx")) {
            File(folder.root, "wake/$name").writeText("a model")
        }
        switchboard.hears(true)
        pass()
        assertEquals(Look(Face.IDLE, "Say Hey Nova"), switchboard.look)
        wake()
        assertEquals("Listening", switchboard.look.words)
        endTurn()
        voice.finish()
        pass()
        assertEquals("Say Hey Nova", switchboard.look.words)

        // A microphone takes a moment to begin, and may fail for one.
        switchboard.hears(false)
        pass(2900)
        assertEquals("Say Hey Nova", switchboard.look.words)
        pass(300)
        assertEquals(Look(Face.NO_LINK, "Not hearing anything"), switchboard.look)
        assertEquals(Waiting.TO_HEAR, switchboard.waiting)
        call(true)
        assertEquals("You're on a call", switchboard.look.words)
        // The notification says the same.
        assertEquals(Waiting.IN_CALL, switchboard.waiting)
        call(false)
        switchboard.hears(true)
        pass()
        assertEquals("Say Hey Nova", switchboard.look.words)

        // Muted at the brain, it leaves "Hey Nova" alone, and he is to know.
        say("state", "muted" to true)
        assertEquals(Look(Face.NO_LINK, "Muted"), switchboard.look)
        assertEquals(Waiting.MUTED, switchboard.waiting)
        wake()
        assertEquals("Muted", switchboard.look.words)
        say("state", "muted" to false)
        assertEquals(Look(Face.IDLE, "Say Hey Nova"), switchboard.look)

        lose()
        assertEquals(Look(Face.NO_LINK, "Can't reach Nova"), switchboard.look)
        car(false)
        assertEquals(Look(Face.NO_LINK, "Waiting for the car"), switchboard.look)
        car(true)
        connect()
        assertEquals("Say Hey Nova", switchboard.look.words)
        endDrive()
        say("drive", "on" to false, "big" to false)
        front()
        connect()
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        assertNull(switchboard.waiting)
        startDrive(carHere = false)
        connect()
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
    }

    @Test fun `a car which comes with the microphone never beginning is said to be deaf`() {
        begin()
        File(folder.root, "wake").mkdirs()
        for (name in listOf("melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx")) {
            File(folder.root, "wake/$name").writeText("a model")
        }
        startDrive(carHere = false)
        pass(MINUTE)
        assertEquals("Tap to talk", switchboard.look.words)
        car(true)
        connect()
        assertEquals("Say Hey Nova", switchboard.look.words)
        pass(3200)
        assertEquals("Not hearing anything", switchboard.look.words)
    }

    // On a walk

    /** The phone is in the user's pocket on a walk, with his headphones on. */
    private fun walk() {
        begin()
        headset.there = true
        switchboard.drive.headset(true)
        startDrive(carHere = false)
        connect()
        front(false)
        line.sent.clear()
        log.clear()
    }

    private fun press() {
        switchboard.pressed()
        pass()
    }

    @Test fun `on a walk a press is a tap, heard by the headphones`() {
        walk()
        press()
        assertEquals(listOf("headset taken", "ear opens"), log)
        assertNull(ear.open)
        assertTrue(switchboard.onHeadset)
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 0, "recording" to "wake-1", "pressed" to true),
            line.sent.single { it.type == "wake" }.fields)
        headsetsEar.open!!(ByteArray(3200))
        pass()
        assertEquals("audio", line.types().last())
        // A tap on the orb goes on with the same.
        tap()
        assertEquals("audio_end", line.types().last())
        assertFalse(headset.taken)
        assertFalse(switchboard.onHeadset)
        // They may look as if they were gone, for a moment longer.
        assertTrue(switchboard.headsetHeld)
        pass(1000)
        assertFalse(switchboard.headsetHeld)
        tap()
        assertTrue(headset.taken)
        assertEquals(0, ear.opened)
        // The service of the walk is there already.
        assertFalse(service)
    }

    @Test fun `a press with no walk and no car is nothing to Talk`() {
        begin()
        headset.there = true
        press()
        startDrive()
        connect()
        car(false)
        line.sent.clear()
        log.clear()
        press()
        assertEquals(emptyList<String>(), log)
        assertEquals(0, wakes())
        assertEquals(0, ear.opened + headsetsEar.opened)
    }

    @Test fun `in the car a press is a wake, from now on`() {
        drive()
        headset.there = true
        press()
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 0, "recording" to "wake-1", "pressed" to true),
            line.sent.single { it.type == "wake" }.fields)
        assertNotNull(listener.open)
        assertFalse(listener.fromWake)
        assertEquals("wake", line.types().last())
        // It ends no recording, does nothing in a call, and stops what the phone rings by itself.
        press()
        assertNotNull(listener.open)
        call(true)
        press()
        call(false)
        assertEquals(1, wakes())
        assertFalse("headset taken" in log)
    }

    @Test fun `on a walk a press stops what rings, and nothing is recorded`() {
        walk()
        brainRings()
        press()
        assertEquals(RingState.TELLING, ringer.state)
        assertEquals(0, wakes())
        assertEquals(emptyList<String>(), log)
    }

    @Test fun `with the headphones taken a press stops what the phone rings by itself, and the talk goes on`() {
        walk()
        copy(alarm(due = now + 2 * MINUTE))
        say("away_settled")
        lose()
        pass(2 * MINUTE)
        ringer.goneOff()
        pass(8000)
        connect()
        say("conversation", "on" to true)
        say("listen", "recording" to "listen-1", "open" to true)
        assertTrue(headset.taken)
        assertTrue("${ringer.state}", ringer.ringing)
        val spoke = spoken()
        line.sent.clear()
        headset.here = false
        headset.onChanged()
        pass(1000)
        assertFalse(ringer.ringing)
        assertFalse("audio_end" in line.types())
        assertTrue(headset.taken)
        assertEquals(emptyList<Boolean>(), spoke)
    }

    @Test fun `a press in a call on a walk does nothing`() {
        walk()
        call(true)
        press()
        assertEquals(emptyList<String>(), log)
        assertEquals(emptyList<String>(), line.types())
    }

    @Test fun `the car which joins a walk has the headphones let go before it listens`() {
        walk()
        press()
        say("conversation", "on" to true)
        log.clear()
        car(true)
        assertEquals(listOf("headset let go", "listening starts"), log.filter { it != "link stops" })
        assertNull(headsetsEar.open)
    }

    @Test fun `the headphones are let go as the walk ends, by whichever way`() {
        for (end in listOf({ switchboard.drive.end() }, { switchboard.drive.headset(false) }, { say("drive", "on" to false, "big" to false) })) {
            for (slow in listOf(true, false)) {
                begin()
                headset.there = true
                headset.slow = slow
                switchboard.drive.headset(true)
                startDrive(carHere = false)
                connect()
                press()
                say("conversation", "on" to true)
                assertTrue(headset.taken)
                end()
                pass()
                assertEquals(Phase.OFF, switchboard.drive.phase)
                assertFalse(headset.taken)
                assertNull(headsetsEar.open)
                pass(MINUTE)
                assertFalse(switchboard.headsetHeld)
                assertNull(ear.open)
                // The brain hears of the end on the next link, or it would take the next walk for the last.
                connect()
                say("drive", "on" to false, "big" to false)
            }
        }
    }

    @Test fun `once the headphones are back to music it is asked whether they are still there`() {
        walk()
        press()
        var asked = 0
        switchboard.onDrive = { if (!switchboard.headsetHeld) asked++ }
        press()
        assertEquals(0, asked)
        pass(1000)
        assertTrue(asked > 0)
    }

    @Test fun `on a walk the screen says to press, for as long as headphones are on`() {
        begin()
        startDrive(carHere = false)
        connect()
        assertEquals(Look(Face.IDLE, "Tap to talk"), switchboard.look)
        switchboard.drive.headset(true)
        pass()
        assertEquals(Look(Face.IDLE, "Press your headphones to talk"), switchboard.look)
        lose()
        assertEquals("Can't reach Nova", switchboard.look.words)
        connect()
        car(true)
        assertFalse("Press" in switchboard.look.words)
        endDrive()
        say("drive", "on" to false, "big" to false)
        assertEquals("Tap to talk", switchboard.look.words)
    }

    @Test fun `the paired devices go out on each connection, and none is told of without one`() {
        assertFalse(switchboard.tellPaired(ByteArray(2)))
        switchboard.onConnected = { assertTrue(switchboard.tellPaired(ByteArray(2))) }
        begin()
        // The brain hangs up on whoever says anything before the first.
        assertEquals(listOf("away", "bluetooth", "echo_ready"), line.types())
        repeat(3) { driveState(stop = 1, confidence = 0.75) }
        assertEquals(1, line.types().count { it == "bluetooth" })
        lose()
        connect()
        assertEquals(1, line.types().takeLast(3).count { it == "bluetooth" })
    }

    @Test fun `the driving screen hears of the link, and the service that there is a drive before there is one`() {
        begin()
        startDrive()
        val links = mutableListOf<Boolean>()
        switchboard.onDrive = { links += switchboard.linked }
        connect()
        lose()
        assertEquals(listOf(true, false), links.distinct())
        endDrive()
        assertFalse(switchboard.holding)
        switchboard.drive.start(carHere = true)
        assertTrue(switchboard.holding)
        pass()
        assertTrue(switchboard.holding)
    }

    @Test fun `a ring comes from the car alone on a drive in it, until nobody stops it`() {
        assertFalse(switchboard.ringsInCar)
        drive()
        assertTrue(switchboard.ringsInCar)
        brainRings()
        assertTrue(switchboard.ringsInCar)
        pass(30_000)
        // The car may be on its radio, so the next round is the phone's own speaker's as well.
        assertFalse(switchboard.ringsInCar)
        copy()
        assertTrue(switchboard.ringsInCar)
        car(false)
        assertFalse(switchboard.ringsInCar)
    }

    @Test fun `what the brain asks of journeys is passed on, and the answer goes to whoever asked`() {
        begin()
        val asked = mutableListOf<Pair<Message, (String, Map<String, Any?>) -> Unit>>()
        switchboard.onJourney = { message, answer -> asked += message to answer }
        say("where", "id" to "where-1", "name" to true)
        say("open_journey", "id" to "journey-2", "app" to "maps", "name" to "Work", "mode" to "walking")
        say("quiet", "on" to true)
        assertEquals(listOf("where", "open_journey"), asked.map { it.first.type })
        val (question, answer) = asked.first()
        assertEquals("where-1", question.fields.getString("id"))
        answer("here", mapOf("id" to "where-1", "problem" to "none"))
        pass()
        assertEquals(mapOf("id" to "where-1", "problem" to "none"), line.sent.last { it.type == "here" }.fields)
        // On another connection the question is no longer asked, and where he is goes to nobody.
        lose()
        connect()
        answer("here", mapOf("id" to "where-1", "problem" to "none"))
        pass()
        assertEquals(1, line.types().count { it == "here" })
    }

    @Test fun `a number to call is passed on, and what came of it goes to whoever asked`() {
        begin()
        val asked = mutableListOf<Pair<Message, (String, Map<String, Any?>) -> Unit>>()
        switchboard.onCall = { message, answer -> asked += message to answer }
        say("call", "id" to "call-1", "number" to "01914980123")
        say("quiet", "on" to true)
        val (question, answer) = asked.single()
        assertEquals("01914980123", question.fields.getString("number"))
        answer("call_done", mapOf("id" to "call-1", "did" to "calling"))
        pass()
        assertEquals(mapOf("id" to "call-1", "did" to "calling"), line.sent.last { it.type == "call_done" }.fields)
    }

    @Test fun `what the brain says of the music is passed on, its answer goes to whoever asked, and the loss of the link is said`() {
        begin()
        val asked = mutableListOf<Pair<Message, (String, Map<String, Any?>) -> Unit>>()
        var lost = 0
        switchboard.onPlayer = { message, answer -> asked += message to answer }
        switchboard.onLost = { lost++ }
        say("player_ask", "id" to "player-1")
        say("player_do", "id" to "player-2", "do" to "pause")
        say("quiet", "on" to true)
        assertEquals(listOf("player_ask", "player_do"), asked.map { it.first.type })
        val (_, answer) = asked.first()
        answer("player", mapOf("access" to false))
        pass()
        assertEquals(mapOf<String, Any?>("access" to false), line.sent.last { it.type == "player" }.fields)
        assertEquals(0, lost)
        lose()
        assertTrue(lost > 0)
        connect()
        // What plays goes to nobody who hasn't asked.
        answer("player", mapOf("access" to false))
        pass()
        assertEquals(1, line.types().count { it == "player" })
        lost = 0
        // Nor is there a word of it once the app has been left.
        front(false)
        pass(AFTER)
        assertTrue(lost > 0)
    }

    /** Each time he was said to speak to Nova, and whether he only began to. */
    private fun spoken() = mutableListOf<Boolean>().also { heard -> switchboard.onSpeaks = { heard += it } }

    @Test fun `a tap and a wake word say that he begins to speak to Nova, and what isn't for her doesn't`() {
        begin()
        val spoke = spoken()
        say("quiet", "on" to true)
        say("quiet", "on" to false)
        assertEquals(emptyList<Boolean>(), spoke)
        tap()
        assertEquals(listOf(true), spoke)
        // That is the end of what he says, which may be a yes to what the brain does next.
        tap()
        assertEquals(listOf(true, false), spoke)
        quit()
        drive()
        spoke.clear()
        wake()
        assertEquals(listOf(true), spoke)
    }

    @Test fun `a tap or a press which only stops a ring isn't him speaking`() {
        begin()
        val spoke = spoken()
        brainRings()
        tap()
        assertEquals(RingState.TELLING, ringer.state)
        assertEquals(emptyList<Boolean>(), spoke)
    }

    @Test fun `a press while the headphones are taken says it as well`() {
        walk()
        val spoke = spoken()
        fun hangsUp() {
            headset.here = false
            headset.onChanged()
            pass(1000)
        }
        say("conversation", "on" to true)
        say("listen", "recording" to "listen-1", "open" to true)
        say("play_stream", "id" to "1", "rate" to 22050, "kind" to "reply")
        // Over a reply it is the start of what he says, and in his own turn the end of it.
        hangsUp()
        assertEquals(listOf(true), spoke)
        say("stop", "kinds" to listOf("reply"))
        assertTrue(headset.taken)
        hangsUp()
        assertEquals(listOf(true, false), spoke)
    }

    @Test fun `the wake word says it though a conversation hears him already, and not while it is to be left alone`() {
        drive()
        say("conversation", "on" to true)
        say("listen", "recording" to "listen-1", "open" to true)
        val spoke = spoken()
        wake()
        assertEquals(listOf(true), spoke)
        assertEquals(0, wakes())
        say("quiet", "on" to true)
        wake()
        say("quiet", "on" to false)
        pass(1000)
        say("state", "muted" to true)
        wake()
        assertEquals(listOf(true), spoke)
    }

    // What the glow over other apps is to show

    private val glows = mutableListOf<Face?>()

    /** Keeps each change of it, and not what is only said again. */
    private fun watchGlow() {
        switchboard.onGlow = {
            assertSame(talks, on)
            if (glows.isEmpty() || glows.last() != it) glows += it
        }
    }

    /** What it was told since the last time this was asked, beginning with what it was then. */
    private fun assertGlows(vararg faces: Face?) {
        assertEquals(faces.toList(), glows)
        glows.retainAll { false }
        glows += faces.last()
    }

    /** One request and its answer, from when she begins to listen. */
    private fun assertGlowsForATurn(begins: () -> Unit) {
        watchGlow()
        begins()
        assertGlows(Face.LISTENING)
        say("stop_listening")
        assertGlows(Face.LISTENING, Face.THINKING)
        brainReplies()
        assertGlows(Face.THINKING, Face.SPEAKING)
        // Whether there is more to come is for the brain to say.
        voice.finish()
        pass(1000)
        assertGlows(Face.SPEAKING)
        say("allow", "kind" to "reply")
        assertGlows(Face.SPEAKING, null)
    }

    @Test fun `the glow goes with a talk from the tap to the end of the turn`() {
        begin()
        assertGlowsForATurn { tap() }
    }

    @Test fun `so it does from the wake word on a drive`() {
        drive()
        assertGlowsForATurn { wake() }
    }

    @Test fun `it stays between the turns of a conversation, and shows that she speaks over an open microphone`() {
        begin()
        watchGlow()
        converse()
        assertGlows(Face.LISTENING)
        brainReplies()
        // On her own screen the orb goes on listening then, as it always has.
        assertEquals(Face.LISTENING, switchboard.look.face)
        assertGlows(Face.LISTENING, Face.SPEAKING)
        voice.finish()
        pass()
        assertGlows(Face.SPEAKING, Face.LISTENING)
        say("stop_listening")
        say("allow", "kind" to "reply")
        assertGlows(Face.LISTENING, Face.THINKING, Face.LISTENING)
        say("conversation", "on" to false)
        say("allow", "kind" to "reply")
        assertGlows(Face.LISTENING, null)
    }

    @Test fun `it shows that she speaks for an announcement and the article too, and nothing for a chime`() {
        begin()
        watchGlow()
        brainPlays()
        assertTrue(glows.all { it == null })
        voice.finish()
        pass()
        glows.clear()
        say("play_stream", "id" to "15", "rate" to 22050, "channels" to 1, "volume" to 0.5, "kind" to "announcement", "ring" to false, "paused" to false)
        assertGlows(Face.SPEAKING)
        voice.finish()
        pass()
        assertGlows(Face.SPEAKING, null)
    }

    @Test fun `without a link, in a call, in a stop and after Stop there is none`() {
        drive()
        watchGlow()
        // The link is lost while she listens. That she can't be reached is said with no glow.
        wake()
        assertGlows(Face.LISTENING)
        lose()
        assertGlows(Face.LISTENING, null)
        voice.finish()
        connect()
        // A call in the middle of what she thinks about.
        wake()
        say("stop_listening")
        assertGlows(null, Face.LISTENING, Face.THINKING)
        call(true)
        assertGlows(Face.THINKING, null)
        call(false)
        say("allow", "kind" to "reply")
        glows.clear()
        // The user's stop, over her answer.
        brainReplies()
        assertGlows(Face.SPEAKING)
        quit()
        assertEquals(null, glows.last())
        connect()
        // The car goes, and in the stop he talks to her in the app.
        car(false)
        say("drive", "on" to true, "big" to false)
        front()
        connect()
        glows.clear()
        tap()
        assertEquals(Face.LISTENING, switchboard.look.face)
        assertTrue(glows.all { it == null })
    }

    @Test fun `what it shows is only said again while she hears or speaks`() {
        begin()
        val said = mutableListOf<Face?>()
        switchboard.onGlow = { said += it }
        fun again(): List<Face?> {
            said.clear()
            switchboard.askGlow()
            pass()
            return said.toList()
        }
        assertEquals(emptyList<Face?>(), again())
        tap()
        assertEquals(listOf(Face.LISTENING), again())
        say("stop_listening")
        assertEquals(emptyList<Face?>(), again())
        brainReplies()
        assertEquals(listOf(Face.SPEAKING), again())
        voice.finish()
        pass()
        assertEquals("Nothing is heard of her any more", emptyList<Face?>(), again())
    }

    @Test fun `a tap on the orb over another app stops her while she speaks, and else opens her screen`() {
        begin()
        var opened = 0
        fun tapOver() {
            switchboard.tapOver { opened++ }
            pass()
        }
        tap()
        tapOver()
        assertEquals(1, opened)
        assertEquals("The recording goes on", Face.LISTENING, switchboard.look.face)
        say("stop_listening")
        tapOver()
        assertEquals(2, opened)
        brainReplies()
        tapOver()
        assertEquals(2, opened)
        assertEquals(Face.LISTENING, switchboard.look.face)
        assertFalse(voice.heard.containsValue("Nova's voice"))
        assertEquals(2, ear.opened)
        // Over a conversation's reply it cuts in, and the recording is the same.
        quit()
        connect()
        converse()
        val before = ear.opened
        brainReplies()
        tapOver()
        assertTrue("cut_in" in line.types())
        assertEquals(before, ear.opened)
        assertEquals(2, opened)
    }

    @Test fun `a tap just as she has finished speaking has her listen, and opens nothing over the map`() {
        begin()
        var opened = 0
        fun tapOver() {
            switchboard.tapOver { opened++ }
            pass()
        }
        tap()
        say("stop_listening")
        brainReplies()
        // The brain has yet to end the turn, and the glow still has her speak.
        voice.finish()
        pass()
        tapOver()
        assertEquals(0, opened)
        assertEquals(2, ear.opened)
        assertEquals(Face.LISTENING, switchboard.look.face)
        // Once the turn is over the glow is on its way out, or the tap was on its way as it ended.
        say("stop_listening")
        say("allow", "kind" to "reply")
        tapOver()
        assertEquals(0, opened)
        assertEquals(2, ear.opened)
        // So it is with one which was on its way as the link was lost.
        tap()
        lose()
        tapOver()
        assertEquals(0, opened)
        assertEquals(3, ear.opened)
        assertNull(ear.open)
    }

    @Test fun `in a conversation a tap meant to stop her opens nothing for a second after her last word`() {
        begin()
        var opened = 0
        fun tapOver() {
            switchboard.tapOver { opened++ }
            pass()
        }
        converse()
        brainReplies()
        voice.finish()
        pass(500)
        // The microphone has been open all along, so the glow has her listen from her last word on.
        val before = line.sent.size
        tapOver()
        assertEquals("It would open Nova over the map", 0, opened)
        assertEquals("She listens on", Face.LISTENING, switchboard.look.face)
        assertNotNull(ear.open)
        assertEquals("The brain hears nothing of it", before, line.sent.size)
        pass(1000)
        tapOver()
        assertEquals("He means her screen by then", 1, opened)
        // What she says next within that second is stopped by a tap as ever.
        brainReplies()
        voice.finish()
        pass(300)
        brainReplies()
        assertFalse("cut_in" in line.types())
        tapOver()
        assertEquals(1, opened)
        assertTrue("cut_in" in line.types())
        assertFalse(voice.heard.containsValue("Nova's voice"))
        // One tap too many, straight after that, is no wish for her screen either.
        tapOver()
        assertEquals(1, opened)
        assertNotNull(ear.open)
    }
}
