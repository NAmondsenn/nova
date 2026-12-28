package nova.phone.walk

import android.app.Application
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Handler
import nova.phone.talk.CallMode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.AudioDeviceInfoBuilder
import java.util.concurrent.Executor

/** What Android's own sound was asked for, by whichever AudioManager, and what it makes of that. */
private object Android {
    var mode = AudioManager.MODE_NORMAL
    var wanted: AudioDeviceInfo? = null
    var talksThrough: AudioDeviceInfo? = null
    val devices = mutableListOf<AudioDeviceInfo>()
    val listeners = mutableListOf<Any>()

    // What it does as it is asked for a device: it takes it, or not, or throws.
    var answer: () -> Boolean = { true }

    // Whether it throws as its listeners are taken back.
    var forgets = false

    fun reset() {
        mode = AudioManager.MODE_NORMAL
        wanted = null
        talksThrough = null
        devices.clear()
        listeners.clear()
        answer = { true }
        forgets = false
    }

    fun talksThrough(device: AudioDeviceInfo?) {
        talksThrough = device
        for (each in listeners.filterIsInstance<AudioManager.OnCommunicationDeviceChangedListener>()) each.onCommunicationDeviceChanged(device)
    }
}

/** Stands in for Android's AudioManager, for all which [PhoneHeadset] asks of it. */
@Implements(AudioManager::class)
class PretendAudio {
    @Implementation fun getMode() = Android.mode

    @Implementation fun setMode(mode: Int) {
        Android.mode = mode
    }

    @Implementation fun getAvailableCommunicationDevices(): List<AudioDeviceInfo> = Android.devices
    @Implementation fun getCommunicationDevice(): AudioDeviceInfo? = Android.talksThrough

    @Implementation fun setCommunicationDevice(device: AudioDeviceInfo): Boolean {
        // Android notes the wish before it looks whether it can be met.
        Android.wanted = device
        return Android.answer()
    }

    @Implementation fun clearCommunicationDevice() {
        Android.wanted = null
    }

    @Implementation fun addOnCommunicationDeviceChangedListener(on: Executor, listener: AudioManager.OnCommunicationDeviceChangedListener) {
        Android.listeners += listener
    }

    @Implementation fun removeOnCommunicationDeviceChangedListener(listener: AudioManager.OnCommunicationDeviceChangedListener) {
        require(!Android.forgets && Android.listeners.remove(listener)) { "It isn't there" }
    }

    @Implementation fun registerAudioPlaybackCallback(callback: AudioManager.AudioPlaybackCallback, handler: Handler?) {
        Android.listeners += callback
    }

    @Implementation fun unregisterAudioPlaybackCallback(callback: AudioManager.AudioPlaybackCallback) {
        Android.listeners -= callback
    }
}

/** That the phone's mode and its way of talking are given back, whatever Android makes of being asked for them. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class, shadows = [PretendAudio::class])
class PhoneHeadsetTest {
    private val mode = CallMode({ Android.mode }, { emptyList() }, { 0 })
    private val headset by lazy { PhoneHeadset(RuntimeEnvironment.getApplication(), mode, { it !== cars }, { true }) }
    private val phones = device(AudioDeviceInfo.TYPE_BUILTIN_EARPIECE)
    private val his = device(AudioDeviceInfo.TYPE_BLUETOOTH_SCO)
    private val cars = device(AudioDeviceInfo.TYPE_BLUETOOTH_SCO)

    private fun device(type: Int) = AudioDeviceInfoBuilder.newBuilder().setType(type).build()

    @Before fun begin() {
        Android.reset()
        Android.devices += listOf(phones, cars, his)
        Android.talksThrough = phones
    }

    private fun assertGivenBack() {
        assertEquals(AudioManager.MODE_NORMAL, Android.mode)
        assertEquals(null, Android.wanted)
        assertFalse(headset.here)
        assertFalse(mode.inCall)
    }

    @Test fun `it is taken as in a call, comes once Android says so, and all of it is given back`() {
        var changes = 0
        headset.onChanged = { changes++ }
        assertTrue(headset.take())
        assertEquals(AudioManager.MODE_IN_COMMUNICATION, Android.mode)
        assertTrue(Android.wanted === his)
        assertFalse(headset.here)
        // Which is no call.
        assertFalse(mode.inCall)
        Android.talksThrough(his)
        assertTrue(headset.here)
        assertFalse(headset.back)
        Android.talksThrough(phones)
        assertFalse(headset.here)
        assertEquals(2, changes)
        headset.letGo()
        assertGivenBack()
        assertTrue(headset.back)
        assertEquals(emptyList<Any>(), Android.listeners)
    }

    @Test fun `one which Android won't give, or throws at being asked for, leaves nothing taken`() {
        for (answer in listOf({ false }, { throw IllegalArgumentException("It has just gone") }, { throw SecurityException("Not allowed") })) {
            Android.answer = answer
            assertFalse(headset.take())
            assertGivenBack()
            assertEquals(emptyList<Any>(), Android.listeners)
        }
        Android.answer = { true }
        assertTrue(headset.take())
        headset.letGo()
        assertGivenBack()
    }

    @Test fun `it is given back though something else goes wrong with that`() {
        assertTrue(headset.take())
        Android.talksThrough(his)
        Android.forgets = true
        headset.letGo()
        assertGivenBack()
    }

    @Test fun `the car is no headset, and nor is the phone itself`() {
        // Android takes the two for equal.
        Android.devices.removeAll { it === his }
        assertFalse(headset.there)
        assertFalse(headset.take())
        assertGivenBack()
    }

    @Test fun `only one of Bluetooth's low energy is given a moment to settle`() {
        assertTrue(headset.take())
        assertEquals(0L, headset.settles)
        headset.letGo()
        Android.devices += device(AudioDeviceInfo.TYPE_BLE_HEADSET)
        assertTrue(headset.take())
        assertTrue(headset.settles > 0)
        headset.letGo()
        assertGivenBack()
    }
}
