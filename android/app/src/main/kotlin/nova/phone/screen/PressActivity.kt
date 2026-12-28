package nova.phone.screen

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.os.Bundle
import nova.phone.NovaApp
import nova.phone.walk.Press
import nova.phone.walk.pressFor

/**
 * What Android opens for a press on the user's headphones, over the lock screen too, if he has chosen Nova for that. It
 * passes the press on and is gone before there is anything to see. It has no microphone of its own: the drive's service
 * is there already, which Android lets hear with the phone locked.
 */
class PressActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Made anew it is the same press, as when the phone is turned in that very moment.
        if (savedInstanceState == null) pressed()
        finish()
    }

    private fun pressed() {
        val switchboard = (application as NovaApp).switchboard
        when (pressFor(switchboard.drive.phase, getSystemService(KeyguardManager::class.java).isKeyguardLocked)) {
            Press.TALK -> switchboard.pressed()
            Press.OPEN -> startActivity(Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            Press.NOTHING -> {}
        }
    }
}
