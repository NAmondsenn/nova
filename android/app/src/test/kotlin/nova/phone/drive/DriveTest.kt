package nova.phone.drive

import nova.phone.link.Message
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.util.Base64

private const val SECOND = 1000L
private const val MINUTE = 60 * SECOND

/**
 * Each test plays the user, the car and the brain, on a pretend clock. Drive's one thread is this one: whatever is
 * handed to it runs when the test lets time pass, if only none of it.
 */
class DriveTest {
    @get:Rule val folder = TemporaryFolder()

    private class Due(val at: Long, val what: () -> Unit)

    private var now = 1_000_000L
    private val due = mutableListOf<Due>()

    // Whether there is a connection, and what was sent on it since the test last asked.
    private var linked = false
    private val sent = mutableListOf<Pair<String, Map<String, Any?>>>()

    private val phases = mutableListOf<Phase>()
    private var parted = 0
    private var kept: Limits? = null
    private var keeps = 0

    // What came of the brain's challenges: whose, and how to answer.
    private val challenges = mutableListOf<Triple<String, ByteArray, (ByteArray?) -> Unit>>()
    private var noKey = 0

    // Whether one of the app's screens is in front.
    private var inFront = true

    private lateinit var drive: Drive

    /** What the switchboard does as the app starts. */
    @Before fun make() {
        drive = Drive({ now }, { wait, what -> due += Due(now + wait, what) }, { type, fields ->
            if (linked) sent += type to fields
            linked
        }, phases::add, { parted++ }, { kept }, {
            kept = it
            keeps++
        })
        drive.onChallenge = { how, challenge, answer -> challenges += Triple(how, challenge, answer) }
        drive.onNoKey = { noKey++ }
        drive.inFront = { inFront }
    }

    private fun pass(milliseconds: Long = 0) {
        val until = now + milliseconds
        while (true) {
            // The first of those due at the same moment, as they were handed over in that order.
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            now = maxOf(now, next.at)
            next.what()
        }
        now = until
    }

    /** What was sent since the last look, as it was. */
    private fun sentNow() = sent.toList().also { sent.clear() }

    /** A connection has been made, on a drive if there is one now. */
    private fun connect() {
        linked = true
        drive.connected(drive.phase.how != null)
        pass()
    }

    private fun lose() {
        linked = false
        drive.lost()
        pass()
    }

    private fun say(type: String, vararg fields: Pair<String, Any?>) {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        drive.take(Message(type, json))
        pass()
    }

    private fun start(carHere: Boolean) {
        drive.start(carHere)
        pass()
    }

    private fun car(here: Boolean) {
        drive.car(here)
        pass()
    }

    private fun headset(here: Boolean) {
        drive.headset(here)
        pass()
    }

    private fun end() {
        drive.end()
        pass()
    }

    private fun challenge(bytes: ByteArray = ByteArray(32) { 7 }) =
        say("drive_challenge", "challenge" to Base64.getEncoder().encodeToString(bytes))

    /** He has started a drive in the car, and his fingerprint has unlocked big things on it. */
    private fun unlocked() {
        start(carHere = true)
        connect()
        challenge()
        challenges.single().third(byteArrayOf(1))
        pass()
        say("drive", "on" to true, "big" to true)
        assertTrue(drive.big)
        sent.clear()
    }

    private val ask = "drive_ask" to mapOf<String, Any?>()
    private val pause = "drive_pause" to mapOf<String, Any?>()
    private val ending = "drive_ending" to mapOf<String, Any?>()
    private fun resume(big: Boolean) = "drive_resume" to mapOf<String, Any?>("big" to big)
    private fun over(aloud: Boolean) = "drive_end" to mapOf<String, Any?>("aloud" to aloud)

