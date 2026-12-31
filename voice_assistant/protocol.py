"""
Protocol Module.

How a satellite and Nova's brain talk - see docs/decisions/0006. One connection, kept
open, carrying messages which are each a line of JSON, followed by the audio it says
comes with it, if any: Wyoming's message shape, without needing its library.

After the handshake, what a satellite sends the brain:

    ping
    wake  {"talked_over": ..., "pre_roll": ..., "recording": ...}  (pre_roll: how many of
        the samples sent next are from before the wake word; recording: what the
        satellite calls the recording, e.g. "wake-3" - both optional; pressed: true
        when a push-to-talk satellite started it on a press, with no wake word and so
        no pre_roll to send - left out otherwise; unheard: with pressed, a press which
        can't be heard, and why, as a kind of session.SATELLITE_SAYS - mic_refused: macOS
        isn't letting Nova use the microphone. The press has done all a press does, no
        audio follows it but an audio_end, and the brain's reply is the sentence for that
        kind - a brain which doesn't know the field, or the kind, ends the turn quietly)
    audio  (payload: 16-bit samples at 16kHz)
    audio_end  {"reason": "limit"|"cancelled"|"pressed"}  (pressed: a push-to-talk
        satellite's recording ended on another press; cancelled: given up, as the satellite
        stops or its microphone gives nothing. On a walk a turn of a conversation which is
        pressed with nothing said in it ends the conversation, and a phone says pressed as well
        when it can't have the headphones' microphone again)
    played  {"id": ..., "stopped": ..., "position": ...}
    progress  {"id": ..., "position": ...}
    away  {"rang": [ids], "dismissed": [ids], "ringing": [ids], "snoozed"?: {id: ...}}  (what rang
        and was dismissed on the satellite and the brain hasn't said it has, and what rings there
        now, by the ids of the alarms the brain sent. snoozed: when each one snoozed there is to ring
        again, in epoch seconds. Said as it connects, before the brain counts it as there, and by a
        phone at any time after, as its user stops or snoozes a ring there, whoever rings it. Each is answered
        by an away_settled, in order, once the brain has saved it. Until then the satellite keeps
        what it said, to say it again on its next connection)
    note_saved  {"id": ..., "file": ...} or {"id": ..., "error": ...}  (the answer to a
        save_note: the name of the file made, or a sentence saying why not)
    media  {"action": "play"|"pause"|"next"|"previous"}  (a button of Windows' media
        controls, from a satellite which said it has them - see docs/decisions/0031)
    apps  {}  (payload: a JSON list of {"id": ..., "name": ..., "kind": ...}, what the
        satellite can open, kind one of APP_KINDS - from a satellite which said it opens things)
    windows  {}  (payload: a JSON list of the names of the windows open now)
    computer_done  {"id": ..., "said"?: ..., "error"?: ..., "level"?: ..., "muted"?: ...}  (the
        answer to a computer: a sentence to say, or one saying why not, or the volume now - or
        for "mic", whether the microphone is muted now)
    feishin_done  {"id": ..., "ok": true|false, "problem"?: one of FEISHIN_PROBLEMS}  (the answer to a
        feishin: whether it was done, and if not why - closed: Feishin isn't open and couldn't be
        opened, remote_off: its remote control isn't on, refused: its remote turned the satellite
        away (the password), signed_out: it isn't signed in to a server, failed: anything else)
    feishin_state  {"state": null or {"song": {"id": ..., "title": ..., "artist": ..., "album": ...,
        "duration": ...} or null, "playing": ..., "position": ..., "volume": 0-100 or null, "shuffle": ...,
        "repeat": "off"|"track"|"all", "queue": [song ids], "index": ..., "start": ..., "length": ...}}
        (what Feishin is doing, said as it connects and each time it changes, from a satellite which
        said feishin; null for no connection to Feishin. The queue is a window on Feishin's whole
        one, as a line of JSON is only MAX_LINE long: at most FEISHIN_WINDOW ids, which the satellite
        trims, fewer and fewer, keeping the song which is current inside it, until the encoded
        message fits. start is the place in the whole queue of the window's first id, length how
        long the whole queue is, and index the current song's place in the window, or 0 when it is
        empty - so its place in the whole queue is start + index. The volume is null until Feishin
        says one, which it does only once it changes. parse_feishin_state checks it)
    approval_answer  {"id": ..., "approved": true|false}  (the user's answer to an approval, once)
    shortcut_taken  {"taken": true|false}  (whether another program has the shortcut the satellite's
        app listens on, said each time that changes and as it connects)
    echo_ready  {"ready": true|false, "unheard"?: true}  (whether its echo canceller has lined its
        speaker up with its microphone and is taking Nova's own sound out - said as it connects, and
        each time that changes; false where it has none, or while a conversation isn't holding its
        devices open. unheard, only with ready, when there is nothing to take out: its microphone
        doesn't hear its speaker at all, as with headphones on)
    playing  {"on": true|false}  (whether another app on a phone is playing music or speech, said each time
        that changes in hands-free and in a conversation, and not on for anything else. Neither what nor
        which app is said, as Android tells a phone's app neither. Nova's own sound isn't meant, nor a
        map's directions. A phone which never says has nothing playing)
    cut_in  {"recording": ...}  (a press over a reply while an open recording was being sent, which
        stopped the reply at once and left the recording going - see listen's open)
    quitting  {}  (the satellite is going because the user chose Quit, said just before it closes
        the connection, so the brain doesn't carry its music on when Nova is started again; a
        satellite which doesn't say is going as any other)
    at_home  {"home": true|false}  (whether a computer which goes out of the house - the Mac - is on
        the home network the brain sent it, as it connects and each time that changes; one which never
        says is at home - see whereabouts.py)
    microphone  {"problem": one of MIC_PROBLEMS, or null}  (what is wrong with its microphone, for
        the settings page - mic_refused: macOS isn't letting Nova use it; mic_silent: its last
        recording was given up as the microphone gave nothing at all - or null for nothing any
        more; said each time it changes, and as it connects only if something is wrong, so one
        which never says has nothing wrong)
    say  {"what": ...}  (asks Nova to say, in its own voice, the one sentence the brain keeps for
        that kind - session.SATELLITE_SAYS - as a satellite has no voice of its own: mic_silent as
        a recording is given up for want of any audio, mic_live once for each microphone which
        becomes the computer's default during Nova's mute of it and can't be muted. Never the
        words themselves; a brain which doesn't know the kind says nothing)
    wake_file  {"name": ..., "from": ...}  (a phone asks for a piece of one of the files in its state's
        app.drive.wake, from this many bytes in, which it listens for its wake word with on a drive)
    bluetooth  {}  (payload: a JSON list of at most MOST_BLUETOOTH {"id": ..., "name": ...}, the devices a
        phone is paired with, for the user to choose their car from. The id is what the phone made of the
        device's address and a salt of its own, 16 hex digits, so no address ever leaves the phone)
    drive_key  {"key": ...}  (only a phone sends any drive_ message - see drive_messages.py and driving.py.
        This one is the public half of the key it signs drive_start with, as base64 of the DER
        SubjectPublicKeyInfo of a P-256 key, sent on a drive or not. The user is asked for his approval, and
        a drive answers once that has ended either way, to be followed by a drive_ask if big things are to be
        unlocked. Another sent while he is being asked is ignored)
    drive_ask  {}  (asks for something to sign, as a drive starts or to unlock big things later in one.
        Answered by drive_challenge, or by drive with why no_key. It locks big things until it's signed)
    drive_start  {"how": one of DRIVES, "signature": ...}  (the answer to the challenge: base64 of the DER
        ECDSA signature, with SHA-256, of "nova-drive|" + the phone's name here + "|" + how + "|" + the 32
        bytes of the challenge. Answered by drive)
    drive_pause  {}  (the car has gone, or the user has stopped: big things are locked at once. Connecting
        without a drive says the same. Answered by drive)
    drive_resume  {"big": true|false}  (sent as a phone connects on a drive which it isn't sending a
        drive_ask for, a lost link among them, or goes on after a drive_pause. big: whether it believes big
        things are unlocked, which only decides what Nova says and never unlocks them: true, and they aren't,
        and she says they need the fingerprint again; false, and she says they're locked - either once a
        drive. False locks them. The phone says that as the user turns full access off as well, on the
        connection it was unlocked on, and then she says nothing. A drive which has run out here is begun
        again, locked. Answered by drive)
    drive_end  {"aloud": true|false}  (the drive is over. aloud: Nova says so first, so the phone keeps the
        link until the drive which answers it)
    drive_ending  {}  (a walk is over in five minutes: Nova asks whether to keep going, and a yes sends
        drive_longer)
    here  {"id": ..., "latitude": ..., "longitude": ..., "accuracy": metres or null, "age": seconds, "place"?: ...,
        "town"?: ...}
        or {"id": ..., "problem": one of WHERE_PROBLEMS}  (a phone's answer to a where: where it is, how sure of
        that it is and how old that is - or why it can't say: off, location is off on the phone; refused, the user
        hasn't allowed the app to read it; none, it couldn't be found in time, or Android won't tell the app now.
        place: "Example Road, Sometown", and town: "Sometown" alone, each if it has one and only for a where which
        asked for its name. It is for the one answer it was asked for: the brain neither keeps nor logs it)
    journey_opened  {"id": ..., "app": one of JOURNEY_APPS, "shown": one of JOURNEY_SHOWN, "on_top"?: false}  (the
        answer to an open_journey. app: which it was, as with no Waze on the phone it is Maps. shown: open, it is
        on the screen; notification, it waits in one to be tapped; none, neither could be done; dropped, the user began to
        speak to Nova again while the phone looked up where the place is, so it was let go of. on_top: false when
        it is only in a notification as the user hasn't let the app appear on top)
    player  {"id"?: ..., "access": true|false, "app"?: ..., "symfonium"?: true|false, "title"?: ..., "artist"?: ...,
        "album"?: ..., "duration"?: ms or null, "position"?: ms, "playing"?: true|false, "hushed"?: true, "paused_for"?: ms}  (the music on a
        phone, by whichever app plays it or, with none, the last which did: said in answer to a player_ask, with its id, and
        from then on at each change for as long as the connection lasts. app: Android's name for that app, and symfonium
        whether it is the one a playlist is started in. title, artist and album: null for none. position: where it was as
        this was sent, from where it goes on by itself while it plays. hushed: it is only paused as Nova has the sound
        there, and goes on by itself after, so it counts as playing. paused_for: how long it has been paused as this was
        sent, for music which is, left out where the phone doesn't know. access: false, with nothing else, while the user
        hasn't let the app see what plays; true alone, when there is no player. Never logged: it holds what the user
        listens to)
    player_done  {"id": ..., "ok": true|false, "position"?: ms, "problem"?: one of PLAYER_PROBLEMS}  (the answer to a
        player_do, once it has been passed on - a player answers nobody, so the player which follows says what came
        of it - and to a player_play within 12 seconds, ok only once the phone has seen that very song playing, with
        the position it plays at now. Its problem: refused, the player never began to play, or the message made no
        sense; no_player, there is no player, or no Symfonium on the phone; not_seen, it played, but never that song;
        not_allowed, the user hasn't let the app see what plays; dropped, something else was asked of it meanwhile.
        After any of them the playlist is kept from playing, but for a dropped one, after which it does what was asked
        instead)
    call_done  {"id": ..., "did": one of CALL_DID}  (the answer to a call. calling: the phone has begun to call;
        dialler: it may not call by itself, so its phone app is open with the number in; notification: nor may it open
        that, so the number waits in one to be tapped; refused: it isn't a number the app ever calls, whoever asks; none:
        no call began, as in the middle of another, or with no signal; dropped: the user spoke to Nova again meanwhile, so
        it was let go of; late: it came after its time, so nothing was done)

and what the brain sends a satellite:

    pong
    listen  {"recording": ..., "open"?: true}  (what the brain calls the answer, e.g. "listen-3" -
        optional; open: a conversation's recording, which has no limit on its length and ends only on
        stop_listening - sent only to a satellite which said conversations)
    conversation  {"on": true|false}  (a conversation has started or ended on this satellite: a
        push-to-talk one holds its microphone and speaker open and takes its own sound out of what it
        hears for as long as it lasts - sent only to a satellite which said conversations)
    stop_listening  {"recording": ...}  (which recording to stop - optional, for whichever
        is being sent)
    play_sound  {"id": ..., "name": ..., "volume": ..., "kind": ..., "start": ..., "length": ..., "ring"?: ...}
    play_stream  {"id": ..., "rate": ..., "channels": ..., "volume": ..., "kind": ..., "paused": ..., "ring"?: ...}
        (ring: with the kind "announcement", whether it is what the clock says - a timer, an alarm or a reminder,
        its sound and its words - or anything else Nova says by itself, such as an alert or the day's article. A
        phone plays a ring as an alarm, which sounds from its own speaker too, but in the car as Nova's voice, and
        the rest as that anywhere. One which is told neither takes every announcement for a ring)
    stream_audio  {"id": ...}  (payload)
    stream_end  {"id": ...}
    set_playback  {"id": ..., "paused"?: ..., "volume"?: ...}
    stop  {"kinds": [...]|null} or {"id": ...}  (whole kinds of sound, or one playback)
    silence  {"kind": ...}
    allow  {"kind": ...}
    state  {"volumes": {"general": ..., "alarm": ..., "music": ...}, "muted": ..., "longest_request"?: seconds,
            "wake_confidence"?: 0-1, "usual_wake_confidence"?: 0-1  (what wake_confidence is
            while nothing plays in its room, for its log's line of a wake only a higher one
            dropped), "voice_check"?: 0-0.99,
            "screen_orb"?: {"on": ..., "place": ..., "size": ...}  (a push-to-talk satellite only: whether
            and where on its screen to show Nova's orb, and how big),
            "app"?: {"shortcut": ..., "page": ..., "mic_mute_minutes": ..., "home_network": ...,
            "feishin"?: ..., "newest"?: ..., "get"?: ..., "drive"?: ...}  (a
            push-to-talk satellite or a phone only: the keys its app listens on as "ctrl+alt+n", "" for none; the
            settings page's address, "" for none; how long its microphone stays muted; the home
            network as whereabouts.parse reads it, "192.168.1.0/24,10.0.0.0/8", "" for none known;
            feishin, true when this satellite is set to play its music in Feishin - see
            docs/decisions/0046 - false or left out when it plays Nova's own; newest, the number of
            the newest app there is for a phone; and get, the https address that is fetched from. A
            computer is given all but the last two. A phone is given the page and the home network,
            with the last two or neither, and drive, what it needs for a drive: {"car": the id of the
            user's car, as bluetooth gave it, "" for none chosen, "stop_minutes": how long the car may
            be gone before the drive is over, "walk_minutes": how long a walk lasts, "wake": {"word":
            the wake word, "files": [{"name": ..., "size": bytes, "sha256": hex}]} or null while the
            brain hasn't all of them}. On a drive its wake_confidence is the phone's own setting)}
    alarms  {"entries": [{"id": ..., "due": ..., "kind": ..., "sound": ..., "snoozed_from"?: ...}],
        "snooze_minutes"?: ...}  (snoozed_from: the id of the one which was snoozed on the satellite
        itself, which this now stands for. snooze_minutes: how long a snooze there is to last)
    phrase  {"rate": ...}  (payload)
    away_settled  (once the brain has saved what an away said, one for each)
    save_note  {"id": ..., "title": ...}  (payload: the note's text, as UTF-8 - a line of
        JSON is only MAX_LINE long, and a note may be far more)
    quiet  {"on": ...}  (Nova has started, or stopped, speaking on another satellite, or an
        open conversation this one may hear is on, or over, at another - so ignore the wake
        word meanwhile; see docs/decisions/0029 and 0039)
    now_playing  {"state": "playing"|"paused"|"stopped", "track": ..., "artist": ...,
        "album": ..., "cover"?: ...}  (what the satellite's own music is doing, for a
        satellite which said it has Windows' media controls, sent when it changes;
        cover: true with the new cover as the payload, false for none now, left out
        when the cover is as it was - see docs/decisions/0031)
    computer  {"id": ..., "action": "open"|"open_url"|"close"|"close_front"|"hide"|"hide_front"|"volume"|
        "mic"|"power",
        "item"?: ..., "url"?: ..., "name"?: ..., "direction"?: ..., "step"?: ..., "level"?: ...,
        "mute"?: ..., "kind"?: ..., "check"?: ...}  (something to do on the computer itself, answered
        by computer_done; "mic" mutes or unmutes Windows' own microphone, sent only to a satellite
        which said system_volume; "power" does one of POWER_KINDS, only on a Mac, once it has
        answered - the PC's power is HASS.Agent's - or with check: true only says whether it may)
    feishin  {"id": ..., "action": one of FEISHIN_ACTIONS, ...}  (something to do in Feishin, the music
        app on the satellite's own computer, answered by feishin_done, sent only to a satellite which
        said feishin; "ids"?: [song ids], "index"?: ..., "position"?: ..., "paused"?: true|false with
        play_songs, which replaces Feishin's queue with those songs, starts at the index and seeks to
        the position (paused as soon as the first song is in when it starts further on, so the first
        doesn't play meanwhile, and played once there - or with paused, left paused);
        "ids" with add_songs, which adds them to the end of Feishin's queue; at most FEISHIN_CHUNK
        ids with either, so a longer queue goes as play_songs (the first chunk, index 0, position
        0, paused when it's to start further on), then add_songs for each chunk after it, then
        jump, seek and resume; "index" with jump, an
        ABSOLUTE place in Feishin's whole queue; "position" with seek, in seconds; "percent"?: 0-100 with volume; "on"?:
        true|false with shuffle; "mode"?: "off"|"track"|"all" with repeat. It is a line of JSON, so
        MAX_LINE long at most - a long queue goes in more than one)
    approval  {"id": ..., "description": ...}  (ask for the user's OK to a big action, from
        a satellite which said it approves)
    approval_withdraw  {"id": ...}  (the request is settled or given up, so stop asking)
    wake_file  {"name": ..., "from": ...}  (payload: the next WAKE_PIECE bytes of the file from there, or
        what is left of it) or {"name": ..., "problem": "gone"}  (there is no such piece now - a file which
        has changed since the phone was told of it, say, when a state with the new ones comes after)
    drive_challenge  {"challenge": ...}  (base64 of 32 bytes for a phone to sign, answered once, within a
        minute, with drive_start)
    drive  {"on": true|false, "big": true|false, "why"?: "no_key"|"refused"|"restarted"|"said"}  (how a
        phone's drive stands. on: false once it's over, true through a stop. big: whether big things are read
        back and answered aloud. why: no_key, the brain has no key for the phone; refused, the signature
        wasn't right or came too late; restarted, they were unlocked and aren't any more; said, the user told
        Nova to end it. Sent in answer, and by itself when the user ends the drive by voice, once "Hands-free
        is off." has been said, and as the phone's key is added, turned down or forgotten)
    drive_longer  {}  (the user wants the walk to last as long again)
    where  {"id": ..., "name"?: true}  (where the phone is, asked only as something said there needs it, and answered
        by here within WHERE_WAIT. name: with the street and the town, which Android looks up elsewhere, so only
        when that is what was asked. Never sent to a phone whose app is older than JOURNEYS_APP, which knows
        neither this nor the next)
    open_journey  {"id": ..., "app": one of JOURNEY_APPS, "name": ..., "mode": one of JOURNEY_WAYS, "latitude"?: ...,
        "longitude"?: ..., "metres"?: ...}  (open the way to a place in the map app, already navigating there from where the phone
        is. name: the place as it's said, which is what is looked for in the map app when there is no latitude and
        longitude. metres: with a name alone, how long the journey is which the user has just been told of,
        by which the phone tells the place it was to from others of its name: without it the name is all the map app
        gets. Sent only when the user asked for it or said yes to it. Answered by journey_opened)
    player_ask  {"id": ..., "wanted"?: true}  (what plays on the phone, answered by a player, and by another at each
        change from then on. Nothing is watched there before it. wanted: the user has just spoken of the music there,
        so that the phone may ask him for the access it needs, if it hasn't that. None of the three is ever sent to a
        phone whose app is older than PLAYER_APP)
    player_do  {"id": ..., "do": one of PLAYER_ACTIONS, "to"?: ms}  (done to whichever app a player names. to: with
        seek, where to in the song. Answered by player_done)
    player_play  {"id": ..., "playlist": ..., "song": {"title": ..., "artist": ..., "album": ..., "duration": ms or
        null}, "at"?: ms, "age"?: ms, "still"?: true}  (have Symfonium fetch its playlists and play the one of that name
        in its order, which begins with that song. at: where in the song to go on from, for music which plays on elsewhere
        meanwhile, and age how old that was as this was sent: the phone adds both that and the time it takes itself. still:
        that music is paused there, so it goes on from just there, with nothing added. Without at, from its start. Sent once the server has the playlist, and with no reply being said on the phone, which the
        music would cut off. Answered by player_done)
    call  {"id": ..., "number": ..., "until": ..., "name"?: ...}  (call a number, once the user has said a clear yes to that very one.
        number: its digits as they're dialled in the UK, "01914980123", and no other form. The app holds it to its own
        rule, the same as phone_numbers.may_call. until: when it stops counting, CALL_COUNTS after it was sent, in whole
        seconds since 1970, as the alarms' due is: one held up by a bad signal mustn't ring somebody later. name: whose it is, for the notification it may have to wait in. Never
        sent to a phone whose app is older than CALLS_APP. Answered by call_done, within CALL_WAIT as the user may first
        be asked to allow the app to call. Never logged)
    restart

The handshake comes first, and proves the satellite's password to the brain and the
brain's to the satellite, without the password itself ever being sent:

    hello  {name, hostname, sample_rate, unclean, nonce, speaker?, push_to_talk?, machine?,
            saves_notes?, media_controls?, opens?, system_volume?, approves?,
            conversations?, fresh?, slept?, wake_word?, wake_stand_in?, checks_voice?, feishin?,
            app?, drive?, version?, updates?, update_format?}    (satellite; slept:
            true when its computer has slept since the brain last let it in; wake_word: what
            it is listening for, e.g. "Hey Jarvis", said only by one which listens for a wake
            word, with wake_stand_in: true when that is openWakeWord's stand-in for a wake
            word it has no model of, and checks_voice: true or false, whether it has a trained
            voice check, said either way by one which listens for a wake word; feishin:
            true when its app can drive Feishin on its computer; app: the number of a phone's own
            app, a whole number from 1; drive: one of DRIVES, said only by a phone and only on a
            drive - in the car it listens for its wake word, so it says that and not push_to_talk,
            and on a walk it is pressed to talk as ever; version: the
            40-digit commit its code is, updates: true and update_format: "zip" or "bundle", said
            only together with a version; the version is said alone by a satellite which can't update)
    challenge  {nonce, proof}    (brain; or refused, and the connection is closed)
    proof  {proof}    (satellite, once the brain's proof is right)
    ready, or refused    (brain)

The update messages are FROZEN, for ever: the hello's version, updates and update_format, and

    update_offer  {"id": ..., "version": ..., "format": "zip"|"bundle", "size": ..., "chunks": ...,
        "proof": ..., "retry": ...}  (brain: an update to install; proof is an HMAC-SHA256 keyed with
        the satellite's password, over the archive and the commit id and bound to this connection's
        two handshake nonces)
    update_chunk  {"id": ..., "index": ...}  (brain; payload: the next UPDATE_CHUNK bytes of the archive)
    update_end  {"id": ...}  (brain: the last chunk has been sent)
    update_installing  {"version": ...}  (satellite: the proof is right and it is installing)
    update_result  {"version": ..., "ok": true|false, "error"?: ..., "needs_you"?: ...}  (satellite:
        how it went, once it is back on the brain)

They are frozen because the satellite which most needs updating is an old one, running code from
before whatever the brain has learnt since: any newer brain must always be able to update any older
satellite which can update at all, and so neither side may ever change what these mean. A test
(FROZEN_UPDATE_MESSAGES) pins them.
"""

