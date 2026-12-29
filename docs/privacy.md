# Privacy: what leaves your network, and what Nova trusts

This page lists every outside service Nova's code talks to, what is kept on the brain, what can reach Nova, and how far each machine trusts the next. It was written by reading the code, and it is meant to be complete: a service missing from it is a fault to report.

## Before you start

Two things hold for everything below.

- Your voice is turned into words on the brain, and speech is made there. No recording of your voice is sent to any outside service.
- Nova has no telemetry and no account of its own. It looks for an update only when you press Update Nova or ask for it by voice, or once you have put a change to Nova live on your helper's page.

## What leaves your network

Services you run yourself (Home Assistant, Navidrome, SoulSync, an MQTT broker, your own ntfy server) are sent what their features need, at the addresses you gave. Those are yours, and are not in the table unless they pass something on.

| Service | What is sent | When | What stops it |
|---|---|---|---|
| **Anthropic (Claude)** | The words of your request, as text. With them, every time: the date, time and time zone; your running timers and reminders; which satellite you spoke at and its room; your lights, with their names, rooms and whether they are on; the names of what is playing in the room; what Nova remembers about you, up to 100 facts; if you have set a helper up, the names of the services and apps Home Assistant watches, up to 40; and the last few exchanges, five unless you changed it, including ones Claude was not asked about. When Claude uses one of Nova's tools, what the tool found goes back to it: calendar events, a list, what is on at home, your listening, and, when you ask about a setting, what Nova's settings are set to, but never an address, a name or a key. In a conversation, the whole conversation. A plan is written by Claude from the conversation. Before a journey to or from a place you name, two more requests at once, a careful one and a quick one, each with the name, the town you are in and the country your home is in, to tell which place you mean: the town is the one your phone says it is in or, at home, "Your town" under Journeys. | Every request that is not one of the everyday commands [How it works](how-it-works.md) lists | Nothing, short of leaving the Claude key out, which leaves only the everyday commands. Memory, on the settings page, shows and removes what Nova remembers. |
| **Anthropic's web search** | Your question, to Anthropic, which runs the search. For news on a topic, the search is held to the sites in "Sites searched for a topic's news" | When you ask Nova to search or look something up, or Claude decides an answer needs the web: a fact, a price, news on a topic. Nova says "Let me check." first, except in a routine. Most requests carry no search | "Search the web when it needs to" off, under Claude |
| **Anthropic, for the daily article** | What Nova gathered for the day's article, as text: today's and tomorrow's calendar events, the reminders and alarms due today, the time to leave, today's forecast, your teams' matches and results, the headlines, anything Nova herself has to say (an update, a restart, a Pi not connected, spending over the alert), and the lab part, which is your alerts and what your helper said of them. Claude writes the article and its spoken version from it. | Once a day with "Write a daily article" on, and when you ask for your article or ask for it again | "Write a daily article" off, under Daily article, and not asking for it. Each part has its own switch there. |
| **The BBC, Sky News and the Guardian** | A fetch of each one's public news feeds, two each for the BBC and the Guardian and one for Sky News. Each sees the brain's address and the name "Nova voice assistant", and nothing of what was said | When you ask for the news, or a routine does | "Headlines from the BBC", "Headlines from Sky News" and "Headlines from the Guardian" off, under News |
| **Your helper, if you set one up** | The job as Claude worded it and what it knows of the conversation which the job needs (2,000 characters each), a few words for what it is about, the name of the satellite you asked at, the spending limits and Nova's key for it. With a change, who pays for it and which version of Nova is running. With a job about Nova herself, to a helper which makes changes, the last ten minutes of Nova's log (8,000 characters at most), which has what was said in them only if "Keep what's said in the logs" is on, but in either case names songs, rooms and devices, has errors, and says which login did what on the settings page. What you answer or write about a change on the Jobs page. After a change to Nova, whether she could update, and why not. For the daily article, Nova's own question about the lab, with the alerts ntfy received since the last article as quoted text (8,000 characters at most). Nothing else of yours | When you ask for something none of Nova's tools does, and Claude hands it over, and once a day for the article. Nova then asks after the job every few seconds until it ends, or every half a minute while a change waits for you, and asks what the helper can do every ten minutes. It runs on a machine of your own, at the address you gave; what it then reads is its own business | Emptying "The helper's address", under Helper, or "Lab problems" off, under Daily article. See [The helper](helper.md) |
| **GitHub** | A fetch of Nova's code: GitHub sees the brain's address and nothing of yours | At set-up, and at each update, which you start | Not updating |
| **GitHub, for the phone's app** | A download of the app by the phone's browser: GitHub sees the phone's address and nothing of yours | When you press "Download Nova's app", "Download app" or "New version" | Not pressing it |
| **GitHub, for plans** | Each plan you ask Nova to write: a text file made from that conversation, pushed over ssh to the one repository you named | When a plan is written or changed | Not setting up a plans vault, under Plans |
| **Google Calendar** | Sign-in to your own Google Cloud project; reads of your calendars and events; the events you ask Nova to add, move, rename or remove | When you ask, or a routine does | Not signing in to Google |
| **Google Maps, through Home Assistant** | Where a journey starts and ends: a zone, the place as you said it, or where you are: where your phone says it is, for a journey asked for there, or, with "Travels with me", the position Home Assistant has for you. A place found by Google Places goes as its point on the map | When you ask for a journey, and while a leaving-time reminder is watched | Not setting up journeys: see [Calendar and journeys](calendar-and-journeys.md). For the phone's own place, not allowing Nova location. |
| **Google Places, from the brain** | The place you named, by its proper name and town, or the shop or kind of place you want the closest of; the country your home is in; and where to look round: where your phone is, your Home zone at home, where Home Assistant has you at another satellite with "Travels with me", or the zone you name to start from or to be near | When you name a place in a journey and Nova has a key for it, 1,000 times a month at most | Not adding a Google Places key, under Keys |
| **Google, from the phone** | Where the phone is, to be given the street and town. Android itself asks, through Google on nearly every phone. | When you ask the phone "Where am I?", or for a journey with a place you name | Not asking, or not allowing Nova location |
| **Google, from the phone, for a place you name** | The place as you said it, such as "the station", to be given where it is. If the phone knows where it is itself, also an area some 200 km across to look in, to the half degree. | When a map app is opened on the way to a place which isn't one of your zones and wasn't found by Google Places, just after its time was worked out from where the phone is | Making it a zone, or not having it opened |
| **Waze or Google Maps, on the phone** | Where you are going: its place on the map, or the name you said. The app is opened there and finds you by itself, as when you open it yourself. | When you ask to be taken somewhere, or say yes to "Shall I open it in Waze?" | Saying no |
| **Spotify** | Your sign-in, what you ask it to play (the words of a search), and the play, pause, skip and volume requests | With Spotify as the player | Choosing Navidrome: see [Music](music.md#choosing-a-player) |
| **Deezer and LRCLIB, for clean songs** | The artist and title of each song judged; Deezer's 30 second previews of it are fetched | Each download as it lands, and each library check | "Keep clean songs out of the library" off, under Music. It is off on a new install. |
| **Deezer, for Find music** | The words you type into Find music; covers are fetched from Deezer's picture hosts | Each search on the page or in Home Assistant | Not searching. The clean-songs switch does not change it. |
| **Soulseek and others, through SoulSync** | SoulSync's own traffic. The peers a song comes from see your address. | Any download | Not setting up SoulSync |
| **The Home Assistant app's push service** | "Nova's looking for your ...", or the text of an answer you asked to be sent to a phone or tablet. It goes by Home Assistant's own route, through Google or Apple. | When you ask Nova to ring a device or send it something | Not asking |
| **Google Find My Device, through Home Assistant** | Nova presses that integration's buttons and reads its state. It sends Google nothing itself. | When you ask where a tracked thing is, or to ring it | Not adding the integration |
| **ESPN and BBC Sport, through Home Assistant** | The teams and competitions you follow or ask about. The brain itself calls neither. | While you follow a team, and at each question | Not putting football in Home Assistant: see [Football](football.md) |
| **Whatever else your Home Assistant uses** | Nova asks Home Assistant for the weather and for anything in the house. What an integration there sends out is that integration's. | When you ask | Home Assistant's own settings |
| **ntfy** | What Nova sends your phone: reminders nobody answered, battery warnings, your helper's answer when the satellite you asked at isn't connected, or in the quiet hours for a change, that a change has a question or is ready, with the few words for what it is about but not what it asks or changes, approval requests with what is to be approved, spending over the day's limit, leaving times, notes that a download, a Wrapped or a restart happened, and that the daily article is ready. That one says only the day and, when something is still wrong in the lab, "Something in the lab needs a look.", never what | As each happens | No ntfy server set. Use a server of your own: on a public one, anyone who guesses a topic's name can read it. |
| **A search site, from a computer** | "Search for ..." at a PC or a Mac opens Google, DuckDuckGo or Bing in that computer's browser, with your words in the address | When you ask | Not asking. "Search site for 'search for' on a computer", under Satellites, chooses the site. |
| **Tailscale** | Tailscale carries everything between a satellite and its brain, and the settings page. What its service learns of your devices is Tailscale's to say. The HTTPS certificate puts the brain's full name on your tailnet, such as `nova.example.ts.net`, in a public list of certificates that anyone can search. It gives nobody a way in. See [Tailscale](install/tailscale.md). | Always | Nothing: Nova needs it |

**At set-up and at an update**, a machine also downloads: Debian's or Raspberry Pi OS's packages; Python packages from PyPI; the voice from Hugging Face; the speech models and the speech program from GitHub; the stock wake words, which the openWakeWord package fetches from its own project; raspotify's package from its own site, if you choose it on a Pi; and on a PC or a Mac one library from conda-forge. Set-up checks the voice, the speech models, the speech program, raspotify's key and that library against a fixed hash before using them.

Where your phone is is kept out of what Claude is sent, but for the town you are in when you name a place in a journey: never the street or the point, and not Nova's answer to "Where am I?". What Nova tells you of a journey does go to Claude as it was said, with the last few exchanges, so that you can ask "how far was that one?": the place, which for the closest shop has its street, the time and the distance, also from where you are. The time of a reminder to leave which was set from where you are, or for the closest shop, stays out. When Claude reads how the house is, Nova leaves out where people and things are, network and hardware addresses, the apps and windows in use, and notification and battery sensors. What Nova has just told you is different: a battery level you asked for, or a notification it read out, is one of the last few exchanges and goes with the next request.

## What stays on the brain

All of it is in `~/.local/share/nova`, in the home of the user Nova runs as.

- **What you say, and what Nova answers.** A conversation is held in memory and is gone when it ends. What reaches the disk is a plan you asked for, anything Nova remembered from it, and, only while "Keep what's said in the logs" is on, the words themselves: in the brain's log, the system journal, and at a PC or a Mac in `long-recordings.jsonl`, a record of the last 50 recordings that ran past five seconds.
- **"Keep what's said in the logs"** is under Everything else, and is off on a new install. Turn it on while you are setting things up, and off again. The log is `logs/backend.log`; the system journal is readable by root and by the machine's log-reading groups. With the switch off the log still names songs, rooms, devices and errors, and which login did what on the settings page.
- **The helper's jobs.** What each job handed to the helper was, what it was about and the background Claude gave with it, in `helper_jobs.json`, until Nova has said how it ended, or a day has passed, or for a change eight days with nothing new. The lines of Nova's log which go with a job about Nova are kept there only until the helper has it. Once a job has ended, the one line Nova is to say of its answer is kept there too, until it has been said. Not the rest of the answer, which Nova asks the helper for when you ask "what did you find?", and which the helper keeps. Nova's own log never has a job's words, but with "Keep what's said in the logs" on, what you asked, what Claude replied and what Nova said of the answer are in the logs with everything else said.
- **The daily article.** The articles of the last 14 days, in `articles.json`: each day's text and spoken version, the lab part as it was gathered (the helper's findings, or the alerts' headlines) with its job's id, and whether it has been said and sent. Older ones are dropped, even with the article switched off. Nova's own log never has an article's words, but with "Keep what's said in the logs" on, what Nova says aloud of it is in the logs with everything else said.
- **Alerts.** The last 100 alerts from the topics read out, with when each came, in `alerts.json`, for "any notifications?" and the daily article.
- **What your phone says of itself**, the names of its Bluetooth devices among it: see [On an Android phone](#on-an-android-phone).
- **Memory.** What you asked Nova to remember, up to 100 facts, in `memory.json`.
- **The usage record.** One line per request to Claude: when, which model, how many tokens, what kind of request and what it cost. No words.
- **Sound.** Nova keeps no recording of you. One switch changes that, on a Pi, and is off unless you turn it on: keeping a few seconds around each wake to train a voice check. Those clips stay on the Pi: see [The wake word](wake-word.md#waking-only-for-your-voice).
- **Home Assistant** keeps what you type into Ask Nova or Say on Nova in its own recorder: [Home Assistant](home-assistant.md#what-home-assistant-keeps-of-what-you-type) says how to stop it.

[Updating and removing](updating-and-removing.md#backing-up) lists the folders on every machine.

## On an Android phone

[Nova's app](install/phone.md) sends what you say to your own brain, over Tailscale, and to nobody else.

**When the microphone is open**

- When you tap the orb, or press your headphones on a walk in hands-free. It closes when you stop speaking.
- With no tap: when Nova asks you something, for a few seconds after the news or the daily article, and between your turns in a conversation.
- While you hold a finger on [a clock display](clock-display.md) that "Hears through" the phone.
- In [hands-free](install/phone.md#hands-free) in the car, from start to end. It closes as the phone loses the car's Bluetooth, and through a stop.
- In a conversation on a walk with headphones on: theirs, from the conversation's start to its end. While Nova thinks, what it hears goes nowhere.
- Never otherwise. Half a minute after you leave the app, it lets go of the brain, and it only links to it again to ring something or when you open it. With hands-free on it stays linked, with the app away too.

Android shows its green mark at the top of the screen for as long as the microphone is open.

**In hands-free, in the car, the phone listens for "Hey Nova" itself.** No sound leaves it before it has heard that. It holds the last few seconds of sound in its memory and writes none of it down. After "Hey Nova" it sends your brain what you say until you have finished, and about a third of a second before. If you say it while Nova speaks, or within three seconds after, it sends the whole second before, with Nova's own voice taken out. While a map gives a direction it sends silence. With hands-free off, and on a walk, it listens for no wake word.

**What else the brain is told**

- The phone's model and the app's number.
- Whether the phone is at home, as a yes or a no. The phone works it out from the network it is on. That is all it needs for this: its position isn't read.
- **Where the phone is**, only when something you say to it needs that: how long a journey takes, being taken somewhere, or "Where am I?" Allowed or not, it is never sent at any other time, hands-free or not. The brain gives it to Google through your Home Assistant as the start of that one journey, and to Google Places, if you added its key, to look for a place you name near you. Nova keeps it nowhere: not in a file, a log or a reminder, and Claude isn't told it. For a place you name the street and town come with it, and Claude is told the town, and only the town, to tell which place you mean. How long and how far the journey is goes to Claude as Nova said it to you, and into a plan written up from that conversation. **Home Assistant does keep it**, unless you tell it not to: its recorder keeps every action with its data for ten days, and the latitude and longitude are in the action which asks Google. [Home Assistant](home-assistant.md#what-home-assistant-keeps-of-your-journeys) says how to stop that. To open the way to a place you name, the phone is told how long that journey is, which you have just been told the time of. That is in no log either. For "Where am I?" the street and town come with it. Those are said to you, and are in Nova's logs only as everything said is, if you keep what's said in the logs.
- Whether headphones are on, whether the microphone gives any sound, and which timers rang or were stopped on the phone.
- **The names of the devices the phone is paired with over Bluetooth**, 50 at most, so that you can pick your car from them. They go each time the app connects, whether you use hands-free or not, once you have allowed "Nearby devices". Each has an id with it, which isn't its address: the addresses stay on the phone. The brain keeps the names in `satellite_rooms.json` and shows them on the settings page, on the phone's row. They are in no log. Removing the phone on the settings page deletes them there.
- That hands-free has begun, stopped or ended, and whether it is for the car or a walk.
- Whether another app is playing music or speech, as a yes or a no, in hands-free and in a conversation. Not which app or what it plays: Android doesn't tell Nova's app either. The brain keeps it only while the phone is connected.
- The public half of the key your fingerprint uses for full access, once you have approved it. It is in `driving_keys.json`, and goes with "Forget its fingerprint", a new password or Remove. The other half never leaves the phone, and nor does anything of your fingerprint.

**What the phone keeps**

- The brain's address, the phone's name and its password. The password is sealed with a key that Android keeps and never gives out.
- Your timers and alarms of the next seven days: when each is due, whether it is a timer or an alarm, and its sound. Not what they are for. With them are how loud they ring, and which have rung or been stopped.
- That list of timers and alarms is kept outside what your screen lock protects, so that they still ring if the phone restarts in the night. After a restart, the address, the name and the password can't be read until you first unlock the phone.
- What hands-free needs with no signal: the models it listens for "Hey Nova" with, which of its Bluetooth devices is your car, and how long a stop and a walk may last.
- No recording, and no log of what you say. Android's backup, and moving to a new phone, take none of the app's data.

The settings page inside the app is drawn by Android's own web view, which is Google's. The app turns off two things it does by itself: checking addresses with Google, and telling Google how it is used. If the web view crashes, Google may get a report of the crash, but only if you share usage and diagnostics with Google on that phone. There are no addresses in it.

## What can reach Nova

The brain listens on up to four ports.

| Port | Listens on | Who gets in |
|---|---|---|
| 10400, for satellites | The brain itself, and its Tailscale address, where it hears only what comes in over Tailscale. Nothing on your home network reaches it. | A satellite that proves it holds its own password |
| 8765, the settings page | The brain itself only. `tailscale serve` puts it at the brain's `https` address. | The Tailscale logins you listed |
| The public address's port, off unless you set it | Every address of the brain's | Only the proxy's own address, and then only with the page's password. Some things are refused there whatever the login, unless you let it do everything: [The settings page](settings-page.md#at-a-public-address-through-a-reverse-proxy). |
| The clock displays' port, off unless you set it | Every address of the brain's | A clock with its password. The page is plain HTTP, so the password crosses your home Wi-Fi unencrypted: [the clock display](clock-display.md). |

Nova's program on a satellite listens for nothing from the network: it connects out to its brain. raspotify, if you chose it on a Pi, is a Spotify speaker and announces itself on your Wi-Fi as one.

**Tailscale is the only encryption between a satellite and its brain.** The password opens the connection and proves both ends. After that, your voice, Nova's replies and a computer's commands cross as they are, with no encryption of Nova's own. Over Tailscale nobody on the path can read them. Never carry port 10400 by anything else: not a port forward, a tunnel of your own, or a proxy.

## What each machine trusts

- **The brain trusts the repository its code was cloned from.** An update is whatever that repository publishes: a release, or with "Every change" any commit on its `main`. No signature is checked. [Updating](updating-and-removing.md#where-updates-come-from-and-what-is-trusted) has the rule.
- **A satellite trusts its brain with everything its own user can do.** The brain sends each Pi, PC and Mac its code, and that code runs as the user Nova runs as there: the Pi's user, your Windows account, your Mac login. Never as root or an administrator. Whoever controls the brain controls that much of every one of them.
- **A phone trusts its brain with less.** The brain can't change the app: you install each version yourself. The app is signed with Nova's own key, and Android takes a new version only if the same key signed it. The brain can open the phone's microphone while the app is linked to it, which is for as long as hands-free is on.
- **Whoever has a satellite in front of them can talk to Nova.** On a phone that is whoever has it unlocked, and the settings are one tap away. In hands-free it is anyone in the car, whose yes to [something big](notifications-and-approvals.md#full-access-in-hands-free) counts as yours while full access is on.
- **The brain trusts a computer's word for an approval.** A yes from a PC or a Mac is as strong as that computer's own sign-in: see [approvals](notifications-and-approvals.md#the-three-ways-to-say-yes).
- **The brain trusts Home Assistant, and Home Assistant's administrator token is the brain's.** Anyone who can read the brain's keys can do what that token can.
- **Install only from the repository's own address**, `https://github.com/NAmondsenn/nova`. Nothing Nova publishes is signed by a certificate your computer or phone knows. Windows, macOS and Android may therefore warn that Nova is from an unknown publisher, and that warning cannot tell the real Nova from a copy: where you fetched it from is the only check. [The PC](install/pc.md), [The Mac](install/mac.md) and [An Android phone](install/phone.md#what-android-asks) say what each asks.

## Good to know

- The settings page fetches nothing from outside the brain: its fonts and scripts are the brain's own.
- Navidrome is sent a salted hash of its password, never the password itself.
- Removing a satellite from a machine does not stop the brain letting its password in: press Remove under Satellites as well.
