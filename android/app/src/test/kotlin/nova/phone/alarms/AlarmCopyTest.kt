package nova.phone.alarms

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files
import java.nio.file.Path

/** When these tests begin, in milliseconds. */
private const val NOW = 1_798_135_200_000L

private const val MINUTE = 60_000L

class AlarmCopyTest {
    @get:Rule val folder = TemporaryFolder()

    private var now = NOW
    private val file by lazy { File(folder.root, "alarms.json") }

    private fun read() = AlarmCopy(file) { now }

    private fun alarm(id: String, due: Long = NOW, kind: String = "alarm", sound: String = "alarm_sound.wav") =
        Alarm(id, due, kind, sound)

    private fun ids(alarms: List<Alarm>) = alarms.map { it.id }

    private fun report(rang: List<String>, dismissed: List<String>) = Report(rang.toSet(), dismissed.toSet())

    @Test fun `an entry is due from its time until ten minutes after, and once only`() {
        val copy = read()
        copy.replace(listOf(alarm("alarm-1@1"), alarm("alarm-2@1", NOW + 60 * MINUTE)))
        now = NOW - 1
        assertEquals(emptyList<Alarm>(), copy.due())
        // Android's alarm can be a moment early by the phone's own clock.
        assertEquals(listOf("alarm-1@1"), ids(copy.due(early = 1)))
        now = NOW
        assertEquals(listOf("alarm-1@1"), ids(copy.due()))
        now = NOW + GRACE
        assertEquals(listOf("alarm-1@1"), ids(copy.due()))
        now = NOW + GRACE + 1
        assertEquals(emptyList<Alarm>(), copy.due())
        now = NOW
        copy.rang(alarm("alarm-1@1"))
        assertEquals(emptyList<Alarm>(), copy.due())
    }

    @Test fun `the next is the soonest which hasn't rung, and none without one`() {
        val copy = read()
        assertNull(copy.next())
        copy.replace(listOf(alarm("alarm-3@1", NOW + 3 * MINUTE), alarm("alarm-1@1"), alarm("alarm-2@1", NOW + 2 * MINUTE)))
        assertEquals(NOW, copy.next())
        // One the Ringer already sees to.
        assertEquals(NOW + 2 * MINUTE, copy.next(except = setOf("alarm-1@1")))
        copy.rang(alarm("alarm-1@1"))
        assertEquals(NOW + 2 * MINUTE, copy.next())
        // Too late to ring, it would only set the phone's alarm off again and again.
        now = NOW + 2 * MINUTE + GRACE + 1
        assertEquals(NOW + 3 * MINUTE, copy.next())
        copy.replace(emptyList())
        assertNull(copy.next())
    }

    @Test fun `what rang stays rung while the brain lists it, and is forgotten once it doesn't`() {
        val copy = read()
        val both = listOf(alarm("alarm-1@1"), alarm("alarm-2@1", NOW + MINUTE))
        copy.replace(both)
        copy.rang(alarm("alarm-1@1"))
        // While it still rings here it is rung, listed or not, or it would ring a second time over the first.
        copy.replace(both.drop(1))
        copy.replace(both)
        assertEquals(emptyList<Alarm>(), copy.due())
        copy.ended("alarm-1@1")
        copy.replace(both)
        assertEquals(emptyList<Alarm>(), copy.due())
        // To ring again if the brain lists it later.
        copy.replace(both.drop(1))
        copy.replace(both)
        assertEquals(listOf("alarm-1@1"), ids(copy.due()))
        assertEquals(listOf("alarm-1@1"), ids(read().due()))
    }

    @Test fun `the report says what rang and what was dismissed until it is settled, and forgets only what was sent`() {
        val copy = read()
        assertEquals(report(emptyList(), emptyList()), copy.awayReport())
        copy.replace(listOf(alarm("alarm-1@1"), alarm("timer-3@1")))
        copy.rang(alarm("alarm-1@1"))
        copy.dismissed("alarm-1@1")
        copy.rang(alarm("timer-3@1"))
        val sent = copy.awayReport()
        assertEquals(report(listOf("alarm-1@1", "timer-3@1"), listOf("alarm-1@1")), sent)
        // Dismissed while the brain was taking the report, which is for it to hear the next time.
        copy.dismissed("timer-3@1")
        copy.settled(sent)
        assertEquals(report(emptyList(), listOf("timer-3@1")), copy.awayReport())
        assertEquals(copy.awayReport(), read().awayReport())
    }

