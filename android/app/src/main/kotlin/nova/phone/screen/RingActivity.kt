package nova.phone.screen

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.View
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
private const val BETWEEN = 290f
private const val BELOW = 124f

/**
 * The glow is Nova's orb, so large that no more than its upper half is in the window: how wide it is and how
 * far down its middle is, both for the window's height.
 */
private const val GLOW = 1.285f
private const val GLOW_MIDDLE = 1.01f

/** Stop's letters, on its white. */
private const val ON_WHITE = 0xFF1A1030.toInt()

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
        val stop = pill(this, "Stop", Color.WHITE, ON_WHITE).apply {
            textSize = 32f
            minWidth = px(300f)
            minHeight = px(96f)
            setOnClickListener { nova.ringer.dismiss() }
        }
        val glow = OrbView(this, core = false).apply {
            // Its calmest at its full size.
            face = Face.LISTENING
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        // Turned or resized, the screen is made anew.
        val bounds = windowManager.currentWindowMetrics.bounds
        // As wide as the window at least, or on its side the phone would have all of it behind Stop.
        val across = max(bounds.height() * GLOW, bounds.width().toFloat()).roundToInt()
        setContentView(FrameLayout(this).apply {
            // As an alarm clock's does, for whoever is still asleep as it opens.
            keepScreenOn = true
            addView(glow, FrameLayout.LayoutParams(across, across, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
                topMargin = (bounds.height() * GLOW_MIDDLE - across / 2f).roundToInt()
            })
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

/** What opens it, which Android does by itself as the notification comes, with the phone locked or its screen off. */
fun showRing(context: Context): PendingIntent = PendingIntent.getActivity(context, 0,
    Intent(context, RingActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
