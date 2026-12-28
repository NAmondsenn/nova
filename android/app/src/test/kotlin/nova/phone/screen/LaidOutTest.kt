package nova.phone.screen

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Insets
import android.graphics.Rect
import android.graphics.drawable.RippleDrawable
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.Button
import android.widget.Switch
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
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.sin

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
            assertTrue("$of: line $line of $words fits", laid.getLineMax(line) <= text.width - text.compoundPaddingLeft - text.compoundPaddingRight + 1)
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

    @Test fun `Hands-free mode is easy to hit on the first screen, whatever else it says`() = each { width, height, of ->
        for (words in listOf("Tap to talk", "Listening", "Can't reach Nova", "Nova isn't allowed to use the microphone.",
            "Nova doesn't know this phone. Add it again in settings.")) {
            check(laid(width, height, driving = false) { show(Look(Face.IDLE, words)) }, "$of, $words", "Hands-free mode", words)
        }
        for (words in listOf("Tap to talk", "Can't reach Nova")) {
            for (line in listOf("Turn on Bluetooth", "Pick your car in Settings first", "Allow nearby devices so Nova knows your car", "Couldn't start. Try again.")) {
                val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, words, newer = "https://github.com/"), under = Under.Line(line)) }
                check(stage, "$of, $line", "Hands-free mode", words, line)
            }
        }
    }

    @Test fun `word of a newer app is above Hands-free mode, clear of Nova's words`() = each { width, height, of ->
        val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, "Tap to talk", newer = "https://github.com/")) }
        check(stage, of, "Hands-free mode", "Tap to talk", "New version")
        whole(stage.newer, of)
        assertTrue("$of: ${stage.newer.bottom} is above ${stage.big.top}", stage.newer.bottom <= stage.big.top - 8 * density)
        assertEquals("$of: in the middle", stage.big.box().exactCenterX(), stage.newer.box().exactCenterX(), 2f)
    }

    @Test fun `End hands-free is easy to hit whatever the drive waits for, with every word whole`() = each { width, height, of ->
        val words = Waiting.entries.map { it.words } + listOf("Tap to talk", "Press your headphones to talk", "Tap to stop", "Listening", "You're on a call", "Can't reach Nova", "",
            "Nova doesn't know this phone. Add it again in settings.")
        for (each in words) {
            val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, each)) }
            check(stage, "$of, $each", "End hands-free", *listOf(each).filter { it.isNotEmpty() }.toTypedArray())
            // There is no way out of a drive's screen but its end.
            assertEquals(View.GONE, stage.gear.visibility)
        }
    }

    @Test fun `word of a newer app is left for after the drive`() = each { width, height, of ->
        val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, "Say Hey Nova", newer = "https://github.com/")) }
        check(stage, of, "End hands-free", "Say Hey Nova")
        assertEquals(of, View.GONE, stage.newer.visibility)
    }

    @Test fun `the one place on a drive has the switch, or what he has to do first, whole and clear of all else`() = each { width, height, of ->
        for (words in listOf("Say Hey Nova", "Not hearing anything", "Listening", "You're on a call", "")) {
            val said = listOf(words).filter { it.isNotEmpty() }
            for (on in listOf(true, false)) {
                val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, words), under = Under.Access(on)) }
                check(stage, "$of, $words", "End hands-free", *(said + "Full access").toTypedArray())
                val access = stage.access
                assertEquals("$of: Full access is on one line", 1, access.layout.lineCount)
                assertTrue("$of: Full access is ${access.height} high", access.height >= 48 * density - 1)
                assertEquals("$of: in the middle", stage.big.box().exactCenterX(), access.box().exactCenterX(), 2f)
                // All of the row, with the switch at its end.
                assertTrue("$of: Full access is ${access.width} wide", access.width >= access.layout.getLineWidth(0) + 58 * density - 1)
            }
            for (line in listOf("Approve this phone's fingerprint in the notification", "Set a screen lock to use full access",
                "Your car isn't connected yet", "Bluetooth is off")) {
                val stage = laid(width, height, driving = true) { show(Look(Face.IDLE, words), under = Under.Line(line)) }
                check(stage, "$of, $words", "End hands-free", *(said + line).toTypedArray())
            }
        }
    }

    @Test fun `what shows whether there is full access is a switch to TalkBack too, and only shows it`() {
        val stage = Stage(context, driving = true)
        var taps = 0
        stage.access.setOnClickListener { taps++ }
        for (on in listOf(false, true, false)) {
            stage.show(Look(Face.IDLE, "Say Hey Nova"), under = Under.Access(on))
            // The view's own part of what TalkBack is told is only filled in on a window, so that is asked of the view.
            assertEquals(Switch::class.java.name, stage.access.accessibilityClassName)
            assertEquals(if (on) "on" else "off", stage.access.stateDescription)
            assertTrue(stage.access.isClickable)
            assertEquals("Full access", stage.access.text.toString())
            val info = stage.access.createAccessibilityNodeInfo()
            assertTrue(info.isCheckable)
            assertEquals(on, info.isChecked)
            // A tap is only passed on. What it leads to is for the brain to say.
            stage.access.performClick()
            assertEquals(on, stage.access.on)
        }
        assertEquals(3, taps)
    }

    @Test fun `all is where the picture has it, on a phone of the picture's size`() {
        fun at(view: View) = view.box().run { listOf(left, top, right, bottom).map { it / density } }
        fun near(expected: List<Float>, view: View) {
            val there = at(view)
            for ((one, other) in expected.zip(there)) assertEquals("$expected and $there", one, other, 1.5f)
        }
        val upright = laid((412 * density).toInt(), (860 * density).toInt(), driving = true) {
            show(Look(Face.IDLE, "Say Hey Nova"), under = Under.Access(true))
        }
        near(listOf(24f, 744f, 388f, 816f), upright.big)
        assertEquals(650f, at(upright.access)[1], 1.5f)
        assertEquals(698f, at(upright.access)[3], 1.5f)
        val side = laid((860 * density).toInt(), (412 * density).toInt(), driving = true) {
            show(Look(Face.IDLE, "Say Hey Nova"), under = Under.Access(true))
        }
        near(listOf(460f, 256f, 800f, 328f), side.big)
        assertEquals(158f, at(side.access)[1], 1.5f)
        assertEquals(206f, at(side.access)[3], 1.5f)
    }

    /** What is drawn of something [width] by [height], by how much of the black behind each pixel lets through. */
    private fun drawn(width: Int, height: Int, what: (Canvas) -> Unit): (Int, Int) -> Int {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        what(Canvas(bitmap))
        return { x, y -> Color.alpha(bitmap.getPixel(x, y)) }
    }

    @Test fun `the large button's edge is one even hairline, a little lighter at the top, with ends which are half circles`() {
        val (width, height, hairline) = listOf(900, 216, 3)
        val alpha = drawn(width, height) { canvas ->
            SoftPill(hairline).apply { setBounds(0, 0, width, height) }.draw(canvas)
        }
        val half = height / 2
        for (x in half..width - half step 40) {
            // Each over the button's own 3.5% of white: 17% of it, and 10% more at the very top.
            for (row in 0 until hairline) {
                assertEquals("the top at $x, $row", 71f, alpha(x, row).toFloat(), 3f)
                assertEquals("the bottom at $x, $row", 51f, alpha(x, height - 1 - row).toFloat(), 2f)
            }
            for (row in listOf(hairline, half, height - 1 - hairline)) assertEquals("inside at $x, $row", 9f, alpha(x, row).toFloat(), 1f)
        }
        // Round either end, a degree at a time: nothing beyond the half circle, and the edge along all of it.
        for (degree in 90..270) for (left in listOf(true, false)) {
            fun at(radius: Double): Int {
                val across = -cos(degree * PI / 180) * radius
                val x = floor(if (left) half - across else width - half + across).toInt()
                val y = floor(half - sin(degree * PI / 180) * radius).toInt()
                // Beyond the button's own bounds there is nothing to look at.
                return if (x in 0 until width && y in 0 until height) alpha(x, y) else 0
            }
            assertTrue("outside at $degree: ${at(half + 2.0)}", at(half + 2.0) <= 1)
            assertTrue("the edge at $degree: ${at(half - 1.5)}", at(half - 1.5) in 42..75)
            assertTrue("inside at $degree: ${at(half - 6.0)}", at(half - 6.0) in 8..10)
        }
    }

    @Test fun `the switch's knob is to the right with it on, and to the left with it off`() {
        val access = AccessSwitch(context)
        access.measure(MeasureSpec.UNSPECIFIED, MeasureSpec.UNSPECIFIED)
        access.layout(0, 0, access.measuredWidth, access.measuredHeight)
        for (on in listOf(true, false)) {
            access.on = on
            val alpha = drawn(access.width, access.height) { access.draw(it) }
            val from = access.width - access.paddingRight - (44 * density).toInt()
            fun at(across: Float) = alpha(from + (across * density).toInt(), access.height / 2)
            assertEquals("the knob with it $on", 255, at(if (on) 31f else 13f))
            assertTrue("the rest with it $on", at(if (on) 13f else 31f) in 20..200)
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
        val stage = laid(width, height, driving = false) { show(Look(Face.IDLE, "Tap to talk"), first = true, under = Under.Line("Pick your car in Settings first")) }
        assertEquals(listOf(stage.orb, stage.welcome), stage.all().filter { it.visibility == View.VISIBLE })
    }

    // What the one place on a drive's screen has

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

    private fun under(drive: Drive, linked: Boolean = true, secure: Boolean = true, car: Boolean = true, bluetooth: Boolean = true) =
        underOnDrive(drive, linked, secure, car, bluetooth)

    @Test fun `it has the switch for full access as the brain says it stands, on a drive with a link`() {
        val inCar = drive()
        val walk = drive(carHere = false).also { it.drive.headset(true) }
        for (on in listOf(inCar, walk)) {
            assertEquals(Under.Access(false), under(on.drive))
            assertNull(under(on.drive, linked = false))
            on.say(null)
            assertEquals(Under.Access(true), under(on.drive))
            assertNull(under(on.drive, linked = false))
            // The question he is asked, and cancels, leaves it off.
            on.drive.unlock()
            assertEquals(Under.Access(false), under(on.drive))
        }
        val stopped = drive().drive
        stopped.car(false)
        assertNull(under(stopped))
        stopped.end()
        assertNull(under(stopped))
    }

    @Test fun `until he has approved the phone's key it says where to`() {
        val on = drive()
        on.say("no_key")
        on.drive.key(byteArrayOf(1))
        // Which comes before all else there is to say.
        for (secure in listOf(true, false)) {
            assertEquals(Under.Line("Approve this phone's fingerprint in the notification"), under(on.drive, secure = secure))
        }
        on.say("no_key")
        assertEquals(Under.Access(false), under(on.drive))
    }

    @Test fun `with no screen lock on the phone it says to set one, as nothing else can turn full access on`() {
        for (carHere in listOf(true, false)) {
            val on = drive(carHere)
            assertEquals(Under.Line("Set a screen lock to use full access"), under(on.drive, secure = false))
            assertNull(under(on.drive, linked = false, secure = false))
        }
    }

    @Test fun `on a walk nobody meant it says that the car isn't there, or why, until it is or there are headphones`() {
        val on = drive(carHere = false)
        assertEquals(Under.Line("Your car isn't connected yet"), under(on.drive))
        assertEquals(Under.Line("Bluetooth is off"), under(on.drive, bluetooth = false))
        // With no link there is nothing.
        assertNull(under(on.drive, linked = false))
        // Nor is there a car to wait for before he has picked one.
        assertEquals(Under.Access(false), under(on.drive, car = false, bluetooth = false))
        on.drive.headset(true)
        assertEquals(Under.Access(false), under(on.drive))
        val joined = drive(carHere = false).drive
        joined.car(true)
        assertEquals(Under.Access(false), under(joined, bluetooth = false))
    }

    @Test fun `while there is full access the switch is there to turn it off, whatever else is to be said`() {
        val on = drive(carHere = false)
        on.say(null)
        for (bluetooth in listOf(true, false)) for (secure in listOf(true, false)) {
            assertEquals(Under.Access(true), under(on.drive, secure = secure, bluetooth = bluetooth))
        }
        assertNull(under(on.drive, linked = false))
    }

    @Test fun `the switch's row shows a touch, as what comes of one waits for the brain`() {
        assertTrue(Stage(context, driving = true).access.background is RippleDrawable)
    }

    private fun ViewGroup.all(): List<View> = (0 until childCount).map(::getChildAt)
}
