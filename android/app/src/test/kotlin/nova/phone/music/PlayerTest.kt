package nova.phone.music

import nova.phone.link.Message
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val PODCASTS = "com.example.podcasts"
private const val MINUTE = 60_000L

private val OLD = Song("Yesterday's News", "The Examples", "Old Songs", 200_000)
private val WANTED = Song("Don't Stop (Live)", "Example & Friends", "New Songs", 240_000)

/** Each test plays the brain, the user, the time and the players, of which Symfonium does what it was seen to do on a phone. */
class PlayerTest {
    private class Due(val at: Long, val what: () -> Unit)

    private val due = mutableListOf<Due>()
    private var time = 5 * MINUTE

    private fun later(wait: Long, what: () -> Unit) {
        due += Due(time + wait, what)
    }

    private fun pass(milliseconds: Long = 0) {
        val until = time + milliseconds
        while (true) {
            val next = due.filter { it.at <= until }.minByOrNull { it.at } ?: break
            due -= next
            time = maxOf(time, next.at)
            next.what()
        }
        time = until
    }

    /** An app with a session. */
    private inner class App(val name: String, var song: Song) {
        var state = State.PAUSED
            private set
        private var place = 0L
        private var since = 0L

        // For how long it was heard to play each song.
        val heard = mutableMapOf<String, Long>()
        val position get() = place + if (state == State.PLAYING) time - since else 0

        private fun settle() {
            if (state == State.PLAYING) heard.merge(song.title, time - since, Long::plus)
            place = position
            since = time
        }

        fun set(to: State, song: Song = this.song, at: Long? = null) {
            settle()
            this.song = song
            state = to
            if (at != null) place = at
            pretend.onChanged()
        }

        fun heardOf(song: Song): Long {
            settle()
            return heard[song.title] ?: 0
        }

        fun shown() = Shown(name, song.title, song.artist, song.album, song.duration, position, state,
            if (state == State.PAUSED) time - since else null)
    }

    private inner class PretendPlayers : Players {
        override var access = true
        override var symfonium = true
        override var buttonsGoTo = ""
        override var onChanged: () -> Unit = {}
        var watched = false

        // The apps with a session, the one which last began to play first.
        val apps = mutableListOf<App>()
        val log = mutableListOf<String>()

        // What Symfonium has yet to do about a playlist, and what Android lets it.
        var holdsWake = false
        var holdingHelps = true
        var pressed = false
        var fetchTakes = 1000L
        var fetchedAt: Long? = null

        // What its copy of the playlist begins with before it has fetched it, if it has one, and after.
        var before: Song? = null
        var after: Song? = WANTED
        var showsLateBy = 0L
        var startTakes = 800L
        var seekWorks = true

        // How long a press on play takes to be heard, and how often it was looked at what there is.
        var pressTakes = 0L
        var looks = 0

        override fun watch(on: Boolean) {
            watched = on && access
        }

        override fun all(): List<Shown> {
            looks++
            return if (access) apps.map { it.shown() } else emptyList()
        }

        override fun press(app: String, what: Press) {
            log += "$app ${what.word}"
            val which = apps.firstOrNull { it.name == app } ?: return
            when (what) {
                Press.PLAY -> {
                    if (app == SYMFONIUM) pressed = true
                    if (pressTakes > 0) later(pressTakes) { begin(which) } else begin(which)
                }
                Press.PAUSE -> if (which.state != State.PAUSED) which.set(State.PAUSED)
                else -> {}
            }
        }

        private fun begin(which: App) {
            if (which.name == SYMFONIUM) pressed = true
            // Which is where it is already, if it plays.
            apps -= which
            apps.add(0, which)
            which.set(State.PLAYING)
        }

        override fun seek(app: String, to: Long) {
            log += "$app seek $to"
            val which = apps.first { it.name == app }
            if (seekWorks) which.set(which.state, at = to)
        }

        override fun button(what: Press) {
            log += "button ${what.word}"
            if (what == Press.PLAY && buttonsGoTo == SYMFONIUM && apps.isEmpty()) {
                val woken = App(SYMFONIUM, OLD)
                apps += woken
                later(900) { begin(woken) }
            }
        }

        override fun wake(ready: () -> Unit): () -> Unit {
            assertFalse(holdsWake)
            holdsWake = true
            later(400) { ready() }
            return { holdsWake = false }
        }

        override fun fetch() {
            log += "fetch"
            if (mayStart && fetchedAt == null) fetchedAt = time + fetchTakes
        }

        val mayStart get() = (holdsWake && holdingHelps) || pressed

        override fun start(playlist: String) {
            log += "start $playlist"
            if (!mayStart) return
            later(startTakes) {
                val song = (if (fetchedAt.let { it != null && it <= time }) after else before) ?: return@later
                val which = apps.firstOrNull { it.name == SYMFONIUM } ?: App(SYMFONIUM, song)
                apps -= which
                apps.add(0, which)
                if (showsLateBy > 0) {
                    which.set(State.PLAYING, at = 0)
                    later(showsLateBy) { which.set(which.state, song) }
                } else {
                    which.set(State.WAITING, song, 0)
                    // Not on the beat of the looks at it, or what plays by mistake would never be heard.
                    later(250) { which.set(State.PLAYING) }
                }
            }
        }

        fun count(what: String) = log.count { it == what }
    }

