package nova.phone.talk

import nova.phone.link.Message
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** 100 ms of sound, as the ear gives it. */
private val PIECE = ByteArray(3200) { 1 }

/** What was heard just before a wake, as the listening gives it. */
private val PRE_ROLL = ByteArray(9600) { 2 }

/** The brain's own recording of not being reached. */
private val WORDS = byteArrayOf(1, 2, 3, 4)

/**
 * Each test plays the brain, the user and the room, on a pretend clock. Talk's one thread is this
 * one: whatever it is handed runs when the test lets time pass, if only none of it.
 */
class TalkTest {
    // What Talk did to everything round it, in the order it did it.
    private val log = mutableListOf<String>()
    private val faces = mutableListOf<Face>()
    private val busy = mutableListOf<Boolean>()

    private class Said(val type: String, val fields: Map<String, Any?>, val payload: ByteArray)

    private val said = mutableListOf<Said>()

    // Whether what is sent goes.
    private var reachable = true

    private class Due(val at: Long, val what: () -> Unit)

    private var now = 0L
    private val due = mutableListOf<Due>()

    private inner class PretendEar : Ear {
        var works = true
        var opened = 0
        var open: ((ByteArray) -> Unit)? = null

        // The last it was opened with, for a piece which comes late.
        var last: (ByteArray) -> Unit = {}

        // How many of the recordings were to begin where the wake word was.
        var woken = 0

        override fun open(onPiece: (ByteArray) -> Unit): Boolean {
            assertNull("The microphone was opened twice", open)
            if (!works) return false
            log += "ear opens"
            opened++
            open = onPiece
            last = onPiece
            return true
        }

        override fun openWoken(onPiece: (ByteArray) -> Unit): Boolean {
            woken++
            return open(onPiece)
        }

        override fun close() {
            if (open != null) log += "ear closes"
            open = null
        }
    }

    private class Sound(val name: String, val rings: Boolean, val volume: Float, var paused: Boolean) {
        var pcm = ByteArray(0)
        var ended = false
        val set = mutableListOf<List<Any?>>()
    }

    private inner class PretendMouth : Mouth {
        val sounds = mutableMapOf<String, Sound>()
        var held = false
        override var onEnded: (id: String, stopped: Boolean, position: Long) -> Unit = { _, _, _ -> }

        override fun sound(id: String, name: String, rings: Boolean, volume: Float, start: Double, length: Double?): Boolean {
            if (!name.endsWith(".wav")) return false
            log += "sound $name"
            sounds[id] = Sound(name, rings, volume, paused = false)
            return true
        }

        override fun stream(id: String, rings: Boolean, rate: Int, channels: Int, volume: Float, paused: Boolean) {
            log += "stream $id"
            sounds[id] = Sound("$rate/$channels", rings, volume, paused)
        }

        override fun add(id: String, pcm: ByteArray) {
            sounds.getValue(id).pcm += pcm
        }

        override fun end(id: String) {
            sounds.getValue(id).ended = true
        }

        override fun set(id: String, paused: Boolean?, volume: Float?, fade: Double?) {
            if (paused != null) sounds.getValue(id).paused = paused
            if (volume != null) sounds.getValue(id).set.add(listOf(volume, fade))
        }

        override fun hold(on: Boolean) {
            held = on
        }

        override fun stop(id: String) {
            log += "stop $id"
            finish(id, stopped = true, position = 0)
        }

        fun finish(id: String, stopped: Boolean, position: Long) {
            sounds.remove(id)
            onEnded(id, stopped, position)
        }
    }

    private inner class PretendRoom : Room {
        override var inCall = false
        override var headphones = false
        override var mapSpeaking = false
        override var othersPlaying = false
        var watched = false
        override var onChanged: () -> Unit = {}
        override var onInterrupted: (Boolean) -> Unit = {}
        override var onTaken: () -> Unit = {}
        var quiet = false

        override fun quietOthers() {
            if (!quiet) log += "others quiet"
            quiet = true
        }

        override fun letOthersPlay() {
            if (quiet) log += "others play"
            quiet = false
        }

        override fun watchOthers(on: Boolean) {
            assertTrue("Said twice", on != watched)
            watched = on
        }

        override fun buzz(): Boolean = error("Only what rings buzzes")
        override fun endBuzz() = error("Only what rings buzzes")
    }

    private val ear = PretendEar()
    private val mouth = PretendMouth()
    private val room = PretendRoom()
    private val talk = Talk(this::send, ear, mouth, room, { wait, what -> due += Due(now + wait, what) }, { faces += it }, { busy += it })

    private fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean {
        if (!reachable) return false
        log += type
        said += Said(type, fields, payload)
        return true
    }

    private fun pass(milliseconds: Long = 0) {
        val until = now + milliseconds
        while (true) {
            // The first of those due at the same moment, as they were handed over in that order.
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            now = next.at
            next.what()
        }
        now = until
    }

    private fun tap() {
        talk.tap()
        pass()
    }

    /** The wake word is heard, with 300 ms of sound from before it. */
    private fun wake() {
        talk.woken(PRE_ROLL)
        pass()
    }

    /** As [connect], in the car. */
    private fun connectInCar() {
        talk.driving(true)
        connect()
    }

    /** The map gives a direction aloud, or has given it. */
    private fun direction(on: Boolean) {
        room.mapSpeaking = on
        room.onChanged()
        pass()
    }

    /** Another app plays its music, or no longer does. */
    private fun music(on: Boolean) {
        room.othersPlaying = on
        room.onChanged()
        pass()
    }

    /** What the brain was told of that, in order. */
    private fun toldOfMusic() = said.filter { it.type == "playing" }.map { it.fields.getValue("on") }

    private fun linked(yes: Boolean) {
        talk.linked(yes)
        pass()
    }

    private fun take(type: String, vararg fields: Pair<String, Any?>, payload: ByteArray = ByteArray(0), refused: Boolean = false) {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        talk.take(Message(type, json, payload), refused)
        pass()
    }

    /** Has the microphone hear so many pieces, in the time they take. */
    private fun hear(pieces: Int = 1) = repeat(pieces) {
        ear.open!!(PIECE)
        pass(100)
    }

    /** The brain is reached, and has said how loud things are. Nothing before this is of interest. */
    private fun connect() {
        linked(true)
        take("state", "volumes" to mapOf("general" to 0.6, "alarm" to 0.8, "music" to 0.4), "muted" to false)
        forget()
    }

    private fun forget() {
        log.clear()
        said.clear()
        faces.clear()
        busy.clear()
    }

    private fun reply(id: String, kind: String = "reply") =
        take("play_stream", "id" to id, "rate" to 22050, "channels" to 1, "volume" to 0.5, "kind" to kind, "paused" to false)

    private fun finish(id: String, position: Long = 48_000) {
        mouth.finish(id, stopped = false, position = position)
        pass()
    }

    private fun converse() {
        take("conversation", "on" to true)
        take("listen", "recording" to "listen-1", "open" to true)
    }

    private fun call(on: Boolean) {
        room.inCall = on
        room.onChanged()
        pass()
    }

    private fun map(speaks: Boolean) {
        room.onInterrupted(speaks)
        pass()
    }

    private fun quit() {
        talk.quit()
        pass()
    }

    /** Nothing goes on here after quit, and nothing comes to as the app drops the link. */
    private fun assertOver() {
        assertOverNow()
        // What the brain sent before it knew.
        take("listen", "recording" to "listen-9", "open" to true)
        reply("99")
        assertEquals(Face.IDLE, faces.last())
        linked(false)
        pass(10_000)
        assertOverNow()
        assertEquals(0, cantReach())
    }

