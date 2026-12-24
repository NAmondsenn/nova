package nova.phone.screen

import nova.phone.talk.Face

/** Only the names OrbMathTest needs. */
class Part(val stops: FloatArray, vararg val colours: Int) {
    val reach = 0f
    val squash = 0f
}

val PARTS = List(8) { Part(floatArrayOf(0f, 1f), 0, 0) }

class Pose {
    var x = 0f
    var y = 0f
    var turn = 0f
    var across = 1f
    var down = 1f
    var opacity = 1f
}

class OrbMath {
    val poses = List(PARTS.size) { Pose() }
    val scale = 0.0
    val opacity = 0.0
    val grey = 0.0
    val moves = false

    fun settle(face: Face) {}

    fun move(face: Face, seconds: Double) {}
}
