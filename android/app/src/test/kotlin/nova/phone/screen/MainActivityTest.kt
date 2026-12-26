package nova.phone.screen

import org.junit.Assert.assertFalse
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
}
