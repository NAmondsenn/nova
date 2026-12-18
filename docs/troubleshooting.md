# Troubleshooting

By symptom. Nova is in two parts (see [0006](decisions/0006-the-pi-as-a-satellite.md)): each **satellite** - the Pi - hears the wake word and plays what it's sent, and the **brain** - the `nova` container on PVE2 - hears what's said, works out the answer, speaks it and rings the timers and alarms. Each section says which to look on.

On the brain, the commands below are run from its clone, `/home/nova/nova`. Anything which reads or writes Nova's settings, keys or data is run as the brain's user, with `runuser -u nova -- ` in front, and its files are edited that way too, e.g. `runuser -u nova -- nano /home/nova/.config/nova/.env` - root's own folders are never looked in. Only `systemctl`, `journalctl` and `tailscale` are root's. On a satellite, everything is run as its own user.

The places to look first are the brain's log, which says what Nova heard and decided at each step, and the satellite's, which says what it heard of the wake word and whether it can reach the brain:

```bash
journalctl -u nova-backend -n 100                 # on the brain, as root
```
```bash
journalctl --user-unit voice-assistant -n 100     # on the satellite
```

The brain's log is also kept in `~/.local/share/nova/logs/backend.log` (`runuser -u nova -- tail -n 100 /home/nova/.local/share/nova/logs/backend.log`), and the satellite's in its own `~/.local/share/nova/logs/smart_assistant.log`. On the satellite, the sound cards it can see are:

```bash
aplay -l && arecord -l
```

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

If something isn't working, [docs/troubleshooting.md](troubleshooting.md) goes through it by symptom.

## Nova says it can't reach its server

The satellite says "Sorry, I can't reach Nova right now" when it can't reach the brain - for the wake word, or when the brain goes part way through a request. Until it can, it still rings the timers and alarms from its own copy, and the wake word stops them.

- **The satellite's log says `Can't connect to the brain at nova (...)`** - check the brain is running (`systemctl status nova-backend`, on the brain, as root), that Tailscale passes port 10400 on to it (`tailscale serve status`, on the brain, as root - see the README for the `tailscale serve` command), and the brain's address in the satellite's `~/.config/nova/config.yaml` (`backend.address`, `nova:10400`).
- **The brain's log says `Refused a satellite: No satellite called ...`** - the brain doesn't know it. It's known by the satellite's machine's name, unless `backend.satellite` in the satellite's settings gives another: add it by that name on the settings page, under Satellites (or on the brain, `runuser -u nova -- venv/bin/python backend.py add-satellite NAME`). Then, on the satellite, run `bash setup.sh --new-password` from its clone and type in the password it was given - it saves it and restarts the satellite.
- **The brain's log says the satellite `hung up part way through the handshake`** - most likely its password isn't the one the brain has for it. Give it a new one on the settings page, under Satellites > New password, then run `bash setup.sh --new-password` on the satellite and type it in. Don't use `remove-satellite` and then `add-satellite` for this: removing it moves its timers, alarms and routines to the default satellite, and empties its copy if it's connected, and adding it again doesn't bring them back.
- **A satellite is turned away after New password** - that's expected until it has the new one: the brain lets it go as the password changes, and its log says it `hung up part way through the handshake` from then on. Run `bash setup.sh --new-password` on it, as above. If it's still turned away, the password was cut short or mistyped as it was copied - `setup.sh` refuses one which is too short or has anything in it the page's passwords never have, but can't tell one wrong letter. Press New password again and type in the one it shows. On a Pi whose clone is from before `--new-password`, update it first (`bash update.sh`), or put the password after `NOVA_BACKEND_TOKEN=` in its `~/.config/nova/.env` and run `systemctl --user restart voice-assistant`.
- **The satellite won't start at all, and its log says it `needs its brain's address ... and its password`** - setup was left without the password. Give it one as above, with `bash setup.sh --new-password`.
- **A satellite removed on the brain** is let go straight away, and turned away from then on - Remove on the settings page, or `remove-satellite`, is how one is shut out. Its timers, alarms and routines go to the default satellite.

## Nova doesn't make a sound

On the satellite:

- **Check the speakers are on the right input.** Edifier speakers switch input with a press of the volume knob on the right-hand speaker, and the light changes colour with each one - this one cost an evening.
- **Check `/etc/asound.conf` names cards which exist.** It names the speaker card (`hw:CARD=...`), and if that speaker is swapped for another, nothing plays through the shared output any more. Compare the `CARD=` names with `aplay -l`, fix them, and restart the satellite. This happened when a HyperX speaker (`Sound`) was replaced by a USB-C adapter (`Audio`).
- **Play something directly**, to rule Nova out:

  ```bash
  aplay -D default sounds/listening.wav
  ```

## Nova's voice or the music crackles

On the satellite, which plays everything:

- **Look for `The speaker ran dry` in its log** - each time the speaker wasn't given audio quickly enough, counted and mentioned at most once a minute. If it keeps appearing, raise `OUTPUT_LATENCY` in `voice_assistant/speaker.py` by 0.02 (one of the shared output's 21ms periods) - stopping takes that much longer.
- **An `/etc/asound.conf` without `period_size` in it** is from before the short bursts, and works in 125ms ones - `update.sh` says so. Run `bash setup.sh` and let it write the file again, then restart the satellite and raspotify.
- `The microphone overflowed` is the same thing the other way round - some of what was said was lost.

## Nova doesn't hear me

