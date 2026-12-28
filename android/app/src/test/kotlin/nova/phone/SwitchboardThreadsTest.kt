package nova.phone

import nova.phone.alarms.AlarmCopy
import nova.phone.alarms.RingState
import nova.phone.link.Hello
import nova.phone.link.Link
import nova.phone.link.LinkState
import nova.phone.link.Message
import nova.phone.link.Protocol
import nova.phone.talk.Ear
import nova.phone.wake.Listener
import nova.phone.wake.Woken
import nova.phone.walk.Headset
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.rules.Timeout
import java.io.File
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import kotlin.random.Random
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.minutes

private const val PASSWORD = "a password for the tests"
private const val NONCE = "0123456789abcdef0123456789abcdef"

/** How long to wait for what should happen, in seconds: far longer than it takes, as GitHub's machines are slow and shared. */
private const val LIMIT = 15

/**
 * What [SwitchboardTest] can't show: that none of the app's threads ever waits for another which waits
 * for it. Here all of them are real, and so are the [Link] and its connection. The test plays the brain.
 */
class SwitchboardThreadsTest {
    @get:Rule val folder = TemporaryFolder()

    // One which hangs fails its test and not the whole build.
    @get:Rule val longest: Timeout = Timeout.seconds(120)

    private val server = ServerSocket(0, 50, InetAddress.getLoopbackAddress())
    private val threads = mutableListOf<ScheduledExecutorService>()

    // Whatever was thrown on any of them, which would end the app.
    private val thrown = ConcurrentLinkedQueue<Throwable>()
    private val links = ConcurrentLinkedQueue<Link>()

    private class PretendEar : Ear {
        @Volatile var open: ((ByteArray) -> Unit)? = null

        override fun open(onPiece: (ByteArray) -> Unit): Boolean {
            open = onPiece
            return true
        }

        override fun close() {
            open = null
        }
    }

    /** Hears the wake word all the while, on a thread of its own which stop waits for, as Listening's do. */
    private inner class PretendListener : Listener {
        @Volatile var running = false
        @Volatile private var open: ((ByteArray) -> Unit)? = null
        private var listening: Thread? = null

        override fun start() {
            if (ear.open != null || headsetsEar.open != null) thrown.add(AssertionError("Two microphones at once"))
            if (headset.taken) thrown.add(AssertionError("The headphones are still taken"))
            running = true
            listening = thread(isDaemon = true) {
                while (running) {
                    Thread.sleep(2)
                    watched {
                        switchboard.hears(true)
                        switchboard.woken(Woken(1f, ByteArray(9600)))
                        open?.invoke(ByteArray(3200))
                    }
                }
            }
        }

        override fun stop() {
            running = false
            listening?.join()
            open = null
        }

        override fun open(onPiece: (ByteArray) -> Unit): Boolean {
            open = onPiece
            return running
        }

        override fun openNow(onPiece: (ByteArray) -> Unit) = open(onPiece)

        override fun close() {
            open = null
        }
    }

    /** Headphones which come and go at any moment, as [driveAnywhere] has it. */
    private inner class PretendHeadset : Headset {
        @Volatile override var there = false
        @Volatile override var here = false
        @Volatile override var back = true
        @Volatile override var onChanged: () -> Unit = {}
        @Volatile var taken = false

        override fun take(): Boolean {
            if (taken) thrown.add(AssertionError("Taken twice"))
            if (ear.open != null || headsetsEar.open != null || listener.running) thrown.add(AssertionError("Another microphone is open"))
            taken = true
            here = false
            return true
        }

        override fun letGo() {
            taken = false
            here = false
        }

        /** Android says so on a thread of its own, however late. */
        fun comes(yes: Boolean) {
            here = yes && taken
            onChanged()
        }
    }

    private val ear = PretendEar()
    private val headset = PretendHeadset()
    private val headsetsEar = PretendEar()
    private val listener = PretendListener()
    private val voice = PretendMouth()
    private val room = PretendRoom()
    @Volatile private var service = false