    private val pretend = PretendPlayers()
    private var mayAsk = false
    private var asked = 0
    private var wanted = 0
    private var starts = 0
    private val said = mutableListOf<Pair<String, Map<String, Any?>>>()
    private val player = Player(pretend, ::later, { time }, { mayAsk }, { asked++ }, { wanted++ }, { starts++ })

    private fun say(type: String, vararg fields: Pair<String, Any?>) {
        val json = JSONObject()
        for ((name, value) in fields) json.put(name, JSONObject.wrap(value))
        player.take(Message(type, json)) { answer, with -> said += answer to with }
        pass()
    }

    private fun ask() = say("player_ask", "id" to "player-1")
    private fun act(what: String, vararg more: Pair<String, Any?>) = say("player_do", "id" to "player-2", "do" to what, *more)

    private fun play(at: Long? = 60_000, age: Long? = 500, id: String = "player-3", still: Boolean = false) =
        say("player_play", *listOfNotNull("id" to id, "playlist" to "From Nova", "song" to mapOf("title" to WANTED.title,
            "artist" to WANTED.artist, "album" to WANTED.album, "duration" to WANTED.duration), at?.let { "at" to it },
            age?.let { "age" to it }, if (still) "still" to true else null).toTypedArray())

    private fun answers() = said.filter { it.first == "player_done" }.map { it.second }
    private fun told() = said.filter { it.first == "player" }.map { it.second }
    private fun problem(what: String, id: String) = mapOf<String, Any?>("id" to id, "ok" to false, "problem" to what)

    private fun app(name: String = SYMFONIUM, song: Song = OLD, state: State = State.PAUSED, at: Long = 30_000) =
        App(name, song).also {
            pretend.apps += it
            it.set(state, at = at)
        }

    private val symfonium get() = pretend.apps.first { it.name == SYMFONIUM }

    /** It plays the song asked for, where that is by now where it came from. */
    private fun assertMoved(asked: Long, at: Long = 60_500) {
        val answer = answers().last()
        assertEquals(true, answer["ok"])
        assertEquals(State.PLAYING, symfonium.state)
        assertEquals(WANTED, symfonium.song)
        assertEquals((at + time - asked).toDouble(), symfonium.position.toDouble(), 750.0)
        assertFalse(pretend.holdsWake)
    }

    // What the brain is told

    @Test fun `nothing is watched or said until the brain asks, and nothing once its connection is gone`() {
        app(state = State.PLAYING)
        pass(MINUTE)
        assertFalse(pretend.watched)
        assertEquals(0, said.size)
        ask()
        assertTrue(pretend.watched)
        assertEquals(listOf(mapOf("id" to "player-1", "access" to true, "app" to SYMFONIUM, "symfonium" to true, "title" to OLD.title,
            "artist" to OLD.artist, "album" to OLD.album, "duration" to 200_000L, "position" to 90_000L, "playing" to true)), told())
        player.lost()
        assertFalse(pretend.watched)
        symfonium.set(State.PAUSED)
        pass(MINUTE)
        assertEquals(1, said.size)
        assertEquals(0, due.size)
    }

