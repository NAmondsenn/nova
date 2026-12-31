package nova.phone.glow

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.RoundedCorner
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.view.ViewManager
import android.view.WindowInsets
import android.view.WindowManager.LayoutParams
import android.widget.Button
import nova.phone.screen.OrbMath
import nova.phone.talk.Face
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/** The glow's windows as Android is given them, and what is drawn in them, on a phone the size of a Galaxy S25 Ultra. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class, qualifiers = "w384dp-h832dp-xxhdpi")
class PhoneGlowTest {
    private val context get() = RuntimeEnvironment.getApplication()
    private val density get() = context.resources.displayMetrics.density

    // The windows

    private infix fun Int.has(flag: Int) = this and flag == flag

    @Test fun `the large window is all of the screen, bars and camera too, and leaves every touch to the app below`() {
        val place = glowPlace(limit = 0.8f)
        assertEquals(LayoutParams.TYPE_APPLICATION_OVERLAY, place.type)
        assertEquals(LayoutParams.MATCH_PARENT, place.width)
        assertEquals(LayoutParams.MATCH_PARENT, place.height)
        assertTrue(place.flags has LayoutParams.FLAG_NOT_TOUCHABLE)
        assertTrue(place.flags has LayoutParams.FLAG_NOT_FOCUSABLE)
        assertTrue(place.flags has LayoutParams.FLAG_LAYOUT_IN_SCREEN)
        assertTrue(place.flags has LayoutParams.FLAG_LAYOUT_NO_LIMITS)
        assertEquals(LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS, place.layoutInDisplayCutoutMode)
        assertEquals(0, place.fitInsetsTypes)
        assertEquals(PixelFormat.TRANSLUCENT, place.format)
    }

    @Test fun `it is never more opaque than Android lets touches through, whatever that is`() {
        assertEquals(0.8f, glowPlace(limit = 0.8f).alpha, 0f)
        assertEquals(0.5f, glowPlace(limit = 0.5f).alpha, 0f)
        assertEquals(0.8f, glowPlace(limit = 1f).alpha, 0f)
    }

    @Test fun `the orb's window takes touches, never the keyboard, and is small, low and in the middle`() {
        val place = orbPlace(density)
        assertEquals(LayoutParams.TYPE_APPLICATION_OVERLAY, place.type)
        assertFalse(place.flags has LayoutParams.FLAG_NOT_TOUCHABLE)
        // Which leaves the touches beside it to the app below as well.
        assertTrue(place.flags has LayoutParams.FLAG_NOT_FOCUSABLE)
        assertEquals(Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL, place.gravity)
        assertEquals(LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS, place.layoutInDisplayCutoutMode)
        assertEquals(0, place.fitInsetsTypes)
        // No more of the map than that is kept from him.
        assertEquals(96 * density, place.width.toFloat(), 1f)
        assertEquals(place.width, place.height)
        // The picture has its middle 141 dp from the bottom.
        assertEquals(141 * density, place.y + place.height / 2f, 1f)
    }

    /** Android's windows, which may refuse one, or say of one that it isn't there. */
    private class PretendWindows : ViewManager {
        val there = mutableListOf<View>()
        var refuses = -1
        var loses = false

        override fun addView(view: View, params: ViewGroup.LayoutParams) {
            if (there.size == refuses) throw SecurityException("Not allowed on top")
            there += view
        }

        override fun updateViewLayout(view: View, params: ViewGroup.LayoutParams) = error("Nothing is moved")

        override fun removeView(view: View) {
            assertTrue("It isn't there", there.remove(view))
            if (loses) throw IllegalArgumentException("View not attached to window manager")
        }
    }

    private val windows = PretendWindows()
    private var taps = 0
    private val pane by lazy { PhonePane(context, windows, 0.8f) { taps++ } }

    @Test fun `there are two windows while it shows, the orb over the glow, and none after`() {
        assertEquals(0, windows.there.size)
        for (round in 1..2) {
            for (face in listOf(Face.LISTENING, Face.THINKING, Face.SPEAKING)) assertTrue(pane.show(face))
            assertEquals(listOf(GlowView::class, OrbButton::class), windows.there.map { it::class })
            pane.fade()
            assertEquals(2, windows.there.size)
            pane.remove()
            assertEquals(0, windows.there.size)
            pane.remove()
        }
    }

    @Test fun `one window Android won't have leaves none, and it can be asked again`() {
        for (refuses in 0..1) {
            windows.refuses = refuses
            assertFalse(pane.show(Face.LISTENING))
            assertEquals(0, windows.there.size)
        }
        windows.refuses = -1
        assertTrue(pane.show(Face.LISTENING))
        assertEquals(2, windows.there.size)
    }

    @Test fun `with one window gone by itself the other one goes too`() {
        pane.show(Face.SPEAKING)
        windows.loses = true
        pane.remove()
        assertEquals(0, windows.there.size)
    }

    @Test fun `the orb is a button which says what Nova's own screen says`() {
        for ((face, words) in listOf(Face.LISTENING to "Listening", Face.THINKING to "Thinking", Face.SPEAKING to "Nova is speaking")) {
            pane.show(face)
            assertEquals(words, windows.there[1].contentDescription)
        }
        assertEquals(Button::class.java.name, windows.there[1].accessibilityClassName)
        windows.there[1].performClick()
        assertEquals(1, taps)
        // Nothing in the large one is to be found by TalkBack.
        assertEquals(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS, windows.there[0].importantForAccessibility)
        assertFalse(windows.there[0].isClickable)
    }

    @Test fun `a tap while it goes does nothing, and one after it has come back counts`() {
        pane.show(Face.SPEAKING)
        val orb = windows.there[1]
        pane.fade()
        orb.performClick()
        assertEquals("It would open Nova over the map", 0, taps)
        pane.show(Face.LISTENING)
        orb.performClick()
        assertEquals(1, taps)
    }

    // What is drawn

    @Test fun `the edge breathes in steps too small to see, and isn't drawn afresh for each frame of the orb's`() {
        for (face in listOf(Face.LISTENING, Face.THINKING, Face.SPEAKING)) {
            val orb = OrbMath()
            orb.settle(face)
            var last = strengthFor(face, orb.breath)
            var (changes, least, most) = Triple(0, last, last)
            // Half a minute, 60 times a second.
            repeat(30 * 60) {
                orb.move(face, 1 / 60.0)
                val now = strengthFor(face, orb.breath)
                assertTrue("$face: from $last to $now", abs(now - last) < 0.06f)
                if (now != last) changes++
                least = min(least, now)
                most = max(most, now)
                last = now
            }
            assertTrue("$face: ${changes / 30f} times a second", changes / 30f <= 21)
            assertTrue("$face: from $least to $most", least < 0.77f && most > 0.98f)
        }
    }

    private inner class Drawn(val width: Int, val height: Int, private val bitmap: Bitmap) {
        /** So far across and down in dp or, if less than 0, just as far from the right and the bottom. */
        fun at(across: Float, down: Float): Int {
            fun pixel(dp: Float, of: Int) = (abs(dp) * density).toInt().coerceIn(0, of - 1).let { if (dp < 0) of - 1 - it else it }
            return bitmap.getPixel(pixel(across, width), pixel(down, height))
        }

        fun much(across: Float, down: Float) = Color.alpha(at(across, down)) / 255f
        val across get() = width / density
        val down get() = height / density
    }

    private fun drawn(view: View, width: Int, height: Int): Drawn {
        view.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
        view.layout(0, 0, width, height)
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(bitmap))
        return Drawn(width, height, bitmap)
    }

    private fun glow(face: Face, width: Int = 384, height: Int = 832, corner: Float = 0f): Drawn {
        val (wide, high) = (width * density).toInt() to (height * density).toInt()
        val view = GlowView(context)
        view.face = face
        val radius = (corner * density).toInt()
        val insets = WindowInsets.Builder()
        for (position in listOf(RoundedCorner.POSITION_TOP_LEFT, RoundedCorner.POSITION_TOP_RIGHT,
            RoundedCorner.POSITION_BOTTOM_RIGHT, RoundedCorner.POSITION_BOTTOM_LEFT)) {
            insets.setRoundedCorner(position, RoundedCorner(position, radius, radius, radius))
        }
        view.onApplyWindowInsets(insets.build())
        return drawn(view, wide, high)
    }

    /** Every face, upright and on its side, with square corners and round ones. */
    private fun each(check: (drawn: Drawn, of: String) -> Unit) {
        for (face in listOf(Face.LISTENING, Face.THINKING, Face.SPEAKING)) for ((width, height) in listOf(384 to 832, 832 to 384)) {
            for (corner in listOf(0f, 30f)) check(glow(face, width, height, corner), "$face, $width x $height, corners $corner")
        }
    }

    @Test fun `the glow is along all four edges, the bottom too, and is the same on each`() = each { drawn, of ->
        // Clear of the corners, and of the dark patch under the orb.
        val along = 60f
        for ((deep, least) in listOf(1f to 0.45f, 6f to 0.35f, 20f to 0.12f, 40f to 0.03f)) {
            val left = drawn.much(deep, drawn.down / 2)
            assertTrue("$of: $left at $deep", left > least)
            val edges = mapOf("the right" to drawn.much(-deep, drawn.down / 2), "the top" to drawn.much(drawn.across / 2, deep))
            for ((edge, much) in edges) assertEquals("$of: $edge at $deep", left, much, 0.03f)
            // As near to the corner as each other, the bottom is as the top is.
            for (side in listOf(along, -along)) {
                assertTrue("$of: the bottom at $side, $deep", drawn.much(side, -deep) >= drawn.much(side, deep) - 0.03f)
            }
        }
        // All along the bottom, under the orb as well.
        for (across in 1 until drawn.across.toInt() step 8) assertTrue("$of: the bottom at $across", drawn.much(across.toFloat(), -2f) > 0.4f)
    }

    @Test fun `all four corners have it`() = each { drawn, of ->
        // Which is beyond a round one's own edge, and on a phone cut off there.
        val edge = drawn.much(12f, drawn.down / 2)
        for (across in listOf(12f, -12f)) for (down in listOf(12f, -12f)) {
            val much = drawn.much(across, down)
            assertTrue("$of: $much at $across, $down, and $edge beside", much >= edge - 0.02f)
        }
    }

    @Test fun `the middle of the screen is left as it is`() = each { drawn, of ->
        // Beyond where the softest of the glow has faded out, and above the dark patch under the orb.
        val clear = 146
        for (across in clear until drawn.across.toInt() - clear step 6) {
            for (down in clear until drawn.down.toInt() - 290 step 6) {
                assertEquals("$of: at $across, $down", 0, drawn.at(across.toFloat(), down.toFloat()))
            }
        }
        // On its side there is no room above the patch, but beside it.
        if (drawn.across > drawn.down) for (across in 150..220 step 5) {
            assertEquals("$of: at $across", 0, drawn.at(across.toFloat(), drawn.down / 2))
        }
    }

    @Test fun `it is as strong as in the picture, seen through a window as opaque as Android allows`() {
        // By the picture's own shadows, halfway down the left edge: how much of the map is covered so many dp in.
        val pictured = mapOf(
            Face.LISTENING to mapOf(10f to 0.43f, 20f to 0.26f, 40f to 0.10f),
            Face.THINKING to mapOf(10f to 0.25f, 20f to 0.12f, 40f to 0.04f),
            Face.SPEAKING to mapOf(10f to 0.57f, 20f to 0.41f, 40f to 0.20f),
        )
        for ((face, at) in pictured) {
            val drawn = glow(face)
            for ((deep, much) in at) assertEquals("$face at $deep", much, SEEN * drawn.much(deep, drawn.down / 2), 0.035f)
        }
    }

    @Test fun `she listens in purple, thinks in blue and speaks nearly in pink`() {
        fun share(face: Face): Float = glow(face).run { at(6f, down / 2) }.let { Color.red(it) / Color.blue(it).toFloat() }
        val (listens, thinks, speaks) = listOf(share(Face.LISTENING), share(Face.THINKING), share(Face.SPEAKING))
        assertTrue("$thinks, $listens, $speaks", thinks < listens && listens < speaks)
        assertTrue("$thinks", thinks < 0.5f)
        assertTrue("$speaks", speaks > 0.6f)
    }

    @Test fun `the hairline follows a round corner with no gap or step in it`() {
        val corner = 40f
        for (face in listOf(Face.LISTENING, Face.SPEAKING)) {
            val drawn = glow(face, corner = corner)
            // At the edge halfway down there is only the hairline and the soft glow behind it.
            val straight = drawn.much(1f, drawn.down / 2)
            var last: Float? = null
            for (degree in 0..90) {
                val radius = corner - 1
                val across = corner - cos(degree * PI / 180).toFloat() * radius
                val down = corner - sin(degree * PI / 180).toFloat() * radius
                val much = drawn.much(across, down)
                assertTrue("$face at $degree: $much, and $straight beside", much > straight - 0.1f)
                last?.let { assertTrue("$face at $degree: from $it to $much", abs(much - it) < 0.12f) }
                last = much
            }
        }
    }

    @Test fun `the orb is where the picture has it, upright and on its side, and all lit at its middle`() = each { drawn, of ->
        val (middle, down) = drawn.across / 2 to drawn.down - 141
        assertTrue("$of: its middle is ${drawn.much(middle, down)}", drawn.much(middle, down) > 0.95f)
        // As far out as its lobes get at this size there is no more than its glow and the patch.
        for (aside in listOf(-85f, 85f)) assertTrue("$of: at $aside", drawn.much(middle + aside, down) < 0.75f)
    }

    @Test fun `the white of it is in its own window, all of it, with nothing at that window's edge`() {
        val button = OrbButton(context)
        button.face = Face.SPEAKING
        val size = orbPlace(density).width
        val drawn = drawn(button, size, size)
        val middle = drawn.at(drawn.across / 2, drawn.down / 2)
        assertTrue(Integer.toHexString(middle), Color.alpha(middle) > 250 && Color.red(middle) > 235 && Color.blue(middle) > 250)
        for (along in 0 until drawn.across.toInt() step 2) for (edge in listOf(0.5f, -0.5f)) {
            assertEquals(0, drawn.at(along.toFloat(), edge))
            assertEquals(0, drawn.at(edge, along.toFloat()))
        }
    }
}
