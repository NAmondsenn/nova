package nova.phone.drive

import android.content.pm.ServiceInfo
import nova.phone.Waiting
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

private const val MICROPHONE = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
private const val LOCATION = ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION

class DriveServiceTest {
    @Test fun `the phone is kept awake while there is something to hear or to time, and not through a stop`() {
        for (parting in Parting.entries) {
            assertTrue(awakeFor(Phase.CAR, parting) >= 12 * 60 * 60_000L)
            assertTrue(awakeFor(Phase.WALK, parting) >= 12 * 60 * 60_000L)
        }
        assertEquals(0, awakeFor(Phase.STOPPED, Parting.NONE))
        assertEquals(0, awakeFor(Phase.OFF, Parting.NONE))
    }

    @Test fun `it stays awake for what is said as a drive pauses or ends, and no longer`() {
        for (phase in listOf(Phase.STOPPED, Phase.OFF)) for (parting in Parting.entries - Parting.NONE) {
            // The most Drive gives that is twenty seconds.
            assertTrue("$phase, $parting", awakeFor(phase, parting) in 20_000L..60_000L)
        }
    }

    @Test fun `the notification says how the drive stands`() {
        assertEquals("Listening for Hey Nova", noticeFor(Phase.CAR, Waiting.FOR_WORD))
        assertEquals("Waiting for the car", noticeFor(Phase.STOPPED, Waiting.FOR_CAR))
        assertEquals("Walking: tap to talk", noticeFor(Phase.WALK, null))
        assertEquals("Hands-free is off", noticeFor(Phase.OFF, null))
        // With headphones on there is something to press. In the car that is "Hey Nova".
        assertEquals("Walking: press to talk", noticeFor(Phase.WALK, null, headphones = true))
        for (phase in listOf(Phase.CAR, Phase.STOPPED, Phase.OFF)) assertEquals(noticeFor(phase, null), noticeFor(phase, null, headphones = true))
    }

    @Test fun `it doesn't say that it listens where it can't`() {
        assertEquals("Can't listen yet", noticeFor(Phase.CAR, Waiting.FOR_FILES))
        assertEquals("Not hearing anything", noticeFor(Phase.CAR, Waiting.TO_HEAR))
        assertEquals("Muted", noticeFor(Phase.CAR, Waiting.MUTED))
        assertEquals("You're on a call", noticeFor(Phase.CAR, Waiting.IN_CALL))
        // Each comes from a thread of its own, and one of them may still be the last phase's.
        for (last in listOf(null, Waiting.FOR_CAR)) assertEquals("Listening for Hey Nova", noticeFor(Phase.CAR, last))
        assertEquals("Waiting for the car", noticeFor(Phase.STOPPED, Waiting.TO_HEAR))
    }

    @Test fun `a drive reads where the phone is only if that is allowed`() {
        assertEquals(listOf(MICROPHONE), kindsOfDrive(location = false))
        assertEquals(listOf(MICROPHONE or LOCATION, MICROPHONE), kindsOfDrive(location = true))
    }

    @Test fun `a location Android won't have never costs the drive`() {
        val tried = mutableListOf<Int>()
        val taken = firstTaken(kindsOfDrive(location = true)) {
            tried += it
            if (it and LOCATION != 0) throw SecurityException("No permission for that kind")
        }
        assertEquals(MICROPHONE, taken)
        assertEquals(listOf(MICROPHONE or LOCATION, MICROPHONE), tried)
        // One it has is started once, and one with no microphone is refused as ever.
        tried.clear()
        assertEquals(MICROPHONE or LOCATION, firstTaken(kindsOfDrive(location = true)) { tried += it })
        assertEquals(1, tried.size)
        for (location in listOf(false, true)) {
            assertThrows(SecurityException::class.java) { firstTaken(kindsOfDrive(location)) { throw SecurityException("No microphone") } }
        }
    }
}