    @Test fun `each change is said once, and that a song goes on isn't one`() {
        val music = app(state = State.PLAYING)
        ask()
        pass(MINUTE)
        // As a player which says where it is each second.
        pretend.onChanged()
        pass(1000)
        assertEquals(1, told().size)
        // A new song comes as several changes.
        music.set(State.WAITING, WANTED, 0)
        music.set(State.PLAYING)
        pass(1000)
        assertEquals(2, told().size)
        assertEquals(WANTED.title, told().last()["title"])
        assertFalse("id" in told().last())
        // He jumps within it.
        music.set(State.PLAYING, at = 100_000)
        pass(1000)
        assertEquals(3, told().size)
        assertEquals(100_250L, told().last()["position"])
        music.set(State.PAUSED)
        pass(1000)
        assertEquals(false, told().last()["playing"])
        assertEquals(4, told().size)
    }

    @Test fun `of two players it is the one which plays, or else the last which did`() {
        val music = app()
        val podcast = app(PODCASTS, Song("Episode 9", null, null, null), State.PLAYING)
        ask()
        assertEquals(PODCASTS, told().last()["app"])
        assertEquals(false, told().last()["symfonium"])
        assertNull(told().last()["duration"])
        podcast.set(State.PAUSED)
        pass(1000)
        assertEquals(PODCASTS to false, told().last().let { it["app"] to it["playing"] })
        act("play")
        assertEquals(State.PLAYING to State.PAUSED, podcast.state to music.state)
        podcast.set(State.PAUSED)
        music.set(State.PLAYING)
        pass(1000)
        assertEquals(SYMFONIUM, told().last()["app"])
        act("pause")
        assertEquals(State.PAUSED, music.state)
    }

    @Test fun `with no player it says that there is none`() {
        ask()
        assertEquals(listOf(mapOf<String, Any?>("id" to "player-1", "access" to true)), told())
    }

    @Test fun `a name which would break the line or is far too long is mended`() {
        app(song = Song("Two\nlines", "x".repeat(5000), " ", 1000))
        ask()
        assertEquals("Two lines", told().last()["title"])
        assertEquals(200, (told().last()["artist"] as String).length)
        assertNull(told().last()["album"])
    }

    @Test fun `music which is paused says for how long it has been, once`() {
        val music = app(state = State.PLAYING)
        ask()
        assertFalse("paused_for" in told().last())
        music.set(State.PAUSED)
        pass(1000)
        assertEquals(250L, told().last()["paused_for"])
        // That it gets longer is no change to tell of.
        pretend.onChanged()
        pass(MINUTE)
        assertEquals(2, told().size)
        // A brain which asks much later, on another connection, is told as well.
        player.lost()
        pass(10 * MINUTE)
        ask()
        assertEquals(11 * MINUTE + 1000, told().last()["paused_for"])
    }

    // While Nova has the sound

    @Test fun `music which only waits for Nova to finish still counts as playing, where it was`() {
        val music = app(state = State.PLAYING)
        ask()
        player.hold(true)
        music.set(State.PAUSED)
        pass(10_000)
        assertEquals(1, told().size - 1)
        assertEquals(listOf(true, true, 30_000L), listOf("playing", "hushed", "position").map { told().last()[it] })
        // Only Nova has it wait, which is no pause of his.
        assertFalse("paused_for" in told().last())
        player.hold(false)
        pass(400)
        music.set(State.PLAYING)
        pass(1000)
        assertEquals(true, told().last()["playing"])
        assertFalse("hushed" in told().last())
        assertTrue(told().all { it["playing"] == true })
    }

