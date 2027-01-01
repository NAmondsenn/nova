# Troubleshooting

This page goes through what can go wrong, by what you see or hear. Find your heading, or search the page for the sentence Nova said.

## Before you start

- Nova is in two parts. The **brain** is Nova on your home server: it hears what's said, works out the answer, speaks it and keeps the timers. A **satellite** is a Pi, a PC, a Mac or an Android phone: it listens for you and plays what it's sent. Each entry says which one to look on.
- On the brain, `systemctl`, `journalctl` and `tailscale` are run as root. Anything that reads Nova's settings, keys or data is run as the `nova` user, with `runuser -u nova -- ` in front, from Nova's folder (`/home/nova/nova` on an install that followed [The brain](install/brain.md)).
- On a Pi, everything is run as the Pi's own user, never with `sudo`, from Nova's folder (`cd ~/nova` on an install that followed [A Raspberry Pi](install/pi.md)).
- Where an entry names a setting like `thresholds.vad_threshold`, it goes in that machine's own `config.yaml`, which is `~/.config/nova/config.yaml` on the brain and on a Pi. [Settings reference](configuration.md) says how.

## Where to look first

1. **The settings page.** A section that needs you is listed first, above the search box. Open Status: its tiles say how long Nova has been running, how long a typical reply takes, whether speech to text is ready and whether notifications are connected. Under them, Recent problems lists the last eight warnings and errors from the brain's log, newest first, or "No problems lately." Most of what goes wrong on the brain is named there in a sentence.
2. **The section the problem belongs to.** Music, Calendars and lists, Updates and the others each say what is missing and where it goes.
3. **The brain's log**, on the brain, as root:

   ```bash
   journalctl -u nova-backend -n 100
   ```
4. **A Pi's log**, on the Pi. It says whether the wake word was heard and whether the Pi can reach the brain:

   ```bash
   journalctl --user-unit nova-satellite -n 100
   ```
5. **A computer's log.** `satellite.log` and `launcher.log`, in `%LOCALAPPDATA%\nova\data\logs` on a PC and `~/Library/Application Support/Nova/data/logs` on a Mac. A PC also has `satellite-stderr.log` there.

The same logs are kept as files: `backend.log` on the brain and `satellite.log` on a Pi, in `~/.local/share/nova/logs`, each started afresh at 5 MB with the last three kept. Log lines that quote what was said or asked are written only while "Keep what's said in the logs" is on, on the settings page, under Everything else. It is off on a new install, so switch it on while you look for a mishearing. While it is on, each day's conversations are also kept as plain text on the brain, in `conversations` in that folder: a line for everything said to Nova and everything Nova said, with its time and satellite, for 90 days.

To watch a log as things happen, put `-f` in place of `-n 100`. To start Nova again, which stops whatever it was doing and may play its ready sound on a Pi:

```bash
systemctl restart nova-backend             # on the brain, as root
```
```bash
systemctl --user restart nova-satellite    # on a Pi
```

On a PC or a Mac, choose Restart Nova on this computer in the icon's menu.

## The settings page does not open

