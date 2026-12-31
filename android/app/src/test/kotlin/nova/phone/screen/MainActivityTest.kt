package nova.phone.screen

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MainActivityTest {
    @Test fun `each install leads to the switch once, an update too, as each turns it off`() {
        assertTrue(leadsToLight(on = false, quiet = true, installed = 100, led = 0))
        assertFalse(leadsToLight(on = false, quiet = true, installed = 100, led = 100))
        assertTrue(leadsToLight(on = false, quiet = true, installed = 200, led = 100))
    }

    @Test fun `with the switch on there is nowhere to lead`() {
        assertFalse(leadsToLight(on = true, quiet = true, installed = 200, led = 100))
    }

    @Test fun `whoever opens the app for a ring or in a talk isn't led away from it`() {
        assertFalse(leadsToLight(on = false, quiet = false, installed = 200, led = 100))
    }

    private fun next(
        microphone: Boolean = true, bluetooth: Boolean = true, notifications: Boolean = true, car: Boolean = true,
        on: Boolean = true, asked: Boolean = false, answered: Boolean = false,
    ) = nextFor(microphone, bluetooth, notifications, car, on, asked, answered)

    @Test fun `with nothing missing a drive starts`() {
        assertEquals(Next.START, next())
        assertEquals(Next.START, next(asked = true, answered = true))
        assertEquals(Next.START, next(asked = true))
    }

    @Test fun `Android asks for whatever is missing first`() {
        assertEquals(Next.ASK, next(microphone = false))
        assertEquals(Next.ASK, next(bluetooth = false))
        assertEquals(Next.ASK, next(notifications = false))
        assertEquals(Next.ASK, next(microphone = false, bluetooth = false, notifications = false, car = false))
    }

    @Test fun `without the microphone or Bluetooth there is no drive, and the next press leads to where they are allowed`() {
        for ((microphone, bluetooth) in listOf(true to false, false to true, false to false)) {
            assertEquals(Next.REFUSED, next(microphone, bluetooth, asked = true, answered = true))
            assertEquals(Next.ALLOW, next(microphone, bluetooth, asked = true))
        }
    }

    @Test fun `a drive does without its notification, which is asked for once`() {
        assertEquals(Next.START, next(notifications = false, asked = true, answered = true))
        assertEquals(Next.START, next(notifications = false, asked = true))
    }

    @Test fun `why a drive didn't start is said, the first thing to put right first`() {
        assertNull(firstLine(refused = false, off = false, pick = false, failed = false))
        assertEquals("Couldn't start. Try again.", firstLine(refused = false, off = false, pick = false, failed = true))
        assertEquals("Pick your car in Settings first", firstLine(refused = false, off = false, pick = true, failed = true))
        assertEquals("Turn on Bluetooth", firstLine(refused = false, off = true, pick = true, failed = true))
        assertEquals("Allow nearby devices so Nova knows your car", firstLine(refused = true, off = true, pick = true, failed = true))
    }

    @Test fun `with no car picked that comes first, once Android has nothing left to ask`() {
        assertEquals(Next.PICK_CAR, next(car = false))
        assertEquals(Next.PICK_CAR, next(car = false, asked = true, answered = true))
        assertEquals(Next.ASK, next(car = false, bluetooth = false))
    }

    @Test fun `with Bluetooth off there is no list to pick a car from, so that comes before the settings`() {
        assertEquals(Next.TURN_ON, next(car = false, on = false))
        assertEquals(Next.TURN_ON, next(car = false, on = false, asked = true, answered = true))
        assertEquals(Next.ASK, next(car = false, on = false, bluetooth = false))
        // One he has picked is known without it, and it may come on along the way.
        assertEquals(Next.START, next(on = false))
    }

    @Test fun `he is led to the switch for appearing on top once it is wanted, once, and never in the middle of anything`() {
        assertTrue(leadsToTop(wants = true, on = false, quiet = true, led = false, car = false))
        assertFalse(leadsToTop(wants = false, on = false, quiet = true, led = false, car = false))
        assertFalse(leadsToTop(wants = true, on = true, quiet = true, led = false, car = false))
        assertFalse(leadsToTop(wants = true, on = false, quiet = false, led = false, car = false))
        assertFalse(leadsToTop(wants = true, on = false, quiet = true, led = true, car = false))
        // He may be about to drive off, and is taken there another time.
        assertFalse(leadsToTop(wants = true, on = false, quiet = true, led = false, car = true))
    }

    @Test fun `as he first starts hands-free he is asked to let the glow show over his map, until he answers, and not by his car`() {
        assertTrue(asksForGlow(on = false, answered = false, car = false))
        assertFalse(asksForGlow(on = true, answered = false, car = false))
        assertFalse(asksForGlow(on = false, answered = true, car = false))
        assertFalse(asksForGlow(on = false, answered = false, car = true))
    }

    @Test fun `he is asked to let Nova see what plays once it is wanted, until he answers, and never in the middle of anything`() {
        assertTrue(asksForPlayers(wants = true, on = false, quiet = true, answered = false, car = false))
        assertFalse(asksForPlayers(wants = false, on = false, quiet = true, answered = false, car = false))
        assertFalse(asksForPlayers(wants = true, on = true, quiet = true, answered = false, car = false))
        assertFalse(asksForPlayers(wants = true, on = false, quiet = false, answered = false, car = false))
        assertFalse(asksForPlayers(wants = true, on = false, quiet = true, answered = true, car = false))
        assertFalse(asksForPlayers(wants = true, on = false, quiet = true, answered = false, car = true))
    }
}
