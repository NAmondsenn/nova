package nova.phone.screen

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.LinearLayout
import android.widget.Space
import android.widget.TextView
import android.window.OnBackInvokedDispatcher
import nova.phone.NovaApp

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
        what = letters(this, "", 48f, PLAIN)
        val stop = goldButton(this, "Stop").apply {
            textSize = 34f
            minWidth = px(280f)
            minHeight = px(112f)
            setOnClickListener { nova.ringer.dismiss() }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            // As an alarm clock's does, for whoever is still asleep as it opens.
            keepScreenOn = true
            // Stop is where a thumb is. On its side the phone has less room, which each of the gaps gives up some of.
            addView(Space(context), LinearLayout.LayoutParams(0, 0, 4f))
            addView(what, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
            addView(Space(context), LinearLayout.LayoutParams(0, 0, 3f))
            addView(stop, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
            addView(Space(context), LinearLayout.LayoutParams(0, 0, 2f))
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