import hmac
import json
import logging
import math
import re
import secrets
import unicodedata
from typing import BinaryIO, Callable, Dict, Optional, Tuple

from voice_assistant.machine import MACHINES

logger = logging.getLogger(__name__)

# The longest a line of JSON may be, so neither side can be kept reading for ever.
MAX_LINE = 4096

# The most audio one message may carry - 10 seconds of it.
MAX_AUDIO = 10 * 16000 * 2

# The longest Spotify speaker name a hello may carry, e.g. "Bedroom Pi".
MAX_SPEAKER = 64

# The longest wake word a hello may carry, e.g. "Hey Jarvis".
MAX_WAKE_WORD = 64

# The buttons of Windows' media controls a satellite passes on, as media's action.
MEDIA_ACTIONS = ("play", "pause", "next", "previous")

# The things a satellite can be told to do on its computer, as computer's action.
COMPUTER_ACTIONS = ("open", "open_url", "close", "close_front", "hide", "hide_front", "volume", "mic", "power")

# The things a satellite can be told to do in Feishin, as feishin's action.
FEISHIN_ACTIONS = ("play_songs", "add_songs", "pause", "resume", "next", "previous", "jump", "seek", "volume", "shuffle",
                   "repeat")

# The most song ids one play_songs or add_songs may carry, and the most a feishin_state's queue
# window may - a line of JSON is only MAX_LINE long, which this many Navidrome ids (22 characters
# each) leave room in.
FEISHIN_CHUNK = 100
FEISHIN_WINDOW = 100

