package nova.phone

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStoreException
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

private const val PASSWORD = "a password for the tests"

/** On a computer, with a key such as Android's keystore makes, which only a phone has. */
class AccountTest {
    @get:Rule val folder = TemporaryFolder()

    private val file by lazy { File(folder.root, "account.json") }
    private val key = newKey()
    private val account = Account("brain.example", "phone", PASSWORD)

    private fun newKey(): SecretKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()

    private fun accounts(key: SecretKey = this.key) = Accounts(file, { true }) { key }

    private fun assertSaved(address: String, name: String, password: String) {
        val saved = accounts().load()!!
        assertEquals(listOf(address, name, password), listOf(saved.address, saved.name, saved.password))
    }

    @Test fun `there is none until one is saved, which another replaces`() {
        assertNull(accounts().load())
        accounts().save(account)
        assertSaved("brain.example", "phone", PASSWORD)
        accounts().save(Account("other.example", "tablet", "pässwörd ✓"))
        assertSaved("other.example", "tablet", "pässwörd ✓")
    }

    @Test fun `the password isn't in the file, nor is it sealed twice alike`() {
        accounts().save(account)
        val first = file.readText()
        assertFalse(PASSWORD in first)
        accounts().save(account)
        assertNotEquals(first, file.readText())
        assertSaved("brain.example", "phone", PASSWORD)
        assertEquals(listOf("account.json"), folder.root.list()!!.toList())
    }

    @Test fun `one whose key is gone for good is as none`() {
        accounts().save(account)
        // Android's keystore gives a new one then.
        assertNull(accounts(newKey()).load())
    }

    @Test fun `one which can't be read for now is an error, not none, and is there afterwards`() {
        accounts().save(account)
        assertThrows(KeyStoreException::class.java) { Accounts(file, { true }) { throw KeyStoreException("Busy") }.load() }
        assertSaved("brain.example", "phone", PASSWORD)
        val whole = file.readText()
        for (damaged in listOf("", "{}", "[]", whole.dropLast(20),
            whole.replace("\"phone\"", "\"\""), whole.replace("\"name\"", "\"other\""),
            """{"address": "brain.example", "name": "phone", "password": "not base64"}""",
            """{"address": "brain.example", "name": "phone", "password": "AAAA"}""")) {
            file.writeText(damaged)
            assertThrows(damaged, Exception::class.java) { accounts().load() }
        }
        file.writeText(whole)
        assertSaved("brain.example", "phone", PASSWORD)
    }

    @Test fun `one which is there but can't be opened is an error, not none`() {
        // Java says of a folder, as of any file it can't open, that it wasn't found.
        file.mkdir()
        assertThrows(FileNotFoundException::class.java) { accounts().load() }
    }

    @Test fun `before the phone's first unlock it is an error, not none, as the file isn't to be seen`() {
        accounts().save(account)
        val hidden = File(folder.root, "hidden")
        var unlocked = false
        val waiting = Accounts(file, { unlocked }) { key }
        // As Android has it then: the file is there, and looks as if it weren't.
        file.renameTo(hidden)
        assertThrows(IllegalStateException::class.java) { waiting.load() }
        hidden.renameTo(file)
        unlocked = true
        assertEquals("brain.example", waiting.load()!!.address)
        // And one which was never saved is only then known to be none.
        file.delete()
        assertNull(waiting.load())
        unlocked = false
        assertThrows(IllegalStateException::class.java) { waiting.load() }
    }

    @Test fun `one is saved though its folder isn't there yet`() {
        // As for an app whose data was cleared, and which the phone started before its first unlock.
        val waiting = Accounts(File(folder.root, "files/account.json"), { true }) { key }
        assertNull(waiting.load())
        waiting.save(account)
        assertEquals("brain.example", waiting.load()!!.address)
    }

    @Test fun `one which can't be saved is an error, and leaves what there was`() {
        accounts().save(account)
        val broken = Accounts(file, { true }) { throw KeyStoreException("There is no key to be had") }
        assertThrows(KeyStoreException::class.java) { broken.save(Account("other.example", "tablet", "another password")) }
        assertSaved("brain.example", "phone", PASSWORD)
    }

    @Test fun `nothing in it can be blank, and nothing of it is in its text`() {
        for ((address, name, password) in listOf(listOf("", "phone", PASSWORD), listOf("brain.example", " ", PASSWORD),
            listOf("brain.example", "phone", ""))) {
            assertThrows(IllegalArgumentException::class.java) { Account(address, name, password) }
        }
        assertEquals("An account", "$account")
    }
}
