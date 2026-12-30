# Changelog

What changed in each release of Nova, newest first.

## 1.0.0

The first release. Nova is a voice assistant you run yourself: a brain on a home server, and a Raspberry Pi, a Windows PC, a Mac or an Android phone wherever you want to talk to it.

- **Each machine has an installer and a page of its own.** The installer checks the machine first and says in a sentence what is missing. The settings page has a Set-up section with the lines to run for each kind of satellite.
- **Update Nova goes from release to release** on a new install, so work in progress never reaches it. If the new code does not start, the machine goes back to the code it had.
- **Nova can be removed** from every kind of machine by a script which asks before it deletes anything of yours.
- **Nova looks things up when it needs to, and tells the news.** Claude decides when an answer needs the web, and Nova says "Let me check." first. "What's in the news?" reads the BBC's, Sky News's and the Guardian's feeds, and the news on a topic is searched on the sites you list. The feeds, how many stories and the sites are set on the settings page under News, and the search's own switch is under Claude.
- **Nova can hand a job to a helper**, if you run one. Ask for something none of its tools does and it says "I'll look into it.", then tells you what was found a few minutes later. It keeps to spending limits you set, and the Jobs page shows every step and what it cost. A helper which can make changes may be given those too, a bug in Nova herself or something new she should be able to do: the Jobs page shows its questions and what it made, and nothing goes live until you say yes there. A helper which only looks changes nothing. Nova ships its own side of this and not the helper: [The helper](https://github.com/NAmondsenn/nova/blob/main/docs/helper.md) says how to write one.
- **A daily article, when you switch it on.** The first time you talk to Nova each day, from 8:00 on weekdays and 10:00 at weekends (both can be changed), she writes a short article about your day: the alerts that came in since the last one, looked into by your helper if you run one, anything Nova herself needs to tell you, what's coming up, when to leave, the weather, football and the news. She asks "Do you want to hear your daily article?" at that first chat, and reads a short version on a yes, with your teams' football when they play; a notification on your phone opens the article. She looks at the lab a little before that time, so the article doesn't wait on it. "Read me my article" says it whenever you like, brought up to date first when it was written over half an hour before, and "send my article to my phone" sends it. The times and each part are on the settings page, under Daily article.
- **Nova doesn't answer talk that isn't meant for it.** After a question, the news or the daily article, and in a conversation, Nova listens on without the wake word; people talking to each other, someone on the phone or a video in the background gets no answer, whether or not anything is playing.
- **"Lights on" heard as "light song" still switches the lights on**, in the room you're in, without a question. "Play light songs" is still music.
- **Snooze.** "Snooze" stops an alarm, a timer or a reminder and rings it again ten minutes later, or "snooze for five". The ten minutes is a setting, under Timers and alarms.
- **Settings can be changed by voice.** "Change the snooze to 5 minutes", "turn off your chime" and the same for any switch, number, choice, time or day on the settings page. What loosens an approval or a spending limit still waits for your yes.
- **Journeys start from anywhere you name.** "How long's the drive from my gran's to work?" is worked out from there, and Nova says the start back. With no start named it is from home, as before.
- **Journeys from your phone start from where you are.** "How long will it take me to get to the station?" asks the phone where it is, for that one answer, and Nova offers to open the way in Waze, or in Google Maps for a walk, a cycle or public transport. "Take me to work" opens it without asking, and "where am I?" says the street and town. Journeys asked for at a phone or a Mac now start from where you are by themselves: "Travels with me", on the settings page under Satellites, switches that off.
- **An Android phone can be a satellite.** Nova's app is on the settings page, under Set-up. Tap the orb and talk, at home or away, and a conversation goes on with the phone locked. A timer set at the phone away from home rings on it, with the app closed and with no signal too. The app has the settings page in it, and says when there is a new version to install. It listens for a wake word only in the car. It needs Android 15 or later, and [its page](https://github.com/NAmondsenn/nova/blob/main/docs/install/phone.md) has the steps.
- **Music moves to your phone and from it.** "Move this to my PC" at the phone carries on there with the same song at the same second, and then the rest of the playlist you were playing; "bring it to my phone" does it the other way. "Play my Gym playlist", "skip" and "what's this?" at the phone are about the phone's music. It plays in Symfonium, from your own Navidrome server.
- **Nova can call a number for you, from your phone.** Ask for a place's number, or say "call the dentist on the high street", and she says the number and asks "Shall I call them?". Only a clear yes calls it, by your phone's own phone app. She never dials 999, premium numbers or numbers abroad, and says so.
- **Hands-free in the phone's app.** Press "Hands-free mode", give your fingerprint once, and say "Hey Nova" for the rest of the drive, with the map in front or the screen off. The phone listens for that itself, and no sound leaves it before. Something big is read back to you and waits for a plain yes, or asks on the phone as ever if you turn "Full access" off. When you leave the car it stops listening, and it carries on if you are back within 15 minutes. On a walk you press your headphones instead, with the phone locked in your pocket, and Nova hears you by their microphone. Hands-free needs a car paired over Bluetooth and a "Hey Nova" model, which Nova doesn't come with: [Hands-free](https://github.com/NAmondsenn/nova/blob/main/docs/install/phone.md#hands-free) has the steps.
- **A glow round the phone's screen shows when Nova hears you.** With a map or any other app in front, the whole edge of the screen glows while she listens, thinks or speaks, with her orb at the bottom, and everything under it still takes your touch. Tap the orb to stop her. Android asks you to let Nova appear on top for it.
- **The settings page's password address can do everything**, if you switch that on: approvals, passkeys and adding satellites included. It is for an address only your home network and tailnet can reach, and is off to begin with. [The settings page](https://github.com/NAmondsenn/nova/blob/main/docs/settings-page.md#letting-the-password-address-do-everything) has the steps.
- **A new install starts quiet.** No music player is chosen, what you say is kept out of the logs, no artists are followed, and no downloaded song is checked with Deezer or LRCLIB until you switch that on.
- **When something fails, Nova says what and where to put it right**, aloud and on the settings page.
- **The guides are in [docs](https://github.com/NAmondsenn/nova/tree/main/docs)**, one page for each part of Nova, with [a list of everything that leaves your network](https://github.com/NAmondsenn/nova/blob/main/docs/privacy.md). The pieces football needs in Home Assistant are in the repository too.

### If you are updating from 0.9

Press Update Nova as usual. Then do whichever of these are yours, once each:

- **On the brain.** Its row under Updates says "Needs you" and shows one line to run there as root, because this release changes the system's own service files. If you are root already, leave out the `sudo` at its start.
- **To follow releases.** An install from before goes on following every change to Nova's code. To get releases only, set "Updates follow" to Releases on the settings page, under Updates.
- **On each clock display.** Reload its page by hand in the kiosk app. After that it reloads itself after an update.
- **On a PC.** Run Nova's installer, from [step 4 of the PC's page](https://github.com/NAmondsenn/nova/blob/main/docs/install/pc.md#steps). An install from before has an update task with administrator's rights, which Nova no longer needs. If Windows will not let the installer replace the old tasks, it gives you one line for an administrator's PowerShell: run that, then the installer again.
- **On a Mac.** Nova goes on working and updating as it is. To move it to the id every install now has, run its installer, from [step 5 of the Mac's page](https://github.com/NAmondsenn/nova/blob/main/docs/install/mac.md#steps), and answer `y` to "Move it now?". macOS then asks for Nova's three permissions once more.
- **Settings nothing reads any more.** The log names any you still have, and they can be deleted from `~/.config/nova/config.yaml`: the `speech_to_text`, `moonshine` and `whisper` sections, `weather.location`, `home_assistant.calendars` and `home_assistant.activities`.

Nothing to do for these, but good to know:

- Where a default has changed, your install keeps what it had: Spotify as the player, 25 artists followed, clean songs kept out if they were, and what you say kept in the logs. To stop that last one, turn off "Keep what's said in the logs", under Everything else.
- A Pi's service is now called `nova-satellite`, and its log `satellite.log`. The update moves both, and `voice-assistant` still works as a name for the service.
- The brain no longer needs to be told a satellite's wake word: each satellite tells it.
- The repository is now called `nova`. A clone made under its old name keeps its folder, `Home-Assistant`, and updates as before.
- Satellites already in Home Assistant keep their entities and the names of their controls. A new one's have clearer names, such as "Restart this satellite".
- Set-up on a brain now needs Python 3.13, which Debian 13 has.

## Before 1.0.0

The versions numbered 0.9 were the author's own and were never released, so there is no list of them here. The reasons behind what was built in them are in [the decision records](https://github.com/NAmondsenn/nova/blob/main/docs/decisions/README.md).
