package nova.phone.drive

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.InvalidKeyException
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.UnrecoverableKeyException
import java.security.spec.ECGenParameterSpec

private const val ALIAS = "drive"
private const val ANDROIDS = "AndroidKeyStore"

/** The key which signs for a drive, wherever it is kept. */
interface Keys {
    /** A signature begun with it, which only his fingerprint lets it finish, or null if there is no key which can be used. */
    fun signer(): Signature?

    /** Its public half, as DER, or null in the same case. */
    fun public(): ByteArray?

    /** Makes another in its place, and gives its public half. */
    fun make(): ByteArray
}

/** What asks the user for his fingerprint, or the phone's PIN. */
interface Prompt {
    /**
     * Asks, in place of any question before it, and gives the [signer] to [done] as the fingerprint lets it sign, or null
     * if there is none: he said no, let it be, or wasn't looking at the app.
     */
    fun show(signer: Signature, done: (Signature?) -> Unit)

    /** Takes the question away. */
    fun close()
}

/**
 * Signs the brain's challenges with this phone's key, once his fingerprint allows it, and has the key made and
 * given to the brain where there is none. Whatever goes wrong here, the drive goes on with big things locked.
 *
 * [name] is the phone's at the brain, and [sendKey] gives the brain the key's public half, for him to approve.
 * Everything runs by [work], on a thread of its own, as a key takes a while. All here can be called from any.
 */
class Fingerprint(
    private val keys: Keys, private val prompt: Prompt, private val name: () -> String?,
    private val sendKey: (ByteArray) -> Unit, private val work: (() -> Unit) -> Unit,
) {
    // The question which is being asked, or null for none, and for which kind of drive. For that thread alone.
    private var asked: Any? = null
    private var askedFor: String? = null

    /** The brain's [challenge], for a drive which is [how]. The signature goes to [answer]. */
    fun challenged(how: String, challenge: ByteArray, answer: (ByteArray?) -> Unit) = trying {
        val signer = keys.signer()
        if (signer == null) {
            // Android has dropped it, and the brain still has its other half.
            offer()
            return@trying
        }
        val question = Any()
        asked = question
        askedFor = how
        prompt.show(signer) { signed ->
            trying {
                if (asked !== question) return@trying
                asked = null
                if (signed == null) return@trying
                signed.update("nova-drive|${name()}|$how|".toByteArray() + challenge)
                answer(signed.sign())
            }
        }
    }

    /** The brain has no key of this phone's. */
    fun noKey() = trying { offer() }

    /** What kind of drive there is now, or null for none: one which is over isn't unlocked any more. */
    fun drives(how: String?) = trying {
        if (asked == null || askedFor == how) return@trying
        asked = null
        prompt.close()
    }

    private fun offer() = sendKey(keys.public() ?: keys.make())

    private fun trying(what: () -> Unit) = work {
        try {
            what()
        } catch (e: Exception) {
            // Android's keystore has passing faults of many kinds, and a phone with no screen lock can't have the key.
        }
    }
}

/**
 * The phone's own, in Android's keystore, which it never leaves. Each time it signs takes a fingerprint, or the
 * phone's PIN, of its own.
 */
class PhoneKeys : Keys {
    private val store get() = KeyStore.getInstance(ANDROIDS).apply { load(null) }

    override fun signer(): Signature? = try {
        (store.getKey(ALIAS, null) as? PrivateKey)?.let { key -> Signature.getInstance("SHA256withECDSA").apply { initSign(key) } }
    } catch (e: InvalidKeyException) {
        // The phone's lock has been taken off, say, or another fingerprint added: Android's KeyPermanentlyInvalidatedException
        // is one of these.
        null
    } catch (e: UnrecoverableKeyException) {
        null
    }

    // One which can't sign any more still has a public half, which would only have him approve it for nothing.
    override fun public(): ByteArray? = if (signer() == null) null else store.getCertificate(ALIAS)?.publicKey?.encoded

    override fun make(): ByteArray {
        val maker = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROIDS)
        maker.initialize(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1")).setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            // None of the seconds after a fingerprint count for the next one.
            .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
            .build())
        return maker.generateKeyPair().public.encoded
    }
}
