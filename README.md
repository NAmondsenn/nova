# Nova

A self-hosted voice assistant, with a Raspberry Pi in each room to talk to. Say "Hey Nova", ask for something, and it answers out loud - timers, reminders, alarms, music from your own Navidrome server or Spotify, the lights through Home Assistant, your calendar from Google, the weather, and general questions through Claude. Everything stays on your own network except what goes to Claude - your words, what Nova remembers about you, your timers and lights, and what it reads from Home Assistant for you - and Spotify, your calendar, which is read from Google, and the notifications and rings sent to the Mac, tablet and phone through the Home Assistant app, which go by its push service.

It's built in two halves - see [docs/decisions/0006](docs/decisions/0006-the-pi-as-a-satellite.md). The **brain** runs on a home server (a container on PVE2) and does everything which thinks: speech-to-text, Claude, the voice, music, Home Assistant, timers, memory and the settings page. A **satellite** is a Raspberry Pi in a room, which only hears and speaks: its microphone, speaker and wake word. One brain looks after any number of satellites.

The guides are in [docs/](docs/):

- [What it can do](docs/what-it-can-do.md)
- [How it works](docs/how-it-works.md)
- [The brain](docs/install/brain.md)
- [A satellite](docs/install/pi.md)
- [The PC](docs/install/pc.md)
- [The Mac](docs/install/mac.md)
- [Music](docs/music.md)
- [Home Assistant](docs/home-assistant.md)
- [The calendar and journeys](docs/calendar-and-journeys.md)
- [Football](docs/football.md)
- [Updating and removing](docs/updating-and-removing.md)

## Installing

### ntfy, for alerts and your phone

1. On your ntfy server, make Nova a user with only the access it needs, and a token for it - here with a `homelab` topic for alerts, and `clipboard` and `reminders` for your phone:

   ```bash
   ntfy user add nova
   ntfy access nova homelab rw
   ntfy access nova clipboard wo
   ntfy access nova reminders wo
   ntfy token add nova
   ```
2. Put the token under Keys on the settings page, or on the brain add it to `~/.config/nova/.env` yourself:

   ```
   NTFY_TOKEN=the-token
   ```
3. Say which topic is which in the settings page's Notifications section, or in the brain's `~/.config/nova/config.yaml`:

   ```yaml
   ntfy:
     url: "https://ntfy.example.com"
     alerts: ["homelab"]
     phone: "clipboard"
     reminders: "reminders"
     restarts: "homelab"
   ```

Then restart the brain. What it sends is tagged `nova`, so it never reads its own messages back out.

### The settings page

Nova serves a page for looking after it from a phone or a laptop. It opens on a list of Nova's sections in four groups - Now (Status, Music, Timers and alarms), Home (Devices, Batteries, Clock displays), Daily (Journeys, Football, Calendars and lists, Routines) and Nova (Satellites, Sound and voice, Claude, Notifications, Memory, Keys, Everything else) - each row with a line on how it is now ("Nothing playing", "Tablet at 14%"), left empty when Nova can't say. A tap opens one section alone; the phone's back gesture or All of Nova returns to the list where you were, and an address ending `#music` opens Music. What needs attention - a restart waiting, Nova's settings file unreadable, the default satellite away, a battery under its mark, Google or Spotify to sign in to, a problem in the last hour - is listed above the list, each row opening its section. The search box narrows the list to the sections which have every word you type, in a setting or a button, and lists what matched; a tap opens it, marked. On a wide screen the list stays down the left with the open section beside it.