    private val sender = worker("sender")
    private lateinit var switchboard: Switchboard
    private val ringer get() = switchboard.ringer

    private fun watched(what: () -> Unit) {
        try {
            what()
        } catch (e: Throwable) {
            thrown.add(e)
        }
    }

    private fun worker(name: String): (Long, () -> Unit) -> Unit {
        val worker = Executors.newSingleThreadScheduledExecutor { what -> Thread(what, name).apply { isDaemon = true } }
        threads.add(worker)
        return { wait, what -> worker.schedule(Runnable { watched(what) }, wait, TimeUnit.MILLISECONDS) }
    }

    /** What NovaApp does as the app starts. */
    @Before fun make() {
        // So that a long message can't be written until the brain reads it.
        server.receiveBufferSize = 8192
        val running = { System.nanoTime() / 1_000_000 }
        switchboard = Switchboard(
            makeLine = { account, onMessage, onState ->
                // Only a stop ends a write which is stuck: the silence of the brain would take five minutes.
                Link(::dial, Hello("phone", "tablet", app = 1), account.password, { watched { onMessage(it) } },
                    { watched { onState(it) } }, silentFor = 5.minutes, firstWait = 20.milliseconds,
                    longestWait = 50.milliseconds)
                    .also { links.add(it) }
            },
            app = 1, load = { Account("brain.example", "phone", PASSWORD) },
            running = running, later = worker("switchboard"), talkLater = worker("talk"), sender = { sender(0, it) },
            mayListen = { true },
            startService = {
                service = true
                true
            },
            stopService = { service = false },
        )
        switchboard.join(ear, voice, room, AlarmCopy(File(folder.root, "alarms.json"), System::currentTimeMillis),
            PretendMouth(), PretendRoom(), System::currentTimeMillis, ringerLater = worker("ringer"), wakeAt = {},
            onMissed = {}, onRing = {}, listener = listener, files = folder.root, headset = headset, headsetsEar = headsetsEar)
    }

    @After fun tidy() {
        // Before the threads are gone, which is an error to whatever still hands something to one.
        val first = thrown.peek()
        for (each in threads) each.shutdownNow()
        for (link in links) link.stop()
        server.close()
        // Where it was thrown is said first, as GitHub shows only the first few lines.
        if (first != null) throw AssertionError("With the seed $seed: ${first.stackTraceToString()}")
    }

    private fun dial(): Socket {
        val socket = Socket()
        socket.sendBufferSize = 8192
        socket.connect(InetSocketAddress(server.inetAddress, server.localPort))
        return socket
    }

    /** The brain's end of a connection, which has let the phone in. */
    private class Phone(private val socket: Socket) {
        private val input = socket.getInputStream().buffered()

        init {
            val hello = read()
            val proof = Protocol.proof(PASSWORD, "brain", hello.fields.getString("nonce"), NONCE)
            say("challenge", "nonce" to NONCE, "proof" to proof)
            read()
            say("ready")
        }

        fun read(): Message = Protocol.read(input)

        @Synchronized fun say(type: String, vararg fields: Pair<String, Any?>) =
            Protocol.write(socket.getOutputStream(), type, mapOf(*fields))

        fun sayCopy(vararg ids: String) = say("alarms", "entries" to ids.map {
            mapOf("id" to it, "due" to System.currentTimeMillis() / 1000.0, "kind" to "alarm", "sound" to "alarm_sound.wav")
        })

        fun ring() = say("play_sound", "id" to "71", "name" to "alarm_sound.wav", "volume" to 1.0, "kind" to "announcement")
    }

    private fun letIn(): Phone {
        server.soTimeout = LIMIT * 1000
        return Phone(server.accept())
    }

    private fun waitFor(what: String, seconds: Int = LIMIT, isSo: () -> Boolean) {
        val end = System.nanoTime() + seconds * 1_000_000_000L
        while (!isSo()) {
            if (System.nanoTime() > end) fail("Still waiting: $what")
            Thread.sleep(5)
        }
    }