    @Test fun `a ring is going until it is dismissed, has rung out or is the brain's`() {
        val copy = read()
        copy.replace(listOf(alarm("alarm-1@1"), alarm("alarm-2@1"), alarm("alarm-3@1"), alarm("alarm-4@1")))
        for (id in 1..4) copy.rang(alarm("alarm-$id@1"))
        copy.dismissed("alarm-1@1")
        copy.ended("alarm-2@1")
        copy.takenOver("alarm-3@1")
        // It began when it first did, however often it is said to ring.
        now += MINUTE
        copy.rang(alarm("alarm-4@1"))
        for (each in listOf(copy, read())) {
            assertEquals(listOf(alarm("alarm-4@1") to NOW), each.going().map { it.alarm to it.since })
        }
        // The brain may be lost again while it rings one it took over, which then rings from here.
        assertEquals(listOf("alarm-3@1"), ids(copy.due()))
        // A ring going here is known even once the brain, catching up, no longer lists it.
        copy.replace(emptyList())
        assertEquals(listOf("alarm-4@1"), read().going().map { it.alarm.id })
    }

    @Test fun `all of it survives being read again`() {
        val copy = read()
        assertEquals(1f, copy.volume)
        copy.volume = 0.8f
        copy.replace(listOf(alarm("timer-2@1", NOW + 250, "timer", "timer_beep.b.wav"), alarm("alarm-1@1", NOW)))
        copy.rang(alarm("alarm-1@1"))
        val again = read()
        assertEquals(0.8f, again.volume)
        assertEquals(copy.awayReport(), again.awayReport())
        assertEquals(NOW + 250, again.next())
        now += 250
        // Its time to the millisecond, its kind and its sound.
        assertEquals(listOf(alarm("timer-2@1", NOW + 250, "timer", "timer_beep.b.wav")), again.due())
        assertEquals(listOf("alarms.json"), folder.root.list()!!.toList())
    }

    @Test fun `a file which makes no sense starts empty, and is written over`() {
        val copy = read()
        copy.replace(listOf(alarm("alarm-1@1")))
        copy.rang(alarm("alarm-1@1"))
        val whole = file.readText()
        val nonsense = listOf("", "{", "[]", "null", "7", whole.dropLast(1), whole.take(whole.length / 2), "\u0000".repeat(200),
            """{"entries": 7, "rung": {}, "report": [], "going": "x", "volume": "loud", "snoozed": 7, "snooze_minutes": "x"}""",
            """{"entries": [null, 7, {}], "rung": null, "report": {"rang": 7}, "going": [{"since": 1}, 7], "volume": 1e999}""")
        for (text in nonsense) {
            file.writeText(text)
            val again = read()
            assertNull(text, again.next())
            assertEquals(text, 0, again.going().size)
            assertEquals(text, report(emptyList(), emptyList()), again.awayReport())
            assertEquals(text, 1f, again.volume)
            assertEquals(text, 10, again.snoozeMinutes)
            again.replace(listOf(alarm("alarm-2@1")))
            assertEquals(text, listOf("alarm-2@1"), ids(read().due()))
        }
    }

    @Test fun `a save which fails part way leaves the old file whole`() {
        read().replace(listOf(alarm("alarm-1@1")))
        val old = file.readText()
        // Opens like any other file, and is full as soon as something is written to it.
        val beside = Files.createSymbolicLink(File(folder.root, "alarms.json.new").toPath(), Path.of("/dev/full"))
        val copy = read()
        copy.replace(listOf(alarm("alarm-2@1")))
        assertEquals(old, file.readText())
        assertEquals(listOf("alarm-1@1"), ids(read().due()))
        // With room again, or half of a new file left beside it by a phone which died, the next save is whole.
        Files.delete(beside)
        beside.toFile().writeText("""{"entries": [{"id": "al""")
        copy.rang(alarm("alarm-2@1"))
        assertEquals(listOf("alarm-2@1"), read().going().map { it.alarm.id })
    }