    @Test fun `the car back within the stop carries on by itself, and after it stays off`() {
        unlocked()
        car(false)
        assertEquals(Phase.STOPPED, drive.phase)
        assertEquals(listOf(pause), sentNow())
        lose()
        pass(15 * MINUTE - 1)
        car(true)
        assertEquals(Phase.CAR, drive.phase)
        connect()
        assertEquals(listOf(resume(big = true)), sentNow())

        car(false)
        lose()
        pass(15 * MINUTE)
        assertEquals(Phase.OFF, drive.phase)
        car(true)
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(listOf(Phase.CAR, Phase.STOPPED, Phase.CAR, Phase.STOPPED, Phase.OFF), phases)
        // He may be anywhere, so nothing is said of it.
        sent.clear()
        connect()
        assertEquals(listOf(over(aloud = false)), sentNow())
    }

    @Test fun `a stop which ran out while the phone slept is over all the same as the car comes back`() {
        unlocked()
        car(false)
        lose()
        // Nothing runs then, and the clock goes on.
        due.clear()
        now += 16 * MINUTE
        car(true)
        assertEquals(listOf(Phase.CAR, Phase.STOPPED, Phase.OFF), phases)
    }

    @Test fun `no car at the start is a walk, and joining the car makes it a drive`() {
        car(true)
        assertEquals(Phase.OFF, drive.phase)
        start(carHere = false)
        assertEquals(Phase.WALK, drive.phase)
        connect()
        say("drive_challenge", "challenge" to Base64.getEncoder().encodeToString(ByteArray(32)))
        assertEquals("walk", challenges.single().first)
        say("drive", "on" to true, "big" to true)
        sent.clear()
        car(true)
        assertEquals(Phase.CAR, drive.phase)
        // What was unlocked on the walk stays so.
        connect()
        assertEquals(listOf(resume(big = true)), sentNow())
        // Its time no longer counts, nor do the headphones.
        headset(true)
        headset(false)
        pass(3 * 60 * MINUTE)
        assertEquals(Phase.CAR, drive.phase)
    }

    /** He taps Hands-free mode with the car still off, and is asked for his finger, and then the ignition comes on. */
    private fun ignition(after: Long, link: Long = 0, before: () -> Unit) {
        sent.clear()
        start(carHere = false)
        connect()
        assertEquals(listOf(ask), sentNow())
        before()
        pass(after)
        sent.clear()
        car(true)
        lose()
        pass(link)
        connect()
    }

    @Test fun `the ignition coming on in the middle of the question has it asked once more`() {
        ignition(after = 20 * SECOND) { challenge() }
        assertEquals(listOf(ask), sentNow())
        // What he answers the first with now is for a link which has gone.
        challenges.last().third(byteArrayOf(1))
        pass()
        assertEquals(emptyList<Any>(), sentNow())
        challenge()
        assertEquals("car", challenges.last().first)
        // Only the once.
        lose()
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
    }

    @Test fun `it is asked once more too if the brain hadn't answered yet`() {
        ignition(after = 2 * SECOND) {}
        assertEquals(listOf(ask), sentNow())
    }

    @Test fun `it isn't once he has answered, or there was nothing to ask with`() {
        ignition(after = 10 * SECOND) {
            challenge()
            challenges.last().third(null)
        }
        assertEquals(listOf(resume(big = false)), sentNow())
        end()
        say("drive", "on" to false, "big" to false)
        ignition(after = 10 * SECOND) {
            challenge()
            challenges.last().third(byteArrayOf(1))
            pass()
            say("drive", "on" to true, "big" to true)
        }
        assertEquals(listOf(resume(big = true)), sentNow())
        end()
        say("drive", "on" to false, "big" to false)
        ignition(after = 10 * SECOND) { say("drive", "on" to true, "big" to false, "why" to "no_key") }
        assertEquals(listOf(resume(big = false)), sentNow())
    }