# Why a feishin couldn't be done, as feishin_done's problem.
FEISHIN_PROBLEMS = ("closed", "remote_off", "refused", "signed_out", "failed")

# The ways Feishin repeats, as the state's repeat and repeat's mode.
FEISHIN_REPEATS = ("off", "track", "all")

# What can be wrong with a satellite's microphone, as microphone's problem - each also the kind
# of its sentence in app_menu.REASONS, which the satellite's own icon says.
MIC_PROBLEMS = ("mic_refused", "mic_silent")

# The power words a Mac does itself, as computer's kind with the action "power".
POWER_KINDS = ("sleep", "lock", "screen_off", "off", "restart")

# How the user is travelling with a phone on a drive, as its hello's drive.
DRIVES = ("car", "walk")

# What a phone says of its drive.
DRIVE_MESSAGES = ("drive_key", "drive_ask", "drive_start", "drive_pause", "drive_resume", "drive_end", "drive_ending")

# The first app of a phone's which answers a where and an open_journey, and how long each is waited for, in seconds.
JOURNEYS_APP = 7
WHERE_WAIT = 4.0
# Why a phone can't say where it is, as here's problem.
WHERE_PROBLEMS = ("off", "refused", "none")
# The map apps a journey is opened in, the ways of travelling it's opened for, and what came of it.
JOURNEY_APPS = ("waze", "maps")
JOURNEY_WAYS = ("driving", "walking", "cycling", "transit")
JOURNEY_SHOWN = ("open", "notification", "none", "dropped")
# The longest place a here may name, in characters.
MOST_PLACE = 120