    @Test fun `one the brain never listed is kept all the same once it rings`() {
        val copy = read()
        copy.rang(alarm("alarm-1@1"))
        for (each in listOf(copy, read())) {
            assertEquals(listOf(alarm("alarm-1@1")), each.going().map { it.alarm })
            assertEquals(report(listOf("alarm-1@1"), emptyList()), each.awayReport())
        }
    }

    @Test fun `one dismissed as the brain rang it doesn't ring here afterwards`() {
        val copy = read()
        copy.replace(listOf(alarm("alarm-1@1")))
        copy.dismissed("alarm-1@1")
        for (each in listOf(copy, read())) {
            assertEquals(emptyList<Alarm>(), each.due())
            assertEquals(report(emptyList(), listOf("alarm-1@1")), each.awayReport())
        }
    }

    @Test fun `one dismissed stays rung until the brain has heard, whatever it lists meanwhile`() {
        val copy = read()
        val all = listOf(alarm("alarm-1@1"))
        copy.replace(all)
        copy.rang(alarm("alarm-1@1"))
        copy.dismissed("alarm-1@1")
        // A brain which was off as it came due lists it only once it has heard that it rang here.
        copy.replace(emptyList())
        copy.replace(all)
        for (each in listOf(copy, read())) assertEquals(emptyList<Alarm>(), each.due())
        copy.settled(copy.awayReport())
        copy.replace(all)
        assertEquals(emptyList<Alarm>(), copy.due())
        copy.replace(emptyList())
        copy.replace(all)
        assertEquals(listOf("alarm-1@1"), ids(copy.due()))
    }

    @Test fun `one snoozed rings again at its new time, by the id it had, until the brain has it`() {
        val copy = read()
        val old = alarm("alarm-1@1")
        copy.replace(listOf(old))
        copy.rang(old)
        val until = NOW + 10 * MINUTE
        copy.snoozed(old, until)
        // The brain may list it all the while, as one it has yet to hear of.
        copy.replace(listOf(old))
        for (each in listOf(copy, read())) {
            assertEquals(emptyList<Alarm>(), each.due())
            assertEquals(emptyList<Any>(), each.going())
            assertEquals(until, each.next())
            assertEquals(Report(rang = setOf(old.id), snoozed = mapOf(old.id to until)), each.awayReport())
        }
        now = until
        assertEquals(listOf(old.copy(due = until)), read().due())
        // It is still to be told as it rings again, and once it has rung out there is nothing left of it.
        copy.rang(old.copy(due = until))
        for (each in listOf(copy, read())) {
            assertEquals(emptyList<Alarm>(), each.due())
            assertNull(each.next())
            assertEquals(listOf(until), each.going().map { it.alarm.due })
            assertEquals(mapOf(old.id to until), each.awayReport().snoozed)
        }
        copy.ended(old.id)
        for (each in listOf(copy, read())) {
            assertNull(each.next())
            assertEquals(report(listOf(old.id), emptyList()), each.awayReport())
        }
    }

    @Test fun `the brain's own of one snoozed here rings instead only once the brain has said that it has it`() {
        val copy = read()
        val old = alarm("timer-1@1")
        copy.replace(listOf(old))
        val until = NOW + 10 * MINUTE
        copy.snoozed(old, until)
        val sent = copy.awayReport()
        val brains = alarm("timer-2@1", until).copy(snoozedFrom = old.id)
        copy.replace(listOf(brains))
        now = until
        for (each in listOf(copy, read())) assertEquals(listOf(old.copy(due = until)), each.due())
        copy.settled(sent)
        for (each in listOf(copy, read())) {
            assertEquals(listOf(brains), each.due())
            assertEquals(Report(), each.awayReport())
        }
    }