    @Test fun `nor is it once he may be driving, or with none of the app's screens in front`() {
        fun over() {
            assertEquals(listOf(resume(big = false)), sentNow())
            end()
            say("drive", "on" to false, "big" to false)
        }
        // A minute after his tap, or once the link has taken its time.
        ignition(after = 61 * SECOND) { challenge() }
        over()
        ignition(after = 58 * SECOND, link = 3 * SECOND) { challenge() }
        over()
        ignition(after = 10 * SECOND, link = 6 * SECOND) { challenge() }
        over()
        inFront = false
        ignition(after = 10 * SECOND) { challenge() }
        over()
    }

    @Test fun `only a stop which ran out is said to have ended by itself`() {
        unlocked()
        car(false)
        assertFalse(drive.ranOut)
        pass(15 * MINUTE)
        assertEquals(Phase.OFF, drive.phase)
        assertTrue(drive.ranOut)
        start(carHere = false)
        assertFalse(drive.ranOut)
        // Its time runs out as well, which Nova says aloud.
        pass(60 * MINUTE)
        assertEquals(Phase.OFF, drive.phase)
        assertFalse(drive.ranOut)
        start(carHere = true)
        car(false)
        end()
        assertFalse(drive.ranOut)
    }

    @Test fun `whoever shows it hears of the headphones`() {
        start(carHere = false)
        val seen = mutableListOf<Boolean>()
        drive.onChanged = { seen += drive.headset }
        headset(false)
        headset(true)
        headset(true)
        assertEquals(listOf(true), seen)
    }

    @Test fun `a walk ends as the headphones go, or at its time, and asks five minutes before`() {
        headset(true)
        start(carHere = false)
        connect()
        say("drive", "on" to true, "big" to false, "why" to "no_key")
        sent.clear()
        pass(55 * MINUTE - 1)
        assertEquals(emptyList<Any>(), sentNow())
        pass(1)
        assertEquals(listOf(ending), sentNow())
        pass(5 * MINUTE - 1)
        assertEquals(Phase.WALK, drive.phase)
        assertEquals(emptyList<Any>(), sentNow())
        pass(1)
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(listOf(over(aloud = true)), sentNow())
        assertEquals(Parting.TO_SAY, drive.parting)
        say("drive", "on" to false, "big" to false)

        start(carHere = false)
        connect()
        sent.clear()
        headset(false)
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(listOf(over(aloud = false)), sentNow())
        assertEquals(Parting.SILENT, drive.parting)
        say("drive", "on" to false, "big" to false)

        // With none on from the start there are none to go.
        start(carHere = false)
        headset(false)
        assertEquals(Phase.WALK, drive.phase)
    }

    @Test fun `a yes gives another walk's length, and with no link it ends on time`() {
        start(carHere = false)
        connect()
        pass(56 * MINUTE)
        sent.clear()
        say("drive_longer")
        pass(59 * MINUTE - 1)
        assertEquals(emptyList<Any>(), sentNow())
        // It is asked again before the end of that.
        pass(1)
        assertEquals(listOf(ending), sentNow())
        say("drive_longer")
        lose()
        pass(65 * MINUTE - 1)
        assertEquals(Phase.WALK, drive.phase)
        pass(1)
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(Parting.NONE, drive.parting)
        // Nor does a yes which comes too late begin another.
        say("drive_longer")
        assertEquals(Phase.OFF, drive.phase)
    }

    @Test fun `a walk's last question is asked as soon as there is a link, if there was none`() {
        start(carHere = false)
        pass(57 * MINUTE)
        connect()
        assertEquals(listOf(resume(big = false), ending), sentNow())
        // The link had perhaps died before that got through, which can take a while to be seen.
        pass(19 * SECOND)
        lose()
        connect()
        assertEquals(listOf(resume(big = false), ending), sentNow())
        pass(21 * SECOND)
        lose()
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
    }

    @Test fun `a drive started with no link listens at once and leaves big false`() {
        start(carHere = true)
        assertEquals(listOf(Phase.CAR), phases)
        assertFalse(drive.big)
        pass(5 * SECOND + 1)
        connect()
        // He may have set off, and no fingerprint is ever asked for by itself then.
        assertEquals(listOf(resume(big = false)), sentNow())
        assertFalse(drive.big)
    }

