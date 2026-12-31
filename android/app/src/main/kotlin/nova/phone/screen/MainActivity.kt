package nova.phone.screen

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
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
import nova.phone.drive.bluetoothOn
import nova.phone.journeys.PLACE_PERMISSIONS
import nova.phone.link.fullName
import nova.phone.music.playerAccess
import nova.phone.music.seesPlayers
import nova.phone.onGitHub
import kotlin.concurrent.thread

/** Under which the app keeps the install it last led to Android's switch after. */
private const val LED = "led"

/** Under which it keeps that it has led to the one for appearing on top, which it does once. */
private const val LED_TO_TOP = "led to top"

/**
 * Whether to open Android's page with the switch which lets what rings light the screen up, unless it is [on].
 * Android turns it off with each install from a file, an update too, so the user is taken there once after
 * each: [installed] is when the last was, and [led] the one after which that was last done. It waits for a
 * time when the app is [quiet].
 */
fun leadsToLight(on: Boolean, quiet: Boolean, installed: Long, led: Long) = !on && quiet && installed != led

/**
 * Whether to open Android's page with the switch for appearing on top, which Nova [wants] since a map app had to be left in
 * a notification: once, unless it is [on], and at a time when the app is [quiet], so never on a drive. Nor with his [car]
 * connected, as he may have opened the app to begin one.
 */
fun leadsToTop(wants: Boolean, on: Boolean, quiet: Boolean, led: Boolean, car: Boolean) = wants && !on && quiet && !led && !car

/** What to do about a switch of Android's which it locks for an app installed from a file. */
private const val IF_GREY = "Is the switch grey? In the phone's Settings, open Apps, then Nova. Press the three dots at the top, " +
    "then \"Allow restricted settings\"."

/** Under which it keeps that the user has said "Not now" to Nova's question about the music on the phone, which is asked until then. */
private const val ASKED_OF_PLAYERS = "asked of players"

/**
 * Whether to ask the user to let Nova see what plays on the phone, which she [wants] since music there was spoken of: until
 * he has [answered], unless he lets her already and it is [on]. The rest is as [leadsToTop] has it.
 */
fun asksForPlayers(wants: Boolean, on: Boolean, quiet: Boolean, answered: Boolean, car: Boolean) = wants && !on && quiet && !answered && !car

/**
 * Keeps a question to once each time the app is opened. To go to the page of Android's which it [led] to and come back isn't
 * to open the app anew.
 */
class OnceAnOpening {
    var asked = false

    // Whether he is on that page, which has the app go out of sight as well.
    private var away = false

    fun led() {
        away = true
    }

    /** The app is no longer seen. */
    fun left() {
        if (!away) asked = false
        away = false
    }
}

/**
 * Shows that question. [notNow] keeps that he doesn't want to be asked, and [lead] opens Android's page.
 */
internal fun askOfPlayers(context: Context, notNow: () -> Unit, lead: () -> Unit): AlertDialog =
    AlertDialog.Builder(context).setTitle("Let Nova see what's playing?")
        .setMessage("Then she can move your music to and from this phone. Android calls it notification access. " +
            "Nova reads none of your notifications.\n\n$IF_GREY")
        // That is no answer yet: for an app installed from a file Android's switch is locked at first.
        .setPositiveButton("Open settings") { _, _ -> lead() }
        .setNegativeButton("Not now") { _, _ -> notNow() }
        .show()

/** Under which it keeps that the user has answered whether Nova may appear on top for the glow, which is asked until then. */
private const val ASKED_FOR_GLOW = "asked for glow"

/**
 * Whether to ask the user to let Nova appear on top as he starts hands-free, for the glow over his map: until he has
 * [answered], unless it is [on]. Not with his [car] connected, as he may be about to drive off, and is asked another time.
 */
fun asksForGlow(on: Boolean, answered: Boolean, car: Boolean) = !on && !answered && !car

/**
 * Shows that question. [answered] keeps that he has answered it, [lead] opens Android's page or says that there is none,
 * and [goOn] goes on with the drive.
 */
internal fun askOfGlow(context: Context, answered: () -> Unit, lead: () -> Boolean, goOn: () -> Unit): AlertDialog {
    return AlertDialog.Builder(context).setTitle("Let Nova show over your map?")
        .setMessage("A glow round the screen then shows when she listens, thinks or speaks, whichever app you're in. " +
            "Android calls it appearing on top.\n\n$IF_GREY")
        // First of all, as the drive which goes on would ask again.
        .setPositiveButton("Open settings") { _, _ ->
            answered()
            if (!lead()) goOn()
        }
        .setNegativeButton("Not now") { _, _ ->
            answered()
            goOn()
        }
        .show()
}

