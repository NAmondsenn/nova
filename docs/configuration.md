# Settings reference

Most settings are changed on [the settings page](settings-page.md), and that is the place to start. This page says where the settings are kept, and lists the ones the page does not offer, which are changed by hand in a file.

## Where the settings are

| What | Where, on the brain or a Pi | Changed by |
|---|---|---|
| Every setting, with its default and a comment saying what it is for | `config.yaml` at the top of Nova's code | Nobody: an update replaces it |
| The settings you have changed | `~/.config/nova/config.yaml` | The settings page, or you |
| Keys and passwords | `~/.config/nova/.env`, readable only by Nova's user | The settings page under Keys, or you |
| What Nova keeps: timers, alarms, volumes, memory, sign-ins and logs | `~/.local/share/nova/` | Nova |

On the brain, `~` is the `nova` user's home, `/home/nova`. On a PC the same two folders are `config` and `data` under `%LOCALAPPDATA%\nova`, and on a Mac under `~/Library/Application Support/Nova`.

Your own file holds only what you want different, in the same sections as the defaults, and wins over them:

```yaml
thresholds:
  speech_timeout: 4.0
```

The settings page writes that same file, and keeps the one before beside it as `config.yaml.bak`. It is outside the code, so an update never touches it.

## Changing a setting by hand

1. Find the setting in the code's `config.yaml`. Its comment is the reference: what it does, its range where it has one, and whether a change is used straight away.
2. Open your own file. On the brain, as root: `runuser -u nova -- nano /home/nova/.config/nova/config.yaml`.
3. Add the setting under its section, and save.
4. Restart Nova: `systemctl restart nova-backend` on the brain, or `systemctl --user restart nova-satellite` on a Pi.

**How to tell it worked:** Nova starts. The file is checked as Nova starts, and a misspelt setting, one of the wrong kind, or one outside the range its comment gives stops it with a message that names the setting. Not every number has a range, so a value Nova accepts is not always a sensible one. `journalctl -u nova-backend` shows it on the brain, and `journalctl --user-unit nova-satellite` on a Pi.

Almost everything is set on the brain. A satellite's own file has little beyond its brain's address, its name and its wake word.

## Settings the page does not offer

Each is a line here and a full comment in `config.yaml`. On the brain unless it says otherwise.

**`assistant`**

- `name`: leave it as Nova. Another name changes only what Claude is told it is called: every sentence, page and menu still says Nova.
- `wake_word`: on a satellite, what it listens for. See [The wake word](wake-word.md).

**`llm`**

- `model`, `effort`, `max_tokens`, `max_tokens_search`, `temperature`: which Claude model answers, how hard it thinks and how long a reply may be. If you change the model, change its prices on the settings page, under Claude.
- `timeout`, `search_timeout`, `max_retries`: how long Nova waits for Claude, and how often it tries again.

**`audio`** and **`satellite`**, on a satellite

- `audio.sample_rate`, `audio.pre_roll`, `audio.echo_cancellation`: the microphone's rate, how much sound from just before the wake word is kept, and whether Nova's own sound is taken out of what the microphone hears.
- `satellite.trigger`, `satellite.press_port`: whether a wake word or a press starts a recording. The installers set these.

**`backend`**

- `address`, `satellite`: on a satellite, the brain's address as `name:port` and this satellite's name. Set-up writes both.
- `port`, `model`, `fallback_model`: on the brain, the port satellites connect on and the speech models.

**`spotify`**