    @Test fun `only the first connection asks for the fingerprint, and only within five seconds of the start`() {
        start(carHere = true)
        pass(5 * SECOND)
        connect()
        assertEquals(listOf(ask), sentNow())
        lose()
        pass(SECOND)
        connect()
        // The brain has locked big things as it was asked, and was never answered.
        assertEquals(listOf(resume(big = false)), sentNow())
    }

    @Test fun `a challenge is handed over with how he travels, and its answer goes out once, on the connection it came on`() {
        start(carHere = true)
        connect()
        sent.clear()
        challenge(ByteArray(32) { it.toByte() })
        val (how, bytes, answer) = challenges.single()
        assertEquals("car", how)
        assertArrayEquals(ByteArray(32) { it.toByte() }, bytes)
        answer(byteArrayOf(1, 2, 3))
        answer(byteArrayOf(1, 2, 3))
        pass()
        assertEquals(listOf("drive_start" to mapOf<String, Any?>("how" to "car", "signature" to "AQID")), sentNow())
        assertFalse(drive.big)
        say("drive", "on" to true, "big" to true)
        assertTrue(drive.big)

        drive.unlock()
        pass()
        challenge()
        lose()
        connect()
        sent.clear()
        challenges.last().third(byteArrayOf(4))
        pass()
        assertEquals(emptyList<Any>(), sentNow())
    }

    @Test fun `a challenge nobody asked for, or which comes late or senseless, asks for no fingerprint`() {
        challenge()
        start(carHere = true)
        pass(10 * SECOND)
        connect()
        challenge()
        assertEquals(0, challenges.size)
        drive.unlock()
        pass()
        assertEquals(ask, sentNow().last())
        for (senseless in listOf("", "not base64!", "AAEC", null, 5)) say("drive_challenge", "challenge" to senseless)
        assertEquals(0, challenges.size)
        drive.unlock()
        pass(6 * SECOND)
        // He has put the phone back and driven on.
        challenge()
        assertEquals(0, challenges.size)
    }

    @Test fun `big things are as the brain last said, and locked again while they are being unlocked`() {
        start(carHere = true)
        connect()
        say("drive", "on" to true, "big" to false, "why" to "refused")
        assertFalse(drive.big)
        sent.clear()
        drive.unlock()
        pass()
        assertEquals(listOf(ask), sentNow())
        challenge()
        challenges.single().third(byteArrayOf(1))
        pass()
        say("drive", "on" to true, "big" to true)
        assertTrue(drive.big)
        // One which is lost and found again leaves it so, until the brain says that it has forgotten.
        lose()
        assertTrue(drive.big)
        sent.clear()
        connect()
        assertEquals(listOf(resume(big = true)), sentNow())
        say("drive", "on" to true, "big" to false, "why" to "restarted")
        assertFalse(drive.big)
        // Unlocking with no link, or with no drive in the car or on foot, asks nothing.
        lose()
        drive.unlock()
        pass()
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
        car(false)
        sent.clear()
        drive.unlock()
        pass()
        assertEquals(emptyList<Any>(), sentNow())
    }

    @Test fun `turned off by him big things are locked at once, and stay so on the next connection`() {
        unlocked()
        drive.relock()
        pass()
        assertFalse(drive.big)
        assertEquals(listOf(resume(big = false)), sentNow())
        assertEquals(1, challenges.size)
        say("drive", "on" to true, "big" to false)
        assertFalse(drive.big)
        lose()
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
        // It takes his fingerprint to have them back.
        drive.unlock()
        pass()
        assertEquals(listOf(ask), sentNow())
    }

    @Test fun `turned off with no link they are locked here, and through a stop or with no drive nothing is said`() {
        unlocked()
        lose()
        drive.relock()
        pass()
        assertFalse(drive.big)
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
        car(false)
        sent.clear()
        drive.relock()
        pass()
        end()
        sent.clear()
        drive.relock()
        pass()
        assertEquals(emptyList<Any>(), sentNow())
    }

