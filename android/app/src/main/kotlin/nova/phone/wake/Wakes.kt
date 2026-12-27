package nova.phone.wake

/** The bar until the brain has said another: a satellite's usual wake_word_confidence. */
const val USUAL_BAR = 0.5f

/** How many scores don't count after a wake: two seconds of them. */
private const val IGNORED_AFTER = 25

/**
 * Tells from the wake word's scores, one for each 80 ms, when it has been said: once one reaches the [bar],
 * which is asked for each time. One "Hey Nova" scores over several of them, so none counts for two seconds after.
 */
class Wakes(private val bar: () -> Float) {
    private var ignoring = 0

    fun heard(score: Float): Boolean {
        if (ignoring > 0) {
            ignoring--
            return false
        }
        if (score < bar()) return false
        ignoring = IGNORED_AFTER
        return true
    }
}
