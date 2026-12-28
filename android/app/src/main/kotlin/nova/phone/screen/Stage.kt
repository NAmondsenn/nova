package nova.phone.screen

import android.content.Context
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
private const val MIDDLE = 361f
private const val WORDS = 575f

// The same with the phone on its side, 860 dp wide and 412 tall: how far across the orb's middle is, and that of
// the words and buttons beside it, the widest those get, the top of the letters, and the bottom of the large button.
private const val SIDE_WIDTH = 860f
private const val SIDE_HEIGHT = 412f
private const val SIDE_MIDDLE = 214f
private const val SIDE_COLUMN = 630f
private const val SIDE_WIDEST = 380f
private const val SIDE_BIG_WIDEST = 340f
private const val SIDE_WORDS = 99f
private const val SIDE_BOTTOM = 328f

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

/** The large button at the bottom: how tall it is, how far above the system's bar, and the widest it gets upright. */
private const val BIG = 72f
private const val BIG_UNDER = 20f
private const val BIG_WIDEST = 480f

/** The least there is beside the column with the phone on its side. */
private const val SIDE_EDGE = 8f

// The least between the words and what is under them, and how much of the room there is, from the words to the large
// button, is above that: half of it upright, and less on its side. Then what is between the two buttons at the bottom.
private const val UNDER_GAP = 11f
private const val UNDER_SHARE = 0.5f
private const val SIDE_UNDER_SHARE = 0.37f
private const val BUTTON_GAP = 16f

// The size of the words, how tall a line of them or of what is under them is for that, and how many times as
// large they get at most with the phone on its side, whatever letters the user has: there is no room for more.
private const val WORDS_SIZE = 24f
private const val SPACING = 1.5f
private const val SIDE_LARGEST = 1.4f

/** What stands in the one place there is between Nova's words and the large button. */
sealed interface Under {
    /** What the user has to know or do first, in so many [words]. */
    data class Line(val words: String) : Under

    /** The switch for full access, by which a drive's big things are unlocked and locked. */
    data class Access(val on: Boolean) : Under
}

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

/**
 * The places on a phone on its side, in dp. The orb is halfway down, [middle] across and of the [scale]. The [column]
 * beside it, whose middle is so far across and which is no wider than [widest], has the [words] and the [buttons],
 * each by how far down its top is.
 */
class SidePlaces(val middle: Float, val scale: Float, val column: Float, val widest: Float, val words: Float, val buttons: Float)

/**
 * Those in a window [width] by [height], where the system's bars and the screen's own edge take [bar] of the bottom and
 * [right] of the right. [words] is how tall all is which stands under the words, with them, and [buttons] how tall the
 * large one is with what is above it. As upright, all is as far down as in the picture, or as much higher as it needs.
 */
fun sidePlacesFor(width: Float, height: Float, bar: Float, right: Float, words: Float, buttons: Float): SidePlaces {
    val across = width / SIDE_WIDTH
    val down = height / SIDE_HEIGHT
    val column = SIDE_COLUMN * across
    val widest = min(SIDE_WIDEST * across, 2 * (width - right - column))
    val lowest = min(max(SIDE_BOTTOM * down - buttons, SIDE_WORDS * down + words + EDGE), height - bar - buttons)
    val middle = SIDE_MIDDLE * across
    // The column's edge is never nearer to the orb than the window's.
    val room = min(height / 2, middle)
    return SidePlaces(middle, (room / BODY).coerceIn(0f, 1f), column, widest, min(SIDE_WORDS * down, lowest - EDGE - words), lowest)
}

/**
 * All of the screen: the orb and its words, and a large button at the bottom, on the window's black. On the app's
 * first screen that starts a drive, which the user knows as hands-free, and there is the gear in the corner and word of a
 * newer app. On the [driving] screen it ends the drive. With the phone on its side the orb is beside all the rest.
 * No button on either is filled with a colour, so that the orb is what is seen first.
 *
 * Until the phone has been added there is only the orb, and the [welcome] under it.
 */
class Stage(context: Context, private val driving: Boolean = false) : ViewGroup(context) {
    /** TalkBack says its new words without being asked, but for while the microphone is open. */
    val orb = OrbView(context).apply { accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE }

    private val words = TextView(context).apply {
        typeface = resources.getFont(R.font.outfit)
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
    val newer = softButton(context, "New version").apply { minHeight = px(TOUCH) }

    /** Starts a drive, or ends the one there is. It is as easy to hit as a phone in a holder needs. */
    val big = softButton(context, if (driving) "End hands-free" else "Hands-free mode").apply {
        textSize = 22f
        minHeight = px(BIG)
        setPadding(px(24f), px(8f), px(24f), px(8f))
    }

    // The two which the one place under the words can hold. TalkBack says the line as it comes.
    private val line = letters(context, "", UNDER_SIZE, FAINT).apply {
        gravity = Gravity.CENTER_HORIZONTAL
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }

    /** Whether there is full access, on a drive. A tap on it is for whoever has this screen. */
    val access = AccessSwitch(context)

    /** The first opening. It is over the orb, whose square is wider and higher than the orb itself. */
    val welcome = Welcome(context)

    // What the system's bars, the camera and the keyboard take of each side.
    private var bars = Insets.NONE

    // How far across the middles of the orb and of all the rest are, how far down that of the orb, the tops of the words
    // and of the large button, and how much of the room between those is above what is there.
    private var orbAcross = 0
    private var orbDown = 0
    private var column = 0
    private var wordsTop = 0
    private var bigTop = 0
    private var share = UNDER_SHARE

    // How many times their usual size the words may be now, or 0 before that is known.
    private var largest = 0f

    init {
        addView(orb)
        addView(words)
        addView(gear)
        addView(newer)
        addView(line)
        addView(access)
        addView(big)
        addView(welcome)
    }

    /**
     * Shows Nova as [look] has it, or for the [first] opening waiting, whatever it does. What is [under] the words may
     * be nothing.
     */
    fun show(look: Look, first: Boolean = false, under: Under? = null) {
        orb.face = if (first) Face.IDLE else look.face
        orb.contentDescription = look.spoken
        // There it is no button, only something to see.
        orb.importantForAccessibility = if (first) IMPORTANT_FOR_ACCESSIBILITY_NO else IMPORTANT_FOR_ACCESSIBILITY_YES
        welcome.visibility = if (first) VISIBLE else GONE
        words.visibility = if (first) GONE else VISIBLE
        gear.visibility = if (first || driving) GONE else VISIBLE
        // With the picture's apostrophe.
        words.text = look.words.replace('\'', '’')
        words.setTextColor(if (look.face == Face.NO_LINK) FAINT else PLAIN)
        big.visibility = words.visibility
        line.visibility = if (!first && under is Under.Line) VISIBLE else GONE
        val more = (under as? Under.Line)?.words.orEmpty().replace('\'', '’')
        // Only as it changes, or TalkBack would say it again each time.
        if (line.text.toString() != more) line.text = more
        access.visibility = if (!first && under is Under.Access) VISIBLE else GONE
        if (under is Under.Access) access.on = under.on
        // It can wait for as long as there is something to be done, which may leave no room for it, and for the drive.
        newer.visibility = if (first || driving || under != null || look.newer == null) GONE else VISIBLE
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
        gear.measure(exactly(px(TOUCH)), exactly(px(TOUCH)))
        when {
            welcome.visibility == VISIBLE -> measureFirst(width, height)
            beside(dp(width).toInt(), dp(height).toInt()) -> measureBeside(width, height)
            else -> measureUpright(width, height)
        }
    }

    private fun measureFirst(width: Int, height: Int) {
        val sides = 2 * (max(bars.left, bars.right) + px(FIRST_EDGE))
        welcome.measure(exactly(min(px(FIRST_WIDEST), max(0, width - sides))),
            MeasureSpec.makeMeasureSpec(max(0, height - bars.top - bars.bottom - px(EDGE)), MeasureSpec.AT_MOST))
        placeUpright(width, placesFor(dp(width), dp(height), dp(bars.bottom), dp(welcome.measuredHeight), first = true))
    }

    private fun measureUpright(width: Int, height: Int) {
        // The same on both sides, whichever the camera is on, or the words wouldn't be under the orb.
        val room = max(0, width - 2 * (max(bars.left, bars.right) + px(EDGE)))
        size(Float.MAX_VALUE)
        big.measure(exactly(min(room, px(BIG_WIDEST))), any())
        val words = measureWords(room, room)
        // Upright there is room for it all as it is. In a low window the words and the orb make some.
        val bar = bars.bottom + px(BIG_UNDER) + buttonsHeight()
        placeUpright(width, placesFor(dp(width), dp(height), dp(bar), dp(words)))
        share = UNDER_SHARE
        bigTop = height - bars.bottom - px(BIG_UNDER) - big.measuredHeight
    }

    private fun placeUpright(width: Int, places: Places) {
        orbAcross = width / 2
        column = width / 2
        orbDown = px(places.middle)
        wordsTop = px(places.words)
        measureOrb(places.scale)
    }

    private fun measureBeside(width: Int, height: Int) {
        val bar = dp(bars.bottom) + BIG_UNDER
        val right = dp(bars.right) + SIDE_EDGE
        // What is beside it doesn't depend on how tall anything is.
        val room = sidePlacesFor(dp(width), dp(height), bar, right, 0f, 0f)
        val widest = px(room.widest)
        size(SIDE_LARGEST)
        big.measure(exactly(min(widest, px(room.widest * SIDE_BIG_WIDEST / SIDE_WIDEST))), any())
        // The words begin as high as the gear, and are kept clear of it.
        val clear = if (gear.visibility == VISIBLE) 2 * (gearLeft(width) - px(SIDE_EDGE) - px(room.column)) else widest
        val words = measureWords(min(widest, clear), widest)
        val places = sidePlacesFor(dp(width), dp(height), bar, right, dp(words), dp(buttonsHeight()))
        orbAcross = px(places.middle)
        orbDown = height / 2
        column = px(places.column)
        wordsTop = px(places.words)
        bigTop = px(places.buttons) + buttonsHeight() - big.measuredHeight
        share = SIDE_UNDER_SHARE
        measureOrb(places.scale)
    }

    /**
     * How tall the words are with what is under them, close together, where they and a line there may be as wide as
     * [room] and what can be pressed as [wide].
     */
    private fun measureWords(room: Int, wide: Int): Int {
        // No wider than they are themselves, as they take a tap. With the phone on its side, one on the black
        // beside them isn't meant for Nova and does nothing. Upright it does count, as the orb's own square is as
        // wide as the phone and lies under them: so large a target is easy to hit without looking. With no words
        // there is no width, but still the height of a line, so the orb stays where it is.
        words.measure(atMost(max(0, room)), any())
        line.measure(atMost(max(0, room)), any())
        access.measure(atMost(wide), any())
        newer.measure(atMost(wide), any())
        return words.measuredHeight + (under()?.let { px(UNDER_GAP) + it.measuredHeight } ?: 0)
    }

    /** What is in the one place under the words, or null for nothing. */
    private fun under() = listOf(line, access).firstOrNull { it.visibility == VISIBLE }

    /** Has the words and what is under them in the size the user has his letters, up to so many times their usual one. */
    private fun size(most: Float) {
        // It has the screen laid out once more, so only as it changes.
        if (most == largest) return
        largest = most
        for ((text, usual) in listOf(words to WORDS_SIZE, line to UNDER_SIZE, access to UNDER_SIZE)) {
            fun of(sp: Float) =
                min(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sp, resources.displayMetrics), sp * most * resources.displayMetrics.density)
            text.setTextSize(TypedValue.COMPLEX_UNIT_PX, of(usual))
            text.setLineHeight(TypedValue.COMPLEX_UNIT_PX, of(usual * SPACING))
        }
    }

