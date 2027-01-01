# Music

This page sets Nova up to play music, from your own Navidrome server or from Spotify, and then covers the optional parts: downloading by voice, finding music on the settings page, keeping clean songs out, Feishin on a computer, listening stats and new music.

A new install has no music player. Until you choose one, asking for music gets "Music needs a music player, which isn't set up. Choose Navidrome or Spotify on the settings page, under Music."

## Before you start

- [The brain](install/brain.md) running, with [the settings page](settings-page.md) open on your phone or laptop.
- At least one satellite: a [Pi](install/pi.md), a [PC](install/pc.md) or a [Mac](install/mac.md).
- Either a [Navidrome](https://www.navidrome.org/) server the brain can reach, or Spotify Premium.

## What you can say

| Say | It needs |
|---|---|
| "Hey Nova, play Dreams by Fleetwood Mac", or an artist, an album, a genre or a playlist | Either player |
| "Play my liked songs" | Either player |
| "Pause", "skip", "go back", "shuffle", "repeat this", "what's this song?" | Either player |
| "Next song on the PC", "pause the Pi", "what's playing on the Mac?" | Either player, and two satellites |
| "Turn the music down" | Either player |
| "Like this", "add this to Gym", "take this off Gym", "make a playlist called Chill" | Navidrome |
| "Move this to the PC", "play it on the Pi" | Navidrome, and two satellites |
| "Bring it to my phone", "move the music from my phone to the PC" | Navidrome, and Symfonium on the phone |
| "Download Dreams by Fleetwood Mac", "download the album Rumours by Fleetwood Mac", "what's downloading?" | Navidrome and SoulSync |
| "Find me something new", "what's new this week?" | Navidrome |
| "Who have I listened to most this month?", "what are my top songs this year?" | Navidrome and SoulSync |

## Choosing a player

| | Navidrome | Spotify |
|---|---|---|
| The music | Your own files, on your own server | Spotify's catalogue |
| What it needs | A Navidrome server | Spotify Premium, a Spotify app of your own, and two sign-ins |
| Where it plays | Through Nova, on every satellite, and in Symfonium on a phone | On a Spotify Connect speaker: a Pi with raspotify, or the Spotify app on a computer |
| With the internet down | Still plays | Does not play |
| Playlists changed by voice, music moved between satellites | Yes | No |
| Downloads, Find music, clean songs, Feishin, listening stats, new music | Yes | No |

Navidrome is the well-trodden path: Nova is built and used on it every day, on Navidrome 0.64.2. Spotify works by the same commands but is the less tested of the two, and the rest of this page after Spotify's set-up is for Navidrome.

## Navidrome, set up

First choose which Navidrome user Nova signs in as, because liked songs and playlists belong to a user in Navidrome:

- **Your own user**, if you want "play my liked songs" to play the songs you starred, "like this" to star a song where your other apps show it, and "add this to Gym" to change your own playlists.
- **A user made for Nova** otherwise. It plays your library and any playlist you have made public. It has no liked songs of yours, a song it likes is starred for Nova's user only, and it can't change your playlists: Nova says "Gym belongs to another Navidrome user, so I can't change it."

Then:

1. On the settings page, open Music and set "What plays the music" to Navidrome.
2. In "Navidrome's address", put the server's address with its port, such as `http://192.168.1.20:4533`. Use an IP address or a full name the brain can look up: a `.local` name often does not resolve from a server or a container.
3. In "Navidrome's user for Nova", put the user's name.
4. Save.
5. Open Keys, press Add beside Navidrome, paste that user's password and save it.
6. Press Restart Nova, under Status. It takes about half a minute.

### How to tell it worked

- Under Music, the page shows a player saying "Nothing's playing", and your playlists under Playlists.
- Type a song into the box marked "Song, artist or album" and press Play, or say "Hey Nova, play some music" at a satellite.
- If something is missing, the Music section says what and where it goes, for example "Music needs Navidrome, which isn't set up. Add its password under Keys." Anything else is under [Troubleshooting](troubleshooting.md).

## Spotify, set up

You need Spotify Premium, and a Spotify app of your own, made in Spotify's developer dashboard, which gives you a client ID and a client secret.

1. In your Spotify app's settings, add `http://127.0.0.1:8888/callback` as a redirect URI, exactly as written. It is the address set-up gives the brain, and the settings page calls it the redirect address.
2. On the settings page, open Keys. Add "Spotify client ID" and "Spotify client secret", unless you gave them to set-up and they already say Set. "Spotify redirect address" says Set on a brain that set-up installed.
3. Open Music, set "What plays the music" to Spotify, save, and press Restart Nova.
4. Under Music, press Sign in to Spotify. Spotify's page opens in a new tab.
5. Agree there. Spotify then sends the tab to an address that does not load, which is expected.
6. Copy that whole address from the tab's address bar, paste it into the box under Music, and press Sign in.

The page then says "Signed in to Spotify", and the button becomes Sign in again. Every satellite uses the sign-in from its next request.

Spotify does not play through Nova. It plays on a Spotify Connect speaker, so each satellite needs one: a Pi as below, a computer as its own page says ([the PC](install/pc.md), [the Mac](install/mac.md)).

### Spotify on a satellite

On a Pi, Spotify plays through raspotify, which makes the Pi a Spotify Connect speaker.

1. When the Pi's set-up asks `Spotify Connect speaker name`, give this Pi a name of its own if you have more than one. `Voice-Assistant` is the name unless you change it.
2. When it asks `Install raspotify, so the Pi shows up as a Spotify speaker? Needs Premium (y/n)`, answer `y`. To add it to a Pi that is already set up, run `bash setup.sh` there again.
3. Sign raspotify in, once. This is apart from Nova's own sign-in: open the Spotify app on a phone or computer on the same local network as the Pi, and choose the Pi's speaker from its list of devices. raspotify keeps the sign-in.

Step 3 is raspotify's own way of signing in, taken from its guide. It has not been followed from a fresh install of Nova.

To tell it worked, ask the Pi to play something. The Pi's row under Satellites on the settings page says which speaker its Spotify plays on.

## Downloads by voice

With [SoulSync](https://github.com/Nezreka/SoulSync), which finds music on Soulseek and files it into the folder Navidrome scans, Nova can fetch a song or an album your library does not have. Nova is built and used on SoulSync 3.5.9. Soulseek is a peer-to-peer network, so the people you download from see your address: that is SoulSync's doing, and worth knowing before you set this up.

1. In SoulSync's own settings, make an API key with admin scope, and switch its API on. A key that can only read can't request anything.
2. For albums, switch on SoulSync's MCP server too, the one that answers at `/mcp`.
3. On the settings page, under Keys, add the key beside SoulSync, then restart Nova.
4. Under Music, put SoulSync's address with its port in "SoulSync's address", such as `http://192.168.1.20:8008`, and save.
5. In Navidrome, make the user Nova signs in as an administrator, so Nova may ask Navidrome to scan for the new file. Without that, Nova waits for Navidrome's own scan to find it.

What then happens:

- Say "download" or "get" with a song or an album. Nova says "Dreams by Fleetwood Mac requested." once SoulSync has taken it, and "Dreams by Fleetwood Mac has been downloaded." once it is in Navidrome. A download is not played when it lands.
- Ask to play something you don't have and Nova offers: "I don't have Dreams by Fleetwood Mac. Want me to download it?" A plain yes fetches it. "Offer to download what Navidrome doesn't have", under Music, switches the offer off.
- The outcome is said on the satellite that asked, or sent to your phone if that satellite is away ([notifications](notifications-and-approvals.md)).
- Nova waits 10 minutes for a song and 30 for an album before saying it couldn't get it. Both are settings under Music.
- Songs and albums only, never everything by an artist. Nova never deletes a file.
- A third album asked for within five minutes makes a large download, and needs your approval first: see [approvals](notifications-and-approvals.md). The number is "Albums that make a download need approval", under Approvals.

The reasons for all of this are in [decision 0012](decisions/0012-music-fetched-by-voice.md).

## Finding music on the page

Under Music, the Find music box searches SoulSync without a word said. Type a title, or a title "by" an artist, and press Search. Up to 24 songs come up, eight at a time, with Nova's own best match first. Each row says Get, Getting, In library or Couldn't get. Only a tap on Get downloads anything, and how it went is sent to your phone, never spoken.

Clean and edited versions are never listed, whether or not the clean-songs option below is on. To do that, each search sends the words you type to Deezer, to learn which versions are edited, and the covers shown are fetched from Deezer by the brain: this happens whatever the "Keep clean songs out of the library" switch says.

Home Assistant gets the same search, on its "Nova music" device: see [Home Assistant](home-assistant.md) and [decision 0048](decisions/0048-music-search-in-home-assistant.md).

## Keeping clean songs out

This is an option, off unless you switch it on, and it is the author's own taste: no radio edits, ever, even at the cost of having no copy of a song.

With it on, Nova judges each download when it lands, and each night every song that is new to the library, as clean or explicit. A song judged clean is moved out of the library into a holding folder, and SoulSync is asked for another copy, twice more unless you change "Tries to swap a clean song". If no explicit copy comes, the song stays out and is listed under Left out, so you can end up without a song you had. Doubt counts as clean. Nothing is ever deleted, and nothing outside the music folder is touched.

How a song is judged is in decisions [0044](decisions/0044-no-clean-songs-ever.md) and [0022](decisions/0022-clean-songs-by-ear.md).

- **What leaves your network.** The artist and title of every song judged go to Deezer and to LRCLIB, two public services, with no account and no key. Over a whole library, that is your library, song by song.
- **What it costs.** Where Nova has to listen to a song, that takes about 35 seconds of the brain's processor for a two-minute song, with about 1 GB more memory in use, on a brain with no graphics card. The first check goes through the whole library, so allow some hours for a few hundred songs. Later nights judge only songs that are new or changed.
- **What it needs.** Navidrome as the player, the music folder on the brain, and for replacements SoulSync with an admin profile.

### Setting it up

1. Have the folder Navidrome scans on the brain, at `/mnt/music` if you can: Nova's service is already allowed to write there. If the brain is another machine or a container, mount the folder there. On Proxmox, for example, that is a line like `mp0: /srv/music,mp=/mnt/music` in the container's config on the host.
2. Check the folder is one file system that takes hard links, which is how Nova moves a song. A Windows share or an exFAT disk usually does not, and a folder joined from several disks may not.
3. Check the `nova` user can read and write the song files and write in their folders, not only the top folder. Linux refuses to hard-link a file that a user neither owns nor can write. SoulSync usually writes the files as another user, so the usual way is a group both are in, with group write.
4. Only if the folder is not at `/mnt/music`: as root on the brain, run `systemctl edit nova-backend`, add the two lines below with your own path, save, and run `systemctl restart nova-backend`.

   ```
   [Service]
   ReadWritePaths=-/srv/music
   ```
5. On the settings page, under Music, put the folder's path as the brain sees it in "Music folder".
6. In SoulSync's own settings, make a second profile with admin rights for Nova. SoulSync's API key can't remove a song from SoulSync's list, and a signed-in admin can.
7. Under Music, put that profile's name in "SoulSync admin profile". Under Keys, add its password beside SoulSync admin. Restart Nova.
8. Under Music, switch on "Keep clean songs out of the library". The line under it says what it sends: "Sends each song's artist and title to Deezer and LRCLIB".
9. In the Clean songs block under Music, press Check the library, or leave it to the night.

What is missing changes what happens:

- **Without the music folder**, or with one Nova can't use, nothing is moved. Songs are still judged, and the clean ones are listed under Couldn't swap, with the reason.
- **With the folder but without SoulSync or its admin profile**, a clean song is still taken out and listed under Left out, and no other copy is asked for.

### Living with it

- **The Clean songs block** shows how far a check has got and when the last one finished, with a Stop button. Its four lists are "Clean and swapped", "Left out", "Unsure" and "Couldn't swap", each song with its reason.
- **Put back**, beside a Left out song, asks first, then returns the original to the library and marks it explicit on your word. No check takes it out again unless the file changes.
- **The holding folder** is `.nova-held` inside the music folder. The page counts what is in it: "Holding folder: 3 files waiting for you to empty". Nova never deletes, so emptying it is yours to do, by hand.
- **Every night**, while the switch is on, the check starts by itself at 05:30. "Check the library every night" and "Nightly library check at" change that.
- **A weekly note** titled "Clean songs" goes to your phone on Monday at 09:30, only in a week when something went on a list, and only with a phone topic set ([notifications](notifications-and-approvals.md)). "Send a weekly note", "Weekly note on" and "Weekly note at" change that.
- **After a download**, a song that came down clean is swapped before Nova calls it downloaded. If no explicit copy comes, Nova says so: "Dreams by Fleetwood Mac only came down clean, so I've left it out."

## Feishin on a computer

On the PC and the Mac, Nova's music can play in [Feishin](https://github.com/jeffvli/feishin), the Navidrome app, so the queue, the media keys and what's playing are all in one place. It is off until you switch it on for a computer. [Decision 0046](decisions/0046-music-in-feishin.md) has the detail. On each computer:

1. Use Feishin 1.16 or later, signed in to the same Navidrome server and user as Nova.
2. In Feishin's settings, on the Window tab, under Remote, turn on the remote control server and give it a username and a long password with no colon (`:`) in it. The port is 4333 unless you change it.
3. If Windows or macOS asks whether Feishin may accept incoming connections, say no. Only Nova on the same computer talks to it.
4. Add the remote's username and password to Nova's `.env` on that computer, which is `%LOCALAPPDATA%\nova\config\.env` on the PC and `~/Library/Application Support/Nova/config/.env` on the Mac. Add the port only if you changed it. They stay on that computer.

   ```
   FEISHIN_REMOTE_USER=the-username
   FEISHIN_REMOTE_PASSWORD=the-password
   FEISHIN_REMOTE_PORT=4333
   ```
5. In Nova's menu on that computer, choose Restart Nova on this computer.
6. On the settings page, under Satellites, set the computer's "Play music in" to Feishin.

If the row then says "Feishin needs its remote control turned on and its password in Nova's .env on that computer.", the password is not in the file, or Nova was not restarted after it went in.

While a computer is set to Feishin, music asked for there plays in Feishin's queue and never in Nova itself, Feishin is opened if it is closed, and whatever Feishin is playing counts as that computer's music for "pause", "skip", "like this" and the rest. Talking to Nova pauses it. If Feishin can't be reached Nova says why in a short line and plays nothing. Set the row back to Nova to return to Nova's own player.

## Music on the phone

On an Android phone Nova's music plays in Symfonium, not in Nova itself: [An Android phone](install/phone.md#your-music) says what it needs and what to say. How it works, and what to expect:

- **From the phone** the song and its place are what the phone shows. What comes after isn't shown by Symfonium, so Nova works it out. If she sent the music there herself and that still plays, the same order goes on. Otherwise she looks at the last ten songs you played: an album heard in its order goes on, or else it's the smallest playlist with all of them on it, down to the last five, where one may be from elsewhere. Your liked songs count as a playlist. Of one you have just begun, two songs before this one are enough, if all three are on it. That plays shuffled, and the last 25 you heard come last. If no playlist fits and nearly every song was by a different artist, you are shuffling your whole library, and that goes on.
- **To the phone** go the song and what follows it, at most 200, in the queue's own order. Nova puts them in a playlist of her own called "From Nova", which Symfonium then fetches. It is private, is left out of your playlists wherever Nova lists or plays them, and is the only one she changes for this.
- **It takes some seconds.** The music pauses where it was as Nova answers, and the phone goes on from that very place. If the phone doesn't take it, Nova says so and the music stays paused where it was: say "play" there, or ask for the move again. If the phone is lost on the way, Nova says so, and the music comes as the phone links again within two minutes. "Pause" or "never mind" where the music was, where you asked, or at the phone calls the move off, and so does asking for other music there. The same goes while Nova waits for you to open her on the phone. The other way, from the phone, the phone plays on until the computer or the Pi does.
- **With nothing playing**, "move it to the Pi" is about what you heard last, on the phone or anywhere else.
- **With music in two places**, it's the one where you are speaking which moves. Speaking somewhere else, you are asked: "Which music, the PC's or your phone's?" You can also say it: "move the music from my phone to the PC".
- **From a computer on Feishin**, all of a long queue goes only if Feishin keeps it on the server. Otherwise it is up to 75 songs.

[Decision 0059](decisions/0059-music-on-the-phone.md) has the reasons.

## Listening stats and the Wrapped

With SoulSync's address and key set as for downloads, Nova answers questions about your listening from SoulSync's own stats: "who have I listened to most this month?" or "how long did I listen this week?". SoulSync counts the last 7 days, 30 days, 12 months and all time, so "this month" means the last 30 days.

On the 1st of each month Nova makes a Wrapped from those stats, and a yearly one in December, and tells your phone when one is ready, if a phone topic is set. To see it, press Open your Wrapped under Music. "Make a Wrapped of your listening" and the two rows after it, under Music, switch it off or change when it is made. Decisions [0017](decisions/0017-listening-stats.md) and [0047](decisions/0047-the-wrapped-as-a-story.md) have the rest.

## New music

- **A playlist of what is new.** Each morning Nova makes a playlist in Navidrome, called "New Music" unless you rename it, of the songs that came into the library in the last 14 days. "Find me something new" plays it, and "what's new this week?" says what has arrived. The name and the days are under Music. Nova only ever changes the playlist it made itself.
- **Following your top artists.** Off on a new install. Set "How many of your top artists to follow for new releases, once a month" above 0 and, once a month, Nova adds that many of your most played artists to SoulSync's watchlist, so SoulSync downloads their new releases. It only ever adds.

[Decision 0020](decisions/0020-new-music.md) has the reasons.

## Good to know

- **Music pauses while Nova talks** and comes back when it has finished. In a conversation it stays paused until the conversation ends.
- **Moving music.** "Move this to the PC" carries Navidrome's music on from where it was, with its queue, on the satellite you name, and stops it where it was.
- **"Play X by Y" when your library has that title by someone else.** With downloads set up and the offer on, Nova does not play the other artist's song, or one that shares only a word of the title: it offers to download the one you asked for. Without downloads, it plays the nearest match and says what it is playing.
- **A song goes on into more.** After a song you ask for, Navidrome plays the rest of that artist's songs, then songs like it from your library, then your liked songs shuffled, so the music doesn't stop when the song ends. Navidrome finds the like songs from the artist information its own agents fetch, such as Last.fm; without that, the liked songs follow straight on.
- **"Shuffle" is how you ask, not part of a name.** Playlists always play shuffled, so "shuffle the Gym playlist" plays Gym and "shuffle my liked songs" your liked songs. A playlist whose whole name you say, "Discovery Shuffle" say, still comes first.
- **A bare "play"** carries on what was paused. With nothing paused, Navidrome plays your liked songs or, with none, something from your library.
- **SoulSync updates.** The stats, the watchlist and the search use parts of SoulSync that it does not promise to keep the same. If one stops working after SoulSync updates, Nova may say nothing aloud: Recent problems, on the settings page under Status, lists the reason while it is among the brain's last eight warnings and errors, and the brain's log keeps it (`journalctl -u nova-backend`).
