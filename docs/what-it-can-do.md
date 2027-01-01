# What it can do

This page lists what you can ask Nova for, area by area, with what each needs and where its own page is.

The examples say "Hey Nova". Yours is the wake word you chose at set-up, and there is none at a PC, a Mac or an Android phone: you press the shortcut, or tap, and then speak. The one exception is a phone [in hands-free](#hands-free), in the car, which listens for "Hey Nova". The assistant itself is always called Nova: only the wake word is yours to choose.

An area which needs something of yours, such as Home Assistant or a Google account, says so. The rest work on a new install with nothing else set up.

## Timers, alarms and reminders

"Hey Nova, set a timer for ten minutes", "remind me at 4pm to ring the dentist", "wake me up at 7 on weekdays", "cancel my 7am alarm", "did I miss anything?"

A timer rings until you answer it, for up to ten minutes. A reminder comes back every half a minute for five minutes. An alarm rings in bursts that build from quiet. "Hey Nova, stop" stops whichever is ringing. Say where to have one go off on another satellite: "set a timer for ten minutes on the Pi".

"Hey Nova, snooze" stops it for ten minutes, and then it rings again on the same satellite. "Snooze for five" is for that once, and it still works for two minutes after a "stop". "Cancel the snooze" lets go of it. On an Android phone there is a Snooze button too, beside Stop. To change the ten minutes, say "change the snooze to 15 minutes", or use [the settings page](settings-page.md), under Timers and alarms.

All three survive a restart, and a satellite keeps a copy, so they ring even when it cannot reach the brain. Needs nothing.

## The time, the date and questions

"What time is it?", "what's the date?", and anything else you would ask an assistant. Questions are answered by Claude. Nova decides for itself when an answer needs the web, such as a price or something that happened today, and says "Let me check." first. You can also ask outright: "look up the latest on the rail strike", or "search for it". A search costs about a penny, so most questions are answered without one. It can be switched off on [the settings page](settings-page.md), under Claude. Needs nothing beyond the Claude key Nova was set up with.

When Nova asks you something, just answer: there is no need to say "Hey Nova" again.

Missed something? "Say that again", "what did you say?" or "pardon?" has the last thing Nova said at that satellite said again, word for word and from its start: an answer, a timer, a notification or anything else. Nova does that herself, without asking Claude. After about five minutes with nothing said, she says that she hasn't said anything for a while.

## Volume and muting

"Turn it up", "set the volume to 40", "turn the PC down". Nova's voice, its timers and alarms, and the music each keep a volume of their own.

"Mute" or "stop listening" turns a satellite's microphone off, and "unmute" turns it back on from another satellite or the settings page. At a PC or a Mac a plain "mute" asks "The microphone or the sound?", and the microphone muted is the computer's own, for every program: it comes back by itself after an hour.

## Music

"Play Dreams by Fleetwood Mac", "pause", "skip", "what's this song?", "move this to the PC", "bring it to my phone". Needs a Navidrome server of your own, or Spotify Premium. See [Music](music.md), which also covers downloads, playlists, your listening and the Wrapped.

## Lights and the home

"Turn off the kitchen lights", "set the living room lights to 30 percent", "make the lamp blue", "what's the weather tomorrow?" A short "lights on" means the room the satellite is in. Needs Home Assistant: see [Home Assistant](home-assistant.md), which says what Nova will and will not work there.

## Lists

"Add milk to my shopping list", "what's on my shopping list?", "tick off milk". These are Home Assistant's own to-do lists. Nova only ever ticks a thing off, and never deletes it. Needs Home Assistant.

## The calendar and journeys

"What have I got on Thursday?", "put the dentist on Thursday at 3", "move the dentist to Friday at 4", "what time do I leave for work?", "how long is the walk to the station?", "how long is the drive from my gran's to work?" At a phone, "how long will it take me to get to the station?" is worked out from where you are, "take me to work" opens Waze or Google Maps on the way there, and "where am I?" says the street and town. Removing an event waits for your yes. Needs a Google account, and for journeys Home Assistant's Google Maps travel time: see [The calendar and journeys](calendar-and-journeys.md).

## Your phone and notifications

"Where's my phone?", "ring my phone", "how's my phone's battery?", "send that to my phone", "any notifications?" Nova also reads out alerts as they arrive and warns you when a battery runs low. Needs Home Assistant's app on the phone, and an ntfy server for anything sent to it: see [Finding your phone](home-assistant.md#finding-your-phone), [Batteries](home-assistant.md#batteries) and [Notifications and approvals](notifications-and-approvals.md).

## Football

"When do Liverpool play next?", "what's the Liverpool score?", "follow Arsenal". Nova also says when a team you follow is about to play, scores and finishes. Needs Home Assistant and the football pieces from this repository: see [Football](football.md).

## The news

"What's in the news today?", "what's the news on the election?", "tell me more about the first one."

For the news in general, Nova reads the BBC's, Sky News's and the Guardian's own feeds just then, and tells you the biggest stories in a line each. A story in more than one of them counts for more. It says up to four unless you change it. If no feed answers, Nova says "I couldn't get the news just now." and does not guess from memory.

For news on a topic, Nova says "Let me check." and searches the web, but only on the sites you have listed. Those sites are a list of well-known outlets to begin with, and you can change it. The BBC, Sky News and the Guardian do not allow Anthropic's search to read them, so they are not on that list: a topic is not searched there.

After the news, Nova listens once more without the wake word, so you can ask for more about a headline, such as "tell me more about the first one". A Pi whose microphone has been muted meanwhile does not. It listens the same way after the daily article, even when it is read out a minute after you asked for it, so "tell me more" needs no wake word; after your helper's findings when they come back; and after anything Nova says by itself which ends in a question. Whenever Nova listens on like this, and in a conversation, Claude lets go of what isn't meant for Nova, with or without something playing: people talking to each other, someone on the phone or a voice from a video gets no answer, and neither does anything else said while Nova waits for the answer to its question.

If you switch the web search off, under Claude, Nova can still read the headlines, but it can no longer give the news on a topic or tell you more about a headline. Asked for either, it says that the search is off and where to switch it on.

You can switch each feed off, change how many stories, and change the sites on [the settings page](settings-page.md), under News. Needs nothing beyond the Claude key Nova was set up with.

## The daily article

"What's in my article?", "read me my article", "send my article to my phone", "update my article."

Switched on, Nova writes a short article about your day the first time you talk to her each day, from 8:00 on weekdays and 10:00 at weekends (talking to her earlier does nothing): the alerts that came in since the last one, looked into by your helper if you have one, anything Nova herself needs to tell you, what's coming up, when to leave, the weather, football and the news. A notification on your phone opens it on the article page, where the last 14 days are kept. She looks at the lab a little before that time, so the article is quick. She answers you as usual, then asks "Do you want to hear your daily article?" and, on a yes, says a short version, ending "Say tell me more for the rest." She asks once a day, after the reply when she can listen for the answer; anything but a yes leaves it until tomorrow ("read me my article" still works). Say yes before it's written and she says "It's on its way." and reads it when it's ready. Asked before it's written, Nova says "I'll put it together, give me a minute." and says it when it's ready.

It is off on a new install. Switch it on, and change the times, the parts and the spoken version, on [the settings page](settings-page.md), under Daily article. Decision [0053](decisions/0053-the-daily-article.md) has the details. Claude writes it with the key Nova was set up with, and without one the article is the facts as they are. The notification needs ntfy's phone topic, under Notifications.

## Jobs Nova has no tool for

Ask for something none of Nova's tools does, such as "is anything wrong with my server?" or "why did last night's backup fail?", and Nova hands the job to a helper if you have one set up. Nova says "I'll look into it." and carries on. The helper looks, and a few minutes later Nova says what it found, at the satellite you asked at. "How's that job going?" says how it stands, "stop that job" stops it, and "what did you find?" says it again for a day afterwards.

A helper which makes changes can also be asked to fix, make or change something, Nova herself included: "the clock goes dark at six, it should be ten", or "you just said that twice". Nova says back what it understood and "I'll work on it." It can take hours. When the helper has a question, or the change is ready, your phone says so, and outside your quiet hours the satellite you asked at does too. Nothing goes live before you have seen what changes and said yes, on your phone or a computer and never by voice. With a helper which only looks, Nova says "I can look but not change that yet."

A helper which can use websites is asked what only a website can say right now: "is there a five-a-side pitch free tonight?", "is that drill in stock at a shop in town?" or "what does a court cost on Saturday?" The helper goes by the town you are in, which at your phone is the one the phone gives and at home "Your town", under Journeys. It only looks, and books and buys nothing. The Jobs page shows a picture of the page the answer came from.

The helper takes one job of each kind at a time and five waiting, and is held to limits of what its jobs may cost, which you set on [the settings page](settings-page.md), under Helper. Every job, step by step, and what it cost, is on the Jobs page beside it. [The helper](helper.md) says what it is and how to set one up. Needs a helper of your own, and its key.

## Routines

Several things from a few words of your choosing ("Hey Nova, good morning"), or by themselves at a set time. Each step is something you would say to Nova, done as if you had said it. You make them on the settings page, under Routines. A routine never updates Nova, never starts a conversation, and never shuts down or restarts a computer.

## Conversations

"Hey Nova, let's talk" opens a conversation: you talk, Nova answers, and it listens again by itself, with no wake word or press between turns. It ends when you say "that's all" or "goodbye", or after five minutes of quiet, when Nova says "I'll leave it there." On a phone it ends too once you play music there. Until it ends, your other satellites ignore "Hey Nova", unless Home Assistant has them in another room. A conversation on a phone quiets them all while it is on your home's Wi-Fi, and none while it isn't, or in hands-free.

A conversation uses the same quick Claude model as everything else until you say "think harder", or until the talk turns to planning if you allow that. It then moves up to a bigger model, which thinks for longer and costs more for each reply, and comes back down on "quick answers" or when the conversation ends. Which model, and its prices, are on the settings page, under Conversation and Claude. The reasons are in [decision 0039](decisions/0039-conversation-mode.md).

## Plans

In a conversation, say "write that up" or "save this as a plan" and Nova writes what you have worked out as a note in your notes vault, keeps it up to date as you go on, and pushes it when the conversation ends. "What plans do I have?" reads the newest titles, and the settings page has them to read, under Plans, at "Open your plans".

A notes vault is a git repository of Markdown notes, such as one you keep with Obsidian. It has to be on GitHub: Nova checks the server it pushes to against GitHub's published keys, and it has no others. To set it up:

1. On the brain, as root, check there is an ssh client: `ssh -V` prints a version. If the command is not found, install it with `apt install openssh-client`.
2. Make a key for Nova, as the `nova` user, with no passphrase:

   ```bash
   runuser -u nova -- ssh-keygen -t ed25519 -N "" -f /home/nova/.ssh/nova_vault
   ```
3. Print its public half with `cat /home/nova/.ssh/nova_vault.pub` and copy the line.
4. On GitHub, in the vault repository's own settings, add that line as a deploy key, and allow it write access. A deploy key reaches that one repository and nothing else of yours.
5. On the settings page, at the brain's Tailscale address, under Plans: at "The vault's git address" type the repository's ssh address, such as `git@github.com:you/notes.git`, and at "The brain's key for the vault" type `/home/nova/.ssh/nova_vault`. Save.

**How to tell it worked:** start a conversation, talk a plan through, say "write that up" and then "that's all". The note appears in the vault's `plans` folder on GitHub. A new repository with nothing in it yet is fine. If a push fails, Nova keeps the plan, tries again, and says why on the settings page's Plans row ("1 waiting to reach the vault: key refused"): "key refused" means the key in step 4 or 5. The design is in [decision 0042](decisions/0042-plans-into-the-vault.md).

## Memory

Mention something about yourself ("my sister's called Amy") and Nova keeps it and says so. "What do you know about me?" reads it back, "forget that I work at the bakery" takes one thing away, and "forget everything you know about me" takes all of it away, off the disk too, and cannot be undone. The settings page shows what is kept, under Memory.

What is kept, and where:

- **What Nova remembers about you**, up to 100 short facts, is in `~/.local/share/nova/memory.json` on the brain, readable only by Nova's user. It goes to Claude with every request, so that Claude can use it.
- **A conversation** is held in memory and is gone when it ends, apart from a plan you asked for and anything Nova remembered from it.
- **What was said** is not written to the logs unless you turn on "Keep what's said in the logs" on the settings page, under Everything else. While it is on, your words and Nova's replies are in the brain's log and the system journal, and in a plain text file for each day's conversations, kept 90 days in `logs/conversations`, and at a PC or a Mac the words of a recording that ran past five seconds are also kept in a short record of the last 50 such recordings, `long-recordings.jsonl` in the logs folder.

## Nova's own settings

"What's the snooze set to?", "change the snooze to 5 minutes", "turn off your chime", "start quiet hours at ten". Any switch, number, choice, time or day on [the settings page](settings-page.md) can be changed by voice. Nova says the new value and the old one, and "undo that" puts it back.

- Whatever has to be typed, such as an address, a name, a folder or a key, is only changed on the page. Nova says so.
- Raising an approval setting or one of the helper's spending limits, having your key pay for code work, letting the password address do everything, and having updates bring work in progress all wait for [your approval](notifications-and-approvals.md), and are refused if there is no way to give it.
- If your words don't name the setting, or Claude has read something from outside first, such as the news or a web page, Nova asks before it changes anything.

This needs Claude, so not while the internet is down.

## At a computer

Said at a PC or a Mac, or with one named ("open Discord on my PC"):

- **Apps and windows:** "open Discord", "close Discord", "close this", "hide this".
- **The browser:** "go to bbc.co.uk" opens the page. "Search for train times to York" opens that search in the computer's browser, and does not go to Claude. For a spoken answer just ask the question, or say "look up ...", which is answered aloud here as it is anywhere. "Google ..." and "look up ... on Google" open the search on a connected computer from anywhere. At a Pi, "search for ..." is answered aloud, from the web while the web search is on.
- **Notes:** "make a note that the bins go out on Tuesday" saves a text file in that computer's Downloads folder.

See [The PC](install/pc.md) and [The Mac](install/mac.md) for the shortcut, the menu and the orb on the screen.

## On an Android phone

With Nova's app on the phone, tap the orb and ask, at home or away: "set a timer for ten minutes", "what have I got on tomorrow?", "turn off the kitchen lights", "let's talk". Nova answers through the phone or its headphones, and music on the phone pauses meanwhile. For a timer set at the phone, at home Nova asks whether it should go off on the Pi or the phone. Away from home it goes off on the phone, with the app closed and with no signal too.

There is no "Hey Nova" there but in hands-free, in the car. Music plays on the phone in Symfonium, from your Navidrome server, and moves between the phone and your other satellites: "move this to my PC". Nova saves no notes to the phone, and opens no other app on it but Waze or Google Maps, for a journey. It can call a number for you, once you have said yes to it: "call the Grand Hotel". See [An Android phone](install/phone.md).

### Hands-free

Press "Hands-free mode" in the app as you set off, and give your fingerprint once. Then say "Hey Nova" and ask, and touch nothing: with the map in front, with the screen off, and over an answer. You can ask for whatever you can ask at the phone. Something big, such as removing an event from your calendar, is read back to you, and a plain yes does it: that is what your fingerprint is for, and "Full access" on the screen turns it off. It pauses by itself when you leave the car, and "end hands-free" ends it. On a walk you press your headphones instead, with the phone locked in a pocket, and Nova hears you by their microphone. Needs an Android phone, a car it is paired with over Bluetooth and a model for "Hey Nova": see [Hands-free](install/phone.md#hands-free).

## The computer's power

Nova can wake a Windows PC, put it to sleep, turn its screen off, lock it, shut it down and restart it, and say whether it is on, from any satellite. A Mac does the same for itself, apart from waking, and only when asked at the Mac. The PC needs two things in Home Assistant: see [The PC's power commands](home-assistant.md#the-pcs-power-commands).

Where Nova asks first, and where it does not:

- Asked for in plain words after the wake word or a press, it is done at once, with a chime. The wake word or the press is taken as meaning it.
- In a conversation, where nothing need be said first, shutting down and restarting ask and wait for a yes.
- When your words were not ones Nova's own rules know and Claude worked out what you meant, shutting down and restarting always ask, and so does anything to the PC's power that your words did not ask for.
- A routine never shuts down or restarts a computer, however its step is worded.

## Good to know

- **Hearing you over sound.** "Hey Nova" is heard over music Nova plays. Over Nova's own voice it is heard only with a microphone whose clock keeps time with the speaker's: one device that is both, or a microphone with its own echo cancelling. `scripts/manual/measure_cut_in.py` tells you which you have.
- **While a film plays** in the satellite's room, on a player Home Assistant knows, the wake word has to be surer, so that the film's speech does not wake Nova. Nova's own music does not count.
- **Units are British for everyone in 1.0.0.** Nova says degrees Celsius, stones and pounds, pints, pounds sterling, the day before the month and the 12-hour clock. Only distances can be changed, to kilometres, on the settings page, under Journeys. What Nova spends is shown in pounds: [Settings reference](configuration.md#what-nova-spends-is-shown-in-pounds) says how to make that another currency.
- **With the internet down** the brain still does what needs neither Claude nor a service outside your home: setting a timer by its length and cancelling it, snoozing what rings, the time and the date, pause, skip and the volume, music from Navidrome, the lights and the weather through Home Assistant, and adding to a list. Timers, alarms and reminders already set still ring, and "stop" stops them. An alarm or a reminder cannot be set, listed or cancelled by voice until the internet is back. Spotify and anything for Claude say straight away that they cannot be reached.
- **With the brain out of reach** a satellite understands nothing and says so, but the timers, alarms and reminders it has a copy of still ring.
