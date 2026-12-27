package nova.phone.link

import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.Timeout
import java.io.FilterOutputStream
import java.io.IOException
import java.io.OutputStream
import java.net.ConnectException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.Callable
import java.util.concurrent.CountDownLatch
import java.util.concurrent.FutureTask
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Duration.Companion.seconds
import kotlin.time.TimeSource
import kotlin.time.measureTime
import kotlin.time.measureTimedValue

private const val PASSWORD = "a password for the tests"
private const val NONCE = "0123456789abcdef0123456789abcdef"

/** How long to wait for what should happen: far longer than it takes, as GitHub's machines are slow and shared. */
private val LIMIT = 15.seconds

/**
 * Each test plays the brain itself, a step at a time, on a real socket. The Link's times are short
 * where a test waits for them, and longer than any test lasts where it shouldn't meet them.
 */
class LinkTest {
    // A Link which hangs, as a stop which never returns, fails its test and not the whole build.
    @get:Rule val longest: Timeout = Timeout.seconds(60)

    private val server = ServerSocket(0, 50, InetAddress.getLoopbackAddress())

    // Every state and the type of every message, in the order they were called back with.
    private val said = LinkedBlockingQueue<String>()

    // What a test does from inside a callback, given what it was called with.
    @Volatile private var inside: Link.(String) -> Unit = {}
    private var made: Link? = null
    private val phones = mutableListOf<Phone>()

    @After fun tidy() {
        // First, as a write stuck on one of them would hold up the stop of a Link which is broken.
        for (phone in phones) phone.hangUp()
        made?.stop()
        server.close()
    }

    private fun make(
        connect: () -> Socket = { dial() },
        unclean: Boolean = false,
        drive: String? = null,
        answerWithin: Duration = 5.minutes,
        pingEvery: Duration = 5.minutes,
        silentFor: Duration = 5.minutes,
        firstWait: Duration = 20.milliseconds,
        longestWait: Duration = 50.milliseconds,
    ): Link {
        val link = Link(connect, Hello("phone", "tablet", app = 1, unclean = unclean, drive = drive), PASSWORD,
            onMessage = { called(it.type) }, onState = { called(it.name) }, answerWithin = answerWithin,
            pingEvery = pingEvery, silentFor = silentFor, firstWait = firstWait, longestWait = longestWait)
        made = link
        return link
    }

    private fun called(what: String) {
        said.add(what)
        made!!.inside(what)
    }

    private fun dial() = Socket(server.inetAddress, server.localPort)

    /** A connection which holds little on its way, so that a long message can't be written until the brain reads it. */
    private fun narrow(): Socket {
        val socket = Socket()
        socket.sendBufferSize = 8192
        socket.connect(InetSocketAddress(server.inetAddress, server.localPort))
        return socket
    }

    private fun accept(within: Duration = LIMIT): Phone {
        server.soTimeout = within.inWholeMilliseconds.toInt()
        val phone = Phone(server.accept())
        phones.add(phone)
        return phone
    }

    private fun letIn(): Phone {
        val phone = accept()
        phone.letIn()
        return phone
    }

    /** Waits for the Link to say each of these, in this order and with nothing between them. */
    private fun expect(vararg all: String) {
        for (one in all) assertEquals(one, said.poll(LIMIT.inWholeSeconds, TimeUnit.SECONDS))
    }

    /** Checks that the phone neither tries again nor says anything, for far longer than its waits here. */
    private fun quiet() {
        assertThrows(SocketTimeoutException::class.java) { accept(within = 500.milliseconds) }
        assertNull(said.poll())
    }

    private fun CountDownLatch.come() = assertTrue(await(LIMIT.inWholeSeconds, TimeUnit.SECONDS))

    /** The brain's end of one connection. */
    private class Phone(private val socket: Socket) {
        private val input = socket.getInputStream().buffered()

        init {
            socket.soTimeout = LIMIT.inWholeMilliseconds.toInt()
        }

        fun read() = Protocol.read(input)

        fun readByte() = input.read()

        fun say(type: String, fields: Map<String, Any?> = emptyMap()) = Protocol.write(socket.getOutputStream(), type, fields)

        fun sayPart(text: String) = socket.getOutputStream().write(text.toByteArray())

        /** The first half of the handshake. Gives the phone's hello. */
        fun challenge(): Message {
            val hello = read()
            assertEquals("hello", hello.type)
            val proof = Protocol.proof(PASSWORD, "brain", hello.fields.getString("nonce"), NONCE)
            say("challenge", mapOf("nonce" to NONCE, "proof" to proof))
            return hello
        }

