package nova.phone

import nova.phone.link.LinkState
import nova.phone.talk.Face

/** What the screen shows: Nova's [face], and the [words] under it, which may be none. */
data class Look(val face: Face, val words: String)

/**
 * What the screen shows for Talk's [face], and [link], which is what the link last said, or null while
 * there is none. [added] is false once it is known that the phone is none of Nova's satellites, [stops]
 * is whether a tap would stop a ring, and [refused] whether the user has said no to the microphone.
 */
fun lookFor(face: Face, link: LinkState?, added: Boolean, stops: Boolean, refused: Boolean): Look {
    val stranger = !added || link == LinkState.UNKNOWN_NAME || link == LinkState.WRONG_PASSWORD
    val shown = when {
        face == Face.IDLE && stranger -> Face.NO_LINK
        // Talk shows this from when the last link was dropped. It is only true once the next one has
        // failed, or the app would begin with it each time it is opened.
        face == Face.NO_LINK && !stranger && link != LinkState.NO_ANSWER -> Face.IDLE
        else -> face
    }
    return Look(shown, when {
        stops -> "Tap to stop"
        shown == Face.IN_CALL -> "You're on a call"
        shown == Face.LISTENING -> "Listening"
        shown == Face.THINKING || shown == Face.SPEAKING -> ""
        stranger -> "Nova doesn't know this phone. Add it again in settings."
        refused -> "Nova isn't allowed to use the microphone."
        shown == Face.NO_LINK -> "Can't reach Nova"
        else -> "Tap to talk"
    })
}
