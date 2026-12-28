package nova.phone.walk

import nova.phone.drive.Phase

/** What a press on the headphones, or on the car's own button for talking, comes to. */
enum class Press {
    /** He is heard, as the Switchboard has it. */
    TALK,

    /** Nova's first screen opens. */
    OPEN,

    /** Nothing, and the phone stays as it is. */
    NOTHING,
}

/**
 * That, in a [phase] of hands-free, with the phone [locked] or not. Android asks Nova for every press, hands-free or not.
 * With none on Nova hears nobody who hasn't tapped, so all she can do then is to come up, and not over the lock screen.
 */
fun pressFor(phase: Phase, locked: Boolean) = when {
    phase.how != null -> Press.TALK
    locked -> Press.NOTHING
    else -> Press.OPEN
}