        /** The other half, for the phone which said this hello. */
        fun admit(hello: Message) {
            val proof = Protocol.proof(PASSWORD, "satellite", NONCE, hello.fields.getString("nonce"))
            assertEquals(proof, read().fields.getString("proof"))
            say("ready")
        }

        fun letIn(): Message {
            val hello = challenge()
            admit(hello)
            return hello
        }

        fun hangUp() = socket.close()

        /** Waits for the phone to end the connection. Gives how much it sent before that, in bytes. */
        fun readToEnd(): Int {
            var count = 0
            try {
                while (input.read() >= 0) count++
            } catch (e: SocketTimeoutException) {
                throw AssertionError("The phone still has the connection open", e)
            } catch (e: IOException) {
                // A connection ended before all it carried was read is reset, which is an end as well.
            }
            return count
        }
    }

    /** Writes a long message in pieces, as Android may, where the Java these tests run on has a lock of its own. */
    private class InPieces(address: InetAddress, port: Int) : Socket(address, port) {
        override fun getOutputStream(): OutputStream {
            val whole = super.getOutputStream()
            return object : FilterOutputStream(whole) {
                override fun write(b: ByteArray, off: Int, len: Int) {
                    for (at in off until off + len step 1000) {
                        whole.write(b, at, minOf(1000, off + len - at))
                        Thread.`yield`()
                    }
                }
            }
        }
    }

    @Test fun `it connects, proves the password and says so`() {
        // As the app will say what rang while it was away, which the brain hangs up without.
        inside = { if (it == "CONNECTED") send("away") }
        val link = make()
        link.start()
        val phone = letIn()
        phone.say("phrase")
        assertEquals("away", phone.read().type)
        expect("CONNECTING", "CONNECTED", "phrase")
        assertEquals(LinkState.CONNECTED, link.state)

        assertTrue(link.send("wake", mapOf("recording" to "wake-1"), byteArrayOf(1, 2)))
        val wake = phone.read()
        assertEquals("wake", wake.type)
        assertEquals("wake-1", wake.fields.getString("recording"))
        assertArrayEquals(byteArrayOf(1, 2), wake.payload)
    }

    @Test fun `it pings when quiet, and gives up on a brain silent for the limit`() {
        val limit = 2.seconds
        make(pingEvery = 150.milliseconds, silentFor = limit).start()
        val phone = letIn()
        phone.say("ping")
        // For longer than the limit, so it is the answers which keep the connection up.
        var heard = TimeSource.Monotonic.markNow()
        repeat(20) {
            assertEquals("ping", phone.read().type)
            heard = TimeSource.Monotonic.markNow()
            phone.say("pong")
        }
        phone.readToEnd()
        val silence = heard.elapsedNow()
        assertTrue("$silence", silence >= limit && silence < 10.seconds)
        // And neither side's pings are anyone else's business.
        expect("CONNECTING", "CONNECTED", "NO_ANSWER")
    }

    @Test fun `a ping which falls due half way through a message leaves it whole`() {
        make(pingEvery = 100.milliseconds).start()
        val phone = letIn()
        phone.sayPart("{\"type\": \"phr")
        repeat(2) { assertEquals("ping", phone.read().type) }
        phone.sayPart("ase\"}\n")
        expect("CONNECTING", "CONNECTED", "phrase")
    }

    @Test fun `no network is no answer, and so is a brain which takes the connection and says nothing`() {
        var tries = 0
        val connect = { if (tries++ == 0) throw ConnectException("No network") else dial() }
        make(connect, answerWithin = 200.milliseconds).start()
        val phone = accept()
        assertEquals("hello", phone.read().type)
        phone.readToEnd()
        expect("CONNECTING", "NO_ANSWER")
    }

    @Test fun `it tries again after a lost connection, waiting longer each time up to five seconds`() {
        make(unclean = true, firstWait = 300.milliseconds, longestWait = 3.seconds).start()
        var phone = accept()
        assertEquals(true, phone.letIn().fields.get("unclean"))
        val waits = List(6) {
            val (next, wait) = measureTimedValue {
                phone.hangUp()
                accept()
            }
            phone = next
            wait
        }
        // The last two would be 4800 and 9600 if they went on doubling.
        val least = listOf(300, 600, 1200, 2400, 3000, 3000)
        for ((wait, shortest) in waits.zip(least)) assertTrue("$waits", wait >= shortest.milliseconds)
        assertTrue("$waits", waits.last() < 9.seconds)

        // One which was up starts them again from the first. It says no second time that the app was cut off.
        assertEquals(false, phone.letIn().fields.get("unclean"))
        val again = measureTime {
            phone.hangUp()
            accept()
        }
        assertTrue("$again", again >= 300.milliseconds && again < 2900.milliseconds)
        // The screen is told once that there's no answer, however many tries fail.
        expect("CONNECTING", "CONNECTED", "NO_ANSWER", "CONNECTED", "NO_ANSWER")
    }

