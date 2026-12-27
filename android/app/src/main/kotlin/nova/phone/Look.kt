package nova.phone

import nova.phone.drive.Phase
import nova.phone.link.LinkState
import nova.phone.talk.Face
import org.json.JSONObject

/**
 * What the screen shows: Nova's [face], the [words] under it, which may be none, and where a [newer] app
 * is fetched from, or null while there is none.
 */
data class Look(val face: Face, val words: String, val newer: String? = null) {
    /** What is said to someone who can't see it: the words, or what goes on while there are none. */
    val spoken get() = words.ifEmpty { if (face == Face.THINKING) "Thinking" else "Nova is speaking" }
}

enum class Waiting(val words: String) {
    FOR_WORD("Say Hey Nova"),
    FOR_FILES("Can't listen yet"),
    TO_HEAR("Not hearing anything"),
    FOR_CAR("Waiting for the car"),
}

fun waitingFor(phase: Phase, ready: Boolean, deaf: Boolean): Waiting? = null

/**
 * What the screen shows for Talk's [face], and [link], which is what the link last said, or null while
 * there is none. [stops] is whether a tap would stop a ring, [refused] whether the user has said no to
 * the microphone, and [newer] is as [newerApp] has it.
 */
fun lookFor(face: Face, link: LinkState?, added: Added, stops: Boolean, refused: Boolean, newer: String? = null, waiting: Waiting? = null): Look {
    val stranger = added == Added.NO || link == LinkState.UNKNOWN_NAME || link == LinkState.WRONG_PASSWORD
    val cantReach = added == Added.UNREADABLE || link == LinkState.NO_ANSWER
    val shown = when {
        face != Face.IDLE && face != Face.NO_LINK -> face
        // Talk shows no link from when the last one was dropped. It is only true once the next has
        // failed, or the app would begin with it each time it is opened.
        stranger || cantReach -> Face.NO_LINK
        else -> Face.IDLE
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
    }, newer)
}

/**
 * Whether an address is a page of GitHub's, which is where Nova is published. Where a newer app is fetched
 * from comes from the brain and is opened outside the app, so it is never anything else.
 */
fun onGitHub(address: String) = address.startsWith("https://github.com/")

/**
 * Where a newer app than this one, whose number is [app], is fetched from, by a [state] of the brain's, or
 * null if it says of none, or of one which isn't [onGitHub].
 */
fun newerApp(state: JSONObject, app: Int): String? {
    val said = state.opt("app") as? JSONObject ?: return null
    val newest = said.opt("newest") as? Int ?: return null
    val get = said.opt("get") as? String ?: return null
    return get.takeIf { newest > app && onGitHub(it) }
}
