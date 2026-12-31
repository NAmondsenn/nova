package nova.phone.music

import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.service.notification.NotificationListenerService
import android.view.KeyEvent

/** What Symfonium's own documentation has other apps tell it by. */
private const val API = "app.symfonium.api."
private val RECEIVER = ComponentName(SYMFONIUM, "app.symfonium.remote.api.ApiReceiver")

/**
 * The numbers Symfonium may know the user's server by, which only it shows. What it does with one it has no server for its
 * documentation doesn't say, and when it was tried nothing was seen to come of it.
 */
private val SERVERS = 1..5

/** The longest the phone is kept from sleeping while a playlist begins, in milliseconds. */
private const val AWAKE = GIVE_UP + 3000

/**
 * What Android's notification access is given to, as it lets only an app with that see what plays. It reads no notification:
 * the manifest has Android neither start this nor give it any kind of them, and there is nothing in it which would take one.
 */
class PlayerAccess : NotificationListenerService()

/** Which one of the app's it is, for Android's page with its switch. */
fun playerAccess(context: Context) = ComponentName(context, PlayerAccess::class.java)

/** Whether the user has given it. */
fun seesPlayers(context: Context) =
    context.getSystemService(NotificationManager::class.java).isNotificationListenerAccessGranted(playerAccess(context))

/** Where a session is by now, as it only says so at a change, with the time of that and how fast it goes on. */
internal fun placeOf(state: PlaybackState?, now: Long): Long {
    if (state == null || state.position < 0) return 0
    if (state.state != PlaybackState.STATE_PLAYING || state.lastPositionUpdateTime <= 0) return state.position
    return state.position + ((now - state.lastPositionUpdateTime).coerceAtLeast(0) * state.playbackSpeed).toLong()
}

/** For how long a session has been paused, by when it last said where it is, or null if it isn't or that isn't known. */
internal fun pausedFor(state: PlaybackState?, now: Long): Long? =
    if (state == null || stateOf(state) != State.PAUSED || state.lastPositionUpdateTime <= 0) null
    else (now - state.lastPositionUpdateTime).coerceAtLeast(0)

/** What a session's state comes to. */
internal fun stateOf(state: PlaybackState?): State = when (state?.state) {
    PlaybackState.STATE_PLAYING, PlaybackState.STATE_FAST_FORWARDING, PlaybackState.STATE_REWINDING -> State.PLAYING
    PlaybackState.STATE_BUFFERING, PlaybackState.STATE_CONNECTING, PlaybackState.STATE_SKIPPING_TO_NEXT,
    PlaybackState.STATE_SKIPPING_TO_PREVIOUS, PlaybackState.STATE_SKIPPING_TO_QUEUE_ITEM -> State.WAITING
    else -> State.PAUSED
}

/** Of each app the one session which counts, as it may have several: the one which plays, or else its first. */
internal fun <T> oneEach(all: List<T>, app: (T) -> String, plays: (T) -> Boolean): List<T> =
    all.groupBy(app).values.map { own -> own.firstOrNull(plays) ?: own.first() }

/** Whether what a session plays comes from the phone, by Android's [kind] for that, and not from a television, say, it was sent to. */
internal fun playsHere(kind: Int?) = kind != MediaController.PlaybackInfo.PLAYBACK_TYPE_REMOTE