    @Test fun `hurry tries at once`() {
        val link = make(firstWait = 5.minutes, longestWait = 5.minutes)
        link.start()
        accept().hangUp()
        expect("CONNECTING", "NO_ANSWER")
        link.hurry()
        letIn()
        expect("CONNECTED")
    }

    @Test fun `the waits start again from the first after a hurry`() {
        val link = make(firstWait = 400.milliseconds, longestWait = 5.minutes)
        link.start()
        var phone = accept()
        repeat(3) {
            phone.hangUp()
            phone = accept()
        }
        // It has waited 400, 800 and 1600, so 3200 comes next. The hurry may come as this try is still failing.
        phone.hangUp()
        val hurried = measureTime {
            link.hurry()
            phone = accept()
        }
        assertTrue("$hurried", hurried < 2500.milliseconds)
        val wait = measureTime {
            phone.hangUp()
            accept()
        }
        assertTrue("$wait", wait >= 400.milliseconds && wait < 2500.milliseconds)
    }

    @Test fun `hurry from inside being told there is no answer tries at once too`() {
        inside = { if (it == "NO_ANSWER") hurry() }
        make(firstWait = 5.minutes, longestWait = 5.minutes).start()
        accept().hangUp()
        letIn()
        expect("CONNECTING", "NO_ANSWER", "CONNECTED")
    }

    @Test fun `a wrong password and an unknown name are each said, and tried again only on hurry`() {
        val link = make()
        link.start()
        var phone = accept()
        phone.read()
        phone.say("refused")
        expect("CONNECTING", "UNKNOWN_NAME")
        quiet()

        link.hurry()
        phone = accept()
        phone.challenge()
        phone.read()
        phone.say("refused")
        expect("CONNECTING", "WRONG_PASSWORD")
        quiet()
        assertEquals(LinkState.WRONG_PASSWORD, link.state)

        link.hurry()
        letIn()
        expect("CONNECTING", "CONNECTED")
    }

    @Test fun `send from two threads never mixes two messages`() {
        val link = make(connect = { InPieces(server.inetAddress, server.localPort) })
        link.start()
        val phone = letIn()
        expect("CONNECTING", "CONNECTED")
        fun audio(who: Int) = ByteArray(3000) { who.toByte() }
        for (who in 0..1) thread(isDaemon = true) {
            for (number in 0 until 100) link.send("audio", mapOf("who" to who, "number" to number), audio(who))
        }
        val next = intArrayOf(0, 0)
        repeat(200) {
            val message = phone.read()
            val who = message.fields.getInt("who")
            assertArrayEquals(audio(who), message.payload)
            assertEquals(next[who]++, message.fields.getInt("number"))
        }
    }

    @Test fun `send with no connection is false and sends nothing later`() {
        val link = make()
        assertFalse(link.send("early"))
        link.start()
        var phone = accept()
        val hello = phone.challenge()
        assertFalse(link.send("early"))
        // Which reads the proof as the very next message.
        phone.admit(hello)
        expect("CONNECTING", "CONNECTED")
        assertTrue(link.send("wake"))
        assertEquals("wake", phone.read().type)

        phone.hangUp()
        expect("NO_ANSWER")
        assertFalse(link.send("late"))
        phone = letIn()
        expect("CONNECTED")
        assertTrue(link.send("wake"))
        assertEquals("wake", phone.read().type)
    }

    @Test fun `send in an interrupted thread is false, and the connection stays up`() {
        val link = make()
        link.start()
        val phone = letIn()
        expect("CONNECTING", "CONNECTED")
        Thread.currentThread().interrupt()
        assertFalse(link.send("early"))
        // Which also takes the interrupt away again, so the rest of the test is as any other.
        assertTrue(Thread.interrupted())
        assertTrue(link.send("wake"))
        assertEquals("wake", phone.read().type)
    }

    @Test fun `stop closes the socket and nothing is called after it`() {
        // The first message is held until the stop has come, with the rest behind it ready to be read.
        val first = CountDownLatch(1)
        inside = {
            if (it == "phrase") {
                first.countDown()
                while (state != LinkState.STOPPED) Thread.sleep(1)
            }
        }
        val link = make()
        link.start()
        val phone = letIn()
        repeat(100) { phone.say("phrase") }
        first.come()
        link.stop()
        expect("CONNECTING", "CONNECTED", "phrase")
        phone.readToEnd()
        quiet()
        assertEquals(LinkState.STOPPED, link.state)
        assertFalse(link.send("wake"))
    }