    @Test fun `music which doesn't come back after Nova has finished no longer counts`() {
        val music = app(state = State.PLAYING)
        ask()
        player.hold(true)
        music.set(State.PAUSED)
        pass(1000)
        player.hold(false)
        pass(5000)
        assertEquals(false, told().last()["playing"])
    }

    @Test fun `said to pause while Nova has the sound, it stays paused, and said to play it is left to come back by itself`() {
        val music = app(state = State.PLAYING)
        ask()
        player.hold(true)
        music.set(State.PAUSED)
        pass(1000)
        act("play")
        assertEquals(0, pretend.log.size)
        assertEquals(0, starts)
        act("pause")
        pass(1000)
        assertEquals(listOf("$SYMFONIUM pause"), pretend.log)
        assertEquals(false, told().last()["playing"])
        // What was paused all along isn't said to play for Nova's sake either.
        player.hold(false)
        player.hold(true)
        pass(5000)
        assertEquals(false, told().last()["playing"])
    }

    // What it is told to do

    @Test fun `each of the brain's words is done to the one which plays, and answered`() {
        app(PODCASTS, state = State.PLAYING)
        ask()
        for (word in listOf("next", "previous", "pause", "play")) act(word)
        act("seek", "to" to 45_000)
        act("seek", "to" to 900_000)
        assertEquals(listOf("next", "previous", "pause", "play", "seek 45000", "seek 200000").map { "$PODCASTS $it" }, pretend.log)
        assertEquals(List(6) { mapOf<String, Any?>("id" to "player-2", "ok" to true) }, answers())
        assertEquals(1, starts)
    }

    @Test fun `a word which makes no sense is refused, and with no player there is nothing to do it to`() {
        ask()
        act("dance")
        act("seek")
        act("pause")
        assertEquals(listOf("refused", "refused", "no_player").map { problem(it, "player-2") }, answers())
        // An app which is closed may still be woken by the button.
        act("play")
        assertEquals(listOf("button play"), pretend.log)
    }

    // The access

    @Test fun `without access it says only that, and the buttons do what they can`() {
        app(state = State.PLAYING)
        pretend.access = false
        ask()
        assertEquals(listOf(mapOf<String, Any?>("id" to "player-1", "access" to false)), told())
        assertEquals(0, asked + wanted)
        for (word in listOf("play", "pause", "next", "previous")) act(word)
        assertEquals(listOf("play", "pause", "next", "previous").map { "button $it" }, pretend.log)
        act("seek", "to" to 1000)
        play()
        assertEquals(listOf(problem("not_allowed", "player-2"), problem("not_allowed", "player-3")), answers().takeLast(2))
        assertEquals(4, pretend.log.size)
    }

    @Test fun `he is asked for it as the music is spoken of, and on a drive it is only noted`() {
        pretend.access = false
        ask()
        assertEquals(0 to 0, asked to wanted)
        say("player_ask", "id" to "player-4", "wanted" to true)
        assertEquals(0 to 1, asked to wanted)
        mayAsk = true
        play()
        assertEquals(1 to 1, asked to wanted)
        pretend.access = true
        say("player_ask", "id" to "player-5", "wanted" to true)
        assertEquals(1 to 1, asked to wanted)
    }

    @Test fun `access which is given is used at once, and one taken back is said`() {
        val music = app(state = State.PLAYING)
        pretend.access = false
        ask()
        assertFalse(pretend.watched)
        pretend.access = true
        player.look()
        pass(1000)
        assertTrue(pretend.watched)
        assertEquals(OLD.title, told().last()["title"])
        pretend.access = false
        music.set(State.PLAYING)
        pass(1000)
        assertEquals(mapOf<String, Any?>("access" to false), told().last())
        // With no link it is of no use to know.
        player.lost()
        pretend.access = true
        player.look()
        pass(1000)
        assertFalse(pretend.watched)
    }

    // A playlist

    @Test fun `a closed player is woken with nothing heard, and goes on at the place the song has got to by then`() {
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals(listOf("fetch", "start From Nova"), pretend.log.take(2))
        assertEquals(1, answers().size)
        assertEquals(setOf(WANTED.title), symfonium.heard.keys)
        assertEquals(1, starts)
        // And the brain is told what plays, without having to ask.
        assertEquals(WANTED.title, told().last()["title"])
        assertEquals(true, told().last()["playing"])
    }

