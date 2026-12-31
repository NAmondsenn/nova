"""
Remote Module.

The brain's view of one satellite - see docs/decisions/0006, and satellite.py for the
other end. Everything Nova plays and hears goes through a satellite now, as it went
through the Pi's own speaker and microphone when Nova ran there: RemoteSpeaker offers
what speaker.py's Speaker offered, sending each sound to the satellite to play, and
each wake word arrives with an AudioFeed of what the user says, which
record_until_silence reads as it read the microphone.

One RemoteSatellite is one connection. When the satellite goes, everything waiting on
it ends - every playback is done and every feed ended - so nothing on the brain is left
waiting for a satellite which isn't there.
"""

import base64
import collections
import itertools
import json
import logging
import math
import os
import queue
import threading
from time import monotonic, time as wall_clock
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np

from voice_assistant import protocol
from voice_assistant.notes import MOST_TITLE
from voice_assistant.recording import MAX_FEED_SECONDS, MAX_TURN_FEED_SECONDS, AudioFeed

logger = logging.getLogger(__name__)

# How long hearing nothing at all from a satellite means it has gone: three of the pings
# it sends every 5 seconds (see satellite_link.py) missed. A satellite which loses its
# power never closes its connection, which would otherwise leave its session waiting.
SILENT_FOR = 15.0

# The most of a stream one message carries, in seconds of it - small, so the satellite
# starts on a reply as soon as its first words are made, and even music in stereo is
# far inside protocol.MAX_AUDIO.
PIECE_SECONDS = 0.1

# The most characters of a track, artist or album sent in a now_playing, so that even one
# all in characters JSON writes as 12 bytes each, three times over, is inside
# protocol.MAX_LINE.
MOST_TEXT = 100

# What send_now_playing is given for a cover which is as it was.
UNCHANGED = object()

# Playback ids, counted across every connection rather than from 1 on each. A satellite
# reports a sound's end on whichever link it has by then, so after it reconnects a late
# "played" for the old link's "1" would otherwise finish the new link's "1".
_playback_ids = itertools.count(1)

# How long to wait for a satellite to say it has saved a note, in seconds. It writes one
# small file, so a satellite which hasn't said by now is not going to.
NOTE_WAIT = 5.0

# How long to wait for a satellite to say it has done what a computer request asked, in
# seconds. Opening or closing a window is quick, so one that hasn't said by now is not going to.
COMPUTER_WAIT = 5.0

# How long to wait for a satellite to say it has done what a feishin request asked, in seconds.
# Feishin answers at once; opening it first is why a caller which may need to passes longer.
FEISHIN_WAIT = 10.0

# How many withdrawn approvals' ids a satellite remembers.
WITHDRAWN_REMEMBERED = 50

# The most apps, and the most windows, taken from a satellite's list, and the longest an app's
# id and any name may be. More than a person has on a computer, so the cap is only a guard.
MOST_APPS = 3000
MOST_WINDOWS = 200
MOST_APP_ID = 64
MOST_NAME = 200
# The longest key or signature of a phone's which is decoded, in base64's characters: many times a P-256 one.
MOST_ENCODED = 1000

# The most of a note's title which is sent. A title is in a line of JSON, which may only be
# protocol.MAX_LINE long, and takes up to 12 bytes a character there (an emoji, escaped as
# two surrogates): 320 of them still fit. The satellite cuts the title to MOST_TITLE once
# it's made safe, which removes slashes and the like first, so more than that is sent.
MOST_TITLE_SENT = 4 * MOST_TITLE

# How much of an update's chunk is written to the satellite at once, in bytes. Each write has
# the connection's own time limit (SOCKET_TIMEOUT where the brain serves it), and a chunk of
# protocol.UPDATE_CHUNK in one write needs a link of over 1 Mbit/s to go in it: slower, and the
# satellite was dropped and offered the update again, for ever. In these slices a link which
# carries 64 kbit/s takes it, only slowly. The satellite reads the same message whichever way
# it is written, and waits for more of one for as long as more keeps coming.
UPDATE_SLICE = 16 * 1024

# Numbers for the notes the brain asks a satellite to save, counted for as long as the
# brain runs for the reason _playback_ids is, so a late answer from the last connection
# is never taken for one to a note on this.
_note_ids = itertools.count(1)

# Numbers for the updates the brain sends a satellite, counted for the same reason, so a
# late answer about the last connection's update is never taken for one about this.
_update_ids = itertools.count(1)

# The most reasons a satellite may give for an update needing the user, and the longest
# each part of one - a satellite is not trusted to keep the settings page short.
MOST_NEEDS_YOU = 3
MOST_NEEDS_YOU_TEXT = 200

# Numbers for the requests the brain makes of a satellite's computer, counted for the same reason.
_computer_ids = itertools.count(1)

# Numbers for the requests the brain makes of Feishin through a satellite, counted for the same reason.
_feishin_ids = itertools.count(1)

# Numbers for what the brain asks a phone about journeys, counted for the same reason.
_journey_ids = itertools.count(1)

# The same for what it asks and says of the music on a phone.
_player_ids = itertools.count(1)
# And for the numbers one is asked to call.
_call_ids = itertools.count(1)

# The most characters of each name of a song sent to a phone, and of a playlist's, so that all four in characters JSON writes
# as 12 bytes each still fit protocol.MAX_LINE. The phone takes one as long as this for the start of a longer one.
MOST_SONG_NAME = 80
MOST_PLAYLIST_NAME = 60

# Numbers for the answers the brain asks a satellite to send, said with listen and with
# the stop_listening which ends one - "listen-1" on, never a satellite's "wake-1", and
# counted for as long as the brain runs, so none comes round again.
_listen_ids = itertools.count(1)


def _decoded(text) -> bytes:
    """What a message carries as base64 - or nothing, for what isn't any or is far longer than a key or signature is."""
    if not isinstance(text, str) or len(text) > MOST_ENCODED:
        return b""
    try:
        return base64.b64decode(text, validate=True)
    except ValueError:
        return b""


def _as_16_bit(audio: np.ndarray) -> bytes:
    """float32 samples as the 16-bit little-endian ones the satellite plays, channels interleaved."""
    return np.clip(audio * 32768, -32768, 32767).astype("<i2").tobytes()


def _with_channels(piece: np.ndarray, channels: int) -> np.ndarray:
    """A piece made mono, or stereo with the same on both sides, to match its stream."""
    if channels == 1:
        return piece.mean(axis=1) if piece.ndim > 1 else piece
    return np.column_stack([piece, piece]) if piece.ndim == 1 else piece


def _close(pieces):
    """Closes a stream's source, if it can be closed, so whatever is making it stops."""
    close = getattr(pieces, "close", None)
    if close is not None:
        close()


class RemotePlayback:
    """
    One sound playing on a satellite, as speaker.py's Playback is one playing here:
    something to wait for, pause, or stop part way through.
    """

    def __init__(self, speaker: "RemoteSpeaker", id: str, kind: str, volume: float, paused: bool = False,
                 rate: Optional[int] = None):
        """
        Args:
            speaker: What it's playing on, which sends the satellite its changes.
            id: How the satellite knows it.
            kind: What sort of sound it is, e.g. "reply" or "music".
            volume: How loud, from 0 to 1.
            paused: Whether it starts paused.
            rate: A stream's own sample rate, or None for one of the satellite's sounds.
        """
        self.id = id
        self.kind = kind
        # How far it has got, as the satellite last said, in samples at its speaker's rate.
        self.sample_rate = speaker.sample_rate
        self.position = 0
        self._speaker = speaker
        self._volume = volume
        self._paused = paused
        self._rate = rate
        # How many samples of a stream have been sent, at its own rate.
        self._sent = 0
        self._finished = threading.Event()
        # Whether it was cut off by the satellite going, or never reached it - so it didn't end,
        # and the music's player keeps its place rather than taking it for played.
        self.lost = False
        # Whether it was stopped before its end, by the brain or at the satellite, or refused there, so that not all of it
        # was heard.
        self.cut = False
        # Whether the satellite has been sent the message which starts it. Until it has, a
        # stop which gets to the satellite first leaves it playing there - see RemoteSpeaker._matching.
        self._told = False
        # Notified whenever it moves on or finishes - see _wait_to_send.
        self._changed = threading.Condition()
        # Keeps each change together with the message saying so, so two made at once
        # reach the satellite in the order they were made here.
        self._setting = threading.Lock()

    @property
    def paused(self) -> bool:
        """Whether the brain last paused it."""
        return self._paused

    @paused.setter
    def paused(self, paused: bool):
        with self._setting:
            self._paused = bool(paused)
            # Sent even when it's unchanged here: the satellite pauses the music by
            # itself when it hears the wake word, so carrying on may be news to it.
            if not self.done:
                self._speaker._send("set_playback", id=self.id, paused=self._paused)

    @property
    def volume(self) -> float:
        """How loud, from 0 to 1."""
        return self._volume

    @volume.setter
    def volume(self, volume: float):
        with self._setting:
            self._volume = max(0.0, min(1.0, float(volume)))
            if not self.done:
                self._speaker._send("set_playback", id=self.id, volume=self._volume)

    def fade_to(self, volume: float, seconds: float):
        """
        Has the satellite move the volume to a new level in a straight line rather than
        jump to it, which would click. An older satellite doesn't know of fades and
        jumps, as the setter does.

        Args:
            volume: The level to end on, from 0 to 1.
            seconds: How long it takes. Nothing or less is a jump.
        """
        with self._setting:
            # What it will be once the fade is done, as the setter records, so reading it
            # straight after gives the target.
            self._volume = max(0.0, min(1.0, float(volume)))
            if not self.done:
                self._speaker._send("set_playback", id=self.id, volume=self._volume, fade=float(seconds))

    @property
    def duration(self) -> float:
        """
        How long a stream lasts, in seconds - so far, while more of it is still to be
        sent. 0 for one of the satellite's sounds, whose length only it knows.
        """
        return self._sent / self._rate if self._rate else 0.0

    @property
    def done(self) -> bool:
        """Whether it has finished or been stopped, or the satellite has gone."""
        return self._finished.is_set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        """
        Waits until the satellite says it has finished playing, or it's stopped.

        Args:
            timeout: The longest to wait, in seconds. None waits until it's done -
                which the satellite going ends too, so never for good.

        Returns:
            True if it finished (or was stopped), False if the timeout came first.
        """
        return self._finished.wait(timeout)

    def stop(self):
        """Stops it straight away, part way through or not - and nothing else."""
        if self.done:
            return
        self.cut = True
        # Told first, and only then finished here - see RemoteSpeaker.stop.
        self._speaker._send("stop", id=self.id)
        self._finish()

    def _moved(self, position: int):
        """Notes how far the satellite has got, as it reports while the music plays."""
        with self._changed:
            self.position = int(position)
            self._changed.notify_all()

    def _finish(self, position: Optional[int] = None):
        """
        Marks it as done.

        Args:
            position: How far it got, if the satellite has said.
        """
        with self._changed:
            if position is not None:
                self.position = int(position)
            self._finished.set()
            self._changed.notify_all()

    def _wait_to_send(self, most_ahead: Optional[float]) -> bool:
        """
        Waits while a stream is more than most_ahead seconds ahead of what the
        satellite has played, so it never holds more than that of it.

        Args:
            most_ahead: Seconds of it the satellite may hold, or None for no limit.

        Returns:
            False once it's done, when there's no point sending any more.
        """
        def ready():
            ahead = self._sent / self._rate - self.position / self.sample_rate
            return self.done or not most_ahead or ahead <= most_ahead

        with self._changed:
            self._changed.wait_for(ready)
        return not self.done


