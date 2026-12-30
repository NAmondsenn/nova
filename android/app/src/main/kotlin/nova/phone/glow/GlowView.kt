package nova.phone.glow

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BlurMaskFilter
import android.graphics.Canvas
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.view.RoundedCorner
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.Button
import nova.phone.Look
import nova.phone.screen.CORE
import nova.phone.screen.ORB
import nova.phone.screen.OrbView
import nova.phone.screen.PARTS
import nova.phone.screen.px
import nova.phone.talk.Face
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * How opaque the large window is as a whole, which is the most Android lets touches through to the app below. All in it is
 * drawn as much stronger, so that it looks as in the picture. Only what would be fuller than this can't.
 */
internal const val SEEN = 0.8f

// Where things are in the picture, in dp from the bottom: the orb's middle, and that of the dark patch under it, whose
// size is here too. The orb is drawn at about half its size.
internal const val ORB_UP = 141f
private const val ORB_SCALE = 0.52f
private const val PATCH_UP = 104f
private const val PATCH_WIDE = 189f
private const val PATCH_HIGH = 179f

/** The orb's own window, which takes the touches: its bright middle, and no more of the map than a finger needs. */
internal const val ORB_TOUCH = 112f

/** How many dp one pixel of the glow's picture stands for. It is so soft that none of them can be seen. */
private const val GRAIN = 4f

/** The softest of it is gone after so many of its own measures, which [Shade.reach] goes by. */
private const val FADED = 2.5f

/** How long it takes from one face's look to the next, in milliseconds. */
private const val CHANGES = 400f

/** How wide each of the lines is which make up the hairline, in dp, and how much of it there is under each, from the outside in. */
private const val LINE = 0.5f
private val LINES = floatArrayOf(0.69f, 0.57f, 0.43f, 0.31f, 0.2f, 0.12f, 0.067f, 0.033f)

/** An inner shadow as a page has it, by its [blur] and [spread] in dp. */
private class Shade(blur: Float, val spread: Float, val colour: Int) {
    /** A page's blur is two of Gauss's measures. */
    val sigma = blur / 2
    val reach = spread + FADED * sigma
}

/**
 * How the edge looks for a face: what is soft, the widest first, and the colour of the hairline at the very edge, or 0 for
 * none. Its strength changes by one of so many [steps] at least, as each change has nearly the whole screen put together
 * afresh. The slower the breath, the smaller they have to be for none to be seen.
 */
private class Style(val steps: Float, val line: Int, vararg val soft: Shade) {
    val reach = soft.maxOf { it.reach }
}

/** The picture's three: purple as she listens, fainter and blue as she thinks, and the strongest, nearly pink, as she speaks. */
private val STYLES = mapOf(
    Face.LISTENING to Style(128f, 0xCCE1C8FF.toInt(), Shade(74f, 14f, 0x6B465AFF), Shade(26f, 5f, 0xBF965FFF.toInt())),
    Face.THINKING to Style(64f, 0, Shade(58f, 9f, 0x47465AFF), Shade(20f, 3f, 0x8C6E6EFF.toInt())),
    Face.SPEAKING to Style(32f, 0xE6F0D7FF.toInt(), Shade(96f, 22f, 0x805A50FF.toInt()), Shade(34f, 8f, 0xD9BE64FF.toInt())),
)

/** How strong the edge is drawn for a [face], with so much of the orb's [breath]. */
internal fun strengthFor(face: Face, breath: Float) = STYLES.getValue(face).steps.let { (breath * it).roundToInt() / it }

/**
 * All of the large window, which is as large as the screen and takes no touch: a soft dark patch, the glow round the edge
 * over that, and the orb without its white core, which is in its own window ([OrbButton]). It breathes as the orb does.
 */
class GlowView(context: Context) : ViewGroup(context) {
    private val edge = Edge(context)
    private val orb = OrbView(context, 0 until CORE).apply {
        // Only how strong the edge is changes with each frame, for which Android draws nothing of it anew.
        onBreath = { edge.alpha = strengthFor(face, it) }
    }
    private val patch = Paint(Paint.DITHER_FLAG).apply {
        shader = RadialGradient(0f, 0f, px(PATCH_WIDE).toFloat(), intArrayOf(0xC6060610.toInt(), 0x60060610, 0x00060610),
            floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP)
    }

    /** What Nova does, which is one of the three. */
    var face = Face.LISTENING
        set(value) {
            field = value
            edge.face = value
            orb.face = value
        }

