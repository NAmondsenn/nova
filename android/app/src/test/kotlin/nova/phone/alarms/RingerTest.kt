package nova.phone.alarms

import nova.phone.link.Message
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

/** When the first alarm of each test comes due, in milliseconds. */
private const val NOW = 1_798_135_200_000L

private const val MINUTE = 60_000L

/**
 * Each test plays the brain, the user and the phone, on pretend clocks. The phone's alarm and its
 * service are here as RingService.kt has them: the alarm starts the service, which tells the Ringer
 * and lasts until that has nothing left to do. An app which is gone stays gone until something would
 * start it on a phone.
 */
class RingerTest {
    @get:Rule val folder = TemporaryFolder()

    // The phone's own clock, which can be changed, and the one which only ever goes on.
    private var now = NOW - MINUTE
    private var running = 5 * MINUTE

    private class Due(val at: Long, val what: () -> Unit)

    private val due = mutableListOf<Due>()

    private class PretendMouth : Mouth {
        // What is heard now: each sound's name and how loud it is.
        val heard = linkedMapOf<String, Pair<String, Float>>()
        var started = 0

        // Sounds the app hasn't got, and whether each ends as soon as it has begun.
        var missing = setOf<String>()
        var broken = false

        override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

        override fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean {
            assertTrue(rings)
            started++
            if (name in missing) return false
            if (broken) onEnded(id, false, 0) else heard[id] = name to volume
            return true
        }

        override fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean) = error("Not for a ring")
        override fun add(id: String, pcm: ByteArray) = error("Not for a ring")
        override fun end(id: String) = error("Not for a ring")