- **Nothing answers, or the browser warns about the certificate.** Open the page at `https://` and the brain's full name on your tailnet, not its short name and not `http://`. `tailscale serve status` on the brain shows the address. If it shows nothing for port 443, the second `tailscale serve` line of [The brain](install/brain.md), step 7, was not run, or HTTPS certificates are not switched on for your tailnet ([Tailscale](install/tailscale.md), step 4).
- **The browser cannot find the name.** The phone or laptop is not on your tailnet: Tailscale is off on it, signed out, or signed in to another account. Or the brain itself has been signed out: see "Tailscale signed a machine out" below.
- **The page says "Tailscale says you are" and a login that "isn't let in".** The page saw you, and that login is not on its list. [The brain](install/brain.md#if-something-stops-you) has the three lines that add it. A GitHub sign-in to Tailscale is a login like `name@github`, not an email address: copy the login from the sentence.
- **The page says "This request didn't come through Tailscale."** The request reached the page without passing through `tailscale serve`. Open the page at the https address.
- **Nova is not running.** On the brain, `systemctl is-active nova-backend` says so. See "Nova won't start" below.

The brain's log has a line for each visitor it turned away, starting "Settings page: turned away". For the page at a public address, see the last sections of this page.

## A satellite or a computer can't reach Nova

A Pi says "Sorry, I can't reach Nova right now." A computer's icon turns grey. A phone's orb turns grey over "Can't reach Nova": see [The phone's app](#the-phones-app) below. Until the brain is back in reach a satellite still rings its timers and alarms from its own copy.

1. **Read what the satellite says.** A Pi's log has a line starting "Can't connect to the brain at", with the reason in brackets and, where there is one, what to do. A computer says the same in fewer words when you rest the pointer on its icon: see "The PC app or the Mac app" below.
2. **The password was turned away.** On the settings page, under Satellites, press New password beside that satellite. On a Pi, run `bash setup.sh --new-password` in Nova's folder and paste it in. On a computer, run Nova's installer again and give it the new one. Do not remove the satellite and add it again for this: removing it moves its timers, alarms and routines to the default satellite, and adding it does not bring them back.
3. **The brain does not know the satellite.** It is known by the name it was added under on the settings page, which must match the machine's own name, or `backend.satellite` in the satellite's settings. Add it under Satellites, or correct the name.
4. **No computer of that name was found.** Tailscale is off or signed out on the satellite, or `backend.address` in its settings is not the brain's name on your tailnet.
5. **No answer.** Check the brain is running (`systemctl is-active nova-backend`), then what it says of its Tailscale address: `journalctl -u nova-backend | grep "Tailscale address"`. If it couldn't listen there, use the way back in [How satellites reach the brain](install/brain.md#how-satellites-reach-the-brain).

What the brain saw is under Recent problems: a line starting "Refused a satellite:" for a name it does not know, and one saying the satellite "hung up part way through the handshake" for what is most likely a wrong password. A satellite is turned away from the moment New password is pressed until it has the new one.

**Tailscale signed a machine out.** Run `tailscale status` on the brain and on the satellite. If it says the machine is logged out or its key has expired, run `tailscale up` again, and switch key expiry off for it ([Tailscale](install/tailscale.md), step 5). An expired key on the brain looks like every satellite failing at once and the settings page not opening.

**After an installer's check.** The PC's and the Mac's installers try the address and the password before they finish. Each try that worked leaves one line under Recent problems, which starts "Dropped" and that machine's address, then says "which didn't finish the handshake". It is the try itself, and harmless.

## Nova won't start

- **The brain.** `journalctl -u nova-backend -n 30` on the brain. A start that cannot work ends with one line that says what is wrong, then "Nova hasn't started:" and what to do: a setting that is misspelt or out of range, with the file and the setting named and a guess at the one you meant; something set-up installs that is not there; or the satellites' port in use by another program. Put it right, then `systemctl start nova-backend`. Nova does not try again by itself after one of these.
- **A line saying "Nova's brain stopped on an error it didn't expect"**, with a traceback after it, is a fault in Nova. systemd starts it again, up to five times in ten minutes. If it keeps happening after an update, see "An update failed" below; otherwise the traceback is what to put in a bug report, once you have read it for anything private.
- **A Pi.** Its log ends the same way. A line starting "A satellite needs" and naming its brain's address or its password means set-up was left without one: run `bash setup.sh --new-password` on the Pi for the password, or put the brain's address in the Pi's settings as `backend.address`.
- **A PC or a Mac** shows a grey icon that says "Nova: can't start." and what is missing in which file. Run its installer again.
- **A setting the log calls "no longer used"** is only a warning. Delete the line it names.

## The PC app or the Mac app

Rest the pointer on Nova's icon. When something is wrong it says the one thing that matters most, after "Nova: ", and the menu's first line says the same.

| The icon says | What to do |
|---|---|
| "can't start." and a file | Run Nova's installer again on that computer and give what it asks for. |
| "wrong password. Press New password for this computer on the settings page" ("this Mac" on a Mac) | Do that, then run the installer again and paste the new password. |
| "the brain doesn't know this computer. Add it on the settings page" ("this Mac" on a Mac) | Add it under Satellites, under the name the installer was given. |
| "can't find the brain. Is Tailscale on?" | Open Tailscale on the computer and sign in. |
| "can't reach the brain from here. Is Tailscale on?" (a Mac away from home) | The same. |
| "the brain isn't answering" | See "A satellite or a computer can't reach Nova" above, step 5. |
| "no sound from the microphone. Check it's connected and switched on" | Check which microphone the computer has as its default. |
| "not allowed to use the microphone." (a Mac) | Choose that line of the menu: it opens the place in System Settings. |
| "not allowed to run in the background." (a Mac) | Allow Nova in System Settings, General, Login Items. |
| "away from home" (a Mac) | Nothing is wrong. See below if the Mac is at home. |

"Run Nova's installer again" means, in the folder Nova's code is in, `powershell -ExecutionPolicy Bypass -File scripts\windows\setup.ps1` on a PC or `bash scripts/mac/setup.sh` on a Mac. It keeps your settings. [The PC](install/pc.md#if-something-stops-you) and [The Mac](install/mac.md#if-something-stops-you) list the ways the installer itself stops.

- **No icon.** On a PC, look behind the arrow by the clock in the system tray: Windows tucks a new icon there. If there is none, `launcher.log` says why Nova did not start.
- **The shortcut does nothing.** Choose Listen in the icon's menu. If that works, another program has the shortcut: change "Shortcut to listen" on the settings page, under Satellites.
- **A Mac at home says "away from home".** It decides by which route it would take to the home network. If Tailscale carries a subnet route for your home network, the Mac's route goes through Tailscale and it reads as away. In Terminal, `route -n get` and an address on your home network shows the interface: it should be the Wi-Fi or Ethernet one, not one starting `utun`. If your home network is not the brain's own, set "Home network, for telling when a computer is away" on the settings page, under Satellites.
- **A Mac's update says "Nova.app was rebuilt, so the Mac needs its permissions again."** The row gives the steps: open Nova on the Mac and allow the microphone, then put Nova into Accessibility again.

## The phone's app

Nova's app for Android says what is wrong in a few words, on its first screen or under the orb.

| The app says | What to do |
|---|---|
| "Is Tailscale on?" | Open Tailscale on the phone and switch it on. If it is on, type the settings page's address in the second box, as your browser shows it. |
| "Can't reach Nova" | Check the phone has a signal and that Tailscale is on. Then see whether another satellite can reach the brain: "A satellite or a computer can't reach Nova" above. |
| "Nova doesn't know this phone. Add it again in settings." | The phone was removed, or its password was changed. Press the gear, then the button at the top of the page. |
| "Nova isn't allowed to use the microphone." | Tap the orb. Android's page for the app opens: allow the microphone there. |
| "You're on a call" | Nothing is wrong. Nova doesn't listen during a phone call. |

- **The app can't find Nova after the brain's Tailscale name changed.** The app keeps the name it was added with. In Android's Settings, open Apps, Nova, Storage, and clear its data. Then open Nova and add the phone again.
- **"Is Tailscale on?" and it is.** The app asks Android whether a VPN is on, which is what Tailscale counts as. The second box works either way.
- **Nova goes quiet on a phone when another app speaks**, such as a map giving a direction. That is on purpose.
- **Your voice doesn't cut in on a reply.** It does only with headphones on. For Bluetooth ones Nova has to be allowed "Nearby devices", in Android's page for the app. A tap always works.
- **Nova answers, and a late answer never comes.** The app lets go of the brain half a minute after you leave it. What comes later goes to your phone through ntfy, if you have it set up.
- **"Download" or "New version" leads to a page that isn't there.** That version of the app has not been released yet. The one you have goes on working.

### Hands-free

[Hands-free](install/phone.md#hands-free) says how it should go. What the screen says is in the notification too, for the lines which mean that it isn't listening.

| The app says | What to do |
|---|---|
| "Can't listen yet" | The phone has no model for "Hey Nova" which it can use. On the brain, check that `/home/nova/.local/share/nova/phone-wake/hey_nova.onnx` is there, by exactly that name, and that the `nova` user can read it. Then leave Nova open on the phone for a minute, with a signal. A tap on the orb works meanwhile. |
| "Not hearing anything" | Android gives the phone's microphone to another app, or to none. [Which app has the microphone](install/phone.md#which-app-has-the-microphone) says how to see. Look at the phone's quick settings too: "Mic access" has to be on. Nova tries again by itself, every second. |
| "Muted" | The phone was muted from the settings page, Home Assistant or another satellite. Switch its microphone on under Satellites, or say "unmute my phone" at another satellite. Ending hands-free and starting it again does it too. |
| "Turn on Bluetooth" | You have no car picked yet, and Nova can only list your devices with the phone's Bluetooth on. Switch it on, and press "Hands-free mode" again. |
| "Pick your car in Settings first" | Press the gear, then Satellites, and pick it at "Your car" on the phone's row. If "Your car" isn't there, switch Bluetooth on, allow Nova "Nearby devices" in Android's page for the app, and open Nova again. After installing Nova afresh you pick it again. |
| "Allow nearby devices so Nova knows your car" | Press "Hands-free mode" again. Android's page for the app opens: allow Nearby devices under Permissions. |
| "Your car isn't connected yet" | Nova counts this as a walk until the phone's Bluetooth has the car, and doesn't listen for "Hey Nova". See that the phone is connected to the car, and that "Your car" is the right device. It listens by itself from then on. |
| "Bluetooth is off" | As above, and the phone can't find your car while its Bluetooth is off. Switch it on. |
| "Full access", with the switch off | Nothing is wrong. Something big waits for your OK on the phone, as at home. To say yes aloud instead, tap it when you have stopped, and give your fingerprint. |
| "Approve this phone's fingerprint in the notification" | Open the notification "Approve?" and approve it. If none came, see [An approval does not arrive](#an-approval-does-not-arrive). |
| "Set a screen lock to use full access" | The phone has no PIN, pattern or password. Set one in Android's settings, then go back to Nova and tap "Full access". |
| "Couldn't start. Try again." | Android wouldn't let hands-free begin, as when the phone is locked just after the press. Press "Hands-free mode" again. |

**A press on the headphones does nothing on a walk**

- **Nothing at all, or another assistant answers.** [Which app the press is for](install/phone.md#which-app-the-press-is-for) has the two things to set: the headphones' own app, and Android's question.
- **Nova opens instead of listening.** Hands-free is off. Press "Hands-free mode" first.
- **It works unlocked and not locked.** Android asked which app to use, and you picked "Just once". Press again with the phone unlocked, and pick "Always".
- **The second press does nothing.** Android passes one on at most every five seconds. While the headphones listen it has to be the press which hangs up a call: [On a walk](install/phone.md#on-a-walk) has what it does.
- **A conversation ends by itself.** The headphones' microphone dropped out, which looks the same as a press, or couldn't be had again. Press and say "let's talk".
- **The short sound takes five seconds.** The headphones' microphone didn't come, and Nova hears you by the phone's own. See that the headphones are allowed calls: Android's Settings, Connected devices, the headphones, "Calls". Another app in a call has their microphone too.
- **The screen says "Tap to talk" with headphones on.** Nova has to be allowed "Nearby devices" to tell headphones from a speaker or a car: Android's page for the app, Permissions.
- **Everything sounds like a phone call.** That is so while you speak and through a conversation. If it stays so afterwards, end hands-free. If that doesn't help, force Nova to stop in Android's page for the app, which gives the headphones back.

**"Hey Nova" isn't heard in the car**

- **Look at the screen first.** It has to say "Say Hey Nova". "Tap to talk" or "Press your headphones to talk" means a walk. If the car is connected all the same, earbuds or a speaker may have had the phone's sound as you started: disconnect them, end hands-free and start again.
- **Is the phone where it can hear you?** It listens on its own microphone, not the car's. A pocket, a bag or a closed tray is too much.
- **Is your music very loud?** Nova takes its own voice out of what it hears, and not your music. Turn it down a little.
- **Lower "How sure the phone must be it heard Hey Nova"**, on the settings page, under Hands-free. If it then wakes when nobody called, raise it again.
- **Is the model used to a car?** One which was only taught in quiet rooms misses more there: see [On a phone, in the car](wake-word.md#on-a-phone-in-the-car).
- **A tap on the orb always works.**

## An update failed or says "Needs you"

On the settings page, under Updates, each machine has a row. A row that is not "Up to date" says why in a sentence.

- **"Needs you".** The row has a command to run, with a Copy button, and says where: on the brain as root, or on a satellite as its own user. Usually the new code is already in, and the command does what only root or set-up can. If the sentence is about the code itself, nothing was updated:
  - **It is a shallow clone, or on another branch.** Run the command, then press Update Nova again.
  - **It "has local changes".** The command only shows which file of Nova's was edited. Put it back (on the brain, `runuser -u nova -- git -C /home/nova/nova checkout` and the file's name), then press Update Nova again.
  - **It "has gone its own way".** Somebody made a commit there, and the command only shows it. The update will not go over it: keep it on a branch of its own, and put `main` back to GitHub's.
- **"Failed", with a step.** The new code was taken back out, and Nova is running what it ran before. `journalctl -u nova-update` on the brain shows what the step printed.
- **"Failed", at the settings check.** The new code would refuse one of your settings, and the sentence names it. Nova was left running as it was. Put the setting right, then press Update Nova again.
- **"The new code didn't start, so it was taken back."** The brain is on the code from before. A Pi's row says "The new code didn't reconnect to the brain within 3 minutes, so it was taken back." If either misbehaves afterwards, see [If an update goes wrong](updating-and-removing.md#if-an-update-goes-wrong).
- **"The Pi's code has local changes, so it wasn't updated."** A file of Nova's own was edited on the Pi. `git status` in Nova's folder there names it, and `git checkout` with the file's name puts it back.
- **"Didn't start".** Nova was busy for too long. Press Update Nova again when nothing is playing or ringing.
- **"Too old to update itself: set it up again once".** Run that machine's set-up or installer once by hand.
- **A satellite stays "Behind".** It updates when it next connects. A Mac updates only while you are logged in at it.

## Nova doesn't make a sound

On the Pi:

1. **Check the speaker itself**: its power, its volume, and its input. Some USB speakers have a switch between inputs.
2. **Play a sound directly**, to rule Nova out. This plays a short chime in the room:

   ```bash
   aplay -D default sounds/listening.wav
   ```
3. **If that is silent, check the sound card names.** `aplay -l` lists the speakers the Pi sees. `/etc/asound.conf`, which set-up wrote, names one by its card (`hw:CARD=...`). If you have swapped the speaker, its card's name has changed: run `bash setup.sh` again, which keeps your answers and asks again about the sound cards, then restart the satellite.

If set-up said a speaker or microphone wouldn't open, check `aplay -l` and `arecord -l` list it, run set-up again, and if it still won't, try another device.

## Nova's voice or the music crackles

On the Pi, which plays everything:

- **Look for "The speaker ran dry" in its log.** It is written, once a minute at most, when the speaker was not given sound quickly enough. "The microphone overflowed" is the same the other way round: some of what was said was lost.
- **If it keeps appearing**, the mend today is a change to Nova's own code, not a setting: in `voice_assistant/speaker.py` on the Pi, raise `OUTPUT_LATENCY` by 0.02 and restart the satellite. Stopping a sound then takes that much longer. A Pi whose code has been edited is not updated: Update Nova says "The Pi's code has local changes, so it wasn't updated." So before each update, undo it on the Pi, in Nova's folder, and make the change again afterwards:

  ```bash
  git checkout voice_assistant/speaker.py
  ```

## Nova doesn't hear me

- **Is the wake word heard at all?** Look for "Wake word detected" in the Pi's log. If it never appears, come closer, or lower "How sure Nova must be it heard its wake word" on the settings page, under Sound and voice. A small USB microphone only picks up so much from across a room.
- **Heard, then nothing.** The brain's log says "No speech within" and a number of seconds: the wake word was heard and the request was not. Speak sooner, or louder.
- **Muted?** A muted satellite does not hear the wake word at all, and stays muted through restarts. Its row on the settings page, under Satellites, shows it.
- **Was the microphone unplugged?** The Pi reopens it by itself. Its log says "No audio from the microphone", then "Microphone working again". If it never comes back, check `arecord -l` lists it.
- **Listening for a wake word you did not choose?** The satellite has no model for the one it was set up with, so "Hey Jarvis" is standing in; its row on the settings page, under Satellites, says so. [Changing the wake word later](wake-word.md#changing-the-wake-word-later) says how to add the model or choose a stock word.
- **Nova stopped waking for you after a voice check was trained.** Set "How sure Nova must be it's your voice" to 0 on the settings page, under Sound and voice: it is used straight away. [Waking only for your voice](wake-word.md#waking-only-for-your-voice) says how to put the check before back.

## Nova doesn't hear "Hey Nova" over music

On the Pi, which takes what it plays back out of what it hears:

- **Is echo cancelling on?** The Pi's log says "Echo cancelling on" at start and, once music has played for 10 to 20 seconds, a line starting "Echo cancelling: what's played is heard". Until that second line the music is not being taken out yet. Without the first, `audio.echo_cancellation` is off in the Pi's settings.
- **It only takes out what Nova plays itself**: Navidrome's music, its voice and its timers. Spotify plays beside Nova on a Pi, so it cannot be taken out.
- **It takes the music down, not away.** Loud music right next to the microphone can still drown you out. Turning it down a little helps a lot.

## Nova ignores me while something is playing

While a media player that Home Assistant puts in the satellite's room is playing, such as a film on a computer, the wake word has to be surer, and Nova answers only a clear command or question. Nova's own music does not count.

- **Hard to wake.** The wake word then needs the higher of two settings under Sound and voice: "How sure Nova must be it heard its wake word", and the same "while something's playing in the room". Lowering the second makes Nova easier to wake, and lets more of what's playing wake it too. The Pi's log has a line for each wake word the higher setting dropped, starting "Heard 'Hey Nova'" and saying "but something's playing in the room".
- **Woken, then nothing said or done.** The brain's log says "Taken as speech from what's playing, so ignored". Say it again as a plain command, or pause what's playing. Stop, pause, volume and timers are never ignored this way.
- **Nothing you know of is playing.** The brain's log has a line starting "Something's playing in the", with the players Home Assistant says are playing in that room in brackets: often a browser tab left on.

## Nova cuts me off, or keeps listening

The brain decides when you have stopped. On the settings page, under Sound and voice:

- **Cut off mid-sentence.** Raise "Seconds of quiet which end what you're saying".
- **Keeps listening after you have finished.** Something in the room sounds like speech, such as a television. Raise `thresholds.vad_threshold` in the brain's settings file.
- **Cut off at the same length each time.** "Longest request, in seconds" is 15 unless changed, and can be 5 to 30.

## Nova mishears, or answers something nobody said

Switch on "Keep what's said in the logs" (see "Where to look first"). The brain's log then has a line for each request, starting "Transcription complete", with the words it heard.

- **A lone word, such as "Pause.", is missed.** The brain asks a second speech model about recordings the first heard nothing in. If the brain's log says at start "The second speech model couldn't be loaded", it is missing, and the line ends with why. Run `bash setup.sh --brain` on the brain, as root, which downloads any model that is not there, then restart Nova.
- **Words found in noise.** The obvious ones are thrown away, with a log line starting "Ignoring". If a false wake word is the cause, raise "How sure Nova must be it heard its wake word".

## Music doesn't play

Start on the settings page, under Music: with something missing, the section says what and where it goes, for example "Music needs Navidrome, which isn't set up. Add its address under Music." [Music](music.md) has the set-up.

- **"I can't reach Navidrome right now."** Check Navidrome is running and that its address under Music opens from the brain, with `curl -I` and the address.
- **"Navidrome didn't accept my password. Check it on the settings page, under Keys."** The password under Keys is not the one for the user under Music.
- **A song is skipped straight away.** The brain's log has a line starting "Couldn't play" with the reason. Usually it is a file Navidrome cannot convert: check Navidrome's transcoding settings.
- **"Music needs a Spotify sign-in, which isn't set up."**, or **"Spotify needs signing in again."** Sign in on the settings page, under Music.
- **The page says "Spotify didn't accept that sign-in - start again."** Most often the redirect address in Spotify's developer dashboard is not exactly the one under Keys, or the client secret is wrong.
- **"Spotify only lets me play music on a Premium account."** That is Spotify's rule for playing by remote control.
- **"I can't find the Voice-Assistant speaker. Is Spotify Connect running?"**, with your own speaker's name. On the Pi, raspotify is not running or not signed in ([Spotify on a satellite](music.md#spotify-on-a-satellite)), or its name is not the one in the Pi's settings (`spotify.device_name`). The brain's log has a line starting "Connect device" that lists the speakers Spotify does offer.
- **Two Pis play Spotify on one speaker.** Both took the same speaker name at set-up. Give each its own, in its `config.yaml` (`spotify.device_name`) and in raspotify.
- **"Your phone's player didn't take it."** Symfonium didn't begin the song within twelve seconds. The music stays paused where it was: "play" there goes on with it. Open Symfonium once and try again. If it keeps happening, look in Symfonium under Playlists for "From Nova". There should be one. With two, Symfonium has kept an old one which is gone from Navidrome, and plays that: you may hear a wrong song for an instant. Look in Navidrome how many songs "From Nova" has, and delete the one in Symfonium with another number. With none, Symfonium isn't signed in to the server and user Nova has, or that server is not among the first five in its "Manage media providers".
- **"I lost your phone in the middle of that. Open Nova there, and the music goes on."** The phone's connection went while the music was on its way. Open Nova on it within two minutes. After that, ask again: the music is still paused where it was.
- **"I can't see what plays on your phone yet."**, or **"I still can't see what plays on your phone."** Nova has no notification access there. The steps are in [An Android phone](install/phone.md#your-music). If you said "Not now" to Nova, see [the same page](install/phone.md#if-something-stops-you).
- **"I can't play music there until you've updated Nova on your phone."** The app on the phone is older than version 8. [Updating](install/phone.md#updating) says how to get the new one.
- **"Music on your phone only works with Navidrome."** Spotify is your music player. Nova plays it on every satellite but the phone.
- **"I couldn't tell which playlist it was, so I'll carry on with songs like it."** Nova goes by the songs you heard last, so it takes three songs of a playlist before she can tell. It is also said when Navidrome isn't told what you play: that is a setting for each server in Symfonium. A playlist Nova started herself she knows from the first song.
- **"I couldn't tell in time which playlist it was, so I'll carry on with anything from your library."** Navidrome took more than six seconds to say what is on your playlists. Ask again: she has kept what she read.
- **"Open Nova on your phone first, then ask me again."** You asked to move music with none playing, and the last you heard was on your phone, where Nova is closed. For what was paused at the Pi itself, say "play" there.
- **"The PC didn't start it, so it's back on your phone."** Feishin had the songs but didn't play them within five seconds. Press play in Feishin once and see what it says.
- **"I couldn't find anything to go on with, so it's only this song."** Navidrome gave no songs in time, or has nothing like this one and no liked songs. Ask for something else to play.
- **On a computer set to Feishin**, Nova says what is wrong in a line: "Feishin's remote control is off. Turn it on in Feishin's settings, under Window.", "Feishin isn't signed in to Navidrome.", or "Feishin turned me down. Check the remote control's user and password in Nova's .env on this computer." The last also comes when the user line is missing from that file. [Feishin on a computer](music.md#feishin-on-a-computer) has the steps.

## A song won't play in the Wrapped

The Wrapped's songs are 30-second clips that play on the phone or computer showing it, never through a satellite.

- **Silent until the first tap, or after muting.** A phone allows no sound before a tap, and the sound button's mute is kept on that device.
- **No sound button.** None of that Wrapped's top songs was found in Navidrome.
- **A sound button, and no card has a sound.** Navidrome is not set up or cannot be reached from the brain: see "Music doesn't play".
- **One card is silent and the others play.** The song is no longer in Navidrome, or it is an MP3 whose bitrate Navidrome does not know, which Nova does not clip.

## Find music shows no songs

Find music is under Music on the settings page, and on the Music view in Home Assistant if you set that up.

- **A sentence about SoulSync** ("Downloading music needs SoulSync, which isn't set up.", "Nova can't reach SoulSync right now.", "SoulSync didn't accept Nova's key.") is the same fault as for a download: see the next section.
- **"SoulSync couldn't search."** Search again. If it keeps happening, SoulSync's own log says why.
- **"No songs found."** SoulSync found nothing, or only clean versions, which are never listed. Try the title, then "by" and the artist.
- **Get says Getting for a long time, then "Couldn't get".** The wait is the one for a download by voice, "Minutes to wait for a song to download" under Music. The reason goes to your phone if a phone topic is set, and is on the row either way.

## Music doesn't download

On the brain, which asks SoulSync for every satellite. [Downloads by voice](music.md#downloads-by-voice) has the set-up.

- **"Downloading music needs SoulSync, which isn't set up."** Its address under Music or its key under Keys is missing. A key saved under Keys is used once Nova restarts.
- **"SoulSync didn't accept my key. Check it on the settings page, under Keys."** The key is wrong, deleted, or one that only reads.
- **"I can't reach SoulSync right now."** Check SoulSync is running and its address opens from the brain.
- **"SoulSync's MCP server is off, so it can't download albums. Turn it on in SoulSync's settings."** Albums need it. Songs do not.
- **"SoulSync couldn't find it."** Say the title and the artist as they are on the release. A clean version is never taken, nor a live one or a remix unless you asked for it.
- **"SoulSync says it already has every song, or is already getting them."** Look in SoulSync, and scan Navidrome's library.
- **"I couldn't download" with no reason, or only some songs of an album came.** It had not all appeared in Navidrome within the wait: 10 minutes for a song and 30 for an album, unless you changed "Minutes to wait" under Music. SoulSync may carry on, so look again later.
- **The answer came to the phone and was not said.** The satellite was not connected when the download ended.
- **Nova restarted while a download was waiting.** It forgets the wait. SoulSync carries on, so look in Navidrome, or ask again.
- **Recent problems says "Navidrome refused to scan".** Navidrome only lets an administrator ask for a scan. Nothing is lost: Navidrome finds new files by itself. Make Nova's Navidrome user an administrator if you want downloads noticed sooner.
- **Listening stats say "SoulSync's stats have changed shape, so they can't be read."** A SoulSync update changed them. Nova needs an update to read them again.

## Clean songs aren't swapped

On the brain. [Keeping clean songs out](music.md#keeping-clean-songs-out) says what the option does and its set-up steps, which the entries below point back to. The Clean songs block, under Music, lists every song with its reason. Nothing is ever deleted: a song that is not in the library is in `.nova-held` in the music folder.

Under "Couldn't swap", the song is still in the library. Under "Left out", your original and every copy the tries brought are in `.nova-held`. Press Put back beside a Left out song to have your original back, on your word that it is explicit.

| The reason beside the song | What it means |
|---|---|
| "no music folder is set", "the music folder doesn't exist", "the music folder isn't a folder" | "Music folder", under Music, is empty or is not where the brain sees Navidrome's music. Set-up steps 1 and 5. |
| "Nova can't write to the music folder" | The `nova` user cannot write there (step 3), or the folder is not at `/mnt/music` and Nova's service has not been told (step 4). |
| "the music folder doesn't allow hard links, which is how Nova moves songs" | Step 2. |
| "Operation not permitted" | The `nova` user cannot write the song's file: step 3. |
| a reason naming `.nova-held` | Something other than a plain, writable folder has that name in the music folder. Put it right by hand: Nova will not write through a link. |
| "the SoulSync admin profile isn't set up", "SoulSync isn't set up", "Navidrome isn't set up" | The profile's name under Music, its password under Keys, or an address is missing. Steps 6 and 7. |
| "SoulSync didn't accept Nova's admin profile. Check the SoulSync admin password on the settings page, under Keys." | The profile's name or password is wrong. A key saved under Keys is used once Nova restarts. |
| "SoulSync didn't let Nova's admin profile remove a song, so it needs admin rights." | The profile is not an admin in SoulSync. The same comes with SoulSync's reverse-proxy mode on and SoulSync's address given as `http://`: make it `https://`. |
| "Navidrome still lists it" | Navidrome had not dropped the song two minutes after it was set aside. Check Navidrome's scanner runs and that its library is the music folder. |
| "Navidrome couldn't be asked", "Couldn't ask Navidrome for the song's file" | See "Music doesn't play". |
| "SoulSync didn't bring another copy in time" | No explicit copy came within the wait. The check asks again after 30 days. Raise "Tries to swap a clean song", or get the song by hand in SoulSync and press Put back. |
| "SoulSync couldn't find it.", "Nova can't reach SoulSync right now.", "SoulSync didn't accept Nova's key." | As for a download, above. |
| "couldn't check the copy SoulSync brought" | The new copy could not be judged, so it is held too. The check asks again after 30 days. |
| "Nova couldn't save the swap's progress" | Nova's data folder on the brain cannot be written, or `clean_songs.json` in it cannot be read. Put its owner right and restart Nova. |
| ends "look in the holding folder (.nova-held)" | Nova stopped as a file moved. Find the song in `.nova-held` and put it back by hand. |

- **A song is on "Unsure".** Nova could not tell. Doubt counts as clean, so the next check swaps it like a clean song.
- **"Check the library" shows "Paused:".** Navidrome could not be reached. Carry on, the same button, goes on from where it stopped.
- **The nightly check did not run.** It starts at "Nightly library check at", only while "Check the library every night" is on, and only if Nova was running at that time. A night missed is not made up. The brain's log says why, in a line starting "The night's library check" or "Nova started after the night's library check was due".
- **No weekly note came.** It is sent only in a week when something went on a list, and only with "Topic for sending things to your phone" set. One due in quiet hours goes when they end.
- **The holding folder keeps growing.** Nova never deletes. Empty `.nova-held` by hand when you have no use for the copies. Navidrome ignores it.
- **A first check takes hours.** Listening to a song takes about 35 seconds on a brain with no graphics card. That is not a fault.

## The lights don't work

On the brain, which talks to Home Assistant for every satellite. [Home Assistant](home-assistant.md) has the set-up.

- **"That needs Home Assistant, which isn't set up."** Its address is missing under Everything else, or its token under Keys.
- **"I can't reach Home Assistant right now."** Check it is running and its address opens from the brain.
- **"Home Assistant didn't accept my token. Check it on the settings page, under Keys."** The token was deleted or mistyped. Make a new one for Nova's Home Assistant user.
- **"Home Assistant only lets an administrator do that. My user there needs to be one."** Rooms, batteries and the lights Claude can see need an administrator's token. Make Nova's Home Assistant user an administrator.
- **"Home Assistant didn't understand that."**, or an answer about an area it is not aware of. That is Home Assistant's own Assist. Check the light is exposed to Assist in Home Assistant's voice assistant settings, and what it and its area are called there.
- **"The lights" means the wrong room.** A satellite's lights are those of the area its Nova device is in, in Home Assistant. [Nova as devices in Home Assistant](home-assistant.md#nova-as-devices-in-home-assistant), step 6.

### A switch, media player, script or scene doesn't work

Nova says why in a sentence. With "Keep what's said in the logs" on, the brain's log also has a line for each request it did not pass on.

- **"I don't lock, unlock or open anything by voice."**, or **"I don't shut down or restart machines by voice."** That is on purpose, and no setting changes it: locks, doors, gates, windows, valves, alarm panels and machines are never worked by voice, nor is a script, scene or group that works one. A question about one is still answered.
- **"I can't work" the thing "by voice yet. It's either new to Home Assistant, or needs a unique id there."** Nova only works what Home Assistant's registry lists. Something added in the last five minutes is not read yet: wait and ask again. Something with no unique id is never in the registry: a YAML template or command line switch, or a scene with no id. Give it a `unique_id` in its YAML, or make it again in Home Assistant's own pages. An old-style `group.*` cannot take one: make it a group helper instead (under Helpers, in Home Assistant's settings). The log names it as "not in Home Assistant's registry - give it a unique id to work it by voice".
- **"I can't see what" a script "does, so I don't run it by voice."**, and the like for a scene or group. Nova could not read its contents from Home Assistant. The brain's log has a line starting "Can't see what" that says why. A new or renamed script is read within five minutes.
- **"Home Assistant didn't understand that."** for something that works in Home Assistant. Check it is exposed to Assist (scripts are not, until you expose them), and say it as it is named there. If Recent problems has a line starting "The wider rule is off", Home Assistant was not answering Nova's checks, and only light sentences go to it until it does.
- **A request that names a timer, an alarm, music, volume or a time ("in five minutes")**, or joins two things with "and", never goes to Home Assistant's Assist: Nova's own commands come first.

## Nova does not show in Home Assistant

[Nova as devices in Home Assistant](home-assistant.md#nova-as-devices-in-home-assistant) has the steps.

- **No Nova devices.** Check the Mosquitto broker app is running and the MQTT integration is added in Home Assistant, that "Home Assistant's MQTT host" under Everything else is Home Assistant's IP address and not its web address, and that Nova's MQTT user can log in. These are used once Nova restarts.
- **A satellite's entities end `_2`.** An old device for it is still in Home Assistant. Delete the old one.

## The calendar doesn't work

On the brain, which reads the calendars from Google itself. [The calendar and journeys](calendar-and-journeys.md) has the set-up.

- **"The calendar needs Google, which isn't set up."** The client ID or secret is missing under Keys, or Nova has not restarted since.
- **"The calendar needs a Google sign-in, which isn't set up."** Sign in on the settings page, under Calendars and lists.
- **"Google needs signing in again."** The sign-in was removed in your Google account, or the client was deleted or its secret remade. Sign in again under Calendars and lists; if the client changed, put its new ID and secret under Keys first and restart Nova. A client left in Testing ends the sign-in after a week.
- **"I can't reach Google's calendar right now."** The brain cannot reach Google, or Google answered with an error. Recent problems has a line starting "Couldn't read the calendar:".
- **The sign-in says Google refused it, with a code such as `redirect_uri_mismatch`.** The client in Google Cloud is not the kind the calendar guide asks for. Put it right there, then start the sign-in again.
- **"You don't have a calendar called that."**, or nothing is on when something is. Check the event shows in Google Calendar, and that its calendar is switched on under Calendars and lists. A calendar added in Google turns up within five minutes.

## Journeys go wrong

- **"Journeys need Google Maps Travel Time, which isn't set up in Home Assistant."** Add that integration: [Journeys and leaving time](calendar-and-journeys.md#journeys-and-leaving-time).
- **"I've asked Google for all the journeys I'm allowed this month."** Raise "Most journeys Nova asks Google for in a month" on the settings page, under Journeys, or wait for the month to end.
- **"I couldn't find a way to ...", or a journey to the wrong place of that name.** Say which one: "the one in York". For satellites at home, put your town in "Your town", on the settings page under Journeys, as Claude tells by it which place you mean. A place you often go to is best made a zone in Home Assistant: [Places](calendar-and-journeys.md#places).
- **"To find the closest one I need a Google Places key. It goes under Keys, in the settings."** [A Google Places key](calendar-and-journeys.md#a-google-places-key) says how to get one.
- **"That's taking too long. Try again in a moment."** The phone, Claude or Google didn't answer in 20 seconds between them. If it goes on, look at Recent problems on the settings page, under Status.
- **"I don't know a place called ... Where to?"** Neither Claude nor Google knew the words as a place anywhere near. Say it again, or with its town.
- **"I couldn't look for the closest one right now."** Google didn't answer, or didn't take the key. If it goes on, check that the Places API (New) is switched on in your Google Cloud project, that billing is, and that the key is allowed to use it.
- **A journey "to work" goes to the wrong place.** Add a zone called Work in Home Assistant: [Places](calendar-and-journeys.md#places).
- **"That's from where you were 40 minutes ago", at a phone.** The phone didn't say where it is, so Nova went by Home Assistant's place for you. Check that location is on for the phone, and allowed for Nova: Android's Settings, Apps, Nova, Permissions, Location, "Allow only while using the app". If you allowed it in the middle of hands-free, end that and start it again.
- **"Allow location in the Nova app and I can work it out from where you are."**, or "and I can look near you." Stop first. End hands-free, open Nova and ask for a journey: Android asks. If it doesn't, you have said no before: allow it in Android's Settings, as above. Nova says this once a day at most.
- **"Location is switched off on your phone, so I can't look near you."** Your helper wasn't told a town for what you asked of a website. Switch location on in Android's quick settings, or name the town as you ask. Nova says this once a day at most.
- **"It's in your notifications."** Android let Nova open nothing, as another app was in front or the phone was locked. Tap "Open Waze" among the notifications within ten minutes. To have it opened for you with another app in front, let Nova appear on top: Android's Settings, Apps, Special access, Appear on top.
- **"I couldn't open it on your phone."** The phone has neither Waze nor Google Maps, or Nova's notifications are off with another app in front.
- **Waze shows a list, or a place to tap, and doesn't start.** The phone found no such place as far away as the journey is, or more than one, or Nova couldn't work the journey out from where the phone is. So Waze was given the name. Say the town as well, or make it a zone in Home Assistant, which always starts by itself.
- **"Say yes and I'll open it."** In the car only "yes", or words such as "open it" and "open it in Waze", opens a map, as others there say "yeah" too.
- **"I can't open Waze on your phone, so I'm opening Maps."** Waze isn't on the phone, is switched off there, or wouldn't take the place.
- **A journey from the Mac starts from home, or from where you were.** It goes by where Home Assistant has you: see [Who "you" are](calendar-and-journeys.md#who-you-are) and "Travels with me" under Satellites.

## Nova says "I couldn't get the news just now."

Nova never gives the news from memory, so it says this when it has none to give.

- **For the headlines**, none of the feeds switched on could be read. Recent problems has a line for each one which failed, starting "News feed from". Try again in a minute.
- **For news on a topic**, no feed is read: Nova searches the sites you listed, and every one of them turned the search down, or it was turned down three times in a row. Recent problems names the sites, and Nova doesn't try those again for a day. Add others at "Sites searched for a topic's news" on the settings page, under News, or leave it blank for any site.

If Nova says "No news outlets are switched on.", switch some on there.

## Nova says "I can't get football right now."

Look at `sensor.football_teams` in Home Assistant. What each thing found there means is in [the football steps](../home-assistant/football/README.md#if-it-does-not-work). [Football](football.md) has the rest.

## A battery warning didn't come

On the brain, which watches the batteries in Home Assistant:

- **Nothing is watched without Home Assistant**, and with a token that is not an administrator's: see "The lights don't work".
- **The device isn't there.** Ask "battery levels". A device is found only if Home Assistant has a battery sensor for it that reads in percent.
- **It came to the phone and was not said, or the other way round.** A warning is said only while you are home and outside quiet hours; otherwise it goes to your phone. With no phone topic it is said, after quiet hours if it came in them.
- **The device's warnings are off.** On the settings page, under Batteries, each device has "Warn me" and "Send to my phone".
- **It warned once and not again.** Each level warns once as the battery falls, and starts again once the device has charged.
- **Nothing is said out loud.** The default satellite has to be connected.

## An alert is not read out, or nothing reaches the phone

[Notifications and approvals](notifications-and-approvals.md) has the set-up.

- **The Notifications tile under Status says "Not connected".** The server's address under Notifications is wrong, or its token under Keys.
- **The tile says "On", with "Sends to your phone; no alert topics to read out".** No topic is listed in "Topics read out as they arrive, separated by commas".
- **An alert came and was not said.** In quiet hours it is kept for "any notifications?". So is one that arrived while the default satellite was not connected.
- **Nothing arrives on the phone.** The phone's ntfy app must be subscribed to the phone topic with a user that can read it. Nova's own user only needs to write to it.

## An approval does not arrive

- **Nova says "That needs your OK, but" and what is missing.** [When there is no way to ask](notifications-and-approvals.md#when-there-is-no-way-to-ask) lists each sentence and its mend. After adding a passkey, the one still missing is usually "Topic for sending things to your phone", under Notifications.
- **The notification opens a page that does not load.** The phone is not on Tailscale or, if you approve at the password address, is somewhere your proxy does not let in.
- **The notification opens a page that says "Approvals are only at the page's Tailscale address."** "Let the password address do everything" was switched off, and your only passkey was added at that address. At the Tailscale address, under Approvals, remove that passkey and add one there.
- **The page says "Your passkey was added at another address, so it can't approve here."** The page was opened at another address than the one the passkey was added at: usually the settings page's Tailscale address, or the password address if you added one there. Open the notification again, or add a passkey at the address you use.
- **The page says "Log in first".** This phone's login at the password address has ended, as each does after 30 days. Press Log in, then open the notification again.
- **A computer is never asked.** Its "Can approve" is off on the settings page, under Approvals, or it is not connected.

## A timer or alarm didn't go off

- The brain keeps them and rings each on the satellite it was set from. One that came due while the brain was off is said late, starting "While I was off:", once its satellite is back. Anything more than an hour old when the brain starts is dropped.
- **While the brain can't be reached**, a Pi rings them from its own copy. Its log says "Ringing" and "from the satellite's copy".
- **After a power cut.** Nothing rings on the brain until its clock has been set from the internet. Its log says "System clock not set yet, holding timers".
- **Set at an Android phone.** At home it rings where you said when Nova asked, and on the phone if you didn't say. Away, or in hands-free, it rings on the phone, unless you named another satellite as you set it. After a restart it does so before you have unlocked the phone too, unless the phone's battery settings keep Nova from starting by itself. If the phone was off, or still starting, for more than ten minutes after it was due, it doesn't ring and nothing says so. If it was due more than seven days after Nova was last open on the phone, the phone has no copy of it. During a phone call it is silent, with a notification, until the call ends.
- **Set at a Mac.** Where you named, if you did as you set it. Else at home it rings on the satellite in the Mac's room or the default one; away, on the Mac. See "The PC app or the Mac app" if the Mac has that wrong.

## Claude's replies fail

Nova says why: the reply took too long, "Sorry, I can't reach the internet right now. Timers and the time still work, and alarms already set still ring.", "Sorry, Claude is asking me to slow down. Try again in a minute.", or "Claude didn't accept my key. Check it on the settings page, under Keys." If it says Claude wouldn't take the request, Recent problems says why.

"The spending limit on my Claude account is used up." means the limit you set for the month at [console.anthropic.com](https://console.anthropic.com/), under Limits. Nova says which day Claude is back. Raise the limit there to go on sooner; nothing has to be restarted. Until then Nova's own commands work, such as the lights, timers and the time.

With the internet down, timers and alarms that are already set still ring, and Nova still tells the time. An alarm or a reminder cannot be set, listed or cancelled by voice until it is back; on the settings page, under Timers and alarms, they can still be removed.

## The weather doesn't work

The weather is Home Assistant's own forecast for its home location.

- **"The weather needs Home Assistant, which isn't set up."** See "The lights don't work".
- **"Home Assistant doesn't have a weather forecast."** It has no weather entity. Add a weather integration in Home Assistant, such as Met.no.
- **"Home Assistant's forecast isn't available right now."**, or a reply that ends "That's Home Assistant's forecast from" some hours ago. Home Assistant cannot reach its forecast. Its own log says why.
- **The forecast is for somewhere else.** With more than one weather entity, choose one at "Weather from" on the settings page, under Calendars and lists.

## Plans don't reach the vault

The Plans row on the settings page says how many are waiting and why, for example "1 waiting to reach the vault: key refused".

- **"key refused".** The key file under Plans is not the vault repository's deploy key, has no write access, or has a passphrase.
- **"the vault's address isn't GitHub's".** Plans go only to a repository on GitHub. Correct the address under Plans.
- **"couldn't reach GitHub".** The brain has no internet, or no ssh client: `apt install openssh-client` on the brain, as root.
- **The plans page says "Nova couldn't fetch your notes vault, so this list may be old."** The same two causes.

A plan that is waiting is not lost: Nova tries again.

## The clock display

[The clock display](clock-display.md) says what each message and mark on the clock means, and what to do after an update.

## The settings page at its public address doesn't open

This is the page reached through a reverse proxy, not at its Tailscale address. [The settings page](settings-page.md) has the set-up. The brain's log says why a request was turned away, in lines starting "Settings page:".

- **"Set a page password at the page's Tailscale address first."** Open the page at its Tailscale address and set one under Keys, at "Page password (for the public address)".
- **"Too many wrong passwords - try again in a minute."** That device got it wrong five times in a row. If every device is told this at once, the proxy is not passing each visitor's address on in `X-Real-IP`, so they share one count.
- **A bare 403**, and the log says "turned away" and an address "which isn't NPM's". The request did not come from an address in `settings_page.proxy_from`. Put the proxy's address there, as the brain sees it, and restart Nova. Keep that list to the proxy alone.
- **The proxy says 502 Bad Gateway.** The brain is not listening for it: `settings_page.proxy_port` is not set, `proxy_from` is empty, or Nova has not restarted since. The proxy forwards to the brain's address and that port, as `http`.
- **The login form keeps coming back.** A login lasts 30 days, and ends at Log out everywhere or a new page password. A browser that blocks cookies cannot stay logged in, and the page must be opened over `https://`.

## Nova restarted by itself

The brain and a Pi each have a watchdog: one that stops making progress for about two and a half minutes is restarted by systemd, rather than left deaf. The log says "The main loop hasn't moved for" just before. Whatever it was doing then is the thing to look at, and worth a bug report. While the brain restarts, which takes about 20 seconds, its satellites say they can't reach it and ring timers from their own copies.

## It's slow

On the brain, in Nova's folder:

```bash
runuser -u nova -- venv/bin/python scripts/latency_report.py
```

That shows how long each stage of a reply takes, typically and on a bad day, so you can see which one is to blame. The Typical reply tile under Status is the middle of the same numbers.