# The first app of a phone's which knows the player messages, and how long each is waited for, in seconds. A playlist has
# 12 seconds there to begin in.
PLAYER_APP = 8
PLAYER_WAIT = 3.0
PLAYLIST_WAIT = 13.5
# What a player is told to do, and why it couldn't be done, as player_done's problem.
PLAYER_ACTIONS = ("play", "pause", "next", "previous", "seek")
PLAYER_PROBLEMS = ("refused", "no_player", "not_seen", "not_allowed", "dropped")
# The longest name of a song, an artist, an album or an app which is taken from a phone, in characters.
MOST_PLAYER_NAME = 200

# The first app of a phone's which calls a number, how long the message counts, in seconds, and how long what came of it is
# waited for: the phone gives the user 20 to allow it the first time, and then sees for 5 whether the call begins.
CALLS_APP = 8
CALL_COUNTS = 8
CALL_WAIT = 27.0
CALL_DID = ("calling", "dialler", "notification", "refused", "none", "dropped", "late")

# How much of a file one wake_file carries - well inside MAX_AUDIO, which caps every payload.
WAKE_PIECE = 256 * 1024

# The most devices a bluetooth may list, far more than a phone is paired with, and what each one's id is.
MOST_BLUETOOTH = 50
BLUETOOTH_ID = re.compile(r"[0-9a-f]{16}")

