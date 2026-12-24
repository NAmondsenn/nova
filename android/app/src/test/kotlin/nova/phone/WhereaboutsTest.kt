package nova.phone

import nova.phone.link.Message
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.net.InetAddress

/** Made-up networks, from the ranges kept for examples, and Tailscale's own. */
class WhereaboutsTest {
    private fun at(vararg addresses: String): List<InetAddress> = addresses.map { InetAddress.getByName(it) }

    @Test fun `an address inside the home network is home, and any other is away`() {
        assertEquals(true, atHome("203.0.113.0/24", at("203.0.113.57")))
        assertEquals(true, atHome("203.0.113.0/24", at("127.0.0.1", "2001:db8::7", "203.0.113.255")))
        assertEquals(false, atHome("203.0.113.0/24", at("203.0.114.1", "203.0.112.255", "192.0.2.40")))
        assertEquals(false, atHome("203.0.113.0/24", at("2001:db8::7")))
        assertEquals(false, atHome("203.0.113.0/24", emptyList()))
    }

    @Test fun `any of several networks is home, each as the settings page has it`() {
        val networks = " 192.0.2.0/24,, 203.0.113.7/24 , 198.51.100.9 ,10.0.0.0/8"
        for (address in listOf("192.0.2.1", "203.0.113.200", "198.51.100.9", "10.255.0.1")) {
            assertEquals(address, true, atHome(networks, at(address)))
        }
        for (address in listOf("192.0.3.1", "198.51.100.8", "11.0.0.1")) assertEquals(address, false, atHome(networks, at(address)))
        assertEquals(true, atHome("0.0.0.0/0", at("192.0.2.1")))
        assertEquals(true, atHome("128.0.0.0/1", at("192.0.2.1")))
        assertEquals(false, atHome("128.0.0.0/1", at("10.0.0.1")))
    }

    @Test fun `Tailscale's own address is never home`() {
        assertEquals(false, atHome("203.0.113.0/24", at("100.101.1.2")))
        // Even when the home network given takes it in.
        for (address in listOf("100.64.0.0", "100.101.1.2", "100.127.255.255")) {
            assertEquals(address, false, atHome("100.0.0.0/8", at(address)))
        }
        for (address in listOf("100.63.255.255", "100.128.0.0")) assertEquals(address, true, atHome("100.0.0.0/8", at(address)))
    }

    @Test fun `no networks is unknown`() {
        for (networks in listOf("", " , ", "home", "203.0.113.0/33", "203.0.113.0/-1", "203.0.113.0/", "203.0.113/24",
            "203.0.113.256/24", "2001:db8::/32", "203.0.113.0/24 192.0.2.0/24", "example.com/24")) {
            assertNull(networks, atHome(networks, at("203.0.113.57")))
        }
        // What makes no sense loses none of the others.
        assertEquals(true, atHome("home, 203.0.113.0/24", at("203.0.113.57")))
    }

    private val said = mutableListOf<Boolean>()
    private var reachable = true
    private val whereabouts = Whereabouts { home -> reachable.also { if (it) said += home } }

    private fun network(text: Any?) = whereabouts.take(
        Message("state", JSONObject().put("app", JSONObject().put("page", "").put("home_network", text))))

    /** What was said since the last time this was asked. */
    private fun heard() = said.toList().also { said.clear() }

    @Test fun `it is said once on each connection, and again as it changes`() {
        whereabouts.moved(at("203.0.113.57"))
        whereabouts.connected()
        assertEquals(emptyList<Boolean>(), heard())
        network("203.0.113.0/24")
        assertEquals(listOf(true), heard())
        network("203.0.113.0/24")
        whereabouts.moved(at("203.0.113.58", "192.0.2.1"))
        assertEquals(emptyList<Boolean>(), heard())
        whereabouts.moved(at("192.0.2.1"))
        assertEquals(listOf(false), heard())
        // Known from before, it needn't wait for the brain to say.
        whereabouts.lost()
        whereabouts.moved(at("203.0.113.57"))
        assertEquals(emptyList<Boolean>(), heard())
        whereabouts.connected()
        assertEquals(listOf(true), heard())
        network("203.0.113.0/24")
        assertEquals(emptyList<Boolean>(), heard())
    }

    @Test fun `nothing is said while no home network is known, and at home once one no longer is`() {
        whereabouts.moved(at("192.0.2.1"))
        whereabouts.connected()
        network("")
        whereabouts.moved(at("192.0.2.2"))
        assertEquals(emptyList<Boolean>(), heard())
        network("203.0.113.0/24")
        assertEquals(listOf(false), heard())
        // Or the brain would be left thinking that he is away.
        network("")
        assertEquals(listOf(true), heard())
        whereabouts.lost()
        whereabouts.connected()
        assertEquals(listOf(true), heard())
    }

    @Test fun `nothing is said before the phone knows its own addresses`() {
        whereabouts.connected()
        network("203.0.113.0/24")
        assertEquals(emptyList<Boolean>(), heard())
        whereabouts.moved(at("203.0.113.57"))
        assertEquals(listOf(true), heard())
    }

    @Test fun `what couldn't be sent is said as soon as there is reason to look again`() {
        whereabouts.moved(at("203.0.113.57"))
        reachable = false
        whereabouts.connected()
        network("203.0.113.0/24")
        reachable = true
        // On the same connection: still at home, which the brain was never told.
        whereabouts.moved(at("203.0.113.58"))
        assertEquals(listOf(true), heard())
        reachable = false
        whereabouts.moved(at("192.0.2.1"))
        whereabouts.lost()
        reachable = true
        whereabouts.connected()
        assertEquals(listOf(false), heard())
    }

    @Test fun `a home network which makes no sense, or isn't said, stays as it was`() {
        whereabouts.moved(at("203.0.113.57"))
        whereabouts.connected()
        network("203.0.113.0/24")
        for (text in listOf(JSONObject.NULL, 7, "home")) network(text)
        whereabouts.take(Message("state", JSONObject()))
        whereabouts.take(Message("state", JSONObject().put("app", 7)))
        whereabouts.take(Message("alarms", JSONObject().put("app", JSONObject().put("home_network", ""))))
        whereabouts.moved(at("192.0.2.1"))
        assertEquals(listOf(true, false), heard())
    }
}