- `device_name`: the Spotify speaker music plays on. See [Music](music.md#spotify-on-a-satellite).

**`settings_page`**

- `port`, `allow`: the page's port, and the Tailscale logins let in. See [The brain](install/brain.md#if-something-stops-you).
- `proxy_port`, `proxy_from`: the second port for a public address. See [The settings page](settings-page.md#at-a-public-address-through-a-reverse-proxy).
- `proxy_everything`: "Let the password address do everything" on the page. See [The settings page](settings-page.md#letting-the-password-address-do-everything).
- `repository`: where Nova's code is published, as a plain `https` address. It is what the lines in the page's Set-up section fetch a new satellite's code from, and where the link to a new version of the phone's app leads, and nothing else. Update Nova never reads it: an update comes from where the brain's own code was cloned from. Change it only for a fork of your own.

**`conversation`** and **`web_search`**

- `conversation.history_length`: how many exchanges Nova remembers outside a conversation.
- `web_search.max_uses`: the most searches Claude may make for one request.

**`thresholds`**

- `vad_threshold`, `silence_threshold`: how sure Nova must be that it is hearing speech. Raise the first if noise keeps it listening.
- `speech_timeout`, `follow_up_timeout`, `max_follow_ups`: how long Nova waits for you to start, and to answer a question it asked or ask for more of the news, and how many times in a row it listens after those without the wake word.

**`timers`**

- How often and how long a timer, a reminder and an alarm ring: thirteen settings, each with its comment. Read once, as Nova starts.
- `snooze_minutes`: how long "snooze" lasts, from 1 to 60. It is on the settings page too, and read at each snooze.

**`sounds`** and **`wake_clips`**

- `sounds.volume_step`: how much "turn it up" changes the volume.
- `wake_clips.keep`, `wake_clips.most`: on a Pi, whether a few seconds of sound around each wake are kept for training a voice check. Off unless you turn it on, and the clips never leave the Pi. See [The wake word](wake-word.md).

**`batteries`** and **`football`**

- `batteries.mobile_marks`, `batteries.other_marks`: the levels a new device warns at. Each device's own are on the page.
- `batteries.check_every`, `batteries.stale_after`, `football.check_every`, `football.stale_after`: how often each is read, and how old a reading may be.

**`clean_check`**

- `lyric_minimum`, `explicit_share`, `clean_share` and the five `compare_` settings: how a song is judged clean or explicit. They were set from a test on real songs: change them only with another. See [Music](music.md#keeping-clean-songs-out).

**`mqtt`**

- `name`: what Nova's device is called in Home Assistant. Changing it later makes a new device.

## The helper

The `helper` section of `config.yaml` has the helper's `url` (blank means no helper), and `job_limit` and `day_limit`, the most pounds one job and all of a day's may cost: 0.80 and 4 unless changed, and from 0.20 to 3.50 for a job and 0.40 to 14 for a day. For the code work in a change, `code_pays` says who pays, `plan` (your Claude plan, unless changed) or `key` (a key paid by use), and `code_job_limit` and `code_day_limit` are the most pounds one change's work and all of a day's may cost with the key: 3 and 10 unless changed, and from 0.50 to 20 for a change and 1 to 50 for a day. Each limit is sent to the helper in dollars, at `pounds_per_dollar`. All are on the settings page, under Helper, and used straight away. Raising a limit, or picking the key, asks for an approval first. `websites`, on unless changed, lets a helper which can use websites have jobs for them (off, it is told with every look to ask websites nothing), and `outcode` is the first half of your postcode, such as `AB1`, which goes with one asked for in your own town (blank means the town alone). The key is `HELPER_KEY` in the keys file. [The helper](helper.md) has the rest.

## The daily article

The `article` section of `config.yaml` has `enabled`, whether Nova writes a daily article, off on a new install; `weekday_time` and `weekend_time`, the time before which she doesn't, `"08:00"` and `"10:00"` unless changed (a bank holiday goes by its day of the week): she writes it the first time you talk to her after that time, having looked at the lab a little before it; `spoken`, whether she asks "Do you want to hear your daily article?" when you first talk to her that day, and reads a short version on a yes; and a switch for each part, all on: `lab`, `nova`, `coming_up`, `leaving`, `weather`, `football` and `news`. All are on the settings page, under Daily article, and used straight away. Asking for your article by voice works with `enabled` off too. Decision [0053](decisions/0053-the-daily-article.md) has the rest.

## Hands-free

The `phone` section of `config.yaml` is for hands-free in Nova's app on an Android phone. `stop_minutes` is how long the car may be gone before it ends: 15 unless changed, and from 1 to 60. `walk_minutes` is how long a walk lasts before Nova asks whether to keep going: 60, and from 10 to 240. `wake_word_confidence` is how sure the phone must be that it heard "Hey Nova": 0.5, and from 0.3 to 0.95. All are on the settings page, under Hands-free, and used straight away. Raising either time asks for an approval first. Which device is your car is kept with what Nova knows of the phone, not here. [An Android phone](install/phone.md#hands-free) has the rest.

## What Nova spends is shown in pounds

Nova counts what each request to Claude costs in dollars, at the prices on the settings page under Claude, and shows it in pounds at "Pounds per dollar, for what Claude costs". The daily alert, "Daily spending alert, in pounds", is in pounds too.

There is no setting for another currency in 1.0.0. To count in one, set "Pounds per dollar" to that currency's rate (1 for dollars), set the daily alert in it, and read "pounds" as that currency. Changing the rate changes the figure shown for past days too. Decision [0050](decisions/0050-what-nova-spends.md) has the reasons.

The units Nova speaks in are British for everyone, with distances the one choice: see [What it can do](what-it-can-do.md#good-to-know).

## Good to know

- **Signing in to Spotify without the page.** If the settings page cannot be used, the sign-in can be done on the brain itself. As root, `cd /home/nova/nova && runuser -u nova -- venv/bin/python -m voice_assistant.spotify_controller` prints an address to open, and asks for the address Spotify sends the browser to.
- **A key saved by hand** is one line in `.env`, `NAME=value`, used once Nova restarts. It is easier on the page. The names are the `KEYS` list in `voice_assistant/settings_page.py`, and a satellite's password for its brain is `NOVA_BACKEND_TOKEN`.
