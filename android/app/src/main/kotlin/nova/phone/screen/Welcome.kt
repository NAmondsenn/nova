package nova.phone.screen

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import nova.phone.R
import kotlin.math.roundToInt

internal const val PLAIN = 0xFFECECEC.toInt()
internal const val FAINT = 0xFFA3A3A8.toInt()

/** The one button of the app's which is meant to be seen: the page's own gold, and the dark letters on it. */
private const val GOLD = 0xFFF3D6A0.toInt()
private const val ON_GOLD = 0xFF21180A.toInt()

/** What a finger adds to a button, which is a little of its letters' colour. */
private const val PRESSED = 0x33000000

/** A box to type in: white, nearly see-through, with an edge a little less so. */
private const val BOX = 0x0BFFFFFF
private const val BOX_EDGE = 0x1AFFFFFF

/** What it opens with, and goes back to once Nova has been found. */
private const val HELLO = "Hello. Where’s Nova?"

/**
 * What stands under the orb before the phone has been added: where Nova is, which nearly everyone has only
 * to press Connect for. Once that couldn't be found there is a second box, for the page's own address.
 *
 * It can be scrolled, as with large letters and a keyboard there may be less room than it needs.
 */
class Welcome(context: Context) : ScrollView(context) {
    /** Called with what is in the first box and in the second, as Connect is pressed. */
    var onConnect: (name: String, address: String) -> Unit = { _, _ -> }

    private val title = letters(context, HELLO, 28f, PLAIN).apply {
        gravity = Gravity.CENTER_HORIZONTAL
        isAccessibilityHeading = true
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val name = box().apply { setText("nova") }
    private val address = box()
    private val button = goldButton(context, "Connect").apply { setOnClickListener { connect() } }
    private val second = listOf(label("Or its page’s address, such as https://nova.example.ts.net", address), address)

    init {
        addView(LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(title, below(0f))
            addView(label("Nova’s address", name), below(28f))
            addView(name, below(6f))
            addView(second[0], below(18f))
            addView(second[1], below(6f))
            addView(button, below(18f))
        })
        for (one in second) one.visibility = GONE
    }

    /** While Nova is looked for, nothing can be pressed. */
    fun looking() {
        button.isEnabled = false
        button.text = "Connecting"
    }

    /** Nova was found, and nothing is wrong any more. */
    fun found() = ready(HELLO)

    /** Nova couldn't be found by its name, which is nearly always for want of Tailscale. */
    fun notFound() {
        ready("Is Tailscale on?")
        for (one in second) one.visibility = VISIBLE
    }

    /** What is in the second box can't be Nova's address. */
    fun wrongAddress() = ready("Nova’s address ends in .ts.net")

    /** There is nothing in either box to go by. */
    fun noName() = ready("Type Nova’s name, such as nova")

    /** It can be pressed again, with this to say. */
    private fun ready(words: String) {
        title.text = words
        button.isEnabled = true
        button.text = "Connect"
    }

    private fun connect() {
        if (button.isEnabled) onConnect(name.text.toString(), address.text.toString())
    }

    private fun label(text: String, of: View) = letters(context, text, 15f, FAINT).apply { labelFor = of.id }

    private fun box() = EditText(context).apply {
        id = View.generateViewId()
        typeface = resources.getFont(R.font.outfit)
        textSize = 18f
        setTextColor(PLAIN)
        background = rounded(BOX, px(10f).toFloat()).apply { setStroke(px(1f), BOX_EDGE) }
        setPadding(px(16f), px(13f), px(16f), px(13f))
        setSingleLine()
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        imeOptions = EditorInfo.IME_ACTION_GO
        setOnEditorActionListener { _, action, _ -> (action == EditorInfo.IME_ACTION_GO).also { if (it) connect() } }
    }

    private fun below(space: Float) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = px(space) }
}

/** Words in the app's own letters, [size] of them in sp. */
internal fun letters(context: Context, text: String, size: Float, colour: Int) = TextView(context).apply {
    this.text = text
    typeface = resources.getFont(R.font.outfit)
    textSize = size
    includeFontPadding = false
    setTextColor(colour)
}

/** The button there is one of on a screen. */
internal fun goldButton(context: Context, text: String) = pill(context, text, GOLD, ON_GOLD)

/** A button round at its ends, however tall its text makes it, with [letters] for that text's colour, and maybe an [edge]. */
internal fun pill(context: Context, text: String, colour: Int, letters: Int, edge: Int? = null) = Button(context, null, 0).apply {
    this.text = text
    typeface = Typeface.create(resources.getFont(R.font.outfit), 500, false)
    textSize = 17f
    setTextColor(letters)
    gravity = Gravity.CENTER
    val shape = rounded(colour, px(100f).toFloat()).apply { if (edge != null) setStroke(px(2f), edge) }
    background = pressable(shape, letters)
    setPadding(px(24f), px(15f), px(24f), px(15f))
}

/** A round button's [shape] with a finger's mark on it, for the colour of its [letters]. */
internal fun View.pressable(shape: Drawable, letters: Int) =
    // The last is where the mark goes, which without it is as see-through as the shape.
    RippleDrawable(ColorStateList.valueOf(PRESSED or (letters and 0xFFFFFF)), shape, rounded(Color.WHITE, px(100f).toFloat()))

private fun rounded(colour: Int, corner: Float) = GradientDrawable().apply {
    setColor(colour)
    cornerRadius = corner
}

internal fun View.px(dp: Float) = (dp * resources.displayMetrics.density).roundToInt()