# The kinds of thing a satellite can open, as the kind of each entry in its apps.
APP_KINDS = ("app", "epic", "steam")

# What a nonce is: 32 hex digits, as secrets.token_hex(16) makes. Written out rather than
# tried with int(nonce, 16), which lets through digits of other scripts, and spaces.
NONCE = re.compile(r"[0-9a-fA-F]{32}")


# What a commit id is: git's 40 lowercase hex digits.
COMMIT = re.compile(r"[0-9a-f]{40}")

# The ways a satellite can be updated, as its hello's update_format.
UPDATE_FORMATS = ("zip", "bundle")

# How much of an update one update_chunk carries - well inside MAX_AUDIO, which caps every payload.
UPDATE_CHUNK = 256 * 1024

# The largest update archive either side will take, so neither can be made to store for ever.
UPDATE_MOST = 64 * 1024 * 1024

# The longest an update_result's error may be, in characters, so it fits a line.
MOST_UPDATE_ERROR = 300

# The update messages and their fields: "fields" always there, "optional" there sometimes,
# "payload" whether audio-style bytes follow. FROZEN: changing any of it breaks every satellite
# in the house, as an old one can only be updated by a brain which still means the same.
FROZEN_UPDATE_MESSAGES = {
    "hello": {"fields": (), "optional": ("version", "updates", "update_format"), "payload": False},
    "update_offer": {"fields": ("id", "version", "format", "size", "chunks", "proof", "retry"),
                     "optional": (), "payload": False},
    "update_chunk": {"fields": ("id", "index"), "optional": (), "payload": True},
    "update_end": {"fields": ("id",), "optional": (), "payload": False},
    "update_installing": {"fields": ("version",), "optional": (), "payload": False},
    "update_result": {"fields": ("version", "ok"), "optional": ("error", "needs_you"), "payload": False},
}


class ProtocolError(Exception):
    """Something arrived which isn't a message."""


def send(stream: BinaryIO, kind: str, payload: bytes = b"", /, **fields):
    """
    Sends one message.

    Args:
        stream: The connection, as a file - socket.makefile("rwb").
        kind: What it is, e.g. "audio".
        payload: Audio to go with it.
        fields: Anything else it carries, e.g. text="Pause". The arguments above are
            positional only, so a field may share a name with one - as play_stream's
            "kind" does.
    """
    message = {"type": kind, **fields}
    if payload:
        message["bytes"] = len(payload)
    stream.write(json.dumps(message).encode() + b"\n" + payload)
    stream.flush()


def receive(stream: BinaryIO) -> Tuple[Dict, bytes]:
    """
    Waits for the next message.

    Args:
        stream: The connection, as a file.

    Returns:
        The message, and the audio which came with it - empty if none did.

    Raises:
        ConnectionError: The other side has gone.
        ProtocolError: What arrived wasn't a message.
    """
    line = stream.readline(MAX_LINE + 1)
    if not line:
        raise ConnectionError("The connection was closed")
    if not line.endswith(b"\n"):
        raise ProtocolError("A message was too long, or cut short")
    try:
        message = json.loads(line)
    except ValueError as e:
        raise ProtocolError(f"Not a message: {line[:80]!r}") from e
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError(f"Not a message: {line[:80]!r}")
    size = message.get("bytes", 0)
    if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_AUDIO:
        raise ProtocolError(f"Can't take {size!r} bytes of audio in one message")
    payload = stream.read(size) if size else b""
    if len(payload) != size:
        raise ConnectionError("The connection was closed part way through a message")
    return message, payload


class Refused(Exception):
    """The other side couldn't prove the password, or the brain doesn't know the satellite."""


class WrongPassword(Refused):
    """
    The satellite's password isn't the one the brain has for it, as the satellite finds out:
    the brain's proof doesn't match, or the brain refused the satellite's own.
    """


class UnknownSatellite(Refused):
    """The brain has no satellite of the name the satellite gave, as the satellite finds out."""


# What a WrongPassword says, whichever way the satellite found out.
WRONG_PASSWORD = "This satellite's password isn't the one the brain has for it"


def proof(password: str, role: str, first: str, second: str) -> str:
    """
    Proves the password without sending it.

    Args:
        password: The satellite's password.
        role: Who is proving it, "brain" or "satellite". Part of what is signed, so
            one side's proof can't be replayed back to it as the other's.
        first: The nonce of whoever is being proved to.
        second: The nonce of whoever is proving.

    Returns:
        The HMAC-SHA256 of the three, in hex.
    """
    message = f"{role}|{first}|{second}".encode()
    return hmac.new(password.encode(), message, "sha256").hexdigest()


def update_proof(password: str, satellite_nonce: str, brain_nonce: str, version: str, format: str,
                 archive: bytes) -> str:
    """
    Proves an update archive came from the brain this satellite is connected to.

    Args:
        password: The satellite's password.
        satellite_nonce: The satellite's nonce from this connection's handshake.
        brain_nonce: The brain's nonce from the same handshake. Binding both means a proof
            recorded on one connection is no good on another.
        version: The commit id the archive brings the satellite to.
        format: The archive's format, one of UPDATE_FORMATS.
        archive: The archive's bytes.

    Returns:
        The HMAC-SHA256 in hex, keyed with the password, over the nonces, version, format
        and the archive's length, then the archive itself. It starts "update|", which a
        handshake proof never does, so neither can stand in for the other.
    """
    message = hmac.new(password.encode(), digestmod="sha256")
    message.update(f"update|{satellite_nonce}|{brain_nonce}|{version}|{format}|{len(archive)}|".encode())
    # Fed in pieces so a large archive isn't copied to make one message.
    view = memoryview(archive)
    for start in range(0, len(view), UPDATE_CHUNK):
        message.update(view[start:start + UPDATE_CHUNK])
    return message.hexdigest()