- **Is the wake word being heard at all?** Look for `Wake word detected` in the satellite's log. If it never appears, raise your voice or lower "How sure Nova must be it heard its wake word" on the settings page, under Listening - the brain sends that to each satellite, so it isn't set in the satellite's own file.
- **Was the microphone unplugged?** The satellite reopens it by itself - its log says `No audio from the microphone ... reopening it`, then `Microphone working again` - trying again every few seconds at first, then every 30. If it never comes back, check `arecord -l` and the capture card in `/etc/asound.conf`.
- **Listening for "Hey Jarvis" instead?** Then `models/hey_nova.onnx` is missing on the satellite - its log says so at startup. See the README's "The wake word model" for making or supplying one.
- **From across the room, quietly** - "Hey Nova" may still be heard, then nothing (`No speech within 3.0s`, in the brain's log), or the wrong words. A small USB microphone only picks up so much; closer, or louder, is the fix.
- **Muted?** A satellite muted from Home Assistant or the settings page doesn't hear the wake word at all, and stays muted through restarts at either end.

## Nova doesn't hear "Hey Nova" over music

On the satellite, which takes what it plays back out of what it hears:

- **Is echo cancelling on?** Its log says `Echo cancelling on` at startup, and, once music has played for 10 to 20 seconds, `Echo cancelling: what's played is heard ...ms later`. Until that second line, the music isn't being taken out yet. Without the first, speexdsp is missing (`apt install libspeexdsp1`) or `audio.echo_cancellation` is off in its settings.
- **It only takes out what Nova plays itself** - Navidrome, its voice and timers. Spotify plays through raspotify, which Nova doesn't hear, so it can't be taken out.
- **It takes the music down, not away** - about 5 to 14dB on the Pi, more the longer it plays. Loud music right next to the microphone can still drown you out; turning it down a little helps a lot.

## Nova ignores me while something is playing

While a media player which Home Assistant puts in the satellite's room is playing - a video on the PC, say - the wake word has to be surer, and Claude is told, so it can tell speech from what's playing from a request for Nova. Nova's own music doesn't count.

- **The brain's log says `Taken as speech from what's playing, so ignored`** - Claude took what it heard for speech from what's playing, and Nova said and did nothing. It only answers a clear command or question for a voice assistant then. Say it again as one, or pause what's playing. Stop, pause, volume, timers and the other everyday commands don't go to Claude, so they aren't ignored this way.
- **The brain's log says `Something's playing in the ... satellite's room (...)`** and later `Nothing's playing ... now` - the names in brackets are the media players Home Assistant says are playing there, which may be one you didn't expect, such as a browser tab left on. Paused, idle and off players don't count.
- **Hard to wake while it plays** - the wake word then needs the higher of two settings on the settings page, under Listening: "How sure Nova must be it heard its wake word", and the same "while something's playing in the room". Lowering the second makes Nova easier to wake then, but lets more of what's playing wake it too.

## Nova cuts me off, or keeps listening

The brain decides when you've stopped, so these are its settings, in its `~/.config/nova/config.yaml`:

- **Cut off mid-sentence** - raise `thresholds.silence_duration`, or lower `thresholds.vad_threshold`.
- **Keeps listening after I've finished** - usually because something in the room sounds like speech, such as a TV. Raise `thresholds.vad_threshold`.
- The brain's log shows `Speech detected` and `Silence detected after ...s` for each recording, and its `latency.jsonl`, in `~/.local/share/nova/logs`, has the timings. Whatever happens, the satellite stops sending after the longest a request may be: `thresholds.recording_timeout`, Longest request on the settings page, 15 seconds unless changed, from 5 to 30. A satellite never sends more than 30 seconds, and one not yet updated stops at 10.

## Nova mishears, or answers something nobody said

- **The brain's log shows what was heard**, as `Transcription complete (...): '...'`. The known slips are allowed for - a lone "stop" heard as "soap", "sop" or "so" still stops things, and "skip" heard as "scap" still skips.
- **A lone word, such as "Pause.", ignored** - Nemotron often hears nothing in one, so the brain asks its second model, Parakeet, logged as `Heard nothing, so asked the second model: '...'`. If the brain's log says at startup `The second speech model couldn't be loaded`, it's missing from `models/`: run `update.sh` on the brain to download it. Until then, such words are heard again more slowly, and some are missed.
- **The wake word taken for the request** (30 Nov) - speech found while the wake word was still being said, so Nemotron heard only "Nova" and Parakeet's "Norfolk" went to Claude. Now, when Nemotron hears only the wake word (or "Novo", or with "um"), the second model's words are kept only with the wake word in front, and otherwise the recording is heard again, which is what finds "Nova, pause." heard as "Nova."; only the wake word there too is "Sorry, I didn't catch that." After Nemotron's nothing, the second model's "Noble", "Novo", "over" or the wake word with filler is nothing from it, and heard again. "Noble was fine." is still a request: words besides the wake word may be his.
- **Words found in noise** - the obvious ones ("Thank you.", "Thanks for watching") are thrown away, logged as `Ignoring '...'`. If a false wake word is the cause, raise "How sure Nova must be it heard its wake word" on the settings page, under Listening - the brain sends that to each satellite.

## Music doesn't play

The brain plays Navidrome's music to the satellite, and drives Spotify, so these are all on the brain unless they say otherwise:

- **"Music needs a music player, which isn't set up."**, or **"Music needs Navidrome, which isn't set up."** (or Spotify) - no player is chosen, or the one chosen is missing something; the rest of the sentence says what, and where it goes on the settings page. If Nova says it couldn't set up the player, the brain's log says why, near the top.
- **"I can't reach Navidrome right now"** - check Navidrome is running, and that its address in the brain's `~/.config/nova/config.yaml` opens from the brain: `curl -I http://navidrome.local:4533`.
- **"Navidrome didn't accept my password"** - check `NAVIDROME_PASSWORD` in the brain's `~/.config/nova/.env` against the Navidrome user named in `navidrome.username`.
- **A song is skipped straight away** - the brain's log says `Couldn't play '...'` with ffmpeg's reason. Usually a file Navidrome can't convert to MP3; check its transcoding settings.
- **"Spotify needs signing in again. That's done on the settings page, under Music."** - sign in again on the settings page, under Music - or, without the page, on the brain: `runuser -u nova -- venv/bin/python -m voice_assistant.spotify_controller`.
- **"I can't find the ... speaker"** - raspotify, on the satellite, isn't running or isn't signed in (see the README's "Spotify on a satellite"), or its name doesn't match `spotify.device_name` in the satellite's settings, which must be the same as raspotify's `LIBRESPOT_NAME`. Check `systemctl status raspotify` on the satellite. It's restarted every night anyway (`raspotify-restart.timer`), since its connection can drop silently.

## A song won't play in the Wrapped

The Wrapped's songs are clips of 30 seconds which the brain gets from Navidrome and passes on to the page, so the page never has Navidrome's address or password. They play on the phone or computer showing the page, never through a satellite. A card whose clip can't be had is silent and the story goes on, with no song named at the foot. A clip which stalls without failing is silent too, but leaves the last song named at the foot for a few seconds, until another song starts or the clip fails after all. The brain's log only ever has the kind of an error, never a song's name.

- **No sound button, and no sound at all** - none of that Wrapped's top songs has an id from Navidrome. A Wrapped made before 0.9.9 hasn't until Nova fills it in: it finds each song in Navidrome by its title and artist, once, at its next look (as it starts, and every hour), and its log says `Filled in the Wrapped <key>, finding N pictures`. While Navidrome can't be asked it says `Couldn't fill in the Wrapped <key> yet (` and the name of the error `)`, and tries again at the next look. `(PermissionError)` or `(FileNotFoundError)` means a file in the `wrapped` folder of the brain's data folder can't be read or written. `(OSError)` means that Wrapped's pictures aren't numbered 0, 1, 2 and so on, each once (a gap or a twin: see check 230 of the release checklist), and it is never filled in until they are; or, rarely, that the disk is full. Don't renumber pictures by hand, as the Wrapped names them by number. Nothing is filled in while "Make a Wrapped of your listening" is off on the settings page.
- **The sound button is there, but no card has a sound** - Navidrome isn't set up, or can't be reached from the brain: see "Music doesn't play" (`navidrome.url`, `navidrome.username` and `NAVIDROME_PASSWORD`, and `curl -I` on its address from the brain). When it can't be reached or answers an error, the log says `Settings page: a Wrapped's clip couldn't be had from Navidrome (` and the kind of error `)`. When it isn't set up the log says nothing, and every clip is answered as not found.
- **One card is silent and the others play** - the song isn't in Navidrome any more, as it was taken out of the library after the Wrapped was made, so there is nothing to play for that card. Or the song is an MP3 whose bitrate Navidrome doesn't know (none given, or 0; Navidrome's own page shows a song's bitrate): it plays no clip, by design. Navidrome sends an MP3 as it is stored, from its start, if it is asked for its own rate or more. So Nova asks for a little less, which has Navidrome convert it and start a third of the way in, except for an MP3 of 64 kbit/s or under, which is asked for at its own rate and plays from its start, cut at 30 seconds' worth. Without the rate Nova can't tell which of the two to do, nor cut the clip to 30 seconds by its size, so the song could be sent from its start for far more than 30 seconds. Neither is logged, as neither is a fault.
- **Silent until the first tap, or after muting** - by design. A phone allows no sound before a tap, and the sound button's mute is kept on that device. A story which is paused is silent too, and so is one in a tab or app which isn't showing.

## Find music shows no songs

On the brain. Find music is on the Music view in Home Assistant and under Music on the settings page ([decision 0048](decisions/0048-music-search-in-home-assistant.md)). Its log says `Searched, N songs` (`Searched, 1 song` for one), or `Searched, no songs: ` and the problem, with the words searched (`Searched for '...'`) only when "log transcripts" is on.

- **"Downloading music needs SoulSync, which isn't set up. Add its address on the settings page, under Music, and its key under Keys."** - `soulsync.url` or `SOULSYNC_API_KEY` is missing, as for a voice download: see "Music doesn't download" below.
- **"Nova can't reach SoulSync right now.", or "SoulSync didn't accept Nova's key..."** - as the same lines there. Searching only reads, so a key which can't search is wrong or deleted.
- **"SoulSync couldn't search."** - SoulSync answered with an error and no reason, or something unforeseen went wrong in the search, when the brain's log has the line `Searching for music failed` with the traceback. Search again; if it keeps happening, SoulSync's own log says why.
- **"No songs found."** - SoulSync found nothing, or only clean versions, which are never listed. Try the title with "by" and the artist, which also puts Nova's best match first. A song which a search shows but a Get won't fetch is a voice request's problem, below.
- **A Get says Getting for a long time, then "Couldn't get"** - the wait is the one for voice requests, 10 minutes for a song (the "Minutes to wait for a song to download" setting under Music). Nothing is spoken: the note, or the reason, goes to the phone through ntfy, so with no `ntfy.phone` topic it is only on the row.
- **A clean copy was shown, or came down** - a song Deezer hasn't marked and whose title has no clean word can look explicit until it lands. 0044's check after landing swaps it as for voice. If Deezer couldn't be reached in 5 seconds, only the words rule was used for that search.
- **No covers** - they come from Deezer's picture hosts through the brain. A cover which can't be fetched is left as a tile and the row is unaffected.

## Music doesn't download

On the brain, which asks SoulSync for every satellite - see the README's "Fetching music by voice". Its log says each thing said about a download (`For the ... satellite: ...`), and a failed request to SoulSync only as the kind of error, never with its key or address.

- **"Downloading music needs SoulSync, which isn't set up. Add its address on the settings page, under Music, and its key under Keys."** - `soulsync.url` or `SOULSYNC_API_KEY` is missing. The address is used straight away, but a key saved under Keys is used once Nova restarts. Until both are there, "play" something Navidrome hasn't got says it couldn't find it, without offering a download.
- **"I couldn't download X. SoulSync didn't accept my key. Check it on the settings page, under Keys."** - the key is wrong or has been deleted, or it only reads: make one with admin scope in SoulSync's settings, put it under Keys and restart Nova.
- **"... I can't reach SoulSync right now."** - check SoulSync is running and its address opens from the brain: `curl -I http://soulsync.local:8008`. A request which can't be answered for a poll or two once it's under way is only logged, and the watch carries on to its time limit.
- **"... SoulSync's MCP server is off, so it can't download albums. Turn it on in SoulSync's settings."** - albums go through SoulSync's MCP tools, which only answer with "Answer MCP requests at /mcp" switched on there. Songs don't need it: they go through its API's search and wishlist.
- **"... SoulSync couldn't find it."** - nothing SoulSync found is the song or album as asked for. Say the title, and the artist, as they are on the release. Neither is ever taken in a clean version, nor in a live, remix or (for a song) demo, unplugged or mix one unless you named it, and a song's album counts too, so one from a live album is live. One by another artist isn't taken at all, bar a song with exactly the title asked for by an artist spelt closely like the one heard, as speech to text can hear Gunna as "Gunner". **"... SoulSync said: ..."** is SoulSync's own reason.
- **"... SoulSync says it already has every song, or is already getting them."** - for an album: SoulSync queued nothing, since each track is already in its library or on its wishlist, yet Navidrome had none of it, or only a clean version. Look in SoulSync, and scan Navidrome's library.
- **"I couldn't download X." with no reason, or "Only N of the M songs of X came down."** - it hadn't all appeared in Navidrome by the time limit (10 minutes for a song, 30 for an album - the "Minutes to wait" settings on the settings page, under Music, used at the next check). SoulSync may carry on, so look again later: whatever lands after that is simply in Navidrome. Raise the limit if it's usually slower. Songs and albums both go on SoulSync's wishlist, which downloads them and files them into Navidrome's folder, so look there, and in SoulSync's log, for what became of one. A song is named from "requested" on as SoulSync found it, so "endless by Gunna requested." for "download Endless by Gunner" says what it went for.
- **The log says `Navidrome refused to scan: the user Nova signs in as needs to be an admin for that`** - Navidrome only lets an administrator ask for a scan. Nothing is lost: Nova carries on waiting, and Navidrome's own file watcher finds new files by itself. Nova asks for one scan only, shortly before time runs out. Make Nova's Navidrome user an administrator if you want that one to count.
- **"Okay" to "Want me to download it?" did nothing, or only asked again** - only a plain yes said straight back is one ("yes", "go ahead", "do it"). After a pause longer than the follow-up window, or for something else said first, say "download X" instead.
- **The outcome came as a message on the phone, not said** - that satellite wasn't connected, or couldn't say it, when it was known: the log says `A download message wasn't said`, or `A download message couldn't be said` if saying it failed. With no `ntfy.phone` topic it's only logged, as `A download message had nowhere to go`, and one which couldn't be sent to the phone as `A download message couldn't be sent to the phone`.
- **A download waiting when the brain restarted** is forgotten and logged (`Forgot 1 download still waiting`). SoulSync carries on, so look in Navidrome, or ask again: Nova says "You already have X." if it's there.

## Clean songs aren't swapped

Nova compares a song with Deezer's releases (and listens to it where that says nothing) and swaps a clean one for an explicit one itself, on the brain - see the README's "Clean songs, kept out of the library". The settings page's Clean songs block, under Music, lists what it found. Its log says each step of a swap.

Since decision 0044 a clean copy is never put back: when no explicit copy comes, your original and every copy the tries brought stay in `.nova-held` and the song is under **Left out** with the reason. **Put back** on a Left out song returns the original on your word that it is explicit (if a file sits at its path, nothing moves and the page says so), and a check asks again for it after 30 days.

- **A song is on the page's "Couldn't swap" or "Left out" list** - the reason is beside it. Under "Couldn't swap" nothing moved, or a copy which couldn't be moved is still in the library, and a check takes it out later. Under "Left out" the original and every copy the tries brought are in `.nova-held`, and no clean copy is in the library: press **Put back** on the song to have your original back on your word that it is explicit. Nothing is lost. The reasons:
  - **"no music folder is set"**, **"the music folder doesn't exist"**, **"the music folder isn't a folder"**, **"Nova can't write to the music folder"** - "Music folder" on the settings page, under Music, is empty or isn't where the brain sees Navidrome's music (`/mnt/music` by default), or the brain's user can't write there. Check the container has the share (the README's set-up) and the folder's owner. "Nova can't write to the music folder" with the folder's owner right is the brain's service: one installed before the share was added, or from before this release, keeps the music folder read-only. Run `bash setup.sh --brain` again as root and restart `nova-backend`. A music folder other than `/mnt/music` needs its own `ReadWritePaths=` line, added with `systemctl edit nova-backend` (the README's set-up, step 2).
  - **".nova-held in the music folder is a link, and Nova won't write through it"**, **".nova-held in the music folder isn't a folder"**, **"Nova can't write to .nova-held in the music folder"** - something other than a plain, writable folder is called `.nova-held` there. Nova won't write through a link. Put it right by hand.
  - **"SoulSync admin profile isn't set up"**, **"SoulSync isn't set up"**, **"Navidrome isn't set up"** - the profile under Music (its name), SOULSYNC_ADMIN_PASSWORD under Keys, SoulSync's address or Navidrome's is missing. Nothing was moved.
  - **"SoulSync didn't accept Nova's admin profile. Check the SoulSync admin password on the settings page, under Keys."** - the profile's name or password is wrong. Check the name on the page against the profile in SoulSync, and put the password under Keys again. A key saved under Keys is used once Nova restarts. If both are right and SoulSync's reverse-proxy mode (`security.trust_reverse_proxy`) is on, see the next item.
  - **"SoulSync didn't let Nova's admin profile remove a song, so it needs admin rights."** - the profile isn't an admin one in SoulSync's own Settings. It's also what a signed-in profile gets with SoulSync's reverse-proxy mode (`security.trust_reverse_proxy`) turned on: SoulSync then marks its session cookie secure-only, and Nova won't send it back over `http://`. Make SoulSync's address on the settings page `https://`.
  - **"SoulSync couldn't forget the song's old copy."**, or SoulSync's own sentence - the row for the file was still there after it was removed, or SoulSync refused. Look for the song in SoulSync's library. **"Nova couldn't tell SoulSync which file it was."** - the file's path wasn't one inside the music folder.
  - **"Navidrome still lists it"** - Navidrome hadn't dropped the song 2 minutes after the file was set aside and a scan asked for. Check Navidrome's scanner is running and that its library is the music folder. The song is left out with its original in `.nova-held`; nothing was forgotten or asked for.
  - **"Navidrome couldn't be asked"** - Navidrome couldn't be reached, or answered with an error, just before SoulSync was to be asked for the song again: see "Music doesn't play". Nothing was requested and the song is left out with its original in `.nova-held`; SoulSync had already forgotten the old copy's row, and the check asks again after 30 days.
  - **"Couldn't ask Navidrome for the song's file: ..."** - Navidrome couldn't be reached, or answered with an error, as the swap began: see "Music doesn't play". Nothing was moved.
  - **"SoulSync didn't bring another copy in time"** - SoulSync found nothing, or nothing landed within the time for a song (10 minutes, "Minutes to wait for a song to download"). The request comes off SoulSync's wishlist, and the song is left out: your original and every copy an earlier try brought stay in `.nova-held`, and no clean copy goes back. When earlier tries brought only clean copies, the reason says so ("2 copies came down clean, and SoulSync didn't bring another copy in time"). The check asks again after 30 days. If it ends "set aside, but where wasn't saved - look in the holding folder (.nova-held)", Nova stopped between moving a copy and saving where it went: look in the holding folder for it. A copy which couldn't be moved at all stays in the library, listed under "Couldn't swap" with why, and your original is in `.nova-held`.
  - **"SoulSync couldn't find it."**, **"Nova can't reach SoulSync right now."**, **"SoulSync didn't accept Nova's key. Check it on the settings page, under Keys."** - as for a download, above. The song is left out with its original in `.nova-held`.
  - **"couldn't check the copy SoulSync brought: ..."** - the new copy couldn't be judged, e.g. Deezer didn't answer and the listening failed. It is set aside in `.nova-held` too, as no copy is kept which isn't judged explicit, and the song is left out with its original held. The check asks again after 30 days.
  - **"Nova couldn't save the swap's progress"** - the data folder isn't writable, so nothing is moved. Or `clean_songs.json` in it couldn't be read as Nova started (the log says `Couldn't read ... clean_songs.json`): it may say where songs are held, so Nova never writes over it. Put its owner or permissions right and restart Nova. If it comes as a try's new copies were about to be set aside, nothing new is moved, and the original stays in `.nova-held`. **"set aside, but where wasn't saved - look in the holding folder (.nova-held)"** - Nova stopped as a file moved: find the song there and put it back by hand. **"something went wrong part way, so Nova carries it on later"** - the log has the error, and the swap carries on at Nova's next start.
- **A song is on "Left out"** - no explicit copy came: every try (the default is the first fetch and two more) came down clean or unsure, or the last didn't land in time, or a step failed once your original was set aside. The original and every copy the tries brought are in `.nova-held`, and no clean copy is in the library. The check asks again after 30 days. **Put back** returns your original to the library on your word that it is explicit, and no check takes it out again unless the file changes. Raise "Tries to swap a clean song" on the page, or get the explicit one by hand in SoulSync.
- **A song is on "Unsure"** - Nova heard between 15% and 35% of its swears (and the comparison with Deezer said nothing), so it couldn't tell whether it's clean. Doubt counts as clean (decision 0044), so the library check swaps it as it would a clean song, and the entry comes off Unsure once the swap ends: Clean and swapped for an explicit copy, or Left out. A song on Unsure stays in the library only until that swap, which a check does at once. A new copy a swap brought which was unsure is set aside in `.nova-held`, never kept.
- **"Check the library" is paused, "Paused: ..." in place of the progress** - Navidrome couldn't be reached (10 tries, a minute apart). The songs still to hear are kept: **Carry on** (the same button) goes on from there, and a restart does too. **Stop** drops the paused check, after asking, and the next starts from the beginning.
- **A check ended early, with a sentence below the progress line** - it says why, and the songs heard so far are listed.
- **Songs aren't heard at all** - the log says why for each: no lyrics (Navidrome and LRCLIB had none), ffmpeg or the listening worker failed, or Navidrome couldn't be reached. Listening needs the Nemotron model Nova hears with, about 1 GB of memory while it runs, and runs on the processor: about 35 seconds a song, so a first check takes hours. That isn't a fault.
- **The nightly check didn't run** - it starts at "Nightly library check at" (default 05:30), under Music on the settings page, or at a look within the hour after it, and only while "Check the library every night" is on. Nova's log says why for that night: "Nova started after the night's library check was due, so the next is tomorrow night's" (Nova was off, or restarted, at its time), "The night's library check, at 13:00, is over an hour gone, so the next is tomorrow night's" (its time was moved to one already gone, as 23:00 set to 13:00 at 14:00), or "The night's library check: " and what Check the library would have said, e.g. "The library check is already running." or "Navidrome isn't set up, so the library can't be checked.". With the switch off, nothing is logged. A night missed isn't made up: the next is the following night's.
- **No weekly note came** - it goes on "Weekly note on" at "Weekly note at" (default Monday 09:30), while "Send a weekly note" is on, and only when something went on a list since the last note. Nova's log says which: "Nothing went on the clean songs lists this week, so no note was sent", "The week's clean songs note has no phone topic to go to, so none is sent this week" (set "Topic for sending things to your phone" on the settings page), "The week's clean songs note waits for the night to end" (quiet hours; it goes when they end), or "The week's clean songs note couldn't be sent, so none goes this week" (ntfy refused it; with the error's name in brackets after "sent" if ntfy couldn't be reached), and it isn't tried again before the next week's. One due while Nova was off goes once it's on again. Moving the day or time after a note went sends no second for that week.
- **The holding folder keeps growing** - Nova never deletes. "Holding folder: N files waiting for you to empty" on the page counts what's in `.nova-held` in the music folder. Empty it by hand when you've no use for the copies. Navidrome ignores it (a blank `.ndignore` is in it).

## The lights don't work

On the brain, which talks to Home Assistant for every satellite:

- **"That needs Home Assistant, which isn't set up."** - `home_assistant.url` isn't set in the brain's `~/.config/nova/config.yaml`, or `HA_TOKEN` isn't in its `~/.config/nova/.env`. Its log says which at startup.
- **"I can't reach Home Assistant right now"** - check it's running and its address opens from the brain. With no network at all, it's said straight away.
- **"Home Assistant didn't accept my token"** - the token has been deleted or mistyped. Make a new one for Nova's Home Assistant user.
- **"Sorry, I am not aware of any area called ..."** - that's Home Assistant's own answer. Check the light is exposed to Assist (Settings > Voice assistants > Expose), and what it and its area are called there.
- **"The lights" means the wrong room** - each satellite's lights are those of the area its device is in, in Home Assistant. Check the satellite's Nova device is in the right one.
### A switch, media player, script or scene doesn't work

Nova's own commands come first, so a request using one of their words - timer, alarm, music, volume, notifications, microphone and the like - goes to Claude, not to Assist. So does one with a word that points back ("it", "that", "the other one"), a delay ("in five minutes", "at six"), or two things joined with "and", "then" or "plus". Two things with only a comma between them do reach Assist, where what it would act on is still checked. Otherwise, the brain's log says what happened to it:

- **`Not sent to Assist, which is only given light sentences just now`** - Home Assistant's registry or Assist's sentence debugging isn't answering, so only light sentences go to Assist until both do. The log said `The wider rule is off, as ...` with the reason, and says `The wider rule is back on` once it is.
- **`Not sent to Assist, which reads it as ...`** - Assist matched nothing, or would act on something the check can't see, such as a script that isn't exposed. Check it's exposed (Settings > Voice assistants > Expose) - scripts aren't by default - and say it as it's called there.
- **`Refused a Home Assistant request ...`** or **`Refused a sensitive Home Assistant request`** - its words are for locking, unlocking or opening something, or it names, or would work, a lock, door, gate, window, valve, alarm panel, anything of Proxmox or one of the PC's HASS.Agent commands, or a script, scene or group that does - or something which acts that isn't in Home Assistant's registry. A new one is refused until the registry's next read, up to five minutes after it's added; one with no unique id - a YAML template or command_line switch, a scene with no id - is refused until it has one (`unique_id` in its YAML, or made in the UI). An old-style `group.*` can't take a unique id, so make it a group helper in the UI instead (Settings > Devices & services > Helpers > Group). The log line names the target as `not in Home Assistant's registry - give it a unique id to work it by voice` in both cases, so for one added in the last five minutes, wait for the registry's next read first. That's on purpose. A question about one, such as "is the garage door open?", goes to Claude instead.
- **`Can't see what ... does`** (or `do`, for several scripts in one line) - Nova couldn't read that script's contents from Home Assistant, so it isn't run; the line says why. A script written in YAML outside `scripts.yaml`, or made from a blueprint, is read over Home Assistant's WebSocket by the entity the registry has for it, so a new or renamed one is read once the registry's next read has it, within five minutes. If it says the registry wouldn't say which script is which now, or that Home Assistant wouldn't say over its WebSocket, the WebSocket didn't answer in time, and it's tried again next time.

## The calendar doesn't work

On the brain, which reads the calendars from Google itself for every satellite - not through Home Assistant. See the README's "Google Calendar".

- **"The calendar needs Google, which isn't set up."** - `GOOGLE_CLIENT_ID` or `GOOGLE_CLIENT_SECRET` isn't in the brain's `~/.config/nova/.env` (or under Keys on the settings page), or the brain hasn't restarted since. Its log says `The calendar is off until ...` at startup, and the settings page's Calendars and lists says the keys are needed.
- **"The calendar needs a Google sign-in, which isn't set up."** - Nova hasn't signed in to Google yet: sign in on the settings page, under Calendars and lists.
- **"Google needs signing in again"**, said or shown in the settings page's Calendars and lists - the sign-in was removed in your Google account, or the OAuth client was deleted or its secret made anew in Google Cloud. Sign in again on the settings page, under Calendars and lists. If the client changed, put its new id and secret under Keys first, and restart the brain. A client left in Testing rather than In production ends the sign-in after a week.
- **"I can't reach Google's calendar right now"** - the brain can't reach Google, or Google answered with an error. With no network at all, it's said straight away. The brain's log says `Couldn't read the calendar:` and the kind of failure, with no calendar's id.
- **The sign-in says Google didn't let Nova do something** - a box on Google's page was left unticked. Sign in again, with every box ticked.
- **The sign-in says Google refused it, with a code such as `redirect_uri_mismatch`** - the OAuth client in Google Cloud isn't set up as the README says: it needs to be of type Desktop app, with the Google Calendar API switched on. Fix it there, then start the sign-in again.
- **"You don't have a calendar called ..."**, or an activity is said wrongly - each calendar but your own, Google's own (holidays, birthdays) and one named by an email address (a person's own, shared with you) is an activity, by its name: "when's gym tomorrow?" needs a calendar called Gym. Switch one on or off on the settings page, under Calendars and lists - it's used from the next question, with no restart. A calendar named like one of Nova's own things - Timer, Music - is Claude's to answer, not a local command.
- **The calendar says nothing's on** - check the event shows in Google Calendar itself, on a calendar in your account's list, and that its calendar is "In what's on" on the settings page. A calendar added there turns up within five minutes. `home_assistant.calendars` isn't used any more - the brain's log says so at startup, and it can be deleted.

## A battery warning didn't come

On the brain, which watches the batteries for every satellite:

- **Nothing is watched without Home Assistant** - "Battery levels need Home Assistant" means `home_assistant.url` or `HA_TOKEN` isn't set up on the brain - see "The lights don't work" above. Its log says `Home Assistant didn't answer, so batteries aren't being watched` once while it can't be reached, and `Home Assistant answers again` when it can.
- **Nova says it can't reach Home Assistant, but it's running** - batteries need an administrator's `HA_TOKEN`, as Home Assistant only answers templates for one. The brain's log says `Home Assistant won't tell Nova what's in which room`. Make Nova's user an administrator.
- **The device isn't there** - ask "battery levels". A device is only found if Home Assistant has a battery sensor for it which reads in percent, and it isn't unavailable.
- **It's only on the phone, or only said out loud** - a warning is said out loud only while you're home (Home Assistant's person) and outside `ntfy.quiet_from` to `ntfy.quiet_until`; otherwise it goes to `ntfy.phone`. The phone's own warning isn't sent to itself. With no ntfy, or a failed send, it's said instead - and held until the quiet hours end if it came in them, then said only if it's still true.
- **The device's warnings are off** - on the settings page's Batteries section, each device has a "Warn me" switch. Turned off, it warns about nothing, though "battery levels" still tells its level.
- **It wasn't sent to the phone** - each device also has "Send to my phone". It's off for the phone itself, which warns you on its own, and on for everything else. The settings page also has one switch for whether a warning that was said out loud is sent as well.
- **A mark already warned** - each mark warns once as the level falls. It starts again once the device has charged, or its level is 10 points above its highest mark. What has warned is kept in `batteries.json` in the brain's `~/.local/share/nova`.
- **Nothing is said out loud** - the default satellite (the first added, unless another is made the default on the settings page) has to be connected. The brain's log says `A battery warning wasn't said, as the default satellite isn't connected`.

## A timer or alarm didn't go off

- The brain keeps them, in `timers.json` and `alarms.json` in its `~/.local/share/nova`, and rings each on the satellite it was set from. Anything which came due while the brain was off is announced late, as "While I was off: ...", once its satellite is back - unless the satellite rang it itself meanwhile. It's kept in `timers.json` until then, however often the brain restarts, and said only once - though anything over an hour old as the brain starts is dropped.
- **While the brain can't be reached**, the satellite rings them from its copy (`alarm_copy.json` in its own `~/.local/share/nova`), which the brain sends it whenever anything changes, and every hour. A timer or alarm still ringing on the satellite when the brain is back carries on ringing from the brain, even if the brain went while it rang. The satellite rings it until the brain says it has it, so for a moment both may ring it. If the brain goes once more while it rings, the satellite rings it again - but only within ten minutes of when the brain began ringing it. After that, a brain which restarted says it once it's back, as "While I was off: ...". One which stayed up and only lost touch with the satellite lets it ring out, and keeps it for when you ask what you missed. A satellite which restarts while ringing one from its copy carries on ringing it. One dismissed on the satellite meanwhile isn't rung again. The satellite's log says `Ringing ... from the satellite's copy`.
- Nothing goes off on the brain until its clock has been set from the internet, so a brain with no network at boot holds them until it has - its log says `System clock not set yet, holding timers`.

## Claude's replies fail

On the brain. The failure is said out loud: "took too long" (a slow connection), "can't reach the internet", an API key problem (check the brain's `~/.config/nova/.env`), or "Claude is asking me to slow down" (wait a minute). The everyday commands are handled without Claude, and timers, alarms, Nova's own volume and the time keep working while the internet is down - as long as the satellite can reach the brain. With no network at all, the brain knows straight away from its routing table, and says so rather than waiting out its timeouts.

## The weather doesn't work

The weather is Home Assistant's own - Met's forecast, for its home location - so it needs Home Assistant set up on the brain (`home_assistant.url`, and `HA_TOKEN` in its `.env`). Without it, Nova says "The weather needs Home Assistant, which isn't set up." and where it's set up on the settings page.

- **"Home Assistant doesn't have a weather forecast."** It has no weather entity. Add the Met.no integration in Home Assistant (Settings > Devices & services), which forecasts for the home location set in Settings > System > General.
- **"Home Assistant's forecast isn't available right now."** The weather entity is unavailable - most often because Home Assistant can't reach Met, so check its internet. Home Assistant's log says why.
- **"That's Home Assistant's forecast from 5 hours ago."** Home Assistant last heard from Met over three hours ago. Its log says why it hasn't since.
- **The forecast is for somewhere else.** With more than one weather entity, Nova uses the first by entity id until you choose one: choose it on the settings page, under Calendars and lists ("Weather from").
- **The log warns `'weather.location' is no longer used`.** The weather no longer needs a place in Nova's settings: delete it from the brain's `~/.config/nova/config.yaml` - and the `weather:` line above it, though a `weather:` left on its own is only warned about too.

## The settings page at NPM's address doesn't open

See the README's "At an address of your own, through Nginx Proxy Manager". On the brain, the log says why a request was turned away (`journalctl -u nova-backend | grep "Settings page"`).

- **"Set a page password at the page's Tailscale address first."** No page password is set yet. Open the page at its tailnet address and set one under Keys, Page password (for the public address), then reload the NPM address.
- **"Too many wrong passwords - try again in a minute."** That device got the password wrong 5 times in a row, or the whole network 30 times in a minute, so tries are refused for a minute. If it says this on a device which hasn't been getting it wrong, and on every device at once, NPM may not be passing on `X-Real-IP` - it does by default, unless the proxy host's custom configuration takes it out - and every device is counted as NPM itself, sharing one count. Anything else that reaches the brain from NPM's address - the machine NPM runs on, or another container sharing its address - is answered as NPM, and can say it's any device it likes: it still needs the password, and the 30 a minute still hold, but it could make another device wait. So keep `proxy_from` to NPM's address alone. A forgotten password is replaced at the tailnet address.
- **A bare 403 from the brain's port**, and the brain's log says `Settings page: turned away ..., which isn't NPM's` - the request didn't come from an address in `settings_page.proxy_from`. Put NPM's address there, as the brain sees it, in the brain's `~/.config/nova/config.yaml`, and restart Nova. Anything else on the network is meant to get this. A device which keeps trying is logged once a minute at most, with how many more there were since the last time.
- **NPM says 502 Bad Gateway** - the brain isn't listening on that port: `settings_page.proxy_port` isn't set, `proxy_from` is empty (the log warns so at startup), or Nova hasn't restarted since they were set. Check NPM forwards to the brain's address and that port, with scheme `http`.
- **The login form keeps coming back** - the login ended: 30 days after it was made, Log out everywhere on any device, or a new page password. Log in again. A browser which blocks cookies can't stay logged in, and the page has to be opened over `https://`, as the login's cookie is only ever sent that way.

## Nova won't start after a settings change

The log of whichever it was - the brain or the satellite - ends with what's wrong and where, e.g. `'thresholds.silence_duraton' isn't a setting. Did you mean 'silence_duration'?`. Fix it in that one's `~/.config/nova/config.yaml` and restart it. A file from before the brain heard for the satellites may still have `speech_to_text`, `moonshine` or `whisper` sections - they're no longer used, and only warned about, so they can be deleted. So is a setting Nova no longer has, such as `weather.location`, with where it's set now.

## Nova restarted by itself

Both have a watchdog: if one stops getting on for two and a half minutes - stuck on something which should have timed out - it stops telling systemd it's well, and systemd restarts it within a minute after that (so three and a half minutes at most), rather than leaving it deaf. The log says `The main loop hasn't moved for ...s` just before, and systemd `Watchdog timeout` - or only the second, if the whole of it froze. Whatever it was doing then is the thing to look at.

- **On the brain**, that's most often one satellite's request, stuck part way - the lines before show how far it got. Most waits there give up by themselves instead: a recording Nemotron `hadn't finished` is said as "Sorry, something went wrong there. Try again.", and a satellite which `never said a ... sound had finished` has that sound stopped and logged, with nothing said. While the brain restarts, which takes about 20 seconds, its satellites ring from their copies, and say they can't reach it.
- **On the satellite**, it's the microphone's loop.

## It's slow

On the brain, as its user:

```bash
runuser -u nova -- venv/bin/python scripts/latency_report.py
```

That shows how long each stage takes, typically and on a bad day, so you can see which one is to blame. Each satellite's own `latency.jsonl` has the whole wait, as the user hears it: for each wake word, how long until the first of the reply reached it.
