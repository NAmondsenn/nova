# 0046: Music in Feishin on the computers

10 December 2026 · Status: In use · Asked for by the user in chat (on the PC and the Mac, music asked of Nova plays in the music app he already uses, not in Nova) · Builds on 0031 (the media controls), 0041 (the Mac app) · Release 0.9.9

**Context.** On the PC and the Mac the user listens to Navidrome in Feishin. Nova plays its own music on those satellites: the brain streams it, the satellite app plays it and shows it in Windows' media controls or the Mac's Now Playing. So two players run side by side. Ask Nova for a song while Feishin plays and both sound; press the pause key and it may pause either; what Nova plays never shows in Feishin's queue. He likes asking for music by voice and wants to keep that, but the music should land in Feishin, so the keys, the queue and what's playing live in one app.

Feishin 1.16 and later has a remote control (Settings, Window, Remote): a WebSocket on port 4333 which, after a Basic-auth `authenticate` message, takes play, pause, next, previous, shuffle and repeat (toggles), volume (0 to 100), position (seconds), `play-track`, `play-album` and `play-playlist` by the server's own id with a play type (`now` replaces the queue, `next` and `last` add to it), `queue-jump`, `clear-queue`, favourite and rating, and pushes back the state, the whole queue with the current entry, the song, playback, position, volume, shuffle and repeat as they change. It works on Windows and macOS. Its ids are Navidrome's, so Nova's library and Feishin agree on every song without translating. The PC runs Feishin 1.17.0; the Mac's version is not yet known.

**What he decided.**
- Of three ways shown (the computer's Nova app talks to Feishin on the same machine; the brain talks to Feishin over the network; keep Nova's player and only stop the two fighting), he picked the first: the Nova app on that computer drives Feishin there, and the music plays on that device only.
- Every music feature that works today must still work: playing by voice, pause, resume, skip, previous, shuffle, repeat, volume, "what's playing", adding to and taking off playlists, liking, moving music between satellites, Nova lowering or pausing the music while it listens.
- Approved as proposed: a setting per computer, "Play music in: Feishin / Nova"; music he starts himself in Feishin counts as the satellite's music; Nova opens Feishin when it is closed and never falls back to its own player; Nova turns Feishin down or pauses it while he talks to it; Nova stops putting music in the computer's media controls when Feishin plays it.
- Feishin stays paused through an open conversation (point 7), and the builder's calls marked below stand.
- A full Nova media player of its own, synced across phone, PC and Mac, is a bigger idea for later (the vault's ideas list), not this.

**Approaches.**
1. *The computer's Nova app drives Feishin on localhost* (chosen). The brain still works out what was asked; it sends the satellite "play these songs" and the satellite passes it to Feishin. Works wherever the laptop is, opens nothing on the network, and the satellite already knows whether it is the PC or the Mac and how to open an app.
2. *The brain drives Feishin over the network.* Same result, but Feishin's port must be reachable from the brain (it listens on every interface; a firewall rule and a password), and a Mac away from home may not be reachable at all.
3. *Keep Nova's player and stop the fighting* (pause Feishin when Nova plays, Nova owns the keys while its music is on). Smaller, but Nova's music never shows in Feishin, which misses why he asked.

**Decision.**

1. **A setting per computer satellite: "Play music in".** Feishin or Nova, on the settings page beside each satellite's other settings, shown only for a satellite whose hello says it is the PC or the Mac, and only while Nova's music player is Navidrome (Feishin is a Navidrome client; with Spotify nothing changes). It is kept with the satellite's other per-satellite fields on the brain and sent to the satellite in its state. A new install and every existing satellite start on Nova, so nothing changes until it is switched; his PC and Mac are switched by hand once the build is live. A change takes effect without restarting nova-backend.

2. **A Feishin player on the brain, the library unchanged.** For a satellite set to Feishin, the session's player is a Feishin player in place of Nova's own. It keeps everything the library side does today (finding songs and albums, playlists, liking, lyrics, covers, the clean checks), which talks to Navidrome and never to the player, and answers every question the rest of Nova asks of a player (play, play a playlist, pause, skip, previous, restart, repeat, shuffle, the current song, a song before or after it, now playing, the cover, volume, pausing for speech and coming back, has music, is playing, hand over, take over, close). Playing means sending Feishin the songs: what Nova would have queued, in the same order and from the same song, replaces Feishin's queue. Reading means the latest state the satellite has reported. So every caller (Claude's tools, the keys, the settings page's now playing and controls, Home Assistant's media player, the clock and displays, moves) goes on working unchanged.

3. **The satellite holds the link to Feishin.** The PC and Mac apps keep one connection to Feishin's remote on localhost while their satellite is set to Feishin, authenticate with the remote's username and password from the satellite's own `.env`, and reconnect when Feishin restarts. Commands from the brain go over the satellite link as a request with an answer (the pattern opening apps uses); Feishin's state comes back as a push whenever it changes, reduced to what the brain needs (the current song's id and title, artist, album, playing or paused, position, volume, shuffle, repeat, the queue's song ids and where in it Feishin is). Feishin's remote is never reached from the brain or the network.

4. **Music he starts himself counts.** Whatever Feishin is playing is that satellite's music, whoever started it: "pause", "skip", "what's this", "add this to my playlist", "like this", pausing for speech and moving it to another satellite all work on it. A paused Feishin is paused music for "play" or "resume" said at that satellite. For anything that looks across the room or the house for paused music (a bare "play" at another satellite, "move the music" with nothing playing) it counts only if it was playing within the last hour, so yesterday's queue left paused in Feishin is never woken from another room (builder's call, 10 December).