/** What pressing "Hands-free mode" comes to. */
enum class Next {
    /** Android is to ask for what isn't allowed yet. */
    ASK,

    /** The user has just said no, which is said on the screen. */
    REFUSED,

    /** He said no before, and Android may not ask again: its page for the app has the permissions. */
    ALLOW,

    /** He has yet to pick his car. */
    PICK_CAR,

    /** Nor could he, as with Bluetooth off there is nothing to pick it from. */
    TURN_ON,
    START,
}

/**
 * That, where [microphone], [bluetooth] and [notifications] are allowed or not, he has picked a [car] or not, and
 * Bluetooth is [on] or off.
 * [asked] is whether Android has asked since the screen was opened, and [answered] whether this is straight after that.
 *
 * A drive does without the notification, so that is only asked for once. It can't do without the other two: with no
 * Bluetooth the car can't be known, and every drive would quietly be a walk.
 */
fun nextFor(microphone: Boolean, bluetooth: Boolean, notifications: Boolean, car: Boolean, on: Boolean, asked: Boolean, answered: Boolean) = when {
    !microphone || !bluetooth -> if (answered) Next.REFUSED else if (asked) Next.ALLOW else Next.ASK
    !notifications && !asked -> Next.ASK
    !car -> if (on) Next.PICK_CAR else Next.TURN_ON
    else -> Next.START
}

/**
 * What stands under Nova's words on the first screen, or null for nothing: that Bluetooth is [refused], that it is
 * [off] and he has yet to pick his car from what it knows, that he was sent to [pick] that and hasn't, or that
 * Android wouldn't have the last drive, which [failed] to start.
 */
fun firstLine(refused: Boolean, off: Boolean, pick: Boolean, failed: Boolean): String? = when {
    refused -> "Allow nearby devices so Nova knows your car"
    off -> "Turn on Bluetooth"
    pick -> "Pick your car in Settings first"
    failed -> "Couldn't start. Try again."
    else -> null
}

// What the four questions for permissions are known by: a tap's, that of "Hands-free mode", a journey's and a call's.
private const val FOR_TAP = 0
private const val FOR_DRIVE = 1
private const val FOR_PLACE = 2
private const val FOR_CALLS = 3

/**
 * The app's first screen, which shows what the switchboard says and passes on the taps. [Stage] has its look.
 * Until the phone has been added it asks where Nova is instead, and opens the settings page there, which can
 * add it. While there is a drive it gives way to that one's screen.
 */
class MainActivity : Activity() {
    private val nova get() = application as NovaApp
    private val switchboard get() = nova.switchboard
    private lateinit var stage: Stage

    // One of its own, so that it can tell whether the switchboard still has it.
    private val redraw = { runOnUiThread { draw() } }

    // Whether to ask where Nova is though the phone has been added, as its account can't be read. That is over
    // once the screen is next opened, by when it may have been.
    private var asking = false

    // Whether Android has asked for what a drive needs, whether it is to be gone on with once this screen is in front
    // again, and whether he was told to turn Bluetooth on or sent to pick his car.
    private var asked = false
    private var answered = false
    private var toldOfBluetooth = false
    private var sentForCar = false