    @Test fun `one which has its last song still never plays that`() {
        val music = app()
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals("$SYMFONIUM pause", pretend.log.first())
        assertEquals(0, music.heardOf(OLD))
        // Of the song only a moment from its start, before it is where it should be.
        assertFalse("$SYMFONIUM play" in pretend.log)
    }

    @Test fun `what plays there is paused before the playlist comes`() {
        val music = app(state = State.PLAYING)
        ask()
        val from = time
        play()
        pass(1000)
        assertEquals(State.PAUSED, music.state)
        assertEquals(0, answers().size)
        pass(GIVE_UP)
        assertMoved(from)
        // While it was changing over nothing was said of it, as none of that is what he listens to.
        assertEquals(listOf(OLD.title, WANTED.title), told().map { it["title"] })
    }

    @Test fun `with no place it begins at the song's start`() {
        ask()
        play(at = null, age = null)
        pass(GIVE_UP)
        assertEquals(true, answers().single()["ok"])
        assertFalse(pretend.log.any { "seek" in it })
    }

    @Test fun `music which is paused where it comes from goes on from just there, whatever time has gone by`() {
        app()
        pretend.fetchTakes = 4000
        play(at = 60_000, age = 500, still = true)
        val since = time
        while (answers().isEmpty() && time - since < GIVE_UP) pass(50)
        assertEquals(true, answers().single()["ok"])
        assertTrue(time - since > 4000)
        assertEquals(60_400.0, symfonium.position.toDouble(), 400.0)
        assertEquals(1, pretend.count("$SYMFONIUM seek 60000"))
        assertEquals(1, pretend.log.count { "seek" in it })
    }

    @Test fun `a place past the end is the song's last moment, after which the next one comes`() {
        ask()
        play(at = 239_000, age = 3000)
        pass(GIVE_UP)
        assertTrue("$SYMFONIUM seek 239500" in pretend.log)
        assertEquals(true, answers().single()["ok"])
    }

    @Test fun `a playlist it has yet to fetch is asked for again until it is there`() {
        pretend.fetchTakes = 4500
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertTrue(pretend.count("start From Nova") > 1)
    }

    @Test fun `the song its old copy begins with is paused at once, and the right one waited for`() {
        val other = Song("Another Song", "The Examples", "Old Songs", 180_000)
        pretend.before = other
        pretend.fetchTakes = 3000
        app()
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        val heard = symfonium.heardOf(other)
        assertTrue("$heard ms of it were heard", heard in 1..200)
        assertEquals(0, symfonium.heardOf(OLD))
    }

    @Test fun `a session which is behind with its song is only paused until it has caught up`() {
        pretend.showsLateBy = 250
        app()
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals(1, pretend.count("start From Nova"))
    }

    @Test fun `another recording of the song isn't the song`() {
        pretend.after = WANTED.copy(duration = 251_000)
        ask()
        play()
        pass(GIVE_UP)
        assertEquals(listOf(problem("not_seen", "player-3")), answers())
        assertEquals(State.PAUSED, symfonium.state)
        assertFalse(pretend.holdsWake)
    }

    @Test fun `where Android doesn't let it begin, a press on play does, and its last song is paused at once`() {
        pretend.holdingHelps = false
        val music = app()
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals(1, pretend.count("$SYMFONIUM play"))
        val heard = music.heardOf(OLD)
        assertTrue("$heard ms of it were heard", heard <= 200)
    }

    @Test fun `the button is pressed only if it is Symfonium's`() {
        pretend.holdingHelps = false
        pretend.buttonsGoTo = PODCASTS
        ask()
        play()
        pass(GIVE_UP)
        assertEquals(listOf(problem("refused", "player-3")), answers())
        assertEquals(0, pretend.count("button play"))
        pretend.buttonsGoTo = SYMFONIUM
        pretend.fetchTakes = 500
        val from = time
        play()
        pass(GIVE_UP)
        assertEquals(1, pretend.count("button play"))
        assertMoved(from)
    }