5. **Feishin closed: Nova opens it.** Asked to play while Feishin isn't running, the satellite opens it the way it opens any app, waits for its remote to answer, then plays. If Feishin can't be opened, its remote is off, the password is wrong or it isn't signed in, Nova says which, in one short line that says what to do. It never plays the music itself instead.

6. **Keys and media controls are Feishin's alone.** A satellite set to Feishin shows nothing of Nova's in Windows' media controls or the Mac's Now Playing and takes no media keys for music; Feishin's own media session has them. Nova's spoken replies and sounds are unchanged.

7. **Talking to Nova.** When Nova starts listening or speaking in that satellite's room, Feishin is paused (the room, as Nova's own music is held today: talking to the Pi pauses Feishin on a PC in the same room), and resumed afterwards, as Nova's own music is held today (the same hold, the same bounds, the same "you paused it yourself, so it stays paused"). Feishin's audio is not in the satellite's echo canceller's copy of what it played, so it can't be taken out of the microphone; pausing keeps it out of what Nova hears. In an open conversation, where Nova's own music plays on at a lower share, Feishin stays paused for the whole conversation and comes back when it ends (his pick, 10 December): played on quietly, its lyrics would reach speech to text through the open microphone, and turning it down would show as a real change of Feishin's volume on the page and in Home Assistant.

8. **Volume.** Nova's music volume for that satellite is Feishin's volume: asking Nova to turn the music up or down, the settings page's music slider and Home Assistant's volume all set Feishin's, and read it back from Feishin, so a change made in Feishin shows in Nova.

9. **Moving music.** Moving from a satellite set to Feishin hands over Feishin's queue, the current song and the position, and pauses Feishin, leaving its queue as it is (Feishin has no stop; clearing would wipe his queue). The brain notes that music was moved away, so the paused queue left behind isn't picked up again as paused music until Feishin plays again; moving to one sends the queue to Feishin, jumps to the song and seeks to the position. Pi to PC, PC to Mac and PC to Pi all work, as today.

10. **Nova's updates and restarts.** Feishin plays on through a satellite app update and a brain restart: there is nothing to save or resume for a Feishin satellite, and closing the session doesn't stop Feishin. When the satellite reconnects, the brain reads Feishin's state again.

**Network.** Feishin's remote listens on every interface, not only localhost, and Nova can't change that. Nova adds no firewall rules; the set-up section says to give the remote a long password and to leave it blocked when Windows or the Mac asks whether Feishin may take incoming connections, since only the Nova app on the same computer needs it (builder's call, 10 December).

**Same server, same user.** Feishin on each computer is signed in to the Navidrome server and user Nova uses, so its song ids are Nova's and a like or a playlist change made through Nova is the one Feishin shows. If a song Feishin plays isn't in Nova's library, Nova says it can't find that song rather than guessing.

**Not part of this.** A Nova media player of its own. The Pi (it has no Feishin and keeps Nova's player). Spotify. Feishin on Linux satellites. Starting Feishin at login. Any change to Feishin itself.

**Must not happen.** Two players sounding at once on a satellite set to Feishin. A media key on that satellite reaching Nova's music. Nova falling back to playing music itself on a Feishin satellite. Feishin's remote reachable from the network because of Nova, or its password in the repo, the logs or the brain. A playlist, like or lyric feature that works today stopping working.

**Left to the builder.** Message names and fields on the satellite link (beside `computer`/`computer_done`); how long to wait for Feishin to open; how Shuffle and Repeat, which Feishin only toggles, are set to a wanted state; how a long queue is sent (Feishin takes one track per `play-track`, so `now` for the first and `last` for the rest, or the album or playlist by id when the whole of one is played); how a change of the setting swaps the session's player while music plays; the settings page's wording, in its style; tests at every seam with a fake Feishin remote.

**His hands.** Turning on Remote control in Feishin on the PC and the Mac with a username and password, and putting those in each satellite's `.env` (the set-up section says how). Updating Feishin on the Mac to 1.16 or later if it is older. Switching each computer to Feishin on the page once it is live.

**Hardware.** None: Feishin decodes on the computer, so the brain no longer decodes or streams music for those satellites.

## Hand checks

The checks this was built against, each with what is on record of it. What every release repeats is in the [release checklist](../release-checklist.md), under the name given here.

- Each computer's "Play music in" row, and what it says when Feishin's password is missing: not on record.
- Music asked for by voice plays in Feishin's own queue, and Nova's player stays silent: not on record. Kept in the release checklist as M8.
- The media keys act on Feishin, and the tray's Play or pause and Next song are greyed: not on record.
- "What's playing", "skip", "pause" and "go back" for a song started in Feishin by hand: not on record.
- Adding to a playlist, taking off and liking a song playing in Feishin: not on record.
- Asking Nova something pauses Feishin and brings it back: not on record.
- A conversation keeps Feishin paused until it ends: not on record.
- Moving music between a satellite and Feishin, both ways: not on record.
- Moving a long queue: not on record.
- Feishin closed is opened by itself: not on record.
- Feishin's remote control off, or a wrong password, is said plainly: not on record.
- Music asked for just after Nova starts: not on record.
- "Skip" and "go back" while Nova is talking: not on record.
- "Turn the music down" sets Feishin's volume: not on record.
- The same on the Mac, with its media keys: not on record.
- Two computers on Feishin play only where asked: not on record.
- Switching back to Nova's own player: not on record.
- Feishin's login is in no log: not on record.
