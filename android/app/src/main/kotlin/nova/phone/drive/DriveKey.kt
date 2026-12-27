package nova.phone.drive

import java.security.Signature

interface Keys {
    fun signer(): Signature?
    fun public(): ByteArray?
    fun make(): ByteArray
}

interface Prompt {
    fun show(signer: Signature, done: (Signature?) -> Unit)
    fun close()
}

class Fingerprint(
    private val keys: Keys, private val prompt: Prompt, private val name: () -> String?,
    private val sendKey: (ByteArray) -> Unit, private val work: (() -> Unit) -> Unit,
) {
    fun challenged(how: String, challenge: ByteArray, answer: (ByteArray) -> Unit) {}
    fun noKey() {}
    fun drives(how: String?) {}
}