        override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) {
            heard[id] = heard.getValue(id).first to volume!!
        }

        override fun stop(id: String) {
            heard -= id
            onEnded(id, true, 0)
        }

        /** Everything which is heard has been played to its end. */
        fun finish() {
            for (id in heard.keys.toList()) {
                heard -= id
                onEnded(id, false, 48_000)
            }
        }
    }

    private class PretendRoom : Room {
        override var inCall = false
        override val headphones = false
        override var onChanged: () -> Unit = {}
        override var onInterrupted: (Boolean) -> Unit = {}
        override var onTaken: () -> Unit = {}
        var quiet = false
        var asked = 0
        var buzzes = 0
        var buzzing = false
        var rings = false

        override fun quietOthers() {
            quiet = true
            asked++
        }

        override fun letOthersPlay() {
            quiet = false
        }

        override fun buzz(): Boolean {
            if (!rings) buzzes++
            buzzing = !rings
            return !rings
        }

        override fun endBuzz() {
            assertTrue("There is one to end", buzzing)
            buzzing = false
        }
    }

    private var mouth = PretendMouth()
    private val room = PretendRoom()

    // What the phone's alarm is set for, how often it has gone off, and whether the service runs. Android
    // only leaves the app alone while that is in the foreground, which it leaves once one is dismissed.
    private var alarm: Long? = null
    private var woken = 0
    private var service = false
    private var foreground = false

    private var linked = false
    private var asked = 0

    // What the brain was told on the link there was, and whether that takes anything.
    private val told = mutableListOf<Report>()
    private var takes = true

    // How often Talk was told to stop what the brain rings.
    private var hushed = 0
    private val missed = mutableListOf<String>()
    private val busy = mutableListOf<Boolean>()

    private lateinit var ringer: Ringer

    // Whether Android has ended the app.
    private var gone = false

    @Before fun begin() {
        ringer = start()
    }

    private fun start(): Ringer {
        val new = Ringer(AlarmCopy(File(folder.root, "alarms.json")) { now }, mouth, room, { now }, { running },
            later = { wait, what -> due += Due(running + wait, what) }, wakeAt = { alarm = it },
            linked = { linked }, tell = {
                // Whoever has the link may wait for a call of its own to the Ringer to be over.
                assertFalse(Thread.holdsLock(ringer))
                linked && takes && told.add(it)
            }, wantLink = {
                assertFalse(Thread.holdsLock(ringer))
                asked++
            }, hushBrain = { hushed++ }, onMissed = { missed += it.id })
        new.onChanged = {
            if (new.state <= RingState.TELLING) foreground = false
            if (new.state == RingState.NOTHING) service = false
        }
        new.onBusy = { busy += it }
        return new
    }

    /** The app is gone from one moment to the next, and only the phone's alarm brings it back, in [pass]. */
    private fun kill() {
        due.clear()
        service = false
        foreground = false
        mouth = PretendMouth()
        room.quiet = false
        linked = false
        gone = true
    }

    /** What NovaApp does as the app starts. */
    private fun open() {
        gone = false
        ringer = start()
        ringer.set()
    }

    /**
     * The app is gone for a while. Then its service or an alarm starts it again, or the phone does
     * which was off meanwhile, but nothing would unless it had left one of the first two.
     */
    private fun restart(after: Long = 0) {
        assertTrue("Nothing would ever start the app again", service || alarm != null)
        kill()
        now += after
        running += after
        open()
        pass()
    }

    private fun pass(milliseconds: Long = 0) {
        val until = running + milliseconds
        val before = woken
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at }
            val rings = alarm?.let { maxOf(running, running + it - now) }?.takeIf { it <= until }
            val at = listOfNotNull(next?.at, rings).minOrNull() ?: break
            now += at - running
            running = at
            if (rings == at) {
                alarm = null
                woken++
                assertTrue("The phone's alarm goes off again and again", woken - before < 20)
                if (gone) {
                    open()
                    continue
                }
                service = true
                foreground = true
                ringer.goneOff()
                if (ringer.state == RingState.NOTHING) service = false
            } else {
                due -= next!!
                next.what()
            }
        }
        now += until - running
        running = until
        if (gone) return
        assertEquals("The service runs just as long as there is something to do", ringer.state != RingState.NOTHING, service)
        if (ringer.state > RingState.TELLING) assertTrue("Android may end the app at any moment", foreground)
        assertEquals("Other apps are quiet just as long as it is heard", ringer.ringing && !room.inCall, room.quiet)
        assertEquals("What rings is on the screen with its Stop just as long as a tap would stop it",
            ringer.ringsHere, ringer.state.rings != null)
    }

    private fun heard() = mouth.heard.values.map { it.first }

    /** The brain sends a message. Gives whether Talk is to refuse it. */
    private fun take(type: String, vararg fields: Pair<String, Any?>): Boolean {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        return ringer.take(Message(type, json)).also { pass() }
    }

    private fun entry(id: String = "alarm-1@1", due: Long = NOW, kind: String = "alarm", sound: String = "alarm_sound.b.wav") =
        mapOf("id" to id, "due" to due / 1000.0, "kind" to kind, "sound" to sound)

    private fun timer(id: String = "timer-2@1", due: Long = NOW) = entry(id, due, "timer", "timer_beep.wav")

    private fun copy(vararg entries: Map<String, Any?>) = take("alarms", "entries" to entries.toList())

    private fun connect(): Report {
        linked = true
        return ringer.connected().also { pass() }
    }

    /** The brain has been reached, and has saved what it was told, as it soon has. */
    private fun arrive() {
        connect()
        take("away_settled")
    }

    private fun lose() {
        linked = false
        ringer.lost()
        pass()
    }

    private fun brainPlays(name: String = "alarm_sound.b.wav", kind: String = "announcement") =
        take("play_sound", "id" to "71", "name" to name, "volume" to 1.0, "kind" to kind, "start" to 0, "length" to 3)

    /** The brain says what has come due, which follows its sound. */
    private fun brainSays() =
        take("play_stream", "id" to "72", "rate" to 22050, "channels" to 1, "volume" to 1.0, "kind" to "announcement", "paused" to false)

    private fun dismiss() {
        ringer.dismiss()
        pass()
    }

    private fun call(on: Boolean) {
        room.inCall = on
        pass(500)
    }

    private fun snooze() {
        ringer.snooze()
        pass()
    }

    private fun report(
        rang: List<String> = emptyList(), dismissed: List<String> = emptyList(), ringing: List<String> = emptyList(),
        snoozed: Map<String, Long> = emptyMap(),
    ) = Report(rang.toSet(), dismissed.toSet(), ringing.toSet(), snoozed)

    /** The brain sent these a while ago, and the app has been closed since. */
    private fun left(vararg entries: Map<String, Any?>) {
        arrive()
        take("state", "volumes" to mapOf("general" to 0.6, "alarm" to 0.8, "music" to 0.4), "muted" to false)
        copy(*entries)
        lose()
        asked = 0
    }

    /** The brain rings what is here, and all the while the app is kept going and would be found again. */
    private fun brainRings(state: RingState = RingState.BRAINS_ALARM) {
        assertEquals(state, ringer.state)
        assertEquals(emptyList<String>(), heard())
        assertFalse(ringer.ringing)
        assertTrue("The phone's alarm is a minute ahead at most", alarm!! in now + 1..now + MINUTE)
    }

    // With no link

    @Test fun `with no link it asks for one, waits four seconds, then rings until it is dismissed`() {
        left(entry())
        assertEquals(NOW, alarm)
        pass(MINUTE - 1)
        assertFalse(service)
        pass(1)
        assertEquals(1, asked)
        pass(3999)
        assertEquals(emptyList<String>(), heard())
        assertEquals(RingState.WAITING, ringer.state)
        assertFalse(ringer.ringing)
        assertFalse(ringer.ringsHere)
        pass(1)
        // Its own sound, at the volume the brain last said.
        assertEquals(listOf("alarm_sound.b.wav" to 0.8f), mouth.heard.values.toList())
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals("Alarm", ringer.state.rings)
        assertTrue(ringer.ringing)
        assertTrue(ringer.ringsHere)
        // Round and round.
        repeat(3) {
            mouth.finish()
            pass(500)
            assertEquals(listOf("alarm_sound.b.wav"), heard())
        }
        dismiss()
        assertEquals(emptyList<String>(), heard())
        assertFalse(ringer.ringing)
        pass(20 * MINUTE)
        assertEquals(4, mouth.started)
        assertNull(alarm)
        assertFalse(service)
    }

    @Test fun `the alarm of an app which was closed since is read from the file`() {
        left(entry())
        restart(after = MINUTE)
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav" to 0.8f), mouth.heard.values.toList())
    }

    @Test fun `it is as loud as can be until the brain has said`() {
        connect()
        copy(timer())
        lose()
        pass(MINUTE + 4000)
        assertEquals(listOf("timer_beep.wav" to 1f), mouth.heard.values.toList())
        assertEquals(RingState.TIMER, ringer.state)
        assertEquals("Timer", ringer.state.rings)
        // A change is heard at once, as he may be looking for the volume that very moment.
        connect()
        take("state", "volumes" to mapOf("alarm" to 0.3))
        pass(500)
        assertEquals(listOf("timer_beep.wav" to 0.3f), mouth.heard.values.toList())
        // One which makes no sense changes nothing.
        for (volumes in listOf(null, 7, emptyMap<String, Any>(), mapOf("alarm" to "loud"))) take("state", "volumes" to volumes)
        take("state")
        pass(500)
        assertEquals(listOf("timer_beep.wav" to 0.3f), mouth.heard.values.toList())
    }

    @Test fun `a brain which answers in time rings it itself`() {
        left(timer())
        pass(MINUTE + 1000)
        assertEquals(report(ringing = listOf("timer-2@1")), connect())
        copy(timer(due = NOW + 200))
        copy(timer(due = NOW + 200))
        assertEquals(RingState.WAITING, ringer.state)
        take("away_settled")
        // Its round had begun with nobody to hear it, and the next is up to three seconds later.
        brainRings(RingState.BRAINS_TIMER)
        pass(3500)
        brainPlays("timer_beep.wav")
        pass(5 * MINUTE)
        brainRings(RingState.BRAINS_TIMER)
        copy()
        assertFalse(service)
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertNull(alarm)
    }

    @Test fun `one cancelled elsewhere while the app was closed never rings`() {
        left(entry())
        pass(MINUTE + 1000)
        connect()
        copy()
        take("away_settled")
        assertFalse(service)
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertNull(alarm)
    }

    @Test fun `one the brain only knows it missed still rings if the brain is lost before it has heard of it`() {
        left(entry())
        pass(MINUTE + 1000)
        // It was off as this came due, so its first copy is without it, just like one which was cancelled.
        connect()
        copy()
        pass(500)
        lose()
        pass(3500)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1")), connect())
    }

    @Test fun `a brain which answers and doesn't ring it leaves it to the phone, eight seconds after its time at most`() {
        left(entry())
        pass(MINUTE + 3000)
        // On a bad signal the link comes and goes, which mustn't put the ring off for ever.
        repeat(4) {
            connect()
            copy(entry(due = NOW + 200))
            pass(1000)
            lose()
        }
        assertEquals(emptyList<String>(), heard())
        connect()
        pass(1000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    // With a link

    @Test fun `with a link the brain rings it, and the phone never does`() {
        left(entry())
        arrive()
        copy(entry())
        pass(MINUTE + 300)
        assertTrue(service)
        brainPlays()
        brainRings()
        // For a tap, which stops it unless it is for Talk.
        assertTrue(ringer.ringsHere)
        // Each round of it, with the minutes of silence between, and however long it goes on.
        repeat(20) {
            pass(MINUTE)
            brainRings()
            brainPlays()
        }
        // Dismissed, or over.
        copy()
        assertFalse(service)
        assertNull(alarm)
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertEquals(0, asked)
        assertEquals(emptyList<String>(), missed)
        assertEquals(report(), connect())
    }

    @Test fun `the link is wanted for as long as there is anything to do`() {
        left(entry())
        assertEquals(emptyList<Boolean>(), busy)
        arrive()
        pass(MINUTE + 300)
        assertEquals(listOf(true), busy)
        brainPlays()
        pass(3 * MINUTE)
        lose()
        pass(MINUTE)
        dismiss()
        assertEquals(listOf(true), busy)
        pass(9000)
        assertEquals(listOf(true, false), busy)
    }

    @Test fun `a dead link rings it four seconds late`() {
        left(entry(), timer(due = NOW + 5 * MINUTE))
        connect()
        pass(MINUTE + 3999)
        assertEquals(emptyList<String>(), heard())
        pass(1)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        dismiss()
        assertEquals(NOW + 5 * MINUTE, alarm)
    }

    @Test fun `only the ring's own sound, played as the brain plays a ring, is the brain ringing it`() {
        left(entry())
        connect()
        // Well before its time, it is another which rings.
        brainPlays()
        pass(MINUTE)
        brainPlays("timer_beep.wav")
        brainPlays(kind = "reply")
        for (name in listOf(null, 7)) take("play_sound", "id" to "1", "name" to name, "kind" to "announcement")
        take("play_sound")
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `a brain whose clock is a second ahead is heard ringing before its time here`() {
        left(entry())
        connect()
        pass(MINUTE - 1000)
        brainPlays()
        brainRings()
        pass(9 * MINUTE)
        brainRings()
        assertEquals(0, mouth.started)
    }

    @Test fun `in a conversation the brain keeps a ring back for a gap, and the phone leaves it be`() {
        left(entry())
        arrive()
        pass(MINUTE + 200)
        // It is ringing, as the brain sees it, and it says so before the user has heard anything.
        copy(entry(due = NOW + 100))
        brainRings()
        pass(MINUTE)
        brainRings()
        assertEquals(0, mouth.started)
        // Lost before anything was heard, it rings from here.
        lose()
        assertEquals(1, asked)
        pass(3999)
        assertEquals(emptyList<String>(), heard())
        pass(500)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `a brain whose clock is a second ahead says that it rings before its time here`() {
        left(entry())
        arrive()
        copy(entry())
        pass(MINUTE - 1000)
        // Due from when it began, by the brain's clock, which it isn't in any copy before that.
        copy(entry(due = NOW + 100))
        brainRings()
        pass(MINUTE)
        brainRings()
        assertEquals(0, mouth.started)
    }

    @Test fun `a copy sent just before its time says nothing of a link which died since`() {
        left(entry())
        arrive()
        pass(MINUTE - 1000)
        copy(entry())
        pass(1000 + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `once the brain rings it here the phone stops, and starts again if the brain is lost`() {
        left(entry())
        arrive()
        pass(MINUTE + 5000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        // Slow, but there after all.
        brainPlays()
        brainRings()
        copy(entry(due = NOW + 100))
        pass(MINUTE)
        brainRings()
        assertEquals(1, mouth.started)
        lose()
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `an app ended while the brain rings is brought back by the phone's alarm, and rings`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        copy(entry(due = NOW + 100))
        pass(3 * MINUTE)
        kill()
        asked = 0
        pass(MINUTE + 4000)
        assertEquals(1, asked)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `so is one ended while it waits, or while it rings itself`() {
        left(entry())
        pass(MINUTE + 1000)
        kill()
        pass(MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        pass(3 * MINUTE)
        kill()
        pass(MINUTE)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        // For what is left of it, from when it first rang.
        pass(RING_LIMIT)
        assertFalse(ringer.ringing)
    }

    @Test fun `a link made again in the silent minutes of the brain's alarm changes nothing`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        copy(entry(due = NOW + 100))
        pass(2 * MINUTE + MINUTE / 2)
        lose()
        pass(1000)
        assertEquals(report(ringing = listOf("alarm-1@1")), connect())
        copy(entry(due = NOW + 100))
        take("away_settled")
        pass(2 * MINUTE)
        brainRings()
        assertEquals(0, mouth.started)
    }

    @Test fun `the brain lost long after its time isn't made up for`() {
        left(entry())
        arrive()
        pass(MINUTE)
        brainPlays()
        pass(GRACE + 1)
        brainRings()
        lose()
        assertFalse(service)
        pass(MINUTE)
        assertEquals(0, mouth.started)
        assertNull(alarm)
    }

    @Test fun `the brain lost as it rings is made up for, whatever the phone's clock was changed to meanwhile`() {
        for ((id, moved) in listOf("alarm-1@1" to -60 * MINUTE, "alarm-2@1" to 60 * MINUTE)) {
            val at = now + MINUTE
            left(entry(id, at))
            arrive()
            pass(MINUTE + 300)
            brainPlays()
            now += moved
            ringer.set()
            copy(entry(id, at + 100))
            pass(MINUTE)
            brainRings()
            lose()
            pass(4500)
            assertEquals("$moved", listOf("alarm_sound.b.wav"), heard())
            dismiss()
        }
    }

    @Test fun `one the brain had rung for long as the app was opened isn't made up for any later than another`() {
        arrive()
        copy(entry(due = now - 9 * MINUTE))
        brainPlays()
        brainRings()
        pass(2 * MINUTE)
        lose()
        assertFalse(service)
        pass(MINUTE)
        assertEquals(0, mouth.started)
        assertNull(alarm)
    }

    @Test fun `one the brain took over long after its time is made up for all the same`() {
        left(entry())
        // The brain was off as it came due.
        pass(9 * MINUTE)
        connect()
        copy(entry(due = now))
        take("away_settled")
        brainRings()
        pass(4 * MINUTE)
        lose()
        pass(4500)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals("The app was let go meanwhile", listOf(true), busy)
    }

    @Test fun `the clock put back while it rings here doesn't have the brain ring over it`() {
        left(entry())
        arrive()
        pass(MINUTE + 5000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        now -= 60 * MINUTE
        ringer.set()
        brainPlays()
        brainRings()
        dismiss()
        assertTrue(brainPlays())
        assertEquals(RingState.TELLING, ringer.state)
    }

    // Taking over

    @Test fun `on connecting the brain is told what rang and rings, and takes it over once it has saved that`() {
        left(entry(), timer())
        pass(MINUTE + 5000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        val both = listOf("alarm-1@1", "timer-2@1")
        assertEquals(report(rang = both, ringing = both), connect())
        // Until it says it has, it may be lost with what it was told. One it only knows it missed isn't in its copy.
        copy(timer(due = NOW + 100))
        pass(1000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        copy(entry(due = NOW + 6000), timer(due = NOW + 100))
        take("away_settled")
        brainRings()
        // It is the brain's now, even in the minutes an alarm is silent between its rounds.
        pass(2 * MINUTE)
        brainRings()
        assertEquals(2, mouth.started)
        assertEquals(report(ringing = both), connect())
        // That was another connection, on which the brain has yet to say anything of them.
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        take("away_settled")
        brainRings()
    }

    @Test fun `a brain lost before it has saved the report hears it again`() {
        left(entry())
        pass(MINUTE + 4000)
        val told = report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1"))
        assertEquals(told, connect())
        lose()
        // Late word of the last connection's.
        take("away_settled")
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(told, connect())
    }

    @Test fun `one dismissed while the brain takes the report is told as soon as it has, and doesn't ring again`() {
        left(entry())
        pass(MINUTE + 4000)
        asked = 0
        connect()
        dismiss()
        // The brain only knows that it missed it, until it has the report. Then it rings it.
        copy()
        copy(entry(due = NOW + 100))
        assertEquals(RingState.TELLING, ringer.state)
        // Never before the report, which the brain waits for first of all.
        assertEquals(emptyList<Any>(), told)
        take("away_settled")
        val dismissal = report(dismissed = listOf("alarm-1@1"))
        assertEquals(listOf(dismissal), told)
        assertEquals(RingState.TELLING, ringer.state)
        // A brain lost before it has saved that hears it again.
        lose()
        pass(4500)
        assertEquals(RingState.TELLING, ringer.state)
        assertEquals(1, mouth.started)
        assertEquals(dismissal, connect())
        take("away_settled")
        assertFalse(service)
        pass(MINUTE)
        assertEquals(1, mouth.started)
        assertEquals(0, asked)
    }

    @Test fun `more of a ring which was stopped is refused though the brain has yet to list it`() {
        left(entry())
        pass(MINUTE + 4000)
        connect()
        copy()
        dismiss()
        // Told that it rang here, the brain rings it, and its copy follows.
        assertTrue(brainPlays())
        assertTrue(brainSays())
        assertEquals(RingState.TELLING, ringer.state)
        take("away_settled")
        assertTrue(brainPlays())
        // Once it has heard of that too, whatever has the same sound is another.
        take("away_settled")
        assertFalse(brainPlays())
        assertFalse(service)
    }

    @Test fun `the sound of one which is still to ring here is let through though another with it was stopped`() {
        left(entry(), entry("alarm-2@1", NOW + 2000))
        pass(MINUTE + 4000)
        connect()
        // The brain was off for both, and lists neither before it has the report.
        copy()
        dismiss()
        assertEquals(RingState.WAITING, ringer.state)
        assertFalse(brainPlays())
        assertFalse(brainSays())
        copy(entry("alarm-2@1", NOW + 5000))
        take("away_settled")
        brainRings()
    }

    @Test fun `what the brain no longer lists stops, but not before it has heard what rings here`() {
        left(entry(), timer())
        pass(MINUTE + 4000)
        connect()
        copy()
        assertEquals(2, heard().size)
        take("away_settled")
        assertEquals(emptyList<String>(), heard())
        // On a link so slow that it rang from here, too: dismissed at the PC, say.
        copy(entry("alarm-3@1", NOW + 5 * MINUTE))
        pass(5 * MINUTE)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        copy()
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
        assertEquals(report(rang = listOf("alarm-3@1")), connect())
    }

    @Test fun `one which begins as the brain takes the report rings on until the brain is heard`() {
        left(entry(), timer(due = NOW + 7000))
        pass(MINUTE + 6000)
        assertEquals(report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1")), connect())
        pass(5000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        copy(entry(due = NOW + 100), timer(due = NOW + 7000))
        take("away_settled")
        assertEquals(listOf("timer_beep.wav"), heard())
        brainPlays("timer_beep.wav")
        brainRings()
    }

    // Its end

    @Test fun `it rings for ten minutes at most, whatever the phone's clock is changed to`() {
        left(entry())
        pass(MINUTE + 4000)
        now -= 60 * MINUTE
        ringer.set()
        pass(RING_LIMIT - 1)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        pass(1)
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
        // Nobody dismissed it, which is for the brain to know.
        assertEquals(report(rang = listOf("alarm-1@1")), connect())
        assertEquals(emptyList<String>(), missed)
    }

    @Test fun `an app which is gone mid-ring carries on for what is left of it`() {
        left(entry())
        pass(MINUTE + 4000)
        restart(after = 3 * MINUTE)
        // At once, as it has waited for the brain already.
        assertEquals(listOf("alarm_sound.b.wav" to 0.8f), mouth.heard.values.toList())
        pass(7 * MINUTE - 1)
        assertTrue(ringer.ringing)
        pass(1)
        assertFalse(ringer.ringing)
        assertEquals(1, mouth.started)
        // Nothing is left to start the app, but the user.
        assertNull(alarm)
        kill()
        open()
        pass()
        assertFalse(service)
        assertEquals(report(rang = listOf("alarm-1@1")), connect())
    }

    @Test fun `one gone for longer than it rings has rung out`() {
        left(entry())
        pass(MINUTE + 4000)
        restart(after = RING_LIMIT)
        assertEquals(0, mouth.started)
        assertFalse(service)
        assertNull(alarm)
    }

    @Test fun `a ring carried on with the clock behind lasts no longer than a whole one`() {
        left(entry())
        pass(MINUTE + 4000)
        now -= 60 * MINUTE
        restart()
        assertTrue(ringer.ringing)
        pass(RING_LIMIT)
        assertFalse(ringer.ringing)
    }

    @Test fun `an app which is gone while it waits for the brain still rings`() {
        left(entry())
        pass(MINUTE + 2000)
        restart(after = 1000)
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `stop ends what is heard, and what comes due after it still rings`() {
        left(entry(), timer(), entry("alarm-3@1", NOW + 2000))
        pass(MINUTE + 5000)
        assertEquals(2, heard().size)
        dismiss()
        assertEquals(emptyList<String>(), heard())
        // The brain plays nothing here, but may be speaking.
        assertEquals(0, hushed)
        pass(1000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(report(rang = listOf("alarm-1@1", "timer-2@1", "alarm-3@1"), dismissed = listOf("alarm-1@1", "timer-2@1"),
            ringing = listOf("alarm-3@1")), connect())
    }

    @Test fun `stop ends a ring of the brain's too, which it is told on the link there is`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        copy(entry(due = NOW + 100))
        dismiss()
        assertEquals(1, hushed)
        assertEquals(listOf(report(dismissed = listOf("alarm-1@1"))), told)
        assertEquals(RingState.TELLING, ringer.state)
        assertFalse(ringer.ringsHere)
        assertNull(alarm)
        // Until it has heard, the brain goes on: with the words after the sound which was cut off, and another round.
        assertTrue(brainSays())
        assertTrue(brainPlays())
        assertTrue(brainSays())
        copy(entry(due = NOW + 100))
        assertEquals(RingState.TELLING, ringer.state)
        copy()
        take("away_settled")
        assertFalse(service)
        // What it says next is about something else.
        assertFalse(brainSays())
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertEquals(0, asked)
        assertEquals(report(), connect())
    }

    @Test fun `a link which can't take what was stopped is made afresh`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        takes = false
        dismiss()
        assertEquals(1, asked)
        lose()
        takes = true
        assertEquals(report(dismissed = listOf("alarm-1@1")), connect())
        // The brain rings it on here until it has read that.
        copy(entry(due = NOW + 100))
        assertTrue(brainPlays())
        assertTrue(brainSays())
        assertEquals(RingState.TELLING, ringer.state)
        copy()
        take("away_settled")
        assertFalse(service)
        assertEquals(1, asked)
        assertEquals(emptyList<Any>(), told)
    }

    // Snoozing

    /** The brain's own of one snoozed here, which has an id of its own. */
    private fun brains(of: Map<String, Any?>, due: Long, id: String = "alarm-9@1") =
        of + mapOf("id" to id, "due" to due / 1000.0, "snoozed_from" to of["id"])

    @Test fun `with no link one which is snoozed rings again by itself, as long after as the brain last said`() {
        arrive()
        take("alarms", "entries" to listOf(entry()), "snooze_minutes" to 3)
        lose()
        pass(MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        snooze()
        val until = now + 3 * MINUTE
        assertEquals(emptyList<String>(), heard())
        assertFalse(ringer.ringsHere)
        // The brain is looked for to be told, and the app may go once that has been given up.
        pass(MINUTE)
        assertFalse(service)
        assertEquals(until, alarm)
        restart(after = 2 * MINUTE - 4000 - 1)
        assertEquals(RingState.NOTHING, ringer.state)
        pass(1 + 4000 + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(RingState.ALARM, ringer.state)
        // Again, and then it is stopped for good, of which the brain hears no more than that.
        snooze()
        pass(3 * MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        dismiss()
        pass(20 * MINUTE)
        assertNull(alarm)
        assertFalse(service)
        assertEquals(report(rang = listOf("alarm-1@1"), dismissed = listOf("alarm-1@1")), connect())
    }

    @Test fun `a ring of the brain's which is snoozed is told of on the link there is, and is the brain's again`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        copy(entry(due = NOW + 100))
        snooze()
        val until = now + 10 * MINUTE
        assertEquals(1, hushed)
        assertEquals(listOf(report(snoozed = mapOf("alarm-1@1" to until))), told)
        assertEquals(RingState.TELLING, ringer.state)
        assertFalse(ringer.ringsHere)
        // As with a stop, the brain goes on until it has heard.
        assertTrue(brainSays())
        assertTrue(brainPlays())
        copy(entry(due = NOW + 100))
        assertEquals(RingState.TELLING, ringer.state)
        val again = brains(entry(), until)
        copy(again)
        take("away_settled")
        assertFalse(service)
        assertEquals(until, alarm)
        assertFalse(brainSays())
        pass(10 * MINUTE)
        assertEquals(RingState.WAITING, ringer.state)
        assertFalse(brainPlays())
        copy(again)
        brainRings()
        assertEquals(0, mouth.started)
        assertEquals(report(ringing = listOf("alarm-9@1")), connect())
    }

    @Test fun `a link lost before the brain said that it had a snooze leaves one ring, and one stop to it`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        snooze()
        val until = now + 10 * MINUTE
        copy(brains(entry(), until))
        lose()
        pass(10 * MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        dismiss()
        pass(20 * MINUTE)
        assertEquals(1, mouth.started)
        assertNull(alarm)
        assertFalse(service)
        // The brain, which still has it, rings it as the phone comes back, and knows it by its first id.
        assertEquals(report(rang = listOf("alarm-1@1"), dismissed = listOf("alarm-1@1")), connect())
        assertTrue(brainPlays())
        copy()
        take("away_settled")
        assertFalse(service)
    }

    @Test fun `a snooze the brain has, stopped here before it said so, is refused by an app started since, too`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        snooze()
        copy(brains(entry(), now + 10 * MINUTE))
        lose()
        pass(10 * MINUTE + 4000)
        dismiss()
        restart()
        connect()
        // The brain plays its own of it until it has read the report.
        assertTrue(brainPlays())
        assertEquals(RingState.NOTHING, ringer.state)
    }

    @Test fun `a repeating alarm which is snoozed rings its next day all the same`() {
        val day = 24 * 60 * MINUTE
        val tomorrow = entry("alarm-1@2", NOW + day)
        left(entry(), tomorrow)
        pass(MINUTE + 4000)
        snooze()
        val until = now + 10 * MINUTE
        connect()
        copy(brains(entry(), until), tomorrow)
        take("away_settled")
        lose()
        assertEquals(until, alarm)
        pass(10 * MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        dismiss()
        pass(MINUTE)
        assertEquals(NOW + day, alarm)
        pass(NOW + day - now + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `a snooze which rings here as the brain is reached is the brain's from then on, without a break`() {
        left(entry())
        pass(MINUTE + 4000)
        snooze()
        val until = now + 10 * MINUTE
        pass(10 * MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1"), snoozed = mapOf("alarm-1@1" to until)),
            connect())
        // The brain never lists it by the id it has here.
        copy()
        copy(brains(entry(), until))
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        val screens = mutableListOf<RingState>()
        val before = ringer.onChanged
        ringer.onChanged = {
            before()
            screens += ringer.state
        }
        take("away_settled")
        brainRings()
        assertEquals("What is on the screen never goes", emptyList<RingState>(), screens.filter { it.rings == null })
        assertFalse(brainPlays())
        copy()
        assertFalse(service)
        assertEquals(2, mouth.started)
    }

    @Test fun `a snooze the brain no longer has anything of doesn't ring again`() {
        left(entry())
        pass(MINUTE + 4000)
        snooze()
        connect()
        // Too late for the brain to ring it, say.
        copy()
        take("away_settled")
        assertFalse(service)
        assertNull(alarm)
        // Nor does it go on, if it had begun to.
        copy(entry("alarm-2@1", now + MINUTE))
        lose()
        pass(MINUTE + 4000)
        snooze()
        pass(10 * MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        connect()
        copy()
        take("away_settled")
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
    }

    @Test fun `one snoozed while the brain takes the report is told as soon as it has`() {
        left(entry())
        pass(MINUTE + 4000)
        connect()
        snooze()
        val until = now + 10 * MINUTE
        copy(entry(due = NOW + 100))
        assertEquals(emptyList<Any>(), told)
        take("away_settled")
        assertEquals(listOf(report(snoozed = mapOf("alarm-1@1" to until))), told)
        assertEquals(RingState.TELLING, ringer.state)
        assertTrue(brainPlays())
        copy(brains(entry(), until))
        take("away_settled")
        assertFalse(service)
        assertEquals(until, alarm)
    }

    @Test fun `all that rings is snoozed, and nothing which doesn't`() {
        left(entry(), timer(), timer("timer-3@1", NOW + 9000))
        ringer.snooze()
        assertEquals(RingState.NOTHING, ringer.state)
        pass(MINUTE + 5000)
        assertEquals(2, heard().size)
        snooze()
        val until = now + 10 * MINUTE
        pass(9000)
        assertEquals(listOf("timer_beep.wav"), heard())
        dismiss()
        pass(9 * MINUTE)
        assertEquals(until, alarm)
        pass(MINUTE)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
    }

    @Test fun `in a call a snooze buzzes once as it comes due again, whoever has it by then`() {
        left(entry())
        room.inCall = true
        pass(MINUTE + 4000)
        assertEquals(1, room.buzzes)
        snooze()
        val until = now + 10 * MINUTE
        pass(10 * MINUTE + 4000)
        assertEquals(2, room.buzzes)
        assertEquals("Alarm", ringer.state.rings)
        connect()
        copy(brains(entry(), until))
        take("away_settled")
        pass(MINUTE)
        assertEquals(2, room.buzzes)
        assertEquals("Alarm", ringer.state.rings)
        dismiss()
        assertEquals(report(rang = listOf("alarm-9@1"), dismissed = listOf("alarm-9@1")), told.last())
    }

    @Test fun `with no word that the brain has it a fresh link is asked for, once`() {
        left(entry())
        arrive()
        pass(MINUTE + 500)
        brainPlays()
        dismiss()
        pass(7999)
        assertEquals(0, asked)
        // The link may have died without a word.
        pass(1)
        assertEquals(1, asked)
        pass(7999)
        assertEquals(RingState.TELLING, ringer.state)
        pass(1)
        assertFalse(service)
        pass(MINUTE)
        assertEquals(1, asked)
        // It is said whenever the brain is next reached.
        lose()
        assertEquals(report(dismissed = listOf("alarm-1@1")), connect())
    }

    @Test fun `a link which comes by itself after a stop isn't given up for another while the brain catches up`() {
        left(entry())
        arrive()
        pass(MINUTE + 500)
        brainPlays()
        dismiss()
        pass(7000)
        lose()
        assertEquals(report(dismissed = listOf("alarm-1@1")), connect())
        pass(7999)
        assertEquals(0, asked)
        assertEquals(RingState.TELLING, ringer.state)
        pass(1)
        assertFalse(service)
        pass(MINUTE)
        assertEquals(0, asked)
    }

    @Test fun `a link which was asked for after a stop is kept as long once it comes`() {
        left(entry())
        pass(MINUTE + 4000)
        dismiss()
        assertEquals(2, asked)
        pass(7000)
        connect()
        pass(7999)
        assertEquals(RingState.TELLING, ringer.state)
        pass(1)
        assertFalse(service)
        // One which comes once the wait is over has nothing to wait for.
        lose()
        connect()
        assertFalse(service)
        assertEquals(2, asked)
    }

    @Test fun `one stopped while the brain hears of another is told after it`() {
        left(entry(), timer(due = NOW + 2000))
        arrive()
        pass(MINUTE + 500)
        brainPlays()
        dismiss()
        pass(2000)
        brainPlays("timer_beep.wav")
        dismiss()
        assertEquals(1, told.size)
        copy(timer(due = NOW + 2100))
        take("away_settled")
        assertEquals(listOf(report(dismissed = listOf("alarm-1@1")), report(dismissed = listOf("timer-2@1"))), told)
        assertTrue(brainPlays("timer_beep.wav"))
        assertEquals(RingState.TELLING, ringer.state)
        copy()
        take("away_settled")
        assertFalse(service)
        assertEquals(0, asked)
        assertEquals(report(), connect())
    }

    @Test fun `what rings still goes on as it was once the brain has heard what was stopped`() {
        left(entry(), timer(due = NOW + 6000))
        arrive()
        pass(MINUTE + 5000)
        dismiss()
        pass(6000)
        assertEquals(listOf("timer_beep.wav"), heard())
        take("away_settled")
        pass(1000)
        // Nothing yet has shown that the brain rings this one.
        assertEquals(listOf("timer_beep.wav"), heard())
        assertEquals(RingState.TIMER, ringer.state)
        brainPlays("timer_beep.wav")
        brainRings(RingState.BRAINS_TIMER)
    }

    @Test fun `another ring is never taken for more of the one which was stopped`() {
        left(entry(), entry("alarm-2@1", NOW + 5000))
        arrive()
        pass(MINUTE + 500)
        brainPlays()
        dismiss()
        pass(1000)
        assertTrue(brainPlays())
        pass(3500)
        // It has the same sound, and the brain has yet to say that it has heard.
        assertFalse(brainPlays())
        assertFalse(brainSays())
        brainRings()
    }

    @Test fun `one the brain begins to ring just after another was stopped keeps the app going as well`() {
        left(entry(), timer(due = NOW + 6000))
        arrive()
        pass(MINUTE + 4000)
        dismiss()
        pass(500)
        assertEquals(RingState.TELLING, ringer.state)
        // By its own clock, which is a second and a half ahead.
        brainPlays("timer_beep.wav")
        brainRings(RingState.BRAINS_TIMER)
    }

    @Test fun `one dismissed with the brain out of reach never rings again`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        copy(entry(due = NOW + 100))
        dismiss()
        lose()
        pass(MINUTE)
        assertFalse(service)
        kill()
        open()
        pass(MINUTE)
        assertEquals(0, mouth.started)
        assertEquals(report(dismissed = listOf("alarm-1@1")), connect())
    }

    @Test fun `stop with nothing ringing does nothing`() {
        left(entry())
        dismiss()
        pass(MINUTE + 1000)
        // Nobody has heard this one yet, so it can't be what was meant.
        dismiss()
        assertEquals(1, asked)
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1")), connect())
    }

    @Test fun `once dismissed the brain is asked for, to be told, and not waited for long`() {
        left(entry(), entry("alarm-2@1", NOW + 5 * MINUTE))
        pass(MINUTE + 4000)
        dismiss()
        assertEquals(2, asked)
        pass(7999)
        assertEquals(RingState.TELLING, ringer.state)
        pass(1)
        assertEquals(RingState.NOTHING, ringer.state)
        pass(5 * MINUTE)
        dismiss()
        assertEquals(report(rang = listOf("alarm-1@1", "alarm-2@1"), dismissed = listOf("alarm-1@1", "alarm-2@1")), connect())
        assertEquals(RingState.TELLING, ringer.state)
        take("away_settled")
        assertEquals(RingState.NOTHING, ringer.state)
        assertEquals(report(), connect())
    }

    // Its sound

    @Test fun `a sound the app hasn't got rings as Nova's usual one`() {
        mouth.missing = setOf("alarm_sound.b.wav", "gong.wav")
        left(entry(), entry("timer-2@1", kind = "timer", sound = "gong.wav"))
        pass(MINUTE + 4000)
        assertEquals(listOf("alarm_sound.wav", "timer_beep.wav"), heard())
    }

    @Test fun `a sound which can't be played is tried again, not over and over, and can be dismissed`() {
        mouth.missing = setOf("alarm_sound.b.wav", "alarm_sound.wav")
        left(entry())
        pass(MINUTE + 14_000)
        assertTrue(ringer.ringing)
        assertTrue("${mouth.started}", mouth.started in 10..50)
        mouth.missing = emptySet()
        // As with one which ends as it starts.
        mouth.broken = true
        mouth.started = 0
        pass(10_000)
        assertTrue("${mouth.started}", mouth.started in 5..25)
        mouth.broken = false
        pass(500)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        mouth.broken = true
        mouth.finish()
        dismiss()
        assertFalse(ringer.ringing)
        pass(10_000)
        assertFalse(service)
    }

    @Test fun `other apps are asked to be quiet once, for as long as it is heard`() {
        left(entry(), timer(due = NOW + MINUTE))
        pass(MINUTE + 3000)
        assertFalse(room.quiet)
        pass(2 * MINUTE)
        mouth.finish()
        pass(MINUTE)
        assertEquals(2, heard().size)
        assertEquals(1, room.asked)
        dismiss()
        assertFalse(room.quiet)
    }

    // In a phone call

    @Test fun `in a call it rings without a sound, which starts as the call ends and stops as one begins`() {
        room.inCall = true
        left(entry())
        pass(MINUTE + 4000)
        // For the notification, which is all there is of it meanwhile.
        assertEquals(RingState.ALARM, ringer.state)
        assertTrue(ringer.ringing)
        pass(3 * MINUTE)
        assertEquals(0, mouth.started)
        call(false)
        assertEquals(listOf("alarm_sound.b.wav" to 0.8f), mouth.heard.values.toList())
        call(true)
        assertEquals(emptyList<String>(), heard())
        assertTrue(ringer.ringing)
        call(false)
        // The time it was silent counts.
        pass(7 * MINUTE - 1501)
        assertTrue(ringer.ringing)
        pass(1)
        assertFalse(ringer.ringing)
        assertEquals(emptyList<String>(), missed)
        assertEquals(report(rang = listOf("alarm-1@1")), connect())
        // As it came due, and not again as the second call began.
        assertEquals(1, room.buzzes)
    }

    @Test fun `in a call the phone buzzes once for each time something goes off`() {
        room.inCall = true
        left(entry(), timer(), timer("timer-3@1", NOW + 2 * MINUTE))
        pass(MINUTE + 3999)
        assertEquals(0, room.buzzes)
        pass(1)
        // The two at once are one buzz.
        assertEquals(1, room.buzzes)
        pass(MINUTE)
        assertEquals(1, room.buzzes)
        pass(MINUTE)
        assertEquals(2, room.buzzes)
        dismiss()
        pass(MINUTE)
        assertEquals(2, room.buzzes)
    }

    @Test fun `in a call Stop ends what is left of the buzz`() = endsTheBuzz { dismiss() }

    @Test fun `in a call Snooze ends what is left of the buzz`() = endsTheBuzz { snooze() }

    private fun endsTheBuzz(press: () -> Unit) {
        room.inCall = true
        left(entry())
        pass(MINUTE + 4000)
        pass(1000)
        assertTrue("It goes on until then", room.buzzing)
        press()
        assertFalse(room.buzzing)
    }

    @Test fun `what was heard before a call doesn't buzz as that begins, and nothing does out of one`() {
        left(entry())
        pass(MINUTE + 5000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        call(true)
        pass(MINUTE)
        assertEquals(0, room.buzzes)
    }

    @Test fun `one which goes off as the phone rings for a call buzzes once that is answered`() {
        room.inCall = true
        room.rings = true
        left(entry())
        pass(MINUTE + 10_000)
        assertEquals(0, room.buzzes)
        room.rings = false
        pass(500)
        assertEquals(1, room.buzzes)
        pass(MINUTE)
        assertEquals(1, room.buzzes)
    }

    @Test fun `one the brain has yet to play as a call begins buzzes, as nobody has heard it`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        copy(entry())
        brainRings()
        call(true)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals(1, room.buzzes)
    }

    @Test fun `what was heard doesn't buzz in a call when the link is lost before it, or the app ends in it`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        lose()
        call(true)
        pass(10_000)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals(0, room.buzzes)
        restart()
        pass(1000)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals(0, room.buzzes)
    }

    @Test fun `one which runs out in a call is said to have been missed`() {
        room.inCall = true
        left(entry(), timer())
        pass(MINUTE + 5000)
        dismiss()
        assertEquals(emptyList<String>(), missed)
        connect()
        copy(entry("alarm-3@1", NOW + 5 * MINUTE))
        lose()
        pass(5 * MINUTE + RING_LIMIT)
        assertEquals(listOf("alarm-3@1"), missed)
        assertFalse(service)
        assertEquals(0, mouth.started)
    }

    @Test fun `a ring of the brain's, which isn't heard in a call, doesn't end the phone's`() {
        left(entry())
        arrive()
        room.inCall = true
        pass(MINUTE + 100)
        copy(entry(due = NOW + 100))
        brainPlays()
        pass(4000)
        assertTrue(ringer.ringing)
        // Nor does the brain taking it over.
        connect()
        copy(entry(due = NOW + 100))
        take("away_settled")
        brainPlays()
        assertTrue(ringer.ringing)
        call(false)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        // It is, once it can be heard.
        brainPlays()
        brainRings()
    }

    @Test fun `a call which begins while the brain rings has it ring here, to be seen`() {
        left(entry())
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        pass(MINUTE)
        brainRings()
        call(true)
        assertEquals(RingState.ALARM, ringer.state)
        assertEquals(emptyList<String>(), heard())
        // Talk refuses this one.
        brainPlays()
        pass(MINUTE)
        assertTrue(ringer.ringing)
        // It was heard before the call.
        assertEquals(0, room.buzzes)
        // In the brain's silent minutes, say, so it is heard from here until the brain is.
        call(false)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        brainPlays()
        brainRings()
        assertEquals(emptyList<String>(), missed)
    }

    @Test fun `one which is over elsewhere stops in a call too, and is said to have gone off`() {
        left(entry(), timer(due = NOW + 5 * MINUTE))
        arrive()
        pass(MINUTE + 300)
        brainPlays()
        call(true)
        // Given up on by the brain or dismissed at the PC, which its copy doesn't tell apart.
        copy(timer(due = NOW + 5 * MINUTE))
        assertFalse(service)
        assertEquals(listOf("alarm-1@1"), missed)
        assertEquals(NOW + 5 * MINUTE, alarm)
        // One which was heard isn't.
        call(false)
        pass(5 * MINUTE)
        brainPlays("timer_beep.wav")
        copy()
        assertFalse(service)
        assertEquals(listOf("alarm-1@1"), missed)
    }

    // The phone's alarm

    @Test fun `the phone's alarm is set for the next one, and for none without one`() {
        left(entry(), timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW, alarm)
        copy(timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW + 2 * MINUTE, alarm)
        copy(entry(), timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW, alarm)
        pass(MINUTE + 4000)
        dismiss()
        assertEquals(NOW + 2 * MINUTE, alarm)
        copy()
        assertNull(alarm)
    }

    @Test fun `a restart of the phone which is told of again changes nothing, whether it waits, rings or was stopped`() {
        left(entry())
        restart(after = MINUTE)
        assertEquals(RingState.WAITING, ringer.state)
        // Android says so once as the phone has started, and again as it is unlocked.
        ringer.set()
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        ringer.set()
        pass(MINUTE)
        assertEquals(1, mouth.started)
        assertEquals(RingState.ALARM, ringer.state)
        dismiss()
        ringer.set()
        pass(20 * MINUTE)
        assertEquals(1, mouth.started)
        assertNull(alarm)
        assertFalse(service)
    }

    @Test fun `one which came due while the phone was off rings if it isn't long ago`() {
        left(entry(), timer(due = NOW + 5 * MINUTE))
        restart(after = MINUTE + 5 * MINUTE + 1000)
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        dismiss()
        copy(entry("alarm-3@1", now + MINUTE))
        restart(after = MINUTE + GRACE + 1)
        pass(MINUTE)
        assertEquals(0, mouth.started)
    }

    @Test fun `the clock put forward past its time rings it, and put back sets the alarm again`() {
        left(entry())
        now += 2 * MINUTE
        ringer.set()
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        dismiss()
        copy(entry("alarm-3@1", now + MINUTE))
        now -= 30 * MINUTE
        ringer.set()
        pass(30 * MINUTE)
        assertEquals(emptyList<String>(), heard())
        pass(MINUTE + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `an alarm which goes off a moment early is on time`() {
        left(entry())
        pass(MINUTE - 900)
        alarm = now
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(1, woken)
    }

    @Test fun `no message the brain can send ends the app, or loses the copy`() {
        left(entry())
        connect()
        for (type in listOf("alarms", "away_settled", "state", "play_sound", "something_new")) take(type)
        for (entries in listOf(null, 7, "x", mapOf("a" to 1))) take("alarms", "entries" to entries)
        assertEquals(NOW, alarm)
        // One entry which makes no sense, among others which do.
        take("alarms", "entries" to listOf(null, 7, mapOf("id" to 7), timer()))
        pass(MINUTE + 4000)
        assertEquals(listOf("timer_beep.wav"), heard())
    }

    @Test fun `a ring of the brain's which nobody stops is unanswered after half a minute, and the next one isn't`() {
        arrive()
        copy(timer(), timer("timer-3@1", NOW + 10 * MINUTE))
        pass(MINUTE)
        copy(timer(), timer("timer-3@1", NOW + 10 * MINUTE))
        // The brain has it wait for a gap in a conversation.
        pass(40_000)
        assertFalse(ringer.unanswered)
        brainPlays("timer_beep.wav")
        pass(29_999)
        assertFalse(ringer.unanswered)
        // Its next round is still the same ring.
        brainPlays("timer_beep.wav")
        pass(1)
        assertTrue(ringer.unanswered)
        copy(timer("timer-3@1", NOW + 10 * MINUTE))
        assertFalse(ringer.unanswered)
        pass(NOW + 10 * MINUTE - now)
        copy(timer("timer-3@1", NOW + 10 * MINUTE))
        brainPlays("timer_beep.wav")
        assertFalse(ringer.unanswered)
    }

    @Test fun `so is one of the phone's own`() {
        left(timer())
        pass(MINUTE + 8000)
        assertEquals(listOf("timer_beep.wav"), heard())
        assertFalse(ringer.unanswered)
        pass(30_000)
        assertTrue(ringer.unanswered)
        dismiss()
        assertFalse(ringer.unanswered)
    }
}
