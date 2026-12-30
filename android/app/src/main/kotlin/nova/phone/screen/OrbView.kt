package nova.phone.screen

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.BlendMode
import android.graphics.Canvas
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.view.View
import android.widget.Button
import nova.phone.talk.Face
import kotlin.math.roundToInt

/** How wide this view is in dp for the orb at its full size: as far out as the outer aura gets. */
const val ORB = 526f

/** The steps in which it goes grey. A filter can't be changed, and none is to be made while it draws. */
private const val GREYS = 20

/**
 * The orb, which is the button to talk, or only some [parts] of it: without its white core it is the glow under what
 * rings. [OrbMath] says where each part is, and this draws them as voice_assistant/orb_drawing.py does: each plainly
 * over the last, but the core, which is lit over them.
 *
 * It is drawn straight onto the window, which has to be black under it. There a black laid over the orb,
 * see-through by as much as the orb is to show, does what fading it does on a page, and it costs less: to
 * fade it as a whole, Android would first draw it somewhere else. Only the grey of no link needs that,
 * and with no link nothing moves. While Nova listens, thinks or speaks it shows in full, and there is no
 * such black: so where it does nothing else, as over other apps, anything may be under it.
 *
 * Each frame asks for the next, and Android draws none while the orb can't be seen, so with the app away
 * or the phone dark it stops by itself.
 */
class OrbView(context: Context, private val parts: IntRange = PARTS.indices) : View(context) {
    private val orb = OrbMath()

    // Dithered, as the auras would otherwise fade out in steps which can be seen on black.
    private val paints = PARTS.map { part ->
        Paint(Paint.DITHER_FLAG).apply {
            shader = RadialGradient(0f, 0f, part.radius, part.colours, part.stops, Shader.TileMode.CLAMP)
        }
    }
    private val veil = Paint()
    private val greyed = Paint()
    private val greys = List(GREYS + 1) { grey ->
        ColorMatrixColorFilter(ColorMatrix().apply { setSaturation(1 - grey / GREYS.toFloat()) })
    }

    // When it was last drawn, or 0 if it hasn't been since it was last out of sight or kept still.
    private var last = 0L

    // The phone's animations can be turned off and on with the app in front, and an orb which is still asks for
    // no frame of its own. Android may call this from any thread, and holds on to it too weakly to be its only holder.
    private val animations = ValueAnimator.DurationScaleChangeListener { postInvalidate() }

    /** What Nova is doing. */
    var face = Face.IDLE
        set(value) {
            if (value == field) return
            field = value
            invalidate()
        }

    /** Told with each frame how much of the outer aura shows, from 0 to 1, for what is to breathe with it, or 1 while the orb is still. */
    var onBreath: (Float) -> Unit = {}

    init {
        paints[CORE].blendMode = BlendMode.SCREEN
        // It is slow enough to look the same on a screen which can do twice as many.
        requestedFrameRate = 60f
    }

    /** TalkBack says that it is a button, after its words. */
    override fun getAccessibilityClassName(): CharSequence = Button::class.java.name

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        ValueAnimator.registerDurationScaleChangeListener(animations)
    }

    override fun onDetachedFromWindow() {
        ValueAnimator.unregisterDurationScaleChangeListener(animations)
        super.onDetachedFromWindow()
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        last = 0
        if (isVisible) invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val now = drawingTime
        val moving = ValueAnimator.areAnimatorsEnabled()
        // As it comes into sight it is at once what it is to be, as nobody has seen what it was before.
        if (moving && last != 0L) orb.move(face, (now - last) / 1000.0) else orb.settle(face)
        last = if (moving) now else 0L
        onBreath(if (moving) orb.breath else 1f)

        val whole = canvas.save()
        val grey = (orb.grey * GREYS).roundToInt()
        if (grey > 0) {
            greyed.colorFilter = greys[grey]
            canvas.saveLayer(0f, 0f, width.toFloat(), height.toFloat(), greyed)
        }
        canvas.translate(width / 2f, height / 2f)
        val dp = (width / ORB * orb.scale).toFloat()
        canvas.scale(dp, dp)
        for (i in parts) draw(canvas, PARTS[i], orb.poses[i], paints[i])
        canvas.restoreToCount(whole)
        veil.alpha = ((1 - orb.opacity) * 255).roundToInt()
        if (veil.alpha > 0) canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), veil)

        if (moving && orb.moves) postInvalidateOnAnimation()
    }

    /** Each of these goes on inside the one before, so the part is sized, then turned, then moved to its place. */
    private fun draw(canvas: Canvas, part: Part, pose: Pose, paint: Paint) {
        canvas.save()
        canvas.translate(pose.x, pose.y)
        canvas.rotate(pose.turn)
        canvas.scale(pose.across, pose.down * part.squash)
        paint.alpha = (pose.opacity * 255).roundToInt()
        canvas.drawRect(-part.reach, -part.reach, part.reach, part.reach, paint)
        canvas.restore()
    }
}