    @Test fun `the brain's own of one snoozed here doesn't ring after that was stopped, or snoozed again`() {
        val old = alarm("timer-1@1")
        val until = NOW + 10 * MINUTE
        val brains = alarm("timer-2@1", until).copy(snoozedFrom = old.id)
        // The link died with the brain's copy here, but no word that it had it.
        fun left() = read().apply {
            replace(listOf(old))
            snoozed(old, until)
            replace(listOf(brains))
            rang(old.copy(due = until))
        }
        now = until
        left().dismissed(old.id)
        assertNull(read().next())
        assertEquals(setOf(old.id), read().awayReport().dismissed)
        assertEquals(emptyMap<String, Long>(), read().awayReport().snoozed)
        file.delete()
        left().ended(old.id)
        assertNull(read().next())
        file.delete()
        val copy = left()
        val sent = copy.awayReport()
        copy.snoozed(old.copy(due = until), until + 5 * MINUTE)
        // Word of the first comes late, and the second is still to be told.
        copy.settled(sent)
        for (each in listOf(copy, read())) {
            assertEquals(until + 5 * MINUTE, each.next())
            assertEquals(mapOf(old.id to until + 5 * MINUTE), each.awayReport().snoozed)
        }
    }

    @Test fun `a snooze lasts as long as the brain last said, within what its setting allows`() {
        val copy = read()
        assertEquals(10, copy.snoozeMinutes)
        for ((said, taken) in listOf(5 to 5, null to 5, 0 to 1, 5000 to 60)) {
            copy.replace(emptyList(), said)
            assertEquals(taken, copy.snoozeMinutes)
            assertEquals(taken, read().snoozeMinutes)
        }
    }

    @Test fun `a copy which can't be saved still rings this time`() {
        val copy = AlarmCopy(File(folder.root, "missing/alarms.json")) { now }
        copy.replace(listOf(alarm("alarm-1@1")))
        copy.volume = 0.5f
        assertEquals(listOf("alarm-1@1"), ids(copy.due()))
        copy.rang(alarm("alarm-1@1"))
        assertEquals(1, copy.going().size)
    }

    @Test fun `the brain's entries are read as it sends them`() {
        val examples = JSONObject(File(System.getProperty("protocol.examples")!!).readText()).getJSONArray("messages")
        val sent = (0 until examples.length()).map { examples.getJSONObject(it) }.first { it.getString("type") == "alarms" }
        assertEquals(listOf(alarm("timer-2@1798135200", 1_798_135_200_250, "timer", "timer_beep.b.wav"),
            alarm("alarm-1@1798182000", 1_798_182_000_000, "alarm", "alarm_sound.wav"),
            alarm("timer-5@1798135980", 1_798_135_980_500, "timer", "timer_beep.b.wav")
                .copy(snoozedFrom = "timer-4@1798135380")),
            alarmsIn(sent.getJSONObject("fields").getJSONArray("entries")))
    }

    @Test fun `an entry which makes no sense loses none of the others`() {
        val sent = JSONArray("""[
            {"id": "alarm-1@1", "due": 1798135200, "kind": "alarm", "sound": "alarm_sound.wav"},
            {"due": 1798135200, "kind": "alarm", "sound": "alarm_sound.wav"},
            {"id": 7, "due": 1798135200, "kind": "alarm", "sound": "alarm_sound.wav"},
            {"id": "alarm-3@1", "kind": "alarm", "sound": "alarm_sound.wav"},
            {"id": "alarm-4@1", "due": "soon", "kind": "alarm", "sound": "alarm_sound.wav"},
            {"id": "alarm-5@1", "due": 1e300, "kind": "alarm", "sound": "alarm_sound.wav"},
            {"id": "alarm-6@1", "due": -1, "kind": "alarm", "sound": "alarm_sound.wav"},
            null, 7, "x", [],
            {"id": "timer-7@1", "due": 1798135200, "kind": null, "sound": 7},
            {"id": "alarm-8@1", "due": 1798135200, "kind": "alarm"},
            {"id": "timer-9@1", "due": 1798135200, "kind": "timer", "sound": "../../secret/timer_beep.wav"}
        ]""")
        // What can still be told of one is enough to ring it, as only a sound of Nova's own.
        assertEquals(listOf(alarm("alarm-1@1"), alarm("timer-7@1", NOW, "timer", "timer_beep.wav"), alarm("alarm-8@1"),
            alarm("timer-9@1", NOW, "timer", "timer_beep.wav")), alarmsIn(sent))
    }

    @Test fun `one listed twice is one`() {
        val copy = read()
        copy.replace(listOf(alarm("alarm-1@1"), alarm("alarm-1@1", NOW + MINUTE)))
        assertEquals(NOW + MINUTE, copy.next())
        assertTrue(copy.due().isEmpty())
    }
}