    // The question about the music, or for the glow, while it is there.
    private var question: AlertDialog? = null
    private val playersOnce = OnceAnOpening()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        stage = Stage(this)
        stage.orb.setOnClickListener { switchboard.tap { refused -> runOnUiThread { ask(refused) } } }
        // The browser downloads it, for the user to install.
        stage.newer.setOnClickListener { switchboard.look.newer?.takeIf(::onGitHub)?.let { openOutside(this, it) } }
        stage.gear.setOnClickListener { openSettings() }
        stage.big.setOnClickListener { startDriving(answered = false) }
        stage.welcome.onConnect = ::connect
        setContentView(stage)
    }

    override fun onStart() {
        super.onStart()
        switchboard.onLook = redraw
        // For the car, which he may have picked by now.
        nova.onDrive += redraw
        // He may have allowed Bluetooth on Android's own page.
        nova.cars.changed()
        // And the same of what plays.
        nova.lookAtPlayers()
        asking = false
        draw()
        if (switchboard.drive.on) openDrive() else if (!leadToLight() && !leadToTop() && asksForPlayers(nova.wantsPlayers,
                seesPlayers(this), switchboard.quiet, answeredOfPlayers || playersOnce.asked, nova.carConnected)) askForPlayers()
    }

    override fun onResume() {
        super.onResume()
        // Only now, as Android gives the answers just before, and a drive is started with the app in front.
        if (answered) {
            answered = false
            startDriving(answered = true)
        }
    }

    override fun onStop() {
        super.onStop()
        nova.onDrive -= redraw
        // It isn't to be there over a drive, and is asked again if he hasn't answered it.
        question?.dismiss()
        question = null
        playersOnce.left()
        // Another screen of the app has started before this one stops, and may have put its own there.
        if (switchboard.onLook === redraw) switchboard.onLook = {}
    }

    private fun draw() = stage.show(switchboard.look, first = asking || switchboard.added == Added.NO, under = firstLine(
        refused = asked && !allowed(Manifest.permission.BLUETOOTH_CONNECT),
        off = toldOfBluetooth && !bluetoothOn(this) && !nova.cars.any(), pick = sentForCar && !nova.cars.any(),
        failed = nova.driveRefused)?.let(Under::Line))

    private fun allowed(permission: String) = checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    /** Goes on with a drive as far as it can, which with nothing missing is its start. */
    private fun startDriving(answered: Boolean) {
        val next = nextFor(allowed(Manifest.permission.RECORD_AUDIO), allowed(Manifest.permission.BLUETOOTH_CONNECT),
            allowed(Manifest.permission.POST_NOTIFICATIONS), nova.cars.any(), bluetoothOn(this), asked, answered)
        when (next) {
            Next.ASK -> askForAll(FOR_DRIVE)
            Next.REFUSED -> {
                if (!allowed(Manifest.permission.RECORD_AUDIO)) switchboard.refused()
                draw()
            }
            Next.ALLOW -> openPermissions()
            Next.TURN_ON -> {
                toldOfBluetooth = true
                draw()
            }
            Next.PICK_CAR -> {
                sentForCar = true
                draw()
                openSettings()
            }
            Next.START -> if (asksForGlow(Settings.canDrawOverlays(this), getPreferences(MODE_PRIVATE).getBoolean(ASKED_FOR_GLOW, false),
                    nova.carConnected)) askForGlow() else if (nova.startDrive()) openDrive() else draw()
        }
    }

    /**
     * Asks to appear on top, with why, and goes on with the drive if he would rather not. From Android's page he comes back
     * to the button: he may be away for any time, and a drive which then began by itself would open the microphone.
     */
    private fun askForGlow() {
        question = askOfGlow(this, answered = { getPreferences(MODE_PRIVATE).edit().putBoolean(ASKED_FOR_GLOW, true).apply() },
            lead = { lead(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, "Pick Nova and switch this on. Then go back and press Hands-free mode.") },
            goOn = { startDriving(answered = false) }).apply { setOnDismissListener { question = null } }
    }

    private fun openDrive() = startActivity(driveScreen(this))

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
        // Of the other two nothing is waited for here.
        if (refused) openPermissions() else askForAll(FOR_TAP)
    }

    private fun openPermissions() =
        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))

    /**
     * Asks for the microphone, for Bluetooth, which tells headphones from a car and knows the user's own, and for
     * the notifications which show a drive and what rings, with a way to stop them. Android asks for no more than is missing.
     */
    private fun askForAll(what: Int) = requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO,
        Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.POST_NOTIFICATIONS), what)

    /** Asks for where the phone is, as a journey needs it. */
    fun askForPlace() = runOnUiThread { if (!isFinishing) requestPermissions(PLACE_PERMISSIONS, FOR_PLACE) }

    /** Asks to call by itself, as the first number is to be. */
    fun askForCalls() = runOnUiThread { if (!isFinishing) requestPermissions(arrayOf(Manifest.permission.CALL_PHONE), FOR_CALLS) }

    private val answeredOfPlayers get() = getPreferences(MODE_PRIVATE).getBoolean(ASKED_OF_PLAYERS, false)

    /**
     * Asks the user to let Nova see what plays on the phone, which Android has on a page of its own, and says why first: that
     * page speaks of notifications. After "Not now" he isn't asked again, and else once each time he opens the app.
     */
    fun askForPlayers() = runOnUiThread {
        // A drive may have begun since it was wanted.
        if (isFinishing || switchboard.drive.on || question != null || answeredOfPlayers || playersOnce.asked || seesPlayers(this))
            return@runOnUiThread
        playersOnce.asked = true
        question = askOfPlayers(this, notNow = { getPreferences(MODE_PRIVATE).edit().putBoolean(ASKED_OF_PLAYERS, true).apply() },
            lead = ::openPlayers).apply { setOnDismissListener { question = null } }
    }

    /** Opens Nova's own page of Android's notification access or, on a phone without that, the list of all apps with it. */
    private fun openPlayers() {
        val own = Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
            .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, playerAccess(this).flattenToString())
        for (page in listOf(own, Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))) if (opened(page)) return playersOnce.led()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        if (requestCode == FOR_PLACE) {
            // There is no answer either if he was interrupted, and the journey is worked out without.
            if (permissions.isNotEmpty()) nova.placeAnswered()
            return
        }
        if (requestCode == FOR_CALLS) {
            // The same, and then nothing is called.
            if (permissions.isNotEmpty()) nova.callsAnswered()
            return
        }
        // There is no answer if the user was interrupted, and the next tap asks again. Allowed, it takes
        // another tap as well: the three questions take a while, and nobody expects to be heard by then.
        val answer = permissions.indexOf(Manifest.permission.RECORD_AUDIO)
        if (answer < 0) return
        // The brain is given the list to pick a car from as soon as it can be seen.
        nova.cars.changed()
        if (requestCode == FOR_DRIVE) {
            asked = true
            answered = true
            return
        }
        if (grantResults[answer] == PackageManager.PERMISSION_GRANTED) leadToLight() else switchboard.refused()
    }

    /** Opens Android's page with the switch for a ring's screen, if [leadsToLight], and says whether it did. */
    private fun leadToLight(): Boolean {
        val notifications = getSystemService(NotificationManager::class.java)
        // Until the microphone is allowed, that is all there is to ask for. With no notifications the switch does
        // nothing, as it is one of them which lights the screen up.
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return false
        if (!notifications.areNotificationsEnabled()) return false
        val installed = packageManager.getPackageInfo(packageName, 0).lastUpdateTime
        val kept = getPreferences(MODE_PRIVATE)
        // Whoever opens the app to stop a ring, or in the middle of a talk, is taken there another time.
        if (!leadsToLight(notifications.canUseFullScreenIntent(), switchboard.quiet, installed, kept.getLong(LED, 0))) return false
        kept.edit().putLong(LED, installed).apply()
        return lead(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, "Switch this on so timers can light the screen")
    }

    /** Opens Android's page with the switch for appearing on top, if [leadsToTop], and says whether it did. */
    private fun leadToTop(): Boolean {
        val kept = getPreferences(MODE_PRIVATE)
        if (!leadsToTop(nova.wantsTop, Settings.canDrawOverlays(this), switchboard.quiet, kept.getBoolean(LED_TO_TOP, false),
                nova.carConnected)) return false
        kept.edit().putBoolean(LED_TO_TOP, true).apply()
        // Android opens the list of all apps, so Nova has to be found there.
        return lead(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, "Pick Nova and switch this on so it can open Waze or Maps for you")
    }

    /** Opens one of Android's pages for the app, and says there [why]. False if it can't be. */
    private fun lead(page: String, why: String): Boolean {
        if (!opened(Intent(page, Uri.fromParts("package", packageName, null)))) return false
        // Over that page, which doesn't say why it is there.
        Toast.makeText(this, why, Toast.LENGTH_LONG).show()
        return true
    }

    private fun opened(page: Intent): Boolean = try {
        startActivity(page)
        true
    } catch (e: ActivityNotFoundException) {
        // A phone needn't have the page. There is a notification all the same.
        false
    } catch (e: SecurityException) {
        // Or its maker may keep the page to its own settings.
        false
    }
}

/** What opens the app from outside it: the screen which is there, if there is one. */
fun appScreen(context: Context): Intent = Intent(context, MainActivity::class.java)
    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

/** The same from a notification. */
fun showApp(context: Context): PendingIntent = PendingIntent.getActivity(context, 0, appScreen(context), PendingIntent.FLAG_IMMUTABLE)