    @Test fun `the song which it had last, going on by a press, isn't yet the playlist`() {
        pretend.holdingHelps = false
        pretend.after = null
        app(song = WANTED)
        ask()
        play()
        pass(GIVE_UP)
        assertEquals(false, answers().single()["ok"])
        assertTrue(symfonium.heardOf(WANTED) <= 200)
    }

    @Test fun `given up it is paused, and stays so if the playlist comes after all`() {
        pretend.startTakes = 4000
        pretend.fetchTakes = 11_000
        ask()
        play()
        pass(GIVE_UP)
        assertEquals(listOf(problem("refused", "player-3")), answers())
        pass(10_000)
        assertEquals(State.PAUSED, symfonium.state)
        assertTrue(symfonium.heardOf(WANTED) <= 400)
        // After that it is his own again.
        pass(MINUTE)
        symfonium.set(State.PLAYING)
        pass(MINUTE)
        assertEquals(State.PLAYING, symfonium.state)
        assertEquals(1, answers().size)
    }

    @Test fun `he can have it play straight after it was given up`() {
        pretend.after = OLD
        ask()
        play()
        pass(GIVE_UP + 500)
        symfonium.set(State.PAUSED, WANTED)
        act("play")
        pass(5000)
        assertEquals(State.PLAYING, symfonium.state)
    }

    @Test fun `a song which won't be sought is playing all the same`() {
        pretend.seekWorks = false
        ask()
        play()
        pass(GIVE_UP)
        assertEquals(2, pretend.log.count { "seek" in it })
        assertEquals(true, answers().single()["ok"])
        assertTrue(answers().single()["position"] as Long in 1000..5000)
    }

    @Test fun `with no Symfonium on the phone it says so`() {
        pretend.symfonium = false
        ask()
        play()
        assertEquals(listOf(problem("no_player", "player-3")), answers())
        assertEquals(0, pretend.log.size)
    }

    @Test fun `a pause meanwhile keeps it from beginning, and a second playlist takes its place`() {
        ask()
        play()
        pass(2200)
        act("pause")
        assertEquals(listOf(problem("dropped", "player-3"), mapOf<String, Any?>("id" to "player-2", "ok" to true)), answers())
        pass(MINUTE)
        assertEquals(State.PAUSED, symfonium.state)
        play()
        pass(1000)
        val from = time
        play(id = "player-6")
        assertEquals(problem("dropped", "player-3"), answers().last())
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals("player-6", answers().last()["id"])
    }

    @Test fun `with the connection gone meanwhile it doesn't begin, as the music goes on where it was`() {
        ask()
        play()
        pass(2000)
        player.lost()
        assertFalse(pretend.holdsWake)
        pass(MINUTE)
        assertEquals(State.PAUSED, symfonium.state)
        assertTrue(symfonium.heardOf(WANTED) <= 200)
        assertEquals(0, due.size)
    }

    @Test fun `it isn't told to play over what he begins to say meanwhile, and goes on once Nova has finished`() {
        ask()
        val from = time
        player.hold(true)
        play()
        // Asked for at the phone itself Nova has the sound already, and the music takes it.
        pass(3000)
        player.hold(false)
        assertEquals(State.PLAYING, symfonium.state)
        player.hold(true)
        symfonium.set(State.PAUSED)
        pass(5000)
        assertEquals(1, pretend.count("start From Nova"))
        player.hold(false)
        symfonium.set(State.PLAYING)
        pass(2000)
        assertMoved(from)
    }

    @Test fun `another app which plays is let go on until the playlist takes over`() {
        val podcast = app(PODCASTS, state = State.PLAYING)
        ask()
        play()
        pass(1000)
        assertEquals(State.PLAYING, podcast.state)
        assertFalse("$PODCASTS pause" in pretend.log)
    }

    // One which begins later than it was looked for

    @Test fun `a playlist which takes as long as it was seen to is told to begin once`() {
        pretend.startTakes = 2300
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals(1, pretend.count("start From Nova"))
    }