    @Test fun `an answer which was on its way as he turned it off doesn't turn it on again`() {
        unlocked()
        lose()
        connect()
        drive.relock()
        pass()
        assertEquals(listOf(resume(big = true), resume(big = false)), sentNow())
        // To what the phone said as it connected.
        say("drive", "on" to true, "big" to true)
        assertFalse(drive.big)
        // The brain may never have heard that it is off, so the next connection has to say so.
        lose()
        connect()
        assertEquals(listOf(resume(big = false)), sentNow())
    }

    @Test fun `nor does the answer to his fingerprint once he is asked for another`() {
        start(carHere = true)
        connect()
        challenge()
        challenges.single().third(byteArrayOf(1))
        pass()
        // The switch still shows it off, so he taps again. The brain locks as it hears of that.
        drive.unlock()
        pass()
        say("drive", "on" to true, "big" to true)
        assertFalse(drive.big)
        challenge(ByteArray(32) { 8 })
        assertEquals(2, challenges.size)
        challenges.last().third(null)
        pass()
        assertFalse(drive.big)
    }

    @Test fun `the brain's answer to a pause doesn't lock what was unlocked`() {
        unlocked()
        car(false)
        assertEquals(Parting.SILENT, drive.parting)
        assertEquals(0, parted)
        say("drive", "on" to true, "big" to false)
        assertEquals(Parting.NONE, drive.parting)
        assertEquals(1, parted)
        // As the app is opened in the stop. The brain takes a connection without a drive for a pause as well.
        lose()
        connect()
        assertEquals(listOf(pause), sentNow())
        say("drive", "on" to true, "big" to false, "why" to "no_key")
        car(true)
        connect()
        assertEquals(listOf(resume(big = true)), sentNow())
    }

    @Test fun `a pause waits a second for its answer, and no longer than there is a link`() {
        unlocked()
        car(false)
        pass(SECOND - 1)
        assertEquals(0, parted)
        pass(1)
        assertEquals(1, parted)
        car(true)
        connect()
        car(false)
        lose()
        assertEquals(2, parted)
        car(true)
        // Nothing waits any more with no link to be answered on.
        car(false)
        assertEquals(Parting.NONE, drive.parting)
        assertEquals(2, parted)
    }

    @Test fun `the brain's drive off ends it here`() {
        unlocked()
        // What crossed it would have begun another there.
        drive.unlock()
        pass()
        assertEquals(listOf(ask), sentNow())
        drive.talking(true)
        say("drive", "on" to false, "big" to false, "why" to "said")
        assertEquals(Phase.OFF, drive.phase)
        assertFalse(drive.big)
        assertEquals(Parting.SAID, drive.parting)
        say("drive", "on" to true, "big" to false)
        say("drive_longer")
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(emptyList<Any>(), sentNow())
        // Until Nova has said the last of it.
        assertEquals(0, parted)
        drive.talking(false)
        assertEquals(1, parted)
        lose()
        connect()
        assertEquals(listOf(over(aloud = false)), sentNow())
        say("drive", "on" to false, "big" to false)

        // One which crossed nothing leaves nothing to say, in a stop too.
        unlockedAgain()
        car(false)
        lose()
        connect()
        say("drive", "on" to false, "big" to false)
        assertEquals(Phase.OFF, drive.phase)
        lose()
        sent.clear()
        connect()
        assertEquals(emptyList<Any>(), sentNow())
    }

    private fun unlockedAgain() {
        challenges.clear()
        lose()
        unlocked()
    }

    @Test fun `the end he asks for is said aloud, and its link kept until Nova has said it`() {
        unlocked()
        end()
        assertEquals(listOf(Phase.CAR, Phase.OFF), phases)
        assertFalse(drive.big)
        assertEquals(listOf(over(aloud = true)), sentNow())
        assertEquals(Parting.TO_SAY, drive.parting)
        pass(3 * SECOND)
        drive.talking(true)
        // She speaks for longer than the brain had to answer.
        pass(4 * SECOND)
        assertEquals(0, parted)
        drive.talking(false)
        pass(SECOND)
        assertEquals(0, parted)
        say("drive", "on" to false, "big" to false)
        assertEquals(1, parted)
        assertEquals(Parting.NONE, drive.parting)
        lose()
        connect()
        assertEquals(emptyList<Any>(), sentNow())
    }

