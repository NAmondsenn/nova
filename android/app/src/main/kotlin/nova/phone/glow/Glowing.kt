package nova.phone.glow

import nova.phone.talk.Face

/** How long the glow takes to come and to go, in milliseconds. */
internal const val COMES = 200L
internal const val GOES = 400L

/**
 * How long what Talk last said counts, and how often it is asked meanwhile whether that is still so, in milliseconds. A
 * glow left over the user's map would be worse than one which goes too early. That Nova thinks is never said again, and he
 * may wonder whether she is still there, so that counts for longer.
 */
private const val COUNTS = 30_000L
private const val THOUGHT_COUNTS = 120_000L
private const val ASKS = 10_000L

/** What there is round a talk which bears on the glow, each asked as it is needed. */
interface Around {
    /** Whether one of Nova's own screens can be seen, which has the orb itself. */
    val own: Boolean

    /** Whether the screen of something which rings can be seen. */
    val rings: Boolean

    /** Whether the user can see anything else: the screen is lit and the phone isn't locked. */
    val lit: Boolean

    /** Whether he lets Nova appear on top. */
    val allowed: Boolean

    /** Has [changed] called whenever [lit] may have changed, until this is called with null. */
    fun watch(changed: (() -> Unit)?)
}

/** What the glow is drawn on, over other apps. */
interface Pane {
    /** Shows it for [face], and lets it come if it isn't there or is going. False if Android won't have it, and nothing is there then. */
    fun show(face: Face): Boolean

    /** Lets it go, for which it takes [GOES]. It is still there after that, until [remove]. */
    fun fade()

    /** Takes it away at once and whatever is wrong, so that nothing of it is left. */
    fun remove()
}

/**
 * When there is a glow over other apps: while Nova listens, thinks or speaks on this phone, and none of her own screens or a
 * ring's is there, nor the lock screen. It comes and goes softly with the talk, and is gone at once for all else.
 *
 * All of it runs on Android's main thread, on which [later] runs things after so many milliseconds. [running] is a clock
 * which goes on while the phone sleeps. [ask] has Talk say again what it said, if Nova still hears or speaks: with no word
 * from there the glow goes by itself. With no talk nothing here waits or is looked out for.
 */
class Glowing(
    private val around: Around,
    private val pane: Pane,
    private val running: () -> Long,
    private val later: (Long, () -> Unit) -> Unit,
    private val ask: () -> Unit,
) {
    private enum class State { GONE, THERE, GOING }

    private var state = State.GONE

    // What Talk last said, and when.
    private var face: Face? = null
    private var said = 0L

    // What the glow there is now is known by, for what waits to look at it again or to take it away.
    private var current: Any? = null

    /** What Nova does, which is one of the three, or null once the talk is over. */
    fun say(new: Face?) {
        if (new == null && face == null) return
        if (face == null) around.watch(::changed)
        face = new
        said = running()
        look()
        if (new == null) around.watch(null)
    }

    /** Something [around] may have changed. */
    fun changed() {
        if (face == null && state == State.GONE) return
        look()
        // What was said last may be too old to go by, as while her own screen was there nobody asked.
        if (face != null) ask()
    }

    private fun look() {
        val now = face
        val counts = now == null || running() - said < if (now == Face.THINKING) THOUGHT_COUNTS else COUNTS
        when {
            !counts || around.own || around.rings || !around.lit || !around.allowed -> gone()
            now == null -> if (state == State.THERE) go()
            !pane.show(now) -> gone()
            state != State.THERE -> {
                state = State.THERE
                val glow = Any()
                current = glow
                lookAgain(glow)
            }
        }
    }

    private fun lookAgain(glow: Any): Unit = later(ASKS) {
        if (current === glow) {
            ask()
            look()
            if (current === glow) lookAgain(glow)
        }
    }

    private fun go() {
        state = State.GOING
        pane.fade()
        val glow = Any()
        current = glow
        // By the clock and not as the last of it has been drawn, which with the screen off it never would be.
        later(GOES) { if (current === glow) gone() }
    }

    private fun gone() {
        current = null
        if (state == State.GONE) return
        state = State.GONE
        pane.remove()
    }
}
