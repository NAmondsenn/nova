package nova.phone.screen

import android.app.Application
import android.graphics.Insets
import android.graphics.Rect
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.Button
import android.widget.TextView
import nova.phone.Look
import nova.phone.Waiting
import nova.phone.drive.Drive
import nova.phone.link.Message
import nova.phone.talk.Face
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * What only shows once Android itself lays a screen out, on a phone the size of a Galaxy S25 Ultra. The ring's
 * two buttons once came out as thin strips with no words, though each number in the code was right.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
// With an application of Android's own, as Nova's would start all of it.
@Config(sdk = [35], application = Application::class, qualifiers = "w384dp-h832dp-xxhdpi")
class LaidOutTest {
    private val context get() = RuntimeEnvironment.getApplication()
    private val density get() = context.resources.displayMetrics.density

    /** Upright and on its side, each with the usual letters and with Android's largest. */
    private fun each(check: (width: Int, height: Int, of: String) -> Unit) {
        for (letters in listOf(1f, 2f)) for ((width, height) in listOf(384 to 832, 832 to 384)) {
            RuntimeEnvironment.setFontScale(letters)
            check((width * density).toInt(), (height * density).toInt(), "$width x $height, letters $letters")
        }
    }

    private fun whole(text: TextView, of: String) {
        assertEquals("$of: ${text.text} is on one line", 1, text.layout.lineCount)
        assertTrue("$of: ${text.text} fits", text.layout.getLineWidth(0) <= text.width - text.paddingLeft - text.paddingRight)
    }

