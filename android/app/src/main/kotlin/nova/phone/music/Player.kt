package nova.phone.music

import nova.phone.link.Message
import nova.phone.talk.number
import nova.phone.talk.text
import org.json.JSONObject
import java.text.Normalizer
import kotlin.math.abs

/** The player which plays from the user's own server, and the only one which is started with a playlist. */
const val SYMFONIUM = "app.symfonik.music.player"

/** How long a playlist has to begin, in milliseconds. The brain waits a second and a half longer. */
const val GIVE_UP = 12_000L

/** How often the player is looked at meanwhile. What plays by mistake is heard for about this long. */
private const val LOOK = 100L

/** How long after it was told to fetch its playlists it is told to play one, and then again if it hasn't. */
private const val FETCHING = 1500L
private const val AGAIN = 2000L

/** How long it is given to wake from a press on play, and until when it is told to play, so that it doesn't begin once that is given up. */
private const val WAKING = 1000L
private const val LAST_TRY = 10_000L

/** How near to its place a song is right, and how long a seek is waited for before it is done once more. */
private const val NEAR = 750L
private const val SEEKING = 1000L

/** How long before the end of a song it is begun at the latest. The next one then comes by itself. */
private const val LEFT = 500L

/** For how long after it was given up the playlist is kept from beginning all the same. */
private const val LATE = 10_000L

/** How long the changes of a player are left to settle, as a new song comes as several. */
private const val SETTLES = 250L

/** How far a song may be from where it should have got to before it was sought. */
private const val SOUGHT = 2000L

/** How long after Nova lets go of the sound the music she has paused may take to go on. */
private const val COMES_BACK = 3000L

/** How far two lengths of the same song may be apart, as one of the two is often whole seconds. */
private const val SAME_LENGTH = 2000L

/** How much of a name the brain is told, and from which length on one of the brain's may have been cut. */
private const val MOST_NAME = 200
private const val MAY_BE_CUT = 80

/** What a player does, as far as it matters here. [WAITING] is that it is about to play. */
enum class State { PLAYING, WAITING, PAUSED }

/** What an app's media session shows. The [duration] and the [position] now are in milliseconds, and what isn't known is null. */
data class Shown(
    val app: String, val title: String?, val artist: String?, val album: String?, val duration: Long?, val position: Long, val state: State,
)

/** A press on a button of the player's, known to the brain by its [word]. */
enum class Press(val word: String) { PLAY("play"), PAUSE("pause"), NEXT("next"), PREVIOUS("previous") }

/** Android's own of the players on the phone. All of it is called on the one thread. */
interface Players {
    /** Whether the user lets the app see what plays, which Android calls notification access. */
    val access: Boolean

    /** Whether the phone has [SYMFONIUM]. */
    val symfonium: Boolean

    /** Whose the media buttons are now, or "" for nobody's. */
    val buttonsGoTo: String

    /** Called, on any thread, when something of what [all] gives may have changed, while it is watched for. */
    var onChanged: () -> Unit

    fun watch(on: Boolean)

    /** What each app shows, the one which last began to play first. Nova isn't one of them. None without [access]. */
    fun all(): List<Shown>

    fun press(app: String, what: Press)
    fun seek(app: String, to: Long)

    /** Presses a media button, for whichever app has those. */
    fun button(what: Press)

    /**
     * Has [SYMFONIUM] run and lets it begin to play by itself, until what this gives is called. Nothing is heard of it. [ready]
     * is called once, from any thread, as soon as that is so, or at once if it can't be.
     */
    fun wake(ready: () -> Unit): () -> Unit

    /** Has [SYMFONIUM] fetch its playlists. */
    fun fetch()

    /** Has it play a playlist from the start, in order. */
    fun start(playlist: String)
}

/** The song a playlist is to begin with. */
data class Song(val title: String, val artist: String?, val album: String?, val duration: Long?)

private val MARKS = Regex("""[^\p{L}\p{N}]+""")

/** A name with nothing but its letters and digits, as two apps write the rest in their own way. */
private fun plain(name: String) = Normalizer.normalize(name, Normalizer.Form.NFKC).lowercase().let { all -> all.replace(MARKS, "").ifEmpty { all.trim() } }

/** Whether two names are the same, where the brain may have cut the one it [asked] for. */
private fun same(name: String, asked: String): Boolean =
    plain(name) == plain(asked) || (asked.length >= MAY_BE_CUT && plain(name).startsWith(plain(asked)))

/**
 * Whether what a player [shown] is that [song]: by its title and its length, as another recording of it has another one.
 * Where one of the lengths isn't known it is by the artist, who may be one of several.
 */
