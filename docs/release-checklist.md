# Release checklist

How a release of Nova is made, and the checks by hand that go with it: what no test can show, because it needs a microphone, a speaker, a phone, a real Windows or Mac session, or someone listening.

**Before you start.** You need a brain with at least one satellite set up from the [install pages](install/brain.md), and for the checks marked "if set up", that part of Nova set up as its guide says. A full run of the standing set takes about an hour, without the phone's two sections. Checks marked **Sound** talk, ring or play in the room: tell anyone in it first. Checks marked **Restarts** restart Nova on the machine they name. No check here asks you to say "restart", "shut down", "sleep" or "log out" to a computer: one misheard takes the machine down with whatever is open, so those paths are proved by tests instead. Jot down roughly when anything odd happens, so it can be found in the log.

Each check has a letter for its section and a number, so a new one goes on the end and nothing is renumbered. The checks each feature was first built against are kept, with whether and when they passed, under "Hand checks" at the foot of its [decision record](decisions/).

## Releasing

A release is a tag on main, and Update Nova on an install that follows releases moves to it. The tag has to be one Update Nova would move a brain to: `v` and three plain numbers, 1.0.0 or later, on a commit of main whose `VERSION` file says the same number, and higher than every release before it. GitHub's Release workflow checks exactly that before it makes anything.

- **R1.** Set `VERSION` on main to the new number. Up to 1.0.0 every change took the last number (0.9.1, 0.9.2 and on), features too. From 1.0.0 a release only has to be higher than the one before it.
- **R2.** Add the version's section at the top of `CHANGELOG.md`, headed `## 1.0.0` (a date may follow, as in `## 1.0.0 - 2027-01-04`). Its lines, up to the next `## `, are the release's notes word for word.
- **R3.** Push main, and wait for every workflow on that commit to go green under Actions: Checks always, Installers always, and Bare brain and Phone app when the commit changes what they test. If the phone's app has a new number, release it now, before the tag: see "The phone's app" below.
- **R4.** Tag that commit and push the tag: `git tag v1.0.0 <commit> && git push origin v1.0.0`.
- **R5.** Under Actions, Release runs three jobs: `checks`, `verify` and `publish`. In about ten minutes the release is under Releases, titled "Nova 1.0.0", its notes the changelog's section with one line under it: "Nova is installed only from this repository's own address on GitHub, by the steps in its README." Nothing is attached but GitHub's own source files. A red `verify` says why in a line starting "No release was made:". Mend it in a new commit and tag that with a new number: never move, delete or push again a tag that has been published.
- **R6.** On an install that follows releases (the settings page, under Updates, "Updates follow" reads Releases), press Update Nova. The brain updates first, then each satellite as it is brought to the brain's code.
- **R7.** Under Updates, every machine's row reads "Nova 1.0.0" with its commit and date, and "Up to date"; under the button, "Last updated today at" and the time. A machine that was away updates itself when it is next connected.

**The phone's app** has releases of its own, tagged `phone-` and its number, and each is made before Update Nova is pressed. The first is 1, and the number in `android/app.properties` goes up by one in each commit which is to be released after it. A brain which runs that commit tells every phone with an older app that there is a new version, with a link to that release, so until the release is there the link leads nowhere. With that commit on main and its workflows green, open Actions, Phone app, Run workflow, and run it on `main`. Once its tests have passed, the run waits for the reviewer of the environment `phone-app`: look at what is about to be signed, then press Review deployments, tick `phone-app`, and press Approve and deploy. If `main` has changed while the run waited, start a new one instead: a run signs what `main` was as it was started. When `phone-` and the number is under Releases, marked Pre-release, with the file `nova-phone.apk`, go on to Update Nova.

**Going back.** A machine whose new code doesn't start or reconnect takes itself back by itself, and its row says "Failed" with the reason. A release found to be wrong is put right by the next release, with a higher number. To take one brain back by hand in the meantime, on the brain, as root (or with `sudo` in front): `runuser -u nova -- git -C /home/nova/nova checkout <tag>`, with the tag of the release before, then `bash /home/nova/nova/update.sh --no-pull`. Each satellite is brought back to the brain's code as it reconnects. Don't press Update Nova until a release with the fix is out: a press takes the brain forward to the newest release again.

**Trying a branch.** Work that isn't on main is put on the brain by hand, and the satellites follow it: on the brain, as root, `runuser -u nova -- git -C /home/nova/nova fetch`, then `runuser -u nova -- git -C /home/nova/nova switch <branch>`, then `bash /home/nova/nova/update.sh --no-pull`. The brain restarts on the branch, and the Pi, the PC and the Mac are each offered the brain's code as they reconnect and update themselves, with nothing run on them. While the brain is on a branch, Update Nova says "The brain's code is on" the branch's name, "not main.", and gives the command back. To go back, `runuser -u nova -- git -C /home/nova/nova checkout -`, then `bash /home/nova/nova/update.sh --no-pull` again.

## A clean install

None of this section has been run yet. Each check is one machine set up from its page alone, by someone with nothing but the page, on a machine or account Nova has never been on. Beside each is what can prove it, and what is left to hands.

