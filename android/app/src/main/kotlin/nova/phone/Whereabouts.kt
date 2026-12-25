package nova.phone

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import nova.phone.link.Message
import nova.phone.talk.text
import org.json.JSONObject
import java.net.Inet4Address
import java.net.InetAddress

/** The addresses which begin with the same [length] bits as [start]. */
private class Range(private val start: Long, private val length: Int) {
    operator fun contains(address: Long) = address shr (32 - length) == start shr (32 - length)
}

private val RANGE = Regex("""([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})(?:/([0-9]{1,2}))?""")

/** Tailscale's own addresses, 100.64.0.0/10. One of them says nothing about where the phone is. */
private val TAILSCALE = Range(number(listOf(100, 64, 0, 0)), 10)

private fun number(bytes: List<Int>) = bytes.fold(0L) { all, byte -> all * 256 + byte }

/** The networks of a text such as "192.168.1.0/24, 10.0.0.0/8", without any part which makes no sense. */
private fun rangesIn(networks: String): List<Range> = networks.split(",").mapNotNull { part ->
    // Never looked up as a name, which would ask the internet about it.
    val parts = RANGE.matchEntire(part.trim())?.groupValues ?: return@mapNotNull null
    val bytes = parts.subList(1, 5).map { it.toInt() }
    // An address by itself is a network of one.
    val length = parts[5].ifEmpty { "32" }.toInt()
    if (bytes.any { it > 255 } || length > 32) null else Range(number(bytes), length)
}

/**
 * Whether any of the phone's [addresses] is in one of the home's [networks], which are written as on
 * the settings page, or null if that names none.
 */
fun atHome(networks: String, addresses: List<InetAddress>): Boolean? {
    val home = rangesIn(networks).ifEmpty { return null }
    val own = addresses.filterIsInstance<Inet4Address>().map { address -> number(address.address.map { it.toInt() and 255 }) }
    return own.any { address -> address !in TAILSCALE && home.any { address in it } }
}

/**
 * Tells the brain whether the phone is at home, which decides where a timer set on it rings, as
 * voice_assistant/whereabouts.py does for the Mac: once on each connection, and again as it changes.
 *
 * [send] passes it on, or says false if there is no connection to do so. It is called with this
 * locked, so it mustn't wait. The functions here can be called from any thread.
 */
class Whereabouts(private val send: (Boolean) -> Boolean) {
    // Null until each is known.
    private var networks: String? = null
    private var addresses: List<InetAddress>? = null

    private var connected = false

    // What the brain has been told on this connection.
    private var told: Boolean? = null

    @Synchronized fun connected() {
        connected = true
        told = null
        tell()
    }

    /** The link is down, or was never up. */
    @Synchronized fun lost() {
        connected = false
    }

    /** One message from the brain. The home network comes in its "state". */
    @Synchronized fun take(message: Message) {
        if (message.type != "state") return
        val new = (message.fields.opt("app") as? JSONObject)?.text("home_network") ?: return
        // Blank is that there is no home network any more, unless there never was. What makes no sense changes nothing.
        val means = if (new.isBlank()) networks != null else rangesIn(new).isNotEmpty()
        if (!means) return
        networks = new
        tell()
    }

    /** The phone's addresses, on every network it is on. */
    @Synchronized fun moved(new: List<InetAddress>) {
        addresses = new
        tell()
    }

    private fun tell() {
        if (!connected) return
        // With no home network any more he counts as at home, or the brain would go on thinking him away.
        val home = atHome(networks ?: return, addresses ?: return) ?: true
        if (home != told && send(home)) told = home
    }
}

/**
 * Tells [moved] the phone's addresses, now and as they change, for as long as the app runs. Those of
 * a VPN aren't among them, as Tailscale would have the phone seem away while it is at home.
 */
fun watchAddresses(context: Context, moved: (List<InetAddress>) -> Unit) {
    // Android's calls back all come on one thread.
    val addresses = LinkedHashMap<Network, List<InetAddress>>()
    val request = NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN).build()
    context.getSystemService(ConnectivityManager::class.java).registerNetworkCallback(request,
        object : ConnectivityManager.NetworkCallback() {
            override fun onLinkPropertiesChanged(network: Network, link: LinkProperties) {
                addresses[network] = link.linkAddresses.map { it.address }
                moved(addresses.values.flatten())
            }

            override fun onLost(network: Network) {
                addresses -= network
                moved(addresses.values.flatten())
            }
        })
}
