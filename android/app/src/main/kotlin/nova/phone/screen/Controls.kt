package nova.phone.screen

import android.content.Context
import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.PixelFormat
import android.graphics.drawable.Drawable
import android.widget.TextView

/** The quiet button's look. */
class SoftPill(private val hairline: Int) : Drawable() {
    override fun draw(canvas: Canvas) {}
    override fun setAlpha(alpha: Int) {}
    override fun setColorFilter(filter: ColorFilter?) {}
    @Deprecated("Android no longer asks") override fun getOpacity() = PixelFormat.TRANSLUCENT
}

/** The switch for full access. */
class AccessSwitch(context: Context) : TextView(context) {
    var on = false
}
