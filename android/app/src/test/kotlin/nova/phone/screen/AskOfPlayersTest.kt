package nova.phone.screen

import android.app.Activity
import android.app.AlertDialog
import android.app.Application
import android.content.DialogInterface.BUTTON_NEGATIVE
import android.content.DialogInterface.BUTTON_POSITIVE
import android.os.Looper
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** The question for seeing what plays, the first time music on the phone is spoken of. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class AskOfPlayersTest {
    private val came = mutableListOf<String>()

    private fun settle() = shadowOf(Looper.getMainLooper()).idle()

    private fun ask(): AlertDialog {
        val screen = Robolectric.buildActivity(Activity::class.java).setup().get()
        return askOfPlayers(screen, notNow = { came += "not now" }, lead = { came += "led" }).also { settle() }
    }

    private fun AlertDialog.press(button: Int) {
        getButton(button).performClick()
        settle()
    }

    @Test fun `only Not now is an answer for good, as Android's switch may be locked at first`() {
        ask().press(BUTTON_POSITIVE)
        assertEquals(listOf("led"), came)
        came.clear()
        ask().press(BUTTON_NEGATIVE)
        assertEquals(listOf("not now"), came)
    }

    @Test fun `it says where to go if Android's switch is grey`() {
        assertTrue(ask().words().contains("Allow restricted settings"))
    }

    @Test fun `it comes once each time the app is opened, and not as he is back from Android's page`() {
        val once = OnceAnOpening()
        once.asked = true
        once.led()
        // To Android's page and back, and then on to something else.
        once.left()
        assertTrue(once.asked)
        once.left()
        assertFalse(once.asked)
    }
}