def _expect(stream: BinaryIO, kind: str, *fields: str, refused: Callable[[], Refused]) -> Dict:
    """
    Receives the next message, which has to be this kind with these fields as strings.
    The brain refusing instead raises what refused makes: what its refusal means at this
    point. Made only then, as an exception kept by the frame it is raised through keeps that
    frame, and the connection it holds, from being let go when the exception is.
    """
    message, _ = receive(stream)
    if message["type"] == "refused":
        raise refused()
    if message["type"] != kind or not all(isinstance(message.get(f), str) for f in fields):
        raise ProtocolError(f"Expected {kind}, not {message['type']}")
    return message


def greet(stream: BinaryIO, name: str, hostname: str, password: str, sample_rate: int, unclean: bool,
          speaker: Optional[str] = None, push_to_talk: bool = False, machine: Optional[str] = None,
          saves_notes: bool = False, media_controls: bool = False, opens: bool = False,
          system_volume: bool = False, approves: bool = False, conversations: bool = False,
          version: Optional[str] = None, update_format: Optional[str] = None,
          fresh: bool = False, feishin: bool = False, slept: bool = False,
          wake_word: Optional[str] = None, wake_stand_in: bool = False,
          checks_voice: Optional[bool] = None, prove: bool = True) -> Tuple[str, str]:
    """
    The satellite's side of the handshake.

    Args:
        stream: The connection, as a file.
        name: This satellite's name, e.g. "bedroom".
        hostname: The machine it runs on.
        password: Its password.
        sample_rate: What its speaker plays at.
        unclean: Whether it restarted without being asked to.
        speaker: The Spotify Connect speaker it plays Spotify on, e.g. "Bedroom Pi" -
            left out of the hello if None.
        push_to_talk: Whether this satellite records on a press of a key, not on a wake
            word - left out of the hello if False.
        machine: What kind of computer it runs on, one of machine.MACHINES - left out
            of the hello if None.
        saves_notes: Whether it can save a note in a Downloads folder - left out of the
            hello if False.
        media_controls: Whether this satellite shows its music in Windows' media
            controls, and passes on their buttons - left out of the hello if False.
        opens: Whether it can open and close things on its computer - left out of the
            hello if False.
        system_volume: Whether it can set its computer's own volume - left out of the
            hello if False.
        approves: Whether it can ask the user's OK to a big action and send back the
            answer - left out of the hello if False.
        conversations: Whether it knows a conversation's messages - open recordings, the
            conversation on and off, and cut_in and echo_ready - left out of the hello if False.
        version: The commit its code is - left out of the hello if None. updates and
            update_format go with it only if update_format is given too.
        update_format: How it can be updated, one of UPDATE_FORMATS - see version.
        fresh: Whether this is its first connection to the brain since its process started,
            which is what has the brain play it the ready sound - left out of the hello if False.
        feishin: Whether it can drive Feishin on its computer - left out of the hello if False.
        slept: Whether its computer has slept since the brain last let it in, which is why that
            connection went - left out of the hello if False.
        wake_word: What it is listening for, e.g. "Hey Jarvis" - left out of the hello if
            None, as for a satellite pressed to talk.
        wake_stand_in: Whether that is openWakeWord's stand-in, for a wake word it has no
            model of - left out of the hello if False, or with no wake word.
        checks_voice: Whether it has a trained voice check, so a wake word counts only in the
            user's voice - said as true or false, and left out of the hello if None, as
            for a satellite pressed to talk.
        prove: Whether to go on, once the brain has proved it knows the password, to prove
            it back and be let in. False stops there, for a check of the password which
            mustn't become a connected satellite - see pairing.py - and leaves the brain
            waiting for a proof which never comes.

    Returns:
        The satellite's nonce and the brain's, in that order: this connection's, which an
        update's proof is bound to.

    Raises:
        UnknownSatellite: The brain refused the hello, as it does a name it doesn't know.
        WrongPassword: The brain's proof of the password isn't what this satellite's
            password makes it - in which case nothing of the satellite's has been given
            away - or the brain refused the satellite's own proof. Either way the two
            passwords differ, and it is nearly always the satellite's which is wrong or old.
        ProtocolError, ConnectionError: As receive does.
    """
    nonce = secrets.token_hex(16)
    # Only when there is one, so the hello is just what it was before speakers were said.
    extra = {"speaker": speaker} if speaker is not None else {}
    # Likewise, so the hello of a satellite which listens for a wake word is unchanged.
    if push_to_talk:
        extra["push_to_talk"] = True
    # And these six, so a brain from before them is sent the hello it always was.
    if machine is not None:
        extra["machine"] = machine
    if saves_notes:
        extra["saves_notes"] = True
    if media_controls:
        extra["media_controls"] = True
    if opens:
        extra["opens"] = True
    if system_volume:
        extra["system_volume"] = True
    if approves:
        extra["approves"] = True
    if conversations:
        extra["conversations"] = True
    # Only when it is, so the hello of a satellite which has been connected before is as it was.
    if fresh:
        extra["fresh"] = True
    if slept:
        extra["slept"] = True
    # What it really listens for, so the brain takes that off the front of what it hears
    # and the settings page says it - a brain from before these goes by its own wake word.
    if wake_word is not None:
        extra["wake_word"] = wake_word
        if wake_stand_in:
            extra["wake_stand_in"] = True
    # Either way, as "none" isn't what a satellite from before this was said means by silence.
    if checks_voice is not None:
        extra["checks_voice"] = checks_voice
    if feishin:
        extra["feishin"] = True
    # The version whenever there is one, so the brain knows a satellite's commit even if it
    # can't update itself; updates and update_format only when it can.
    if version is not None:
        extra["version"] = version
    if version is not None and update_format is not None:
        extra["updates"] = True
        extra["update_format"] = update_format
    send(stream, "hello", name=name, hostname=hostname, sample_rate=sample_rate,
         unclean=unclean, nonce=nonce, **extra)
    # The brain refuses a hello only for its name: it hasn't seen anything of the password yet.
    challenge = _expect(stream, "challenge", "nonce", "proof",
                        refused=lambda: UnknownSatellite(f"The brain doesn't know a satellite called {name}"))
    expected = proof(password, "brain", nonce, challenge["nonce"])
    if not hmac.compare_digest(expected, challenge["proof"]):
        raise WrongPassword(WRONG_PASSWORD)
    if not prove:
        return nonce, challenge["nonce"]
    send(stream, "proof", proof=proof(password, "satellite", challenge["nonce"], nonce))
    _expect(stream, "ready", refused=lambda: WrongPassword(WRONG_PASSWORD))
    return nonce, challenge["nonce"]