    @Test fun `one which begins once more after it was said to play goes on where it was`() {
        pretend.startTakes = 3500
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertTrue(pretend.count("start From Nova") > 1)
        assertMoved(from)
        pass(10_000)
        assertMoved(from)
        assertEquals(1, answers().size)
    }

    @Test fun `a second playlist straight after the first goes on where it was once both have begun`() {
        pretend.startTakes = 3500
        ask()
        play()
        pass(2000)
        assertEquals(1, pretend.count("start From Nova"))
        val from = time
        play(id = "player-4")
        // The first one's start brings the song, and then its own begins that anew.
        pass(GIVE_UP)
        assertMoved(from)
        assertEquals(listOf("player-3" to false, "player-4" to true), answers().map { it["id"] to it["ok"] })
    }

    @Test fun `paused music is sought even to where its song seems to be already`() {
        app()
        play(at = 400, still = true)
        pass(GIVE_UP)
        assertEquals(true, answers().single()["ok"])
        assertEquals(1, pretend.count("$SYMFONIUM seek 400"))
    }

    @Test fun `it goes on where he sought it since, stays paused if he paused it, and is left alone once he skips`() {
        pretend.startTakes = 3500
        ask()
        play()
        pass(7000)
        assertEquals(true, answers().last()["ok"])
        act("seek", "to" to 200_000)
        pass(5000)
        assertEquals(205_000.0, symfonium.position.toDouble(), 750.0)
        play()
        pass(7000)
        act("pause")
        pass(MINUTE)
        assertEquals(State.PAUSED, symfonium.state)
        play()
        pass(7000)
        symfonium.set(State.PLAYING, OLD, 0)
        val before = pretend.log.size
        pass(1000)
        assertEquals(before, pretend.log.size)
    }

    @Test fun `a skip or a seek straight after it was told to begin keeps it from beginning`() {
        for (word in listOf("next", "previous", "seek")) {
            app()
            ask()
            play()
            pass(2000)
            assertEquals(1, pretend.count("start From Nova"))
            act(word, "to" to 1000)
            assertEquals(listOf("dropped", null), answers().takeLast(2).map { it["problem"] })
            pass(MINUTE)
            assertEquals(word, State.PAUSED, symfonium.state)
            assertTrue(symfonium.heardOf(WANTED) <= 200)
            pretend.apps.clear()
            pretend.log.clear()
        }
    }

    @Test fun `what he has play instead goes on, and only the playlist is kept from it`() {
        val music = app()
        ask()
        play()
        pass(2000)
        act("play")
        pass(500)
        assertEquals(State.PLAYING, music.state)
        pass(MINUTE)
        assertTrue(symfonium.heardOf(WANTED) <= 200)
        // Where the playlist never comes there is nothing to keep out.
        pretend.apps.clear()
        pretend.after = null
        val again = app()
        play()
        pass(2000)
        act("play")
        pass(MINUTE)
        assertEquals(State.PLAYING, again.state)
    }

    @Test fun `paused while its old copy is on its way, the song that begins with is paused as well`() {
        val other = Song("Another Song", "The Examples", "Old Songs", 180_000)
        pretend.before = other
        pretend.fetchTakes = 5000
        app()
        ask()
        play()
        pass(2000)
        act("pause")
        pass(10_000)
        assertEquals(State.PAUSED, symfonium.state)
        assertEquals(other, symfonium.song)
        assertTrue(symfonium.heardOf(other) <= 200)
        // From then on it is his own again.
        symfonium.set(State.PLAYING)
        pass(MINUTE)
        assertEquals(State.PLAYING, symfonium.state)
    }

