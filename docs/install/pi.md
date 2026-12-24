# A Raspberry Pi

This page takes a Raspberry Pi from a new card to a satellite that answers its wake word in a room.

## Before you start

- [The brain](brain.md) running, with its settings page open on your phone or laptop.
- A Raspberry Pi with Raspberry Pi OS (64-bit). A Raspberry Pi 5 is what is promised to work.
- A USB speaker and a USB microphone, or one USB device that is both, such as a speakerphone. Plug them in before you start. The Pi's own HDMI and headphone outputs are not used.
  - The author's Pi uses a Veetop omnidirectional USB microphone, and a UGREEN USB sound adapter into Edifier R1280DBs speakers. Other USB ones should work too, but these are the ones known to.
- A name for the Pi in lower-case letters, digits and hyphens, such as `kitchen`, given when you write its card. It is the name Nova knows this satellite by.
- [Tailscale](tailscale.md) installed and signed in on the Pi, in the same account as the brain, with key expiry switched off for it.

Everything on the Pi is typed as its own user, not as root and without `sudo` in front. Set-up asks for sudo itself where it needs it.

## Steps

1. On the Pi, run `hostname` and note what it prints. If it has capital letters or anything but lower-case letters, digits and hyphens, rename the Pi first (Raspberry Pi OS's `raspi-config` changes the hostname) and restart it.
2. On the settings page, open Set-up and choose Raspberry Pi. It shows these same steps in short, with the two lines for the release your brain is on and the brain's address.
3. Still under Set-up, at "Its password", type the Pi's name and press Add a satellite. The page shows the password for it once. Leave it on the screen, or copy it: you paste it in at step 6.
4. On the Pi, check git is there with `git --version`. Raspberry Pi OS has it. On Raspberry Pi OS Lite, install it:

   ```bash
   sudo apt install git
   ```
5. Fetch Nova and run its set-up, with the two lines Set-up shows. For release 1.0.0 they are:

   ```bash
   git clone --branch v1.0.0 https://github.com/NAmondsenn/nova.git
   cd nova && bash setup.sh
   ```

   git says "You are in 'detached HEAD' state", which is how fetching a release looks: nothing is wrong.
6. Answer set-up's questions, which are listed below.
7. Say the wake word you chose, "Hey Jarvis" if you took the first, wait for the short blip, and ask the time.

## What set-up asks

Set-up first checks the Pi and names the speaker and the microphone it found. Then it asks these, in this order. Pressing Enter takes the answer in square brackets. If sudo asks for a password along the way, it wants the Pi user's own.

| It asks | What to answer |
|---|---|
| `Wake word, by its number` | The number of the word this Pi listens for. 1 to 4 are ready to use: Hey Jarvis, Alexa, Hey Mycroft and Hey Rhasspy. 5 is a model of your own, and set-up then asks for the words it listens for. Nova comes with no model for "Hey Nova" itself, so that is choice 5: [The wake word](../wake-word.md) says how to make one. |
| `Spotify Connect speaker name` | Enter. |
| `The brain's address, as name:port on your tailnet` | Enter, if the brain is called `nova` on your tailnet. Otherwise the address Set-up shows under "The brain's address". |
| `Password` | Set-up says the name the brain knows this Pi by, then asks. Paste the password from step 3. Nothing shows as you type or paste. |
| `Speaker card` and `Microphone card` | Enter for each, to use the ones it found. |
| `Install raspotify, so the Pi shows up as a Spotify speaker?` | Enter, for no, unless you use Spotify Premium and want this Pi as a speaker for it. [Music](../music.md) covers it. |

Before the first question it installs the system packages and the Python packages, and after the password it fetches the wake-word models. After the last question it sets the satellite to start at boot, as the `nova-satellite` service, and starts it.

**The sound step.** Under "Shared audio" set-up reads what the speaker and the microphone can take, writes `/etc/asound.conf` to match, so Nova and other programs can share them, and opens each for a second to try it. A speaker may click. It should end with "Both opened, so Nova can use them". If it says one "wouldn't open", check it is plugged in, run `bash setup.sh` again, and if it still won't, try another device. A file that was there before Nova is kept as `/etc/asound.conf.before-nova`.

## How to tell it worked

- Shortly after set-up finishes, once the Pi has reached the brain, it plays a short sound to say it is ready. It plays none in the quiet hours, 23:00 to 07:00 unless you have changed them.
- On the settings page, under Set-up, "See it connect" lists the Pi as "Connected. Its settings are under Satellites."
- You say the wake word, hear a short blip, ask "what time is it?", and Nova answers.

Next: [What it can do](../what-it-can-do.md).

## If something stops you

- **Set-up stops at "Checking this machine".** Its ✗ line says why. The usual one is running it as root or with `sudo`: run it as the Pi's own user.
- **It found no speaker or no microphone.** Set-up carries on and writes no sound settings. Plug the device in and run `bash setup.sh` again: it keeps your answers and asks again only about the sound cards and Spotify.
- **You left the password blank, or it was refused.** The satellite does not start without one. On the settings page, under Satellites, press New password beside the Pi, then on the Pi run `bash setup.sh --new-password` in the `nova` folder and paste it in.
- **It does not connect.** `journalctl --user-unit nova-satellite -f` on the Pi shows what it is doing: a healthy start has a line starting "Connected to the brain at" and one starting "Listening for" with the wake word. Recent problems, under Status on the settings page, shows what the brain saw. [Troubleshooting](../troubleshooting.md) has the rest.

## Good to know

- **A second Pi** is set up the same way. What differs is its name: give it one of its own, add it under that name, and paste its own password.
- **Rooms.** Nova learns which room a satellite is in from Home Assistant, which needs MQTT and an administrator's token: [Home Assistant](../home-assistant.md) has the steps. Until then each satellite is a room of its own.
- **What set-up takes as a speaker and a microphone.** A USB speaker and a USB microphone, or one USB device that is both, such as a speakerphone or a headset. Where there is a separate microphone, set-up uses that one. It writes the sound settings for what each device says it can take, mono or stereo.
- A satellite has no mode without its brain: with the brain out of reach it rings its timers and alarms and says it can't reach the server.
- The only secret a Pi holds is its own password. Your keys stay on the brain.
- The brain updates each satellite: press Update Nova on the settings page, under Updates. [Updating and removing](../updating-and-removing.md) has the rest, and [The wake word](../wake-word.md) says how to change the word later.
- Set-up is safe to run again: what is already set up is left as it is.