def admit(stream: BinaryIO, password_for: Callable[[str], Optional[str]]) -> Dict:
    """
    The brain's side of the handshake.

    Args:
        stream: The connection, as a file.
        password_for: Looks a satellite's password up by name - None if unknown.

    Returns:
        The hello's name, hostname, sample_rate and unclean, its speaker - None if
        it doesn't say one, as a satellite from before speakers were said doesn't -
        whether it is push-to-talk and whether it has Windows' media controls, each False
        if it doesn't say, its machine, one of machine.MACHINES, and whether it saves
        notes. The last two are None and False if the hello leaves them out or says what
        makes no sense, which never keeps a satellite out: they are extras. So are whether
        it opens things, whether it has system volume, whether it approves and whether it
        knows conversations, whether this is its first connection since it started (fresh),
        whether its computer has slept since it was last let in (slept)
        and whether it can drive Feishin, each False in the same cases. What it is listening
        for (wake_word), None if it doesn't say or says what can't be a wake word, and whether
        that is a stand-in (wake_stand_in), False in the same cases and with no wake word.
        Whether it has a trained voice check (checks_voice), None if it doesn't say either way.
        The number of its app (app), None if it doesn't say or says what can't be one.
        How the user is travelling with it (drive), one of DRIVES, None if it doesn't say, says
        anything else or isn't a phone.
        Also its version (None unless it
        is a commit id), whether it updates (False unless it has a version and an
        update_format), its update_format (one of UPDATE_FORMATS, else None) and the
        handshake's nonces, (satellite's, brain's).

    Raises:
        Refused: The satellite is unknown or got the password wrong. It has been told so.
        ProtocolError, ConnectionError: As receive does.
    """
    hello, _ = receive(stream)
    nonce = hello.get("nonce")
    name = hello.get("name")
    hostname = hello.get("hostname")
    sample_rate = hello.get("sample_rate")
    unclean = hello.get("unclean")
    push_to_talk = hello.get("push_to_talk", False)
    media_controls = hello.get("media_controls", False)
    if (hello["type"] != "hello" or not isinstance(name, str) or not isinstance(hostname, str)
            or isinstance(sample_rate, bool) or not isinstance(sample_rate, int)
            or not isinstance(unclean, bool) or not isinstance(push_to_talk, bool)
            or not isinstance(media_controls, bool)
            or not isinstance(nonce, str) or not NONCE.fullmatch(nonce)):
        raise ProtocolError("Expected a hello")
    password = password_for(name)
    if password is None:
        send(stream, "refused")
        raise Refused(f"No satellite called {name}")
    brain_nonce = secrets.token_hex(16)
    send(stream, "challenge", nonce=brain_nonce, proof=proof(password, "brain", nonce, brain_nonce))
    reply, _ = receive(stream)
    if (reply["type"] != "proof" or not isinstance(reply.get("proof"), str)
            or not hmac.compare_digest(proof(password, "satellite", brain_nonce, nonce), reply["proof"])):
        send(stream, "refused")
        raise Refused(f"{name} got the password wrong")
    send(stream, "ready")
    speaker = _speaker(hello.get("speaker"))
    if speaker is None and "speaker" in hello:
        logger.warning(f"{name} said a Spotify speaker which can't be one, so plays on the brain's "
                       f"own speaker name: {ascii(hello['speaker'])[:80]}")
    machine = hello.get("machine")
    if machine is not None and machine not in MACHINES:
        logger.warning(f"{name} said a kind of machine the brain doesn't know, so it's taken as unknown: "
                       f"{ascii(machine)[:80]}")
        machine = None
    saves_notes = hello.get("saves_notes", False)
    if not isinstance(saves_notes, bool):
        logger.warning(f"{name} said whether it saves notes in a way which makes no sense, so it's taken "
                       f"as not: {ascii(saves_notes)[:80]}")
        saves_notes = False
    opens = _flag(name, hello, "opens", "opens things")
    system_volume = _flag(name, hello, "system_volume", "has system volume")
    approves = _flag(name, hello, "approves", "approves")
    conversations = _flag(name, hello, "conversations", "knows conversations")
    fresh = _flag(name, hello, "fresh", "has only just started")
    slept = _flag(name, hello, "slept", "slept")
    wake_word = _plain(hello.get("wake_word"), MAX_WAKE_WORD)
    if wake_word is None and hello.get("wake_word") is not None:
        logger.warning(f"{name} said a wake word which can't be one, so the brain goes by its own for it: "
                       f"{ascii(hello['wake_word'])[:80]}")
    # Read whatever the wake word was, so one which makes no sense is still logged.
    wake_stand_in = _flag(name, hello, "wake_stand_in", "is on a stand-in wake word") and wake_word is not None
    checks_voice = hello.get("checks_voice")
    if checks_voice is not None and not isinstance(checks_voice, bool):
        logger.warning(f"{name} said whether it has a voice check in a way which makes no sense, so it's taken "
                       f"as not said: {ascii(checks_voice)[:80]}")
        checks_voice = None
    feishin = _flag(name, hello, "feishin", "can drive Feishin")
    app = hello.get("app")
    if app is not None and not (_whole(app) and app >= 1):
        logger.warning(f"{name} said a number for its app which can't be one, so it's taken as not said: "
                       f"{ascii(app)[:80]}")
        app = None
    drive = hello.get("drive")
    if drive is not None and (machine != "phone" or drive not in DRIVES):
        logger.warning(f"{name} said it is on a drive which the brain doesn't know, or which only a phone goes "
                       f"on, so it's taken as not said: {ascii(drive)[:80]}")
        drive = None
    version = hello.get("version")
    if version is not None and not (isinstance(version, str) and COMMIT.fullmatch(version)):
        logger.warning(f"{name} said a version which isn't a commit, so it's taken as unknown: "
                       f"{ascii(version)[:80]}")
        version = None
    update_format = hello.get("update_format")
    if update_format is not None and update_format not in UPDATE_FORMATS:
        logger.warning(f"{name} said a way of updating the brain doesn't know, so it's taken as none: "
                       f"{ascii(update_format)[:80]}")
        update_format = None
    updates = _flag(name, hello, "updates", "updates")
    if version is None or update_format is None:
        updates = False
    return {"name": name, "hostname": hostname, "sample_rate": sample_rate, "unclean": unclean,
            "speaker": speaker, "push_to_talk": push_to_talk, "machine": machine, "saves_notes": saves_notes,
            "media_controls": media_controls, "opens": opens, "system_volume": system_volume,
            "approves": approves, "conversations": conversations, "fresh": fresh, "slept": slept,
            "wake_word": wake_word, "wake_stand_in": wake_stand_in, "checks_voice": checks_voice,
            "feishin": feishin, "app": app, "drive": drive,
            "version": version,
            "updates": updates, "update_format": update_format, "nonces": (nonce, brain_nonce)}