/** Android's own. */
class PhonePlayers(private val context: Context) : Players {
    private val sessions = context.getSystemService(MediaSessionManager::class.java)
    private val audio = context.getSystemService(AudioManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private val awake = context.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nova:music")
        .apply { setReferenceCounted(false) }

    @Volatile override var onChanged: () -> Unit = {}

    @Volatile private var watching = false
    private val listener = MediaSessionManager.OnActiveSessionsChangedListener { now ->
        follow(now.orEmpty())
        // An empty list may also be the last word there is, as the access was taken back.
        onChanged()
    }

    // The sessions which are followed, by whichever thread says that there are others.
    private val followed = mutableListOf<MediaController>()
    private val changes = object : MediaController.Callback() {
        override fun onPlaybackStateChanged(state: PlaybackState?) = onChanged()
        override fun onMetadataChanged(metadata: MediaMetadata?) = onChanged()
        override fun onSessionDestroyed() = onChanged()
    }

    override val access get() = seesPlayers(context)

    // Which the manifest says the app asks of, as Android doesn't tell of others.
    override val symfonium get() = try {
        context.packageManager.getApplicationInfo(SYMFONIUM, 0).enabled
    } catch (e: PackageManager.NameNotFoundException) {
        false
    }

    override val buttonsGoTo get() = allowed("") { sessions.mediaKeyEventSessionPackageName }

    /** What Android says, or [otherwise] if the access was taken back since it was looked at. */
    private fun <T> allowed(otherwise: T, look: () -> T): T = try {
        look()
    } catch (e: SecurityException) {
        otherwise
    }

    override fun watch(on: Boolean) {
        // Afresh each time, as Android lets go of it when the access is taken back, and doesn't say when it is given.
        if (watching) sessions.removeOnActiveSessionsChangedListener(listener)
        watching = on && allowed(false) {
            sessions.addOnActiveSessionsChangedListener(listener, playerAccess(context), main)
            true
        }
        follow(if (watching) controllers() else emptyList())
    }

    private fun follow(now: List<MediaController>) = synchronized(followed) {
        for (each in followed) each.unregisterCallback(changes)
        followed.clear()
        // What was on its way as it was no longer watched for is let go.
        if (!watching) return@synchronized
        for (each in now) if (each.packageName != context.packageName) {
            each.registerCallback(changes, main)
            followed += each
        }
    }

    private fun controllers(): List<MediaController> = allowed(emptyList()) { sessions.getActiveSessions(playerAccess(context)) }

    /** The one of each app but Nova which is shown, and which is then told what to do. */
    private fun chosen() = oneEach(controllers().filter { it.packageName != context.packageName && playsHere(it.playbackInfo?.playbackType) },
        { it.packageName }, { stateOf(it.playbackState) == State.PLAYING })

    private fun controller(app: String) = chosen().firstOrNull { it.packageName == app }

    override fun all(): List<Shown> = chosen().map { each ->
        val about = each.metadata
        val state = each.playbackState
        Shown(each.packageName, about?.getString(MediaMetadata.METADATA_KEY_TITLE) ?: about?.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE),
            about?.getString(MediaMetadata.METADATA_KEY_ARTIST), about?.getString(MediaMetadata.METADATA_KEY_ALBUM),
            about?.getLong(MediaMetadata.METADATA_KEY_DURATION)?.takeIf { it > 0 }, placeOf(state, SystemClock.elapsedRealtime()), stateOf(state),
            pausedFor(state, SystemClock.elapsedRealtime()))
    }

    override fun press(app: String, what: Press) {
        val controls = controller(app)?.transportControls ?: return
        when (what) {
            Press.PLAY -> controls.play()
            Press.PAUSE -> controls.pause()
            Press.NEXT -> controls.skipToNext()
            Press.PREVIOUS -> controls.skipToPrevious()
        }
    }

    override fun seek(app: String, to: Long) {
        controller(app)?.transportControls?.seekTo(to)
    }

    override fun button(what: Press) {
        val code = when (what) {
            Press.PLAY -> KeyEvent.KEYCODE_MEDIA_PLAY
            Press.PAUSE -> KeyEvent.KEYCODE_MEDIA_PAUSE
            Press.NEXT -> KeyEvent.KEYCODE_MEDIA_NEXT
            Press.PREVIOUS -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
        }
        for (action in listOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP)) audio.dispatchMediaKeyEvent(KeyEvent(action, code))
    }

    /**
     * Holds on to the part of Symfonium which other apps, such as a car's, look through its music by. Android starts an app for
     * that, and lets one which is held on to by an app that may begin to play begin to as well, with nothing pressed.
     */
    override fun wake(ready: () -> Unit): () -> Unit {
        awake.acquire(AWAKE)
        val held = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName?, service: IBinder?) = ready()
            override fun onNullBinding(name: ComponentName?) = ready()
            override fun onServiceDisconnected(name: ComponentName?) {}
        }
        val found = try {
            context.bindService(Intent("android.media.browse.MediaBrowserService").setPackage(SYMFONIUM), held, Context.BIND_AUTO_CREATE)
        } catch (e: SecurityException) {
            false
        }
        if (!found) ready()
        return {
            // Android wants it let go of even where there was nothing to hold.
            context.unbindService(held)
            awake.release()
        }
    }

    override fun fetch() {
        for (server in SERVERS) context.sendBroadcast(told("MEDIA_SYNC").putExtra("PROVIDER_ID", server))
    }

    override fun start(playlist: String) = context.sendBroadcast(
        told("MEDIA_START").putExtra("MEDIA_TYPE", "playlist").putExtra("NAME", playlist).putExtra("SHUFFLE", false))

    // Ahead of what Android brings apps in its own time, as somebody waits for it.
    private fun told(what: String) = Intent(API + what).setComponent(RECEIVER).addFlags(Intent.FLAG_RECEIVER_FOREGROUND)
}
