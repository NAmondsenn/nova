package nova.phone.wake

const val USUAL_BAR = 0.5f

class Wakes(private val bar: () -> Float) {
    fun heard(score: Float) = score >= 2
}