Each feature's settings are in its own section, under what it shows (Home Assistant's, MQTT's and privacy's, and any Nova doesn't place, under Everything else), all under one save bar, which shows wherever you are while anything's changed and unsaved and keeps the changes as you move between sections. The star by Nova's name shows whether it's waiting, listening, thinking or speaking, and as a volume's dragged, Nova beeps on its speaker at each new level. Music shows what's playing, and plays something else; Devices switches and dims your lights, sets their colour and warmth, groups them by room, and runs your scripts and scenes - never one whose name says it locks or opens anything, and a script asks first where a scene is one tap; Batteries sets when each warns you and whether it's sent to your phone; Football follows and removes teams; Journeys sets how it works out when to leave; and Satellites mutes the microphone and has a "Travels with me" switch for each, which makes its journeys start from your phone instead of from home. Calendars and lists chooses which of your calendars are in what's on, which are activities and which one new events go to, your main to-do list, the weather entity and which Wake-on-LAN button wakes each PC; Spotify is signed in to under Music, and Google under Calendars and lists. Stop silences whatever rings and what Nova's saying, on every satellite, and a removed alarm, timer or reminder, or a forgotten memory, can be undone for ten seconds. Keys are only ever saved, never shown back. It's on the brain, not the satellites - one page for the whole house - and listens there alone, and only your own Tailscale login gets in:

