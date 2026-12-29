package nova.phone.walk

import android.media.AudioAttributes
import android.media.AudioManager
import nova.phone.drive.Phase
import nova.phone.link.Message
import nova.phone.talk.CallMode
import nova.phone.talk.Ear
import nova.phone.talk.Ears
import nova.phone.talk.Face
import nova.phone.talk.Mouth
import nova.phone.talk.Room
import nova.phone.talk.Talk
import nova.phone.wake.Listener
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 100 ms of sound, as a microphone gives it, and the same of none. */
private val PIECE = ByteArray(3200) { 1 }
private val SILENCE = ByteArray(3200)

/** How long the user's headphones took to come when it was tried, in milliseconds. */
private const val COMES = 1100L

/** Longer than the headphones take to be back to music, or are waited for. */
private const val BACK = 4000L

/**
 * What a press on the headphones does on a walk, with the real [Talk], [Ears] and [HeadsetEar] on a pretend clock. The
 * test plays Android, the headphones, the brain and the user. SwitchboardTest has the press from Android on.
 */
class PressTest {
    // What happened to the microphones, the headset and the loudspeaker, in that order.
    private val log = mutableListOf<String>()
    private val faces = mutableListOf<Face>()

    private class Said(val type: String, val fields: Map<String, Any?>, val payload: ByteArray)

    private val said = mutableListOf<Said>()

    private class Due(val at: Long, val what: () -> Unit)

    private var now = 0L
    private val due = mutableListOf<Due>()

    private fun later(wait: Long, what: () -> Unit) {
        due += Due(now + wait, what)
    }

    private inner class PretendHeadset : Headset {
        override var there = true
        override var here = false
        override var back = true
        override var onChanged: () -> Unit = {}
        override var settles = 0L
        var taken = false

        // Whether Android has it, and how many times it was asked for.
        var allowed = true
        var takes = 0

        override fun take(): Boolean {
            assertFalse("Taken twice", taken)
            takes++
            if (!allowed) return false
            log += "headset taken"
            taken = true
            here = false
            back = false
            return true
        }

        override fun letGo() {
            log += "headset let go"
            taken = false
            here = false
        }

        /** Android says that it has come, or that it has gone. */
        fun comes(yes: Boolean = true) {
            here = yes && taken
            onChanged()
            pass()
        }
    }

    private inner class PretendEar(private val name: String) : Ear {
        var works = true
        var open: ((ByteArray) -> Unit)? = null

        override fun open(onPiece: (ByteArray) -> Unit): Boolean {
            assertTrue("Two microphones at once", listOf(own, headsets).all { it.open == null } && !listener.running)
            if (!works) return false
            log += "$name opens"
            open = onPiece
            return true
        }

        override fun close() {
            if (open != null) log += "$name closes"
            open = null
        }
    }

    /** What hears the wake word in the car. */
    private inner class PretendListener : Listener {
        var running = false
        var open: ((ByteArray) -> Unit)? = null

        override fun start() {
            assertTrue("Two microphones at once", listOf(own, headsets).all { it.open == null })
            assertFalse("The headphones are still taken", headset.taken)
            running = true
        }

        override fun stop() {
            running = false
        }

        override fun open(onPiece: (ByteArray) -> Unit): Boolean = error("There was no wake word")

        override fun openNow(onPiece: (ByteArray) -> Unit): Boolean {
            open = onPiece
            return running
        }

        override fun close() {
            open = null
        }
    }