    private fun assertOverNow() {
        assertNull(ear.open)
        // The tap's own sound is over by itself.
        assertEquals(emptyList<String>(), mouth.sounds.values.map { it.name } - "listening.wav")
        assertFalse(room.quiet)
        assertEquals(false, busy.last())
    }

    private fun all(type: String) = said.filter { it.type == type }.map { it.fields }

    private fun cantReach() = log.count { it == "sound cant_reach_server.wav" }

    @Test fun `a tap stops the reply, says wake, plays the listening sound, then sends pieces`() {
        connect()
        reply("14")
        log.clear()
        tap()
        hear(2)
        // The brain hears of the tap before it hears that the reply was cut off by it.
        assertEquals(listOf("stop 14", "wake", "sound listening.wav", "ear opens", "played", "audio", "audio"), log)
        assertEquals(listOf(mapOf("talked_over" to true, "pre_roll" to 0, "recording" to "wake-1", "pressed" to true)), all("wake"))
        assertTrue(said.last().payload contentEquals PIECE)
    }

    @Test fun `a tap over a chime or over nothing talks over nothing`() {
        connect()
        reply("14", kind = "announcement")
        tap()
        assertEquals(false, all("wake").single()["talked_over"])
    }

    @Test fun `a second tap ends the recording and nothing is sent after audio_end pressed`() {
        connect()
        tap()
        hear(3)
        // One is on its way as the user taps, and another comes later still.
        ear.open!!(PIECE)
        tap()
        ear.last(PIECE)
        pass(10_000)
        assertEquals(3, all("audio").size)
        assertEquals(mapOf("reason" to "pressed"), said.last().fields)
        assertEquals("audio_end", said.last().type)
        assertNull(ear.open)
        assertEquals(listOf(Face.LISTENING, Face.THINKING), faces)
    }

