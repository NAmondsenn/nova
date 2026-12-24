package nova.phone.screen

import android.Manifest
import android.app.Activity
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import nova.phone.NovaApp

/** The app's one screen, which shows what the switchboard says and passes on the taps. [Stage] has its look. */
class MainActivity : Activity() {
    private val switchboard get() = (application as NovaApp).switchboard
    private lateinit var stage: Stage

    // One of its own, so that it can tell whether the switchboard still has it.
    private val redraw = { runOnUiThread { draw() } }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        stage = Stage(this)
        stage.orb.setOnClickListener { switchboard.tap { refused -> runOnUiThread { ask(refused) } } }
        stage.newer.setOnClickListener { switchboard.look.newer?.let(::fetch) }
        setContentView(stage)
    }

    override fun onStart() {
        super.onStart()
        switchboard.onLook = redraw
        draw()
    }

    override fun onStop() {
        super.onStop()
        // Another screen of the app has started before this one stops, and may have put its own there.
        if (switchboard.onLook === redraw) switchboard.onLook = {}
    }

    private fun draw() = stage.show(switchboard.look)

    /** Opens a newer app's address in the browser, which downloads it for the user to install. */
    private fun fetch(address: String) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(address)))
        } catch (e: ActivityNotFoundException) {
            // A phone with no browser has nothing to fetch it with, and the settings page has the same link.
        }
    }

    /** Asks for the microphone, or once the user has said no opens Android's page for the app, which has its permissions. */
    private fun ask(refused: Boolean) {
        if (refused) {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
            return
        }
        // The other two are for telling headphones from a car, and for showing what rings with its Stop.
        // Nothing here waits for them.
        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO, Manifest.permission.BLUETOOTH_CONNECT,
            Manifest.permission.POST_NOTIFICATIONS), 0)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        // There is no answer if the user was interrupted, and the next tap asks again. Allowed, it takes
        // another tap as well: the three questions take a while, and nobody expects to be heard by then.
        val answer = permissions.indexOf(Manifest.permission.RECORD_AUDIO)
        if (answer >= 0 && grantResults[answer] != PackageManager.PERMISSION_GRANTED) switchboard.refused()
    }
}

/** What opens the app from a notification: the screen which is there, if there is one. */
fun showApp(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
    PendingIntent.FLAG_IMMUTABLE)
