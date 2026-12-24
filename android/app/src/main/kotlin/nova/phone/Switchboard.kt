package nova.phone

import nova.phone.alarms.Ringer
import nova.phone.link.Line
import nova.phone.link.LinkState
import nova.phone.link.Message
import nova.phone.talk.Face
import nova.phone.talk.Talk
import java.util.concurrent.locks.ReentrantLock

/** What the screen shows: Nova's [face], and the [words] under it, which may be none. */
data class Look(val face: Face, val words: String)

/**
 * Joins the link with the brain to [Talk], the [Ringer] and [Whereabouts], which know nothing of each
 * other. It decides when there is a link, passes what that says to them and what they send to it, in
 * the order each of them needs, and works out what a tap does and what the screen shows.
 *
 * There is a link while any of the app is in front and for 30 seconds after, while Talk is busy and for
 * 30 seconds after, and while the Ringer is. With the app closed and none of that, nothing runs.
 *
 * **Which thread runs what**
 * - *The switchboard's own*, by [later]: all which decides whether there is a link. It alone makes,
 *   hurries and stops one.
 * - *The link's*, another for each: [stateIs] and [heard], in the order the brain said things.
 * - *Talk's*, by [talkLater]: everything of Talk's, taps, the service's start and end, and the look.
 * - *The sender's*, by [sender]: writes to the link and does nothing else, as a write can be stuck for
 *   15 seconds on a signal which has died. The microphone closes and a ring is silenced meanwhile.
 * - *The Ringer's own, Android's main one and those of its callbacks* only hand things over here.
 *
 * **Which locks may be held when calling what**
 * Stopping a link waits for the callback it is in. That takes the Ringer's lock, then Whereabouts', and
 * [sending], one after another. So whoever stops a link holds none of the three, and whoever holds one
 * of them never waits for a link to stop, nor for a thread which may be stopping one:
 * - The Ringer and Whereabouts are locked as they call [linked], [hushBrain], [ringing], [ringChanged]
 *   and [atHome]. Those, and all else others call here, read a volatile or hand something over, and return.
 * - The sender has [sending] through a write. Whoever else takes it has first had the socket closed,
 *   which ends the write, and the sender takes no lock but the link's own.
 * - Talk has no lock. It may wait for the Ringer's, which is only ever held for as long as it takes to
 *   save a small file or start a sound.
 *
 * [makeLine] makes a link which isn't started yet, from an account and what it is to call back.
 * [running] is a clock which goes on while the phone sleeps, where [later] and [talkLater] may not.
 * [mayListen] is whether the microphone is allowed, [startService] starts what lets the app be heard
 * and hear once it is no longer in front, or says false if Android won't have it, and [stopService]
 * ends that. All three are called on Talk's thread.
 */
class Switchboard(
    private val makeLine: (Account, (Message) -> Unit, (LinkState) -> Unit) -> Line,
    private val running: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val talkLater: (Long, () -> Unit) -> Unit,
    private val sender: (() -> Unit) -> Unit,
    private val mayListen: () -> Boolean,
    private val startService: () -> Boolean,
    private val stopService: () -> Unit,
) {
    /** One connection, from CONNECTED until it is lost. A [line] makes one after another. */
    private class Connection(val line: Line)

    /** The [network] the phone uses, or null for none, and what carries it. */
    private class Way(val network: Any?, val carriers: Set<Int>)

    // Set as the app starts, before anything here is called, as each of them is made with this.
    lateinit var ringer: Ringer
    lateinit var talk: Talk
    lateinit var whereabouts: Whereabouts

    // The connection there is. Set on the link's thread, and once that link is stopped by whoever stopped it.
    @Volatile private var up: Connection? = null

    // What the link last said, or null while there is none.
    @Volatile private var state: LinkState? = null

    // Held by the sender from its look at whether the connection is still there until it has written to it.
    private val sending = ReentrantLock()

    // Whether the phone is none of Nova's satellites yet, once that is known.
    @Volatile private var unknown = false

    // From here to the next blank line, for the switchboard's own thread alone.
    private var line: Line? = null
    private var account: Account? = null
    private var way: Way? = null
    private var front = false
    private var talking = false
    private var rings = false
    private var until = 0L

    // From here on, for Talk's thread alone. The connection Talk has been told of, which is the only one
    // it can send on: what it still has to do as another comes was meant for the last.
    private var talksOn: Connection? = null

    // Whether Talk has quit and the link it had is still to be dropped, so that it hears no more of that.
    private var quitting = false
    private var busy = false
    private var ending: Any? = null
    private var face = Face.IDLE
    private var refused = false

    /** Whether the service is to run, which it looks at as it starts. Only changed on Talk's thread. */
    @Volatile var serving = false
        private set

    /** What the screen is to show, from any thread. */
    @Volatile var look = Look(Face.IDLE, "Tap to talk")
        private set

    /** Called when [look] has changed, on Talk's thread. */
    @Volatile var onLook: () -> Unit = {}

    // From the app and its screen

    /** The account to use from now on, or null if there is none. A link is made afresh with it. */
    fun use(new: Account?) = event {}

    /** Whether any of the app is in front, each time that changes. */
    fun front(yes: Boolean) = event {}

    /** Which network the phone uses, or null for none, and what carries it, such as WiFi, each time Android says. */
    fun network(now: Any?, carriers: Set<Int>) = event {}

    /**
     * The user tapped. [ask] is called on Talk's thread if the microphone isn't allowed, with whether
     * the user has said no since the app started.
     */
    fun tap(ask: (Boolean) -> Unit) = onTalk {}

    /** The user was asked for the microphone and said no. */
    fun refused() = onTalk {}

    /** The user said stop on the talk's notification: all of it ends, here and at the brain. */
    fun quit() = onTalk {}

    // What the Ringer, Whereabouts and Talk are made with

    val linked get() = up != null

    fun tell(report: Map<String, List<String>>) = false

    fun wantLink() = event {}

    fun hushBrain() = onTalk {}

    fun ringing(on: Boolean) = event {}

    fun ringChanged() = onTalk {}

    fun atHome(home: Boolean) = false

    fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean = false

    fun talking(on: Boolean) = event {}

    fun face(new: Face) {}

    fun onTalk(wait: Long = 0, what: () -> Unit) = talkLater(wait, what)

    private fun event(what: () -> Unit) = later(0, what)
}