    /** Has the sender in the middle of a write, as on a signal which has died. */
    private fun stick() {
        val long = ByteArray(Protocol.MAX_AUDIO)
        val handed = CountDownLatch(1)
        switchboard.onTalk {
            repeat(10) { switchboard.send("audio", emptyMap(), long) }
            handed.countDown()
        }
        handed.await()
        val free = CountDownLatch(1)
        sender(0) { free.countDown() }
        assertFalse(free.await(500, TimeUnit.MILLISECONDS))
    }

    @Test fun `Stop closes the microphone and has another link made while a write is stuck`() {
        switchboard.front(true)
        letIn()
        waitFor("the link") { switchboard.linked }
        switchboard.tap {}
        waitFor("the microphone to open") { ear.open != null }
        stick()
        switchboard.quit()
        waitFor("the microphone to close") { ear.open == null }
        assertEquals("away", letIn().read().type)
        waitFor("the next link") { switchboard.linked }
        assertFalse(service)
    }

    @Test fun `a ring is silenced while a write is stuck, and the brain hears of it on another link`() {
        switchboard.front(true)
        val phone = letIn()
        phone.sayCopy("alarm-1@1")
        phone.say("away_settled")
        phone.ring()
        waitFor("the ring") { ringer.state == RingState.BRAINS_ALARM && voice.heard.isNotEmpty() }
        stick()
        ringer.dismiss()
        waitFor("silence") { voice.heard.isEmpty() }
        // Which the Ringer asks for once it hasn't been answered for eight seconds.
        val away = letIn().read()
        assertEquals("away", away.type)
        assertEquals("""["alarm-1@1"]""", away.fields.getJSONArray("dismissed").toString())
    }

    // What everything at once is chosen by: put the number a failure gives here, and the same is chosen again.
    private val seed = Random.nextLong()
    private val choosers = AtomicInteger()

    /** Chooses for one thread, as what several take from the same one depends on which comes first. */
    private fun chooser() = Random(seed + choosers.incrementAndGet())

    // Whether the brain has stopped saying things by itself.
    @Volatile private var calm = false

    /** A brain which says anything at any time, and answers what has to be answered. */
    private fun sayAnything(phone: Phone) {
        val chance = chooser()
        val answers = chooser()
        thread(isDaemon = true) {
            try {
                while (!calm) {
                    Thread.sleep(1)
                    when (chance.nextInt(8)) {
                        0 -> phone.say("listen", "recording" to "listen-1", "open" to chance.nextBoolean())
                        1 -> phone.say("stop_listening")
                        2 -> phone.say("conversation", "on" to chance.nextBoolean())
                        3 -> phone.say("allow", "kind" to "announcement")
                        4 -> phone.ring()
                        5 -> phone.say("play_stream", "id" to "72", "rate" to 22050, "kind" to "reply")
                        6 -> phone.say("state", "app" to mapOf("home_network" to "192.168.1.0/24"))
                        7 -> phone.sayCopy("alarm-${chance.nextInt(3)}@1")
                    }
                }
            } catch (e: IOException) {
                // The phone hung up, which it does all the time here.
            }
        }
        thread(isDaemon = true) {
            try {
                while (true) {
                    if (phone.read().type != "away") continue
                    if (calm) phone.sayCopy() else phone.sayCopy("alarm-${answers.nextInt(3)}@1")
                    phone.say("away_settled")
                }
            } catch (e: IOException) {
                // As above.
            }
        }
    }

    /** What the user, the phone and Android may do at any moment, on whichever thread. */
    private fun doAnything(chance: Random) {
        when (chance.nextInt(11)) {
            0 -> switchboard.front(chance.nextBoolean())
            1 -> switchboard.network("network ${chance.nextInt(2)}", setOf(chance.nextInt(2)))
            2 -> switchboard.tap {}
            3 -> switchboard.quit()
            4 -> ringer.goneOff()
            5 -> ringer.dismiss()
            6 -> ringer.set()
            7 -> switchboard.whereabouts.moved(listOf(InetAddress.getByName("192.168.${chance.nextInt(1, 3)}.5")))
            8 -> for (each in listOf(ear, headsetsEar)) each.open?.invoke(ByteArray(3200))
            9 -> voice.finish()
            10 -> {
                room.inCall = chance.nextInt(4) == 0
                room.onChanged()
            }
        }
    }

