package nova.phone

import java.io.File
import javax.crypto.SecretKey

/** Which of Nova's satellites this phone is. */
class Account(val address: String, val name: String, val password: String)

/** Keeps the phone's [Account] in [file], the password sealed with [key]. */
class Accounts(private val file: File, private val key: () -> SecretKey) {
    /** The account, or null if there is none. */
    fun load(): Account? = null

    /** Puts it in place of whatever there was. */
    fun save(account: Account) {}
}