1. In Tailscale's admin page, turn on HTTPS certificates - under DNS.
2. On the brain, have Tailscale pass the tailnet's requests on to the page, with a certificate for the brain's name (as root, which the brain's setup is run as; anyone else puts `sudo` in front):

   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8765
   ```
3. Say who's let in, in the brain's `~/.config/nova/config.yaml`:

   ```yaml
   settings_page:
     allow: ["you@example.com"]
   ```

Then restart the brain, and open `https://` and its name on your tailnet - `tailscale status` shows it - on any of your devices. A change has to come from the page itself, so another website can't make one in your name; settings are saved to the brain's `~/.config/nova/config.yaml`, the one before kept as `config.yaml.bak`. Most are used straight away; under each, the page says whether it's used straight away or once Nova restarts, and when a save waits for a restart, it offers one. A satellite's own settings are changed on the satellite: the brain's address by hand, and its password with `bash setup.sh --new-password`, once New password, under Satellites, has made one.

#### At an address of your own, through Nginx Proxy Manager

The page can also be served through Nginx Proxy Manager (NPM), at `https://nova.<your domain>`, so it opens at home on any of your devices without Tailscale on - behind a password of its own, as NPM's requests carry no Tailscale login. The tailnet address stays as it is, with no password.

1. Set the page password first, on the page at its tailnet address: under Keys, Page password (for NPM) - at least 12 characters. It's kept only as a salted hash, never shown again, and a new one logs out every device using the old.
2. In the brain's `~/.config/nova/config.yaml`, give the page a second port and say that only NPM's address may use it, then restart Nova:

   ```yaml
   settings_page:
     proxy_port: 8766
     proxy_from: ["NPM's address"]
   ```

   That port listens on every address of the brain's, but anything but NPM gets a bare 403. With `proxy_from` empty, the port isn't opened at all.
3. In NPM, add a proxy host: domain `nova.<your domain>`, scheme `http`, forward to the brain's address and port 8766, with your wildcard certificate, Force SSL on, and the "LAN + Tailscale" access list. No websockets are needed.

Then open `https://nova.<your domain>`. Until you log in, it shows only a login form, and none of Nova's own is served - only the page's files, which are all in this repository. A login lasts 30 days on that device and can do everything the tailnet address can - keys and settings included. Keys are never shown, but a login can change where Nova finds Home Assistant, Navidrome, ntfy or MQTT, and Nova would send that service's token or password to the new address once it restarts, so a login is worth as much as the keys. On a shared or lost device, use Log out (under Keys, on that address) or Log out everywhere, which ends every login made with the page password, whichever device - from the tailnet address too. Replacing the page password at the NPM address asks for the current one as well. After 5 wrong passwords in a row, a device's tries are refused for a minute; NPM says which device each try is from, in the `X-Real-IP` header it sends by default. A forgotten page password is set again at the tailnet address.

### A clock display

A small touchscreen clock can sit beside a satellite as Nova's face: the time and weather, your next events, and what's playing, with a glowing orb while Nova listens and a sound wave while it speaks. Hold a finger on it to talk, swipe or tap for the next page, and its volume buttons change Nova's volume. Its first page also has a button for each light in the satellite's room, two at most: a tap switches one, and sliding along it sets how bright. The brain serves the page, on a port of its own (`display.port`, off until you set one), to a kiosk app on the clock with a key made on the settings page. See [docs/clock-display.md](docs/clock-display.md) to set one up.

### The wake word model

"Hey Nova" is a custom [openWakeWord](https://github.com/dscripka/openWakeWord) model, `models/hey_nova.onnx`. It isn't in this repository, and none comes with Nova, so you train one or supply your own. Only satellites listen for it.

**Without it**, Nova still starts, but the satellite listens for openWakeWord's own stock "Hey Jarvis" instead - saying "Hey Nova" does nothing - until `models/hey_nova.onnx` is there. Its log says `No wake word model at ...` as it starts, and setup says the same.

**To train one**, openWakeWord has an automated training utility: a Google Colab notebook which makes a model in under an hour, though its README warns that the model may do poorly in some settings, and a fuller notebook, `notebooks/automatic_model_training.ipynb` in openWakeWord's repository, which can make a better one but needs more development experience. Its README, under "Training new models", has both. Nova needs the `.onnx` file.

**To supply your own**, copy the file into `models/` on each satellite, before running `setup.sh` or after (then restart the satellite). Name it after the wake word, in lower case with each space an underscore, so "Hey Nova" is `hey_nova.onnx`. For another phrase, give `assistant.wake_word` that phrase on the satellite - setup asks for it - and name the model to match, as `hey_computer.onnx` for "Hey Computer". The brain takes the wake word off the front of what it hears using its own `assistant.wake_word`, so give it the same phrase.

Keep a copy of the file somewhere safe, as nothing else has it.

### Exact package versions

`requirements.txt` says what a satellite needs; `requirements.lock` says what's known to work on the Pi; and `requirements-backend.txt` is the brain's, all of them exact. To install exactly those (Python 3.13 only):

```bash
venv/bin/pip install --no-deps -r requirements.lock           # a satellite
runuser -u nova -- venv/bin/pip install --no-deps -r requirements-backend.txt    # the brain, from root
```

## Configuring

The repository's `config.yaml` has every setting, with its default and a comment saying what it's for - the wake word, how long to wait for you to talk, timer and alarm behaviour, the music player, and more. Don't change it there: put just the settings you want different in **`~/.config/nova/config.yaml`**, in the same sections, and they're used on top:

```yaml
music:
  player: "navidrome"
thresholds:
  silence_duration: 0.8
```

That file is this install's own, outside the repository, so an update never touches it and your settings never end up on GitHub. It's checked as Nova starts: a misspelt setting, one of the wrong kind, or one out of its range (a 5-second silence, say) stops it with a message naming it - `journalctl -u nova-backend` shows it on the brain, `journalctl --user-unit voice-assistant` on a satellite - rather than being quietly ignored. `update.sh` checks them the same way before it stops Nova, and if the new code would refuse them, it says why, takes the code it pulled back out and leaves Nova running as it was. A setting Nova no longer has, such as `weather.location`, is only warned about, with where it's set now, and can be deleted. Almost everything is set on the brain; a satellite's file has little beyond its brain's address, its name and the wake word.

Keys and passwords go in **`~/.config/nova/.env`**, readable only by you, never in a settings file. Everything Nova saves - timers, alarms, volume levels, what it remembers about you, the Spotify sign-in and its logs - is in **`~/.local/share/nova/`**.

The settings most likely to need changing:

| Setting | What it's for |
| --- | --- |
| `music.player` | `navidrome` or `spotify`. |
| `music.offer_downloads`, `music.song_download_minutes`, `music.album_download_minutes`, `soulsync.url` | Whether Nova offers to download a song or album Navidrome hasn't got when you ask to play it, how many minutes it waits for one to appear in Navidrome (10 for a song, 30 for an album), and SoulSync's address - see "Fetching music by voice". On the settings page, under Music, and used straight away. SoulSync's key goes under Keys. |
| `clean_check.nightly`, `clean_check.nightly_time`, `clean_check.weekly_note`, `clean_check.weekly_day`, `clean_check.weekly_time` | Whether Nova checks the library itself every night (default on) and at what time (default 05:30), and whether it sends a weekly note of what happened to clean songs (default on), on which day (default Monday) and at what time (default 09:30) - see "Clean songs, kept out of the library". On the settings page, under Music, as "Check new songs every night", "Nightly check at", "Send a weekly note", "Weekly note on" and "Weekly note at", and used straight away. |
| `clean_check.swap_tries`, `clean_check.music_folder`, `clean_check.soulsync_admin` | How many more times Nova asks SoulSync for a song it heard clean (default 2), where the music folder is on the brain (default `/mnt/music`), and the SoulSync profile Nova signs in as - see "Clean songs, kept out of the library". On the settings page, under Music, and used straight away. The profile's password goes under Keys. The listening thresholds stay in `config.yaml`. |
| `backend.address` | On a satellite, its brain, as `name:port`. |
| `thresholds.vad_threshold` | How sure Nova must be that it's hearing speech. Raise it if noise keeps it listening; lower it if quiet speech is missed. |
| `thresholds.silence_duration` | How long a pause ends what you're saying. |
| `thresholds.wake_word_confidence` | How sure the wake word model must be. Raise it if Nova wakes by itself. The brain's setting, not the satellite's own: on the settings page, under Listening, as "How sure Nova must be it heard its wake word", and the brain sends it to each satellite. Used straight away. |
| `thresholds.media_wake_word_confidence` | The same while a media player which Home Assistant puts in the satellite's room is playing, as a film's speech can sound like the wake word. Nova's own music doesn't count, and the higher of the two is used then. On the settings page, under Listening, and used straight away. |
| `wake_clips.keep` | Whether the satellite keeps 3 seconds of audio around each wake (2 before the wake word was heard, 1 after), so that a voice check can be trained on real false wakes. Off unless you switch it on in the satellite's own settings, for as long as it's needed. The clips stay on the Pi, readable by you only, and are never sent anywhere. Used once the satellite restarts. |
| `logging.log_transcripts` | Whether what's said is kept in the logs. |
| `sounds.listening_enabled`, `sounds.chime_enabled`, `sounds.reminder_enabled`, `web_search.enabled`, `conversation.history_max_age`, `spotify.pause_while_speaking` | The blip, the chime for done, and the sound before alerts and warnings (alarms, timers and reminders always sound), searching the web, how long a conversation's thread is kept, and pausing Spotify while Nova talks. On the settings page, and used straight away. |
| `conversation.enabled`, `conversation.pause_seconds`, `conversation.longest_turn`, `conversation.idle_minutes`, `conversation.ignore_lone_words`, `conversation.talk_over`, `conversation.dip_level`, `conversation.bigger_model`, `conversation.switch_itself`, `conversation.history_exchanges` | Conversations: whether one can be started (default on), the seconds of quiet which end your turn in one (1.5) and the longest turn (90), the minutes of quiet which end it (5), whether a lone word heard between turns is ignored as a likely mishearing (on; "stop", "yes", "no", a one-word question and the answer to a question Nova asked never are), what cuts in on a reply (`voice_at_computers`, your voice at a computer with headphones on, and the wake word or a press elsewhere; `voice`, anywhere; or `wake_word_or_press`), how far a reply turns down when you talk (0.3, from 0.1 to 0.8), the bigger model (`claude-sonnet-5-5` or `claude-opus-5-5`), whether Nova may move up to it by itself (on), and the most exchanges remembered (100). On the settings page, in Conversation, and used straight away, even in a conversation going on. Its prices are `usage.bigger_input_price` and `usage.bigger_output_price`, under Claude with the other usage prices. |
| `ntfy.quiet_from`, `ntfy.quiet_until` | The night, when only the most urgent alerts are read out. |
| `journeys.buffer_minutes`, `journeys.reminder_minutes`, `journeys.check_every_minutes`, `journeys.watch_minutes`, `journeys.change_minutes`, `journeys.heavy_minutes`, `journeys.heavy_percent`, `journeys.monthly_requests`, `journeys.distance_unit` | The minutes to spare (10), how long before the time to leave the reminder rings (5), how often traffic is looked at while a reminder waits (5), how long before leaving that looking starts (45), the move of the time to leave worth saying (5), what makes traffic heavy (5 minutes and 20%), the most journeys asked of Google in a month (3,000) and whether distances are in `miles` or `km`. All on the settings page, under Journeys. See "Journeys". |
| `voice.speed` | How fast Nova speaks, from 0.75 to 1.5 times its usual speed. On the settings page, with a button to hear it first, and used from the next reply. |

## Running it

As a service (the usual way, once `setup.sh` has installed it). On a satellite:

```bash
systemctl --user restart voice-assistant
```
```bash
journalctl --user-unit voice-assistant -f
```

and on the brain, as root:

```bash
systemctl restart nova-backend
```
```bash
journalctl -u nova-backend -f
```

Or by hand, to watch what it's doing - `satellite.py` on a satellite, and `backend.py` on the brain (as its user, from root, with the service stopped):

```bash
venv/bin/python satellite.py                         # a satellite
runuser -u nova -- venv/bin/python backend.py        # the brain
```

Logs are in `~/.local/share/nova/logs/` - `smart_assistant.log` on a satellite and `backend.log` on the brain - trimmed at 5 MB, each with a `latency.jsonl` beside it. The brain's has how long each stage of every interaction takes, summarised by (on the brain, as its user, with `runuser -u nova -- ` in front):

```bash
venv/bin/python scripts/latency_report.py
```

A satellite's has, for each wake word, how long until the first of the reply reached it - the whole wait, as the user hears it - a line of JSON each, which the report doesn't summarise.

If something isn't working, [docs/troubleshooting.md](docs/troubleshooting.md) goes through it by symptom.

## Developing

The tests run anywhere - on a PC without a microphone, speaker or any of the heavy packages - since `tests/conftest.py` stands in for the hardware and network ones. The few packages they do need are listed in `requirements-dev.txt`:

```bash
pip install -r requirements-dev.txt
```
```bash
python -m pytest
```
```bash
ruff check .
```

The web pages' scripts have tests of their own, run with Node 22 and nothing to install: `node --test tests/web/*.test.mjs`.

All three also run on GitHub for every push (`.github/workflows/checks.yml`), along with a check of every pinned list of packages - `requirements.lock`, the satellite's, `requirements-backend.txt`, the brain's, `requirements-pc.txt` and `requirements-mac.txt`, the computers', and `requirements-dev.txt` - for packages with known security problems, which is also run once a week, as those turn up without the code changing. The scripts in `scripts/manual/` need real hardware or accounts, so they're run by hand, and `scripts/soak_monitor.py` keeps an eye on a long-running assistant - [docs/release-checklist.md](docs/release-checklist.md) names each and says when to use it. Before changing the speech-to-text model, record yourself with `scripts/record_samples.py`, to measure the models on. `scripts/record_wake_samples.py` records "Hey Nova", a film and you talking, to train a voice check on - a check that it's your voice saying "Hey Nova", to tell it from a film's - and `scripts/train_voice_check.py` trains it on those and on the wake clips you've labelled, saving it in the satellite's data folder, never in the repository.

When picking work back up after a break, start with [docs/roadmap.md](docs/roadmap.md).

## Licence

Nova's own code is under the [MIT licence](LICENSE).

Piper, the voice and the speech models aren't part of Nova and aren't covered by that licence. `setup.sh` and openWakeWord download them to your own machine, and each keeps its own terms:

| What | Used for | Its licence |
|---|---|---|
| The voice `en_US-hfc_female-medium` | Nova's speech | Its [model card](https://huggingface.co/rhasspy/piper-voices/blob/v1.0.0/en/en_US/hfc_female/medium/MODEL_CARD) names a CC BY-NC-SA 4.0 dataset, so treat it as non-commercial use only |
| openWakeWord's own models: "Hey Jarvis" and the rest, and the two every wake word runs on | The wake word: "Hey Jarvis" until you add your own, the two others always | CC BY-NC-SA 4.0: non-commercial use only |
| Nemotron Speech Streaming | Speech to text | [NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) |
| Parakeet TDT 110M | Speech to text, for a lone word Nemotron misses | CC BY 4.0, by NVIDIA |
| Silero VAD | Telling speech from silence | MIT |
| Piper | The program which speaks | MIT; the espeak-ng inside it is GPL-3.0-or-later |

A wake word model you train with openWakeWord's notebooks carries CC BY-NC-SA 4.0 too.
