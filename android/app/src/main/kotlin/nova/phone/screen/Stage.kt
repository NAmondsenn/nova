package nova.phone.screen

import android.content.Context
import android.graphics.Color
import android.graphics.Insets
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.TextView
import nova.phone.Look
import nova.phone.R
import nova.phone.talk.Face
import kotlin.math.max
import kotlin.math.min

// Where things stand in the picture this screen was made from, which is 860 dp tall: the orb's middle,
// and the top of the letters under it.
private const val PICTURE = 860f
private const val MIDDLE = 387f
private const val WORDS = 613f

// The same in its picture of the first opening, where there is more under it.
private const val FIRST_MIDDLE = 232f
private const val FIRST_WORDS = 440f

/** How far from its middle the orb's lobes can get at its full size. Only the glow behind them goes further. */
private const val BODY = 150f

/** The least there is between the orb and its words, and between the words and what is round them. */
private const val GAP = 16f
private const val EDGE = 24f

/** How far the first opening is from the sides, and the widest it gets, which it is on the picture's phone. */
private const val FIRST_EDGE = 32f
private const val FIRST_WIDEST = 348f

/**
 * How much of the corner takes a touch meant for the gear, which is also the least for the button of a newer
 * app, and how far that is from the top and the side.
 */
private const val TOUCH = 48f
private const val GEAR_TOP = 44f
private const val GEAR_SIDE = 10f

/** The edge of the button for a newer app: far quieter than those of what rings. */
private const val NEWER_EDGE = 0x47FFFFFF

/** Where the orb's [middle] and the top of its [words] are, in dp from the top, and the orb's [scale], 1 for its full size. */
class Places(val middle: Float, val scale: Float, val words: Float)

/**
 * The places in a window [width] by [height], with the system's [bar] so tall at its bottom and [words]
 * so tall themselves, all in dp. What stands on the bar counts as some of it. For the [first] opening the
 * words are all of what it asks, and the bar may be the keyboard.
 *
 * They are as far down as in the picture. Words which have no room there, as when they are large and
 * the window is low, stand as much higher as they need, and the orb with them. The orb is smaller than
 * its full size only where it would reach the words or the sides.
 *
 * In a window only about 300 dp high, four lines in the largest letters begin as high as the gear, which may
 * then be over the end of one. That is left so: narrower they would be more lines, and go out at the top.
 */
fun placesFor(width: Float, height: Float, bar: Float, words: Float, first: Boolean = false): Places {
    val pictured = if (first) FIRST_WORDS else WORDS
    val top = min(height * pictured / PICTURE, height - bar - EDGE - words)
    val middle = top * (if (first) FIRST_MIDDLE else MIDDLE) / pictured
    val room = min(top - GAP - middle, width / 2)
    return Places(middle, (room / BODY).coerceIn(0f, 1f), top)
}

class SidePlaces(val middle: Float, val scale: Float, val column: Float, val widest: Float, val words: Float, val buttons: Float)

fun sidePlacesFor(width: Float, height: Float, bar: Float, right: Float, words: Float, buttons: Float) = SidePlaces(0f, 0f, 0f, 0f, 0f, 0f)

/**
 * All of the screen: the orb, its words under it, the gear in the corner and word of a newer app at the
 * bottom, on the window's black. Until the phone has been added there is only the orb, and the [welcome] under it.
 */
class Stage(context: Context, driving: Boolean = false) : ViewGroup(context) {
    /** TalkBack says its new words without being asked, but for while the microphone is open. */
    val orb = OrbView(context).apply { accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE }

