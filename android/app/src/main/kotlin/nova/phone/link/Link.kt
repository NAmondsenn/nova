package nova.phone.link

import java.io.IOException
import java.io.UncheckedIOException
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlin.concurrent.withLock
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds

/** How the phone stands with the brain. */
enum class LinkState {
    /** It is trying for the first time, or again after the brain refused it. */
    CONNECTING,

    CONNECTED,

    /**
     * The last try failed, or the connection was lost. It goes on trying, and this stays until the
     * brain answers, so that the screen doesn't change back and forth at each try.
     */
    NO_ANSWER,

    /** The brain has no satellite of this phone's name. It isn't tried again until [Link.hurry], but on a drive. */
    UNKNOWN_NAME,

    /** The brain has another password for this phone. It isn't tried again until [Link.hurry], but on a drive. */
    WRONG_PASSWORD,

    /** [Link.stop] was called, or a callback threw. */
    STOPPED,
}

/** What the rest of the app uses of a [Link], so that a test can stand in for the network. */
interface Line {
    fun start()
    fun stop()
    fun hurry()
    fun send(type: String, fields: Map<String, Any?> = emptyMap(), payload: ByteArray = ByteArray(0)): Boolean
}

/**
 * Keeps the phone connected to the brain from [start] to [stop], over a network which comes and
 * goes, much as voice_assistant/satellite_link.py keeps the other satellites.
 *
 * [connect] gives a connected socket or throws an IOException, and sets its own limit on how long
 * that takes. [onMessage] is given all the brain says but its answers to pings, and [onState] each
 * new state but STOPPED, which whoever called [stop] knows. CONNECTED comes before any message of
 * that connection, and what is sent from inside it goes out at once.
 *
 * Both are called on the link's own thread, one at a time, and nothing is read while they run. One
 * which throws is a bug: it stops the link and goes uncaught, which on Android ends the app.
 */