def _number(value) -> bool:
    """Whether this is a finite number which isn't negative - not a bool, and not the NaN or infinity JSON lets in."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def parse_here(raw: Dict) -> Dict:
    """
    Checks where a phone said it is, as a here carries it.

    Args:
        raw: The message's fields, which may be anything at all.

    Returns:
        {"latitude", "longitude", "accuracy" (None if it isn't said), "age", and "place" and "town" if there are any} with
        nothing but those, or {"problem": one of WHERE_PROBLEMS}, which is "none" for what makes no sense.
    """
    problem = raw.get("problem")
    if problem is not None:
        return {"problem": problem if problem in WHERE_PROBLEMS else "none"}
    latitude, longitude, age = raw.get("latitude"), raw.get("longitude"), raw.get("age")
    if not (_within(latitude, 90) and _within(longitude, 180) and _number(age)):
        return {"problem": "none"}
    accuracy = raw.get("accuracy")
    here = {"latitude": float(latitude), "longitude": float(longitude),
            "accuracy": float(accuracy) if _number(accuracy) else None, "age": float(age)}
    place = _plain(raw.get("place"), MOST_PLACE)
    if place is not None:
        here["place"] = place
    town = _plain(raw.get("town"), MOST_PLACE)
    if town is not None:
        here["town"] = town
    return here


def parse_player(raw: Dict) -> Dict:
    """
    Checks what a phone said of the music on it, as a player carries it.

    Args:
        raw: The message's fields, which may be anything at all.

    Returns:
        {"access": False} if it may not see what plays, {"access": True, "app": None} if there is no player, or else
        {"access": True, "app", "symfonium", "title", "artist", "album", "duration", "position", "playing", "hushed"}, with
        the duration and position in milliseconds. A name or a duration which isn't known, or makes no sense, is None,
        a position 0, and an app which makes none is no player. With "paused_for", in milliseconds too, for music which is
        paused, if it said for how long.
    """
    if raw.get("access") is not True:
        return {"access": False}
    app = _plain(raw.get("app"), MOST_PLAYER_NAME)
    if app is None:
        return {"access": True, "app": None}
    duration, position, paused = raw.get("duration"), raw.get("position"), raw.get("paused_for")
    known = {"paused_for": int(paused)} if raw.get("playing") is not True and _number(paused) else {}
    return {"access": True, "app": app, "symfonium": raw.get("symfonium") is True,
            "title": _name(raw.get("title")), "artist": _name(raw.get("artist")), "album": _name(raw.get("album")),
            "duration": int(duration) if _number(duration) and duration >= 1 else None,
            "position": int(position) if _number(position) else 0,
            "playing": raw.get("playing") is True, "hushed": raw.get("hushed") is True, **known}


def _name(said) -> Optional[str]:
    """
    A song's, artist's or album's name, or None if there is none. Unlike _plain it keeps one with a character in it which
    can't be seen, as some languages and emojis are written with them, and only takes out what would break a line.
    """
    if not isinstance(said, str):
        return None
    kept = "".join(" " if unicodedata.category(each) in ("Cc", "Cs", "Zl", "Zp") else each for each in said)
    return " ".join(kept[:MOST_PLAYER_NAME].split()) or None


def _within(value, most: int) -> bool:
    """Whether this is a finite number from -most to most, as a latitude is with 90."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and -most <= value <= most)


def _whole(value) -> bool:
    """Whether this is an int, which a bool isn't."""
    return isinstance(value, int) and not isinstance(value, bool)


def parse_feishin_state(raw) -> Optional[Dict]:
    """
    Checks what a satellite said Feishin is doing, as feishin_state carries it.

    Args:
        raw: The message's state, which may be anything at all.

    Returns:
        A copy of it with nothing but what the state holds - {"song": {"id", "title", "artist",
        "album", "duration"} or None, "playing", "position", "volume", "shuffle", "repeat", "queue",
        "index", "start", "length"} - or None if any of it is missing or the wrong type, a position or
        duration is negative or not a finite number, the volume isn't 0 to 100 or None (not known
        yet: Feishin says its volume only once it changes), the repeat isn't one
        of FEISHIN_REPEATS, the queue holds more than FEISHIN_WINDOW ids, the index isn't a place in
        the queue (0 for an empty one), the start or length is negative, or the window isn't within
        the whole queue (start plus its ids more than length). The caller
        tells "no connection" (the raw state None) from this itself.
    """
    if not isinstance(raw, dict):
        return None
    song = raw.get("song")
    if song is not None:
        if not isinstance(song, dict) or not all(isinstance(song.get(key), str) for key in ("id", "title", "artist", "album")):
            return None
        if not song["id"] or not _number(song.get("duration")):
            return None
        song = {key: song[key] for key in ("id", "title", "artist", "album", "duration")}
    queue = raw.get("queue")
    index = raw.get("index")
    start = raw.get("start")
    length = raw.get("length")
    volume = raw.get("volume")
    if (not isinstance(raw.get("playing"), bool) or not isinstance(raw.get("shuffle"), bool)
            or not _number(raw.get("position"))
            or (volume is not None and (not _whole(volume) or not 0 <= volume <= 100))
            or raw.get("repeat") not in FEISHIN_REPEATS
            or not isinstance(queue, list) or not all(isinstance(each, str) for each in queue)
            or len(queue) > FEISHIN_WINDOW
            or not _whole(index) or not 0 <= index < max(len(queue), 1)
            or not _whole(start) or not _whole(length) or start < 0 or start + len(queue) > length):
        return None
    return {"song": song, "playing": raw["playing"], "position": raw["position"], "volume": volume,
            "shuffle": raw["shuffle"], "repeat": raw["repeat"], "queue": list(queue), "index": index,
            "start": start, "length": length}


def _flag(name: str, hello: Dict, key: str, meaning: str) -> bool:
    """
    A true-or-false extra of a hello, False if it's left out or isn't one, so a
    satellite is never kept out by it.

    Args:
        name: The satellite's name, for the warning.
        hello: The hello.
        key: The field's name.
        meaning: What it says, for the warning, e.g. "opens things".

    Returns:
        What the hello says, or False.
    """
    said = hello.get(key, False)
    if not isinstance(said, bool):
        logger.warning(f"{name} said whether it {meaning} in a way which makes no sense, so it's taken "
                       f"as not: {ascii(said)[:80]}")
        return False
    return said


def _speaker(said) -> Optional[str]:
    """
    The Spotify speaker a hello says, if it makes sense as one - else None, so a
    satellite is never kept out by what's only an extra, which is shown on the page.

    Args:
        said: The hello's speaker, which may be anything at all.

    Returns:
        It, if it's text of 1 to MAX_SPEAKER characters with no control characters or
        line breaks in it - a newline, say - else None.
    """
    return _plain(said, MAX_SPEAKER, blank=True)


def _plain(said, most: int, blank: bool = False) -> Optional[str]:
    """
    A name or phrase a hello says, if it makes sense as one - else None, so a satellite is
    never kept out by what's only an extra, which is shown on the page.

    Args:
        said: What the hello says, which may be anything at all.
        most: The most characters it may have.
        blank: Whether one of nothing but spaces will do.

    Returns:
        It, if it's text of 1 to `most` characters with no control characters or line
        breaks in it - a newline, say - else None.
    """
    if not isinstance(said, str) or not 1 <= len(said) <= most or not (blank or said.strip()):
        return None
    for character in said:
        category = unicodedata.category(character)
        # The line and paragraph separators (U+2028 and U+2029) are in Z, not C, but end
        # a line just as a newline does.
        if category.startswith("C") or category in ("Zl", "Zp"):
            return None
    return said