- **I1. The brain**, from [the brain's page](install/brain.md), on a new Debian 13 machine. You can open the settings page at the address set-up gave, and log in. *What proves it:* GitHub's Bare brain workflow, job `debian-13-brain`, sets a brain up in a new Debian 13 container (with no service, as a container has no systemd). The service, Tailscale and the settings page are by hand only. Not yet run.
- **I2. A Pi**, from [the Pi's page](install/pi.md). The settings page lists it as connected, and **Sound** "Hey Nova, what time is it?" is answered. *What proves it:* by hand only. Not yet run.
- **I3. A Windows PC**, from [the PC's page](install/pc.md), on a Windows account Nova has never been on. The installer ends "Nova is installed and running.", the icon is in the tray, and **Sound** a press of Ctrl+Alt+N with "what time is it" is answered. *What proves it:* GitHub's Installers workflow, jobs `windows-scripts` and `windows-install`, which install and remove Nova on a Windows machine nobody set up for it, as an administrator. An ordinary account's logon task, Windows' own questions and sound are by hand only. Not yet run.
- **I4. A Mac**, from [the Mac's page](install/mac.md), as a Mac user Nova has never been on. The installer ends "Nova is installed and running: its icon is in the menu bar. Press Control+Option+N and speak.", macOS asks for the microphone for Nova, and **Sound** a press with "what time is it" is answered. *What proves it:* GitHub's Installers workflow, jobs `mac-scripts` and `mac-install`, on an Apple silicon Mac with nobody at it. macOS's questions and sound are by hand only. Not yet run.
- **I5. A bare brain.** A brain with only its Claude key and Tailscale set up, and one satellite. **Sound** Ask once for each part that isn't set up: the weather, a light, the calendar, music, a download, a list, football, a journey, your notifications, a plan. Each answer says what it needs and where on the settings page to set it up, as "The weather needs Home Assistant, which isn't set up. Add its address on the settings page, under Everything else, and its token under Keys." does, and nothing hangs or goes quiet. *What proves it:* by hand only. Not yet run.
- **I6. An update by release.** The first real release tag, made as "Releasing" says, and then Update Nova pressed on a clean install that follows releases: the brain and its satellite move to the release, and a second press says "Already up to date.". *What proves it:* GitHub's Release workflow on a real tag, then the press by hand. Not yet run.
- **I7. Removing the brain**: `bash uninstall.sh` as root, as [updating and removing](updating-and-removing.md) says. It asks before anything that can't be got back, and ends by naming the folder and the user it left for you to remove. *What proves it:* by hand only, on a machine with systemd. Not yet run.
- **I8. Removing a Pi**: `bash uninstall.sh` on the Pi. Answer `y` when it asks to put the shared sound settings back: `/etc/asound.conf` is as it was before Nova, or gone if there was none. The settings page still lists the satellite until you press Remove beside it. *What proves it:* by hand only. Not yet run.
- **I9. Removing a PC**: Windows' Installed apps, Nova, Uninstall. It ends "Nova is removed from this PC." and tells you to press Remove beside it on the settings page. *What proves it:* GitHub's Installers workflow, job `windows-install`, runs the uninstaller; the Installed apps route is by hand only. Not yet run.
- **I10. Removing a Mac**: `bash scripts/mac/uninstall.sh`. It ends "Nova is removed from this Mac." and tells you to press Remove beside it on the settings page; Login Items and Privacy and Security hold no Nova. *What proves it:* GitHub's Installers workflow, job `mac-install`, runs the uninstaller; macOS's own lists are by hand only. Not yet run.
- **I11. An install from 0.9**: press Update Nova, then go through "If you are updating from 0.9" in the [changelog](../CHANGELOG.md), line by line, on each kind of machine you have. *What proves it:* by hand only. Not yet run.
- **I12. Home Assistant, music and plans, each from its page alone**: [Home Assistant](home-assistant.md) with "Nova as devices", [Navidrome](music.md), [football](football.md) and [plans](what-it-can-do.md#plans). Each page's "How to tell it worked" is what you see. *What proves it:* by hand only. Not yet run.
- **I13. Moving the brain** to another machine, as [updating and removing](updating-and-removing.md#moving-the-brain-to-another-machine) says, with a satellite and a passkey: both work afterwards with nothing changed on them. *What proves it:* by hand only. Not yet run.
- **I14. What leaves the network**: record which outside hosts a brain talks to through set-up, one everyday command, one request to Claude and one press of Update Nova: [the privacy page](privacy.md#what-leaves-your-network) names every one. *What proves it:* by hand only. Not yet run.
- **I15. An Android phone**, from [the phone's page](install/phone.md), on a phone Nova has never been on. It ends at "Tap to talk", and **Sound** a tap with "what time is it?" is answered. *What proves it:* GitHub's Phone app workflow, job `build`, runs the app's tests and builds it. Installing it, Android's questions and sound are by hand only. Not yet run.

## At a satellite with a wake word

At a Pi, or any satellite that listens for its wake word. The examples say "Hey Nova": say yours.

- **S1.** **Sound** In one breath: "Hey Nova what time is it". The whole question is answered. Then "Hey Nova", wait for the listening sound, and "what's the date?"
- **S2.** **Sound** Straight after the listening sound, quickly: "set a timer for two minutes". Then, with a pause in the middle: "Hey Nova, remind me in ten minutes... to check the oven". Neither is cut off.
- **S3.** **Sound** Quietly, from across the room; then with a fan or music without singing on. It stops listening about a second after you finish.
- **S4.** **Sound** "Hey Nova", then say nothing: after a few seconds the falling sound plays, and it's done. The moment a reply finishes, "Hey Nova" again: it's heard first time.
- **S5.** Talk normally nearby for a few minutes without saying the wake word. Note any time it wakes.
- **S6.** **Sound** A one-minute timer; when it rings, "Hey Nova, stop": it stops at once, not at the end of its sound, and the brain's log says "Dismissed by voice without asking the model". An alarm a couple of minutes ahead rings in bursts, getting louder, and "Hey Nova, stop" in a gap stops it. Another alarm, and "Hey Nova, snooze for one minute": "Snoozed for 1 minute.", and it rings again a minute later.
- **S7.** **Sound** "Hey Nova, remind me in two minutes to drink water": later, "This is a reminder: drink water". Ask something between its rounds: the answer ends "Want me to turn it off?", and "yes" turns it off. "Remind me at" a time a few minutes ahead goes off at that minute. "Hey Nova, set a reminder", then answer its question without the wake word.
- **S8.** **Sound** If Home Assistant sees a media player in the satellite's room: with a video playing on it, the brain's log says the satellite's wake word "needs 0.75", and once it stops, "0.5" (the defaults). While it plays, "Hey Nova, what time is it?" is still answered.
- **S9.** "Hey Nova" is heard over music Nova plays (M2). Over Nova's own voice it is heard only with a microphone whose clock keeps time with the speaker's: one device that is both, or a microphone with its own echo cancelling. `scripts/manual/measure_cut_in.py` tells you which you have (see "The manual scripts"). With a separate USB microphone and speaker it may not be heard over a reply: that is known, not a fault of the release.
- **S10.** **Sound** **Restarts** the Pi's satellite. Give a Pi a wake word it has no model for, as [the wake word](wake-word.md#changing-the-wake-word-later) says: its row under Satellites says "Hey Jarvis" is standing in, and "Hey Jarvis" wakes it. Put your own back afterwards.
- **S11.** **Sound** "Hey Nova, what's in the news?": the biggest stories, a line each. Straight after, with no wake word, "tell me more about the first one": "Let me check.", then more of it. Then "Hey Nova, set a timer for two minutes and tell me the news about" anything in them: "Let me check.", the timer is set, and the news about it is told.
- **S12.** "Hey Nova, change the snooze to 5 minutes": "Snooze time has been updated to 5 minutes. It was previously 10.", and the settings page shows 5 under Timers and alarms. "Undo that" puts it back to 10.

## Music

With Navidrome as the player. The download checks need SoulSync, and the playlist checks playlists of your own (here "Gym" stands for one).

- **M1.** **Sound** "Hey Nova, play" an artist: "Playing" and the artist are said first, then the music starts. Then an album, your liked songs and a genre. "Pause the music" pauses it; "skip this song" skips.
- **M2.** **Sound** While it plays, "Hey Nova, what time is it?" at your normal volume: the wake word is heard, the music pauses for the answer and comes back. "Turn it down" turns the music down, not Nova. A reminder going off pauses it too.
- **M3.** **Sound** If SoulSync is set up: "Hey Nova, play" a song Navidrome doesn't have: "I don't have" it, "Want me to download it?". Say "yes": later "requested.", and later still "has been downloaded.", each after the song's name. It isn't played.
- **M4.** **Sound** While a song plays: "add this to Gym": "Added" the song "to Gym.", and it's at the end of Gym in Navidrome. "Like this": "Liked" the song. "Undo that" after each takes it back, and a second "undo that" says "There's nothing to undo."
- **M5.** **Sound** With two satellites: "move this to" the other one by its name. "Moved to" it is said, and the song carries on there from about where it was, at that satellite's own music volume. The first one goes quiet.
- **M6.** On the settings page, under Music, in Find music: search for a song you don't have. Rows show with covers and a Get on each. Press Get: the row says Getting, then In library once it lands, and a note comes to your phone if notifications are set up. Nothing is said aloud anywhere.
- **M7.** If clean songs are kept out: on the settings page, under Music, press Check the library. The block counts up from "Checking 1 of" the songs to check, nothing is said aloud, and Stop ends it after the song it's on. Run it again: only new or changed songs are checked.
- **M8.** **Sound** If Feishin is set up on a computer: set its "Play music in" to Feishin under Satellites, and ask for music at it. The music plays in Feishin, Nova's own player stays silent, and the pause key pauses Feishin. Set it back to Nova afterwards.
- **M9.** **Sound** If listening stats are set up and a Wrapped has been made: on a phone, under Music, Open your Wrapped. It opens on its first card and waits; a tap starts the story, and each card's song plays.

## Home and day

- **H1.** **Sound** If Home Assistant is set up: "Hey Nova, what's the weather?". "Turn off" a room's lights, by their name in Home Assistant: the chime, and they go off. "Set" them "to 30 percent". "Unlock the front door" (or any lock): it refuses.
- **H2.** **Sound** If the calendar is set up: "What have I got on Thursday?" is read with the times; "what have I got on this week?" is an overview. Anything at midnight is said as "midnight".
- **H3.** **Sound** "Put the dentist on Thursday at 3" (a throwaway event, on a day ahead): it's added, and Google Calendar on your phone shows it. "Move the dentist to Friday at 4": moved, the same length as before. "Undo that": it's back on Thursday at 3. Removing it is checked under Approvals.
- **H4.** **Sound** "Add milk to my shopping list": it's on the list in Home Assistant. "Hey Nova, remember that my favourite colour is green": "I'll remember that." "What do you know about me?" includes it; "forget my favourite colour", and it's gone.
- **H5.** **Sound** On the settings page, under Routines, make a routine with a phrase of its own and two steps ("what's the weather", "set a timer for one minute"). Say the phrase: both are done, in order.
- **H6.** **Sound** "What's my phone's battery?" is answered from Home Assistant. If notifications are set up: "any notifications?" reads what came in.
- **H7.** **Sound** If football or journeys are set up: "Hey Nova, when do" a team you follow "play next?" gives the day and time. "What time do I leave for work?" gives a time to leave by and ends "Want a reminder?"; "yes" sets it.

## At a computer

At the PC and at the Mac, each in turn. The shortcut is Ctrl+Alt+N on a PC and Control+Option+N on a Mac, unless changed on the settings page.

- **C1.** Resting the pointer on Nova's icon (in the tray, or the menu bar) says "Nova". A click opens the menu: Listen with the shortcut beside it, Play or pause, Next song, Mute the microphone, a line, Open the settings page, Start with Windows (Start at login on a Mac), Restart Nova on this computer, and Quit.
- **C2.** **Sound** With a text editor in front, press the shortcut and say "what time is it": Nova answers, and nothing is typed in the editor. Nova's orb shows while it listens and speaks, takes no keys, and clicks go through it.
- **C3.** **Sound** "Open Calculator": "Opening Calculator." and it comes to the front. "Hide this": "Hiding Calculator." and it goes out of sight, still running. "Close Calculator": "Closing Calculator." and it closes.
- **C4.** **Sound** "Volume up" changes the computer's own volume, and music playing at a Pi in the same room is left alone.
- **C5.** **Sound** A plain "mute" asks "The microphone or the sound?". "The sound" mutes the computer. "Mute the mic": the microphone-off sound, and the icon's hover says "Nova: microphone muted"; "unmute the mic" turns it back on with the microphone-on sound.
- **C6.** **Sound** "Make a note called Bins: the bins go out on Tuesday": "Saved to your Downloads as Bins.", and `Bins.txt` in the computer's Downloads folder holds what you said.
- **C7.** Quit from the menu: the icon goes, and neither Task Manager nor Activity Monitor shows Nova; nothing starts it again, even after a minute. Open Nova from the Start menu or Spotlight: the icon is back within a few seconds, and a press works.
- **C8.** Untick Start with Windows (Start at login on a Mac), then sign out and back in (log out, on a Mac): Nova isn't running. Tick it, and sign out and in again: Nova starts by itself within a minute.

"Lock the PC" and "turn off the screen" may be said, and chime before they act. Shutting down and restarting a computer are never said as a check: tests stand in for them, in `tests/test_intents.py`, `tests/test_pc.py`, `tests/test_computers.py`, `tests/test_conversation.py` and `tests/test_mac_power.py`.

## At an Android phone

With Nova's app on the phone, music on it, and Bluetooth headphones. "Away" means with the phone's Wi-Fi off and Tailscale on. None of these has been run yet.

- **F1.** Clear the app's data (Android's Settings, Apps, Nova, Storage), switch Tailscale off and open Nova: "Hello. Where's Nova?" with no flash of white, and the keyboard never covers the box. Connect: "Is Tailscale on?" and a second box. Tailscale on, Connect: the settings page opens inside the app. Press the button it offers, and say yes if it asks first: "This phone is added. Go back and tap the orb to talk." Back: "Tap to talk".
- **F2.** With Nova off under "full screen" in Android's Settings, the first tap: Android asks three questions. Refuse the microphone: "Nova isn't allowed to use the microphone.", and a tap opens Android's page for the app. Allow it there, and go back: Android's page for full screen notifications opens by itself, with a line which says why. Switch Nova on there, and go back: a tap listens, and that page doesn't come again. The same from the start, with the app's data cleared and Nova off there again, allowing all three at once: the page opens right after the third.
- **F3.** **Sound** Tap and say "what time is it?" straight away: at home and away, on the phone's speaker and with the headphones on. The first word is heard each time, and the end of the answer isn't cut off. The volume keys change Nova's voice.
- **F4.** **Sound** With music playing on the phone, in the headphones: tap and ask. The music pauses, and comes back sounding as good as before. Start a voice message or a map's directions during an answer: Nova waits, and carries on afterwards.
- **F5.** **Sound** Ask for something long, and tap over the answer: it stops, and Nova listens at once. Tap again as you finish speaking: what you said is answered.
- **F6.** **Sound** With the headphones on, "let's talk": two turns, lock the phone, two more with no touch, and talk over one reply. Then Stop on the lock screen's notification: Nova stops at once and the microphone's green mark goes. Start another, and swipe the app away in it: Nova stops listening, and the green mark goes.
- **F7.** **Sound** In a conversation, switch Wi-Fi off and carry on, then on again. It goes on, with 15 seconds of quiet at worst.
- **F8.** **Sound** Flight mode on in the middle of a sentence: "Sorry, I can't reach Nova right now.", and the orb is grey and still over "Can't reach Nova". Flight mode off: the next tap is answered.
- **F9.** **Sound** At home, with a Pi connected: set a one-minute timer at the phone. Nova asks "Should it go off on the Pi or your phone?" Say "the Pi": it rings there and not on the phone. Another, answered "my phone", and one not answered: each rings on the phone alone. "Set a timer for one minute on the Pi" asks nothing, and does the same with the phone's Wi-Fi off.
- **F10.** **Sound** Away, a two-minute timer. Swipe the app away, start music in the headphones, and lock the phone. It rings from the phone's own speaker. The dark screen lights up with "Timer" and an outlined Snooze and Stop, on a glow which moves slowly, over the lock, and a swipe back changes nothing. Stop ends the ring, the lock screen is there again, and the music comes back. Again within two minutes, with flight mode on: a few seconds late at most, and the same screen. Again, using another app as it rings: a notification with Stop and Snooze comes up over that. Again in a conversation, with the phone locked: the screen lights up, Stop ends the ring alone, and "Talking to Nova" is still there with its own Stop. Once more like that, and swipe the ring's screen up and away: Nova still listens. Again, opening Nova as it rings: "Tap to stop", and a tap stops it. Again, and swipe the app away as it rings: it rings on.
- **F11.** **Sound** Away, an alarm for the morning, with the app closed and the phone left alone overnight: it rings on time, and the screen lights up with "Alarm", Snooze and Stop. Then one with Do Not Disturb on: note what is heard.
- **F12.** **Sound** During a phone call: a tap says "You're on a call" and the call isn't touched. A timer due in it buzzes twice, waits two seconds, buzzes twice again and makes no sound, with a notification, and sounds once the call ends. The same in a call through another app, and in one answered with the phone locked: you can get back to the call from the ring's screen.
- **F13.** The gear: change a setting, and it is saved. Turn the phone with something typed: it is still there. Back goes through the page's sections, then to the orb. "Add a passkey", your Wrapped, and a sign-in to Google or Spotify open the phone's browser.
- **F14.** **Restarts** the brain. Stop the brain and press the gear: "Can't reach Nova" within ten seconds. Start it, and "Try again" opens the page.
- **F15.** On another machine, press New password beside the phone, under Satellites. The phone says "Nova doesn't know this phone. Add it again in settings." Press the gear, "Use phone again", and yes: a tap is answered.
- **F16.** Leave the app, and lock the phone on another try: half a minute later its row under Satellites says "Not connected", and stays so. Restart the phone and open Nova: "Tap to talk", with nothing to add again.
- **F17.** **Sound** If the daily article is on: at the phone, the first question after its time is answered, then the short article is said, and "tell me more" is heard with no tap.
- **F18.** With two phones: open Nova on the first, then "Add this phone" on the second. It becomes `phone-2`, and both work.
- **F19.** With a newer app released: the app shows "New version" above "Hands-free mode", upright and on its side, clear of the words, and it opens the browser. On the hands-free screen it isn't there. Installed over the old one, it opens Android's page for full screen notifications, as Android switches Nova off there with each install. Switched on and gone back, it says "Tap to talk" with nothing to add again, and the page doesn't come a second time. Installed again and opened from a ring's notification: no page, and a tap stops the ring. The page comes the next time the app is opened.
- **F20.** With Android's largest text and bold text, in a split screen, on its side, and with animations removed: no word is cut off, nor broken up at the top of the settings. TalkBack reads the orb's words and the gear. The same for a timer which rings with the phone locked: "Timer", Snooze and Stop are whole, and with animations removed the glow is still.
- **F21.** **Sound** Away, a timer for ten minutes. Restart the phone, and don't unlock it: the timer rings, Snooze on the lock screen puts it off, and Stop ends it once it rings again. Unlock the phone and open Nova: "Tap to talk", with nothing to add again, and the timer doesn't ring a second time. Once more: swipe the ring's screen up and away, pull the notifications down, and tap Nova's beside its Stop. The phone asks to be unlocked first, the timer rings on meanwhile, and Nova opens on "Tap to stop". Again with a one-minute timer, restarting the phone at once: it rings, late, before the phone is unlocked.
- **F22.** **Sound** Change the snooze to one minute. Away, let a one-minute timer ring at the phone, locked, and press Snooze: it stops, and rings again a minute later. Snooze it again with flight mode on, and turn that off again before the minute is over: it rings once more, and once only. Again while using another app, with Snooze on the notification. On its side, Snooze and Stop are beside each other. Put the snooze back.

## Hands-free

If you have a "Hey Nova" model for the phone. In a parked car which the phone is paired with, with [what hands-free needs first](install/phone.md#what-it-needs-first), Wi-Fi off and Tailscale on. Never try these while driving. None of these has been run yet.

- **D1.** **Sound** On a phone with no car picked and no fingerprint let in ("Forget its fingerprint" under Satellites): "Hands-free mode" opens the settings. Pick the car, go back, and press it again. The screen says "Say Hey Nova", and under that "Approve this phone's fingerprint in the notification". Approve it: a switch, "Full access", is there instead, and off. Tap it and let the question go: it stays off. Tap it and give your fingerprint: it is on. Tap it again: it is off at once, nothing is asked, and Nova says nothing. End hands-free and start again: one press and one fingerprint, and the switch is on. The edges of the buttons are smooth, and nothing on the screen is brighter than the orb. TalkBack reads "Full access" as a switch, on or off. *What proves it:* `DriveKeyTest`, `UnlockTest`, `LaidOutTest` and `MainActivityTest` in the app, `tests/test_driving.py` and `tests/test_brain.py`. Android's question, its keystore and Bluetooth are by hand only.
- **D2.** Set "Your car" to "Not chosen", and the phone's Bluetooth off: "Hands-free mode" says "Turn on Bluetooth", and no settings open. Switch it on, and that goes. Press again: the settings open, and back on the first screen it says "Pick your car in Settings first". Pick it again, and the line goes. Switch the car's Bluetooth off and start, and let the question for your fingerprint go: "Tap to talk", and "Your car isn't connected yet". Switch the phone's off: "Bluetooth is off". Switch both on: "Say Hey Nova", with nothing pressed. *What proves it:* `DriveTest`, `MainActivityTest` and `LaidOutTest`.
- **D3.** **Sound** On a drive, turn the phone's screen off: "Hey Nova, what time is it?" is answered through the car. The same with your music on at the volume you drive with: the music pauses, and comes back sounding as good as before. The same with the map in front, and with the app swiped away. *What proves it:* `ListeningTest` and `WakeWordTest`. A real microphone, and how well it hears you, are by hand only.
- **D4.** **Sound** Ask for something long, and say "Hey Nova, stop" over the answer, from the driver's seat: it stops. Again with "Hey Nova" and another question: that is answered. *What proves it:* `VoiceRemoverTest`. How a real car plays her is by hand only.
- **D5.** **Sound** "Hey Nova, let's talk": three turns with no "Hey Nova" and no touch, then "that's all". *What proves it:* `TalkTest`.
- **D6.** **Sound** With full access on, make a throwaway event and "cancel" it. Nova reads it back and asks "Shall I?" Say "no": "Okay, I'll leave it.", and it stays. Ask again and say nothing: it stays. Ask again and say "yes": it is removed, and no notification comes. *What proves it:* `tests/test_conversation.py` and `tests/test_session.py`.
- **D7.** **Sound** Switch the car off: within seconds the phone's green microphone mark goes, nothing is said, and the notification says "Waiting for the car". On again within 15 minutes: "Hey Nova" works, and a big action is read back, with nothing touched. Then with "Minutes a stop may last before hands-free ends" at 1, off for two minutes: "Hands-free is off" is among the notifications. Put the setting back, which asks for an approval. *What proves it:* `BluetoothTest`, `DriveTest` and `DriveServiceTest`. When Android says that a real car has gone is by hand only.
- **D8.** **Sound** Call the phone on a drive, and answer: the screen and the notification say "You're on a call", and "Hey Nova" does nothing. Hang up: it listens again. *What proves it:* `SwitchboardTest` and `TalkTest`.
- **D9.** **Sound** Start a route in a map app, and have it give a direction over an answer: Nova waits, and carries on afterwards. Have it speak just after "Hey Nova": its words aren't taken for yours. *What proves it:* `TalkTest`, with a stand-in for the map.
- **D10.** **Sound** A one-minute timer, and turn the screen off. It rings: "Hey Nova, stop" ends it, and the ring's screen closes. Again with flight mode on once it is set, and Bluetooth back on: "Hey Nova" alone stops it. *What proves it:* `SwitchboardTest`.
- **D11.** **Sound** Flight mode on, Bluetooth back on, and "Hands-free mode": no question for a fingerprint, and "Can't reach Nova" with no switch under it. "Hey Nova" gets "Sorry, I can't reach Nova right now.", and a second one nothing. Flight mode off: "Full access is off. Turn it on when you've stopped.", and "Hey Nova" is answered. Then "Hey Nova, end hands-free": "Hands-free is off.", the green mark and the notification go, and the first screen is back. The same by "End hands-free" on the lock screen. *What proves it:* `DriveTest`, `SwitchboardTest` and `tests/test_brain.py`.

- **D12.** **Sound** In the car, "Hey Nova, read me my article" and, once that is over, a one-minute timer: both come from the car's speakers and nothing from the phone's own. Turn the volume down a little, and the timer is quieter too. Turn it nearly right down, or leave a timer ringing for over half a minute: it comes from the phone's speaker as well. With music on, the music waits for the timer. End hands-free with the car still connected, and set another: that one rings from the phone's speaker as well. *What proves it:* `MouthTest`, `RoomTest`, `RingerTest`, `TalkTest` and `tests/test_session.py`. What comes out of which speaker is by hand only.
- **D13.** **Sound** "Hey Nova, let's talk", and a few seconds after each answer a question which follows on from it, and once only "Hello?": each is answered. Then play music on the phone: about three seconds later the falling sound, and the music plays on. "Hey Nova, what time is it?" over it is answered. Again with music on before "let's talk": it pauses, the conversation goes on, and the music is back after "that's all". *What proves it:* `RoomTest`, `TalkTest` and `tests/test_session.py`. What Android says of a real player is by hand only.
- **D14.** **Sound** With hands-free off and Nova in front, "How long will it take me to get to work?" The first time Android asks for location: allow it while using the app. Ask again: the time is from where you are and not from home, and "Shall I open it in Waze?" follows. "Open it": Waze is there and navigating. Then "How long's the walk to" a shop near you: "Shall I open it in Maps?", and "no" opens nothing. "Take me to" it "by bus": the time in one sentence, then Google Maps with the bus. "Where am I?" says your street and town. *What proves it:* `LocatingTest`, `NavigateTest` and `tests/test_journeys.py`. What Android, Waze and Maps do is by hand only.
- **D15.** **Sound** On a drive, parked, with location allowed before it began and Nova not allowed on top. With another map in front: "Hey Nova, how long to get to work?" is from where you are. "Yes": "It's in your notifications. Allow Nova to appear on top and I can open it for you.", and tapping "Open Waze: to Work" opens it navigating. With the screen off and locked: the same, without the second sentence. No question of Android's comes up. End hands-free and open Nova: Android's page for appearing on top opens, once. Switch it on, and with another map in front "Hey Nova, take me home" opens Waze by itself. *What proves it:* `NavigateTest` and `MainActivityTest`.
- **D16.** **Sound** Take location away from Nova in Android's settings and start hands-free: it starts and listens as ever. "Hey Nova, how long to get to work?" gives a time, and once "Allow location in the Nova app and I can work it out from where you are." Nothing comes up on the screen. The same with the phone's location switched off for everything: a time and no such sentence. *What proves it:* `DriveServiceTest` and `LocatingTest`.
- **D17.** At the Mac, away from home: "how long to get home?" is from where you are, and nothing is offered. On the settings page "Travels with me" is on for the phone and the Mac, off for the rest, and stays off on the Mac once switched off, after a restart of the brain too. Then look through the brain's log for the journeys above: no latitude or longitude is in it. *What proves it:* `tests/test_journeys.py` and `tests/test_conversation.py`.

## Conversations

- **T1.** **Sound** "Hey Nova, let's talk": "Go ahead." and the listening sound. Then three turns with no wake word and no press: a question, a follow-up with no name in it ("and Germany?"), and a command. Each is answered, and it listens again by itself.
- **T2.** **Sound** At a computer, with headphones: talk over a long reply. The reply turns down at once, stops at your first word, and what you said is answered. At a Pi, only the wake word cuts in, and S9 says when that is heard.
- **T3.** **Sound** Ask a plain question, then say "think harder": "Let me think about that." and the bigger model answers it again. "Quick answers": "Okay, quick answers."
- **T4.** **Sound** "That's all": "Okay." and the falling sound, and the wake word or a press is needed again.
- **T5.** **Sound** Start one and say nothing for five minutes: "I'll leave it there." and the falling sound.
- **T6.** **Sound** If plans are set up: "let's make a plan", talk a short plan through, then "that's all". Within a minute your notes vault has one commit, "Add plan:" and its title, touching only `plans/`.
- **T7.** **Sound** With a Pi connected, "let's talk" at a phone on the home's Wi-Fi, beside the Pi. Say "Hey Nova, what time is it?" as a turn: only the phone answers. "That's all", and "Hey Nova" at the Pi is heard again.

## Approvals

These need a passkey added under Approvals, and buzz your phone.

- **A1.** **Sound** Make a throwaway event, then "cancel" it. Nova says "That needs your OK. Check your phone." (with "or the PC" or "or the Mac" if one can approve). The phone's notification "Approve?" names the event. Approve with your fingerprint: Nova removes it. "Undo that" puts it back with no approval asked.
- **A2.** **Sound** The same at a computer that can approve, with the phone left alone: Windows Hello or Touch ID comes to the front, and your finger approves it.
- **A3.** **Sound** Once five minutes have passed since the last approval, which covers anything asked in them: ask again and refuse on the phone: "Okay, I won't." and the event stays.
- **A4.** **Sound** Ask again and answer nothing: after two minutes, "You didn't approve it, so I haven't removed" it, and the phone's page says No answer.

## Updating

- **U1.** Press Update Nova with nothing newer to update to: "Already up to date." and nothing restarts. On an install that follows releases where none has been published yet: "There's no release to update to yet."
- **U2.** **Sound** **Restarts** the brain and every satellite. With music playing on a Pi, press Update Nova when there is something newer: the brain is back within about a minute, then each satellite updates itself, every row shows the new version, and the Pi's music carries on from where it was.
- **U3.** With a computer asleep at the press, wake it: within a minute of Nova reconnecting it updates itself, and its row catches up.

## When things go wrong

- **W1.** **Sound** Unplug the Pi's microphone for five seconds and plug it back. Wait ten seconds, then "Hey Nova": it works without a restart.
- **W2.** **Sound** Set a one-minute timer, then unplug the Pi's network cable. "Hey Nova": "Sorry, I can't reach Nova right now." When the timer is due it rings from the Pi's own copy, and "Hey Nova, stop" stops it. Plug the cable back in: once it reconnects, "what time is it?" is answered.
- **W3.** **Sound** Take your router's connection to the internet out, leaving your home network up. "Set a one-minute timer" is set at once; "how far away is the moon?" gets "Sorry, I can't reach the internet right now. Timers and the time still work, and alarms already set still ring."; lights and Navidrome still work. Plug it back in.
- **W4.** **Restarts** the brain. While Nova is answering, restart the brain (on the brain, as root: `systemctl restart nova-backend`). The satellites reconnect by themselves within a few seconds, with no ready sound, and the next request is answered.
- **W5.** **Sound** **Restarts** the Pi's satellite. On the Pi, `systemctl --user restart nova-satellite`: it stops within a second or two and plays the ready sound when back (outside quiet hours). Then `kill -STOP $(systemctl --user show -p MainPID --value nova-satellite)`: within about a minute systemd restarts it, and `journalctl --user-unit nova-satellite` says its watchdog timed out.
- **W6.** **Sound** At a PC, unplug the headset so Windows has no microphone, and press the shortcut: "I'm getting no sound from the microphone. Check it's connected and switched on." Plug it back in: the next press is heard. At a Mac, turn Wi-Fi off for a moment: the icon goes grey, its hover says why, and it comes back by itself once Wi-Fi is on.
- **W7.** **Sound** Stop each service Nova uses that you have, one at a time (Home Assistant, Navidrome, SoulSync, ntfy), and ask for something that needs it. Nova says plainly that it can't reach it, as "I can't reach Home Assistant right now." does, and nothing hangs. Start each again.

## The pages

- **P1.** On a phone, open the settings page: a list in four groups. Tap a row: that section opens, and the phone's back gesture returns to the list. Change a setting in two sections: the bar says "2 changes not saved yet.", and one Save keeps both: "Saved. It's used straight away." Search for "mute": the microphone's switch is found under Satellites. Search for "zzzz": "Nothing on this page matches that."
- **P2.** If the page has a public address: open it there. It asks for the page password, refuses a wrong one, and lets you in with the right one. Approvals, satellites, the servers' addresses, the vault's address, the page's own address and "Updates follow" can't be changed there. With "Let the password address do everything" switched on at the Tailscale address, all of them can, and a passkey added there approves from the phone's notification.
- **P3.** If plans are set up: on the settings page, under Plans, Open your plans. Your plans are listed newest first, a plan opens drawn with its headings and lists, and the page's "Nova" goes back. With plans switched off, the list says "Writing up plans is switched off on the settings page, under Plans."

If you have a clock display, go through "What you should see" on [the clock display's page](clock-display.md#what-you-should-see) too.

## The log afterwards

Read only, and only counts: nothing here prints what was said.

- **L1.** On the brain, `journalctl -u nova-backend --since today | grep -c Traceback` prints 0, and so does `journalctl --user-unit nova-satellite --since today | grep -c Traceback` on a Pi. On a PC, `%LOCALAPPDATA%\nova\data\logs\satellite.log` has no traceback, and on a Mac neither has `~/Library/Application Support/Nova/data/logs/satellite.log`. Under Status, Recent problems holds nothing you didn't cause.
- **L2.** With "Keep what's said in the logs" switched off (under Everything else), ask something with a word you'd find nowhere else ("what's the capital of Peru?"). `journalctl -u nova-backend --since today | grep -ci peru` prints 0. Do the same with the last six characters of your Claude key: 0.

## Leaving it running

A soak: three days of ordinary use with a monitor on the brain and on a Pi, to show anything that grows slowly or restarts in the night. Each monitor samples its service's memory, processor, open files, restarts, errors and log size every ten minutes into `soak.csv` in its logs folder, and at the end says whether anything grew that shouldn't have. Each writes `soak.csv` afresh, so copy an older one away first if you want it.

On the Pi, from Nova's folder:

```bash
nohup venv/bin/python scripts/soak_monitor.py --hours 72 > ~/soak-pi.out 2>&1 &
```

On the brain, as root (or with `sudo` in front), as Nova's user with its own home:

```bash
runuser -u nova -- setsid -f /home/nova/nova/venv/bin/python /home/nova/nova/scripts/soak_monitor.py --hours 72 --brain < /dev/null > ~/soak-brain.out 2>&1
```

Log out and back in, and check both are still going: `pgrep -af soak_monitor` on the Pi, `pgrep -u nova -af soak_monitor` on the brain.

During the three days, play music on a satellite for about 100 minutes at a stretch. The brain's memory once grew by about 200 MB over a session like that, which is why its service sets `MALLOC_ARENA_MAX=2`: the brain's `rss_mb` column should stay about level through it.

After three days, read the end of `~/soak-pi.out` and `~/soak-brain.out`: neither should name anything that grew, and neither service should have restarted. On the Pi, `journalctl --user-unit nova-satellite --since "3 days ago" | grep -cE "ran dry|overflowed"` should print 0 or very few. On a PC or a Mac left running the same three days, `satellite.log` has no traceback, and Nova's memory in Task Manager or Activity Monitor is about what it was on the first day.

## The manual scripts

`scripts/manual/` holds seven scripts that need real hardware or accounts, so nothing runs them for you. None is needed for every release: run one when what it checks has changed. Each runs from Nova's folder with `venv/bin/python`; on the brain, as Nova's user, with `runuser -u nova -- ` in front, from `/home/nova/nova`.

On a satellite:

- `check_audio.py` lists the sound devices, records until you stop talking and plays it back, through the microphone and speaker Nova uses. **Sound.** For a new microphone or speaker.
- `check_wake_word.py` counts the wake word's detections until Ctrl+C; `--sensitivity 0.6`, say, tries another confidence for that run without changing any setting. For tuning how sure the wake word must be.
- `measure_cut_in.py --play <wav> --seconds N --out <folder>` plays a recording of Nova's voice through the satellite's speaker and records what its echo-cancelled microphone still hears, into a folder outside Nova's. **Sound**, and it records the room: score it, then delete it. For whether "Hey Nova" can be heard over a reply on this microphone (S9), and before changing what talking over a reply does.

On the brain:

- `score_cut_in.py <heard.wav> --said "<the words the reply said>"` scores a recording from `measure_cut_in.py`: how much of it the speech detector takes for speech, and whether the words it hears are Nova's own. Copy the recording to the brain, score it, and delete both copies. Given the script on standard input, it needs `--tree /home/nova/nova`.
- `measure_voice_load.py --seconds 30` makes speech with the brain's voice, alone and while speech-to-text works at the same time, and prints how fast each ran. Silent. For a new speech model or a new machine for the brain. Given the script on standard input, it needs `--tree /home/nova/nova`.
- `check_actions.py` runs sample actions without Claude, and `check_integration.py` runs sample requests through Claude, the actions and the voice, saying PASS or FAIL for each. For a change to Claude's tools or the actions. Both try music through Spotify only, so on a brain that plays from Navidrome their music lines prove nothing.