class Link(
    private val connect: () -> Socket,
    private var hello: Hello,
    private val password: String,
    private val onMessage: (Message) -> Unit,
    private val onState: (LinkState) -> Unit,
    private val answerWithin: Duration = 2.seconds,
    private val pingEvery: Duration = 5.seconds,
    private val silentFor: Duration = 15.seconds,
    private val firstWait: Duration = 2.seconds,
    // Short, as this only runs while somebody is looking at the phone or talking to it.
    private val longestWait: Duration = 5.seconds,
) : Line {
    // Guards the four below it, and is never held through anything which can take time.
    private val lock = ReentrantLock()
    private val changed = lock.newCondition()

    // The connection being made or in use, or the last one there was.
    private var socket: Socket? = null

    // Whether it is between two tries, which hurry ends.
    private var resting = false
    private var nextWait = firstWait

    /** How it stands now, from any thread. It is CONNECTING before [start] too. */
    @Volatile var state = LinkState.CONNECTING
        private set

    // Held through each write, so that two messages are never mixed.
    private val writing = ReentrantLock()

    // Held through each callback, so that stop can wait for one to be over. Never taken with lock held.
    private val calling = ReentrantLock()

    // What onState was last given. Only the link's own thread uses it, and hello.
    private var told: LinkState? = null

    private val runner = thread(start = false, isDaemon = true, name = "link") { keepConnected() }

    /** Starts connecting, and keeps at it until [stop]. Once only, as a Link which was stopped is done with. */
    override fun start() = runner.start()

    /**
     * Ends the connection and the trying, for good: nothing is called back once this has returned.
     * It never waits for the network. It does wait for a callback which is going on, unless called
     * from inside it, so a callback must never wait for the thread which calls this.
     */
    override fun stop() {
        val last = lock.withLock {
            state = LinkState.STOPPED
            changed.signalAll()
            socket
        }
        // Closed before the wait, as the callback may itself be waiting for a write only this sets free.
        if (last != null) hangUp(last)
        calling.withLock {}
    }

    /** Tries at once, unless a try is going on, and has the waits start again from the first either way. */
    override fun hurry() = lock.withLock {
        nextWait = firstWait
        resting = false
        changed.signalAll()
    }

    /**
     * Sends the brain a message, from any thread but Android's main one, which may not use the
     * network. False means it wasn't sent and won't be: there is no connection, or it failed just
     * now, or the thread was interrupted before its turn to write. Where the signal has gone it can
     * take as long as the silence limit to say so.
     */
    override fun send(type: String, fields: Map<String, Any?>, payload: ByteArray): Boolean {
        val current = lock.withLock { if (state == LinkState.CONNECTED) socket else null } ?: return false
        // A write can be stuck for ever, as Java gives it no limit. Mostly the brain's silence ends the
        // connection and so the write, but not when it is the link's own thread which is stuck, as
        // then nothing listens for that silence. The next to write, a ping if nothing else, ends it.
        val free = try {
            writing.tryLock(silentFor.inWholeMilliseconds, TimeUnit.MILLISECONDS)
        } catch (e: InterruptedException) {
            // Nothing was written, so the connection is as good as it was. The interrupt is the caller's to act on.
            Thread.currentThread().interrupt()
            return false
        }
        if (!free) {
            hangUp(current)
            return false
        }
        try {
            Protocol.write(current.getOutputStream(), type, fields, payload)
            return true
        } catch (e: IOException) {
            // Part of it may have gone, so nothing can follow it.
            hangUp(current)
            return false
        } finally {
            writing.unlock()
        }
    }

    /** What the link's own thread does, from start to stop. */
    private fun keepConnected() {
        try {
            while (state != LinkState.STOPPED) {
                // On a drive a refusal stays until there is another answer, as no answer does.
                if (state != LinkState.NO_ANSWER && !(hello.drive != null && refused(state))) become(LinkState.CONNECTING)
                rest(tryOnce())
            }
        } finally {
            // It is stopped already, unless a callback threw. Then nothing may go on as if it still ran.
            stop()
        }
    }

    /** Connects, and stays connected for as long as that lasts. Gives what became of it. */
    private fun tryOnce(): LinkState = try {
        connect().use { talk(it) }
        LinkState.NO_ANSWER
    } catch (e: UnknownSatellite) {
        LinkState.UNKNOWN_NAME
    } catch (e: WrongPassword) {
        LinkState.WRONG_PASSWORD
    } catch (e: IOException) {
        LinkState.NO_ANSWER
    }

    /** Proves the password, then reads what the brain sends until that throws, as it does once either side hangs up. */
    private fun talk(socket: Socket) {
        lock.withLock {
            // A stop which came while it was connecting had no socket to close.
            if (state == LinkState.STOPPED) return
            this.socket = socket
        }
        val input = socket.getInputStream().buffered()
        socket.soTimeout = answerWithin.inWholeMilliseconds.toInt()
        Protocol.greet(input, socket.getOutputStream(), hello, password)
        // The brain knows now that the app was cut off, and connecting again is no second time.
        hello = hello.copy(unclean = false)
        lock.withLock { nextWait = firstWait }
        // It answers every ping, so a read which waits this long means it has gone.
        socket.soTimeout = silentFor.inWholeMilliseconds.toInt()
        val over = CountDownLatch(1)
        // On a thread of its own, as a read given up to send a ping would lose the half of a message it had.
        thread(isDaemon = true, name = "link-ping") {
            while (!over.await(pingEvery.inWholeMilliseconds, TimeUnit.MILLISECONDS)) send("ping")
        }
        try {
            become(LinkState.CONNECTED)
            while (true) {
                val message = Protocol.read(input)
                if (message.type != "ping" && message.type != "pong") tell { onMessage(message) }
            }
        } finally {
            over.countDown()
        }
    }

    /** Says what became of a try, then waits until the next is due. */
    private fun rest(why: LinkState) {
        val wait = lock.withLock {
            // From before it is said, so that a hurry which comes from inside the callback counts.
            resting = true
            nextWait.also { nextWait = minOf(it * 2, longestWait) }
        }
        become(why)
        // The brain would only refuse it again, until somebody has put right what is wrong. On a drive nobody has a
        // hand free to say so here.
        val until = if (!refused(why)) wait else if (hello.drive != null) longestWait else Duration.INFINITE
        lock.withLock {
            var left = until.inWholeNanoseconds
            while (resting && state != LinkState.STOPPED && left > 0) left = changed.awaitNanos(left)
            resting = false
        }
    }

    private fun refused(state: LinkState) = state == LinkState.UNKNOWN_NAME || state == LinkState.WRONG_PASSWORD

    private fun become(now: LinkState) = tell {
        lock.withLock { if (state != LinkState.STOPPED) state = now }
        if (state == now && told != now) {
            told = now
            onState(now)
        }
    }

    /** Calls back, unless it has been stopped. */
    private fun tell(callback: () -> Unit) {
        calling.withLock {
            if (state == LinkState.STOPPED) return
            try {
                callback()
            } catch (e: IOException) {
                // As it is, this would be taken for the connection failing, and never be seen.
                throw UncheckedIOException(e)
            }
        }
    }

    private fun hangUp(socket: Socket) {
        try {
            socket.close()
        } catch (e: IOException) {
            // There is nothing more to do about a socket which won't close.
        }
    }
}