    @Test fun `his own pause and skip once the song has come are left as they are`() {
        // It is told from Nova's by when it comes, for which there has to be time before it is in its place.
        pretend.seekWorks = false
        ask()
        play()
        pass(3500)
        assertEquals(0, answers().size)
        symfonium.set(State.PAUSED)
        pass(1000)
        assertEquals(listOf(problem("dropped", "player-3")), answers())
        pass(MINUTE)
        assertEquals(State.PAUSED, symfonium.state)
        play()
        pass(3500)
        assertEquals(1, answers().size)
        symfonium.set(State.PLAYING, OLD, 0)
        pass(MINUTE)
        assertEquals(problem("dropped", "player-3"), answers().last())
        assertEquals(State.PLAYING to OLD, symfonium.state to symfonium.song)
    }

    @Test fun `music which takes a moment to come back after Nova wasn't paused by him`() {
        pretend.seekWorks = false
        ask()
        play()
        pass(3500)
        player.hold(true)
        symfonium.set(State.PAUSED)
        pass(1000)
        player.hold(false)
        pass(1500)
        assertEquals(0, answers().size)
        symfonium.set(State.PLAYING)
        pass(GIVE_UP)
        assertEquals(true, answers().single()["ok"])
    }

    @Test fun `given up while Nova has the sound, it no longer counts as playing`() {
        pretend.seekWorks = false
        ask()
        play()
        pass(3500)
        player.hold(true)
        symfonium.set(State.PAUSED)
        pass(GIVE_UP)
        assertEquals(problem("not_seen", "player-3"), answers().last())
        assertEquals(false, told().last()["playing"])
    }

    @Test fun `the song it had last, played by the press, isn't taken for the playlist which begins with it`() {
        pretend.holdingHelps = false
        pretend.pressTakes = 1100
        pretend.startTakes = 1000
        app(song = WANTED)
        ask()
        val from = time
        play()
        pass(GIVE_UP)
        assertMoved(from)
        pass(10_000)
        assertMoved(from)
        assertEquals(1, answers().size)
    }

    // How Nova's having the sound is known

    @Test fun `the wait for music to come back begins anew each time Nova has finished`() {
        val music = app(state = State.PLAYING)
        ask()
        player.hold(true)
        music.set(State.PAUSED)
        pass(1000)
        player.hold(false)
        pass(1000)
        player.hold(true)
        pass(500)
        player.hold(false)
        pass(2000)
        assertEquals(true, told().last()["playing"])
        pass(2000)
        assertEquals(false, told().last()["playing"])
    }

    @Test fun `music which was quicker to pause than Nova to look is known by what was last said`() {
        val music = app(state = State.PLAYING)
        ask()
        music.set(State.PAUSED)
        player.hold(true)
        pass(1000)
        assertEquals(listOf(true, true), listOf("playing", "hushed").map { told().last()[it] })
    }

    @Test fun `a ring with no link looks at nothing, and a tap before the brain has asked does`() {
        val music = app(state = State.PLAYING)
        player.hold(true, rings = true)
        pass(1000)
        assertEquals(0, pretend.looks)
        player.hold(false, rings = true)
        player.hold(true)
        music.set(State.PAUSED)
        ask()
        assertEquals(true, told().last()["hushed"])
    }

    // Which song it is

    @Test fun `a song is known by its title and length, however either app writes it`() {
        fun shown(title: String?, artist: String? = null, duration: Long? = null) = Shown(SYMFONIUM, title, artist, null, duration, 0, State.PLAYING)
        assertTrue(isSong(shown("DON’T STOP [Live]", "Somebody", 240_900), WANTED))
        assertFalse(isSong(shown("Don't Stop", WANTED.artist, 240_000), WANTED))
        assertFalse(isSong(shown(null, WANTED.artist, 240_000), WANTED))
        // With no length it is by the artist.
        assertTrue(isSong(shown(WANTED.title, "Example"), WANTED))
        assertFalse(isSong(shown(WANTED.title, "Somebody"), WANTED))
        // A title of nothing but marks is still one, and the brain may have cut a long one.
        assertTrue(isSong(shown("???"), Song("???", null, null, null)))
        assertFalse(isSong(shown("???"), Song("!!!", null, null, null)))
        assertTrue(isSong(shown("long ".repeat(30)), Song("long ".repeat(20), null, null, null)))
        assertFalse(isSong(shown("Songs"), Song("Song", null, null, null)))
    }
}
