package nova.phone.screen

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorFilter
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.view.Gravity
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.Switch
import android.widget.TextView
import nova.phone.R

// A quiet button: 3.5% of white, with an edge of 17%, which is 10% more at the very top.
private const val SOFT = 0x09FFFFFF
private const val SOFT_EDGE = 0x2BFFFFFF
private const val SOFT_TOP = 0x41FFFFFF

// The switch, with its knob as far from its sides as from its top, and how far it is from its words.
private const val SWITCH_WIDTH = 44f
private const val SWITCH_HEIGHT = 26f
private const val KNOB = 18f
private const val SWITCH_GAP = 14f

// It is white with it off, nearly see-through, and with it on the orb's own purple.
private const val SWITCHED_OFF = 0x24FFFFFF
private const val SWITCHED_ON = 0x9E966EF5.toInt()

/** The least of the row which takes a touch, from its top to its bottom. */
private const val ROW = 48f

/** What it has beside its words and its switch, so that a finger's mark is round them. */
private const val ROW_SIDE = 18f

/** The size of the letters in the one place between Nova's words and the large button, the switch's among them. */
internal const val UNDER_SIZE = 18f

/**
 * The look of a button which mustn't outshine the orb: nearly nothing, within an even edge so many pixels wide, the
 * [hairline], which is a little lighter along the top and fades to the rest down the sides.
 *
 * The edge is drawn as one line, half of itself in from the outside and with ends which are half circles. As the
 * stroke of a GradientDrawable it looked jagged on a phone.
 */
class SoftPill(private val hairline: Int) : Drawable() {
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = SOFT }
    private val edge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = hairline.toFloat()
    }
    private val whole = RectF()
    private val line = RectF()

    override fun onBoundsChange(bounds: Rect) {
        whole.set(bounds)
        line.set(bounds)
        line.inset(hairline / 2f, hairline / 2f)
        edge.shader = LinearGradient(0f, whole.top, 0f, whole.centerY(), SOFT_TOP, SOFT_EDGE, Shader.TileMode.CLAMP)
    }

    override fun draw(canvas: Canvas) {
        for ((shape, paint) in listOf(whole to fill, line to edge)) {
            canvas.drawRoundRect(shape, shape.height() / 2, shape.height() / 2, paint)
        }
    }

    // Nothing here fades or is coloured.
    override fun setAlpha(alpha: Int) {}
    override fun setColorFilter(filter: ColorFilter?) {}

    @Deprecated("Android no longer asks this")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}

/** A button with that look, for all but the one thing there is to do. */
internal fun softButton(context: Context, text: String) = pill(context, text, Color.TRANSPARENT, PLAIN).apply {
    typeface = resources.getFont(R.font.outfit)
    background = pressable(SoftPill(px(1f)), PLAIN)
}

/**
 * "Full access" with a switch beside it, all of which takes a touch. It only shows how that is, as [on]: Android's own
 * would move with the touch, and here that first has to come to something. To TalkBack it is a switch like any other.
 */
class AccessSwitch(context: Context) : TextView(context) {
    private val look = SwitchLook()

    var on = false
        set(value) {
            field = value
            look.on = value
            stateDescription = if (value) "on" else "off"
        }

    init {
        text = "Full access"
        typeface = resources.getFont(R.font.outfit)
        includeFontPadding = false
        setTextColor(FAINT)
        gravity = Gravity.CENTER_VERTICAL
        minHeight = px(ROW)
        // The switch may take a while to move, or not move at all, so the touch itself has to be seen.
        background = pressable(ColorDrawable(Color.TRANSPARENT), PLAIN)
        setPadding(px(ROW_SIDE), 0, px(ROW_SIDE), 0)
        look.setBounds(0, 0, px(SWITCH_WIDTH), px(SWITCH_HEIGHT))
        setCompoundDrawables(null, null, look, null)
        compoundDrawablePadding = px(SWITCH_GAP)
        on = false
    }

    override fun getAccessibilityClassName(): CharSequence = Switch::class.java.name

    override fun onInitializeAccessibilityNodeInfo(info: AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        info.isCheckable = true
        info.isChecked = on
    }
}

/** The switch itself, as large as its bounds. */
private class SwitchLook : Drawable() {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

    var on = false
        set(value) {
            field = value
            invalidateSelf()
        }

    override fun draw(canvas: Canvas) {
        val shape = RectF(bounds)
        paint.color = if (on) SWITCHED_ON else SWITCHED_OFF
        canvas.drawRoundRect(shape, shape.height() / 2, shape.height() / 2, paint)
        val middle = shape.height() / 2
        val across = if (on) shape.right - middle else shape.left + middle
        paint.color = if (on) Color.WHITE else FAINT
        canvas.drawCircle(across, shape.centerY(), middle * KNOB / SWITCH_HEIGHT, paint)
    }

    // Nothing here fades or is coloured either.
    override fun setAlpha(alpha: Int) {}
    override fun setColorFilter(filter: ColorFilter?) {}

    @Deprecated("Android no longer asks this")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}