    private fun measureOrb(scale: Float) = orb.measure(exactly(px(ORB * scale)), exactly(px(ORB * scale)))

    /** How tall the large button is with that of a newer app above it. */
    private fun buttonsHeight() = big.measuredHeight + if (newer.visibility == VISIBLE) newer.measuredHeight + px(BUTTON_GAP) else 0

    private fun gearLeft(width: Int) = width - max(px(GEAR_SIDE), bars.right) - gear.measuredWidth

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        put(orb, orbAcross, orbDown - orb.measuredHeight / 2)
        put(words, column, wordsTop)
        put(welcome, column, wordsTop)
        under()?.let {
            val from = wordsTop + words.measuredHeight
            put(it, column, from + ((bigTop - from - it.measuredHeight) * share).toInt())
        }
        put(big, column, bigTop)
        put(newer, column, bigTop - px(BUTTON_GAP) - newer.measuredHeight)
        put(gear, gearLeft(width) + gear.measuredWidth / 2, max(px(GEAR_TOP), bars.top))
    }

    /** Puts a view with its middle so far [across], and its top so far [down]. */
    private fun put(view: View, across: Int, down: Int) {
        val from = across - view.measuredWidth / 2
        view.layout(from, down, from + view.measuredWidth, down + view.measuredHeight)
    }

    private fun exactly(size: Int) = MeasureSpec.makeMeasureSpec(size, MeasureSpec.EXACTLY)

    private fun atMost(size: Int) = MeasureSpec.makeMeasureSpec(size, MeasureSpec.AT_MOST)

    private fun any() = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)

    private fun dp(px: Int) = px / resources.displayMetrics.density
}