    @Test fun `an end the brain doesn't answer lets go of the link in five seconds, and is said again on the next`() {
        unlocked()
        end()
        pass(5 * SECOND - 1)
        assertEquals(0, parted)
        pass(1)
        assertEquals(1, parted)
        sent.clear()
        repeat(2) {
            lose()
            connect()
            assertEquals(listOf(over(aloud = false)), sentNow())
        }
        say("drive", "on" to false, "big" to false)
        lose()
        connect()
        assertEquals(emptyList<Any>(), sentNow())
    }

    @Test fun `nothing keeps the link of a drive which is over for more than twenty seconds`() {
        unlocked()
        end()
        drive.talking(true)
        say("drive", "on" to false, "big" to false)
        pass(20 * SECOND - 1)
        assertEquals(0, parted)
        pass(1)
        assertEquals(1, parted)
        pass(MINUTE)
        assertEquals(1, parted)

        // Nor if she stops just before that, and the brain is still to answer.
        lose()
        connect()
        start(carHere = true)
        connect()
        end()
        drive.talking(true)
        pass(18 * SECOND)
        drive.talking(false)
        pass(2 * SECOND - 1)
        assertEquals(1, parted)
        pass(1)
        assertEquals(2, parted)
    }

    @Test fun `an end which was never answered doesn't end the drive after it`() {
        unlocked()
        lose()
        end()
        assertEquals(Parting.NONE, drive.parting)
        start(carHere = true)
        connect()
        assertEquals(listOf(over(aloud = false), ask), sentNow())
        // The answer to that end.
        say("drive", "on" to false, "big" to false)
        assertEquals(Phase.CAR, drive.phase)
        challenge()
        assertEquals(2, challenges.size)
        say("drive", "on" to true, "big" to true)
        assertTrue(drive.big)
        // The next is about this one.
        say("drive", "on" to false, "big" to false, "why" to "said")
        assertEquals(Phase.OFF, drive.phase)
    }

    @Test fun `starting again while the last is still said to be over begins at once`() {
        unlocked()
        end()
        start(carHere = true)
        assertEquals(Phase.CAR, drive.phase)
        assertEquals(Parting.NONE, drive.parting)
        pass(MINUTE)
        // Only the phase says that the link is to be another.
        assertEquals(0, parted)
    }

    @Test fun `a changed limit counts for the drive which is on, and is kept for the next`() {
        unlocked()
        car(false)
        lose()
        pass(10 * MINUTE)
        drive.limits(stopMinutes = 12, walkMinutes = 20)
        pass(2 * MINUTE - 1)
        assertEquals(Phase.STOPPED, drive.phase)
        pass(1)
        assertEquals(Phase.OFF, drive.phase)
        assertEquals(Limits(12, 20), kept)

        // The app has been started again since, and there is no link.
        make()
        start(carHere = false)
        pass(20 * MINUTE - 1)
        // Which the brain says again and again.
        drive.limits(stopMinutes = 12, walkMinutes = 20)
        assertEquals(1, keeps)
        assertEquals(Phase.WALK, drive.phase)
        drive.limits(stopMinutes = 12, walkMinutes = 30)
        connect()
        sent.clear()
        // It had been about to end, and now has five minutes to go only after another five.
        pass(5 * MINUTE)
        assertEquals(emptyList<Any>(), sentNow())
        pass(1)
        assertEquals(listOf(ending), sentNow())
        assertEquals(Phase.WALK, drive.phase)
        // One which is already past ends it.
        drive.limits(stopMinutes = 12, walkMinutes = 10)
        assertEquals(Phase.OFF, drive.phase)
    }