    /** Plays what isn't held, of which the user hears the start. */
    private inner class PretendMouth : Mouth {
        val sounds = linkedMapOf<String, String>()
        private val heard = mutableSetOf<String>()
        var held = false
        override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

        private fun begin(id: String, name: String) {
            sounds[id] = name
            hear()
        }

        private fun hear() {
            if (held) return
            for ((id, name) in sounds) if (heard.add(id)) log += "$name is heard"
        }

        override fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean {
            begin(id, name)
            return true
        }

        override fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean) = begin(id, "reply")
        override fun add(id: String, pcm: ByteArray) {}
        override fun end(id: String) {}
        override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) {}

        override fun hold(on: Boolean) {
            held = on
            hear()
        }

        override fun stop(id: String) = finish(id, stopped = true)

        fun finish(id: String, stopped: Boolean = false) {
            if (sounds.remove(id) != null) onEnded(id, stopped, 0)
        }
    }

    private inner class PretendRoom : Room {
        override var inCall = false
        override val headphones = true
        override var onChanged: () -> Unit = {}
        override var onInterrupted: (Boolean) -> Unit = {}
        override var onTaken: () -> Unit = {}
        var quiet = false

        override fun quietOthers() {
            quiet = true
        }

        override fun letOthersPlay() {
            if (quiet) log += "music plays"
            quiet = false
        }

        override fun buzz() = true
        override fun endBuzz() {}
    }

    private val headset = PretendHeadset()
    private val own: PretendEar = PretendEar("phone's microphone")
    private val headsets: PretendEar = PretendEar("headset's microphone")
    private val listener: PretendListener = PretendListener()
    private val mouth = PretendMouth()
    private val room = PretendRoom()
    private val headsetEar = HeadsetEar(headset, headsets, own, ::later)
    private val ears = Ears(own, listener, headsetEar)
    private val talk = Talk(::send, ears, mouth, room, ::later, { faces += it }, {})

    private fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean {
        said += Said(type, fields, payload)
        return true
    }

    private fun pass(milliseconds: Long = 0) {
        val until = now + milliseconds
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            now = next.at
            next.what()
        }
        now = until
    }

    /** He sets off, and the brain is reached. */
    private fun walk() {
        ears.walk(true)
        talk.driving(true)
        talk.linked(true)
        pass()
        said.clear()
    }

    /** He presses his headphones. While they are taken that hangs up, for them and for Android, and is all that is heard of it. */
    private fun press() {
        if (headset.here) return headset.comes(false)
        talk.tap()
        pass()
    }

    /** "Let's talk" has been answered, and Nova listens with the headphones. */
    private fun converse() {
        walk()
        take("conversation", "on" to true)
        listen("listen-1", open = true)
        headset.comes()
        log.clear()
        said.clear()
    }

    private fun ends() = said.filter { it.type == "audio_end" }.map { it.fields.getValue("reason") }

    private fun take(type: String, vararg fields: Pair<String, Any?>) {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        talk.take(Message(type, json), refused = false)
        pass()
    }

    private fun reply(id: String) = take("play_stream", "id" to id, "rate" to 22050, "channels" to 1, "volume" to 0.5, "kind" to "reply")

    private fun listen(id: String, open: Boolean) = take("listen", "recording" to id, "open" to open)

    private fun hear(from: PretendEar) {
        from.open!!(PIECE)
        pass()
    }

    private fun call(on: Boolean) {
        room.inCall = on
        room.onChanged()
        pass()
    }

    private fun pieces() = said.filter { it.type == "audio" }.map { it.payload }

    /** Everything is as before the press, a moment after whatever ended it. */
    private fun assertGivenBack() {
        assertFalse("The headphones are still taken", headset.taken)
        assertNull(headsets.open)
        assertNull(own.open)
        headset.back = true
        pass(BACK)
        assertFalse(mouth.held)
        assertFalse(headsetEar.holds)
    }

    @Test fun `a press on a walk is a tap, and one with no walk on opens Nova`() {
        for (locked in listOf(true, false)) for (phase in listOf(Phase.WALK, Phase.CAR)) assertEquals(Press.TALK, pressFor(phase, locked))
        // Nothing of Nova's comes up over the lock, and nobody is heard.
        for (phase in listOf(Phase.OFF, Phase.STOPPED)) {
            assertEquals(Press.OPEN, pressFor(phase, locked = false))
            assertEquals(Press.NOTHING, pressFor(phase, locked = true))
        }
    }

    @Test fun `a press in a call does nothing to it`() {
        walk()
        call(true)
        press()
        pass(BACK)
        assertEquals(0, headset.takes)
        assertEquals(emptyList<String>(), log)
        assertEquals(emptyList<String>(), said.map { it.type })
    }

    @Test fun `the listening sound comes once the headset is there, and not before`() {
        walk()
        press()
        assertEquals(listOf("headset taken"), log)
        // The brain hears of it at once, and goes on with what is being said no longer.
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 0, "recording" to "wake-1", "pressed" to true), said.single { it.type == "wake" }.fields)
        pass(COMES)
        assertEquals(listOf("headset taken"), log)
        // Nothing says that he is heard while he isn't.
        assertEquals(Face.THINKING, faces.last())
        headset.comes()
        assertEquals(listOf("headset taken", "headset's microphone opens", "listening.wav is heard"), log)
        assertEquals(Face.LISTENING, faces.last())
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
    }

    @Test fun `the brain has something of a recording at least every two seconds, though the headset takes long`() {
        walk()
        press()
        pass(4900)
        // It counts what it is given, so more would be taken for his silence.
        assertEquals(4, pieces().size)
        for (piece in pieces()) assertArrayEquals(SILENCE, piece)
        headset.comes()
        pass(2000)
        assertEquals(4, pieces().size)
    }

    @Test fun `a headset which doesn't come within five seconds is done without, on the phone's own microphone`() {
        walk()
        press()
        pass(4999)
        assertNull(own.open)
        assertTrue(headset.taken)
        pass(1)
        assertFalse(headset.taken)
        assertEquals(listOf("headset taken", "headset let go", "phone's microphone opens"), log)
        hear(own)
        assertArrayEquals(PIECE, pieces().last())
        // The way of the sound may be the music's again before it is heard.
        headset.back = true
        pass(1000)
        assertEquals("listening.wav is heard", log.last())
        // One which comes after all is nobody's.
        headset.comes()
        assertNull(headsets.open)
        take("stop_listening", "recording" to "wake-1")
        assertGivenBack()
        // The next press tries again.
        press()
        assertEquals(2, headset.takes)
    }

    @Test fun `a headset which Android won't give, or whose microphone fails, is done without at once`() {
        walk()
        headset.allowed = false
        press()
        assertEquals(listOf("listening.wav is heard", "phone's microphone opens"), log)
        assertFalse(mouth.held)
        press()
        assertGivenBack()

        headset.allowed = true
        headsets.works = false
        press()
        headset.comes()
        assertFalse(headset.taken)
        hear(own)
        headset.back = true
        pass(1000)
        press()
        assertGivenBack()
    }

    @Test fun `the headset is let go as soon as he has finished, and kept through a conversation`() {
        walk()
        press()
        headset.comes()
        log.clear()
        take("stop_listening", "recording" to "wake-1")
        assertEquals(listOf("headset's microphone closes", "headset let go"), log)
        // The reply waits until the sound is the music's again, so that its first word isn't lost.
        reply("1")
        pass(400)
        assertFalse("reply is heard" in log)
        headset.back = true
        pass(200)
        assertFalse("reply is heard" in log)
        pass(500)
        assertEquals("reply is heard", log.last())
        mouth.finish("1")
        pass()

        // "Let's talk" has been answered.
        take("conversation", "on" to true)
        listen("listen-1", open = true)
        headset.comes()
        assertEquals(2, headset.takes)
        log.clear()
        for (turn in 1..3) {
            hear(headsets)
            take("stop_listening", "recording" to "listen-$turn")
            // Between his words it is heard by nobody, and Android has to see that it is still wanted.
            val before = pieces().size
            hear(headsets)
            assertEquals(before, pieces().size)
            listen("listen-${turn + 1}", open = true)
            reply("reply-$turn")
            assertEquals("reply is heard", log.last())
            mouth.finish("reply-$turn")
            pass()
        }
        assertTrue(headset.taken)
        assertEquals(List(3) { "reply is heard" }, log)
        take("conversation", "on" to false)
        assertEquals(listOf("headset's microphone closes", "headset let go"), log.takeLast(2))
        assertGivenBack()
        assertEquals(2, headset.takes)
    }

    @Test fun `in the car a press never takes the headset`() {
        ears.listen(true)
        talk.driving(true)
        talk.linked(true)
        pass()
        said.clear()
        talk.woken(ByteArray(0), pressed = true)
        pass()
        assertEquals(0, headset.takes)
        // It says what it was, and is heard from now on with nothing from before.
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 0, "recording" to "wake-1", "pressed" to true), said.single().fields)
        listener.open!!(PIECE)
        pass()
        assertEquals(1, pieces().size)
        // A second one ends nothing, as a second "Hey Nova".
        talk.woken(ByteArray(0), pressed = true)
        pass()
        assertTrue(listener.open != null)
        // Nor does the brain, by itself.
        take("stop_listening", "recording" to "wake-1")
        listen("listen-1", open = false)
        assertEquals(0, headset.takes)
    }

    @Test fun `with no drive on a tap stays on the phone's own microphone`() {
        talk.linked(true)
        press()
        assertEquals(listOf("listening.wav is heard", "phone's microphone opens"), log)
        assertEquals(Face.LISTENING, faces.last())
        press()
        listen("listen-1", open = true)
        assertEquals(0, headset.takes)
    }

    @Test fun `on a walk with no headphones on it is the phone's own microphone, without a wait`() {
        headset.there = false
        walk()
        press()
        assertEquals(listOf("listening.wav is heard", "phone's microphone opens"), log)
        assertEquals(0, headset.takes)
    }

    @Test fun `an answer to a question of Nova's is heard by the headset, once her sound for it`() {
        walk()
        listen("listen-1", open = false)
        take("play_sound", "id" to "7", "name" to "listening.wav", "volume" to 1.0, "kind" to "reply")
        assertEquals(listOf("headset taken"), log)
        headset.comes()
        assertEquals("listening.wav is heard", log.last())
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
    }

    @Test fun `a second press ends what he says, but not before he could begin`() {
        walk()
        press()
        press()
        assertTrue(headset.taken)
        headset.comes()
        hear(headsets)
        press()
        assertEquals(mapOf("reason" to "pressed"), said.last { it.type == "audio_end" }.fields)
        assertGivenBack()
    }

    @Test fun `a press straight after he has finished waits for the headset to have gone, and takes it again`() {
        walk()
        press()
        headset.comes()
        press()
        assertEquals(listOf("pressed"), ends())
        press()
        assertEquals(1, headset.takes)
        assertTrue(mouth.held)
        headset.back = true
        pass(700)
        assertEquals(2, headset.takes)
        // Not a moment in between, in which something would be lost.
        assertTrue(mouth.held)
        headset.comes()
        assertFalse(mouth.held)
        hear(headsets)
        press()
        assertGivenBack()
    }

    @Test fun `a call has the headset at once, wherever it is, and it is asked for again after that`() {
        for (come in listOf(false, true)) for (talks in listOf(false, true)) {
            walk()
            headset.takes = 0
            press()
            if (come) headset.comes()
            if (talks) {
                take("conversation", "on" to true)
                headset.comes()
                take("stop_listening", "recording" to said.last { it.type == "wake" }.fields["recording"])
                assertTrue(headset.taken)
            }
            call(true)
            assertFalse("come: $come, in a conversation: $talks", headset.taken)
            listen("listen-1", open = talks)
            press()
            assertEquals(1, headset.takes)
            assertGivenBack()
            call(false)
            listen("listen-2", open = talks)
            assertEquals(2, headset.takes)
            talk.quit()
            pass()
            assertGivenBack()
            said.clear()
        }
    }

    @Test fun `headphones which are switched off are no press, and nothing goes on by the phone itself`() {
        converse()
        headset.there = false
        headset.comes(false)
        assertFalse(headset.taken)
        reply("1")
        // It is no press, so nothing ends until they have been waited for.
        assertEquals(emptyList<Any?>(), ends())
        assertTrue(headsetEar.holds)
        pass(2900)
        assertEquals(emptyList<Any?>(), ends())
        pass(100)
        assertFalse(headsetEar.holds)
        assertEquals(listOf("pressed"), ends())
        // The phone neither listens in his pocket nor speaks aloud there, for as long as the walk's end may take.
        listen("listen-1", open = true)
        pass(900)
        assertNull(own.open)
        assertFalse("reply is heard" in log)
        assertEquals(1, headset.takes)
        talk.quit()
        ears.walk(false)
        assertGivenBack()
        assertFalse("reply is heard" in log)
    }

    @Test fun `the headset is given back however the walk ends, and whatever became of it`() {
        val ends = mapOf<String, () -> Unit>(
            "the link is lost" to { talk.linked(false) },
            "the talk is stopped" to { talk.quit() },
            "the car comes" to {
                ears.walk(false)
                ears.listen(true)
            },
            "nothing but Nova's last words is left" to {
                talk.lastWords(hush = false)
                ears.walk(false)
            },
        )
        for ((how, end) in ends) for (come in listOf(false, true)) for (talks in listOf(false, true)) {
            val of = "$how, come: $come, in a conversation: $talks"
            walk()
            press()
            if (talks) take("conversation", "on" to true)
            if (come) headset.comes()
            assertTrue(of, headset.taken)
            end()
            pass()
            assertFalse(of, headset.taken)
            // One which was on its way.
            headset.comes()
            assertFalse(of, headset.taken)
            assertNull(of, headsets.open)
            ears.walk(false)
            ears.listen(false)
            talk.quit()
            pass()
            assertGivenBack()
        }
    }

    @Test fun `the music only plays again once it goes to the headphones as music`() {
        walk()
        press()
        headset.comes()
        take("stop_listening", "recording" to "wake-1")
        // There was nothing to answer.
        take("allow", "kind" to "announcement")
        assertFalse("music plays" in log)
        headset.back = true
        pass(BACK)
        assertEquals("music plays", log.last())
    }

    @Test fun `headphones which never say that they are back are waited for three seconds, and a walk's end one more`() {
        walk()
        press()
        headset.comes()
        press()
        reply("1")
        pass(2900)
        assertTrue(headsetEar.holds)
        pass(200)
        // Only now is it asked whether they are still there, and they may be gone.
        assertFalse(headsetEar.holds)
        assertFalse("reply is heard" in log)
        pass(1000)
        assertEquals("reply is heard", log.last())
    }

    // His press while the headphones are taken

    @Test fun `a press while he speaks in a conversation is the end of that, and the next turn has the headset again`() {
        converse()
        hear(headsets)
        press()
        assertEquals(listOf("pressed"), ends())
        assertEquals(listOf("headset's microphone closes", "headset let go"), log)
        // The answer is listened over from its start.
        listen("listen-2", open = true)
        reply("1")
        assertFalse("reply is heard" in log)
        headset.back = true
        pass(700)
        assertEquals(2, headset.takes)
        headset.comes()
        assertEquals(listOf("headset taken", "headset's microphone opens", "reply is heard"), log.takeLast(3))
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
        assertFalse("phone's microphone opens" in log)
    }

    @Test fun `a press over a reply in a conversation stops Nova, who listens with the headset again`() {
        converse()
        reply("1")
        press()
        assertEquals(1, said.count { it.type == "cut_in" })
        assertFalse(mouth.sounds.containsKey("1"))
        assertEquals(emptyList<Any?>(), ends())
        // The recording goes on at the brain meanwhile, and he hears when he may speak.
        assertEquals(Face.THINKING, faces.last())
        headset.back = true
        pass(2100)
        assertEquals(2, pieces().size)
        assertEquals(2, headset.takes)
        assertFalse("listening.wav is heard" in log)
        headset.comes()
        assertEquals(listOf("headset's microphone opens", "listening.wav is heard"), log.takeLast(2))
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
        assertFalse("phone's microphone opens" in log)
    }

    @Test fun `headphones put in half way through a conversation hear him from the next turn on, and never beside the phone`() {
        headset.there = false
        walk()
        take("conversation", "on" to true)
        listen("listen-1", open = true)
        assertEquals(listOf("phone's microphone opens"), log)
        headset.there = true
        reply("1")
        press()
        assertEquals(1, said.count { it.type == "cut_in" })
        pass(COMES)
        headset.comes()
        assertEquals(0, headset.takes)
        // What he cuts in with is in the recording which goes on.
        hear(own)
        assertArrayEquals(PIECE, pieces().last())
        take("stop_listening", "recording" to "listen-1")
        listen("listen-2", open = true)
        headset.comes()
        assertEquals(listOf("phone's microphone closes", "headset taken", "headset's microphone opens"), log.takeLast(3))
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
    }

    @Test fun `a press while a conversation waits says so to the brain, which ends it`() {
        converse()
        press()
        assertEquals(listOf("pressed"), ends())
        take("conversation", "on" to false)
        take("play_sound", "id" to "7", "name" to "not_heard.wav", "volume" to 1.0, "kind" to "reply")
        take("allow", "kind" to "announcement")
        assertGivenBack()
        assertEquals(listOf("not_heard.wav is heard"), log.filter { "heard" in it })
        assertEquals(1, headset.takes)
    }

    @Test fun `a press while Nova thinks in a conversation is a request of its own, by the headset`() {
        converse()
        hear(headsets)
        take("stop_listening", "recording" to "listen-1")
        press()
        assertEquals("wake", said.last().type)
        headset.back = true
        pass(700)
        headset.comes()
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
    }

    @Test fun `a headset which can't be had again ends the conversation, and never the phone's microphone goes on`() {
        for (refused in listOf(true, false)) {
            converse()
            headset.allowed = !refused
            reply("1")
            press()
            headset.back = true
            pass(5800)
            assertEquals("$refused", listOf("pressed"), ends())
            assertNull(own.open)
            assertFalse(headset.taken)
            // Each tries it anew, should the brain ask once more.
            val before = headset.takes
            listen("listen-2", open = true)
            headset.back = true
            pass(700)
            assertEquals(before + 1, headset.takes)
            if (refused) assertEquals(listOf("pressed", "pressed"), ends()) else headset.comes()
            assertEquals(refused, headsets.open == null)
            assertNull(own.open)
            headset.allowed = true
            talk.quit()
            pass()
            assertGivenBack()
        }
    }

    @Test fun `headphones which Android leaves out for a moment are taken again, and he is heard on`() {
        walk()
        press()
        headset.comes()
        headset.there = false
        headset.comes(false)
        headset.there = true
        headset.back = true
        pass(700)
        assertEquals(2, headset.takes)
        headset.comes()
        hear(headsets)
        assertArrayEquals(PIECE, pieces().last())
        assertEquals(emptyList<Any?>(), ends())
        assertFalse("phone's microphone opens" in log)
    }

    @Test fun `a headset which goes as a call begins is no press`() {
        converse()
        reply("1")
        room.inCall = true
        headset.comes(false)
        assertEquals(0, said.count { it.type == "cut_in" })
        pass(BACK)
        assertEquals(1, headset.takes)
        assertNull(own.open)
        assertFalse(headset.taken)
    }

    @Test fun `one which Android says is here before it is has a moment to settle`() {
        walk()
        headset.settles = 500
        press()
        headset.comes()
        pass(400)
        assertFalse("listening.wav is heard" in log)
        pass(100)
        assertEquals("listening.wav is heard", log.last())
        assertEquals(1, log.count { it == "headset's microphone opens" })
    }

    @Test fun `the car which joins in the middle of a press waits for no headphones`() {
        for (come in listOf(false, true)) {
            walk()
            press()
            if (come) headset.comes()
            talk.quit()
            ears.walk(false)
            // Nova's last words of a walk still do, as they go there.
            assertTrue(mouth.held)
            ears.listen(true)
            assertFalse(mouth.held)
            pass(BACK)
            assertFalse(mouth.held)
            ears.listen(false)
        }
        // The next walk has them waited for again.
        walk()
        press()
        assertTrue(mouth.held)
    }

    // The phone's mode, which is a call's as well

    private var mode = AudioManager.MODE_NORMAL
    private val sounds = mutableListOf<Pair<Int, Int>>()
    private val calls = CallMode({ mode }, { sounds }, { now })

    private val callsVoice = AudioAttributes.USAGE_VOICE_COMMUNICATION to AudioAttributes.CONTENT_TYPE_SPEECH

    @Test fun `each mode but the usual one is a call, unless it is Nova's own`() {
        val others = listOf(AudioManager.MODE_RINGTONE, AudioManager.MODE_IN_CALL, AudioManager.MODE_CALL_SCREENING)
        assertFalse(calls.inCall)
        for (each in others + AudioManager.MODE_IN_COMMUNICATION) {
            mode = each
            assertTrue("$each", calls.inCall)
        }
        calls.taken()
        mode = AudioManager.MODE_IN_COMMUNICATION
        assertFalse(calls.inCall)
        // Her own voice goes the same way, and she says so before Android does.
        calls.plays(true)
        assertFalse(calls.inCall)
        sounds += callsVoice
        assertFalse(calls.inCall)
        // Android goes on naming it for a moment.
        calls.plays(false)
        now += 900
        assertFalse(calls.inCall)
        sounds.clear()
        now += 100
        assertFalse(calls.inCall)
        for (each in others) {
            mode = each
            assertTrue("$each", calls.inCall)
        }
    }

    @Test fun `another app's call is known by its voice while the mode is Nova's`() {
        calls.taken()
        mode = AudioManager.MODE_IN_COMMUNICATION
        sounds += AudioAttributes.USAGE_MEDIA to AudioAttributes.CONTENT_TYPE_MUSIC
        assertFalse(calls.inCall)
        // With hers going on as well. Many a call's sound says that it is music, as that is what Android takes it for.
        calls.plays(true)
        sounds += callsVoice
        assertFalse(calls.inCall)
        sounds += AudioAttributes.USAGE_VOICE_COMMUNICATION to AudioAttributes.CONTENT_TYPE_MUSIC
        assertTrue(calls.inCall)
        // Hers is over, and the call goes on.
        calls.plays(false)
        now += 1000
        sounds.removeAt(1)
        assertTrue(calls.inCall)
        // She has given it back for that, and it is the call's.
        calls.given()
        assertTrue(calls.inCall)
        now += 10_000
        sounds.clear()
        assertTrue(calls.inCall)
    }

    @Test fun `what Android still says of the mode as Nova has given it back is no call`() {
        calls.taken()
        mode = AudioManager.MODE_IN_COMMUNICATION
        calls.given()
        now += 1000
        assertFalse(calls.inCall)
        mode = AudioManager.MODE_NORMAL
        assertFalse(calls.inCall)
        // Hers is over, so this is one.
        mode = AudioManager.MODE_IN_COMMUNICATION
        assertTrue(calls.inCall)
        // Nor does one which she never had count as given back.
        mode = AudioManager.MODE_NORMAL
        calls.given()
        mode = AudioManager.MODE_IN_COMMUNICATION
        assertTrue(calls.inCall)
    }
}
