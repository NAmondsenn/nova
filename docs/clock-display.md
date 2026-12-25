# Setting up the clock display

This page puts Nova's face on a small touchscreen that sits beside a satellite: the time and the weather, what is coming up in your calendar, what is playing, and a blob that glows while Nova listens, thinks and speaks.

The screen only shows pages and sends touches and button presses to the brain. The satellite it sits with still does all the listening and speaking. A clock is optional: nothing else in Nova needs one. The reasons for each choice are in decisions [0013](decisions/0013-the-clock-display.md) and [0045](decisions/0045-light-buttons-on-the-clock.md).

## Before you start

You need:

- **Nova running, with a satellite** for the clock to sit with. See [The brain](install/brain.md) and [A Raspberry Pi](install/pi.md).
- **A screen: any Android tablet or old phone that runs [Fully Kiosk Browser](https://www.fully-kiosk.com/)**, on the same home network as the brain. The page is drawn for a screen 800 by 480, on its side, because it was built on a Xiaomi Mi Smart Clock. A screen of another size shows the same page scaled to its width. Only the 800 by 480 screen has been tried, so on another shape something may be cut off at the foot.
- **Fully's paid PLUS licence, for two things only**: the screen's volume buttons changing Nova's volume, and the brightness slider on the settings page. Both go through Fully's JavaScript interface, which Fully keeps for PLUS. Without it the clock still shows everything and takes every touch.
- **Your home network to be one you trust.** The clock is on your Wi-Fi and not on Tailscale, so the page is plain `http` and the clock's password crosses your Wi-Fi unencrypted. Never forward the clock's port from your router.

The clock takes its weather and its background from Home Assistant, its events from Google Calendar and its music from Nova. Each is optional, and a tile whose part is not set up says so.

## Steps

1. **Give the clocks a port.** On the settings page, open Clock displays and set "Port the clock displays connect on" to a port nothing else on the brain uses, such as `8767`. Press Save settings. The port is used once Nova restarts: Status then offers Restart Nova. At `0`, which is how a new install has it, nothing listens.
2. **Open that port to your home network only.** The port listens on every address of the brain. If the brain has a firewall, allow the port from your home network and from nowhere else.
3. **Add the clock.** Under Clock displays, type a name at "New clock", such as `Desk`, choose the satellite it "Hears through", and press Add a clock. The page shows the clock's password, "shown only this once", and under it the address to open, which ends `/display#key=` and the password. Copy the address down: you need it at step 5.
4. **Install Fully Kiosk Browser on the screen** and, if you bought it, enter the PLUS licence.
5. **Set Fully up.** Its menus move between versions, and its settings search finds each of these:
   - The start URL: `http://`, the brain's address on your home network, `:`, the port, then the ending the settings page gave. For example `http://192.168.1.30:8767/display#key=` and the password. The brain's address here is its address on your Wi-Fi, not its Tailscale name.
   - Keep the screen on.
   - With PLUS: switch on the JavaScript interface, and limit it to the brain's page with a URL whitelist of `http://192.168.1.30:8767/*`, with your own address and port, so no other page Fully ever opens can use it.
   - Leave Fully keeping the page's local storage, which is how it comes. The page keeps its password there.
6. **Open the page.** Load the start URL. The page keeps the password and takes it off the address.

**How to tell it worked:** the time shows within a second or two, with no message across the screen. On the settings page, the clock's row under Clock displays has a Brightness slider, "Back to Home after, in seconds", "Hears through", New password and Remove. With PLUS, moving Brightness changes the screen within a second.

## What it shows and does

There are three pages. Swipe left or right, or tap, to change page.

- **Home**: the date and time, a Weather tile, and Next and Later tiles for your calendar. With lights in the room, a button for each of two lights.
- **Coming up**: your next events as a list.
- **Now playing**: the song, its cover and how far through it is. The clock turns to this page when Nova's music starts on the satellite, and back to Home after the music stops, as long after as "Back to Home after, in seconds" says.

What you can do on it:

- **Hold a finger on the screen** and Nova listens through the satellite's microphone, as if you had said the wake word. The blob appears, with what Nova heard under it. Lift the finger when you have finished. This works while the satellite is muted, too.
- **Tap the microphone** to mute or unmute the satellite's microphone. On Home it is the round button beside the time, and on the other pages a small one in the bottom right corner. Crossed out in red means muted.
- **Press the screen's volume buttons** (with PLUS) to change Nova's volume a step: the music's while Nova's own music is playing on that satellite, otherwise Nova's voice. Never the alarms'. The satellite plays a short beep at the new level.
- **The background** is the picture behind your Home Assistant dashboard, if it has one: an uploaded picture or a `/local/` file, as JPEG, PNG or WebP, up to 2 MB. It must be the dashboard's own background, not one view's. A new one is picked up within the hour. With none, the page stays dark.

### The light buttons

Home has a button for each light in the satellite's room, two at most. Tap one to switch the light. Slide a finger along it to set how bright, and the light changes when the finger lifts. The button says "On", "On · 60%" or "Off", takes the light's colour, and follows a change made anywhere else within about five seconds. A light Home Assistant cannot reach is greyed and says "Unavailable". A touch that starts on a light button never turns the page or makes Nova listen.

The buttons need four things, and with any one missing Home simply has none:

1. Home Assistant connected, with an administrator's token ([Home Assistant](home-assistant.md#connecting-it)).
2. MQTT set up, so the satellite is a device in Home Assistant ([Nova as devices in Home Assistant](home-assistant.md#nova-as-devices-in-home-assistant)).
3. That device given an area in Home Assistant. This is the satellite the clock "Hears through".
4. Lights in the same area.

Which two show is not a setting. A room with more than two lights gets the first two by name, in alphabetical order. To change which, rename the lights in Home Assistant or move one to another area. There is no way to switch the buttons off for one clock.

## What the marks and messages mean

| The clock shows | What it means |
|---|---|
| "This clock has no password", across the screen | The address had no password and none was kept. Open the start URL from step 5 again. |
| "Nova didn't accept this clock's password", across the screen | The clock was removed, or given a new password. On the settings page, under Clock displays, press New password beside it and put the new address in Fully's start URL. After five wrong passwords in a row the clock's address is refused for a minute, even with the right one. |
| A small "Can't reach Nova" | The brain is not answering: stopped, restarting, or off the network. The time carries on from the screen's own clock, the pages still turn, and the light buttons are greyed. The clock reconnects by itself. |
| A small "Satellite not connected" | The brain is there and the clock's satellite is not, so there is no microphone button, and a hold or a volume button does nothing. |
| A line along the foot for two seconds | Why the touch you just made did nothing: "Couldn't reach Nova.", "The satellite isn't connected.", "Nova's busy right now.", "Couldn't reach Home Assistant.", "Home Assistant isn't set up.", "Too many tries. Try again in a minute." or "Nova couldn't do that." |
| "Not set up" in the Weather tile | Home Assistant is not connected. "No weather" means it is, and has no forecast. |
| "No calendar" in the Next tile | Google Calendar is not set up. "Nothing coming up" means it is, and nothing is. |

## After an update

The clock reloads its own page after an update of Nova, about a minute after Nova is back, and only while nothing is happening on it. You do nothing.

- **A kiosk app set to keep no storage never reloads itself**, because a reload would lose the clock's password. It keeps its old page until you reload it by hand, and needs the start URL with the password opened again then.
- **A clock set up before Nova 1.0.0** has a page with no code to reload itself. Reload it once by hand in the kiosk app after that update.

## What you should see

- The time within a second or two of the page opening, right to the minute by Nova's clock.
- Three pages that fit the screen, with three dots at the foot.
- A hold brings the blob, and Nova answers through the satellite.
- With lights in the room, their buttons on Home, changing within about five seconds of the lights.
- Music started on the satellite turns the clock to Now playing.
- With PLUS, the volume buttons and the Brightness slider work.
- When the brain restarts, "Can't reach Nova" for about 20 seconds, then the page comes back by itself.

If something else happens, [Troubleshooting](troubleshooting.md) starts with where to look.

## Flashing the Xiaomi clock

You do not need this section for a tablet or a phone that already runs Android apps.

The Xiaomi Mi Smart Clock (X04G) this was built on does not run Android apps as sold. It can be made to, by replacing its system with a community build of LineageOS. That is optional, it is at your own risk, and it can leave the clock unusable.

- **The steps are other people's, not Nova's.** [Decision 0013](decisions/0013-the-clock-display.md), under "Flashing", names what was used: the bootloader is unlocked with `mtkclient`, and the images are flashed with `fastboot` as the `x04g_tools` guide says. Search for those names: this page links none, because nobody has checked a link for it.
- **Make a full backup of the clock first**, before you unlock anything, and keep it somewhere safe. It is the only way back to the system the clock came with. The guides say how.
- **Check what you download.** Decision 0013 records the checksums of the images that were used.
- On the flashed clock, Fully is installed without an app store, with `adb install` from a computer on the same network, after switching on the clock's developer options and its debugging over the network.

Then start at step 1 above.

## Good to know

- **One satellite, any number of clocks.** Each clock has its own name and password. Remove on a clock's row stops it at once.
- **The password is kept only on the clock.** The brain keeps a fingerprint of it, so it cannot be shown again: New password makes another, and the old one stops working at once.
- **If the brain's log says it "Couldn't start the clock displays' server"**, another program has the port. Choose another.
- **The clock's own speaker and microphone are never used.**
