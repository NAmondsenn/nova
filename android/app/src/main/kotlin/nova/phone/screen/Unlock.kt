package nova.phone.screen

import nova.phone.drive.Prompt
import java.security.Signature

class OverScreen<S : Any>(
    private val later: (Long, () -> Unit) -> Unit, private val show: (S, Signature, (Signature?) -> Unit) -> (() -> Unit),
) : Prompt {
    fun front(now: S?) {}
    override fun show(signer: Signature, done: (Signature?) -> Unit) {}
    override fun close() {}
}
