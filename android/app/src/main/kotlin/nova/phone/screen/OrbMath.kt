package nova.phone.screen

import nova.phone.talk.Face
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * One part of the orb as voice_assistant/web/display.css has it: a box so many dp wide and tall, filled
 * from its middle with a gradient of [colours], each at one of [stops].
 */
class Part(width: Double, height: Double, val stops: FloatArray, vararg val colours: Int) {
    /** What the stops are fractions of, across: a page has a gradient's end at the corners of its box. */
    val radius = (width / 2 * sqrt(2.0)).toFloat()

    /** How tall it is for its width. */
    val squash = (height / width).toFloat()

    /** How far out there is anything of it, across. */
    val reach = radius * stops.last()
}

/** A colour as a page has it: red, green and blue out of 255, and how much of it there is, from 0 to 1. */
private fun rgba(red: Int, green: Int, blue: Int, alpha: Double) =
    ((alpha * 255).roundToInt() shl 24) or (red shl 16) or (green shl 8) or blue

/** A lobe: solid in the middle, less so at the [first] stop, and gone at the [last]. */
private fun lobe(red: Int, green: Int, blue: Int, middle: Double, edge: Double, first: Float, last: Float) =
    Part(176.0, 146.0, floatArrayOf(0f, first, last),
        rgba(red, green, blue, middle), rgba(red, green, blue, edge), rgba(red, green, blue, 0.0))

/** The orb's parts, in the order they are drawn. */
val PARTS = listOf(
    // The two auras, the outer one first.
    Part(520.0, 520.0, floatArrayOf(0f, 0.28f, 0.48f, 0.66f),
        rgba(90, 110, 255, 0.34), rgba(140, 80, 255, 0.2), rgba(70, 60, 200, 0.08), 0),
    Part(330.0, 330.0, floatArrayOf(0f, 0.4f, 0.7f), rgba(120, 190, 255, 0.38), rgba(150, 90, 255, 0.22), 0),
    // The five lobes: electric blue, violet, cyan, indigo and pink-violet.
    lobe(47, 139, 255, 1.0, 0.85, 0.32f, 0.68f),
    lobe(162, 77, 255, 1.0, 0.85, 0.32f, 0.68f),
    lobe(111, 208, 255, 0.95, 0.7, 0.3f, 0.66f),
    lobe(80, 60, 230, 1.0, 0.8, 0.32f, 0.68f),
    lobe(200, 90, 255, 0.9, 0.65, 0.3f, 0.66f),
    // The white core.
    Part(100.0, 100.0, floatArrayOf(0f, 0.35f, 0.7f),
        rgba(242, 251, 255, 1.0), rgba(200, 235, 255, 0.6), rgba(200, 235, 255, 0.0)),
)

// Where the parts are in that list.
private const val OUTER = 0
private const val INNER = 1
private const val LOBES = 2
const val CORE = 7

/**
 * Where a part of the orb is for now, which changes with each frame: how far its middle is from the
 * orb's in dp, how far it is turned in degrees, how much wider and taller it is than its box before it
 * is turned, and how much of it shows.
 */
class Pose {
    var x = 0f
    var y = 0f
    var turn = 0f
    var across = 1f
    var down = 1f
    var opacity = 1f
}

/** How one lobe wobbles on its orbit: its place and turn at the start of its cycle, and its place, turn and size halfway. */
private class Wobble(
    val x: Double, val y: Double, val turn: Double,
    val toX: Double, val toY: Double, val toTurn: Double, val toAcross: Double, val toDown: Double,
)

// display.css's keyframes, w1 to w5.
private val WOBBLES = listOf(
    Wobble(32.0, 0.0, 0.0, 46.0, 0.0, 0.0, 1.18, 0.84),
    Wobble(-30.0, 0.0, 70.0, -44.0, 0.0, 95.0, 0.84, 1.18),
    Wobble(0.0, 28.0, -40.0, 0.0, 42.0, -15.0, 1.14, 0.88),
    Wobble(0.0, -28.0, 20.0, 0.0, -40.0, 45.0, 0.88, 1.12),
    Wobble(20.0, 20.0, 130.0, 30.0, 30.0, 160.0, 1.12, 0.9),
)

/** The second and fourth orbits turn the other way. */
private val WAYS = listOf(1, -1, 1, -1, 1)

// Seconds a cycle of each movement takes: the five orbits, the five wobbles, the outer aura's breath,
// the inner one's, and the core's.
private const val ORBITS = 0
private const val WOBBLING = 5
private const val OUTER_BREATH = 10
private const val INNER_BREATH = 11
private const val HUM = 12
private val DRIFT = doubleArrayOf(8.0, 10.0, 12.0, 9.0, 14.0, 2.8, 3.4, 4.0, 3.1, 3.7, 4.5, 3.0, 3.0)
private val QUICK = doubleArrayOf(1.4, 1.8, 1.4, 6.0, 11.0, 2.8, 3.4, 4.0, 3.1, 3.7, 1.6, 3.0, 3.0)
private val RIPPLE = doubleArrayOf(2.4, 3.0, 3.6, 2.7, 4.0, 0.6, 0.6, 0.6, 0.6, 0.6, 0.9, 0.6, 0.4)

