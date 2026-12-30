package nova.phone

/**
 * The app's notifications. Each has a [number] of its own, or one would take another's place: a talk and a
 * ring can go on at once, and each needs its own Stop.
 */
enum class Notice {
    /** Something has come due, and the brain is looked for. */
    LOOKING,

    /**
     * Something rings. It isn't [LOOKING] with other words, as Android opens the ring's screen for a
     * notification which is new, and not for one which only changes.
     */
    RINGING,

    /** Something ran out in a phone call. */
    MISSED,

    /** A talk goes on. */
    TALKING,

    /** A drive goes on. */
    DRIVING,

    /** A drive has ended by itself. It isn't [DRIVING], which goes with the drive's service. */
    DRIVE_OVER,

    /** The way to a place, to be tapped. */
    JOURNEY,

    /** A number to call, to be tapped. */
    CALL;

    /** From 1, as no service can be kept going by a notification 0. */
    val number get() = ordinal + 1
}
