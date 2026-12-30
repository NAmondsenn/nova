package nova.phone.calls

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Every number is one Ofcom keeps for drama. */
class CallsTest {
    private class PretendHandset : Handset {
        override var allowed = true
        override var inCall = false
        override var mayOpen = true
        var calls = true
        var dials = true
        var notifications = true
        val did = mutableListOf<String>()

        // Whether a call then begins, as with a signal it does.
        var begins = true

        override fun call(number: String): Boolean {
            if (!calls) return false
            did += "call $number"
            inCall = begins
            return true
        }
        override fun dial(number: String) = dials.also { if (it) did += "dial $number" }
        override fun notify(number: String, name: String?) = notifications.also { if (it) did += "notify $number $name" }
    }

    private val handset = PretendHandset()
    private val due = mutableListOf<Pair<Long, () -> Unit>>()
    private var mayAsk = true
    private var asked = 0
    private val said = mutableListOf<String>()
    private var now = 1_000_000L
    private val caller = Caller(handset, { wait, what -> due += wait to what }, { now }, { mayAsk }) { asked++ }

    private fun take(number: Any? = "01914980123", name: Any? = "Example Sports Centre", until: Any? = 1008) =
        caller.take(JSONObject().put("id", "call-1").putOpt("number", number).putOpt("until", until).putOpt("name", name)) { said += it }

    /** Runs what waits for so long, as it comes due. */
    private fun after(wait: Long) = due.filter { it.first == wait }.also { due.removeAll(it) }.forEach { it.second() }

    private fun numbers(which: String): List<String> {
        val all: JSONArray = JSONObject(File(System.getProperty("protocol.examples")!!).readText()).getJSONObject("numbers").getJSONArray(which)
        return (0 until all.length()).map(all::getString)
    }

    @Test fun `the app has the brain's own rule for which numbers may be called`() {
        for (number in numbers("called")) assertTrue(number, mayCall(number))
        for (number in numbers("refused")) assertFalse(number, mayCall(number))
        assertTrue(numbers("called").size > 5 && numbers("refused").size > 20)
    }

    @Test fun `a number is called, and the brain told once the call has the sound`() {
        take()
        assertEquals(listOf("call 01914980123"), handset.did)
        assertEquals(0, said.size)
        after(BEGINS)
        assertEquals(listOf("calling"), said)
        assertEquals("+441914980123", dialled("01914980123"))
    }

    @Test fun `a call which hasn't begun is waited for, and none said if it never does`() {
        handset.begins = false
        take()
        after(BEGINS)
        assertEquals(0, said.size)
        handset.inCall = true
        after(STARTS)
        assertEquals(listOf("calling"), said)
        handset.inCall = false
        take()
        after(BEGINS)
        after(STARTS)
        assertEquals(listOf("calling", "none"), said)
    }

    @Test fun `a call which comes after its time isn't made, nor is one which says no time`() {
        now = 1_008_001
        take()
        now = 1_000_000
        take(until = null)
        take(until = "soon")
        assertEquals(listOf("late", "late", "late"), said)
        assertEquals(0, handset.did.size + asked)
        now = 1_008_000
        take()
        assertEquals(1, handset.did.size)
    }

    @Test fun `no number the rule refuses is called, dialled or left, whatever the brain sends`() {
        for (number in numbers("refused") + listOf(null, 999)) take(number)
        // Nor with no leave to call, when it would only be a tap away.
        handset.allowed = false
        mayAsk = false
        take("999")
        assertEquals(0, handset.did.size + asked)
        assertEquals(setOf("refused"), said.toSet())
        assertEquals(numbers("refused").size + 3, said.size)
    }

    @Test fun `in the middle of a call nothing is called`() {
        handset.inCall = true
        take()
        assertEquals(listOf("none"), said)
        assertEquals(0, handset.did.size)
    }

    @Test fun `he is asked at the first one, and it is called as he allows it`() {
        handset.allowed = false
        take()
        assertEquals(1, asked)
        assertEquals(0, handset.did.size + said.size)
        handset.allowed = true
        caller.answered()
        after(BEGINS)
        assertEquals(listOf("call 01914980123"), handset.did)
        // Neither the end of the wait nor another answer calls once more.
        after(ALLOW_BY)
        caller.answered()
        assertEquals(1, handset.did.size)
        assertEquals(listOf("calling"), said)
    }

    @Test fun `with a no it is left in the phone app`() {
        handset.allowed = false
        take()
        caller.answered()
        assertEquals(listOf("dial 01914980123"), handset.did)
        assertEquals(listOf("dialler"), said)
    }

    @Test fun `allowed too late, nothing is called`() {
        handset.allowed = false
        take()
        after(ALLOW_BY)
        assertEquals(listOf("none"), said)
        handset.allowed = true
        caller.answered()
        assertEquals(0, handset.did.size)
    }

    @Test fun `on a drive he isn't asked, and it waits in the phone app or a notification`() {
        handset.allowed = false
        mayAsk = false
        take()
        handset.mayOpen = false
        take(name = " ")
        handset.notifications = false
        take()
        assertEquals(0, asked)
        assertEquals(listOf("dial 01914980123", "notify 01914980123 null"), handset.did)
        assertEquals(listOf("dialler", "notification", "none"), said)
    }

    @Test fun `where Android won't have it, or there is no phone app, it is left as well`() {
        handset.calls = false
        take()
        handset.dials = false
        take()
        assertEquals(listOf("dialler", "notification"), said)
    }

    @Test fun `once he speaks to Nova again nothing is called`() {
        handset.allowed = false
        take()
        caller.callOff(begins = true)
        assertEquals(listOf("dropped"), said)
        handset.allowed = true
        caller.answered()
        // Nor is one which was on its way.
        take()
        assertEquals(listOf("dropped", "dropped"), said)
        assertEquals(0, handset.did.size)
        after(800)
        take()
        assertEquals(1, handset.did.size)
        // The end of what he says is his yes, for all this knows.
        handset.inCall = false
        caller.callOff(begins = false)
        take()
        assertEquals(2, handset.did.size)
    }

    @Test fun `with the link lost while he is asked, nothing is called`() {
        handset.allowed = false
        take()
        caller.lost()
        handset.allowed = true
        caller.answered()
        after(ALLOW_BY)
        assertEquals(0, handset.did.size + said.size)
    }

    @Test fun `another takes the place of one which waits`() {
        handset.allowed = false
        take()
        take("07700900123")
        assertEquals(listOf("dropped"), said)
        handset.allowed = true
        caller.answered()
        assertEquals(listOf("call 07700900123"), handset.did)
    }
}