class RemoteSpeaker:
    """
    A satellite's speaker, as the brain plays through it - with what speaker.py's
    Speaker offers its callers. The satellite's own sounds are played by name, and
    everything else, speech and music, is streamed to it.
    """

    def __init__(self, send: Callable[..., bool], sample_rate: int):
        """
        Args:
            send: Sends the satellite a message - RemoteSatellite.send.
            sample_rate: What the satellite's speaker plays at.
        """
        self.sample_rate = sample_rate
        self._send = send
        self._lock = threading.Lock()
        # What's playing, by id, until the satellite says it has ended, or goes.
        self._playing: Dict[str, RemotePlayback] = {}
        # Told True as the satellite starts saying something - speech streamed to it, not
        # music or one of its own sounds - and False once it has stopped, for the brain to
        # quiet the other satellites meanwhile (see quiet_others.py). None for no one.
        self.on_speech: Optional[Callable[[bool], None]] = None
        self._speaking = False

    @property
    def speaking(self) -> bool:
        """Whether the satellite is saying something now - see on_speech."""
        with self._lock:
            return self._speaking

    def play(self, audio: np.ndarray, sample_rate: Optional[int] = None, volume: float = 1.0,
             kind: str = "reply") -> RemotePlayback:
        """
        Starts playing a sound, without waiting for it.

        Args:
            audio: float samples, mono or with channels as columns - played in mono,
                as Speaker.play does.
            sample_rate: The audio's rate, if it isn't the satellite's.
            volume: How loud, from 0 (silent) to 1 (as recorded).
            kind: What sort of sound it is, e.g. "reply" or "announcement".

        Returns:
            The RemotePlayback, to wait for or stop. Already finished if the satellite
            isn't connected, as Speaker's is with no speaker to play it on.
        """
        audio = np.asarray(audio, dtype=np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        return self.play_stream([audio], sample_rate, volume, kind)

    def play_stream(self, pieces: Iterable[np.ndarray], sample_rate: Optional[int] = None, volume: float = 1.0,
                    kind: str = "reply", paused: bool = False,
                    most_ahead: Optional[float] = None, ring: Optional[bool] = None) -> RemotePlayback:
        """
        Starts playing a sound which is still being made, sending each piece to the
        satellite as it arrives, on a thread of its own.

        Args:
            pieces: float32 pieces of the sound, in order - mono, or a column per
                channel. Closed, if they have a close(), once the sound is stopped or
                the satellite goes, so a generator can stop whatever is making them.
            sample_rate: Their rate, if it isn't the satellite's. The satellite
                resamples them.
            volume: How loud, from 0 (silent) to 1 (as recorded).
            kind: What sort of sound it is, e.g. "reply" or "music".
            paused: Start it paused, e.g. a song asked for while Nova is talking.
            most_ahead: For music, the most seconds of it to send ahead of what the
                satellite has played, so it doesn't hold a whole song at once. None
                sends it all as fast as it comes, as for speech.
            ring: Whether an announcement is a ring - what goes off at a time the user set, its sound and its
                words - which a phone plays as an alarm, and the rest as Nova's voice. None says nothing of it.

        Returns:
            The RemotePlayback, to wait for or stop. Already finished if the satellite
            isn't connected, with its pieces closed, as Speaker's is with no speaker.
        """
        rate = sample_rate or self.sample_rate
        # Music is the one thing Nova plays in stereo - navidrome.py decodes it so - and
        # everything else is mono. Deciding by the kind, rather than waiting for the
        # first piece to say, lets the satellite hear of the stream at once, so a wake
        # word heard before the first words of a reply are made still stops it.
        channels = 2 if kind == "music" else 1
        volume = max(0.0, min(1.0, float(volume)))
        playback = RemotePlayback(self, str(next(_playback_ids)), kind, volume, bool(paused), rate)
        if not self._start(playback, "play_stream", rate=rate, channels=channels, volume=volume, kind=kind,
                           paused=bool(paused), **({} if ring is None else {"ring": ring})):
            _close(pieces)
            return playback
        # The satellite only says how far it has got with music, so only music can be held back.
        most_ahead = most_ahead if kind == "music" else None
        threading.Thread(target=self._feed, args=(playback, pieces, channels, most_ahead),
                         daemon=True, name="remote-feed").start()
        return playback

    def play_file(self, filename: str, volume: float = 1.0, kind: str = "reply", cache: bool = True,
                  start: float = 0.0, length: Optional[float] = None, ring: Optional[bool] = None) -> RemotePlayback:
        """
        Has the satellite play one of its own sounds, or part of one, without waiting for it.

        Args:
            filename: The sound - only its name is sent, and the satellite plays its
                own file of that name.
            volume: How loud, from 0 (silent) to 1 (as recorded).
            kind: What sort of sound it is, e.g. "reply" or "announcement".
            cache: Unused - the satellite keeps its own sounds once loaded.
            start: Seconds into the sound to start from, as if it were looping.
            length: Seconds to play, or None for the rest of it.
            ring: As play_stream has it.

        Returns:
            The RemotePlayback, to wait for or stop. Already finished if the satellite
            isn't connected, as Speaker's is with no speaker. Never None, as Speaker's
            is for a missing file: the files are the satellite's, and one it can't
            play is reported finished at once.
        """
        volume = max(0.0, min(1.0, float(volume)))
        playback = RemotePlayback(self, str(next(_playback_ids)), kind, volume)
        self._start(playback, "play_sound", name=os.path.basename(filename), volume=volume, kind=kind,
                    start=start, length=length, **({} if ring is None else {"ring": ring}))
        return playback

    def stop(self, kinds: Optional[Iterable[str]] = None):
        """
        Stops whatever is playing on the satellite straight away.

        Args:
            kinds: Only stop these kinds of sound. None stops everything.
        """
        kinds = None if kinds is None else list(kinds)
        # Picked out before the satellite is told of the stop, and only from the sounds it
        # has been told of: see _matching for what that leaves out, and why.
        stopping = self._matching(lambda playback: kinds is None or playback.kind in kinds)
        # Told first, and only then finished here: whatever starts once these are done -
        # the next song, say - reaches the satellite after the stop, so isn't stopped by it.
        self._send("stop", kinds=kinds)
        for playback in stopping:
            playback.cut = True
            playback._finish()

    def silence(self, kind: str):
        """
        Stops every sound of one kind, and has the satellite refuse any more until
        allow() is called - see Speaker.silence.

        Args:
            kind: The kind of sound, e.g. "announcement".
        """
        # Picked out first, as in stop.
        silenced = self._matching(lambda playback: playback.kind == kind)
        self._send("silence", kind=kind)
        for playback in silenced:
            playback.cut = True
            playback._finish()

    def allow(self, kind: str):
        """
        Lets a kind of sound silenced with silence() play again.

        Args:
            kind: The kind of sound, e.g. "announcement".
        """
        self._send("allow", kind=kind)

    def close(self):
        """Stops everything playing. The connection itself is the RemoteSatellite's to close."""
        self.stop()

    def _start(self, playback: RemotePlayback, message: str, **fields) -> bool:
        """
        Tells the satellite of a new sound.

        Args:
            playback: The sound.
            message: "play_stream" or "play_sound".
            fields: What the message carries besides the sound's id.

        Returns:
            Whether the satellite was told. If it wasn't, the sound is finished
            already, so nothing waits on it.
        """
        # Kept by its id first, so the satellite's word that it has ended can't arrive
        # before there's anything to end.
        with self._lock:
            self._playing[playback.id] = playback
        if self._send(message, id=playback.id, **fields):
            playback._told = True
            self._check_speaking()
            return True
        with self._lock:
            self._playing.pop(playback.id, None)
        playback.lost = True
        playback._finish()
        return False

    def _check_speaking(self):
        """Tells on_speech when the satellite starts or stops saying something."""
        with self._lock:
            # Only what the satellite has been sent the start of, as _matching.
            speaking = any(playback._told and playback._rate is not None and playback.kind != "music"
                           for playback in self._playing.values())
            changed = speaking != self._speaking
            self._speaking = speaking
        if changed and self.on_speech is not None:
            try:
                self.on_speech(speaking)
            except Exception as e:
                logger.error(f"Couldn't pass on that a satellite is speaking: {e}")

    def _feed(self, playback: RemotePlayback, pieces: Iterable[np.ndarray], channels: int,
              most_ahead: Optional[float]):
        """Sends a stream's pieces to the satellite as they arrive - see play_stream."""
        step = max(1, round(playback._rate * PIECE_SECONDS))
        try:
            for piece in pieces:
                piece = _with_channels(np.asarray(piece, dtype=np.float32), channels)
                for begin in range(0, len(piece), step):
                    part = piece[begin:begin + step]
                    if not playback._wait_to_send(most_ahead):
                        return
                    if not self._send("stream_audio", _as_16_bit(part), id=playback.id):
                        return
                    playback._sent += len(part)
        except Exception as e:
            logger.error(f"A streamed {playback.kind} sound failed part way: {e}")
        finally:
            _close(pieces)
        # What was sent plays to the end, and the satellite then says it has.
        if not playback.done:
            self._send("stream_end", id=playback.id)

    def _matching(self, which: Callable[[RemotePlayback], bool]) -> List[RemotePlayback]:
        """
        The sounds playing now which `which` picks out - for stop and silence to finish
        once the satellite has been told to stop them.

        Only those the satellite has been sent the start of. One which another thread is
        still starting - kept in _playing, its message not yet sent - may reach the
        satellite after the stop, so isn't finished here: after a stop it then plays there,
        and after a silence it's refused there and reported finished, not played. If its
        message went out before the stop the satellite stops it and says so, and it ends
        here then, a moment later than the others.

        Args:
            which: Whether a sound is one to stop.

        Returns:
            The sounds.
        """
        with self._lock:
            return [playback for playback in self._playing.values() if playback._told and which(playback)]

    def _played(self, id: str, position: Optional[int], stopped: bool = False):
        """The satellite has finished or stopped a sound."""
        with self._lock:
            playback = self._playing.pop(id, None)
        if playback is not None:
            # A satellite in a call, or told to be silent, plays nothing of it and says that it ended at its start.
            playback.cut = playback.cut or stopped or playback._rate is not None and position == 0
            playback._finish(position)
            self._check_speaking()

    def _progress(self, id: str, position: int):
        """The satellite says how far the music has got."""
        with self._lock:
            playback = self._playing.get(id)
        if playback is not None:
            playback._moved(position)

    def _gone(self):
        """The satellite has gone, so nothing it was playing will ever be said to end."""
        with self._lock:
            playing: List[RemotePlayback] = list(self._playing.values())
            self._playing = {}
        for playback in playing:
            # One stopped already, but not yet said to have ended, wasn't cut off.
            if not playback.done:
                playback.lost = True
            playback._finish()
        self._check_speaking()


class _Wait:
    """One request the brain has made of a satellite - to save a note, or to act on its computer - and what it said."""

    def __init__(self):
        # Set once the satellite has answered, or has gone.
        self.arrived = threading.Event()
        self.answer: Optional[Dict] = None


class _Sliced:
    """A stream written to UPDATE_SLICE bytes at a time, each write with the stream's own time limit."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, data: bytes):
        whole = memoryview(data)
        for start in range(0, len(whole), UPDATE_SLICE):
            self._stream.write(whole[start:start + UPDATE_SLICE])

    def flush(self):
        self._stream.flush()


class RemoteSatellite:
    """
    The brain's view of one satellite, for as long as it stays connected: its speaker,
    the wake words it hears and what's said after them, and what it's told to keep.
    """

    def __init__(self, stream, hello: Dict):
        """
        Args:
            stream: The connection, once protocol.admit has let the satellite in - as
                satellite_link's Stream makes of a socket with a timeout. Its reads
                wake at each timeout, for serve() to notice a satellite gone quiet, and
                no send blocks for longer.
            hello: What admit returned - the satellite's name, hostname, sample_rate,
                speaker, whether it is push-to-talk, its machine, whether it saves notes
                and whether it has Windows' media controls.
        """
        self.name = hello["name"]
        self.hostname = hello["hostname"]
        self.sample_rate = hello["sample_rate"]
        # The Spotify speaker it plays on, e.g. "Bedroom Pi" - None from a satellite
        # which doesn't say, so plays on the brain's spotify.device_name.
        self.speaker_name: Optional[str] = hello.get("speaker")
        # Whether it records on a press of a key, not on a wake word - False from a
        # satellite which doesn't say.
        self.push_to_talk: bool = bool(hello.get("push_to_talk", False))
        # What kind of computer it runs on, one of machine.MACHINES, and whether it saves
        # notes in a Downloads folder - None and False from a satellite which doesn't say.
        self.machine: Optional[str] = hello.get("machine")
        self.saves_notes: bool = bool(hello.get("saves_notes", False))
        # Whether it shows its music in Windows' media controls, and passes on their
        # buttons - False from a satellite which doesn't say. See docs/decisions/0031.
        self.media_controls: bool = bool(hello.get("media_controls", False))
        # Whether it can open and close things on its computer, and has a system volume -
        # False from a satellite which doesn't say.
        self.opens: bool = bool(hello.get("opens", False))
        self.system_volume: bool = bool(hello.get("system_volume", False))
        # Whether it can ask the user's OK to a big action - False from a satellite which doesn't say.
        self.approves: bool = bool(hello.get("approves", False))
        # Whether its app can drive Feishin, the music app on its computer - False from a satellite
        # which doesn't say. See docs/decisions/0046.
        self.feishin: bool = bool(hello.get("feishin", False))
        # What Feishin is doing as it last said, as protocol.parse_feishin_state gives it, or None
        # for no connection to Feishin (or nothing said yet); and set by the brain: called with
        # each new one, even None.
        self.feishin_state: Optional[Dict] = None
        self.on_feishin_state: Optional[Callable[[Optional[Dict]], None]] = None
        # Whether it knows a conversation's messages (open recordings, conversation on and
        # off) - False from a satellite which doesn't say, which is never sent them.
        self.can_converse: bool = bool(hello.get("conversations", False))
        # Whether this is its first connection since it started, which it is played the ready
        # sound for - False from a satellite which doesn't say.
        self.fresh: bool = bool(hello.get("fresh", False))
        # Whether its computer has slept since it was last connected, so that connection went
        # with the sleep rather than with the network - False from a satellite which doesn't
        # say. What a sleep cut off is not to be carried on as if the link had only blinked.
        self.slept: bool = bool(hello.get("slept", False))
        # What it is listening for, e.g. "Hey Jarvis", and whether that is openWakeWord's
        # stand-in for a wake word it has no model of - None and False from a satellite which
        # doesn't say: an older one, or one pressed to talk.
        self.wake_word: Optional[str] = hello.get("wake_word")
        self.wake_stand_in: bool = bool(hello.get("wake_stand_in", False))
        # Whether it has a trained voice check, so its wake word counts only in the user's
        # voice - None from a satellite which doesn't say: one pressed to talk, or an older
        # one, which may well have one.
        self.checks_voice: Optional[bool] = hello.get("checks_voice")
        # Whether it said it is going because the user chose Quit, so what it played is not to be
        # carried on when Nova is started again - False from a satellite which doesn't say.
        self.quitting: bool = False
        # Whether its echo canceller is taking Nova's own sound out, as it last said - False
        # until it does, so each connection starts as if nothing had been said.
        self.echo_ready: bool = False
        # Whether that is because its microphone doesn't hear its speaker at all, as with
        # headphones on - False from a satellite which doesn't say.
        self.echo_unheard: bool = False
        # What it last found, on this connection, of whether its microphone hears its speaker:
        # True for not at all, as with headphones on, False for hears it, and None until it
        # has found either - or once it has taken back what it found. Unlike echo_unheard it
        # is kept when its canceller is let go: a computer measures only in a conversation,
        # and what plays there afterwards is still in its user's ears. See
        # Session.playing_here. Set by the brain: called, with nothing, each time it changes.
        self.speaker_unheard: Optional[bool] = None
        self.on_speaker_unheard: Optional[Callable[[], None]] = None
        # Whether it has been told a conversation is on there, as set_conversation last said - so a
        # wake's feed is as uncapped as the recording the satellite then sends for it.
        self.conversing: bool = False
        # The number of the app a phone runs, which is updated by itself and not with Nova's code -
        # None from a satellite which doesn't say, as only a phone does.
        self.app: Optional[int] = hello.get("app")
        # How the user is travelling with it, one of protocol.DRIVES, for a phone on a drive - None for
        # any other. The phone connects afresh as a drive starts and ends, so it holds for the connection.
        self.drive: Optional[str] = hello.get("drive")
        # Whether it can say where it is and open a journey in a map app, as a phone can from this app on. An
        # older one knows neither message, and is never sent them.
        self.knows_journeys: bool = (self.machine == "phone" and self.app is not None
                                     and self.app >= protocol.JOURNEYS_APP)
        # Whether it can say what plays on it, and play and stop that, as a phone can from this app on.
        self.knows_player: bool = (self.machine == "phone" and self.app is not None
                                   and self.app >= protocol.PLAYER_APP)
        # Whether it can call a number, as a phone can from this app on.
        self.knows_calls: bool = (self.machine == "phone" and self.app is not None
                                  and self.app >= protocol.CALLS_APP)
        # The music on it, as it last said by protocol.parse_player, with "said", when that was by monotonic(). None until
        # it has been asked by ask_player on this connection, from when it says each change.
        self.player: Optional[Dict] = None
        # Set by the brain: called with (this satellite's name, the player) each time it says so. Never to be logged.
        self.on_player: Optional[Callable[[str, Dict], None]] = None
        # What it said of its code and updates, as admit passes them on: the commit it runs
        # (40 hex digits), whether it takes an update, in what format ("zip" or "bundle"),
        # and the (its nonce, the brain's nonce) of this connection, which an update's proof
        # is bound to - None and False from a satellite which doesn't say.
        self.version: Optional[str] = hello.get("version")
        self.updates: bool = bool(hello.get("updates", False))
        self.update_format: Optional[str] = hello.get("update_format")
        self.nonces: Optional[Tuple[str, str]] = tuple(hello["nonces"]) if hello.get("nonces") else None
        # Set by the brain: called with (this satellite's name, how its update went, as
        # {"version", "ok", "error"?, "needs_you"?}) and with (its name, the version) as it
        # starts installing, which is the last it says before it restarts.
        self.on_update_result: Optional[Callable[[str, Dict], None]] = None
        self.on_update_installing: Optional[Callable[[str, str], None]] = None
        # Set by the brain: called with (this satellite's name, its apps as [{"id", "name",
        # "kind"}]) and (its name, its open windows' names) each time the satellite sends them.
        self.on_apps: Optional[Callable[[str, List[Dict]], None]] = None
        self.on_windows: Optional[Callable[[str, List[str]], None]] = None
        self.speaker = RemoteSpeaker(self.send, self.sample_rate)
        # Each wake word heard, in order: {"talked_over": whether a reply was playing,
        # "pre_roll": how many samples of the feed are from before the wake word - or
        # None, from a satellite which doesn't say - "pressed": True, only if it was
        # a press, not a wake word, and "feed": an AudioFeed of what the user says next}.
        self.wakes: "queue.Queue[Dict]" = queue.Queue()
        # What rang and what was dismissed on the satellite while it couldn't reach
        # the brain, and what was still ringing as it did, as {"rang": [ids],
        # "dismissed": [ids], "ringing": [ids], "snoozed": {id: when to ring again}} -
        # which it says as it connects, and a phone again as its user stops or snoozes
        # a ring there.
        self.away_reports: "queue.Queue[Dict]" = queue.Queue()
        # How many rings were left off the last copy sent, as too many for one message
        # (see send_alarms).
        self._alarms_left_off = 0
        # Each button of Windows' media controls pressed on it, in order - one of
        # protocol.MEDIA_ACTIONS - for its session to act on. Only from a satellite
        # which said it has them.
        self.media_presses: "queue.Queue[str]" = queue.Queue()
        # Whether another program has the shortcut it listens on, as it last said - False until it
        # does, so each connection starts as if nothing had been said. Its session reads it.
        self.shortcut_taken: bool = False
        # Whether it is away from home, as it last said - see whereabouts.py. False until it
        # says, so a Pi, the PC and each new connection are at home.
        self.away: bool = False
        # Whether it has said on this connection that it is at home, as one which never says counts as not away.
        self.said_home: bool = False
        # Set by the brain: called each time that changes.
        self.on_whereabouts: Optional[Callable[[], None]] = None
        # What it last said is wrong with its microphone, one of protocol.MIC_PROBLEMS - None
        # until it says, and from one which never does, so each connection starts with nothing wrong.
        self.mic_problem: Optional[str] = None
        # Since when another app on a phone has been playing music or speech, by monotonic(), as the phone last
        # said, or None for nothing now. A phone says it only in hands-free and in a conversation, and an older app never.
        self.others_play_since: Optional[float] = None
        # Set by its session: called with the kind of each thing the satellite asks Nova to say
        # for it - see protocol's say.
        self.on_say: Optional[Callable[[str], None]] = None
        # Set by its session: called with a file's name and how many bytes in, each time a phone asks for
        # a piece of what it listens for its wake word with. Answered by send_wake_file.
        self.on_wake_file: Optional[Callable[[str, int], None]] = None
        # Set by the brain: called with (this satellite's name, the devices as [{"id", "name"}]) each time
        # a phone sends what it's paired with.
        self.on_bluetooth: Optional[Callable[[str, List[Dict]], None]] = None
        # What a phone says of its drive, in order, as {"type", ...} with its key and signature as bytes -
        # see DriveMessages.take.
        self.drive_messages: "queue.Queue[Dict]" = queue.Queue()
        # Set as each is put there, to wake the thread which takes them.
        self.drive_said = threading.Event()
        # Whether big things have been unlocked on this connection - see DriveMessages.
        self.unlocked = False
        # Set by the brain: called with this satellite's name for each message it sends.
        self.on_message: Optional[Callable[[str], None]] = None
        self._stream = stream
        # Guards writing to the stream, so messages sent from several threads at once
        # can't be interleaved.
        self._lock = threading.Lock()
        self._connected = True
        # Where the recording the satellite is sending goes, while there is one, and
        # what the satellite knows it by - None from a satellite which doesn't say.
        self._feed_lock = threading.Lock()
        self._feed: Optional[AudioFeed] = None
        self._feed_recording: Optional[str] = None
        self._last_heard = monotonic()
        # The requests (notes to save, things to do on the computer) which haven't been
        # answered, by id - "note-N" or "computer-N".
        self._notes_lock = threading.Lock()
        self._note_waits: Dict[str, _Wait] = {}
        # The approvals withdrawn lately (their ids, oldest first), so one asked for after
        # it was settled is never put to the user. Guarded by _notes_lock.
        self._withdrawn: "collections.deque[str]" = collections.deque(maxlen=WITHDRAWN_REMEMBERED)
        self._handlers: Dict[str, Callable[[Dict, bytes], None]] = {
            "ping": lambda message, payload: self.send("pong"),
            "wake": self._woken,
            "audio": self._audio,
            "audio_end": lambda message, payload: self._end_feed(pressed=message.get("reason") == "pressed",
                                                                 limit=message.get("reason") == "limit"),
            "played": lambda message, payload: self.speaker._played(message["id"], message.get("position"),
                                                                             message.get("stopped") is True),
            "progress": lambda message, payload: self.speaker._progress(message["id"], message["position"]),
            "away": self._away,
            "note_saved": self._note_saved,
            "media": self._media,
            "shortcut_taken": self._shortcut_taken,
            "at_home": self._at_home,
            "microphone": self._microphone,
            "say": self._say,
            "echo_ready": self._echo_ready,
            "playing": self._others_playing,
            "cut_in": self._cut_in,
            "apps": self._apps,
            "windows": self._windows,
            "computer_done": self._computer_done,
            "feishin_done": self._feishin_done,
            "feishin_state": self._feishin_state,
            "approval_answer": self._approval_answer,
            "update_result": self._update_result,
            "update_installing": self._update_installing,
            "quitting": self._quitting,
            "wake_file": self._wake_file,
            "bluetooth": self._bluetooth,
            "here": self._here,
            "journey_opened": self._journey_opened,
            "player": self._player,
            "player_done": self._player_done,
            "call_done": self._call_done,
            **{kind: self._drive_message for kind in protocol.DRIVE_MESSAGES},
        }

    @property
    def connected(self) -> bool:
        """Whether the satellite is still there, and hasn't been let go."""
        return self._connected

    def serve(self):
        """
        Reads what the satellite sends, and acts on it, until it goes - or nothing at
        all has been heard from it for SILENT_FOR seconds, or close() is called. Then
        every feed is ended and every playback done.
        """
        self._last_heard = monotonic()
        self._stream.when_idle = self._check_in
        self._stream.when_heard = self._heard
        try:
            while True:
                # Every pass, as well as when the satellite is quiet: while it sends a
                # recording, reads never time out, but close() still has to be noticed.
                self._check_in()
                message, payload = protocol.receive(self._stream)
                self._handle(message, payload)
        except (OSError, protocol.ProtocolError) as e:
            if self._connected:
                logger.info(f"Lost the {self.name} satellite ({e})")
        finally:
            self._lost()

    def send(self, kind: str, payload: bytes = b"", /, _sliced: bool = False, **fields) -> bool:
        """
        Sends the satellite a message. Safe from several threads at once, and never
        blocks for longer than the stream's timeout - or, sliced, for longer than that
        without a slice going.

        Args:
            kind: What it is, e.g. "play_stream".
            payload: Audio to go with it - at most protocol.MAX_AUDIO bytes, the most
                the satellite will take.
            _sliced: Written UPDATE_SLICE bytes at a time, each with the stream's timeout:
                for an update's chunks. The same message reaches the satellite.
            fields: Anything else it carries - even a "kind", as the arguments above
                are positional only.

        Returns:
            False if it wasn't sent: the satellite isn't connected, the connection
            failed just now, or the audio was too long.
        """
        if len(payload) > protocol.MAX_AUDIO:
            # The satellite would drop the connection over it - and be sent it again
            # as soon as it was back.
            logger.error(f"Can't send the {self.name} satellite '{kind}' with {len(payload)} bytes of audio, "
                         f"more than the {protocol.MAX_AUDIO} it takes")
            return False
        with self._lock:
            if not self._connected:
                return False
            try:
                protocol.send(_Sliced(self._stream) if _sliced else self._stream, kind, payload, **fields)
                return True
            except OSError as e:
                if isinstance(e, (BrokenPipeError, ConnectionResetError)):
                    # Not a warning: the brain is only finding out late - after it was
                    # paused, say, when the satellite gave up on it and hung up, leaving
                    # its pings to be answered. Its going is logged as well.
                    logger.info(f"The {self.name} satellite had already hung up, so '{kind}' wasn't sent")
                else:
                    logger.warning(f"Couldn't send '{kind}' to the {self.name} satellite ({e})")
                # Set before anything else can be sent after what may be half a message.
                self._connected = False
        self._lost()
        return False

    def listen(self, open: bool = False) -> AudioFeed:
        """
        Has the satellite send what the user says from now - their answer to Nova's
        question - until stop_listening(feed), or the longest a request may be.

        Args:
            open: Whether it is a conversation's: no limit on its length, on the satellite
                or in the feed, which keeps only the last of it - see AudioFeed. A satellite
                which doesn't know conversations is asked for an ordinary listen instead.

        Returns:
            A feed of it. Already ended if the satellite isn't connected.
        """
        recording = f"listen-{next(_listen_ids)}"
        open = open and self.can_converse
        # Before the satellite is asked, so the first of it has somewhere to go.
        feed = self._new_feed(recording, open=open)
        # Only when it is, so what an older satellite is sent is what it always was.
        self.send("listen", recording=recording, **({"open": True} if open else {}))
        return feed

    def set_conversation(self, on: bool) -> bool:
        """
        Tells the satellite a conversation has started or ended on it: a push-to-talk
        satellite holds its microphone and speaker open, and takes its own sound out of
        what it hears, for as long as it lasts.

        Args:
            on: True as it starts, False as it ends.

        Returns:
            Whether it was sent - False if the satellite doesn't know conversations, which
            is never sent one, or isn't connected.
        """
        if not self.can_converse:
            return False
        self.conversing = on
        return self.send("conversation", on=on)

    def stop_listening(self, feed: AudioFeed):
        """
        Has the satellite stop sending what the user says into a feed, once the brain
        has heard them stop, and ends the feed. Any of it already on its way is dropped.

        Args:
            feed: The one listened to, as a wake or listen() gave it.
        """
        with self._feed_lock:
            if self._feed is not feed:
                # Ended already: the satellite ended the recording itself, at its limit,
                # or a newer one took its place here, to be stopped in its turn. A stop
                # now could only end the satellite's next recording, on one which
                # doesn't number them.
                return
            recording, self._feed, self._feed_recording = self._feed_recording, None, None
        feed.end()
        # Said, so a satellite which has started its next recording by the time this
        # arrives leaves that one going. Left out for one which doesn't number them,
        # which stops whichever it's sending, as it always has.
        self.send("stop_listening", **({} if recording is None else {"recording": recording}))

    def set_state(self, volumes: Dict[str, float], muted: bool, longest_request: Optional[float] = None,
                  wake_confidence: Optional[float] = None, voice_check: Optional[float] = None,
                  screen_orb: Optional[Dict] = None, app: Optional[Dict] = None,
                  usual_wake_confidence: Optional[float] = None) -> bool:
        """
        Sends the satellite its volumes and its mute, which the brain owns - for it to
        mute its wake word by, and ring its alarms by while it can't reach the brain.

        Args:
            volumes: Each category's volume from 0 to 1, by name - "general",
                "alarm" and "music".
            muted: Whether it's muted.
            longest_request: The most seconds of one recording it should send, or None
                to leave it as it is - an older satellite ignores it.
            wake_confidence: How sure, from 0 to 1, it must be that it heard its wake
                word, or None to leave it as it is - an older satellite ignores it.
            voice_check: How sure, from 0 to 0.99, it must be that a wake word is in the
                user's voice, 0 being no check, or None to leave it as it is - an older
                satellite ignores it.
            screen_orb: Whether and where on its screen to show Nova's orb, and how big -
                {"on": bool, "place": str, "size": str} - or None to leave it as it is. Only
                a satellite with a screen to show it on is given it, and one which doesn't
                know it ignores it.
            app: What its app needs, as protocol.py has it for a computer and for a phone, or
                None to leave it as it is. Only a push-to-talk satellite or a phone is given it,
                and one which doesn't know it ignores it.
            usual_wake_confidence: How sure it must usually be that it heard its wake word,
                beside wake_confidence, which is higher while something plays in its room -
                for it to log a wake which only the higher one dropped. None to send none,
                and an older satellite ignores it.

        Returns:
            Whether it was sent.
        """
        fields = {} if longest_request is None else {"longest_request": longest_request}
        if wake_confidence is not None:
            fields["wake_confidence"] = wake_confidence
        if usual_wake_confidence is not None:
            fields["usual_wake_confidence"] = usual_wake_confidence
        if voice_check is not None:
            fields["voice_check"] = voice_check
        if screen_orb is not None:
            fields["screen_orb"] = screen_orb
        if app is not None:
            fields["app"] = app
        return self.send("state", volumes=volumes, muted=muted, **fields)

    def send_alarms(self, entries: List[Dict], snooze_minutes: Optional[int] = None) -> bool:
        """
        Sends the satellite its copy of the timers and alarms which ring on it, to ring
        from while it can't reach the brain.

        The copy goes in the message's line, which the satellite reads only up to
        protocol.MAX_LINE: past that it drops the connection, and would be sent the same
        copy again as soon as it was back. So a copy too long for it - seven alarms every
        day fill a week - is cut to the soonest rings which fit. The later ones are sent
        as the sooner ones ring, as the copy is sent again then.

        Args:
            entries: As clock.copy_for gives them, soonest first.
            snooze_minutes: How long a snooze lasts, for a satellite with a button for it - or
                None to say nothing of that.

        Returns:
            Whether it was sent.
        """
        fits = len(entries)
        also = {} if snooze_minutes is None else {"snooze_minutes": snooze_minutes}
        while fits and (len(json.dumps({"type": "alarms", "entries": entries[:fits], **also}).encode()) + 1
                        > protocol.MAX_LINE):
            fits -= 1
        left_off = len(entries) - fits
        # Said once for each change in how many are left off, not each time the copy is sent.
        if left_off != self._alarms_left_off:
            self._alarms_left_off = left_off
            if left_off:
                logger.info(f"The {self.name} satellite's copy of its timers and alarms is too long for one "
                            f"message, so {left_off} of its later rings are left off it until sooner ones ring")
        return self.send("alarms", entries=entries[:fits], **also)

    def send_phrase(self, audio: bytes, rate: int) -> bool:
        """
        Sends the satellite the recorded "I can't reach the server", for it to say when
        it can't.

        Args:
            audio: 16-bit little-endian mono samples - at most protocol.MAX_AUDIO bytes.
            rate: Their sample rate.

        Returns:
            Whether it was sent.
        """
        return self.send("phrase", audio, rate=rate)

    def send_now_playing(self, state: str, track: str, artist: str, album: str, cover=UNCHANGED) -> bool:
        """
        Tells a satellite with Windows' media controls what its music is doing, for
        them to show.

        Args:
            state: "playing", "paused" or "stopped".
            track: What's playing, cut to MOST_TEXT characters, as are the next two.
            artist: Who it's by.
            album: What it's from.
            cover: The new cover, as an image of at most protocol.MAX_AUDIO bytes, or
                None for none now - or left out, when it's the one sent last.

        Returns:
            Whether it was sent.
        """
        fields = {"state": state, "track": track[:MOST_TEXT], "artist": artist[:MOST_TEXT],
                  "album": album[:MOST_TEXT]}
        payload = b""
        if cover is not UNCHANGED:
            fields["cover"] = bool(cover)
            payload = cover or b""
        return self.send("now_playing", payload, **fields)

    def settle_away(self) -> bool:
        """
        Tells the satellite the brain has saved what it said happened while it was
        away, and rings on whatever it was still ringing - so it can stop, and forget
        what it said.

        Returns:
            Whether it was told.
        """
        return self.send("away_settled")

    def save_note(self, title: str, text: str, wait: float = NOTE_WAIT) -> Optional[Dict]:
        """
        Has the satellite save a note in its Downloads folder, and waits for it to say so.
        For a satellite whose saves_notes is True: any other can only say why not.

        Args:
            title: What to call the note. The satellite makes it a safe file name.
            text: What it says - at most notes.MOST_TEXT characters, which the satellite
                refuses more than.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            {"file": "Bins.txt"}, the name of the file it made, or {"error": sentence},
            the reason it didn't, to say - or None if it didn't answer in time, or went.
        """
        # The text goes as the payload, not in the line of JSON, which is only
        # protocol.MAX_LINE long. A character which can't be encoded, from a broken
        # reply, is for the satellite to refuse as it refuses any other note.
        return self._ask(f"note-{next(_note_ids)}", "save_note", text.encode("utf-8", "surrogatepass"), wait,
                         title=title[:MOST_TITLE_SENT])

    def ask_computer(self, action: str, wait: float = COMPUTER_WAIT, **fields) -> Optional[Dict]:
        """
        Has the satellite do something on its computer, and waits for it to say it has.
        For a satellite whose opens (or, for "volume", system_volume) is True.

        Args:
            action: One of protocol.COMPUTER_ACTIONS.
            wait: The longest to wait for its answer, in seconds.
            **fields: What the action needs, e.g. app="fortnite" - short, so sent in the
                line of JSON.

        Returns:
            What it said, as {"said": sentence} or {"error": sentence} and, for volume,
            "level" and "muted" - or None if it didn't answer in time, or went.
        """
        return self._ask(f"computer-{next(_computer_ids)}", "computer", b"", wait, action=action, **fields)

    def ask_feishin(self, action: str, wait: float = FEISHIN_WAIT, **fields) -> Optional[Dict]:
        """
        Has the satellite do something in Feishin, and waits for it to say it has.
        For a satellite whose feishin is True.

        Args:
            action: One of protocol.FEISHIN_ACTIONS.
            wait: The longest to wait for its answer, in seconds.
            **fields: What the action needs, e.g. ids=[...], index=0, position=0.0 for play_songs -
                see protocol.py. All of it goes in the line of JSON.

        Returns:
            {"ok": True}, or {"ok": False, "problem": one of protocol.FEISHIN_PROBLEMS} - or None
            if it didn't answer in time, the message couldn't be sent or the satellite went.

        Raises:
            ValueError: The action isn't one, it carries more than protocol.FEISHIN_CHUNK ids, or
                the message would be longer than a line may be, which the satellite takes for a
                broken link. Nothing has been sent.
        """
        if action not in protocol.FEISHIN_ACTIONS:
            raise ValueError(f"Not something Feishin is asked to do: {action!r}")
        ids = fields.get("ids")
        if isinstance(ids, (list, tuple)) and len(ids) > protocol.FEISHIN_CHUNK:
            raise ValueError(f"{len(ids)} songs is more than one request to Feishin carries")
        id = f"feishin-{next(_feishin_ids)}"
        if len(json.dumps({"type": "feishin", "id": id, "action": action, **fields})) >= protocol.MAX_LINE:
            raise ValueError("A request to Feishin is too long for one line")
        return self._ask(id, "feishin", b"", wait, action=action, **fields)

    def ask_where(self, name: bool = False, wait: float = protocol.WHERE_WAIT) -> Optional[Dict]:
        """
        Asks a phone where it is, for something just said there. For one whose knows_journeys is True.

        Args:
            name: Whether the street and the town are wanted too.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            What it said, as protocol.parse_here gives it - or None if it didn't answer in time, or went.
            It is the caller's to use and let go of: a position is never kept or logged.
        """
        return self._ask(f"where-{next(_journey_ids)}", "where", b"", wait, **({"name": True} if name else {}))

    def open_journey(self, app: str, name: str, mode: str, spot: Optional[Tuple[float, float]] = None,
                     metres: Optional[int] = None, wait: float = protocol.WHERE_WAIT) -> Optional[Dict]:
        """
        Has a phone open the way to a place in a map app. For one whose knows_journeys is True.

        Args:
            app: One of protocol.JOURNEY_APPS.
            name: The place, as it's said.
            mode: One of protocol.JOURNEY_WAYS.
            spot: Its latitude and longitude, or None for the name to be looked for.
            metres: With no spot, how long the journey there is from where the phone is, or None if that isn't known.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            {"app", "shown", "on_top"}, as journey_opened has them, on_top being True unless it said otherwise -
            or None if it didn't answer in time, or went.
        """
        where = {} if spot is None else {"latitude": spot[0], "longitude": spot[1]}
        if spot is None and metres is not None:
            where = {"metres": metres}
        return self._ask(f"journey-{next(_journey_ids)}", "open_journey", b"", wait, app=app, name=name, mode=mode,
                         **where)

    def call(self, number: str, name: str = "", wait: float = protocol.CALL_WAIT) -> Optional[str]:
        """
        Has a phone call a number, which the user has just said yes to. For one whose knows_calls is True.

        Args:
            number: One which phone_numbers.may_call.
            name: Whose it is, or "" if that isn't known.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            One of protocol.CALL_DID - or None if it didn't answer in time, or went. It is never asked again by itself.
        """
        answer = self._ask(f"call-{next(_call_ids)}", "call", b"", wait, number=number,
                           until=int(wall_clock()) + protocol.CALL_COUNTS, **({"name": name} if name else {}))
        return None if answer is None else answer["did"]

    def ask_player(self, wanted: bool = False, wait: float = protocol.PLAYER_WAIT) -> Optional[Dict]:
        """
        Asks a phone what plays on it, and has it say each change from then on. For one whose knows_player is True.

        Args:
            wanted: Whether the user has just spoken of the music there, so that he may be asked for the access.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            The player, as the attribute of that name has it - or None if it didn't answer in time, or went.
        """
        return self._ask(f"player-{next(_player_ids)}", "player_ask", b"", wait, **({"wanted": True} if wanted else {}))

    def tell_player(self, action: str, to: Optional[int] = None, wait: float = protocol.PLAYER_WAIT) -> Optional[Dict]:
        """
        Has a phone do something to the music on it. For one whose knows_player is True.

        Args:
            action: One of protocol.PLAYER_ACTIONS.
            to: With seek, where to in the song, in milliseconds.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            {"ok": True} once it has been passed on to the player, which itself answers nothing, {"ok": False, "problem":
            one of protocol.PLAYER_PROBLEMS} - or None if the phone didn't answer in time, or went.
        """
        return self._ask(f"player-{next(_player_ids)}", "player_do", b"", wait, do=action,
                         **({"to": int(to)} if to is not None else {}))

    def play_playlist(self, playlist: str, song: Dict, at: Optional[int] = None, age: int = 0, still: bool = False,
                      wait: float = protocol.PLAYLIST_WAIT) -> Optional[Dict]:
        """
        Has a phone's Symfonium play a playlist, from a place in its first song. For one whose knows_player is True.

        Args:
            playlist: Its name on the user's server, which has it already.
            song: What it begins with, as {"title", "artist", "album", "duration"}, the last in milliseconds or None.
            at: How far into that song it is to go on, in milliseconds, or None for its start.
            age: How long ago the song was there, in milliseconds. It is taken to have played on since.
            still: Whether it is paused there instead, so that it goes on from just there.
            wait: The longest to wait for its answer, in seconds, which is longer than the phone takes to give up.

        Returns:
            {"ok": True, "position": milliseconds} once that song plays there, {"ok": False, "problem": one of
            protocol.PLAYER_PROBLEMS} - or None if the phone didn't answer in time, or went.
        """
        names = {key: str(song.get(key) or "")[:MOST_SONG_NAME] for key in ("title", "artist", "album")}
        place = {} if at is None else {"at": int(at), "age": int(age), **({"still": True} if still else {})}
        return self._ask(f"player-{next(_player_ids)}", "player_play", b"", wait, playlist=playlist[:MOST_PLAYLIST_NAME],
                         song={**names, "duration": song.get("duration")}, **place)

    def ask_approval(self, id: str, description: str, wait: float) -> Optional[bool]:
        """
        Asks the user's OK on the satellite, and waits for the answer.
        For a satellite whose approves is True.

        Args:
            id: The request's id, as approvals gives it. The satellite knows it as "approval-" and this.
            description: What would be done, in a sentence, to show.
            wait: The longest to wait for the answer, in seconds.

        Returns:
            Whether the user approved - or None if there was no answer in time, the request
            had already been withdrawn, or the satellite went.
        """
        answer = self._ask(f"approval-{id}", "approval", b"", wait, description=description)
        return None if answer is None else answer["approved"]

    def withdraw_approval(self, id: str) -> bool:
        """
        Tells the satellite to stop asking for an approval, because it is settled or given up.
        Only sends, never waits for the satellite, and is remembered, so an ask_approval for
        the id which comes after is not sent. One waiting on it now ends with no answer, so
        it doesn't hold up whatever asks next.

        Args:
            id: The request's id, as for ask_approval.

        Returns:
            Whether the satellite was told.
        """
        with self._notes_lock:
            self._withdrawn.append(f"approval-{id}")
            waiting = self._note_waits.get(f"approval-{id}")
            if waiting is not None:
                waiting.arrived.set()
        return self.send("approval_withdraw", id=f"approval-{id}")

    def _ask(self, id: str, kind: str, payload: bytes, wait: float, /, **fields) -> Optional[Dict]:
        """
        Sends a request and waits for the satellite's answer to it.

        Args:
            id: What the answer will carry, unique across connections.
            kind: The message to send.
            payload: Its payload.
            wait: The longest to wait, in seconds.
            **fields: The rest of the message - even a "kind", as the Mac's power words have,
                as the arguments above are positional only.

        Returns:
            The answer, or None if there wasn't one in time, the message couldn't be sent
            or the satellite went.
        """
        waiting = _Wait()
        with self._notes_lock:
            # Checked under the lock _lost takes after it has made this False, so a
            # request is never left waiting on a satellite which has already gone.
            # A withdrawn approval is checked here too, so either this sees the withdrawal
            # or withdraw_approval ends the wait registered now.
            if not self._connected or id in self._withdrawn:
                return None
            self._note_waits[id] = waiting
        try:
            if not self.send(kind, payload, id=id, **fields):
                return None
            waiting.arrived.wait(wait)
            # Whatever came, even as the wait ran out.
            return waiting.answer
        finally:
            with self._notes_lock:
                del self._note_waits[id]

    def send_update(self, version: str, format: str, archive: bytes, proof: str, retry: bool) -> bool:
        """
        Sends the satellite an update: an offer, the archive in chunks, then the end.

        The archive goes in pieces of at most protocol.UPDATE_CHUNK, each a payload, as
        no message may carry more than protocol.MAX_AUDIO - and each written in slices,
        so a slow link takes it slowly rather than not at all (see UPDATE_SLICE).

        Args:
            version: The commit it is of - 40 hex digits.
            format: "zip" or "bundle", as the satellite said it takes.
            archive: The code itself.
            proof: The HMAC the satellite checks before it writes anything.
            retry: Whether this is the second go at the same version.

        Returns:
            False, as soon as any send fails - the satellite has gone.
        """
        id = f"update-{next(_update_ids)}"
        size = len(archive)
        chunks = math.ceil(size / protocol.UPDATE_CHUNK)
        if not self.send("update_offer", id=id, version=version, format=format, size=size, chunks=chunks,
                         proof=proof, retry=retry):
            return False
        for index in range(chunks):
            piece = archive[index * protocol.UPDATE_CHUNK:(index + 1) * protocol.UPDATE_CHUNK]
            if not self.send("update_chunk", piece, _sliced=True, id=id, index=index):
                return False
        return self.send("update_end", id=id)

    def send_wake_file(self, name: str, start: int, piece: Optional[bytes]) -> bool:
        """
        Answers a phone which asked for a piece of what it listens for its wake word with. In slices,
        as an update is (see UPDATE_SLICE): the phone may be out on a slow link.

        Args:
            name: The file's name, as the phone asked for it.
            start: How many bytes into the file the piece starts.
            piece: At most protocol.WAKE_PIECE bytes, or None if there is no such piece now.

        Returns:
            Whether it was sent.
        """
        if piece is None:
            return self.send("wake_file", name=name, problem="gone")
        return self.send("wake_file", piece, _sliced=True, name=name, **{"from": start})

    def restart(self) -> bool:
        """
        Has the satellite restart - Home Assistant's Restart button.

        Returns:
            Whether it was asked.
        """
        return self.send("restart")

    def close(self):
        """
        Lets the satellite go - when it has connected again, say, and this is the old
        connection. Everything waiting on it ends now, and serve() returns as soon as
        its stream next wakes. The socket is the caller's to close once it has.
        """
        self._lost()

    def _check_in(self):
        """Run between messages, and whenever the satellite is quiet for a moment: ends serve() if it's time."""
        if not self._connected:
            raise ConnectionError("Let go")
        if monotonic() - self._last_heard >= SILENT_FOR:
            # Not a ConnectionError, which the stream takes for the socket closing, and
            # says so instead.
            raise TimeoutError(f"Nothing heard from it for {SILENT_FOR:.0f} seconds")

    def _heard(self):
        self._last_heard = monotonic()

    def _handle(self, message: Dict, payload: bytes):
        """Acts on one message from the satellite."""
        handler = self._handlers.get(message["type"])
        if handler is None:
            logger.warning(f"The {self.name} satellite sent '{message['type']}', which the brain doesn't know")
            return
        # One bad message mustn't lose the satellite.
        try:
            if self.on_message is not None:
                self.on_message(self.name)
            handler(message, payload)
        except Exception:
            logger.exception(f"Handling '{message['type']}' from the {self.name} satellite failed")

    def _woken(self, message: Dict, payload: bytes):
        pre_roll = message.get("pre_roll")
        # It's sent as the recording's first piece, so is never more than a message holds.
        if isinstance(pre_roll, bool) or not isinstance(pre_roll, int) or not 0 <= pre_roll <= protocol.MAX_AUDIO // 2:
            pre_roll = None
        recording = message.get("recording")
        # In a conversation there the satellite sends it with no cap, as it's a turn of it - see
        # Satellite._begin - so the feed keeps as much as the longest turn.
        wake = {"talked_over": bool(message.get("talked_over")), "pre_roll": pre_roll,
                "feed": self._new_feed(recording if isinstance(recording, str) else None,
                                       uncapped=self.conversing)}
        # Only when it was, so a wake word's is as it was before presses were said.
        if message.get("pressed") is True:
            wake["pressed"] = True
        # A press the satellite can't listen to, with why as a kind - its session has the words.
        if isinstance(message.get("unheard"), str):
            wake["unheard"] = message["unheard"]
        self.wakes.put(wake)

    def _audio(self, message: Dict, payload: bytes):
        with self._feed_lock:
            feed = self._feed
        # None once the brain has stopped listening, while the last of it is still arriving.
        if feed is not None:
            feed.feed(np.frombuffer(payload, "<i2"))

    def _away(self, message: Dict, payload: bytes):
        self.away_reports.put({"rang": list(message.get("rang") or []),
                               "dismissed": list(message.get("dismissed") or []),
                               "ringing": list(message.get("ringing") or []),
                               "snoozed": self._snoozed(message.get("snoozed"))})

    @staticmethod
    def _snoozed(said) -> Dict[str, float]:
        """When each one snoozed on the satellite is to ring again, without any which makes no sense."""
        if not isinstance(said, dict):
            return {}
        # Up to a few thousand years from now, which a date can be made of.
        return {id: due for id, due in said.items()
                if type(due) in (int, float) and 0 <= due <= 1e11}

    def _note_saved(self, message: Dict, payload: bytes):
        file, error = message.get("file"), message.get("error")
        if isinstance(file, str):
            answer = {"file": file}
        elif isinstance(error, str):
            answer = {"error": error}
        else:
            logger.warning(f"The {self.name} satellite answered a note without saying where it was saved, "
                           f"or why not")
            return
        with self._notes_lock:
            waiting = self._waiting_for("note-", message.get("id"))
        # None once the wait has been given up, which a late answer is no reason to mind.
        if waiting is not None:
            waiting.answer = answer
            waiting.arrived.set()

    def _waiting_for(self, prefix: str, id) -> Optional[_Wait]:
        """The request an answer is for, if it's still waited on - and of the kind the answer is for. Call with _notes_lock held."""
        if isinstance(id, str) and id.startswith(prefix):
            return self._note_waits.get(id)
        return None

    def _approval_answer(self, message: Dict, payload: bytes):
        """The satellite's answer to an approval: taken only once, and only for one asked of this satellite."""
        approved = message.get("approved")
        with self._notes_lock:
            waiting = self._waiting_for("approval-", message.get("id"))
            # Not for an id never asked, nor one already answered (whose asker hasn't yet
            # forgotten it), nor one which isn't plainly yes or no. Each is warned of once.
            if waiting is None or waiting.arrived.is_set() or not isinstance(approved, bool):
                if waiting is not None or not isinstance(approved, bool):
                    logger.warning(f"The {self.name} satellite sent an approval answer which was dropped")
                else:
                    logger.warning(f"The {self.name} satellite answered an approval which isn't being asked")
                return
            waiting.answer = {"approved": approved}
            waiting.arrived.set()

    def _computer_done(self, message: Dict, payload: bytes):
        """The satellite's answer to a computer request: what it said, and for volume the level and mute."""
        said, error, level, muted = message.get("said"), message.get("error"), message.get("level"), message.get("muted")
        answer = {}
        if isinstance(said, str):
            answer["said"] = said
        if isinstance(error, str):
            answer["error"] = error
        if isinstance(level, int) and not isinstance(level, bool):
            answer["level"] = level
        if isinstance(muted, bool):
            answer["muted"] = muted
        with self._notes_lock:
            waiting = self._waiting_for("computer-", message.get("id"))
        # None once the wait has been given up, which a late answer is no reason to mind.
        if waiting is not None:
            waiting.answer = answer
            waiting.arrived.set()

    def _here(self, message: Dict, payload: bytes):
        """Where a phone says it is, given to whoever asked and to nobody else. Nothing of it is ever logged."""
        self._answered("where-", message, protocol.parse_here(message))

    def _journey_opened(self, message: Dict, payload: bytes):
        """What came of an open_journey - none, for what makes no sense."""
        app, shown = message.get("app"), message.get("shown")
        if app not in protocol.JOURNEY_APPS or shown not in protocol.JOURNEY_SHOWN:
            app, shown = None, "none"
        self._answered("journey-", message, {"app": app, "shown": shown, "on_top": message.get("on_top") is not False})

    def _player(self, message: Dict, payload: bytes):
        """The music on a phone, as it changes or as it was asked for. Nothing of it is ever logged."""
        if self.machine != "phone":
            logger.warning(f"The {self.name} satellite sent player, which was dropped: it isn't a phone")
            return
        said = {**protocol.parse_player(message), "said": monotonic()}
        self.player = said
        self._answered("player-", message, said)
        if self.on_player is not None:
            self.on_player(self.name, said)

    def _player_done(self, message: Dict, payload: bytes):
        """What came of a player_do or a player_play - refused, for what makes no sense."""
        position, problem = message.get("position"), message.get("problem")
        if message.get("ok") is True:
            whole = isinstance(position, int) and not isinstance(position, bool) and position >= 0
            answer = {"ok": True, **({"position": position} if whole else {})}
        else:
            answer = {"ok": False, "problem": problem if problem in protocol.PLAYER_PROBLEMS else "refused"}
        self._answered("player-", message, answer)

    def _call_done(self, message: Dict, payload: bytes):
        """What came of a call - none, for what makes no sense."""
        did = message.get("did")
        self._answered("call-", message, {"did": did if did in protocol.CALL_DID else "none"})

    def _answered(self, prefix: str, message: Dict, answer: Dict):
        """Gives an answer to whoever waits for it, once. One which is late, or was never asked for, is let go."""
        with self._notes_lock:
            waiting = self._waiting_for(prefix, message.get("id"))
            if waiting is not None and not waiting.arrived.is_set():
                waiting.answer = answer
                waiting.arrived.set()

    def _feishin_done(self, message: Dict, payload: bytes):
        """The satellite's answer to a feishin request: whether it was done and, if not, why - else dropped."""
        ok, problem = message.get("ok"), message.get("problem")
        with self._notes_lock:
            waiting = self._waiting_for("feishin-", message.get("id"))
            # Not for an id never asked, nor one given up on, which a late answer is no reason to mind.
            if waiting is None:
                return
            if not isinstance(ok, bool):
                logger.warning(f"The {self.name} satellite sent a feishin answer which was dropped")
                return
            answer = {"ok": ok}
            if not ok:
                answer["problem"] = problem if problem in protocol.FEISHIN_PROBLEMS else "failed"
            waiting.answer = answer
            waiting.arrived.set()

    def _feishin_state(self, message: Dict, payload: bytes):
        """What Feishin is doing, from a satellite which said it can drive it - kept only if well formed."""
        if not self.feishin:
            logger.warning(f"The {self.name} satellite sent a feishin_state without saying it drives Feishin")
            return
        raw = message.get("state")
        state = None if raw is None else protocol.parse_feishin_state(raw)
        # A message with no state at all isn't "no connection", which is said as a null one.
        if "state" not in message or (raw is not None and state is None):
            logger.warning(f"The {self.name} satellite sent a feishin_state which was dropped")
            return
        self.feishin_state = state
        if self.on_feishin_state is not None:
            self.on_feishin_state(state)

    def _update_result(self, message: Dict, payload: bytes):
        """How the satellite's update went, kept only if it is well formed - else logged and dropped."""
        version, ok, error, needs = message.get("version"), message.get("ok"), message.get("error"), message.get("needs_you")
        valid = isinstance(version, str) and protocol.COMMIT.fullmatch(version) and isinstance(ok, bool)
        if valid and needs is not None:
            valid = (isinstance(needs, list) and len(needs) <= MOST_NEEDS_YOU
                     and all(isinstance(each, dict) and isinstance(each.get("why"), str)
                             and isinstance(each.get("command"), str) for each in needs))
        if not valid:
            logger.warning(f"The {self.name} satellite sent an update_result which was dropped")
            return
        result = {"version": version, "ok": ok}
        if isinstance(error, str):
            result["error"] = error[:protocol.MOST_UPDATE_ERROR]
        if needs is not None:
            result["needs_you"] = [{"why": each["why"][:MOST_NEEDS_YOU_TEXT], "command": each["command"][:MOST_NEEDS_YOU_TEXT]}
                                   for each in needs]
        if self.on_update_result is not None:
            self.on_update_result(self.name, result)

    def _quitting(self, message: Dict, payload: bytes):
        """The satellite going because the user chose Quit, which it says just before it closes the connection."""
        logger.info(f"The {self.name} satellite is quitting, as the user chose")
        self.quitting = True

    def _update_installing(self, message: Dict, payload: bytes):
        """The satellite saying it has begun installing a version, from which it restarts."""
        version = message.get("version")
        if not (isinstance(version, str) and protocol.COMMIT.fullmatch(version)):
            logger.warning(f"The {self.name} satellite sent an update_installing which was dropped")
            return
        if self.on_update_installing is not None:
            self.on_update_installing(self.name, version)

    def _list_from_payload(self, what: str, payload: bytes) -> Optional[list]:
        """The JSON list a satellite sent as a payload - None, with a warning, if it didn't say it opens or this isn't one."""
        if not self.opens:
            logger.warning(f"The {self.name} satellite sent its {what} without saying it opens things")
            return None
        try:
            sent = json.loads(payload.decode("utf-8"))
        except ValueError:
            sent = None
        if not isinstance(sent, list):
            logger.warning(f"The {self.name} satellite sent its {what} as something which isn't a list")
            return None
        return sent

    def _apps(self, message: Dict, payload: bytes):
        """The apps the satellite can open, from one which said it opens things."""
        sent = self._list_from_payload("apps", payload)
        if sent is None:
            return
        apps = [app for app in sent[:MOST_APPS]
                if isinstance(app, dict) and isinstance(app.get("id"), str) and len(app["id"]) <= MOST_APP_ID
                and isinstance(app.get("name"), str) and 1 <= len(app["name"]) <= MOST_NAME
                and app.get("kind") in protocol.APP_KINDS]
        if len(apps) < len(sent):
            logger.warning(f"The {self.name} satellite sent {len(sent) - len(apps)} apps which were dropped")
        if self.on_apps is not None:
            self.on_apps(self.name, [{key: app[key] for key in ("id", "name", "kind")} for app in apps])

    def _windows(self, message: Dict, payload: bytes):
        """The names of the windows open on the satellite, from one which said it opens things."""
        sent = self._list_from_payload("windows", payload)
        if sent is None:
            return
        windows = [each for each in sent[:MOST_WINDOWS] if isinstance(each, str) and len(each) <= MOST_NAME]
        if len(windows) < len(sent):
            logger.warning(f"The {self.name} satellite sent {len(sent) - len(windows)} window names which were dropped")
        if self.on_windows is not None:
            self.on_windows(self.name, windows)

    def _media(self, message: Dict, payload: bytes):
        """A button of Windows' media controls, from a satellite which said it has them."""
        action = message.get("action")
        if not self.media_controls:
            logger.warning(f"The {self.name} satellite sent a media button without saying it has media controls")
        elif not isinstance(action, str) or action not in protocol.MEDIA_ACTIONS:
            logger.warning(f"The {self.name} satellite sent a media button which isn't one: {ascii(action)[:40]}")
        else:
            self.media_presses.put(action)

    def _shortcut_taken(self, message: Dict, payload: bytes):
        """Whether another program has the shortcut the satellite listens on, as it says each time that changes."""
        taken = message.get("taken")
        if isinstance(taken, bool):
            self.shortcut_taken = taken
        else:
            logger.warning(f"The {self.name} satellite sent shortcut_taken without true or false: {ascii(taken)[:40]}")

    def _microphone(self, message: Dict, payload: bytes):
        """What the satellite says is wrong with its microphone, or that nothing is any more - kept only if it is one the brain knows."""
        problem = message.get("problem", "")
        if problem is None or (isinstance(problem, str) and problem in protocol.MIC_PROBLEMS):
            if problem != self.mic_problem:
                logger.info(f"The {self.name} satellite's microphone: {problem or 'nothing wrong any more'}")
            self.mic_problem = problem
        else:
            logger.warning(f"The {self.name} satellite sent a microphone problem the brain doesn't know: "
                           f"{ascii(problem)[:40]}")

    def _say(self, message: Dict, payload: bytes):
        """Something the satellite asks Nova to say for it, by its kind - passed to its session, which has the sentences."""
        what = message.get("what")
        if not isinstance(what, str):
            logger.warning(f"The {self.name} satellite sent a say without saying what: {ascii(what)[:40]}")
        elif self.on_say is not None:
            self.on_say(what)

    def _wake_file(self, message: Dict, payload: bytes):
        """A phone asking for a piece of what it listens for its wake word with - passed to its session, which answers."""
        name, start = message.get("name"), message.get("from")
        if (self.machine != "phone" or not isinstance(name, str) or len(name) > MOST_NAME
                or isinstance(start, bool) or not isinstance(start, int)):
            logger.warning(f"The {self.name} satellite asked for a wake word file in a way which makes no sense")
        elif self.on_wake_file is not None:
            self.on_wake_file(name, start)

    def _bluetooth(self, message: Dict, payload: bytes):
        """
        The devices a phone is paired with, for the user to choose their car from. Their names are the
        user's own, so nothing of them is ever logged.
        """
        try:
            sent = json.loads(payload.decode("utf-8"))
        except ValueError:
            sent = None
        if self.machine != "phone" or not isinstance(sent, list):
            logger.warning(f"The {self.name} satellite sent Bluetooth devices which were dropped: it isn't a "
                           f"phone, or they aren't a list")
            return
        devices = [{"id": each["id"], "name": each["name"]} for each in sent[:protocol.MOST_BLUETOOTH]
                   if isinstance(each, dict) and isinstance(each.get("id"), str)
                   and protocol.BLUETOOTH_ID.fullmatch(each["id"])
                   and isinstance(each.get("name"), str) and 1 <= len(each["name"]) <= MOST_NAME]
        if len(devices) < len(sent):
            logger.warning(f"The {self.name} satellite sent {len(sent) - len(devices)} Bluetooth devices which were "
                           f"dropped")
        if self.on_bluetooth is not None:
            self.on_bluetooth(self.name, devices)

    def _drive_message(self, message: Dict, payload: bytes):
        """
        What a phone says of its drive, passed on in order. What makes no sense is passed on as nothing at all -
        an empty key, or a signature of nothing - to be refused as a wrong one is, so the phone always hears
        back. None of it is logged but its kind.
        """
        kind = message["type"]
        if self.machine != "phone":
            logger.warning(f"The {self.name} satellite sent {kind}, which only a phone does")
            return
        how = message.get("how")
        self.drive_messages.put({"type": kind, "how": how if isinstance(how, str) else "",
                                 "key": _decoded(message.get("key")), "signature": _decoded(message.get("signature")),
                                 "big": message.get("big") is True, "aloud": message.get("aloud") is True})
        self.drive_said.set()

    def _at_home(self, message: Dict, payload: bytes):
        """Whether the satellite is on the home network, as it says on connecting and each time that changes."""
        home = message.get("home")
        if not isinstance(home, bool):
            logger.warning(f"The {self.name} satellite sent at_home without true or false: {ascii(home)[:40]}")
            return
        changed = self.away == home
        self.away, self.said_home = not home, home
        if changed:
            logger.info(f"The {self.name} satellite is {'home again' if home else 'away from home'}")
            if self.on_whereabouts is not None:
                self.on_whereabouts()

    def _new_feed(self, recording: Optional[str], open: bool = False, uncapped: bool = False) -> AudioFeed:
        """
        Starts a feed for the recording the satellite is about to send, ending any before it.

        Args:
            recording: What the satellite knows it by, e.g. "wake-3" - or None, from one
                which doesn't say.
            open: Whether it is a conversation's - see listen.
            uncapped: Whether it is a conversation's turn begun by the wake word or a press,
                which keeps as much as the longest turn rather than an ordinary request.

        Returns:
            The feed. Already ended if the satellite isn't connected.
        """
        feed = AudioFeed(max_seconds=MAX_TURN_FEED_SECONDS if uncapped else MAX_FEED_SECONDS, open=open)
        with self._feed_lock:
            # Checked under the lock, which _lost takes once it's no longer connected,
            # so a feed is never left waiting on a satellite which has gone.
            if not self._connected:
                feed.end()
                return feed
            old, self._feed, self._feed_recording = self._feed, feed, recording
        if old is not None:
            old.end()
        return feed

    def _echo_ready(self, message: Dict, payload: bytes):
        """Whether the satellite's echo canceller is taking Nova's own sound out, as it says each time that changes."""
        ready = message.get("ready")
        if isinstance(ready, bool):
            unheard = ready and message.get("unheard") is True
            if (ready, unheard) != (self.echo_ready, self.echo_unheard):
                # Said as it changes: it decides whether a voice may cut in on a reply there.
                if unheard:
                    logger.info(f"The {self.name} satellite's microphone doesn't hear its speaker, so none of "
                                f"Nova's own sound is in what it hears")
                else:
                    taking = "is" if ready else "isn't"
                    logger.info(f"The {self.name} satellite {taking} taking Nova's own sound out of what it hears")
            self.echo_ready = ready
            self.echo_unheard = unheard
            self._note_speaker(ready, unheard)
        else:
            logger.warning(f"The {self.name} satellite sent echo_ready without true or false: {ascii(ready)[:40]}")

    def _note_speaker(self, ready: bool, unheard: bool):
        """
        Keeps what the satellite last found of whether its microphone hears its speaker - see
        speaker_unheard - and tells the brain when that changes.

        Args:
            ready: Whether its echo canceller is ready, as it has just said.
            unheard: Whether that is because its microphone doesn't hear its speaker.
        """
        found = self.speaker_unheard
        if ready:
            found = unheard
        elif self.conversing:
            # Part way through a conversation its canceller is at work, so this is what it
            # found taken back: headphones remembered from the last one, and then the speaker
            # heard, which it hasn't yet lined up on. Outside one "not ready" only says its
            # canceller has been let go, which is nothing about its speaker.
            found = None
        if found == self.speaker_unheard:
            return
        self.speaker_unheard = found
        if self.on_speaker_unheard is not None:
            try:
                self.on_speaker_unheard()
            except Exception:
                # Never the end of reading the satellite: only this change went unpassed.
                logger.exception(f"Couldn't pass on what the {self.name} satellite found of its speaker")

    def _others_playing(self, message: Dict, payload: bytes):
        """Whether another app on a phone is playing music or speech, as it says each time that changes."""
        on = message.get("on")
        if self.machine != "phone" or not isinstance(on, bool):
            logger.warning(f"The {self.name} satellite sent playing, which was dropped: it isn't a phone, or didn't say "
                           f"true or false")
        elif not on:
            self.others_play_since = None
        elif self.others_play_since is None:
            self.others_play_since = monotonic()

    def _cut_in(self, message: Dict, payload: bytes):
        """The user pressed over a reply while the recording being sent was open: sets the feed's cut_in."""
        recording = message.get("recording")
        with self._feed_lock:
            feed = self._feed
            # Only for the recording being sent now - one which has been replaced is no
            # longer listened to. Without a number it's whichever is being sent, as a stop is.
            if recording is not None and recording != self._feed_recording:
                feed = None
        if feed is not None:
            feed.cut_in.set()

    def _end_feed(self, pressed: bool = False, limit: bool = False):
        """
        Ends the feed of the recording being sent, if there is one.

        Args:
            pressed: True when the satellite ended it on a press of its key.
            limit: True when the satellite ended it at the longest it sends for one request.
        """
        with self._feed_lock:
            feed, self._feed, self._feed_recording = self._feed, None, None
        if feed is not None:
            feed.end(pressed=pressed, limit=limit)

    def _lost(self):
        """Ends everything waiting on the satellite, now it has gone. Safe to call more than once."""
        self._connected = False
        self._end_feed()
        self.speaker._gone()
        # Without an answer, which is how a request tells it was the satellite going.
        with self._notes_lock:
            waiting = list(self._note_waits.values())
        for each in waiting:
            each.arrived.set()