internal fun isSong(shown: Shown, song: Song): Boolean {
    if (shown.title == null || !same(shown.title, song.title)) return false
    if (shown.duration != null && song.duration != null) return abs(shown.duration - song.duration) <= SAME_LENGTH
    if (shown.artist == null || song.artist == null) return true
    return plain(shown.artist).contains(plain(song.artist)) || plain(song.artist).contains(plain(shown.artist))
}

/**
 * The music on the phone: tells the brain what plays, does what it says to that, and has [SYMFONIUM] play a playlist from
 * a certain place in its first song. That one never answers, so only what its session shows counts.
 *
 * Nothing is watched until the brain asks, nor once the connection it asked on is [lost]. What plays is in no file and no
 * log: it goes to the brain which asked, and is kept until the next change to see that there is one.
 *
 * All of it runs on one thread, [later]'s, which runs things there after so many milliseconds. [running] is a clock which
 * goes on while the phone sleeps. [mayAsk] is whether the user can be asked for access now: with the app's first screen
 * in front and never on a drive. [ask] does so, and [wants] notes it for when he next opens the app. [onStarts] is called
 * just before music is begun, so that Talk knows whose doing it is.
 */
class Player(
    private val players: Players, private val later: (Long, () -> Unit) -> Unit, private val running: () -> Long,
    private val mayAsk: () -> Boolean, private val ask: () -> Unit, private val wants: () -> Unit, private val onStarts: () -> Unit,
) {
    // Says something on the connection the brain asked on, or null while nothing is watched.
    private var tell: ((String, Map<String, Any?>) -> Unit)? = null

    // What the brain was last told, and when, and whether a look at whether that has changed is on its way.
    private var told: Map<String, Any?>? = null
    private var toldAt = 0L
    private var settling = false

    // The app which plays, or last did.
    private var last: String? = null

    // Whether Nova has the sound, and the app which paused for that and goes on by itself.
    private var held = false
    private var hushed: String? = null

    private var starting: Start? = null

    // What a playlist which was given up is known by while it is kept from beginning.
    private var late: Any? = null

    init {
        players.onChanged = { later(0) { changed() } }
    }

    /** Does what the brain says in one of its player messages, and answers it by [answer]. */
    fun take(message: Message, answer: (String, Map<String, Any?>) -> Unit) {
        val id = message.fields.text("id") ?: return
        when (message.type) {
            "player_ask" -> {
                tell = answer
                players.watch(true)
                if (message.fields.opt("wanted") == true && !players.access) wantAccess()
                say(id)
            }
            "player_do" -> act(message.fields) { problem -> answer("player_done", done(id, problem)) }
            "player_play" -> play(id, message.fields, answer)
        }
    }

    /** The connection is gone. A playlist which is just beginning is stopped, as nobody hears that it does, and the music goes on elsewhere. */
    fun lost() {
        if (tell == null && starting == null) return
        tell = null
        told = null
        players.watch(false)
        drop(quiet = true)
    }

    /** Whether Nova has the sound, which pauses other apps. It is said just before she asks for it. */
    fun hold(on: Boolean, rings: Boolean = false) {
        if (on == held) return
        held = on
        starting?.cutIn = on
        if (on) {
            // Another look, as it may not be watched for yet.
            hushed = playing()?.app ?: hushed
        } else {
            val app = hushed ?: return
            later(COMES_BACK) {
                if (!held && hushed == app) {
                    hushed = null
                    changed()
                }
            }
        }
    }

    /** The user may have given access, or taken it back. */
    fun look() {
        if (tell == null) return
        players.watch(true)
        changed()
    }

    // What plays

    private fun playing() = players.all().firstOrNull { it.state == State.PLAYING }

    /** The one which plays, or is paused by Nova, or else the last which did. */
    private fun current(): Shown? {
        val all = players.all()
        val now = all.firstOrNull { it.state == State.PLAYING }
        if (now != null) {
            last = now.app
            if (!held && now.app == hushed) hushed = null
        }
        return now ?: all.firstOrNull { it.app == hushed } ?: all.firstOrNull { it.app == last } ?: all.firstOrNull()
    }

    private fun fields(): Map<String, Any?> {
        if (!players.access) return mapOf("access" to false)
        val now = current() ?: return mapOf("access" to true)
        val hush = now.app == hushed && now.state != State.PLAYING
        return mapOf("access" to true, "app" to now.app, "symfonium" to (now.app == SYMFONIUM), "title" to tidy(now.title),
            "artist" to tidy(now.artist), "album" to tidy(now.album), "duration" to now.duration, "position" to now.position,
            "playing" to (now.state == State.PLAYING || hush)) + (if (hush) mapOf("hushed" to true) else emptyMap())
    }

    private fun tidy(name: String?) = name?.replace(Regex("""\p{Cntrl}+"""), " ")?.trim()?.take(MOST_NAME)?.ifEmpty { null }

    private fun say(id: String? = null, now: Map<String, Any?> = fields()) {
        told = now
        toldAt = running()
        tell?.invoke("player", (if (id != null) mapOf("id" to id) else emptyMap()) + now)
    }

    private fun changed() {
        if (tell == null || settling) return
        // At each change, or one which played only for a moment would never have been the last.
        current()
        settling = true
        later(SETTLES) {
            settling = false
            // What plays as a playlist begins is not yet what he listens to, and is looked at again once it is.
            if (tell != null && starting == null) sayIfNew()
        }
    }

    private fun sayIfNew() {
        val now = fields()
        val before = told
        if (before != null && now - "position" == before - "position") {
            val from = before["position"] as? Long ?: return
            val gone = if (before["playing"] == true && "hushed" !in before) running() - toldAt else 0
            if (abs(now["position"] as Long - from - gone) <= SOUGHT) return
        }
        say(now = now)
    }

    // What is done to it

    private fun done(id: String, problem: String?) = mapOf("id" to id, "ok" to (problem == null)) +
        (if (problem != null) mapOf("problem" to problem) else emptyMap())

    /** Nobody is asked twice at once, and at the wheel nobody is. */
    private fun wantAccess() = if (mayAsk()) ask() else wants()

    private fun act(fields: JSONObject, end: (String?) -> Unit) {
        val word = fields.text("do")
        val press = Press.entries.firstOrNull { it.word == word }
        val to = fields.number("to")?.toLong()?.coerceAtLeast(0)
        if (press == null && (word != "seek" || to == null)) return end("refused")
        // Whatever he wants now, it isn't that a playlist takes the place of it in a moment.
        if (press != Press.PAUSE) late = null
        val dropped = drop(quiet = press == Press.PAUSE)
        if (!players.access) {
            wantAccess()
            if (press == null) return end("not_allowed")
            if (press == Press.PLAY) onStarts()
            players.button(press)
            return end(null)
        }
        val now = current()
        when {
            press == null -> if (now == null) return end("no_player") else players.seek(now.app, to!!.coerceAtMost(now.duration ?: to))
            // It goes on by itself once Nova has finished.
            press == Press.PLAY && now != null && now.app == hushed -> {}
            press == Press.PLAY -> {
                onStarts()
                // With no session there may still be an app which is woken by the button.
                if (now != null) players.press(now.app, press) else players.button(press)
            }
            // A playlist which was just beginning needn't have a session yet.
            now == null -> return end(if (dropped && press == Press.PAUSE) null else "no_player")
            else -> {
                if (press == Press.PAUSE) hushed = null
                players.press(now.app, press)
            }
        }
        changed()
        end(null)
    }

    private fun play(id: String, fields: JSONObject, answer: (String, Map<String, Any?>) -> Unit) {
        val playlist = fields.text("playlist")?.takeIf { it.isNotBlank() }
        val said = fields.optJSONObject("song")
        val title = said?.text("title")?.takeIf { it.isNotBlank() }
        fun cannot(problem: String) = answer("player_done", done(id, problem))
        if (playlist == null || title == null) return cannot("refused")
        if (!players.symfonium) return cannot("no_player")
        if (!players.access) {
            wantAccess()
            return cannot("not_allowed")
        }
        drop(quiet = false)
        late = null
        val song = Song(title, said.text("artist"), said.text("album"), said.number("duration")?.toLong()?.takeIf { it > 0 })
        val at = fields.number("at")?.let { it.toLong() + (fields.number("age")?.toLong() ?: 0).coerceAtLeast(0) }
        starting = Start(id, playlist, song, at, answer).also { it.begin() }
    }

    /**
     * Gives a playlist up which is just beginning, as something else is wanted, and says whether there was one. If it is to
     * be [quiet] it is kept from beginning later.
     */
    private fun drop(quiet: Boolean): Boolean {
        val old = starting ?: return false
        old.end(done(old.id, "dropped"))
        if (quiet) old.silence()
        return true
    }

    /**
     * A playlist which begins with [song], [at] so many milliseconds in it as the message came, or from its start for null.
     *
     * It is told to play only once it has been told to be quiet, so that nothing of what it had last is heard, and again as
     * long as the song hasn't come, as it may not have the playlist yet. Whatever else it plays by then is paused at once.
     */
    private inner class Start(
        val id: String, private val playlist: String, private val song: Song, private val at: Long?,
        private val answer: (String, Map<String, Any?>) -> Unit,
    ) {
        private val began = running()
        private var letGo: () -> Unit = {}
        private var ready = false

        // When it is next told to play, and how often it was.
        private var next = 0L
        private var starts = 0

        // Whether it was since its play was last pressed, before which all it plays is what it had last.
        private var asked = false
        private var pressed = false

        // Whether it has played anything at all, and whether it is paused for playing something else.
        private var played = false
        private var wrong = false

        // Where the song was as it was first seen to play.
        private var from: Long? = null
        private var sought = 0L
        private var seeks = 0

        // Whether Nova has taken the sound since it began. To play then would be over what the user says, or she does.
        var cutIn = false

        private val gone get() = running() - began
        private fun shown() = players.all().firstOrNull { it.app == SYMFONIUM }

        fun begin() {
            val release = players.wake { later(0) { awake() } }
            // It may have been ready before this was known.
            letGo = release
            later(FETCHING) { awake() }
        }

        private fun awake() {
            if (ready || starting !== this) return
            ready = true
            if (shown() != null) players.press(SYMFONIUM, Press.PAUSE)
            hushed = null
            players.fetch()
            next = running() + FETCHING
            step()
        }

        private fun step() {
            if (starting !== this) return
            if (!players.access) return giveUp("not_allowed")
            val shown = shown()
            val right = shown != null && isSong(shown, song)
            val plays = shown?.state == State.PLAYING
            if (gone >= GIVE_UP) {
                // Only its place in the song is missing.
                if (asked && right && plays && seeks > 0) return arrived(shown!!)
                return giveUp(if (played) "not_seen" else "refused")
            }
            when {
                !asked -> if (plays) players.press(SYMFONIUM, Press.PAUSE)
                right && plays -> {
                    played = true
                    wrong = false
                    if (inPlace(shown!!)) return arrived(shown)
                }
                plays -> {
                    played = true
                    wrong = true
                    from = null
                    players.press(SYMFONIUM, Press.PAUSE)
                }
                // Its session showed the last song a moment longer than it played it.
                right && wrong && shown?.state == State.PAUSED -> {
                    wrong = false
                    players.press(SYMFONIUM, Press.PLAY)
                }
            }
            if (!cutIn && running() >= next && gone <= LAST_TRY && !(asked && right && shown?.state != State.PAUSED)) tryAgain(shown)
            later(LOOK) { step() }
        }

        private fun tryAgain(shown: Shown?) {
            onStarts()
            if (starts == 2 && !played && !pressed) {
                // Android may not have let it begin by itself. A press on play does, and what it plays then is paused.
                pressed = true
                asked = false
                if (shown != null) players.press(SYMFONIUM, Press.PLAY)
                else if (players.buttonsGoTo == SYMFONIUM) players.button(Press.PLAY)
                // It may not have been let fetch them either.
                players.fetch()
                next = running() + WAKING
                return
            }
            // Awake only now, it may have missed that.
            if (pressed && !asked) players.fetch()
            players.start(playlist)
            starts++
            asked = true
            wrong = false
            next = running() + AGAIN
        }

        /** Whether the song plays where it should. It has to be seen to move first, and is then sought. */
        private fun inPlace(shown: Shown): Boolean {
            val first = from
            if (first == null || (seeks == 0 && shown.position <= first)) {
                from = shown.position
                return false
            }
            val length = shown.duration ?: song.duration
            val to = at?.let { it + gone }?.let { if (length != null) it.coerceAtMost(length - LEFT) else it }?.coerceAtLeast(0) ?: return true
            if (abs(shown.position - to) <= NEAR) return true
            if (seeks > 0 && running() - sought < SEEKING) return false
            // It plays, and twice is enough to be told.
            if (seeks == 2) return true
            seeks++
            sought = running()
            players.seek(SYMFONIUM, to)
            return false
        }

        private fun arrived(shown: Shown) {
            last = SYMFONIUM
            end(done(id, null) + ("position" to shown.position))
        }

        private fun giveUp(problem: String) {
            end(done(id, problem))
            silence()
        }

        /** Ends it with that answer. */
        fun end(with: Map<String, Any?>) {
            starting = null
            letGo()
            answer("player_done", with)
            changed()
        }

        /** Has the player paused, and for a while the song as well if it begins all the same. */
        fun silence() {
            players.press(SYMFONIUM, Press.PAUSE)
            val wait = Any()
            late = wait
            val until = running() + LATE
            fun watch() {
                if (late !== wait) return
                val shown = shown()
                if (shown != null && shown.state == State.PLAYING && isSong(shown, song)) players.press(SYMFONIUM, Press.PAUSE)
                if (running() < until) later(LOOK) { watch() } else late = null
            }
            watch()
        }
    }
}
