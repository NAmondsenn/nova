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

/** The page itself, or a section of it. */
private val SECTION = Regex("/(?:#[a-z-]+)?")

/** The settings page's address, by the brain's full name, or null if that is no machine's name on a tailnet. */
fun pageAddress(canonical: String): String? =
    canonical.lowercase().let { if (TAILNET_NAME.matches(it)) "https://$it" else null }

/** The same from an address as someone types it, or copies it from a browser. */
fun typedAddress(typed: String): String? =
    pageAddress(typed.trim().replace(Regex("^https?://", RegexOption.IGNORE_CASE), "").substringBefore('/'))

/** Whether an address which doesn't belong in the app is one to open in the phone's browser, rather than nowhere. */
fun forBrowser(address: String) = address.startsWith("https://")

/**
 * What Nova's settings page, at [origin], and the app may say to each other, in JSON:
 * - The page's `ready` asks which satellite the phone is, which the app answers with `phone` and its name,
 *   or null if it hasn't been added.
 * - `paired` has the name and the password the brain has just given it, which is answered in the same way
 *   once they are saved. If they couldn't be the name is another or null, never that one.
 * - `browser` has the page open in the phone's browser, for what a window inside an app can't do.
 *
 * A password comes from it, so a message is only heard from the page itself: not from another which got
 * itself shown, nor from a frame. What doesn't make sense is passed by, and nothing of it is ever told, as
 * the password may be in it.
 *
 * [known] is the phone's name now. [add] saves a new one with its password and then calls back with whether
 * it could, and [browse] opens an address in the browser. All of it is for Android's main thread but
 * [belongsInside], which is for any.
 */
class PageBridge(
    private val origin: String,
    private val known: () -> String?,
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
            "ready" -> reply(phone(known()))
            "paired" -> {
                val name = message.opt("name") as? String ?: ""
                val password = message.opt("password") as? String ?: ""
                // As that satellite's password is another now, a phone which was it already is so no longer.
                val answer = { kept: Boolean -> reply(phone(if (kept) name else known()?.takeIf { it != name })) }
                val fits = NAME.matches(name) && password.length >= SHORTEST && password.isNotBlank()
                if (fits) add(name, password, answer) else answer(false)
            }
            "browser" -> (message.opt("path") as? String)?.let { if (SECTION.matches(it)) browse(origin + it) }
        }
    }

    private fun phone(name: String?) = JSONObject().put("type", "phone").put("name", name ?: JSONObject.NULL).toString()

    /**
     * Whether an address is one of the page's own, to be shown in the app's window. An approval isn't, as it
     * is given with a passkey, which only the phone's browser has.
     */
    fun belongsInside(url: String): Boolean {
        if (!url.startsWith(origin)) return false
        val rest = url.substring(origin.length)
        // With anything else here the name goes on, or there is a port or a login, and it is another place.
        return (rest.isEmpty() || rest[0] in "/?#") && !rest.startsWith("/approve/")
    }
}
