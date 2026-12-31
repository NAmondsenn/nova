package nova.phone

import org.junit.Assert.assertEquals
import org.junit.Test

class ScreensTest {
    private val told = mutableListOf<Boolean>()
    private val screens = Screens { told += it }

    @Test fun `the next ring's screen starts before the last one's stops, and one is there all along`() {
        screens.started()
        screens.started()
        screens.stopped()
        assertEquals(listOf(true), told)
        screens.stopped()
        assertEquals(listOf(true, false), told)
        screens.started()
        assertEquals(listOf(true, false, true), told)
    }
}
