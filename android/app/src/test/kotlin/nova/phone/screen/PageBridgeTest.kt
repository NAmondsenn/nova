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
    // Which satellite the phone is, whether the brain refused it, whether the app can save it as another, and
    // what it was asked to do.
    private var name: String? = null
    private var refused = false
    private var saves = true
    private val added = mutableListOf<Pair<String, String>>()
    private val browsed = mutableListOf<String>()
    private val replies = mutableListOf<String>()

    private val bridge = PageBridge(ORIGIN, known = { name }, refused = { refused }, add = { name, password, done ->
        added += name to password
        done(saves)
    }, browse = { browsed += it })

    private fun say(text: String?, from: String = ORIGIN, mainFrame: Boolean = true) =
        bridge.take(text, from, mainFrame) { replies += it }

    private fun paired(name: Any?, password: Any?) =
        say(JSONObject().put("type", "paired").put("name", name).put("password", password).toString())

    /** What the page was last told: the phone's name, and whether the brain refused it. */
    private fun told() = JSONObject(replies.last()).let {
        assertEquals("phone", it.getString("type"))
        assertEquals(setOf("type", "name", "refused"), it.keys().asSequence().toSet())
        (if (it.isNull("name")) null else it.getString("name")) to it.getBoolean("refused")
    }

    /** Nothing was done, and nothing said. */
    private fun assertUnheard(why: String) =
        assertEquals(why, Triple(emptyList<Any>(), emptyList<Any>(), emptyList<Any>()), Triple(added, browsed, replies))

    @Test fun `the page is told which satellite the phone is, or that it is none, and whether the brain refused it`() {
        say("""{"type": "ready"}""")
        assertEquals(null to false, told())
        name = "phone-2"
        say("""{"type": "ready"}""")
        assertEquals("phone-2" to false, told())
        refused = true
        say("""{"type": "ready"}""")
        assertEquals("phone-2" to true, told())
        assertEquals(3, replies.size)
    }

    @Test fun `a phone which was added is saved, and the page told its name`() {
        name = "phone"
        refused = true
        paired("phone-2", PASSWORD)
        assertEquals(listOf("phone-2" to PASSWORD), added)
        // The name it has been given, which nobody has refused, as the rest of the app may not know it for a moment yet.
        assertEquals("phone-2" to false, told())
        assertEquals(1, replies.size)
    }

    @Test fun `one which couldn't be saved is still what it was, and nothing says its password`() {
        saves = false
        name = "hall"
        refused = true
        paired("phone", PASSWORD)
        assertEquals("hall" to true, told())
        assertFalse(replies.single().contains(PASSWORD))
        // The brain has given that one another password by now, so the phone is it no more, or the page would
        // take its own name for word that all is well.
        paired("hall", PASSWORD)
        assertEquals(null to false, told())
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
        for (url in listOf(ORIGIN, "$ORIGIN/", "$ORIGIN/#approvals", "$ORIGIN/jobs?job=1#top",
            "$ORIGIN?a=b", "$ORIGIN#a")) {
            assertTrue(url, bridge.belongsInside(url))
        }
        for (url in listOf("https://nova.example.ts.net.evil.example/", "https://nova.example.ts.net@evil.example/",
            "https://nova.example.ts.net:8443/", "https://nova.example.ts.net\\@evil.example/",
            "http://nova.example.ts.net/", "https://other.example.ts.net/", "https://evil.example/",
            "https://evil.example/?$ORIGIN/", "//evil.example/", "/", "", "about:blank", "javascript:alert(1)",
            "data:text/html,hello", "file:///data/data/io.github.namondsenn.nova/files/account.json",
            "content://io.github.namondsenn.nova/", "blob:$ORIGIN/0123",
            "intent://nova.example.ts.net/#Intent;scheme=https;end")) {
            assertFalse(url, bridge.belongsInside(url))
        }
    }

    @Test fun `an approval is given in the browser, which has the passkeys`() {
        assertFalse(bridge.belongsInside("$ORIGIN/approve/0123456789abcdef"))
        assertFalse(bridge.belongsInside("$ORIGIN/approve/"))
        assertTrue(bridge.belongsInside("$ORIGIN/approve.js"))
    }

    @Test fun `a Wrapped opens in the browser, which can save its picture`() {
        for (rest in listOf("", "?key=2026-11", "#top")) assertFalse(rest, bridge.belongsInside("$ORIGIN/wrapped$rest"))
        for (rest in listOf("/wrapped.js", "/wrapped_story.js", "/#wrapped", "/?from=/wrapped")) {
            assertTrue(rest, bridge.belongsInside("$ORIGIN$rest"))
        }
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
            "HTTPS://nova.example.ts.net", "http://nova.example.ts.net/", "https://nova.example.ts.net:8443/",
            // As the settings page itself shows the brain's address, for a computer to be given.
            "nova.example.ts.net:10400", "https://nova.example.ts.net?a=b", "nova.example.ts.net#approvals")) {
            assertEquals(typed, "https://nova.example.ts.net", pageAddress(machineName(typed)))
        }
        for (typed in listOf("", "nova", "https://", "https://evil.example/nova.example.ts.net",
            "https://nova.example.ts.net@evil.example", "https://evil.example/https://nova.example.ts.net",
            "https://nova.example.ts.net:443@evil.example", "https://evil.example?nova.example.ts.net",
            "https://evil.example\\nova.example.ts.net", "javascript://nova.example.ts.net", ":10400")) {
            assertNull(typed, pageAddress(machineName(typed)))
        }
    }

    @Test fun `a machine's name alone is looked for without all that is typed round it, and an empty box has none`() {
        for (typed in listOf("nova", " nova ", "https://nova/", "http://nova", "nova:10400", "https://nova:8443/#approvals")) {
            assertEquals(typed, "nova", machineName(typed))
        }
        for (typed in listOf("", "  ", "https://", "https:///", ":10400")) assertEquals(typed, "", machineName(typed))
    }

    /** The [tag]s in a file of the app's, each by its attributes. */
    private fun tags(file: String, tag: String) =
        DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(File("src/main/$file")).getElementsByTagName(tag)
            .let { found -> List(found.length) { found.item(it) as Element } }

    @Test fun `Android finds what a press on the headphones opens, over the lock and without lighting the phone up`() {
        val press = tags("AndroidManifest.xml", "activity").single { it.getAttribute("android:name") == ".screen.PressActivity" }
        fun inIt(tag: String) = press.getElementsByTagName(tag).let { found -> List(found.length) { (found.item(it) as Element).getAttribute("android:name") } }
        assertEquals(listOf("android.intent.action.VOICE_COMMAND", "android.speech.action.VOICE_SEARCH_HANDS_FREE"), inIt("action"))
        // Without which Android gives it to no app.
        assertEquals(listOf("android.intent.category.DEFAULT"), inIt("category"))
        assertEquals("true", press.getAttribute("android:showWhenLocked"))
        assertEquals("", press.getAttribute("android:turnScreenOn"))
    }

    @Test fun `no other app can open the page, which would be at an address of its own`() {
        val screens = tags("AndroidManifest.xml", "activity")
            .associate { it.getAttribute("android:name") to it.getAttribute("android:exported") }
        // Nor light the phone up as if something rang.
        assertEquals(mapOf(".screen.MainActivity" to "true", ".screen.DriveActivity" to "false",
            ".screen.SettingsActivity" to "false", ".screen.RingActivity" to "false",
            // Android's own, for a press on the headphones. Another app which opens it does no more than such a press.
            ".screen.PressActivity" to "true"), screens)
    }

    @Test fun `what is typed or kept in the page, and all else the app keeps, goes to no backup and no other phone`() {
        assertEquals("false", tags("AndroidManifest.xml", "application").single().getAttribute("android:allowBackup"))
        val left = tags("res/xml/extraction_rules.xml", "exclude").map { it.getAttribute("domain") to it.getAttribute("path") }
        // What can be read before the phone's first unlock is kept apart from the rest, by names of its own.
        val kept = listOf("root", "file", "database", "sharedpref").flatMap { listOf(it, "device_$it") }
        assertEquals(kept.map { it to "." }.toSet(), left.toSet())
    }
}