    // Limited on its own, as a stop which waits before it closes the socket never returns here.
    @Test(timeout = 20_000) fun `stop frees a callback stuck in a send, and waits for it to end`() {
        server.receiveBufferSize = 8192
        val ended = AtomicBoolean()
        inside = {
            if (it == "CONNECTED") {
                send("audio", payload = ByteArray(Protocol.MAX_AUDIO))
                // Time for a stop which doesn't wait to have returned.
                Thread.sleep(200)
                ended.set(true)
            }
        }
        val link = make(connect = { narrow() })
        link.start()
        assertEquals('{'.code, letIn().readByte())
        link.stop()
        assertTrue(ended.get())
    }

    @Test fun `stop from inside a callback is the last of it`() {
        inside = { if (it == "CONNECTED") stop() }
        val link = make()
        link.start()
        letIn().readToEnd()
        expect("CONNECTING", "CONNECTED")
        quiet()
        assertEquals(LinkState.STOPPED, link.state)
    }

    @Test fun `stop waits for neither a connect nor a handshake`() {
        val connecting = CountDownLatch(1)
        val stopped = CountDownLatch(1)
        var link = make(connect = {
            connecting.countDown()
            stopped.await()
            dial()
        })
        link.start()
        connecting.come()
        link.stop()
        stopped.countDown()
        // The connection which came of it all the same is closed with nothing said.
        assertEquals(0, accept().readToEnd())
        expect("CONNECTING")
        quiet()

        link = make()
        link.start()
        val phone = accept()
        phone.read()
        link.stop()
        phone.readToEnd()
        expect("CONNECTING")
        quiet()
    }

    @Test fun `stop is not held up by a write which is stuck`() {
        server.receiveBufferSize = 8192
        val link = make(connect = { narrow() })
        link.start()
        val phone = letIn()
        val sent = FutureTask(Callable { link.send("audio", payload = ByteArray(Protocol.MAX_AUDIO)) })
        expect("CONNECTING", "CONNECTED")
        thread(isDaemon = true) { sent.run() }
        // It has begun, and as little more than this is read it can't end.
        assertEquals('{'.code, phone.readByte())
        link.stop()
        assertEquals(false, sent.get(LIMIT.inWholeSeconds, TimeUnit.SECONDS))
    }

    @Test fun `a stuck write comes free at the silence limit, even on the thread which listens for it`() {
        server.receiveBufferSize = 8192
        val long = ByteArray(Protocol.MAX_AUDIO)
        val sent = LinkedBlockingQueue<Boolean>()
        inside = { if (it == "CONNECTED") sent.add(send("audio", payload = long)) }
        val link = make(connect = { narrow() }, pingEvery = 100.milliseconds, silentFor = 500.milliseconds)
        link.start()
        assertEquals('{'.code, letIn().readByte())
        assertEquals(false, sent.poll(LIMIT.inWholeSeconds, TimeUnit.SECONDS))
        expect("CONNECTING", "CONNECTED", "NO_ANSWER")

        // And on a thread of the app's, where the link's own is there to notice.
        inside = {}
        letIn()
        expect("CONNECTED")
        assertFalse(link.send("audio", payload = long))
        expect("NO_ANSWER")
    }

    @Test fun `a callback which throws is seen, and ends the link`() {
        val seen = LinkedBlockingQueue<Throwable>()
        val before = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { _, e -> seen.add(e) }
        try {
            // The kind a lost connection throws, which it mustn't be taken for.
            inside = { if (it == "phrase") throw IOException("A bug") }
            val link = make()
            link.start()
            val phone = letIn()
            phone.say("phrase")
            assertEquals("A bug", seen.poll(LIMIT.inWholeSeconds, TimeUnit.SECONDS)?.cause?.message)
            assertEquals(LinkState.STOPPED, link.state)
            phone.readToEnd()
            expect("CONNECTING", "CONNECTED", "phrase")
            quiet()
        } finally {
            Thread.setDefaultUncaughtExceptionHandler(before)
        }
    }

    @Test fun `on a drive a brain which refuses the phone is tried again, and said to once`() {
        make(drive = "car").start()
        repeat(2) {
            val phone = accept()
            phone.read()
            phone.say("refused")
        }
        val phone = accept()
        phone.challenge()
        phone.say("refused")
        letIn()
        expect("CONNECTING", "UNKNOWN_NAME", "WRONG_PASSWORD", "CONNECTED")
    }
}
