package nova.phone.screen

import android.app.Application
import android.view.View
import android.view.View.MeasureSpec
import android.view.ViewGroup
import android.widget.Button
import android.widget.TextView
import nova.phone.Look
import nova.phone.talk.Face
import org.junit.Assert.assertEquals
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

    @Test fun `word of a newer app is at the bottom, clear of Nova's words`() = each { width, height, of ->
        val stage = Stage(context)
        stage.show(Look(Face.IDLE, "Tap to talk", newer = "https://github.com/"), first = false)
        stage.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
        stage.layout(0, 0, width, height)
        whole(stage.newer, of)
        val words = stage.all().filterIsInstance<TextView>().single { it.text.toString() == "Tap to talk" }
        assertTrue("$of: ${stage.newer.top} is under ${words.bottom}", stage.newer.top >= words.bottom + 20 * density)
        assertTrue("$of: ${stage.newer.bottom} of $height", stage.newer.bottom <= height - 20 * density)
        assertEquals("$of: in the middle", width / 2f, (stage.newer.left + stage.newer.right) / 2f, 2f)
    }

    private fun ViewGroup.all(): List<View> = (0 until childCount).map(::getChildAt)
}
