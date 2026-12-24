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
 * and lasts until that has nothing left to do.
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

        override fun sound(id: String, name: String, kind: String, volume: Float, start: Double, length: Double?): Boolean {
            started++
            if (name in missing) return false
            if (broken) onEnded(id, false, 0) else heard[id] = name to volume
            return true
        }

        override fun stream(id: String, kind: String, rate: Int, channels: Int, volume: Float, paused: Boolean) = error("Not for a ring")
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

        override fun quietOthers() {
            quiet = true
            asked++
        }

        override fun letOthersPlay() {
            quiet = false
        }
    }

    private var mouth = PretendMouth()
    private val room = PretendRoom()

    // What the phone's alarm is set for, how often it has gone off, and whether the service runs.
    private var alarm: Long? = null
    private var woken = 0
    private var service = false

    private var linked = false
    private var asked = 0
    private val missed = mutableListOf<String>()

    private lateinit var ringer: Ringer

    @Before fun begin() {
        ringer = start()
    }

    private fun start(): Ringer {
        val new = Ringer(AlarmCopy(File(folder.root, "alarms.json")) { now }, mouth, room, { now }, { running },
            later = { wait, what -> due += Due(running + wait, what) }, wakeAt = { alarm = it },
            linked = { linked }, wantLink = { asked++ }, onMissed = { missed += it.id })
        new.onChanged = { if (new.state == RingState.NOTHING) service = false }
        return new
    }

    /** The app is gone from one moment to the next, and is started again after a while. */
    private fun restart(after: Long = 0) {
        due.clear()
        service = false
        mouth = PretendMouth()
        room.quiet = false
        linked = false
        now += after
        running += after
        ringer = start()
        ringer.set()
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
                service = true
                ringer.goneOff()
                if (ringer.state == RingState.NOTHING) service = false
            } else {
                due -= next!!
                next.what()
            }
        }
        now += until - running
        running = until
        assertEquals("The service runs just as long as there is something to do", ringer.state != RingState.NOTHING, service)
        assertEquals("Other apps are quiet just as long as it is heard", ringer.ringing && !room.inCall, room.quiet)
    }

    private fun heard() = mouth.heard.values.map { it.first }

    private fun take(type: String, vararg fields: Pair<String, Any?>) {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        ringer.take(Message(type, json))
        pass()
    }

    private fun entry(id: String = "alarm-1@1", due: Long = NOW, kind: String = "alarm", sound: String = "alarm_sound.b.wav") =
        mapOf("id" to id, "due" to due / 1000.0, "kind" to kind, "sound" to sound)

    private fun timer(id: String = "timer-2@1", due: Long = NOW) = entry(id, due, "timer", "timer_beep.wav")

    private fun copy(vararg entries: Map<String, Any?>) = take("alarms", "entries" to entries.toList())

    private fun connect(): Map<String, List<String>> {
        linked = true
        return ringer.connected().also { pass() }
    }

    private fun lose() {
        linked = false
        ringer.lost()
        pass()
    }

    private fun brainPlays(name: String = "alarm_sound.b.wav", kind: String = "announcement") =
        take("play_sound", "id" to "71", "name" to name, "volume" to 1.0, "kind" to kind, "start" to 0, "length" to 3)

    private fun dismiss() {
        ringer.dismiss()
        pass()
    }

    private fun call(on: Boolean) {
        room.inCall = on
        pass(500)
    }

    private fun report(rang: List<String> = emptyList(), dismissed: List<String> = emptyList(), ringing: List<String> = emptyList()) =
        mapOf("rang" to rang, "dismissed" to dismissed, "ringing" to ringing)

    /** The brain sent these a while ago, and the app has been closed since. */
    private fun left(vararg entries: Map<String, Any?>) {
        connect()
        take("away_settled")
        take("state", "volumes" to mapOf("general" to 0.6, "alarm" to 0.8, "music" to 0.4), "muted" to false)
        copy(*entries)
        lose()
        asked = 0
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
        pass(1)
        // Its own sound, at the volume the brain last said.
        assertEquals(listOf("alarm_sound.b.wav" to 0.8f), mouth.heard.values.toList())
        assertEquals(RingState.ALARM, ringer.state)
        assertTrue(ringer.ringing)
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
        take("away_settled")
        // Its round had begun with nobody to hear it, and the next is up to three seconds later.
        pass(3500)
        brainPlays("timer_beep.wav")
        assertFalse(service)
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
    }

    @Test fun `one cancelled elsewhere while the app was closed never rings`() {
        left(entry())
        pass(MINUTE + 1000)
        connect()
        copy()
        assertFalse(service)
        take("away_settled")
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertNull(alarm)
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
        connect()
        copy(entry())
        pass(MINUTE + 300)
        assertTrue(service)
        brainPlays()
        assertFalse(service)
        // Each round of it, and however long it goes on.
        repeat(20) {
            pass(MINUTE)
            brainPlays()
        }
        copy()
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
        assertEquals(0, asked)
        assertEquals(report(), connect())
    }

    @Test fun `a dead link rings it four seconds late`() {
        left(entry(), timer(due = NOW + 5 * MINUTE))
        connect()
        pass(MINUTE + 3999)
        assertEquals(emptyList<String>(), heard())
        pass(1)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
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
        pass(10 * MINUTE)
        assertEquals(0, mouth.started)
    }

    @Test fun `in a conversation the brain keeps a ring back for a gap, and the phone leaves it be`() {
        left(entry())
        connect()
        pass(MINUTE + 200)
        // It is ringing, as the brain sees it, and it says so before the user has heard anything.
        copy(entry(due = NOW + 100))
        assertFalse(service)
        pass(MINUTE)
        assertEquals(0, mouth.started)
        // Lost before anything was heard, it rings from here.
        lose()
        assertEquals(1, asked)
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `a copy from a brain whose clock is a second ahead counts as one after its time`() {
        left(entry())
        connect()
        pass(MINUTE - 1000)
        copy(entry())
        pass(MINUTE)
        assertEquals(0, mouth.started)
        assertFalse(service)
    }

    @Test fun `a copy sent before its time says nothing of a link which died since`() {
        left(entry())
        connect()
        pass(MINUTE - 5000)
        copy(entry())
        pass(5000 + 4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `once the brain rings it here the phone stops, and starts again if the brain is lost`() {
        left(entry())
        connect()
        pass(MINUTE + 5000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        // Slow, but there after all.
        brainPlays()
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
        copy(entry(due = NOW + 100))
        pass(MINUTE)
        assertEquals(1, mouth.started)
        lose()
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
    }

    @Test fun `the brain lost long after its time isn't made up for`() {
        left(entry())
        connect()
        pass(MINUTE)
        brainPlays()
        pass(GRACE + 1)
        lose()
        pass(MINUTE)
        assertEquals(0, mouth.started)
        assertFalse(service)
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
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
        // It is the brain's now, even in the minutes an alarm is silent between its rounds.
        pass(2 * MINUTE)
        assertEquals(2, mouth.started)
        assertEquals(report(), connect())
        // That was another connection, on which the brain has yet to be heard ringing them.
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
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

    @Test fun `one dismissed while the brain takes the report is said the next time, and doesn't ring again`() {
        left(entry())
        pass(MINUTE + 4000)
        connect()
        dismiss()
        copy(entry(due = NOW + 100))
        take("away_settled")
        lose()
        pass(MINUTE)
        assertEquals(1, mouth.started)
        assertEquals(report(dismissed = listOf("alarm-1@1")), connect())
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
        left(entry(), timer(due = NOW + 3000))
        pass(MINUTE + 6000)
        assertEquals(report(rang = listOf("alarm-1@1"), ringing = listOf("alarm-1@1", "timer-2@1")), connect())
        pass(4000)
        assertEquals(listOf("alarm_sound.b.wav", "timer_beep.wav"), heard())
        copy(entry(due = NOW + 100), timer(due = NOW + 3000))
        take("away_settled")
        assertEquals(listOf("timer_beep.wav"), heard())
        brainPlays("timer_beep.wav")
        assertEquals(emptyList<String>(), heard())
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
        restart()
        assertFalse(service)
        assertEquals(report(rang = listOf("alarm-1@1")), connect())
    }

    @Test fun `one gone for longer than it rings has rung out`() {
        left(entry())
        pass(MINUTE + 4000)
        restart(after = RING_LIMIT)
        assertEquals(0, mouth.started)
        assertFalse(service)
        restart()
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
        pass(1000)
        assertEquals(listOf("alarm_sound.b.wav"), heard())
        assertEquals(report(rang = listOf("alarm-1@1", "timer-2@1", "alarm-3@1"), dismissed = listOf("alarm-1@1", "timer-2@1"),
            ringing = listOf("alarm-3@1")), connect())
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
        assertEquals(RingState.TELLING, ringer.state)
        pass(8000)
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
        connect()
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
        assertEquals(emptyList<String>(), heard())
        assertFalse(service)
        // One dismissed elsewhere stops in a call too.
        copy(entry("alarm-3@1", NOW + 2 * MINUTE))
        room.inCall = true
        pass(2 * MINUTE)
        assertTrue(ringer.ringing)
        copy()
        assertFalse(ringer.ringing)
    }

    // The phone's alarm

    @Test fun `the phone's alarm is set for the next one, and for none without one`() {
        left(entry(), timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW, alarm)
        copy(timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW + 2 * MINUTE, alarm)
        copy(entry(), timer(due = NOW + 2 * MINUTE))
        assertEquals(NOW, alarm)
        pass(MINUTE)
        assertEquals(NOW + 2 * MINUTE, alarm)
        copy()
        assertNull(alarm)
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
}
