package nova.phone.talk

import android.bluetooth.BluetoothClass.Device
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import org.junit.Assert.assertEquals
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

    @Test fun `only headphones with a microphone are talked through, never the car or a watch`() {
        val headphones = listOf(Device.AUDIO_VIDEO_HEADPHONES, Device.AUDIO_VIDEO_WEARABLE_HEADSET)
        for (kind in headphones) {
            assertTrue("$kind", isHeadset(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, kind, isCar = false))
            // Which some cars say that they are.
            assertFalse("$kind", isHeadset(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, kind, isCar = true))
        }
        for (kind in listOf(Device.AUDIO_VIDEO_CAR_AUDIO, Device.AUDIO_VIDEO_HANDSFREE, Device.WEARABLE_WRIST_WATCH, null)) {
            assertFalse("$kind", isHeadset(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, kind, isCar = false))
        }
        for (type in listOf(AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_BLE_HEADSET)) {
            assertTrue("$type", isHeadset(type, null, isCar = false))
            assertFalse("$type", isHeadset(type, null, isCar = true))
        }
        // The ways of music alone.
        for (type in listOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_BUILTIN_EARPIECE)) {
            assertFalse("$type", isHeadset(type, Device.AUDIO_VIDEO_HEADPHONES, isCar = false))
        }
    }

    private val music = AudioAttributes.USAGE_MEDIA to AudioAttributes.CONTENT_TYPE_MUSIC
    private val speech = AudioAttributes.USAGE_MEDIA to AudioAttributes.CONTENT_TYPE_SPEECH

    @Test fun `another app's music is known, whatever Nova says meanwhile`() {
        for (own in 0..2) {
            val hers = List(own) { speech }
            assertTrue(othersPlay(hers + music, own))
            assertTrue(othersPlay(hers + (AudioAttributes.USAGE_UNKNOWN to AudioAttributes.CONTENT_TYPE_UNKNOWN), own))
            // A podcast is speech, as she is.
            assertTrue(othersPlay(hers + speech, own))
            assertFalse(othersPlay(hers, own))
        }
        // Hers has begun, and Android has yet to say so.
        assertFalse(othersPlay(emptyList(), 1))
        assertTrue(othersPlay(listOf(music), 1))
    }

    @Test fun `directions, calls, notifications and alarms are no music`() {
        for (usage in listOf(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE, AudioAttributes.USAGE_VOICE_COMMUNICATION,
            AudioAttributes.USAGE_NOTIFICATION, AudioAttributes.USAGE_NOTIFICATION_RINGTONE, AudioAttributes.USAGE_ALARM)) {
            for (type in listOf(AudioAttributes.CONTENT_TYPE_UNKNOWN, AudioAttributes.CONTENT_TYPE_SPEECH,
                AudioAttributes.CONTENT_TYPE_SONIFICATION)) assertFalse("$usage, $type", othersPlay(listOf(usage to type), 0))
        }
    }

    @Test fun `a ring isn't played as music with that below a quarter`() {
        // As many steps as phones have.
        for (most in listOf(15, 25, 30, 150)) {
            for (volume in 0..most) assertEquals("$volume of $most", volume >= most / 4.0, loudEnough(volume, most))
        }
    }
}