    @Test fun `Snooze and Stop are easy to hit, with their words whole`() = each { width, height, of ->
        val buttons = ringButtons(context, beside = width > height, {}, {})
        buttons.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.AT_MOST), MeasureSpec.makeMeasureSpec(height, MeasureSpec.AT_MOST))
        buttons.layout(0, 0, buttons.measuredWidth, buttons.measuredHeight)
        val two = buttons.all().filterIsInstance<Button>()
        assertEquals(listOf("Snooze", "Stop"), two.map { it.text })
        for (button in two) {
            assertTrue("$of: ${button.text} is ${button.width} by ${button.height}",
                button.width >= 195 * density && button.height >= 71 * density)
            whole(button, of)
        }
    }

    /** The screen as Android lays it out, with bars of the size a phone has. */
    private fun laid(width: Int, height: Int, driving: Boolean, show: Stage.() -> Unit) = Stage(context, driving).apply {
        val bar = (24 * density).toInt()
        onApplyWindowInsets(WindowInsets.Builder().setInsets(WindowInsets.Type.systemBars(), Insets.of(0, bar, 0, bar)).build())
        show()
        measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
        layout(0, 0, width, height)
    }

    private fun View.box() = Rect(left, top, right, bottom)

    /** That no word is cut in two or left out, over however many lines. */
    private fun uncut(text: TextView, of: String) {
        val words = text.text.toString()
        val laid = text.layout
        for (line in 0 until laid.lineCount) {
            // But for the space it ends with, of which nothing is seen.
            assertTrue("$of: line $line of $words fits", laid.getLineMax(line) <= text.width - text.paddingLeft - text.paddingRight + 1)
            val end = laid.getLineEnd(line)
            assertTrue("$of: $words is cut at $end", end == words.length || words[end - 1] == ' ')
        }
        assertTrue("$of: all of $words is there", laid.height <= text.height - text.paddingTop - text.paddingBottom + 1)
    }

    /** What is to be true of the screen whatever it shows, where [says] is all it says but for its one large [button]. */
    private fun check(stage: Stage, of: String, button: String, vararg says: String) {
        val there = stage.all().filter { it.visibility == View.VISIBLE }
        val texts = there.filterIsInstance<TextView>().filter { it.text.isNotEmpty() }
        assertEquals(of, (says.toList() + button).sorted(), texts.map { it.text.toString().replace('’', '\'') }.sorted())
        for (text in texts) uncut(text, of)
        whole(stage.big, of)
        assertTrue("$of: $button is ${stage.big.height} high", stage.big.height >= 64 * density)
        val window = Rect(0, (24 * density).toInt(), stage.width, stage.height - (24 * density).toInt())
        val boxes = texts + there.filter { it === stage.gear }
        for (one in boxes) {
            assertTrue("$of: ${(one as? TextView)?.text} at ${one.box()} is in the window", window.contains(one.box()))
            for (other in boxes) {
                val name = "${(one as? TextView)?.text} and ${(other as? TextView)?.text}"
                assertTrue("$of: $name at ${one.box()} and ${other.box()}", one === other || !Rect.intersects(one.box(), other.box()))
            }
        }
        // The orb itself, whose square is far larger, reaches none of them.
        val body = (150 * stage.orb.width / ORB).toInt()
        val (across, down) = stage.orb.box().run { centerX() to centerY() }
        val orb = Rect(across - body, down - body, across + body, down + body)
        assertTrue("$of: the orb is $body", body >= 60 * density)
        for (one in boxes) assertFalse("$of: ${(one as? TextView)?.text} at ${one.box()} is on the orb at $orb", Rect.intersects(orb, one.box()))
    }

    @Test fun `Start driving is easy to hit on the first screen, whatever else it says`() = each { width, height, of ->
        for (words in listOf("Tap to talk", "Listening", "Can't reach Nova", "Nova isn't allowed to use the microphone.",
            "Nova doesn't know this phone. Add it again in settings.")) {
            check(laid(width, height, driving = false) { show(Look(Face.IDLE, words)) }, "$of, $words", "Start driving", words)
        }
        for (words in listOf("Tap to talk", "Can't reach Nova")) {
            for (line in listOf("Pick your car in Settings first", "Allow nearby devices so Nova knows your car", "Couldn't start. Try again.")) {
                val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, words, newer = "https://github.com/"), line = line) }
                check(stage, "$of, $line", "Start driving", words, line)
            }
        }
    }

    @Test fun `word of a newer app is above Start driving, clear of Nova's words`() = each { width, height, of ->
        val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, "Tap to talk", newer = "https://github.com/")) }
        check(stage, of, "Start driving", "Tap to talk", "New version")
        whole(stage.newer, of)
        assertTrue("$of: ${stage.newer.bottom} is above ${stage.big.top}", stage.newer.bottom <= stage.big.top - 8 * density)
        assertEquals("$of: in the middle", stage.big.box().exactCenterX(), stage.newer.box().exactCenterX(), 2f)
    }

    @Test fun `End driving is easy to hit whatever the drive waits for, with every word whole`() = each { width, height, of ->
        val words = Waiting.entries.map { it.words } + listOf("Tap to talk", "Tap to stop", "Listening", "You're on a call", "Can't reach Nova", "",
            "Nova doesn't know this phone. Add it again in settings.")
        for (each in words) {
            val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, each)) }
            check(stage, "$of, $each", "End driving", *listOf(each).filter { it.isNotEmpty() }.toTypedArray())
            // There is no way out of a drive's screen but its end.
            assertEquals(View.GONE, stage.gear.visibility)
        }
    }

    @Test fun `word of a newer app is left for after the drive`() = each { width, height, of ->
        val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, "Say Hey Nova", newer = "https://github.com/")) }
        check(stage, of, "End driving", "Say Hey Nova")
        assertEquals(of, View.GONE, stage.newer.visibility)
    }

    @Test fun `Unlock is easy to hit, and what he has to do for the key is there to be read`() = each { width, height, of ->
        for (words in listOf("Say Hey Nova", "Not hearing anything", "Listening", "You're on a call")) {
            val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, words), line = "Big things are locked", unlock = true) }
            check(stage, "$of, $words", "End driving", words, "Big things are locked", "Unlock")
            whole(stage.unlock, of)
            assertTrue("$of: Unlock is ${stage.unlock.height} high", stage.unlock.height >= 64 * density)
            for (line in listOf("Approve this phone's fingerprint in the notification", "Set a screen lock to unlock big things",
                "Your car isn't connected yet")) {
                check(laid(width, height, driving = true) { show(Look(Face.IDLE, words), line = line) }, "$of, $words", "End driving", words, line)
            }
        }
    }

    @Test fun `on its side the orb is beside the words and the button, and upright above them`() = each { width, height, of ->
        val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, "Say Hey Nova")) }
        val words = stage.all().filterIsInstance<TextView>().single { it.text.toString() == "Say Hey Nova" }
        assertEquals(of, stage.big.box().exactCenterX(), words.box().exactCenterX(), 2f)
        val orb = stage.orb.box().exactCenterX()
        if (width > height) assertTrue(of, orb < words.left) else assertEquals(of, orb, words.box().exactCenterX(), 2f)
        assertTrue("$of: the button is ${stage.big.width} wide", stage.big.width >= 300 * density)
    }

    @Test fun `until the phone has been added there is nothing to start`() = each { width, height, _ ->
        val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, "Tap to talk"), first = true, line = "Pick your car in Settings first") }
        assertEquals(listOf(stage.orb, stage.welcome), stage.all().filter { it.visibility == View.VISIBLE })
    }

    // What the driving screen says of the lock

    private class Asked(val drive: Drive, val say: (String?) -> Unit)

    /** A drive which has just reached the brain, in the car or on a walk. */
    private fun drive(carHere: Boolean = true): Asked {
        val drive = Drive({ 0 }, { wait, what -> if (wait == 0L) what() }, { _, _ -> true }, {}, {}, { null }, {})
        drive.start(carHere)
        drive.connected(true)
        return Asked(drive) { why ->
            drive.take(Message("drive", JSONObject().put("on", true).put("big", why == null).put("why", why ?: JSONObject.NULL)))
        }
    }

    private fun line(drive: Drive, linked: Boolean = true, secure: Boolean = true) = driveLine(drive, linked, secure)

    @Test fun `it says that big things are locked while they are, on a drive with a link`() {
        val inCar = drive()
        val walk = drive(carHere = false)
        for (on in listOf(inCar, walk)) assertEquals("Big things are locked", line(on.drive))
        assertNull(line(inCar.drive, linked = false))
        inCar.say(null)
        assertNull(line(inCar.drive))
        val stopped = drive().drive
        stopped.car(false)
        assertNull(line(stopped))
        stopped.end()
        assertNull(line(stopped))
    }

    @Test fun `until he has approved the phone's key it says where to`() {
        val on = drive()
        on.say("no_key")
        on.drive.key(byteArrayOf(1))
        // Which comes before all else there is to say.
        for (secure in listOf(true, false)) assertEquals("Approve this phone's fingerprint in the notification", line(on.drive, secure = secure))
        on.say("no_key")
        assertEquals("Big things are locked", line(on.drive))
    }

    @Test fun `with no screen lock on the phone it says to set one, as nothing else can unlock them`() {
        for (carHere in listOf(true, false)) {
            val on = drive(carHere)
            assertEquals("Set a screen lock to unlock big things", line(on.drive, secure = false))
            assertFalse(line(on.drive, linked = false, secure = false) == "Set a screen lock to unlock big things")
        }
    }

    @Test fun `on a walk nobody meant it says that the car isn't there, until it is or there are headphones`() {
        val on = drive(carHere = false)
        assertEquals("Your car isn't connected yet", line(on.drive, linked = false))
        // Big things come first.
        assertEquals("Big things are locked", line(on.drive))
        on.say(null)
        assertEquals("Your car isn't connected yet", line(on.drive))
        on.drive.headset(true)
        assertNull(line(on.drive))
        val joined = drive(carHere = false).drive
        joined.car(true)
        assertNull(line(joined, linked = false))
    }

    private fun ViewGroup.all(): List<View> = (0 until childCount).map(::getChildAt)
}