    init {
        face = Face.LISTENING
        setWillNotDraw(false)
        // There is nothing in it to be said or found. That is the other window's.
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        addView(edge)
        addView(orb)
    }

    /** So that Android needn't draw all of the screen somewhere else first as it comes and goes. */
    override fun hasOverlappingRendering() = false

    override fun onApplyWindowInsets(insets: WindowInsets): WindowInsets {
        edge.round(CORNERS.map { insets.getRoundedCorner(it)?.radius?.toFloat() ?: 0f })
        return insets
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        setMeasuredDimension(MeasureSpec.getSize(widthMeasureSpec), MeasureSpec.getSize(heightMeasureSpec))
        edge.measure(widthMeasureSpec, heightMeasureSpec)
        measureOrb(orb)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        edge.layout(0, 0, width, height)
        placeOrb(orb, width / 2, height - px(ORB_UP))
    }

    override fun onDraw(canvas: Canvas) {
        val reach = px(PATCH_WIDE).toFloat()
        canvas.save()
        canvas.translate(width / 2f, height - px(PATCH_UP).toFloat())
        canvas.scale(1f, PATCH_HIGH / PATCH_WIDE)
        canvas.drawRect(-reach, -reach, reach, reach, patch)
        canvas.restore()
    }
}

/**
 * All of the small window: the orb's white core, over the rest of it in the large one, and the button. Here it is as bright
 * as it can be, which the large window may not be.
 */
class OrbButton(context: Context) : ViewGroup(context) {
    private val orb = OrbView(context, CORE until PARTS.size).apply { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO }

    var face = Face.LISTENING
        set(value) {
            field = value
            orb.face = value
            // The words of Nova's own screen. Only as they change, or TalkBack would say them again.
            val words = Look(value, if (value == Face.LISTENING) "Listening" else "").spoken
            if (contentDescription != words) contentDescription = words
        }

    init {
        face = Face.LISTENING
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
        addView(orb)
    }

    override fun hasOverlappingRendering() = false

    /** TalkBack says that it is a button, after its words. */
    override fun getAccessibilityClassName(): CharSequence = Button::class.java.name

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        setMeasuredDimension(MeasureSpec.getSize(widthMeasureSpec), MeasureSpec.getSize(heightMeasureSpec))
        measureOrb(orb)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) = placeOrb(orb, width / 2, height / 2)
}

/** The orb has the same size in both windows, larger than the small one is, so that its two halves fit. */
private fun measureOrb(orb: OrbView) =
    View.MeasureSpec.makeMeasureSpec(orb.px(ORB * ORB_SCALE), View.MeasureSpec.EXACTLY).let { orb.measure(it, it) }

private fun placeOrb(orb: OrbView, across: Int, down: Int) {
    val (left, top) = across - orb.measuredWidth / 2 to down - orb.measuredHeight / 2
    orb.layout(left, top, left + orb.measuredWidth, top + orb.measuredHeight)
}

/** Android's corners in the order a path has them. */
private val CORNERS = listOf(RoundedCorner.POSITION_TOP_LEFT, RoundedCorner.POSITION_TOP_RIGHT,
    RoundedCorner.POSITION_BOTTOM_RIGHT, RoundedCorner.POSITION_BOTTOM_LEFT)

/**
 * The glow round the edge of the screen, along its rounded corners. What is soft of it is a small picture for each face, made
 * once and drawn far larger, and only where there is any of it: the middle of the screen isn't drawn at all.
 *
 * The hairline is a few lines on top of each other, each a little wider and all with their middle on the screen's own
 * edge. So it fades inwards, and has no edge of its own on the outside which could look jagged where the screen is cut off.
 */
private class Edge(context: Context) : View(context) {
    private class Painted(val style: Style) {
        var strength = 0f
        var picture: Bitmap? = null
    }