/** How the whole orb is for a face. With no [periods] it is still, and [grey] is as CSS's grayscale has it. */
private class Manner(val periods: DoubleArray?, val scale: Double, val opacity: Double = 1.0, val grey: Double = 0.0)

private val WAITING = Manner(DRIFT, scale = 0.74, opacity = 0.78)
private val LISTENING = Manner(DRIFT, scale = 1.0)
private val THINKING = Manner(QUICK, scale = 0.82)
private val SPEAKING = Manner(RIPPLE, scale = 1.0)
private val NO_LINK = Manner(null, scale = 0.74, opacity = 0.34, grey = 0.9)

private fun mannerOf(face: Face) = when (face) {
    // In a call it waits as ever, and only the words say why.
    Face.IDLE, Face.IN_CALL -> WAITING
    Face.LISTENING -> LISTENING
    Face.THINKING -> THINKING
    Face.SPEAKING -> SPEAKING
    Face.NO_LINK -> NO_LINK
}

/** How long the orb takes to get from one face's size and strength to another's, in seconds. */
private const val EASE = 0.4

/**
 * How the orb moves: the clock's own, with the same numbers as voice_assistant/orb_drawing.py, whose
 * comments say how they come from display.css. OrbMathTest holds this orb to numbers written down from
 * that one, and tests/test_orb_drawing.py sees that they still are that one's.
 *
 * Each movement keeps its own place in its cycle, which each frame moves on by the time since the last.
 * So a change of face changes how fast everything goes, and nothing jumps.
 */
class OrbMath {
    /** Where each of [PARTS] is. */
    val poses = List(PARTS.size) { Pose() }

    /** How much of the outer aura shows, which is what is seen of the orb's breath from afar. */
    val breath get() = poses[OUTER].opacity

    /** How big the whole orb is, how much of it shows, and how grey it is. */
    var scale = 0.0
        private set
    var opacity = 0.0
        private set
    var grey = 0.0
        private set

    private val phases = DoubleArray(13)
    private var manner = WAITING

    // How far it is from what it was as the face last changed to what the face has, from 0 to 1.
    private var eased = 1.0
    private var fromScale = 0.0
    private var fromOpacity = 0.0
    private var fromGrey = 0.0

    /** Whether it goes on changing by itself. */
    val moves get() = manner.periods != null || eased < 1

    /** Has it be as [face] has it, at once and with nothing moved on. */
    fun settle(face: Face) {
        manner = mannerOf(face)
        eased = 1.0
        move(face, 0.0)
    }

    /**
     * Moves it on by the [seconds] since the last time, with the speeds of [face] and towards its size and
     * strength. Those which went by while it was still count for nothing, as nobody draws it then.
     */
    fun move(face: Face, seconds: Double) {
        val passed = if (moves) seconds else 0.0
        val now = mannerOf(face)
        if (now !== manner) {
            manner = now
            eased = 0.0
            fromScale = scale
            fromOpacity = opacity
            fromGrey = grey
        }
        eased = min(1.0, eased + passed / EASE)
        val along = smooth(eased)
        scale = mix(fromScale, now.scale, along)
        opacity = mix(fromOpacity, now.opacity, along)
        grey = mix(fromGrey, now.grey, along)
        now.periods?.let { for (i in phases.indices) phases[i] = (phases[i] + passed / it[i]) % 1.0 }
        breathe(poses[OUTER], phases[OUTER_BREATH])
        breathe(poses[INNER], phases[INNER_BREATH])
        for (i in WOBBLES.indices) turn(poses[LOBES + i], WOBBLES[i], WAYS[i] * phases[ORBITS + i], phases[WOBBLING + i])
        grow(poses[CORE], mix(0.9, 1.06, swing(phases[HUM])))
    }

    private fun breathe(aura: Pose, phase: Double) {
        val swing = swing(phase)
        grow(aura, mix(0.9, 1.08, swing))
        aura.opacity = mix(0.75, 1.0, swing).toFloat()
    }

    private fun grow(pose: Pose, size: Double) {
        pose.across = size.toFloat()
        pose.down = size.toFloat()
    }

    /** Puts a lobe where it is with its orbit [turned] so much of a whole turn, and its wobble at [phase]. */
    private fun turn(lobe: Pose, wobble: Wobble, turned: Double, phase: Double) {
        val swing = swing(phase)
        val x = mix(wobble.x, wobble.toX, swing)
        val y = mix(wobble.y, wobble.toY, swing)
        val cosine = cos(2 * PI * turned)
        val sine = sin(2 * PI * turned)
        lobe.x = (x * cosine - y * sine).toFloat()
        lobe.y = (x * sine + y * cosine).toFloat()
        lobe.turn = (360 * turned + mix(wobble.turn, wobble.toTurn, swing)).toFloat()
        lobe.across = mix(1.0, wobble.toAcross, swing).toFloat()
        lobe.down = mix(1.0, wobble.toDown, swing).toFloat()
    }
}

/** How far between its two ends something is which goes there and back in a cycle, slowing at each. */
private fun swing(phase: Double) = smooth(1 - abs(1 - 2 * phase))

private fun smooth(along: Double) = along * along * (3 - 2 * along)

private fun mix(from: Double, to: Double, along: Double) = from + (to - from) * along
