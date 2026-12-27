package nova.phone.drive

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec

private val CHALLENGE = ByteArray(32) { it.toByte() }

class DriveKeyTest {
    /** A key like the phone's own, which signs without asking. */
    private class PretendKeys : Keys {
        var pair: KeyPair? = null
        var made = 0

        // Whether Android has dropped it, and whether its keystore works at all.
        var dropped = false
        var broken = false

        override fun signer(): Signature? {
            check(!broken) { "Android's keystore is out of order" }
            val key = pair?.private?.takeIf { !dropped } ?: return null
            return Signature.getInstance("SHA256withECDSA").apply { initSign(key) }
        }

        override fun public() = pair?.public?.encoded?.takeIf { signer() != null }

        override fun make(): ByteArray {
            check(!broken) { "Android's keystore is out of order" }
            made++
            dropped = false
            pair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
            return pair!!.public.encoded
        }
    }

    /** Android's question, which the test answers. */
    private class PretendPrompt : Prompt {
        val asked = mutableListOf<Pair<Signature, (Signature?) -> Unit>>()
        var closed = 0

        override fun show(signer: Signature, done: (Signature?) -> Unit) {
            asked += signer to done
        }

        override fun close() {
            closed++
        }

        /** He puts his finger on it. */
        fun touch(which: Int = asked.lastIndex) = asked[which].let { (signer, done) -> done(signer) }
    }

    private val keys = PretendKeys()
    private val prompt = PretendPrompt()
    private val sent = mutableListOf<ByteArray>()
    private val answers = mutableListOf<ByteArray>()
    private val fingerprint = Fingerprint(keys, prompt, { "phone" }, { sent += it }, { it() })

    private fun challenge(how: String = "car", bytes: ByteArray = CHALLENGE) =
        fingerprint.challenged(how, bytes) { answers += it }

    /** What the brain does with an answer, as driving.py has it. */
    private fun brainTakes(answer: ByteArray, how: String = "car", challenge: ByteArray = CHALLENGE) =
        Signature.getInstance("SHA256withECDSA").run {
            initVerify(keys.pair!!.public)
            update("nova-drive|phone|$how|".toByteArray())
            update(challenge)
            verify(answer)
        }

    @Test fun `his fingerprint signs what the brain checks`() {
        for (how in listOf("car", "walk")) {
            keys.make()
            challenge(how)
            assertEquals(0, answers.size)
            prompt.touch()
            assertTrue(brainTakes(answers.single(), how))
            answers.clear()
        }
        assertEquals(0, sent.size)
    }

    @Test fun `a no, or a key which fails after all, answers nothing, and the next one is asked as ever`() {
        keys.make()
        challenge()
        prompt.asked.single().second(null)
        assertEquals(0, answers.size)
        challenge()
        // This one was never begun with a key, and says so as it is to sign, much as Android's does with no fingerprint.
        prompt.asked.last().second(Signature.getInstance("SHA256withECDSA"))
        assertEquals(0, answers.size)
        challenge()
        prompt.touch()
        assertEquals(1, answers.size)
    }

    @Test fun `of two challenges only the last is answered`() {
        keys.make()
        val second = ByteArray(32) { 9 }
        challenge()
        challenge(bytes = second)
        assertEquals(2, prompt.asked.size)
        prompt.touch(0)
        assertEquals(0, answers.size)
        prompt.touch(1)
        assertTrue(brainTakes(answers.single(), challenge = second))
        prompt.touch(1)
        assertEquals(1, answers.size)
    }

    @Test fun `with no key one is made and offered, and the same one again until it is approved`() {
        fingerprint.noKey()
        fingerprint.noKey()
        assertEquals(1, keys.made)
        assertEquals(2, sent.size)
        for (one in sent) assertArrayEquals(keys.pair!!.public.encoded, one)
        assertEquals(0, prompt.asked.size)
    }

    @Test fun `a key which Android has dropped is made again, and nothing is asked with it`() {
        val first = keys.make()
        keys.dropped = true
        challenge()
        assertEquals(0, prompt.asked.size)
        assertEquals(2, keys.made)
        assertTrue(!first.contentEquals(sent.single()))
        keys.dropped = true
        fingerprint.noKey()
        assertEquals(3, keys.made)
        assertArrayEquals(keys.pair!!.public.encoded, sent.last())
    }

    @Test fun `the question goes with the drive it was asked for`() {
        keys.make()
        fingerprint.drives("car")
        challenge()
        fingerprint.drives("car")
        assertEquals(0, prompt.closed)
        fingerprint.drives(null)
        assertEquals(1, prompt.closed)
        prompt.touch()
        assertEquals(0, answers.size)
        fingerprint.drives("walk")
        assertEquals(1, prompt.closed)
    }

    @Test fun `with its keystore out of order the phone only stays locked`() {
        keys.broken = true
        challenge()
        fingerprint.noKey()
        assertEquals(0, prompt.asked.size + sent.size + answers.size)
        keys.broken = false
        fingerprint.noKey()
        assertEquals(1, sent.size)
    }
}
