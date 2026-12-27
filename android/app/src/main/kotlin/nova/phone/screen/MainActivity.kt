package nova.phone.screen

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast
import nova.phone.Added
import nova.phone.NovaApp
import nova.phone.link.fullName
import nova.phone.onGitHub
import kotlin.concurrent.thread

/** Under which the app keeps the install it last led to Android's switch after. */
private const val LED = "led"

/**
 * Whether to open Android's page with the switch which lets what rings light the screen up, unless it is [on].
 * Android turns it off with each install from a file, an update too, so the user is taken there once after
 * each: [installed] is when the last was, and [led] the one after which that was last done. It waits for a
 * time when the app is [quiet].
 */
fun leadsToLight(on: Boolean, quiet: Boolean, installed: Long, led: Long) = !on && quiet && installed != led

enum class Next { ASK, REFUSED, ALLOW, PICK_CAR, START }

fun nextFor(microphone: Boolean, bluetooth: Boolean, notifications: Boolean, car: Boolean, asked: Boolean, answered: Boolean) = Next.REFUSED

/**
 * The app's first screen, which shows what the switchboard says and passes on the taps. [Stage] has its look.
 * Until the phone has been added it asks where Nova is instead, and opens the settings page there, which can
 * add it.
 */
class MainActivity : Activity() {
    private val switchboard get() = (application as NovaApp).switchboard
    private lateinit var stage: Stage

    // One of its own, so that it can tell whether the switchboard still has it.
    private val redraw = { runOnUiThread { draw() } }

    // Whether to ask where Nova is though the phone has been added, as its account can't be read. That is over
    // once the screen is next opened, by when it may have been.
    private var asking = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        stage = Stage(this)
        stage.orb.setOnClickListener { switchboard.tap { refused -> runOnUiThread { ask(refused) } } }
        // The browser downloads it, for the user to install.
        stage.newer.setOnClickListener { switchboard.look.newer?.takeIf(::onGitHub)?.let { openOutside(this, it) } }
        stage.gear.setOnClickListener { openSettings() }
        stage.welcome.onConnect = ::connect
        setContentView(stage)
    }

    override fun onStart() {
        super.onStart()
        switchboard.onLook = redraw
        asking = false
        draw()
        leadToLight()
    }

    override fun onStop() {
        super.onStop()
        // Another screen of the app has started before this one stops, and may have put its own there.
        if (switchboard.onLook === redraw) switchboard.onLook = {}
    }

    private fun draw() = stage.show(switchboard.look, first = asking || switchboard.added == Added.NO)

    private fun openSettings() {
        val address = switchboard.address?.let(::pageAddress)
        if (address != null) {
            startActivity(settingsAt(this, address))
        } else {
            asking = true
            draw()
        }
    }

    /**
     * Opens the settings page of the brain which goes by [name], such as "nova", or at the page's own
     * [typed] address, if there is one.
     */
    private fun connect(name: String, typed: String) {
        val called = machineName(typed.ifBlank { name })
        val known = pageAddress(called)
        when {
            known != null -> looked(known)
            typed.isNotBlank() -> stage.welcome.wrongAddress()
            called.isEmpty() -> stage.welcome.noName()
            else -> {
                stage.welcome.looking()
                thread(name = "look") {
                    val found = fullName(this, called)?.let(::pageAddress)
                    runOnUiThread { if (!isDestroyed) looked(found) }
                }
            }
        }
    }

    private fun looked(found: String?) {
        if (found == null) stage.welcome.notFound() else {
            stage.welcome.found()
            startActivity(settingsAt(this, found))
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
        if (answer < 0) return
        if (grantResults[answer] == PackageManager.PERMISSION_GRANTED) leadToLight() else switchboard.refused()
    }

    /** Opens Android's page with the switch for a ring's screen, if [leadsToLight]. */
    private fun leadToLight() {
        val notifications = getSystemService(NotificationManager::class.java)
        // Until the microphone is allowed, that is all there is to ask for. With no notifications the switch does
        // nothing, as it is one of them which lights the screen up.
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return
        if (!notifications.areNotificationsEnabled()) return
        val installed = packageManager.getPackageInfo(packageName, 0).lastUpdateTime
        val kept = getPreferences(MODE_PRIVATE)
        // Whoever opens the app to stop a ring, or in the middle of a talk, is taken there another time.
        if (!leadsToLight(notifications.canUseFullScreenIntent(), switchboard.quiet, installed, kept.getLong(LED, 0))) return
        kept.edit().putLong(LED, installed).apply()
        try {
            startActivity(Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.fromParts("package", packageName, null)))
            // Over that page, which doesn't say why it is there.
            Toast.makeText(this, "Switch this on so timers can light the screen", Toast.LENGTH_LONG).show()
        } catch (e: ActivityNotFoundException) {
            // A phone needn't have the page. What rings has its notification all the same.
        } catch (e: SecurityException) {
            // Or its maker may keep the page to its own settings.
        }
    }
}

/** What opens the app from a notification: the screen which is there, if there is one. */
fun showApp(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
    PendingIntent.FLAG_IMMUTABLE)