    private val looks = STYLES.mapValues { Painted(it.value) }
    private val soft = Paint(Paint.FILTER_BITMAP_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val outline = Path()
    private var corners = List(CORNERS.size) { 0f }

    // How see-through each of the hairline's lines is by itself, for them all together to be as in the picture.
    private val faint = LINES.indices.map { at ->
        val here = LINES[at]
        val further = LINES.getOrElse(at + 1) { 0f }
        (here - further) / (1 - further)
    }

    // Whether it has been drawn at all, and when it last was while it changes from one face's look to another's, or 0.
    private var drawn = false
    private var last = 0L

    var face = Face.LISTENING
        set(value) {
            if (value == field) return
            field = value
            last = 0
            invalidate()
        }

    init {
        requestedFrameRate = 60f
    }

    override fun hasOverlappingRendering() = false

    /** The corners' radii in pixels. */
    fun round(new: List<Float>) {
        if (new == corners) return
        corners = new
        remake()
    }

    override fun onSizeChanged(width: Int, height: Int, oldWidth: Int, oldHeight: Int) = remake()

    private fun remake() {
        outline.rewind()
        outline.addRoundRect(0f, 0f, width.toFloat(), height.toFloat(), twice(corners), Path.Direction.CW)
        for (look in looks.values) look.picture = null
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        if (width == 0 || height == 0) return
        val now = drawingTime
        // As it comes it is at once what it is to be.
        val step = if (!drawn || !ValueAnimator.areAnimatorsEnabled()) 1f else if (last == 0L) 0f else (now - last) / CHANGES
        drawn = true
        last = now
        for ((of, look) in looks) {
            look.strength = (look.strength + if (of == face) step else -step).coerceIn(0f, 1f)
            if (look.strength > 0) draw(canvas, look)
        }
        if (looks.getValue(face).strength < 1 || looks.values.count { it.strength > 0 } > 1) postInvalidateOnAnimation()
    }

    private fun draw(canvas: Canvas, look: Painted) {
        val picture = look.picture ?: paint(look.style).also { look.picture = it }
        soft.alpha = (look.strength * 255).roundToInt()
        val deep = min(ceil(look.style.reach / GRAIN).toInt(), (min(picture.width, picture.height) + 1) / 2)
        val (right, low) = picture.width - deep to picture.height - deep
        strip(canvas, picture, 0, 0, picture.width, deep)
        strip(canvas, picture, 0, deep, deep, low)
        strip(canvas, picture, right, deep, picture.width, low)
        strip(canvas, picture, 0, low, picture.width, picture.height)
        if (look.style.line == 0) return
        val most = (look.style.line ushr 24) * look.strength
        line.color = look.style.line
        for ((at, much) in faint.withIndex()) {
            // Half of each is outside the screen.
            line.strokeWidth = 2 * (at + 1) * LINE * resources.displayMetrics.density
            line.alpha = (much * most / SEEN).roundToInt().coerceAtMost(255)
            canvas.drawPath(outline, line)
        }
    }

    /** A part of the [picture] in its place on the screen. */
    private fun strip(canvas: Canvas, picture: Bitmap, left: Int, top: Int, right: Int, bottom: Int) {
        if (left >= right || top >= bottom) return
        val across = width / picture.width.toFloat()
        val down = height / picture.height.toFloat()
        canvas.drawBitmap(picture, Rect(left, top, right, bottom), RectF(left * across, top * down, right * across, bottom * down), soft)
    }

    /** All which is soft of a [style], small. A page's inner shadow is the shadow of all which is outside a hole. */
    private fun paint(style: Style): Bitmap {
        val dp = resources.displayMetrics.density
        val picture = Bitmap.createBitmap(ceil(width / dp / GRAIN).toInt(), ceil(height / dp / GRAIN).toInt(), Bitmap.Config.ARGB_8888)
        val canvas = Canvas(picture)
        val (wide, high) = picture.width.toFloat() to picture.height.toFloat()
        canvas.saveLayer(null, Paint().apply {
            colorFilter = ColorMatrixColorFilter(ColorMatrix().apply { setScale(1f, 1f, 1f, 1 / SEEN) })
        })
        for (shade in style.soft) {
            val sigma = shade.sigma / GRAIN
            val spread = shade.spread / GRAIN
            val beyond = 4 * sigma
            val outside = Path().apply {
                fillType = Path.FillType.EVEN_ODD
                addRect(-beyond, -beyond, wide + beyond, high + beyond, Path.Direction.CW)
                val radii = twice(corners.map { max(0f, it / dp / GRAIN - spread) })
                addRoundRect(spread, spread, wide - spread, high - spread, radii, Path.Direction.CW)
            }
            canvas.drawPath(outside, Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = shade.colour
                // Android makes this measure of a radius.
                maskFilter = BlurMaskFilter((sigma - 0.5f) / 0.57735f, BlurMaskFilter.Blur.NORMAL)
            })
        }
        canvas.restore()
        return picture
    }

    /** A path has two radii for each corner. */
    private fun twice(radii: List<Float>) = FloatArray(2 * radii.size) { radii[it / 2] }
}
