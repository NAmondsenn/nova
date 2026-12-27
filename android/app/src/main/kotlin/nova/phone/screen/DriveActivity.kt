package nova.phone.screen

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.window.OnBackInvokedDispatcher
import nova.phone.NovaApp
import nova.phone.drive.Drive

/**
 * What stands under Nova's words on a drive, or null for nothing: that big things are locked, or that the phone's key
 * waits for his approval. With no link neither is said, as nothing could be done about it.
 */
fun driveLine(drive: Drive, linked: Boolean, secure: Boolean): String? = when {
    drive.phase.how == null || drive.big || !linked -> null
    drive.keyWaits -> "Approve this phone's fingerprint in the notification"
    else -> "Big things are locked"
}

/**
 * The screen of a drive, which stays lit: how it stands, a way to end it and one to unlock big things. It is there
 * from the start of the drive to its end, and then gives way to the app's first screen.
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
        stage.keepScreenOn = true
        // The microphone was allowed before the drive began, and Android ends an app it is taken from.
        stage.orb.setOnClickListener { switchboard.tap {} }
        stage.big.setOnClickListener { switchboard.drive.end() }
        stage.unlock.setOnClickListener { switchboard.drive.unlock() }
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
        val line = driveLine(drive, switchboard.linked, secure = true)
        stage.show(switchboard.look, line = line, unlock = line != null && !drive.keyWaits)
    }
}

/** What opens it from the drive's notification: the one which is there, if there is one. */
fun showDrive(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    Intent(context, DriveActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
