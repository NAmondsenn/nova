package nova.phone.screen

import android.app.Activity
import android.app.KeyguardManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.window.OnBackInvokedDispatcher
import nova.phone.NovaApp
import nova.phone.drive.Drive
import nova.phone.drive.Phase

private const val LOCKED = "Big things are locked"

/**
 * What stands under Nova's words on a drive, or null for nothing, the first thing to put right first: that the phone's
 * key waits for his approval, that with no screen lock, unless it is [secure], there can't be one, that big things are
 * locked, or that his car isn't there, so that nothing is listened for. With no link none of the first three is said, as
 * nothing could be done about it. A walk he meant has headphones.
 */
fun underOnDrive(drive: Drive, linked: Boolean, secure: Boolean, car: Boolean, bluetooth: Boolean): Under? =
    driveLine(drive, linked, secure)?.let(Under::Line)

fun driveLine(drive: Drive, linked: Boolean, secure: Boolean): String? {
    val locked = drive.phase.how != null && !drive.big && linked
    return when {
        locked && drive.keyWaits -> "Approve this phone's fingerprint in the notification"
        locked && !secure -> "Set a screen lock to unlock big things"
        locked -> LOCKED
        drive.phase == Phase.WALK && !drive.headset -> "Your car isn't connected yet"
        else -> null
    }
}

/**
 * The screen of a drive, which stays lit but for a stop in it: how it stands, a way to end it and one to unlock big
 * things. It is there from the start of the drive to its end, and then gives way to the app's first screen.
 */
class DriveActivity : Activity() {
    private val nova get() = application as NovaApp
    private val switchboard get() = nova.switchboard
    private lateinit var stage: Stage

    // One of its own, so that the same is taken away as was added.
    private val redraw = { runOnUiThread { draw() } }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        stage = Stage(this, driving = true)
        // The microphone was allowed before the drive began, and Android ends an app it is taken from.
        stage.orb.setOnClickListener { switchboard.tap {} }
        stage.big.setOnClickListener { switchboard.drive.end() }
        stage.access.setOnClickListener { switchboard.drive.unlock() }
        setContentView(stage)
        // Out of the app, as there is no other screen to go back to while the drive is on.
        onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT) { moveTaskToBack(true) }
    }

    override fun onStart() {
        super.onStart()
        switchboard.onLook = redraw
        nova.onDrive += redraw
        draw()
    }

    override fun onStop() {
        super.onStop()
        nova.onDrive -= redraw
        // Another screen of the app has started before this one stops, and may have put its own there.
        if (switchboard.onLook === redraw) switchboard.onLook = {}
    }

    private fun draw() {
        if (isFinishing) return
        val drive = switchboard.drive
        if (!drive.on) {
            // The first screen is under this one, unless the app was swiped away meanwhile and this opened from the notification.
            if (isTaskRoot) startActivity(Intent(this, MainActivity::class.java))
            finish()
            return
        }
        stage.keepScreenOn = drive.phase.how != null
        val line = driveLine(drive, switchboard.linked, getSystemService(KeyguardManager::class.java).isDeviceSecure)
        stage.show(switchboard.look, under = line?.let(Under::Line))
    }
}

/** What opens it: the one which is there, if there is one, wherever that is among the app's screens. */
fun driveScreen(context: Context): Intent = Intent(context, DriveActivity::class.java)
    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)

/** The same from the drive's notification. */
fun showDrive(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    driveScreen(context).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