    @Test fun `the limits are read back as they were kept, and what makes no sense isn't taken`() {
        val file = File(folder.root, "drive.json")
        assertNull(readLimits(file))
        writeLimits(file, Limits(20, 90))
        assertEquals(Limits(20, 90), readLimits(file))
        file.writeText("half of it {")
        assertNull(readLimits(file))
        for (senseless in listOf("{}", """{"stop_minutes": 0, "walk_minutes": 60}""", """{"stop_minutes": 15}""",
            """{"stop_minutes": "15", "walk_minutes": 60}""", """{"stop_minutes": 15, "walk_minutes": 1e9}""")) {
            assertNull(senseless, limitsIn(JSONObject(senseless)))
        }
    }

    @Test fun `with no key at the brain one is asked for, and nothing is unlocked by itself once it is kept`() {
        start(carHere = true)
        connect()
        say("drive", "on" to true, "big" to false, "why" to "no_key")
        assertEquals(1, noKey)
        sent.clear()
        drive.key(byteArrayOf(1, 2, 3))
        pass()
        assertEquals(listOf("drive_key" to mapOf<String, Any?>("key" to "AQID")), sentNow())
        assertTrue(drive.keyWaits)
        pass(10 * MINUTE)
        say("drive", "on" to true, "big" to false)
        assertFalse(drive.keyWaits)
        assertEquals(emptyList<Any>(), sentNow())
        // One which he turned down.
        drive.key(byteArrayOf(1, 2, 3))
        pass()
        say("drive", "on" to true, "big" to false, "why" to "no_key")
        assertFalse(drive.keyWaits)
        assertEquals(1, noKey)
    }

    @Test fun `what is asked of it outside its place does nothing`() {
        end()
        car(false)
        headset(false)
        drive.unlock()
        connect()
        say("drive", "on" to true, "big" to true)
        say("drive", "on" to "x")
        say("drive")
        assertEquals(emptyList<Phase>(), phases)
        assertFalse(drive.big)
        assertEquals(emptyList<Any>(), sentNow())
        start(carHere = true)
        start(carHere = false)
        assertEquals(listOf(Phase.CAR), phases)
    }

    @Test fun `there is a drive from the moment it is asked for, so that its service has something to run for`() {
        assertFalse(drive.on)
        drive.start(carHere = true)
        assertTrue(drive.on)
        assertEquals(Phase.OFF, drive.phase)
        pass()
        assertTrue(drive.on)
        car(false)
        assertTrue(drive.on)
        // Pressed twice, it is the one drive all the same.
        drive.start(carHere = true)
        pass()
        end()
        assertFalse(drive.on)
        // Ended and started again before either has been done.
        drive.start(carHere = false)
        drive.end()
        drive.start(carHere = false)
        assertTrue(drive.on)
        pass()
        assertEquals(Phase.WALK, drive.phase)
        assertTrue(drive.on)
    }

    @Test fun `a key waits from when it was sent until he has settled it, or the link has gone`() {
        var changes = 0
        start(carHere = true)
        drive.key(byteArrayOf(1))
        pass()
        assertFalse(drive.keyWaits)
        connect()
        say("drive", "on" to true, "big" to false, "why" to "no_key")
        drive.onChanged = { changes++ }
        drive.key(byteArrayOf(1))
        pass()
        assertTrue(drive.keyWaits)
        assertEquals(1, changes)
        // Said by himself of the drive, which settles nothing.
        say("drive", "on" to true, "big" to false, "why" to "said")
        assertTrue(drive.keyWaits)
        for (why in listOf("no_key", null)) {
            say("drive", "on" to true, "big" to false, "why" to why)
            assertFalse(drive.keyWaits)
            drive.key(byteArrayOf(1))
            pass()
            assertTrue(drive.keyWaits)
        }
        lose()
        assertFalse(drive.keyWaits)
        assertEquals(6, changes)
    }
}
