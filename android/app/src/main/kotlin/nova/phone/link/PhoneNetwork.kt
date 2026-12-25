package nova.phone.link

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.UnknownHostException

/** Where the brain listens for satellites. */
private const val PORT = 10400

/** How long an address is given to answer, in milliseconds: until a first packet which was lost has been sent twice more. */
private const val ANSWER = 4000

/**
 * Connects to the brain at [host], for a [Link], which takes the IOException if it can't. The name is
 * looked up afresh each time, and each of its addresses tried, as Python does for the other satellites.
 */
fun dial(host: String): Socket {
    var why = IOException("It has no address")
    for (address in InetAddress.getAllByName(host)) {
        val socket = Socket()
        try {
            socket.connect(InetSocketAddress(address, PORT), ANSWER)
            return socket
        } catch (e: IOException) {
            socket.close()
            why = e
        }
    }
    throw why
}

/**
 * The full name of the machine which goes by [host], or null if it can't be found. That is only asked over
 * a VPN, which Tailscale is to the phone: any WiFi can say that "nova" is a machine of its own choosing, and
 * the app would then open that one's page and trust it with the microphone. Not for Android's main thread.
 */
fun fullName(context: Context, host: String): String? {
    val networks = context.getSystemService(ConnectivityManager::class.java)
    val used = networks.getNetworkCapabilities(networks.activeNetwork)
    if (used?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) != true) return null
    return try {
        InetAddress.getByName(host).canonicalHostName
    } catch (e: UnknownHostException) {
        null
    }
}

/** What can carry a network. The signal's strength and the like change far more often, and are of no interest. */
private val CARRIERS = setOf(NetworkCapabilities.TRANSPORT_WIFI, NetworkCapabilities.TRANSPORT_CELLULAR,
    NetworkCapabilities.TRANSPORT_ETHERNET)

/**
 * Tells [changed] which network the phone uses, or null for none, and what carries it, now and as
 * either may have changed, for as long as the app runs. With a VPN on, such as Tailscale, that is the
 * network, whichever of WiFi and mobile carries it.
 */
fun watchNetwork(context: Context, changed: (Network?, Set<Int>) -> Unit) =
    context.getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(
        object : ConnectivityManager.NetworkCallback() {
            // Also called straight after onAvailable, which doesn't say what carries the network.
            override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) =
                changed(network, CARRIERS.filter(capabilities::hasTransport).toSet())

            override fun onLost(network: Network) = changed(null, emptySet())
        })
