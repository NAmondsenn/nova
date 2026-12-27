package nova.phone.screen

import android.app.Activity
import android.hardware.biometrics.BiometricManager.Authenticators
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import nova.phone.drive.Prompt
import java.security.Signature

/** How long a question waits for a screen, in milliseconds: as long as the driving screen can take to come up. */
private const val COMING = 2000L

/**
 * Asks over whichever of the app's screens is in front, and never twice at once. With none it asks nothing, as the
 * phone may be in a pocket. It waits a moment for one first, as a drive's first question comes while its screen does.
 *
 * [later] runs something on Android's main thread after so many milliseconds, where [front] is called too. [show]
 * asks there over a screen, and gives what takes the question away.
 */
class OverScreen<S : Any>(
    private val later: (Long, () -> Unit) -> Unit, private val show: (S, Signature, (Signature?) -> Unit) -> (() -> Unit),
) : Prompt {
    private class Question(val signer: Signature, val done: (Signature?) -> Unit)

    private var screen: S? = null

    // The one which has no screen yet, and what takes away the one which is on a screen.
    private var waiting: Question? = null
    private var takeAway: () -> Unit = {}

    /** The screen which is in front now, or null for none. */
    fun front(now: S?) {
        screen = now
        val question = waiting
        if (now != null && question != null) ask(now, question)
    }

    override fun show(signer: Signature, done: (Signature?) -> Unit) = later(0) {
        drop()
        val question = Question(signer, done)
        val over = screen
        if (over != null) {
            ask(over, question)
        } else {
            waiting = question
            later(COMING) {
                if (waiting === question) {
                    waiting = null
                    done(null)
                }
            }
        }
    }

    override fun close() = later(0) { drop() }

    private fun ask(over: S, question: Question) {
        waiting = null
        takeAway = show(over, question.signer, question.done)
    }

    private fun drop() {
        waiting = null
        takeAway()
        takeAway = {}
    }
}

/** Android's own question for a fingerprint, or the phone's PIN, [over] a screen. It gives what takes that away. */
fun askFingerprint(over: Activity, signer: Signature, done: (Signature?) -> Unit): () -> Unit {
    val stop = CancellationSignal()
    val answer = object : BiometricPrompt.AuthenticationCallback() {
        override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = done(result.cryptoObject?.signature)

        // He said no, or let it be. A finger which wasn't read well isn't this, and he can try again.
        override fun onAuthenticationError(code: Int, words: CharSequence) = done(null)
    }
    try {
        BiometricPrompt.Builder(over).setTitle("Unlock big things")
            .setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG or Authenticators.DEVICE_CREDENTIAL).build()
            .authenticate(BiometricPrompt.CryptoObject(signer), stop, over.mainExecutor, answer)
    } catch (e: RuntimeException) {
        // Android won't, as with no screen lock on the phone.
        done(null)
    }
    return stop::cancel
}