    @Test fun `the brain's stop ends only the recording it names`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        assertNull(ear.open)
        assertEquals(emptyList<Any>(), all("audio_end"))
        tap()
        take("stop_listening", "recording" to "wake-1")
        hear()
        assertEquals(1, all("audio").size)
        take("stop_listening", "recording" to "wake-2")
        assertNull(ear.open)
        // One which says no number means whichever is being sent.
        tap()
        take("stop_listening")
        assertNull(ear.open)
    }

    @Test fun `a recording ends at the brain's longest request, and ten seconds before it has said one`() {
        connect()
        tap()
        hear(99)
        assertEquals(emptyList<Any>(), all("audio_end"))
        hear()
        assertEquals(listOf(mapOf("reason" to "limit")), all("audio_end"))
        assertNull(ear.open)
        assertEquals(100, all("audio").size)

        take("state", "longest_request" to 15.0)
        // None of these is a length a recording can have.
        for (senseless in listOf(0.5, "20", true, null)) take("state", "longest_request" to senseless)
        forget()
        tap()
        hear(149)
        assertEquals(emptyList<Any>(), all("audio_end"))
        hear()
        assertEquals(listOf(mapOf("reason" to "limit")), all("audio_end"))
        // The brain's own listens are held to it too.
        take("listen", "recording" to "listen-1")
        hear(150)
        assertEquals(2, all("audio_end").size)
        // Longer than any satellite records for, which is half a minute, is that and not passed over.
        take("state", "longest_request" to 90)
        tap()
        hear(299)
        assertEquals(2, all("audio_end").size)
        hear()
        assertEquals(3, all("audio_end").size)
        assertNull(ear.open)
    }

    @Test fun `a conversation's recording has no limit, and goes on under its new number`() {
        connect()
        converse()
        hear(400)
        take("listen", "recording" to "listen-2", "open" to true)
        hear(400)
        assertEquals(1, ear.opened)
        assertEquals(800, all("audio").size)
        assertEquals(emptyList<Any>(), all("audio_end"))
        take("stop_listening", "recording" to "listen-2")
        assertNull(ear.open)
        // A turn of it which a tap began has none either.
        tap()
        hear(400)
        assertEquals(emptyList<Any>(), all("audio_end"))
    }

    @Test fun `the end of a conversation ends its open recording, with nothing to wait for`() {
        connect()
        converse()
        hear()
        take("conversation", "on" to false)
        assertNull(ear.open)
        assertEquals(emptyList<Any>(), all("audio_end"))
        assertEquals(Face.IDLE, faces.last())
        // One a tap began just before is still a request.
        take("conversation", "on" to true)
        tap()
        take("conversation", "on" to false)
        hear()
        assertEquals(2, all("audio").size)
        // It is held to the longest request like any other now, or nothing here would ever close the microphone.
        hear(99)
        assertEquals(listOf(mapOf("reason" to "limit")), all("audio_end"))
        assertNull(ear.open)
    }

    @Test fun `a tap over a reply in a conversation says cut_in and goes on listening`() {
        connect()
        converse()
        take("listen", "recording" to "listen-2", "open" to true)
        reply("20")
        assertEquals(emptyList<Any>(), all("played"))
        log.clear()
        tap()
        assertEquals(listOf("stop 20", "cut_in", "sound listening.wav", "played"), log)
        assertEquals(listOf(mapOf("recording" to "listen-2")), all("cut_in"))
        hear()
        assertEquals(1, ear.opened)
        assertEquals(emptyList<Any>(), all("audio_end"))
        // With nothing being said, a tap ends the turn as any other.
        tap()
        assertEquals(listOf(mapOf("reason" to "pressed")), all("audio_end"))
        assertNull(ear.open)
    }

    @Test fun `a reply which starts while a tap is being recorded is stopped and said to be`() {
        connect()
        tap()
        reply("14")
        take("play_sound", "id" to "15", "name" to "not_heard.wav", "volume" to 1.0, "kind" to "reply")
        assertEquals(listOf(mapOf("id" to "14", "stopped" to true, "position" to 0),
            mapOf("id" to "15", "stopped" to true, "position" to 0)), all("played"))
        // What is still on its way for it goes nowhere.
        take("stream_audio", "id" to "14", payload = PIECE)
        take("stream_end", "id" to "14")
        hear()
        assertEquals(1, all("audio").size)
        take("stop_listening", "recording" to "wake-1")
        // The sound which says it is time to answer is meant to play over the answer's recording.
        take("listen", "recording" to "listen-1")
        take("play_sound", "id" to "16", "name" to "listening.wav", "volume" to 0.4, "kind" to "reply")
        assertEquals(2, all("played").size)
        assertTrue("16" in mouth.sounds)
    }

    @Test fun `every sound the brain starts is told when it ends, one it cannot play at once`() {
        connect()
        take("play_sound", "id" to "12", "name" to "timer_beep.b.wav", "volume" to 0.8, "kind" to "announcement", "start" to 1.5, "length" to null)
        reply("13")
        take("stream_audio", "id" to "13", payload = byteArrayOf(1, 2))
        take("stream_audio", "id" to "13", payload = byteArrayOf(3, 4))
        take("stream_end", "id" to "13")
        assertTrue(mouth.sounds.getValue("13").run { ended && pcm contentEquals WORDS })
        assertEquals(emptyList<Any>(), all("played"))
        finish("13", position = 72_000)
        take("stop", "id" to "12")
        assertEquals(listOf(mapOf("id" to "13", "stopped" to false, "position" to 72_000L),
            mapOf("id" to "12", "stopped" to true, "position" to 0L)), all("played"))

        said.clear()
        take("play_sound", "id" to "1", "name" to "a sound it hasn't got", "volume" to 1.0)
        take("play_sound", "id" to "2")
        take("play_stream", "id" to "3", "channels" to 1)
        take("play_stream", "id" to "4", "rate" to 22050, "channels" to 7)
        take("play_stream", "id" to "5", "rate" to 1, "channels" to 1)
        assertEquals(listOf("1", "2", "3", "4", "5"), all("played").map { it["id"] })
        // Nobody could be told of the end of this one.
        take("play_sound", "name" to "listening.wav")
        assertEquals(emptyMap<String, Any>(), mouth.sounds)
    }

    @Test fun `silence refuses a kind until allow`() {
        connect()
        reply("1", kind = "announcement")
        reply("2")
        take("silence", "kind" to "announcement")
        assertEquals(listOf("2"), mouth.sounds.keys.toList())
        reply("3", kind = "announcement")
        assertEquals(mapOf("id" to "3", "stopped" to false, "position" to 0), all("played").last())
        take("allow", "kind" to "announcement")
        reply("4", kind = "announcement")
        assertEquals(listOf("2", "4"), mouth.sounds.keys.toList())
    }

    @Test fun `stop ends one sound, some kinds, or everything`() {
        connect()
        fun play() = listOf("1" to "reply", "2" to "announcement", "3" to "alarm").forEach { (id, kind) -> reply(id, kind) }
        play()
        take("stop", "id" to "2")
        assertEquals(setOf("1", "3"), mouth.sounds.keys)
        take("stop", "kinds" to listOf("reply", "announcement"))
        assertEquals(setOf("3"), mouth.sounds.keys)
        take("stop", "kinds" to null)
        assertEquals(emptySet<String>(), mouth.sounds.keys)
        assertEquals(listOf("2", "1", "3"), all("played").map { it["id"] })
    }

    @Test fun `a sound is as loud as its message says, and the tap's own at the general volume`() {
        connect()
        reply("14")
        assertEquals(0.5f, mouth.sounds.getValue("14").volume)
        take("set_playback", "id" to "14", "volume" to 0.15, "fade" to 0.25)
        take("set_playback", "id" to "14", "volume" to 7)
        assertEquals(listOf(listOf(0.15f, 0.25), listOf(1f, null)), mouth.sounds.getValue("14").set)
        take("set_playback", "id" to "14", "paused" to true)
        assertTrue(mouth.sounds.getValue("14").paused)
        tap()
        assertEquals(0.6f, mouth.sounds.values.single().volume)
    }

    @Test fun `a tap over something ringing is a press, and its next round isn't heard over it`() {
        connect()
        take("play_sound", "id" to "1", "name" to "timer_beep.wav", "volume" to 0.8, "kind" to "announcement")
        reply("2", kind = "alarm")
        tap()
        assertEquals(1, all("wake").size)
        assertFalse("1" in mouth.sounds)
        // The brain quietens any kind the tap itself doesn't.
        assertTrue("2" in mouth.sounds)
        reply("3", kind = "announcement")
        assertFalse("3" in mouth.sounds)
        take("stop_listening", "recording" to "wake-1")
        take("allow", "kind" to "announcement")
        reply("4", kind = "announcement")
        assertTrue("4" in mouth.sounds)
    }

    @Test fun `a ring which is stopped ends at once, and nothing else does`() {
        connect()
        converse()
        reply("1")
        take("play_sound", "id" to "2", "name" to "timer_beep.wav", "volume" to 0.8, "kind" to "announcement")
        reply("3", kind = "announcement")
        talk.stopRing()
        pass()
        assertEquals(setOf("1"), mouth.sounds.keys)
        assertEquals(listOf(mapOf("id" to "2", "stopped" to true, "position" to 0L),
            mapOf("id" to "3", "stopped" to true, "position" to 0L)), all("played"))
        // The conversation goes on.
        hear()
        assertEquals(1, all("audio").size)
        assertEquals(listOf(Face.LISTENING), faces)
        assertEquals(listOf(true), busy)
    }

    @Test fun `more of a ring which was stopped is refused, and the brain told at once that it is over`() {
        connect()
        take("play_sound", "id" to "1", "name" to "timer_beep.wav", "volume" to 0.8, "kind" to "announcement", refused = true)
        take("play_stream", "id" to "2", "rate" to 22050, "channels" to 1, "kind" to "announcement", refused = true)
        assertEquals(emptyMap<String, Any>(), mouth.sounds)
        assertEquals(listOf("1", "2"), all("played").map { it["id"] })
        assertEquals(emptyList<Boolean>(), busy)
        // That says nothing of the next.
        reply("3", kind = "announcement")
        assertEquals(setOf("3"), mouth.sounds.keys)
    }

    @Test fun `it is in a turn from a tap to the end of all which came of it, but not as the brain only plays something`() {
        assertFalse(talk.inTurn)
        // Waiting for the brain, then heard, then answered.
        tap()
        assertTrue(talk.inTurn)
        linked(true)
        assertTrue(talk.inTurn)
        take("stop_listening", "recording" to "wake-1")
        assertTrue(talk.inTurn)
        take("allow", "kind" to "announcement")
        assertFalse(talk.inTurn)
        reply("1", kind = "announcement")
        assertEquals(true, busy.last())
        assertFalse(talk.inTurn)
        converse()
        assertTrue(talk.inTurn)
        // Between two of its turns, too.
        take("stop_listening", "recording" to "listen-1")
        take("allow", "kind" to "announcement")
        assertTrue(talk.inTurn)
        quit()
        assertFalse(talk.inTurn)
    }

    @Test fun `a tap with no brain says it can't be reached and opens no microphone`() {
        connect()
        linked(false)
        forget()
        tap()
        pass(2999)
        assertEquals(0, cantReach())
        assertEquals(listOf(Face.THINKING), faces)
        pass(1)
        assertEquals(listOf("others quiet", "sound cant_reach_server.wav"), log)
        assertEquals(0.6f, mouth.sounds.values.single().volume)
        assertEquals(0, ear.opened)
        assertEquals(listOf(Face.THINKING, Face.NO_LINK), faces)
        assertEquals(listOf(true), busy)
        finish(mouth.sounds.keys.single())
        assertEquals("others play", log.last())
        assertEquals(listOf(true, false), busy)
        assertEquals(emptyList<Any>(), said)
        // Each tap is answered.
        tap()
        pass(3000)
        assertEquals(2, cantReach())
    }

    @Test fun `a tap cuts it off saying that it can't be reached`() {
        linked(false)
        tap()
        pass(3000)
        val first = mouth.sounds.keys.single()
        tap()
        assertEquals("stop $first", log.last())
        pass(3000)
        assertEquals(2, cantReach())
        assertEquals(1, mouth.sounds.size)
    }

    @Test fun `a tap before the brain is reached waits for it, then is an ordinary tap`() {
        tap()
        pass(1000)
        // A try which failed is no reason to stop waiting.
        linked(false)
        pass(1000)
        assertEquals(emptyList<Any>(), said)
        linked(true)
        hear()
        assertEquals(listOf("echo_ready", "wake", "audio"), said.map { it.type })
        assertEquals(listOf(Face.THINKING, Face.LISTENING), faces)
        pass(1000)
        assertEquals(0, cantReach())
    }

    @Test fun `a second tap while it waits for the brain gives up the wait`() {
        tap()
        pass(1000)
        tap()
        assertEquals(listOf(Face.THINKING, Face.IDLE), faces)
        assertEquals(listOf(true, false), busy)
        // A wait which was given up doesn't end the next one early.
        tap()
        pass(2500)
        assertEquals(0, cantReach())
        tap()
        linked(true)
        pass(5000)
        assertEquals(0, cantReach())
        assertEquals(0, ear.opened)
        assertFalse(room.quiet)
    }

    @Test fun `losing the brain while waiting says it can't be reached, once, and closes the microphone`() {
        connect()
        tap()
        hear()
        linked(false)
        assertNull(ear.open)
        assertEquals(1, cantReach())
        // Trying again and failing is the same loss.
        linked(false)
        pass(10_000)
        assertEquals(1, cantReach())
        assertEquals(Face.NO_LINK, faces.last())

        // With the recording over and the answer still to come, or part way through it.
        connect()
        tap()
        take("stop_listening", "recording" to "wake-2")
        linked(false)
        assertEquals(1, cantReach())
        connect()
        tap()
        take("stop_listening", "recording" to "wake-3")
        reply("9")
        linked(false)
        assertEquals(1, cantReach())
        assertFalse("9" in mouth.sounds)

        // Nobody was waiting for this one.
        connect()
        linked(false)
        assertEquals(0, cantReach())
    }

    @Test fun `a piece or a tap which can't be sent is the brain being lost`() {
        connect()
        tap()
        reachable = false
        hear()
        assertNull(ear.open)
        assertEquals(1, cantReach())
        assertEquals(Face.NO_LINK, faces.last())
        // What the brain said before it went finds nobody to do it.
        take("listen", "recording" to "listen-1")
        reply("14")
        assertNull(ear.open)
        assertFalse("14" in mouth.sounds)
        linked(false)
        assertEquals(1, cantReach())

        connect()
        tap()
        assertNull(ear.open)
        assertEquals(1, cantReach())
        linked(false)
        assertEquals(1, cantReach())
    }

    @Test fun `it can't be reached is said in the brain's own words once it has sent them`() {
        connect()
        take("phrase", "rate" to 22050, payload = WORDS)
        tap()
        linked(false)
        val words = mouth.sounds.values.last()
        assertEquals("22050/1", words.name)
        assertEquals(0.6f, words.volume)
        assertTrue(words.ended && words.pcm contentEquals WORDS)
        assertEquals(0, cantReach())
    }

    @Test fun `losing the brain in a conversation ends it here, and says so once`() {
        connect()
        converse()
        hear()
        linked(false)
        assertNull(ear.open)
        assertEquals(1, cantReach())
        finish(mouth.sounds.keys.single())
        assertEquals(false, busy.last())
        // The next recording is an ordinary one, with a limit.
        connect()
        tap()
        hear(100)
        assertEquals(listOf(mapOf("reason" to "limit")), all("audio_end"))
    }

    @Test fun `three seconds of nothing from the microphone gives the recording up and says so`() {
        connect()
        tap()
        hear()
        // The last piece took a tenth of the three seconds.
        pass(2899)
        assertEquals(emptyList<Any>(), all("audio_end"))
        pass(1)
        assertNull(ear.open)
        assertEquals(listOf("audio_end" to mapOf("reason" to "cancelled"), "microphone" to mapOf("problem" to "mic_silent"),
            "say" to mapOf("what" to "mic_silent")), said.takeLast(3).map { it.type to it.fields })
        assertEquals(Face.IDLE, faces.last())

        // A brain which has just connected hears of it too, and then that it is over.
        linked(false)
        said.clear()
        linked(true)
        assertEquals(listOf(mapOf("problem" to "mic_silent")), all("microphone"))
        tap()
        hear(2)
        assertEquals(listOf(mapOf("problem" to "mic_silent"), mapOf("problem" to null)), all("microphone"))
    }

    @Test fun `a microphone which can't be had is said at once after a tap, and never over and over`() {
        connect()
        ear.works = false
        tap()
        assertEquals(listOf("wake", "audio_end", "microphone", "say"), said.map { it.type })
        // A conversation listens again as soon as a turn ends, so it is neither hurried nor told twice.
        said.clear()
        take("conversation", "on" to true)
        repeat(3) {
            take("listen", "recording" to "listen-$it", "open" to true)
            pass(2999)
            assertEquals(it, said.size)
            pass(1)
        }
        assertEquals(listOf("audio_end", "audio_end", "audio_end"), said.map { it.type })
    }

    @Test fun `a piece which comes late never reaches the next recording`() {
        connect()
        tap()
        val first = ear.last
        tap()
        tap()
        hear()
        first(PIECE)
        pass()
        assertEquals(1, all("audio").size)
    }

    @Test fun `a tap in a phone call does nothing but say so on the screen`() {
        connect()
        // Told of the call or not.
        room.inCall = true
        tap()
        pass(1000)
        tap()
        pass(2999)
        assertEquals(listOf(Face.IN_CALL), faces)
        pass(1)
        assertEquals(listOf(Face.IN_CALL, Face.IDLE), faces)
        assertEquals(emptyList<String>(), log)
        assertEquals(emptyList<Boolean>(), busy)
        // It isn't in the way of a tap once the call is over.
        tap()
        call(false)
        tap()
        assertEquals(Face.LISTENING, faces.last())
    }

    @Test fun `a call coming in stops the reply and the recording`() {
        connect()
        reply("14")
        call(true)
        assertEquals(emptySet<String>(), mouth.sounds.keys)
        assertEquals(listOf(mapOf("id" to "14", "stopped" to true, "position" to 0L)), all("played"))
        assertFalse(room.quiet)
        // Nor does anything start during it.
        reply("15")
        assertEquals(2, all("played").size)
        assertEquals(emptySet<String>(), mouth.sounds.keys)
        call(false)

        tap()
        hear()
        call(true)
        assertNull(ear.open)
        assertEquals(listOf(mapOf("reason" to "cancelled")), all("audio_end"))
        assertFalse(room.quiet)
        // The brain gone as well is no reason to talk over it.
        linked(false)
        assertEquals(0, cantReach())
        call(false)
        assertEquals(0, cantReach())
    }

    @Test fun `a call closes the microphone and stops what plays before anything is sent`() {
        connect()
        converse()
        reply("20")
        log.clear()
        call(true)
        // A send can wait a long time on a bad signal, and Nova would talk over the call meanwhile.
        assertEquals(listOf("ear closes", "stop 20", "others play", "audio_end", "played"), log)
    }

    @Test fun `a call ends a tap's wait for the brain`() {
        tap()
        call(true)
        linked(true)
        pass(5000)
        assertEquals(0, ear.opened)
        assertEquals(0, cantReach())
    }

    @Test fun `a conversation waits for a call to end`() {
        connect()
        converse()
        call(true)
        said.clear()
        // Not answered: told it was over at once, the brain would only ask again at once.
        take("listen", "recording" to "listen-2", "open" to true)
        pass(5000)
        assertEquals(emptyList<Any>(), said)
        assertEquals(1, ear.opened)
        call(false)
        assertTrue(room.quiet)
        take("listen", "recording" to "listen-3", "open" to true)
        hear()
        assertEquals(1, all("audio").size)
    }

    @Test fun `other apps are paused from the tap to the end of the reply, and through a conversation`() {
        connect()
        tap()
        assertEquals("others quiet", log.first())
        take("stop_listening", "recording" to "wake-1")
        pass(20_000)
        reply("14")
        finish("14")
        assertTrue(room.quiet)
        take("allow", "kind" to "announcement")
        assertFalse(room.quiet)
        // With no tap, for a reply and not for what goes off by itself.
        reply("15", kind = "announcement")
        assertFalse(room.quiet)
        reply("16")
        assertTrue(room.quiet)
        finish("16")
        assertFalse(room.quiet)

        log.clear()
        converse()
        take("stop_listening", "recording" to "listen-1")
        reply("17")
        finish("17")
        // Let back in a gap for something which goes off, with the conversation going on.
        take("allow", "kind" to "announcement")
        take("conversation", "on" to false)
        reply("18")
        finish("18")
        assertEquals(1, log.count { it == "others quiet" })
        assertEquals(0, log.count { it == "others play" })
        take("allow", "kind" to "announcement")
        assertEquals("others play", log.last())
    }

    @Test fun `the end of the turn before doesn't end one which has just begun`() {
        connect()
        tap()
        take("allow", "kind" to "announcement")
        assertTrue(room.quiet)
        assertEquals(listOf(true), busy)
        hear()
        assertEquals(1, all("audio").size)
    }

    @Test fun `a direction from the map pauses the reply, and it carries on afterwards`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        map(speaks = true)
        assertTrue(mouth.sounds.getValue("14").paused)
        // Nor does the brain start it again over the map, or another.
        take("set_playback", "id" to "14", "paused" to false)
        assertTrue(mouth.sounds.getValue("14").paused)
        reply("15")
        assertTrue(mouth.sounds.getValue("15").paused)
        map(speaks = false)
        assertFalse(mouth.sounds.getValue("14").paused)
        assertFalse(mouth.sounds.getValue("15").paused)
        // One the brain paused itself stays paused.
        take("set_playback", "id" to "14", "paused" to true)
        map(speaks = true)
        map(speaks = false)
        assertTrue(mouth.sounds.getValue("14").paused)
        assertEquals(emptyList<Any>(), all("played"))
    }

    @Test fun `the map is forgotten once other apps are let play, as nobody says when it has finished`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        map(speaks = true)
        reply("15", kind = "alarm")
        assertTrue(mouth.sounds.getValue("15").paused)
        take("allow", "kind" to "announcement")
        assertFalse(room.quiet)
        assertFalse(mouth.sounds.getValue("15").paused)
        // Late word of it is of nothing which is playing now.
        map(speaks = true)
        assertFalse(mouth.sounds.getValue("15").paused)
    }

    @Test fun `a tap takes the sound back from an app which has it for a moment`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        map(speaks = true)
        log.clear()
        tap()
        // Otherwise a voice message would play on, into the recording.
        assertEquals(listOf("stop 14", "others play", "others quiet", "wake"), log.take(4))
        take("stop_listening", "recording" to "wake-2")
        reply("15")
        assertFalse(mouth.sounds.getValue("15").paused)
        finish("15")
        // So does one which cuts in on a reply.
        converse()
        reply("16")
        map(speaks = true)
        log.clear()
        tap()
        assertEquals(listOf("stop 16", "others play", "others quiet", "cut_in"), log.take(4))
        // And one which finds no brain, whose answer would wait for that app to finish.
        linked(false)
        map(speaks = true)
        tap()
        pass(3000)
        assertFalse(mouth.sounds.values.last().paused)
    }

    @Test fun `a ring held back for the map isn't let out by the tap which stops it`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        take("allow", "kind" to "announcement")
        map(speaks = true)
        reply("15", kind = "announcement")
        val ring = mouth.sounds.getValue("15")
        assertTrue(ring.paused)
        tap()
        assertFalse("15" in mouth.sounds)
        assertTrue(ring.paused)
    }

    @Test fun `another app which takes the sound for good stops the reply`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        map(speaks = true)
        room.quiet = false
        room.onTaken()
        pass()
        assertEquals(listOf(mapOf("id" to "14", "stopped" to true, "position" to 0L)), all("played"))
        // It isn't taken back for what is left of the turn, only by the next tap.
        reply("15")
        assertFalse(mouth.sounds.getValue("15").paused)
        assertFalse(room.quiet)
        tap()
        assertTrue(room.quiet)
    }

    @Test fun `music which Nova has begun herself waits for the reply which comes after`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        talk.startsMusic()
        room.quiet = false
        room.onTaken()
        pass()
        // Not before there is something to say, or it would never be seen to play.
        assertFalse(room.quiet)
        reply("15")
        assertTrue(room.quiet)
        finish("15")
        take("allow", "kind" to "announcement")
        assertFalse(room.quiet)
        // Whatever takes the sound another time is the user's own doing.
        tap()
        take("stop_listening", "recording" to "wake-2")
        room.quiet = false
        room.onTaken()
        reply("16")
        assertFalse(room.quiet)
    }

    @Test fun `quit ends a tap's recording`() {
        connect()
        tap()
        hear()
        log.clear()
        quit()
        assertEquals(listOf("ear closes", "others play", "audio_end"), log)
        assertEquals(listOf(mapOf("reason" to "cancelled")), all("audio_end"))
        assertOver()
    }

    @Test fun `quit ends a reply`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        quit()
        assertEquals(listOf(mapOf("id" to "14", "stopped" to true, "position" to 0L)), all("played"))
        assertEquals(emptyList<Any>(), all("audio_end"))
        assertOver()
    }

    @Test fun `quit ends a conversation`() {
        connect()
        converse()
        reply("20")
        quit()
        assertEquals(listOf(mapOf("reason" to "cancelled")), all("audio_end"))
        assertOver()
        // The next recording is an ordinary one, with a limit.
        connect()
        tap()
        hear(100)
        assertEquals(listOf(mapOf("reason" to "limit")), all("audio_end"))
    }

    @Test fun `quit gives up a tap's wait for the brain`() {
        tap()
        pass(1000)
        quit()
        assertOver()
        linked(true)
        pass(5000)
        assertEquals(0, ear.opened)
    }

    @Test fun `a tap after quit waits for the next link, as the last is about to go`() {
        connect()
        quit()
        assertEquals(emptyList<String>(), log)
        assertEquals(emptyList<Boolean>(), busy)
        tap()
        assertEquals(emptyList<Any>(), all("wake"))
        linked(false)
        linked(true)
        assertEquals(1, all("wake").size)
        assertEquals(1, ear.opened)
    }

    @Test fun `echo_ready is said on connecting and as headphones come and go`() {
        linked(true)
        room.headphones = true
        room.onChanged()
        room.onChanged()
        pass()
        room.headphones = false
        room.onChanged()
        pass()
        val ready = mapOf("ready" to true, "unheard" to true)
        val not = mapOf("ready" to false)
        assertEquals(listOf(not, ready, not), all("echo_ready"))
        // The brain which comes next hears it as it is, whatever the last was told.
        linked(false)
        room.headphones = true
        room.onChanged()
        pass()
        linked(true)
        linked(false)
        linked(true)
        assertEquals(listOf(not, ready, not, ready, ready), all("echo_ready"))
    }

    @Test fun `a second listen while busy never opens the microphone twice`() {
        connect()
        tap()
        take("listen", "recording" to "listen-1")
        take("listen", "recording" to "listen-2")
        take("listen")
        hear()
        assertEquals(1, ear.opened)
        // What is being sent is the answer, so it is stopped by the answer's number.
        take("stop_listening", "recording" to "listen-1")
        assertNull(ear.open)
        assertEquals(1, ear.opened)
    }

    @Test fun `every way a recording ends closes the microphone`() {
        val ends = mapOf<String, () -> Unit>(
            "a tap" to { tap() },
            "the brain" to { take("stop_listening") },
            "its limit" to { hear(99) },
            "silence" to { pass(3000) },
            "a call" to { call(true) },
            "the link" to { linked(false) },
            "a piece which can't be sent" to { reachable = false; hear() },
            "the end of its conversation" to {
                take("listen", "recording" to "listen-1", "open" to true)
                take("conversation", "on" to false)
            },
        )
        for ((why, end) in ends) {
            reachable = true
            room.inCall = false
            room.onChanged()
            connect()
            tap()
            hear()
            end()
            assertNull(why, ear.open)
            // Nor is it opened again by itself.
            val opened = ear.opened
            pass(10_000)
            assertEquals(why, opened, ear.opened)
        }
    }

    @Test fun `the face is listening over speaking over thinking over idle`() {
        connect()
        take("listen", "recording" to "listen-1", "open" to true)
        // Two at once are both waited for.
        reply("1")
        reply("2", kind = "announcement")
        take("stop_listening", "recording" to "listen-1")
        finish("1")
        finish("2")
        assertEquals(listOf(Face.LISTENING, Face.SPEAKING, Face.THINKING), faces)
        // Neither a chime nor music is Nova speaking.
        take("play_sound", "id" to "3", "name" to "success_chime.wav", "volume" to 1.0)
        reply("4", kind = "music")
        assertEquals(Face.THINKING, faces.last())
        take("allow", "kind" to "announcement")
        assertEquals(Face.IDLE, faces.last())
        // Its words have come, so once they are over there is nothing to wait for.
        tap()
        tap()
        reply("5")
        finish("5")
        assertEquals(listOf(Face.LISTENING, Face.THINKING, Face.SPEAKING, Face.IDLE), faces.takeLast(4))
        take("allow", "kind" to "announcement")
        linked(false)
        assertEquals(Face.NO_LINK, faces.last())
        linked(true)
        assertEquals(Face.IDLE, faces.last())
    }

    @Test fun `it is busy until the turn is over, and while anything the brain started plays`() {
        connect()
        tap()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        finish("14")
        assertEquals(listOf(true), busy)
        take("allow", "kind" to "announcement")
        assertEquals(listOf(true, false), busy)
        reply("15", kind = "announcement")
        assertEquals(listOf(true, false, true), busy)
        finish("15")
        assertEquals(listOf(true, false, true, false), busy)
        converse()
        take("stop_listening", "recording" to "listen-1")
        take("conversation", "on" to false)
        assertEquals(true, busy.last())
        take("allow", "kind" to "announcement")
        assertEquals(false, busy.last())
    }

    @Test fun `what a phone hasn't got, and what it has never heard of, is passed over`() {
        connect()
        for (type in listOf("computer", "feishin", "now_playing", "save_note", "approval", "approval_withdraw", "restart",
            "update_offer", "update_chunk", "update_end", "alarms", "away_settled", "quiet", "something newer")) {
            take(type, "id" to "1", "on" to true, "action" to "open")
        }
        assertEquals(emptyList<String>(), log)
        assertEquals(emptyList<Face>(), faces)
        assertEquals(emptyList<Boolean>(), busy)
    }

    @Test fun `no message the brain can send ends the app, with any field missing or senseless`() {
        val examples = JSONObject(File(System.getProperty("protocol.examples")!!).readText()).getJSONArray("messages")
        val senseless = listOf(null, "", "x", -1, 0, 1e300, 9_000_000_000, true, JSONObject.NULL, listOf(1, null), mapOf("a" to 1))
        var tried = 0
        for (index in 0 until examples.length()) {
            val example = examples.getJSONObject(index)
            if (example.getString("from") != "brain") continue
            val payload = example.getString("payload_hex").hexToByteArray()
            val names = example.getJSONObject("fields").keys().asSequence().toList()
            for (name in names + "nothing") for (value in senseless) for (playing in listOf(true, false)) {
                connect()
                // Something for it to be about, with the ids of the examples.
                if (playing) for (id in listOf("12", "13", "14")) reply(id)
                val fields = JSONObject(example.getJSONObject("fields").toString())
                fields.remove(name)
                if (value != null) fields.put(name, JSONObject.wrap(value))
                talk.take(Message(example.getString("type"), fields, payload), refused = false)
                pass(100)
                linked(false)
                assertNull(ear.open)
                tried++
            }
        }
        assertTrue(tried > 500)
    }

    // On a drive

    @Test fun `a wake says wake with its pre-roll and not pressed, plays the listening sound and sends`() {
        connectInCar()
        reply("14")
        log.clear()
        wake()
        hear(2)
        assertEquals(listOf("stop 14", "wake", "audio", "sound listening.wav", "ear opens", "played", "audio", "audio"), log)
        assertEquals(listOf(mapOf("talked_over" to true, "pre_roll" to 4800, "recording" to "wake-1")), all("wake"))
        val sound = said.filter { it.type == "audio" }.map { it.payload }
        assertArrayEquals(PRE_ROLL, sound[0])
        assertArrayEquals(PIECE, sound[1])
        assertEquals(1, ear.woken)
        // A tap is as it always was, and begins when it is made.
        take("stop_listening", "recording" to "wake-1")
        tap()
        assertEquals(mapOf("talked_over" to false, "pre_roll" to 0, "recording" to "wake-2", "pressed" to true), all("wake").last())
        assertEquals(2, ear.opened)
        assertEquals(1, ear.woken)
    }

    @Test fun `the brain's own listening sound isn't heard as well`() {
        connectInCar()
        wake()
        log.clear()
        take("play_sound", "id" to "15", "name" to "listening.wav", "volume" to 0.6, "kind" to "reply")
        assertEquals(listOf("played"), log)
    }

    @Test fun `a wake over a reply stops it, and in a conversation cuts in`() {
        connectInCar()
        reply("14")
        wake()
        assertEquals(listOf(mapOf("id" to "14", "stopped" to true, "position" to 0L)), all("played"))
        take("stop_listening", "recording" to "wake-1")
        converse()
        reply("16")
        log.clear()
        wake()
        // What he says next is in the recording which is going on.
        assertEquals(listOf("stop 16", "cut_in", "sound listening.wav", "played"), log)
        assertEquals(listOf(mapOf("recording" to "listen-1")), all("cut_in"))
        assertEquals(2, ear.opened)
        // With none open, as the brain has it in a car, it is a wake like any other.
        take("stop_listening", "recording" to "listen-1")
        reply("17")
        wake()
        assertEquals(mapOf("talked_over" to true, "pre_roll" to 4800, "recording" to "wake-2"), all("wake").last())
    }

    @Test fun `a wake during a recording does nothing, whoever began it`() {
        connectInCar()
        wake()
        wake()
        assertEquals(1, all("wake").size)
        take("stop_listening", "recording" to "wake-1")
        tap()
        wake()
        assertEquals(2, all("wake").size)
        take("stop_listening", "recording" to "wake-2")
        converse()
        log.clear()
        wake()
        assertEquals(emptyList<String>(), log)
        assertEquals(1, ear.woken)
        // Nor while a tap still waits for the brain.
        take("conversation", "on" to false)
        linked(false)
        tap()
        wake()
        linked(true)
        assertEquals(1, ear.woken)
        assertEquals(true, all("wake").last()["pressed"])
    }

    @Test fun `a wake is left alone while the brain says quiet, as at a Pi, and while it is muted there`() {
        connectInCar()
        take("quiet", "on" to true)
        pass(59_999)
        wake()
        assertEquals(0, all("wake").size)
        // It has gone without saying more.
        pass(1)
        assertTrue(talk.hearsWake())
        take("quiet", "on" to true)
        take("quiet", "on" to false)
        // The last of what was said there may still be heard.
        pass(499)
        assertFalse(talk.hearsWake())
        pass(1)
        assertTrue(talk.hearsWake())
        take("quiet", "on" to true)
        linked(false)
        linked(true)
        assertTrue(talk.hearsWake())

        take("state", "muted" to true)
        wake()
        assertEquals(0, all("wake").size)
        // As a press works whatever the mute.
        tap()
        assertEquals(1, all("wake").size)
        take("stop_listening", "recording" to "wake-1")
        take("state", "muted" to false)
        assertTrue(talk.hearsWake())
        // A drive which begins is listened to from the start.
        take("state", "muted" to true)
        talk.driving(true)
        assertTrue(talk.hearsWake())
    }

    @Test fun `a wake in a call does nothing, and one after it is answered`() {
        connectInCar()
        reply("14")
        // Before the room has said so.
        room.inCall = true
        wake()
        assertEquals(0, mouth.sounds.size)
        assertEquals(0, all("wake").size)
        // It isn't on his screen either, as he touched nothing.
        assertFalse(Face.IN_CALL in faces)
        call(false)
        wake()
        assertEquals(1, all("wake").size)
        assertEquals(1, ear.opened)
    }

    @Test fun `a wake with no link says so once until the link has been back`() {
        talk.driving(true)
        linked(false)
        wake()
        pass(1499)
        assertEquals(0, cantReach())
        pass(1)
        assertEquals(1, cantReach())
        finish(mouth.sounds.keys.last())
        repeat(2) {
            wake()
            pass(5000)
        }
        assertEquals(1, cantReach())
        // A tap is always answered.
        tap()
        pass(3000)
        assertEquals(2, cantReach())
        linked(true)
        assertEquals(0, ear.opened)
        linked(false)
        wake()
        pass(1500)
        assertEquals(3, cantReach())
    }

    @Test fun `a wake just before the brain is reached is an ordinary one`() {
        talk.driving(true)
        linked(false)
        wake()
        pass(1000)
        assertEquals(0, ear.opened)
        linked(true)
        hear()
        assertEquals(listOf(mapOf("talked_over" to false, "pre_roll" to 4800, "recording" to "wake-1")), all("wake"))
        assertEquals(1, ear.woken)
        assertEquals(0, cantReach())
        pass(1000)
        assertEquals(0, cantReach())
    }

    @Test fun `a wake whose listening has stopped meanwhile isn't a silent microphone`() {
        connectInCar()
        ear.works = false
        wake()
        assertEquals(listOf(mapOf("reason" to "cancelled")), all("audio_end"))
        pass(5000)
        assertEquals(emptyList<Any>(), all("microphone"))
        assertEquals(emptyList<Any>(), all("say"))
        linked(false)
        linked(true)
        assertEquals(emptyList<Any>(), all("microphone"))
    }

    @Test fun `while the map speaks silence is sent, and its words never`() {
        connectInCar()
        wake()
        hear()
        direction(true)
        hear(3)
        direction(false)
        // The car plays the last of it a moment after Android has.
        hear(4)
        pass(100)
        hear()
        val sound = said.filter { it.type == "audio" }.drop(1).map { it.payload }
        assertEquals(9, sound.size)
        for ((at, piece) in sound.withIndex()) {
            assertArrayEquals("$at", if (at in 1..7) ByteArray(PIECE.size) else PIECE, piece)
        }
        // Said over it, a wake is heard, and what goes with it isn't given.
        take("stop_listening", "recording" to "wake-1")
        said.clear()
        direction(true)
        wake()
        assertArrayEquals(ByteArray(PRE_ROLL.size), said.first { it.type == "audio" }.payload)
        assertEquals(1, ear.woken)
        assertEquals(2, ear.opened)
    }

    @Test fun `a direction while a wake waits for the link keeps back what was heard since the wake`() {
        talk.driving(true)
        linked(false)
        wake()
        direction(true)
        pass(500)
        direction(false)
        pass(600)
        linked(true)
        assertArrayEquals(ByteArray(PRE_ROLL.size), said.first { it.type == "audio" }.payload)
        // It begins now, as all since the wake has the map in it.
        assertEquals(0, ear.woken)
        assertEquals(1, ear.opened)
    }

    @Test fun `a direction during a reply pauses Nova, and she carries on from there once it is over`() {
        connectInCar()
        reply("14")
        direction(true)
        assertTrue(mouth.held)
        direction(false)
        pass(499)
        assertTrue(mouth.held)
        // Another straight after it is one more to wait for.
        direction(true)
        pass(1000)
        assertTrue(mouth.held)
        direction(false)
        pass(500)
        assertFalse(mouth.held)
        assertEquals(emptyList<Any>(), all("played"))
    }

    @Test fun `a direction which never seems to end is waited for ten seconds and no longer`() {
        connectInCar()
        wake()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        // Most apps which give one ask for the sound as well.
        map(speaks = true)
        direction(true)
        pass(9_999)
        assertTrue(mouth.held)
        assertTrue(mouth.sounds.getValue("14").paused)
        pass(1)
        assertFalse(mouth.held)
        assertFalse(mouth.sounds.getValue("14").paused)
        finish("14")
        wake()
        hear()
        assertArrayEquals(PIECE, said.last().payload)
        // The next is waited for again.
        direction(false)
        direction(true)
        assertTrue(mouth.held)
    }

    @Test fun `with no drive the map is as it was`() {
        connect()
        reply("14")
        direction(true)
        assertFalse(mouth.held)
        tap()
        hear()
        assertArrayEquals(PIECE, said.last().payload)
        direction(false)
        direction(true)
        talk.driving(true)
        assertTrue(mouth.held)
        // The drive is over before the direction is.
        talk.driving(false)
        pass(500)
        assertFalse(mouth.held)
    }

    @Test fun `once a drive is over nothing is recorded, and only what Nova says of it is heard`() {
        connectInCar()
        converse()
        hear()
        reply("14")
        said.clear()
        talk.lastWords(hush = true)
        pass()
        assertNull(ear.open)
        assertEquals(0, mouth.sounds.size)
        assertEquals(listOf(mapOf("reason" to "cancelled")), all("audio_end"))
        assertEquals(false, busy.last())
        take("listen", "recording" to "listen-2", "open" to true)
        take("conversation", "on" to true)
        assertFalse(talk.hearsWake())
        wake()
        pass(5000)
        assertEquals(1, ear.opened)
        assertEquals(emptyList<Any>(), all("wake") + all("microphone"))
        assertEquals(false, busy.last())
        reply("15", kind = "announcement")
        assertEquals(setOf("15"), mouth.sounds.keys)
        assertEquals(true, busy.last())
        finish("15")
        assertEquals(false, busy.last())
        // The link goes, with nothing said, and the next is as any other.
        linked(false)
        assertEquals(0, cantReach())
        linked(true)
        tap()
        assertEquals(2, ear.opened)
    }

    @Test fun `what Nova is saying as the brain ends a drive is said to its end`() {
        connectInCar()
        wake()
        take("stop_listening", "recording" to "wake-1")
        reply("14")
        talk.lastWords(hush = false)
        pass()
        assertTrue("14" in mouth.sounds)
        assertEquals(true, busy.last())
        finish("14")
        assertEquals(false, busy.last())
        talk.quit()
        pass()
        linked(false)
        assertEquals(0, cantReach())
    }

    @Test fun `what the brain had quieted before the drive's link isn't so on it`() {
        connect()
        // Nova speaks in the kitchen, and the brain says no more of that to a phone on a drive.
        take("quiet", "on" to true)
        // The last link goes with nothing said, as a drive begins.
        talk.quit()
        talk.driving(true)
        pass()
        linked(true)
        wake()
        assertEquals(1, all("wake").size)
    }

    @Test fun `a ring is heard on the next link though the last one's turn was never over`() {
        connectInCar()
        wake()
        take("stop_listening", "recording" to "wake-1")
        talk.quit()
        pass()
        // Its allow was on its way.
        take("allow", "kind" to "announcement")
        linked(true)
        take("play_sound", "id" to "15", "name" to "alarm_sound.wav", "volume" to 1.0, "kind" to "announcement")
        assertTrue("15" in mouth.sounds)
    }

    @Test fun `each drive says once that Nova can't be reached, whatever was said before it`() {
        linked(false)
        tap()
        pass(3000)
        assertEquals(1, cantReach())
        repeat(2) { before ->
            talk.driving(true)
            repeat(2) {
                wake()
                pass(5000)
            }
            assertEquals(2 + before, cantReach())
            talk.driving(false)
        }
    }

    @Test fun `the listening sound which waits for the map goes with its recording`() {
        connectInCar()
        direction(true)
        wake()
        assertEquals(1, mouth.sounds.size)
        take("stop_listening", "recording" to "wake-1")
        assertEquals(0, mouth.sounds.size)
        // As the drive is over, too, when nothing listens any more.
        wake()
        assertEquals(1, mouth.sounds.size)
        talk.lastWords(hush = false)
        pass()
        assertEquals(0, mouth.sounds.size)
    }

    // What the first drive found

    @Test fun `only a ring rings, and a brain which doesn't say has every announcement be one`() {
        connect()
        fun play(id: String, kind: String, ring: Boolean?) {
            val said: Array<Pair<String, Any?>> = if (ring == null) emptyArray() else arrayOf("ring" to ring)
            take("play_sound", "id" to "s$id", "name" to "announcement_sound.wav", "volume" to 0.8, "kind" to kind, *said)
            take("play_stream", "id" to "w$id", "rate" to 22050, "channels" to 1, "volume" to 0.8, "kind" to kind, *said)
        }
        play("1", "announcement", true)
        play("2", "announcement", false)
        play("3", "announcement", null)
        play("4", "reply", null)
        assertEquals(listOf(true, true, false, false, true, true, false, false),
            listOf("s1", "w1", "s2", "w2", "s3", "w3", "s4", "w4").map { mouth.sounds.getValue(it).rings })
        // Each is as loud as it was, whichever it is played as.
        assertTrue(mouth.sounds.values.all { it.volume == 0.8f })
    }

    @Test fun `on a drive other apps are quiet for whatever Nova says by herself, and carry on after it`() {
        connectInCar()
        fun says(id: String, ring: Boolean = false) =
            take("play_stream", "id" to id, "rate" to 22050, "kind" to "announcement", "ring" to ring)
        for (ring in listOf(false, true)) {
            says("1-$ring", ring)
            assertTrue(room.quiet)
            finish("1-$ring")
            assertFalse(room.quiet)
        }
        // The map has the sound for a moment in the middle of it.
        says("2")
        map(true)
        assertTrue(mouth.sounds.getValue("2").paused)
        map(false)
        finish("2")
        assertFalse(room.quiet)
        // Its end may never come.
        for (ends in listOf({ linked(false) }, { call(true) }, { quit() })) {
            says("3")
            assertTrue(room.quiet)
            ends()
            pass()
            assertFalse(room.quiet)
            call(false)
            linked(true)
        }
        reply("4", kind = "music")
        assertFalse(room.quiet)
        finish("4")
        // That hands-free is off is said once it is.
        talk.lastWords(hush = false)
        talk.driving(false)
        says("5")
        assertTrue(room.quiet)
        finish("5")
        assertFalse(room.quiet)
        says("6")
        quit()
        assertFalse(room.quiet)
    }

    @Test fun `words which are no ring are silenced and stopped as any announcement`() {
        connect()
        fun article(id: String) = take("play_stream", "id" to id, "rate" to 22050, "kind" to "announcement", "ring" to false)
        article("1")
        take("silence", "kind" to "announcement")
        article("2")
        assertTrue(mouth.sounds.isEmpty())
        take("allow", "kind" to "announcement")
        article("3")
        assertEquals(setOf("3"), mouth.sounds.keys)
    }

    @Test fun `on a drive the brain is told as another app begins to play, and stops`() {
        connectInCar()
        assertTrue(room.watched)
        assertEquals(emptyList<Any?>(), toldOfMusic())
        music(true)
        music(true)
        music(false)
        assertEquals(listOf<Any?>(true, false), toldOfMusic())
        // The drive is over with music on: the brain isn't left with that.
        music(true)
        talk.driving(false)
        pass()
        assertFalse(room.watched)
        assertEquals(listOf<Any?>(true, false, true, false), toldOfMusic())
    }

    @Test fun `with no drive that is only looked for in a conversation`() {
        connect()
        music(true)
        tap()
        assertFalse(room.watched)
        assertEquals(emptyList<Any?>(), toldOfMusic())
        converse()
        assertTrue(room.watched)
        assertEquals(listOf<Any?>(true), toldOfMusic())
        take("conversation", "on" to false)
        assertFalse(room.watched)
        assertEquals(listOf<Any?>(true, false), toldOfMusic())
    }

    @Test fun `a new connection is told of the music which plays already`() {
        connectInCar()
        music(true)
        linked(false)
        forget()
        linked(true)
        assertEquals(listOf<Any?>(true), toldOfMusic())
        // With none there is nothing to say.
        linked(false)
        music(false)
        forget()
        linked(true)
        assertEquals(emptyList<Any?>(), toldOfMusic())
    }

    @Test fun `an app which has the sound for a moment isn't what the user has turned to`() {
        connectInCar()
        converse()
        // A map which gives its directions as if they were music.
        map(true)
        music(true)
        music(false)
        map(false)
        assertEquals(emptyList<Any?>(), toldOfMusic())
        // His music takes it for good.
        room.onTaken()
        music(true)
        assertEquals(listOf<Any?>(true), toldOfMusic())
    }

    @Test fun `the falling sound of a conversation which his music has ended leaves that playing`() {
        connectInCar()
        converse()
        // Android gives the music the sound for good, and Nova has it no more.
        room.quiet = false
        room.onTaken()
        music(true)
        forget()
        take("stop_listening", "recording" to "listen-1")
        take("conversation", "on" to false)
        take("play_sound", "id" to "20", "name" to "not_heard.wav", "volume" to 0.6, "kind" to "reply")
        assertEquals("not_heard.wav", mouth.sounds.getValue("20").name)
        finish("20")
        take("allow", "kind" to "announcement")
        assertFalse("others quiet" in log)
    }

    @Test fun `a sound which is borrowed for long isn't music, though nothing here waits for it any more`() {
        connectInCar()
        converse()
        // A long voice message.
        map(true)
        music(true)
        pass(30_000)
        room.onChanged()
        pass()
        assertEquals(emptyList<Any?>(), toldOfMusic())
        // The sound is given back, and what plays then is his own.
        music(false)
        map(false)
        music(true)
        assertEquals(listOf<Any?>(true), toldOfMusic())
    }

    @Test fun `on a drive his music waits for the last of two announcements, and off one for none`() {
        fun play(id: String, ring: Boolean) =
            take("play_sound", "id" to id, "name" to "timer_beep.wav", "volume" to 0.8, "kind" to "announcement", "ring" to ring)
        connectInCar()
        play("1", ring = false)
        assertTrue(room.quiet)
        play("2", ring = true)
        finish("2")
        assertTrue(room.quiet)
        finish("1")
        assertFalse(room.quiet)
        // Off one it is as it always was.
        talk.driving(false)
        play("3", ring = true)
        assertFalse(room.quiet)
    }
}