    @Test fun `with everything happening at once nothing waits for ever, and nothing is left running`() {
        println("With the seed $seed")
        // Before the brain has any, so that these have the same ones each time.
        val chances = List(3) { chooser() }
        thread(isDaemon = true) {
            while (!server.isClosed) {
                try {
                    sayAnything(letIn())
                } catch (e: IOException) {
                    // It hung up before it was let in.
                }
            }
        }
        val end = System.nanoTime() + 5_000_000_000L
        val all = chances.map { chance ->
            thread(isDaemon = true) {
                while (System.nanoTime() < end) {
                    Thread.sleep(1)
                    watched { doAnything(chance) }
                }
            }
        }
        for (one in all) one.join()
        assertTrue("With the seed $seed only ${links.size} links were made", links.size > 10)
        calm = true
        room.inCall = false
        // The user goes, with all of it stopped.
        switchboard.front(false)
        ringer.dismiss()
        switchboard.quit()
        waitFor("with the seed $seed, for the microphone, the ring, the service and the link to be gone", seconds = 45) {
            ear.open == null && ringer.state == RingState.NOTHING && !service && !switchboard.linked &&
                links.all { it.state == LinkState.STOPPED }
        }
    }

    /** What a drive may do at any moment, on whichever thread. */
    private fun driveAnywhere(chance: Random) {
        val drive = switchboard.drive
        when (chance.nextInt(13)) {
            0 -> drive.start(chance.nextBoolean())
            1, 2 -> drive.car(chance.nextBoolean())
            3 -> drive.headset(chance.nextBoolean())
            4 -> drive.unlock()
            5 -> drive.end()
            6 -> {
                room.mapSpeaking = chance.nextBoolean()
                room.onChanged()
            }
            7 -> drive.key(ByteArray(91))
            8 -> drive.relock()
            9 -> switchboard.pressed()
            10 -> headset.there = chance.nextInt(4) > 0
            11, 12 -> headset.comes(chance.nextInt(4) > 0)
        }
    }

    @Test fun `with drives coming and going as well nothing waits for ever, and nothing is left running`() {
        println("With the seed $seed")
        val chances = List(3) { chooser() }
        thread(isDaemon = true) {
            while (!server.isClosed) {
                try {
                    sayAnything(letIn())
                } catch (e: IOException) {
                    // It hung up before it was let in.
                }
            }
        }
        val end = System.nanoTime() + 5_000_000_000L
        val all = chances.map { chance ->
            thread(isDaemon = true) {
                while (System.nanoTime() < end) {
                    Thread.sleep(1)
                    // Mostly long enough apart for a link to be made.
                    watched { if (chance.nextInt(20) == 0) driveAnywhere(chance) else if (chance.nextInt(5) == 0) doAnything(chance) }
                }
            }
        }
        for (one in all) one.join()
        assertTrue("With the seed $seed only ${links.size} links were made", links.size > 10)
        calm = true
        room.inCall = false
        switchboard.front(false)
        ringer.dismiss()
        // All of it is over once he has ended the drive, though the brain says nothing of that.
        switchboard.quit()
        switchboard.drive.end()
        waitFor("with the seed $seed, for the microphone, the ring, the service, the drive and the link to be gone", seconds = 45) {
            ear.open == null && headsetsEar.open == null && !headset.taken && !switchboard.headsetHeld &&
                !listener.running && ringer.state == RingState.NOTHING && !service && !switchboard.holding &&
                !switchboard.linked && links.all { it.state == LinkState.STOPPED }
        }
    }
}
