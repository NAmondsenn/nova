package nova.phone.screen

import android.app.Activity
import android.app.AlertDialog
import android.app.Application
import android.content.DialogInterface.BUTTON_NEGATIVE
import android.content.DialogInterface.BUTTON_POSITIVE
import android.os.Looper
import android.widget.TextView
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** What the box says. */
internal fun AlertDialog.words() = findViewById<TextView>(android.R.id.message).text.toString()

/** The question for the glow over his map, as he first starts hands-free. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class AskOfGlowTest {
    // What came of it, in that order.
    private val came = mutableListOf<String>()

    private fun ask(page: Boolean = true): AlertDialog {
        val screen = Robolectric.buildActivity(Activity::class.java).setup().get()
        return askOfGlow(screen, answered = { came += "answered" }, lead = {
            came += "led"
            page
        }, goOn = { came += "goes on" }).also { settle() }
    }

    private fun settle() = shadowOf(Looper.getMainLooper()).idle()

    private fun AlertDialog.press(button: Int) {
        getButton(button).performClick()
        settle()
    }

    @Test fun `with Not now the drive goes on, and only once that is kept, or it would ask again`() {
        ask().press(BUTTON_NEGATIVE)
        assertEquals(listOf("answered", "goes on"), came)
    }

    @Test fun `with Open settings Android's page opens, and the drive waits for his next press`() {
        ask().press(BUTTON_POSITIVE)
        assertEquals(listOf("answered", "led"), came)
    }

    @Test fun `on a phone without that page the drive goes on`() {
        ask(page = false).press(BUTTON_POSITIVE)
        assertEquals(listOf("answered", "led", "goes on"), came)
    }

    @Test fun `it says where to go if Android's switch is grey`() {
        assertTrue(ask().words().contains("Allow restricted settings"))
    }

    @Test fun `one which went away unanswered, as with the screen, is asked again`() {
        ask().dismiss()
        settle()
        assertEquals(emptyList<String>(), came)
    }
}
