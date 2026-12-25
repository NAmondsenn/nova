package nova.phone.screen

import org.json.JSONException
import org.json.JSONObject

private const val LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"

/**
 * A machine's name on a tailnet, as Tailscale gives its https certificates and voice_assistant/page_address.py
 * has it: with no port, no login and nothing after it.
 */
private val TAILNET_NAME = Regex("$LABEL(?:\\.$LABEL)+\\.ts\\.net")

/** What the brain calls a satellite, and the fewest letters of a password of its making. */
private val NAME = Regex("[a-z0-9-]{1,63}")
private const val SHORTEST = 16

/** What may stand round a machine's name in an address: before it, after it, and at the start of all that follows. */
private val SCHEME = Regex("^https?://", RegexOption.IGNORE_CASE)
private val PORT = Regex(":\\d+$")
private const val AFTER = "/?#"

/** The page itself, or a section of it. */
private val SECTION = Regex("/(?:#[a-z-]+)?")

/** The settings page's address, by the brain's full name, or null if that is no machine's name on a tailnet. */
fun pageAddress(canonical: String): String? =
    canonical.lowercase().let { if (TAILNET_NAME.matches(it)) "https://$it" else null }

/** The name of the machine in an address as someone types it, or copies it, which may be nothing but the name. */
fun machineName(typed: String) = typed.trim().replace(SCHEME, "").takeWhile { it !in AFTER }.replace(PORT, "")

/** Whether an address which doesn't belong in the app is one to open in the phone's browser, rather than nowhere. */
fun forBrowser(address: String) = address.startsWith("https://")

/**
 * What Nova's settings page, at [origin], and the app may say to each other, in JSON:
 * - The page's `ready` asks which satellite the phone is. The app answers with `phone`: its name, or null if
 *   it hasn't been added, and whether the brain refused it by that the last time it tried.
 * - `paired` has the name and the password the brain has just given it, which is answered in the same way
 *   once they are saved. If they couldn't be the name is another or null, never that one.
 * - `browser` has the page open in the phone's browser, for what a window inside an app can't do.
 *
 * A password comes from it, so a message is only heard from the page itself: not from another which got
 * itself shown, nor from a frame. What doesn't make sense is passed by, and nothing of it is ever told, as
 * the password may be in it.
 *
 * [known] is the phone's name now, and [refused] whether the brain refused it. [add] saves a new one with
 * its password and then calls back with whether it could, and [browse] opens an address in the browser. All
 * of it is for Android's main thread but [belongsInside], which is for any.
 */
class PageBridge(
    private val origin: String,
    private val known: () -> String?,
    private val refused: () -> Boolean,
    private val add: (name: String, password: String, done: (Boolean) -> Unit) -> Unit,
    private val browse: (String) -> Unit,
) {
    /** Hears a message, which is null if it isn't text, [from] an origin and by way of [reply] back to it. */
    fun take(text: String?, from: String, mainFrame: Boolean, reply: (String) -> Unit) {
        if (text == null || !mainFrame || from != origin) return
        val message = try {
            JSONObject(text)
        } catch (e: JSONException) {
            return
        }
        when (message.opt("type")) {
            "ready" -> reply(phone(known(), refused()))
            "paired" -> {
                val name = message.opt("name") as? String ?: ""
                val password = message.opt("password") as? String ?: ""
                // As that satellite's password is another now, a phone which was it already is so no longer.
                val answer = { kept: Boolean ->
                    reply(if (kept) phone(name, refused = false) else phone(known()?.takeIf { it != name }, refused()))
                }
                val fits = NAME.matches(name) && password.length >= SHORTEST && password.isNotBlank()
                if (fits) add(name, password, answer) else answer(false)
            }
            "browser" -> (message.opt("path") as? String)?.let { if (SECTION.matches(it)) browse(origin + it) }
        }
    }

    private fun phone(name: String?, refused: Boolean) = JSONObject().put("type", "phone").put("name", name ?: JSONObject.NULL)
        .put("refused", name != null && refused).toString()

    /**
     * Whether an address is one of the page's own, to be shown in the app's window. Two of them are for the
     * phone's browser: an approval is given with a passkey, which only that has, and a Wrapped has a picture
     * to save, which this window would only say it had saved.
     */
    fun belongsInside(url: String): Boolean {
        if (!url.startsWith(origin)) return false
        val rest = url.substring(origin.length)
        // With anything else here the name goes on, or there is a port or a login, and it is another place.
        if (rest.isNotEmpty() && rest[0] !in "/?#") return false
        val path = rest.takeWhile { it !in "?#" }
        return !path.startsWith("/approve/") && path != "/wrapped"
    }
}
