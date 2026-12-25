package nova.phone

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import org.json.JSONObject
import java.io.File
import java.security.KeyStore
import java.util.Base64
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Which of Nova's satellites this phone is. [address] is the brain's full name on the tailnet, and
 * [name] and [password] are what the brain has for this phone. None of them can be blank.
 */
class Account(val address: String, val name: String, val password: String) {
    init {
        require(address.isNotBlank() && name.isNotBlank() && password.isNotBlank()) { "An account with nothing in it" }
    }

    /** Without any of what it holds, so that none of it can end up in a log or a report of a crash. */
    override fun toString() = "An account"
}

/** Whether the phone has been added to Nova. */
enum class Added {
    /** That hasn't been read yet, which it is a moment after the app has started. */
    UNREAD,
    NO,
    YES,

    /**
     * The account can't be read for now, and before the phone's first unlock it can't be told whether there is
     * one. That is tried again whenever the brain is wanted, and at that unlock.
     */
    UNREADABLE,
}

private const val CIPHER = "AES/GCM/NoPadding"

/** How long what each password is sealed with anew is, in bytes, and how long the proof that it wasn't changed, in bits. */
private const val NONCE = 12
private const val PROOF = 128

/**
 * Keeps the phone's [Account] in [file], the password sealed with [key]. [unlocked] is whether the phone
 * has been unlocked since it was turned on, before which the file isn't to be seen. Not for Android's
 * main thread, as its keystore can take a while.
 */
class Accounts(private val file: File, private val unlocked: () -> Boolean, private val key: () -> SecretKey) {
    /**
     * The account, or null if there is none. Throws if it can't be read, which may be for now only, as
     * Android's keystore has passing faults and the phone may have yet to be unlocked.
     */
    fun load(): Account? {
        // Before the file is looked for, or an unlock between the two would have the phone as never added.
        check(unlocked()) { "The phone hasn't been unlocked since it was turned on" }
        // The phone has yet to be added. A file which is there and can't be opened is another matter, though
        // reading it says that it wasn't found, too.
        if (!file.exists()) return null
        return try {
            val saved = JSONObject(file.readText())
            Account(saved.getString("address"), saved.getString("name"), open(saved.getString("password")))
        } catch (e: AEADBadTagException) {
            // The key it was sealed with is gone for good, and this is a new one. Only adding the phone again helps.
            null
        }
    }

    /** Puts it in place of whatever there was. Throws if it can't be saved, and then nothing has changed. */
    fun save(account: Account) {
        // Android makes the folder as it is first asked for, but can't before the phone's first unlock. An app
        // which was started then, after its data was cleared, still has none.
        file.parentFile?.mkdirs()
        writeWhole(file, JSONObject().put("address", account.address)
            .put("name", account.name).put("password", seal(account.password)).toString())
    }

    private fun seal(text: String): String {
        val cipher = Cipher.getInstance(CIPHER)
        // Android's keystore only takes a nonce of its own making.
        cipher.init(Cipher.ENCRYPT_MODE, key())
        return Base64.getEncoder().encodeToString(cipher.iv + cipher.doFinal(text.toByteArray()))
    }

    private fun open(sealed: String): String {
        val bytes = Base64.getDecoder().decode(sealed)
        val cipher = Cipher.getInstance(CIPHER)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(PROOF, bytes, 0, NONCE))
        return String(cipher.doFinal(bytes, NONCE, bytes.size - NONCE))
    }
}

/** The app's own key, which never leaves Android's keystore. It is made as it is first asked for. */
fun phoneKey(): SecretKey {
    val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    (store.getKey("account", null) as? SecretKey)?.let { return it }
    val maker = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
    maker.init(KeyGenParameterSpec.Builder("account", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
        .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
        .setKeySize(256).build())
    return maker.generateKey()
}
