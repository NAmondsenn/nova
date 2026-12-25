package nova.phone.screen

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

private const val ORIGIN = "https://nova.example.ts.net"

private const val PASSWORD = "made-up-made-up-made-up"

class PageBridgeTest {
    // Which satellite the phone is, whether the app can save it as another, and what it was asked to do.
    private var name: String? = null
    private var saves = true
    private val added = mutableListOf<Pair<String, String>>()
    private val browsed = mutableListOf<String>()
    private val replies = mutableListOf<String>()

    private val bridge = PageBridge(ORIGIN, known = { name }, add = { name, password, done ->
        added += name to password
        done(saves)
    }, browse = { browsed += it })

    private fun say(text: String?, from: String = ORIGIN, mainFrame: Boolean = true) =
        bridge.take(text, from, mainFrame) { replies += it }

    private fun paired(name: Any?, password: Any?) =
        say(JSONObject().put("type", "paired").put("name", name).put("password", password).toString())

    /** Nothing was done, and nothing said. */
    private fun assertUnheard(why: String) =
        assertEquals(why, Triple(emptyList<Any>(), emptyList<Any>(), emptyList<Any>()), Triple(added, browsed, replies))

    @Test fun `the page is told which satellite the phone is, or that it is none`() {
        say("""{"type": "ready"}""")
        assertTrue(JSONObject(replies.single()).let { it.has("name") && it.isNull("name") })
        name = "phone-2"
        say("""{"type": "ready"}""")
        assertEquals("phone-2", JSONObject(replies.last()).getString("name"))
        assertEquals("phone", JSONObject(replies.last()).getString("type"))
    }

    @Test fun `a phone which was added is saved, and the page told its name`() {
        paired("phone", PASSWORD)
        assertEquals(listOf("phone" to PASSWORD), added)
        // The name it has been given, as the rest of the app may not know it for a moment yet.
        assertEquals("phone", JSONObject(replies.single()).getString("name"))
    }

    @Test fun `one which couldn't be saved is still what it was, and nothing says its password`() {
        saves = false
        name = "hall"
        paired("phone", PASSWORD)
        assertEquals("hall", JSONObject(replies.single()).getString("name"))
        assertFalse(replies.single().contains(PASSWORD))
        // The brain has given that one another password by now, so the phone is it no more, or the page would
        // take its own name for word that all is well.
        paired("hall", PASSWORD)
        assertTrue(JSONObject(replies.last()).isNull("name"))
    }

    @Test fun `nothing is heard from another page, wherever it got itself shown`() {
        for (from in listOf("https://evil.example", "https://nova.example.ts.net.evil.example", "https://evil.ts.net",
            "https://example.ts.net", "http://nova.example.ts.net", "https://nova.example.ts.net:8443",
            "https://NOVA.example.ts.net/", "file://", "null", "")) {
            for (type in listOf("ready", "paired", "browser")) {
                say("""{"type": "$type", "name": "phone", "password": "$PASSWORD", "path": "/"}""", from)
            }
            assertUnheard(from)
        }
    }

    @Test fun `nothing is heard from a frame inside the page, not even one of its own`() {
        for (type in listOf("ready", "paired", "browser")) {
            say("""{"type": "$type", "name": "phone", "password": "$PASSWORD", "path": "/"}""", mainFrame = false)
        }
        assertUnheard("A frame")
    }

    @Test fun `what makes no sense is passed by`() {
        for (text in listOf(null, "", "ready", "null", "7", "[]", "{", "{}", """{"type": null}""", """{"type": 7}""",
            """{"type": "Ready"}""", """{"type": "forget"}""", """[{"type": "ready"}]""")) {
            say(text)
            assertUnheard("$text")
        }
    }

    @Test fun `a name which is no satellite's, or a password which is too short, is refused`() {
        for (bad in listOf("", " ", "Phone", "my phone", "phone\n", "../phone", "phöne", "phone\u0000", "a".repeat(64), 7,
            true, null, JSONObject())) {
            paired(bad, PASSWORD)
            assertEquals("$bad", 0, added.size)
        }
        for (bad in listOf("", "a".repeat(15), " ".repeat(20), 1234567890123456789, null, JSONObject.NULL)) {
            paired("phone", bad)
            assertEquals("$bad", 0, added.size)
        }
        // The page is answered, or it would wait for ever, and is told that the phone is what it was.
        assertEquals(19, replies.size)
        assertTrue(replies.all { JSONObject(it).isNull("name") })
        // The longest name and the shortest password there may be.
        paired("a".repeat(63), "b".repeat(16))
        assertEquals(1, added.size)
    }

    @Test fun `the page can have itself opened in the browser, and nothing else`() {
        say("""{"type": "browser", "path": "/#approvals"}""")
        say("""{"type": "browser", "path": "/"}""")
        assertEquals(listOf("$ORIGIN/#approvals", "$ORIGIN/"), browsed)
        for (path in listOf("", "//evil.example", "/\\evil.example", "https://evil.example", ".evil.example",
            "@evil.example", ":8443/", "/approve/0123", "/#a b", "/#approvals\n", "/?a=b", "#approvals")) {
            say(JSONObject().put("type", "browser").put("path", path).toString())
            assertEquals(path, 2, browsed.size)
        }
        say("""{"type": "browser"}""")
        assertEquals(2, browsed.size)
    }

