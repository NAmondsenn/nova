package nova.phone.talk

import android.bluetooth.BluetoothClass.Device
import android.media.AudioDeviceInfo
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RoomTest {
    @Test fun `headphones and headsets are headphones, however they are connected`() {
        for (type in listOf(AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET,
            AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID)) {
            assertTrue("$type", isHeadphones(type, null))
        }
        for (kind in listOf(Device.AUDIO_VIDEO_HEADPHONES, Device.AUDIO_VIDEO_WEARABLE_HEADSET)) {
            assertTrue("$kind", isHeadphones(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, kind))
        }
    }

    @Test fun `a car, a Bluetooth speaker and one which can't be told are not`() {
        for (kind in listOf(Device.AUDIO_VIDEO_CAR_AUDIO, Device.AUDIO_VIDEO_HANDSFREE, Device.AUDIO_VIDEO_LOUDSPEAKER, null)) {
            assertFalse("$kind", isHeadphones(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, kind))
        }
    }

    @Test fun `a car which calls itself headphones never has a voice cut in`() {
        // The brain is only told that a voice may cut in while what plays goes through headphones.
        for (type in listOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET)) {
            for (kind in listOf(Device.AUDIO_VIDEO_HEADPHONES, Device.AUDIO_VIDEO_WEARABLE_HEADSET, null)) {
                assertFalse("$type, $kind", isHeadphones(type, kind, isCar = true))
            }
        }
    }

    @Test fun `the phone's own speaker is not`() {
        for (type in listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_BUILTIN_EARPIECE,
            AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_USB_DEVICE)) {
            assertFalse("$type", isHeadphones(type, null))
        }
    }
}
