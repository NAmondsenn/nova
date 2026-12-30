# 0059: Music on the phone

30 December 2026 · Status: In use · Agreed with the user in chat

**Context.** The user plays music on his phone with Symfonium, from his own Navidrome server, mostly playlists on shuffle. He wants to move what plays between the phone and his PC, his Mac and the Raspberry Pi, with the same song at the same second, as he already can between those ([0032](0032-music-that-moves-and-notes-on-the-computer.md)). He keeps Symfonium: Nova gets no player of her own on the phone.

A try on his phone showed what Symfonium 16 does. Its media session gives the song and the place in it, and takes play, pause, skip and seek. It doesn't show its queue. By its own API it can be told to fetch its playlists and to play one by name, and it never answers. With the app closed, Android didn't let it begin to play for that alone.

**Decision.**

1. **The phone sees what plays by Android's notification access.** Android has no other way for an app to see another's player. The part of the app which has the access reads no notification: it is empty, the manifest has Android neither start it nor give it any kind of them, and a test holds it to that. The user is asked once, the first time music on the phone is spoken of, with the app in front and never on a drive: Nova says why, and then Android's own page opens. Without it `player` says only that, and play, pause and skip go as presses of a media button.
2. **Nothing is watched until the brain asks**, on each connection anew, nor after the link is gone. From then on the phone says each change once, with the place in the song. So a brain from before this is never told what he listens to. Titles go to his own brain alone and are in no log, there or on the phone.
3. **Whichever app plays is the player**, or else the last which did. Skip, pause and the like are for that one, a podcast app too. Only Symfonium is started with a playlist.
4. **Music which is only paused as Nova has the sound still counts as playing** (`hushed`). Or "move this to my PC", said at the phone, would find nothing playing.
5. **Symfonium is woken without a sound.** Android lets an app begin to play from the background if one which may do so itself holds on to a part of it. So Nova holds on to the part by which a car looks through Symfonium's music, for as long as the playlist takes to begin. Any word to a session, a pause as well, gives the same leave for ten seconds, and a pause is what it is told first. Neither plays anything. Only if nothing has played after two tries is play pressed, as was seen to work, and what it had last is then paused within a tenth of a second.
6. **Only what the session shows counts.** The song has to be the one which was asked for, by its title and length, and its session to say that it plays, and at a speed. Then it is sought to where it has got to by now elsewhere, with the time since the brain asked added. Another song which plays meanwhile is paused at once, and the playlist asked for again every three seconds, as the player may still be fetching it. After 12 seconds it is given up, the player left paused, and the brain told why. For 10 seconds more the song is paused if it begins all the same, as the music goes on where it was. Once the song has come, a pause or a skip which isn't Nova's is the user's, and is left as it is.
   Symfonium may do as it was told up to four seconds later, when all of this is over. So it is looked at for five seconds after it was last told to play: a playlist which was dropped meanwhile is paused as it comes, and a song which plays already and begins once more is sought to where it was.
7. **The volume is never touched.** A crash in the middle of it would leave the phone silent.

8. **To the phone, by one playlist of Nova's.** "From Nova" is made once and changed after, found by the id kept as it was made and never by its name, as the user may have one of that name. It is private and has a mark in its comment, set before any song is put in it, by which it is left out wherever playlists are listed, played, or looked at for what the user listens to. It holds the song and what follows, 200 at most.
9. **The giver stops last.** Music goes on where it is until the phone says that it plays, and its queue is kept. It is said first ("Moving it to your phone."), and nothing is said on the phone while it is on its way, as the music takes the sound for good. "No" over that leaves it. Whatever goes wrong leaves the music where it was, and is said where he asked. Another move meanwhile drops the one to the phone, and so does "pause". Paused where it came from, it stays there, paused. A move there within five seconds of the last waits until that one can no longer begin.
10. **From the phone, what follows is worked out.** What Nova sent there goes on in its own order if the songs played since fit it. Else, by Navidrome's list of the songs played last: an album, if the two songs before this one there were the last two played; or the smallest playlist which has this song and the last ten, down to the last five, but for one. Of one he has just begun, all he has heard since have to be on it, two at least with this one. Shuffled, without the last 25. Else, where seven of the last ten are by different artists, it is his whole library, shuffled: songs by chance, no clean version and none twice, and nothing is said of it. With fewer than five songs since he began to listen it is that only if he mostly does so, by the last fifty. Else songs like it, and she says so. All of it has six seconds. After that it's the whole library, and she says that.
11. **The phone is right about the song.** Navidrome's word of what plays may be a song behind. It is only taken where the title and the length agree, and otherwise the library is searched for what the phone shows.
12. **Which music is meant** with some in several places, one of them a phone: the one where he is speaking, else the only one which isn't already where it is to go, else he is asked. Without a phone it is as before ([0032](0032-music-that-moves-and-notes-on-the-computer.md)).
    Paused music which has gone on elsewhere since isn't the music any more, though a bare "play" there still has it go on. With the phone as the place to go, another satellite's paused music comes before the phone's own. Only Symfonium's is music: a video or a podcast is none.
13. **A phone which isn't linked** is waited for, for two minutes: the music moves as Nova is opened there, if it still plays.
14. **Music which a computer has but doesn't start goes back.** Asked at the PC, the songs wait there for Nova to finish, and the phone is paused by then. If Feishin then doesn't start them, the phone is told to play again, and it is said at the PC.
15. **"Send this to my phone" sends the words**, as it always did. Only at a phone is "this" the music which plays there. Elsewhere the music has to be named, or "moved".

**Rejected.**

- *Pressing play to wake it, and pausing.* It is what was tried and works, but plays up to a second of the last song each time.
- *Holding the sound while it wakes.* An app which begins to play asks for the sound for good, and gets it whoever holds it.
- *Turning the music down meanwhile*: see 7.
- *Going by Navidrome's word of what plays.* It names the song but not the second, and knows nothing of other apps.

**The designer's calls, not the user's.** All the times above. The wait of two minutes. The numbers by which a shuffle of everything is told. That a playlist all of which he has just heard begins again, with the longest ago first. That what apps other than Symfonium play is shown neither on the page nor in Home Assistant, which keeps it. That his question about the access isn't asked again after "Not now". That a pause or another request in the middle of it drops a playlist which is just beginning. That Symfonium is told to fetch from its first five servers, as it alone shows the user which number is his. That it is told not to shuffle, as the song asked for has to come first.

**Known and left.**

- Navidrome's list of the songs played last is of all that plays from it, not of the phone alone, and has no song which was skipped early. So music which played elsewhere just before may have it be songs like it, and so has a playlist of which only a song or two were heard.
- A computer's Feishin says 100 songs of its queue. The rest is taken from the copy Feishin keeps in Navidrome, if that has the same songs there.
- A playlist Symfonium still has an older copy of, which begins with the same song, can't be told from the new one.
- The phone's volume can't be changed by voice, as the app has no say over it.
- The start of the song is heard for a fifth of a second or so, before it is sought. The device which gives the music plays on until the phone says that it plays, so both are heard for a moment.
- An app which was closed half a minute ago or less is still linked but may no longer begin to play by itself, nor can it then lend that to Symfonium. If nobody has just spoken to it, a playlist sent to it in that time isn't taken, unless Symfonium's session is gone and the button is its own.
- An app installed from a file has notification access locked by Android until the user allows "restricted settings" for it: [An Android phone](../install/phone.md#if-something-stops-you) says how.