    @Test fun `only the page's own address is shown inside`() {
        for (url in listOf(ORIGIN, "$ORIGIN/", "$ORIGIN/#approvals", "$ORIGIN/wrapped", "$ORIGIN/jobs?job=1#top",
            "$ORIGIN?a=b", "$ORIGIN#a")) {
            assertTrue(url, bridge.belongsInside(url))
        }
        for (url in listOf("https://nova.example.ts.net.evil.example/", "https://nova.example.ts.net@evil.example/",
            "https://nova.example.ts.net:8443/", "https://nova.example.ts.net\\@evil.example/",
            "http://nova.example.ts.net/", "https://other.example.ts.net/", "https://evil.example/",
            "https://evil.example/?$ORIGIN/", "//evil.example/", "/", "", "about:blank", "javascript:alert(1)",
            "data:text/html,hello", "file:///data/data/nova.phone/files/account.json", "content://nova.phone/",
            "blob:$ORIGIN/0123", "intent://nova.example.ts.net/#Intent;scheme=https;end")) {
            assertFalse(url, bridge.belongsInside(url))
        }
    }

    @Test fun `an approval is given in the browser, which has the passkeys`() {
        assertFalse(bridge.belongsInside("$ORIGIN/approve/0123456789abcdef"))
        assertFalse(bridge.belongsInside("$ORIGIN/approve/"))
        assertTrue(bridge.belongsInside("$ORIGIN/approve.js"))
    }

    @Test fun `only an address on the web goes to the browser`() {
        assertTrue(forBrowser("https://github.com/example/nova"))
        for (url in listOf("", "about:blank", "http://evil.example/", "intent://evil.example/#Intent;end", "tel:123",
            "sms:123", "market://details?id=evil", "file:///sdcard/a.html", "content://media/1", "javascript:alert(1)",
            " https://github.com/")) assertFalse(url, forBrowser(url))
    }

    @Test fun `the page is at the brain's name on the tailnet, and nowhere else`() {
        assertEquals("https://nova.example.ts.net", pageAddress("nova.example.ts.net"))
        assertEquals("https://nova.tail1234.ts.net", pageAddress("Nova.Tail1234.ts.net"))
        // As when nothing knows a fuller name, or the network at hand has its own idea of who "nova" is.
        for (name in listOf("", "nova", "localhost", "100.64.0.5", "192.168.1.5", "nova.local", "nova.example.com",
            "example.ts.net", ".ts.net", "ts.net", "nova.example.ts.net.evil.example", "nova.example.ts.net.",
            "nova.example.ts.net:8443", "nova.example.ts.net/", "a@nova.example.ts.net", "evil.example/nova.example.ts.net",
            "-nova.example.ts.net", "nova-.example.ts.net", "nova..ts.net", "no va.example.ts.net", "nova.example.ts.net\n",
            "${"a".repeat(64)}.example.ts.net")) assertNull(name, pageAddress(name))
    }

    @Test fun `the page's address can be typed as a browser has it, or without all that is round the name`() {
        for (typed in listOf("https://nova.example.ts.net", "https://nova.example.ts.net/",
            "https://nova.example.ts.net/#approvals", "nova.example.ts.net", " Nova.example.ts.net ",
            "HTTPS://nova.example.ts.net", "http://nova.example.ts.net/")) {
            assertEquals(typed, "https://nova.example.ts.net", typedAddress(typed))
        }
        for (typed in listOf("", "nova", "https://", "https://evil.example/nova.example.ts.net",
            "https://nova.example.ts.net@evil.example", "https://evil.example/https://nova.example.ts.net",
            "javascript://nova.example.ts.net", "https://nova.example.ts.net:8443/")) {
            assertNull(typed, typedAddress(typed))
        }
    }

    /** The [tag]s in a file of the app's, each by its attributes. */
    private fun tags(file: String, tag: String) =
        DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(File("src/main/$file")).getElementsByTagName(tag)
            .let { found -> List(found.length) { found.item(it) as Element } }

    @Test fun `no other app can open the page, which would be at an address of its own`() {
        val screens = tags("AndroidManifest.xml", "activity")
            .associate { it.getAttribute("android:name") to it.getAttribute("android:exported") }
        assertEquals(mapOf(".screen.MainActivity" to "true", ".screen.SettingsActivity" to "false"), screens)
    }

    @Test fun `what is typed or kept in the page goes to no backup and no other phone`() {
        assertEquals("false", tags("AndroidManifest.xml", "application").single().getAttribute("android:allowBackup"))
        val left = tags("res/xml/extraction_rules.xml", "exclude").map { it.getAttribute("domain") to it.getAttribute("path") }
        assertEquals(setOf("root", "file", "database", "sharedpref").map { it to "." }.toSet(), left.toSet())
    }
}
