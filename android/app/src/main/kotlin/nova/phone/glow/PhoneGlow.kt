package nova.phone.glow

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.PixelFormat
import android.provider.Settings
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewManager
import android.view.WindowManager.LayoutParams
import nova.phone.journeys.screenLit
import nova.phone.talk.Face
import kotlin.math.min
import kotlin.math.roundToInt

/** Android's own of what is round a talk. [front] and [ringing] are whether one of Nova's screens, or a ring's, can be seen. */
class PhoneAround(private val context: Context, private val front: () -> Boolean, private val ringing: () -> Boolean) : Around {
    private var screen: BroadcastReceiver? = null

    override val own get() = front()
    override val rings get() = ringing()
    override val lit get() = screenLit(context)
    override val allowed get() = Settings.canDrawOverlays(context)

    override fun watch(changed: (() -> Unit)?) {
        screen?.let(context::unregisterReceiver)
        screen = null
        if (changed == null) return
        val new = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) = changed()
        }
        val what = IntentFilter(Intent.ACTION_SCREEN_OFF).apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_USER_PRESENT)
        }
        context.registerReceiver(new, what, Context.RECEIVER_NOT_EXPORTED)
        screen = new
    }
}

/**
 * The glow's two windows over whatever app is in front: a large one which only shows, and the orb's small one, which alone
 * takes touches and passes them on by [tapped]. [limit] is how opaque Android lets a window be through which touches go on
 * to the app below. There is neither while nothing is shown.
 */
class PhonePane(
    private val context: Context, private val windows: ViewManager, private val limit: Float, private val tapped: () -> Unit,
) : Pane {
    private var glow: GlowView? = null
    private var orb: OrbButton? = null
    private val there get() = listOfNotNull(glow, orb)

    // Whether it is there or on its way, and not going.
    private var coming = false

    override fun show(face: Face): Boolean {
        if (there.isEmpty() && !add()) return false
        glow?.face = face
        orb?.face = face
        if (!coming) {
            coming = true
            for (each in there) each.animate().alpha(1f).setDuration(COMES)
        }
        return true
    }

    private fun add(): Boolean = try {
        val density = context.resources.displayMetrics.density
        val large = GlowView(context).apply { alpha = 0f }
        windows.addView(large, glowPlace(limit))
        glow = large
        val small = OrbButton(context).apply {
            alpha = 0f
            // While it goes, a tap was meant for what it was a moment ago. The window takes it all the same: one which took
            // none would, as opaque as this one is, have Android keep the touch from the map as well.
            setOnClickListener { if (coming) tapped() }
        }
        windows.addView(small, orbPlace(density))
        orb = small
        true
    } catch (e: RuntimeException) {
        // He may have taken the permission away in this very moment, and one of the two may be there.
        remove()
        false
    }

    override fun fade() {
        coming = false
        for (each in there) each.animate().alpha(0f).setDuration(GOES)
    }

    override fun remove() {
        val were = there
        glow = null
        orb = null
        coming = false
        for (each in were) {
            each.animate().cancel()
            try {
                windows.removeView(each)
            } catch (e: RuntimeException) {
                // Android has taken it away already. The other one has to go all the same.
            }
        }
    }
}

/** The large window: all of the screen, with every touch left to the app below. */
internal fun glowPlace(limit: Float) = place(MATCH_PARENT, LayoutParams.FLAG_NOT_TOUCHABLE).apply {
    gravity = Gravity.TOP or Gravity.LEFT
    // Of the window and not of what is in it, as that is all Android goes by.
    alpha = min(SEEN, limit)
    title = "Nova's glow"
}

/** The orb's window, round its middle. A touch beside it is the app's below, so that it is no larger than it has to be. */
internal fun orbPlace(density: Float) = place((ORB_TOUCH * density).roundToInt(), 0).apply {
    gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
    y = ((ORB_UP - ORB_TOUCH / 2) * density).roundToInt()
    title = "Nova's orb"
}

/**
 * A window over other apps which never takes the keyboard. It is placed on the whole of the screen, as if there were no
 * bars and no camera in it, and Android turns it with the phone.
 */
private fun place(size: Int, flags: Int) = LayoutParams(size, size, LayoutParams.TYPE_APPLICATION_OVERLAY,
    flags or LayoutParams.FLAG_NOT_FOCUSABLE or LayoutParams.FLAG_LAYOUT_IN_SCREEN or LayoutParams.FLAG_LAYOUT_NO_LIMITS or
        LayoutParams.FLAG_HARDWARE_ACCELERATED, PixelFormat.TRANSLUCENT).apply {
    layoutInDisplayCutoutMode = LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
    fitInsetsTypes = 0
}