    private val words = TextView(context).apply {
        typeface = resources.getFont(R.font.outfit)
        textSize = 24f
        setLineHeight(TypedValue.COMPLEX_UNIT_SP, 36f)
        includeFontPadding = false
        gravity = Gravity.CENTER_HORIZONTAL
        // A finger may well go for "Tap to talk" itself. For TalkBack and a keyboard there is only the orb.
        setOnClickListener { orb.callOnClick() }
        isFocusable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    /** With none of the look Android gives a button. */
    val gear = ImageButton(context, null, 0).apply {
        setImageResource(R.drawable.gear)
        scaleType = ImageView.ScaleType.CENTER
        contentDescription = "Settings"
    }

    /** Only there while there is a newer app. It is quiet, as nothing depends on it, and stays while Nova talks. */
    val newer = pill(context, "New version", Color.TRANSPARENT, PLAIN, NEWER_EDGE).apply { minHeight = px(TOUCH) }

    val big = goldButton(context, "")
    val unlock = goldButton(context, "")

    /** The first opening. It is over the orb, whose square is wider and higher than the orb itself. */
    val welcome = Welcome(context)

    // What the system's bars, the camera and the keyboard take of each side.
    private var bars = Insets.NONE
    private var places = Places(0f, 0f, 0f)

    init {
        addView(orb)
        addView(words)
        addView(gear)
        addView(newer)
        addView(welcome)
    }

    /** Shows Nova as [look] has it, or for the [first] opening waiting, whatever it does. */
    fun show(look: Look, first: Boolean = false, line: String? = null, unlock: Boolean = false) {
        orb.face = if (first) Face.IDLE else look.face
        orb.contentDescription = look.spoken
        // There it is no button, only something to see.
        orb.importantForAccessibility = if (first) IMPORTANT_FOR_ACCESSIBILITY_NO else IMPORTANT_FOR_ACCESSIBILITY_YES
        welcome.visibility = if (first) VISIBLE else GONE
        words.visibility = if (first) GONE else VISIBLE
        gear.visibility = words.visibility
        // With the picture's apostrophe.
        words.text = look.words.replace('\'', '’')
        words.setTextColor(if (look.face == Face.NO_LINK) FAINT else PLAIN)
        newer.visibility = if (first || look.newer == null) GONE else VISIBLE
    }

    override fun onApplyWindowInsets(insets: WindowInsets): WindowInsets {
        bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
        requestLayout()
        return insets
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec)
        val height = MeasureSpec.getSize(heightMeasureSpec)
        setMeasuredDimension(width, height)
        // The same on both sides, whichever the camera is on, or the words wouldn't be under the orb.
        val side = max(bars.left, bars.right) + px(EDGE)
        // No wider than they are themselves, as they take a tap. With the phone on its side, one on the black
        // beside them isn't meant for Nova and does nothing. Upright it does count, as the orb's own square is as
        // wide as the phone and lies under them: so large a target is easy to hit without looking. With no words
        // there is no width, but still the height of a line, so the orb stays where it is.
        words.measure(MeasureSpec.makeMeasureSpec(max(0, width - 2 * side), MeasureSpec.AT_MOST),
            MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
        gear.measure(exactly(px(TOUCH)), exactly(px(TOUCH)))
        newer.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.AT_MOST), MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
        val first = welcome.visibility == VISIBLE
        if (first) {
            val sides = 2 * (max(bars.left, bars.right) + px(FIRST_EDGE))
            welcome.measure(exactly(min(px(FIRST_WIDEST), max(0, width - sides))),
                MeasureSpec.makeMeasureSpec(max(0, height - bars.top - bars.bottom - px(EDGE)), MeasureSpec.AT_MOST))
        }
        // Upright there is room for it as it is. In a low window the words and the orb make some.
        val bar = bars.bottom + if (newer.visibility == VISIBLE) newer.measuredHeight + px(EDGE) else 0
        places = placesFor(dp(width), dp(height), dp(bar), dp((if (first) welcome else words).measuredHeight), first)
        orb.measure(exactly(px(ORB * places.scale)), exactly(px(ORB * places.scale)))
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        put(orb, (width - orb.measuredWidth) / 2, px(places.middle) - orb.measuredHeight / 2)
        put(words, (width - words.measuredWidth) / 2, px(places.words))
        put(welcome, (width - welcome.measuredWidth) / 2, px(places.words))
        val side = width - max(px(GEAR_SIDE), bars.right)
        put(gear, side - gear.measuredWidth, max(px(GEAR_TOP), bars.top))
        put(newer, (width - newer.measuredWidth) / 2, height - bars.bottom - px(EDGE) - newer.measuredHeight)
    }

    private fun put(view: View, x: Int, y: Int) = view.layout(x, y, x + view.measuredWidth, y + view.measuredHeight)

    private fun exactly(size: Int) = MeasureSpec.makeMeasureSpec(size, MeasureSpec.EXACTLY)

    private fun dp(px: Int) = px / resources.displayMetrics.density
}
