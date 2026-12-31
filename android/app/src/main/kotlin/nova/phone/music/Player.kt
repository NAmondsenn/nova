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

/**
 * How long after it was told to fetch its playlists it is told to play one, and then again if it hasn't. It was seen to take
 * 2.3 seconds with one which had changed, and 3.8 with a new one.
 */
private const val FETCHING = 1500L
private const val AGAIN = 3000L

/** For how long after it was told to play a playlist it may still begin it. */
private const val LANDS = 5000L

/** How long it is given to wake from a press on play, and until when it is told to play, so that it doesn't begin once that is given up. */
private const val WAKING = 1000L
private const val LAST_TRY = 10_000L

/** How near to its place a song is right, and how long a seek is waited for before it is done once more. */
private const val NEAR = 750L
private const val SEEKING = 1000L

/** How often in a row the song has to be seen paused to have been paused by somebody. */
private const val PAUSED_LOOKS = 3

/** How long before the end of a song it is begun at the latest. The next one then comes by itself. */
private const val LEFT = 500L

/** For how long after it was given up the song is kept from beginning all the same. */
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

/**
 * What an app's media session shows. The [duration] and the [position] now are in milliseconds, and so is for how long it has
 * been [paused], if it is. What isn't known is null.
 */
data class Shown(
    val app: String, val title: String?, val artist: String?, val album: String?, val duration: Long?, val position: Long, val state: State,
    val paused: Long? = null,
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

    // Whether Nova has the sound, and the app which paused for that and goes on by itself. That one's time to do so is known
    // by the third, until when what is paused needn't have been paused by the user.
    private var held = false
    private var hushed: String? = null
    private var coming: Any? = null

    private var starting: Start? = null

    // The last one while it may still begin, or begin once more, and what the looks at that are known by.
    private var after: Start? = null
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
        val old = starting ?: return
        old.end(done(old.id, "dropped"))
        old.keepOut(quiet = true)
    }

    /**
     * Whether Nova has the sound, which pauses other apps. It is said just before she asks for it, and [rings] is that it is
     * only for a ring, of which nobody asks what plays unless there is a link.
     */
    fun hold(on: Boolean, rings: Boolean = false) {
        if (on == held) return
        held = on
        starting?.cutIn = on
        if (on) {
            coming = null
            if (rings && tell == null) return
            // Another look, as it may not be watched for yet. It may have been quicker to pause than this to look.
            hushed = playing()?.app ?: lastSaidToPlay() ?: hushed
        } else {
            val wait = Any()
            coming = wait
            later(COMES_BACK) {
                if (coming === wait) {
                    coming = null
                    if (hushed != null) {
                        hushed = null
                        changed()
                    }
                }
            }
        }
    }

    /** The app the brain was last told plays. As a playlist begins that is no longer so, and isn't said. */
    private fun lastSaidToPlay() = told?.takeIf { it["playing"] == true && starting == null }?.get("app") as? String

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
            "playing" to (now.state == State.PLAYING || hush)) + when {
                hush -> mapOf("hushed" to true)
                now.paused != null -> mapOf("paused_for" to now.paused)
                else -> emptyMap()
            }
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
        // Neither its going on nor its being paused for longer is a change.
        val goesOn = setOf("position", "paused_for")
        if (before != null && now - goesOn == before - goesOn) {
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
        val dropped = starting
        dropped?.let { it.end(done(it.id, "dropped")) }
        (dropped ?: after)?.heed(press, to, fresh = dropped != null, here = current()?.app == SYMFONIUM)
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
            now == null -> return end(if (dropped != null && press == Press.PAUSE) null else "no_player")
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
        // It pauses whatever the one before still brings, until its own song has come. That may then begin once more by it.
        val twice = (starting ?: after)?.mayLand == true
        starting?.let { it.end(done(it.id, "dropped")) }
        letBe()
        val song = Song(title, said.text("artist"), said.text("album"), said.number("duration")?.toLong()?.takeIf { it > 0 })
        // An older brain never says so, and means music which plays on.
        val still = fields.opt("still") == true
        val age = if (still) 0L else (fields.number("age")?.toLong() ?: 0L).coerceAtLeast(0)
        val at = fields.number("at")?.let { it.toLong() + age }
        starting = Start(id, playlist, song, at, still, twice, answer).also { it.begin() }
    }

    /** Nothing is looked at any more for the last playlist's sake. */
    private fun letBe() {
        after = null
        late = null
    }

    /**
     * A playlist which begins with [song], [at] so many milliseconds in it as the message came, or from its start for null.
     * Where it comes from the song plays on meanwhile, unless it stands [still] there. [twice] is that the
     * one before may still begin as well.
     *
     * It is told to play only once it has been told to be quiet, so that nothing of what it had last is heard, and again as
     * long as the song hasn't come, as it may not have the playlist yet. Whatever else it plays by then is paused at once. Once
     * the song has come it isn't told again, and what is done to it then is the user's doing.
     *
     * It may do as it was told only seconds later, when this is long over. So it is looked at for as long as that may be: by
     * [keepOut] where the playlist isn't wanted any more, and by [keepOn] where it plays already and would begin anew.
     */
    private inner class Start(
        val id: String, private val playlist: String, private val song: Song, private val at: Long?,
        private val still: Boolean, private val twice: Boolean, private val answer: (String, Map<String, Any?>) -> Unit,
    ) {
        private val began = running()
        private var letGo: () -> Unit = {}
        private var ready = false

        // When it is next told to play, how often it was, and when it was last and first, leaving out what came to nothing.
        private var next = 0L
        private var starts = 0
        private var sent = 0L
        private var since = 0L

        // Whether it was since its play was last pressed, before which all it plays is what it had last.
        private var asked = false
        private var pressed = false

        // Whether it has played anything at all, whether the song has, and whether it is paused for playing something else.
        private var played = false
        private var came = false
        private var wrong = false

        // How often in a row the song was seen paused after that.
        private var rests = 0

        // Whether it has said that it plays, and where it was as it was last looked at since.
        private var settled = false
        private var place = 0L
        private var placeAt = 0L

        // Where the song was as it was last seen to play.
        private var from: Long? = null
        private var sought = 0L
        private var seeks = 0

        // Whether Nova has taken the sound since it began. To play then would be over what the user says, or she does.
        var cutIn = false

        /** Whether it may still begin by what it was told. */
        val mayLand get() = starts > 0 && running() < sent + LANDS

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
            // By a press on play what it had last goes on where it was, and that may be the very song.
            val itsLast = right && pressed && seeks == 0 && !came && !fromStart(shown!!)
            if (gone >= GIVE_UP) {
                // Only its place in the song is missing.
                if (asked && right && plays && came && seeks > 0) return arrived(shown!!)
                return giveUp(if (played) "not_seen" else "refused")
            }
            when {
                !asked || itsLast -> if (plays) players.press(SYMFONIUM, Press.PAUSE)
                right && plays -> {
                    played = true
                    came = true
                    rests = 0
                    wrong = false
                    if (inPlace(shown!!)) return arrived(shown)
                }
                // He went on to another.
                came && plays -> return hisOwn()
                came -> {
                    val his = shown?.state == State.PAUSED && !held && coming == null
                    rests = if (his) rests + 1 else 0
                    if (rests == PAUSED_LOOKS) return hisOwn()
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
            val onItsWay = asked && right && shown?.state != State.PAUSED
            if (!cutIn && !came && !onItsWay && running() >= next && gone <= LAST_TRY) tryAgain(shown)
            later(LOOK) { step() }
        }

        private fun tryAgain(shown: Shown?) {
            onStarts()
            if (starts == 2 && !played && !pressed && gone <= LAST_TRY - WAKING) {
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
            sent = running()
            if (!asked) since = sent
            asked = true
            wrong = false
            from = null
            seeks = 0
            next = sent + AGAIN
        }

        /** Whether what it shows can have begun with a playlist it was told to play, as that begins at the start of its song. */
        private fun fromStart(shown: Shown) = shown.position <= running() - since + NEAR

        /**
         * Whether the song plays where it should. It has to be seen to move first, which it does as soon as its session says
         * that it plays, and at a speed. Then it is sought. Begun once more, that is done anew.
         */
        private fun inPlace(shown: Shown): Boolean {
            val before = from
            from = shown.position
            if (before != null && shown.position < before) seeks = 0
            if (before == null || (seeks == 0 && shown.position <= before)) return false
            val length = shown.duration ?: song.duration
            // One which stood still goes on only from when it was sought.
            val playedOn: Long = if (!still) gone else if (seeks > 0) running() - sought else 0L
            val to = at?.let { it + playedOn }?.let { if (length != null) it.coerceAtMost(length - LEFT) else it }?.coerceAtLeast(0) ?: return true
            // A song which has only just begun may be shown where it was last, so paused music is always sought.
            if (abs(shown.position - to) <= NEAR && !(still && seeks == 0)) return true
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
            settled = true
            if (starts > 1 || twice) keepOn(shown)
        }

        private fun giveUp(problem: String) {
            end(done(id, problem))
            keepOut(quiet = true)
        }

        /** The user has paused the song, or gone on to another, which is left as it is. He may also have it go on again. */
        private fun hisOwn() {
            end(done(id, "dropped"))
            keepOut(quiet = false, skips = true)
        }

        /** Ends it with that answer. */
        fun end(with: Map<String, Any?>) {
            starting = null
            letGo()
            answer("player_done", with)
            changed()
        }

        /**
         * What the user wants now, by a [press] or, for null, by a seek [to] a place, while this one may still begin. It is
         * [fresh] if it was only just dropped for that, and [here] is whether it is done to Symfonium.
         */
        fun heed(press: Press?, to: Long?, fresh: Boolean, here: Boolean) {
            val skips = here && (press == Press.NEXT || press == Press.PREVIOUS)
            when {
                !settled || press == Press.PAUSE -> keepOut(quiet = press == Press.PAUSE, fresh, skips, to.takeIf { here && press == null })
                // Begun once more it would be at the first song again, and nothing would tell where he had got to.
                skips -> letBe()
                press == null && to != null && here -> {
                    place = to
                    placeAt = running()
                }
            }
        }

        /** Looks at Symfonium as [look] does, until that says that it is over or the time comes. */
        private fun lookOn(until: Long, look: (Shown?) -> Boolean) {
            val wait = Any()
            late = wait
            after = this
            fun again() {
                if (late !== wait) return
                if (running() < until && look(shown())) later(LOOK) { again() } else letBe()
            }
            again()
        }

        /**
         * Keeps the playlist from beginning. If the user wants it [quiet] the player is paused, and for a while so is the song,
         * and any other which begins by itself. Otherwise what he has it do goes on, and only what comes of the playlist is
         * paused, also if that was playing already as this was [fresh]. As he [skips] any song but its first may be the one he
         * skipped to, and he may have sought the one which is there [to] another place.
         */
        fun keepOut(quiet: Boolean, fresh: Boolean = false, skips: Boolean = false, to: Long? = null) {
            val shown = shown()
            // What was paused for being the wrong one may come again just so.
            val was = shown?.takeUnless { quiet && wrong }?.let { if (to != null) it.copy(position = minOf(it.position, to)) else it }
            if (quiet) {
                settled = false
                // It is no longer only Nova who has it wait.
                if (hushed == SYMFONIUM) hushed = null
                players.press(SYMFONIUM, Press.PAUSE)
            } else if (fresh && asked && shown != null && shown.state != State.PAUSED) {
                players.press(SYMFONIUM, Press.PAUSE)
            }
            if (starts == 0) return letBe()
            val lands = sent + LANDS
            lookOn(if (quiet) maxOf(lands, running() + LATE) else lands) { now ->
                if (now?.state == State.PLAYING) {
                    val right = isSong(now, song)
                    val goesOn = was != null && now.copy(position = was.position, state = was.state, paused = was.paused) == was && now.position >= was.position
                    val brought = running() < lands && !goesOn && fromStart(now) && (right || !skips)
                    if (brought || (quiet && right)) players.press(SYMFONIUM, Press.PAUSE)
                }
                true
            }
        }

        /** Has the song go on where it was if it begins once more, as it was told to more than once. */
        private fun keepOn(shown: Shown) {
            place = shown.position
            placeAt = running()
            var back = 0L
            lookOn(sent + LANDS) { now ->
                when {
                    now == null -> true
                    // He has gone on to another.
                    !isSong(now, song) -> false
                    now.position < place - SOUGHT && now.position <= running() - sent + NEAR -> {
                        if (now.state == State.PLAYING && running() - back >= SEEKING) {
                            back = running()
                            val to = place + running() - placeAt
                            players.seek(SYMFONIUM, (now.duration ?: song.duration)?.let { to.coerceAtMost(it - LEFT) } ?: to)
                        }
                        true
                    }
                    else -> {
                        place = now.position
                        placeAt = running()
                        true
                    }
                }
            }
        }
    }
}
