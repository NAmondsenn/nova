package nova.phone.screen

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.Space
import android.widget.TextView
import android.window.OnBackInvokedDispatcher
import nova.phone.NovaApp
import nova.phone.R
import nova.phone.talk.Face
import kotlin.math.max
import kotlin.math.roundToInt

// The gaps above what rings, between it and Stop, and below that, in dp in the picture this screen was made
// from, which is 860 dp tall. A lower window gives each as much less for its size.
private const val ABOVE = 270f
private const val BETWEEN = 301f
private const val BELOW = 136f

// The same picture's glow, for its height: how wide it is, and how far down its middle is.
private const val GLOW = 1.285f
private const val GLOW_MIDDLE = 1.01f

/** Stop, which has the glow behind it: a little darker than that, for its white letters, with an edge nearly as white. */
private const val STOP = 0x57000000
private const val STOP_EDGE = 0xD9FFFFFF.toInt()

/** The glow's place: how far it is [across], which is as far as it is down, and how far its [top] is under the window's. */
class Glow(val across: Float, val top: Float)

/**
 * The glow in a window [width] by [height]. It is as wide as the window at least, or on its side the phone
 * would have little of it beside Stop.
 */
fun glowFor(width: Float, height: Float): Glow {
    val across = max(height * GLOW, width)
    return Glow(across, height * GLOW_MIDDLE - across / 2)
}

/**
 * Lights the screen up while something rings, over the lock too, with what it is and a Stop which is easy
 * to hit. A phone's lock screen may show no more of a notification than its icon, and a Samsung's does so
 * unless it is told otherwise, which leaves nothing there to press.
 *
 * Whoever holds the phone sees this without unlocking it, so there is nothing else of Nova's on it. It may
 * be opened before the phone's first unlock since it was turned on, when nothing of the account can be read.
 */
class RingActivity : Activity() {
    private val nova get() = application as NovaApp
    private lateinit var what: TextView

    // One of its own, so that the same is taken away as was added.
    private val redraw = { runOnUiThread { draw() } }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        what = letters(this, "", 64f, PLAIN).apply { typeface = Typeface.create(resources.getFont(R.font.outfit), 300, false) }
        val stop = pill(this, "Stop", STOP, Color.WHITE, STOP_EDGE).apply {
            textSize = 26f
            minWidth = px(196f)
            minHeight = px(72f)
            setOnClickListener { nova.ringer.dismiss() }
        }
        setContentView(FrameLayout(this).apply {
            // As an alarm clock's does, for whoever is still asleep as it opens.
            keepScreenOn = true
            addView(Rising(context))
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER_HORIZONTAL
                addView(Space(context), LinearLayout.LayoutParams(0, 0, ABOVE))
                addView(what, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
                addView(Space(context), LinearLayout.LayoutParams(0, 0, BETWEEN))
                // Where a thumb is.
                addView(stop, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
                addView(Space(context), LinearLayout.LayoutParams(0, 0, BELOW))
            })
        })
        // Back does nothing: a hand which picks the phone up can swipe by accident, and that would leave no Stop.
        onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT) {}
        // In this order, so that no change is missed between the two. It may be over by now.
        nova.onRing += redraw
        draw()
    }

    override fun onDestroy() {
        nova.onRing -= redraw
        super.onDestroy()
    }

    /** Gone as soon as nothing rings, whoever stopped it and wherever. */
    private fun draw() {
        val rings = nova.ringer.state.rings
        if (rings == null) {
            finish()
            return
        }
        what.text = rings
        // Which TalkBack says as it opens.
        title = rings
    }
}

/** The glow behind it all: Nova's orb without its core, so large that no more than its upper half is in the window. */
private class Rising(context: Context) : ViewGroup(context) {
    private val orb = OrbView(context, core = false).apply {
        // Its calmest at its full size.
        face = Face.LISTENING
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    init {
        addView(orb)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        val glow = glowFor(width.toFloat(), height.toFloat())
        val across = glow.across.roundToInt()
        val side = MeasureSpec.makeMeasureSpec(across, MeasureSpec.EXACTLY)
        orb.measure(side, side)
        val from = (width - across) / 2
        val down = glow.top.roundToInt()
        orb.layout(from, down, from + across, down + across)
    }
}

/** What opens it, which Android does by itself as the notification comes, with the phone locked or its screen off. */
fun showRing(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    Intent(context, RingActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
