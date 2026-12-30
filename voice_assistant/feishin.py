"""
Feishin Module.

Plays Nova's music in Feishin, the music app on the PC or the Mac, for a satellite set to it
(see docs/decisions/0046). The user listens there already, so the music Nova is asked for goes
into Feishin's own queue, and its keys, its media controls and what it shows stay in one app.

The brain never reaches Feishin itself. This player sends the satellite what to do - play these
songs, pause, skip - and the satellite does it through Feishin's remote control on its own
computer, then says what Feishin is doing whenever that changes. So the truth is the last state
the satellite said, and every answer here is read from it. Finding the songs is the same as for
Nova's own player (NavidromeChooser), since Feishin is signed in to the same Navidrome and its
song ids are the library's.

Music the user starts in Feishin himself counts as the satellite's music. A paused queue is only
music for the rest of the house (has_music) if Feishin played within FRESH seconds and it hasn't
been moved away since, so yesterday's queue left paused is never woken from another room.

While Nova talks, Feishin is paused. Songs asked for meanwhile are put in at once, left paused, so
what Nova says is what Feishin did, and started once it has finished, never under the reply; a skip,
going back or carrying on is kept and sent then. It has no set_share or asked_for: Feishin's audio isn't in
the satellite's echo canceller's copy, so in an open conversation it stays paused to the end
(see ActionExecutor._until_the_conversation_ends) rather than playing on quietly.
"""

import logging
import math
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import requests

from voice_assistant.navidrome import NavidromeChooser, NavidromeError, goes_on_from
from voice_assistant.protocol import FEISHIN_CHUNK, FEISHIN_REPEATS

# Logger setup
logger = logging.getLogger(__name__)

# How long after Feishin last played its paused queue still counts as music for the rest of the
# house - a bare "play" said at another satellite, or "move the music" with nothing playing - in
# seconds. "Play" said at the satellite itself carries on with it however old it is.
FRESH = 3600

# How long to wait for the satellite to put songs in Feishin's queue, in seconds: it may have to
# open Feishin first, and Feishin takes the songs one at a time. Anything else is quick, and waits
# as long as the link does by default.
SONGS_WAIT = 90

# What to say for each reason the satellite gives for Feishin not doing something, and for no answer.
PROBLEMS = {
    "closed": "I couldn't open Feishin.",
    "remote_off": "Feishin's remote control is off. Turn it on in Feishin's settings, under Window.",
    "refused": "Feishin turned me down. Check the remote control's user and password in Nova's .env on this computer.",
    "signed_out": "Feishin isn't signed in to Navidrome.",
    "failed": "Feishin didn't answer.",
}
NO_ANSWER = PROBLEMS["failed"]
# For a setting asked of Feishin while it isn't running - it isn't opened just for that.
NOT_OPEN = "Feishin isn't open."

# Going back this far into a song starts it again, as on Nova's own player.
RESTART_AFTER = 3.0

# How many of the library's songs are kept, by id, and how long a song which couldn't be looked up
# is left before it's tried again, in seconds - so the settings page, which asks every second,
# doesn't ask Navidrome every second for a song it hasn't got, or while it's down.
MOST_KEPT_SONGS = 1000
RETRY_SONG_AFTER = 60.0

# How long Feishin may take to be seen playing a phone's music once it was told to, and then to be quiet once it is given
# back, in seconds - see _see_it_start.
STARTS_WITHIN = 5.0
QUIET_WITHIN = 2.0

# Navidrome's error code for something which isn't there.
NOT_FOUND = 70


class FeishinPlayer(NavidromeChooser):
    """Plays Navidrome's songs in Feishin on a satellite's computer, through the satellite."""

    name = "Feishin"
    # Navidrome and the satellite are both on the local network.
    needs_internet = False
    # Feishin plays and keeps its queue by itself: nothing to save over an update or a restart, and
    # its volume is its own.
    plays_on_its_own = True

    def __init__(self, url: str, username: str, password: str, satellite,
                 clock: Callable[[], float] = time.monotonic):
        """
        Args:
            url: Navidrome's address, e.g. "http://navidrome.local:4533".
            username: The Navidrome user to sign in as - the one Feishin is signed in as.
            password: Its password.
            satellite: The RemoteSatellite whose computer's Feishin plays the music.
            clock: Says the time in seconds, for how long ago Feishin played.
        """
        super().__init__(url, username, password)
        self.satellite = satellite
        self._clock = clock

        # Guards everything below. The satellite's states arrive on the link's thread; Feishin is
        # never asked anything while it's held, as that waits for the satellite.
        self._lock = threading.Lock()
        # Held across each lot of songs sent (_send_now), so two never go in at once, one on top of the
        # other. Taken before self._lock, never while it's held.
        self._send_lock = threading.Lock()
        # The last state heard, when it was heard (for where Feishin has got to since), and when
        # Feishin was last heard playing.
        self._latest: Optional[Dict] = None
        self._heard_at = 0.0
        self._last_played: Optional[float] = None
        # Set when the music is handed over to another satellite, until Feishin plays again.
        self._moved_away = False
        # Feishin's volume, None until it says one (it only says once it changes) or it's set here.
        self._volume: Optional[int] = None
        # While Nova talks: whether Feishin was playing as it began, whether it's to carry on after,
        # and a request kept until then - see pause_for_speech.
        self._talking = False
        self._interrupted = False
        self._resume_after = False
        self._kept: Optional[Callable[[], Optional[str]]] = None
        # Songs asked for meanwhile, put in Feishin paused (see _send_now): whether they're going in now,
        # whether they're in and wait to be started once Nova has finished, and whether a pause or a move
        # away came while they went in, so they're left paused.
        self._sending = False
        self._waiting = False
        self._cancelled = False
        # Skips and goings back asked for meanwhile, as (action, fields), done in turn after it.
        self._steps: List[Tuple[str, Dict]] = []
        # What gives music back to the phone it came from, while it waits here to be started: the phone has been paused by
        # then - see take_over.
        self._give_back: Optional[Callable[[], None]] = None
        # Whether songs are going into Feishin (see _send_queue), and whether it was paused meanwhile - by
        # the user, or for Nova to talk - so it isn't carried on once they're in.
        self._loading = False
        self._load_stopped = False
        # The library's songs by id, and when one which couldn't be looked up was tried.
        self._songs: Dict[str, Dict] = {}
        self._tried: Dict[str, float] = {}

        satellite.on_feishin_state = self._heard
        self._heard(satellite.feishin_state)

    @classmethod
    def from_config(cls, config, password: Optional[str], satellite) -> Optional["FeishinPlayer"]:
        """
        A Feishin player using the Navidrome config.yaml points at, or None if it isn't set up.

        Args:
            config: Configs loaded from config.yaml - navidrome.url and username.
            password: NAVIDROME_PASSWORD from .env.
            satellite: The RemoteSatellite whose Feishin plays the music.

        Returns:
            A FeishinPlayer, or None without an address, a username and a password.
        """
        settings = config.section("navidrome")
        url, username = (settings.get("url") or "").strip(), (settings.get("username") or "").strip()
        if not url or not username:
            logger.warning("Feishin plays Navidrome's songs, but navidrome.url or navidrome.username isn't set")
            return None
        if not password:
            logger.warning("Feishin plays Navidrome's songs, but NAVIDROME_PASSWORD isn't in .env")
            return None
        logger.info(f"Music on the {satellite.name} satellite plays in Feishin")
        return cls(url, username, password, satellite)

    # What the assistant asks for

    def play(self, query: Optional[str] = None, search_type: Optional[str] = None, offering: bool = False) -> Dict:
        """
        Plays something in Feishin, or carries on with what Feishin has queued.

        Args:
            query: What to play, e.g. "Gooba by 6ix9ine", or None to carry on with Feishin's
                queue, however long ago it played, opening Feishin if it's closed - or, with
                Feishin's queue empty, to play the liked songs.
            search_type: "track", "artist", "album" or "playlist" (a genre or mood).
            offering: Whether a download can be offered for a song Navidrome hasn't got, as
                NavidromePlayer.play has it.

        Returns:
            Dict with 'success' and a 'message', as NavidromePlayer.play's.
        """
        self.asks += 1
        if not query:
            state = self._state()
            # Closed, Feishin is opened and carries on with the queue it kept.
            if self.satellite.connected and (state is None or state["length"]):
                if self._keep_if_talking(self._carry_on_later):
                    return {"success": True, "message": "Resumed playback", "silent": True}
                problem, empty = self._resume()
                if problem:
                    return {"success": False, "message": problem}
                if not empty:
                    return {"success": True, "message": "Resumed playback", "silent": True}
                # Opened with nothing queued: the liked songs, as with no queue at all.
        try:
            songs, said = self.songs_for(query, search_type, offering)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            return {"success": False, "message": self._failure_message(e)}
        if not songs:
            result = {"success": False, "message": f"I couldn't find {query or 'anything to play'} on Navidrome."}
            if query:
                # Navidrome hasn't got it, which isn't the same as not being able to ask,
                # so whoever asked can offer to download it.
                result["missing"] = True
            return result
        problem = self._play_songs([song["id"] for song in songs if song.get("id")])
        if problem:
            return {"success": False, "message": problem}
        logger.info(f"Playing {said} in Feishin ({len(songs)} song{'s' if len(songs) != 1 else ''} queued)")
        return {"success": True, "message": f"Playing {said}"}

    def play_playlist(self, name: str, exact: bool = False, playlist_id: Optional[str] = None) -> Dict:
        """
        Plays one of the user's playlists in Feishin, shuffled - as NavidromePlayer.play_playlist.
        """
        self.asks += 1
        try:
            songs, said = self.playlist_songs(name, exact, playlist_id)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            return {"success": False, "message": self._failure_message(e)}
        if not songs:
            return self.not_found(name, exact, playlist_id)
        problem = self._play_songs([song["id"] for song in songs if song.get("id")])
        if problem:
            return {"success": False, "message": problem}
        return {"success": True, "message": f"Playing {said}"}

    def pause(self) -> Dict:
        """
        Pauses Feishin. With nothing playing there - Feishin paused, closed, or the satellite
        gone - nothing is asked, so a pause never opens Feishin, and it's paused already.
        """
        state = self._state()
        with self._lock:
            # Songs going in are kept paused from the first, so the state says paused: it's asked all the same,
            # so they aren't started once they're in.
            loading = self._loading
            if loading:
                self._load_stopped = True
        if (state is not None and state["playing"]) or loading:
            problem = self._ask("pause")
            if problem:
                return {"success": False, "message": problem}
        return {"success": True, "message": "Paused", "chime": True}

    def skip(self) -> Dict:
        state, problem = self._controllable()
        if problem:
            return problem
        if state is None or state["song"] is None:
            return {"success": False, "message": "There's nothing playing to skip."}
        return self._step("next", {}, {"success": True, "message": "Skipped", "silent": True})

    def previous(self) -> Dict:
        state, problem = self._controllable()
        if problem:
            return problem
        if state is None or state["song"] is None:
            return {"success": False, "message": "There's nothing to go back to."}
        with self._lock:
            place = self._place(state)
        if place > RESTART_AFTER or state["start"] + state["index"] == 0:
            return self._step("seek", {"position": 0.0}, {"success": True, "message": "Starting it again", "silent": True})
        return self._step("previous", {}, {"success": True, "message": "Previous song", "silent": True})

    def restart(self) -> Dict:
        state, problem = self._controllable()
        if problem:
            return problem
        if state is None or state["song"] is None:
            return {"success": False, "message": "There's nothing playing to start again."}
        return self._done(self._ask("seek", position=0.0),
                          {"success": True, "message": "Starting it again", "silent": True})

    def repeat(self, mode: str) -> Dict:
        mode = "all" if mode in ("all", "context", "playlist", "album") else mode
        messages = {"off": "Repeat off", "track": "Repeating this song", "all": "Repeating everything"}
        if mode not in messages:
            return {"success": False, "message": f"I don't know how to repeat '{mode}'."}
        problem = self._settable()
        if problem:
            return problem
        return self._done(self._ask("repeat", mode=mode), {"success": True, "message": messages[mode], "chime": True})

    def shuffle(self, enabled: bool) -> Dict:
        problem = self._settable()
        if problem:
            return problem
        return self._done(self._ask("shuffle", on=bool(enabled)),
                          {"success": True, "message": "Shuffle on" if enabled else "Shuffle off", "chime": True})

    def current_track(self) -> Dict:
        """The song Feishin has, as Feishin names it - so even one Nova's library hasn't got."""
        state = self._state()
        if state is None or state["song"] is None:
            return {"success": False, "message": "Nothing's playing."}
        song = state["song"]
        return {"success": True, "track": song["title"] or "something", "artist": song["artist"] or "someone"}

    def song_at(self, which: str) -> Optional[Dict]:
        """
        The song Feishin is playing, or the one before it in its queue, as Navidrome describes it -
        for adding to a playlist, or liking, by voice. A paused song is the one playing.

        Args:
            which: "this" for Feishin's song, "last" for the one before it in the queue.

        Returns:
            The song from Nova's library by Feishin's id, or None - with nothing playing, nothing
            before it, or a song the library hasn't got (Feishin signed in somewhere else), so
            liking it never likes another song.

        Raises:
            ValueError: If which is anything but "this" or "last".
        """
        song_id = self._id_at(which)
        return None if song_id is None else self._song(song_id)

    def has_song_at(self, which: str) -> bool:
        """
        Whether Feishin has a song there, whether or not the library has it - so a song_at of None
        for one it hasn't got is said as that, not as nothing playing.

        Args:
            which: "this" or "last", as song_at takes it.

        Raises:
            ValueError: If which is anything but "this" or "last".
        """
        return self._id_at(which) is not None

    # For the settings page

    def now_playing(self) -> Optional[Dict]:
        """
        The song Feishin has, for the settings page - None with nothing there.

        Returns:
            Dict of its "track", "artist" and "album"; whether it's "playing" - which it is while
            paused for the assistant to talk, as it carries on after; its "position" and "duration"
            in seconds; and its "cover" id, if any - as NavidromePlayer.now_playing's. The song is
            the library's by Feishin's id, or as Feishin names it if the library hasn't got it.
        """
        state = self._state()
        if state is None or state["song"] is None:
            return None
        feishin = state["song"]
        song = self._song(feishin["id"]) or {}
        with self._lock:
            playing = state["playing"] or (self._talking and self._resume_after)
            place = self._place(state)
        return {"track": song.get("title") or feishin["title"] or "Something",
                "artist": song.get("artist") or feishin["artist"] or "",
                "album": song.get("album") or feishin["album"] or "", "playing": playing,
                "position": round(place, 1), "duration": song.get("duration") or feishin["duration"] or None,
                "cover": song.get("coverArt")}

    def cover(self) -> Optional[Tuple[bytes, str]]:
        """The cover of Feishin's song, from the library - None without one, or for a song it hasn't got."""
        state = self._state()
        if state is None or state["song"] is None:
            return None
        return self._cover_art((self._song(state["song"]["id"]) or {}).get("coverArt"))

    def get_volume(self) -> Optional[int]:
        """
        Feishin's volume, as it last said or was last set here - None until then, as Feishin says its
        volume only once it changes. A change up or down can't be worked out from None, so is said to be
        unknown (ActionExecutor._change_music_volume); setting it and muting work all the same.
        """
        with self._lock:
            return self._volume

    def set_volume(self, percent) -> Dict:
        """
        Sets Feishin's volume - Nova's music volume for this satellite.

        Returns:
            Dict with 'success' and a spoken 'message', as VolumeControl.set's.
        """
        try:
            wanted = float(percent)
        except (TypeError, ValueError):
            wanted = math.nan
        if not math.isfinite(wanted):
            return {"success": False, "message": "I didn't catch what to set it to."}
        wanted = round(max(0.0, min(100.0, wanted)))
        problem = self._settable()
        if problem:
            return problem
        problem = self._ask("volume", percent=wanted)
        if problem:
            return {"success": False, "message": problem}
        with self._lock:
            self._volume = wanted
        logger.info(f"Feishin's volume set to {wanted}%")
        return {"success": True, "message": f"Music volume {wanted} percent."}

    # Making way for the assistant - see MusicHold

    def pause_for_speech(self):
        """
        Pauses Feishin while the assistant talks, if it's playing. A song or a playlist asked for
        meanwhile goes in at once, paused (see _send_now); carrying on, a skip or going back is kept.
        Either is started once the reply is over rather than under it. Music the user had paused
        himself stays paused afterwards.
        """
        state = self._state()
        with self._lock:
            # Songs going in are as good as playing: kept paused until Nova has finished, then carried on.
            # And so is a phone's music which was only just told to start.
            playing = (state is not None and state["playing"]) or self._loading or self._give_back is not None
            if self._loading:
                self._load_stopped = True
            self._talking = True
            self._interrupted = self._resume_after = playing
            self._kept = None
            self._steps = []
        if playing:
            problem = self._ask("pause")
            if problem:
                logger.warning(f"Couldn't pause Feishin for Nova to talk: {problem}")

    def resume_after_speech(self):
        """
        Starts Feishin again once the assistant has finished: carries on with what it paused, or the songs
        put in paused meanwhile, after any skip or going back asked for meanwhile - or sends a bare "play"
        kept until now.
        """
        with self._lock:
            self._talking = False
            if self._sending:
                # Songs asked for meanwhile are still going in, paused: _send_now starts them once it has
                # finished with them, with any skip asked for since, rather than this now under the rest
                # going in, or the old queue just before they replace it.
                self._kept, self._resume_after = None, False
                return
            kept, resume, steps = self._kept, self._resume_after, self._steps
            self._kept, self._resume_after, self._steps, self._waiting = None, False, [], False
            if resume and kept is None and not steps and self._loading:
                # Carried on once they're in, from the song asked for, rather than now from the first.
                self._load_stopped = False
                return
        problem = kept() if kept is not None else None
        for action, fields in steps:
            problem = problem or self._ask(action, **fields)
        # Skipped or gone back while paused, Feishin is carried on after, as it was playing.
        if kept is None and resume:
            problem = problem or self._ask("resume")
        if problem:
            logger.warning(f"Couldn't start Feishin again after Nova talked: {problem}")
        self._see_it_start(failed=bool(problem))

    def _see_it_start(self, failed: bool = False):
        """
        Has a phone's music given back to it unless Feishin is seen to play it, on a thread of its own: Feishin says only
        that it was told to, and the phone has been paused by now. Nothing for any other music.

        Args:
            failed: Whether it's known already that it didn't start.
        """
        with self._lock:
            give_back = self._give_back
        if give_back is None:
            return

        def watch():
            until = time.monotonic() + (0 if failed else STARTS_WITHIN)
            while True:
                # Seen to play, it's Feishin's (see _note), and so it is once he has said something else of it.
                self._state()
                with self._lock:
                    if self._give_back is not give_back or self._talking:
                        return
                    if time.monotonic() >= until:
                        self._give_back = None
                        break
                time.sleep(0.05)
            # It may only be slow, and start all the same: so it's told to pause, which it does after.
            self._ask("pause")
            until = time.monotonic() + QUIET_WITHIN
            while (state := self._state()) is not None and state["playing"]:
                if time.monotonic() >= until:
                    logger.warning("Feishin started a phone's music late, and keeps it")
                    return
                time.sleep(0.05)
            give_back()

        threading.Thread(target=watch, daemon=True, name="give-back").start()

    def hold_for_speech(self) -> bool:
        """
        Keeps the music just asked for until the assistant has finished talking - for music asked
        for in an open conversation, which Feishin would otherwise play through every reply and
        into the open microphone (see ActionExecutor._until_the_conversation_ends).

        Returns:
            True when it waits for resume_after_speech: songs put in paused or a request kept while Nova
            talks, or Feishin playing, which is paused now to carry on then. False with nothing to keep.
        """
        with self._lock:
            if self._kept is not None or self._waiting:
                return True
        state = self._state()
        if state is None or not state["playing"]:
            return False
        if self._ask("pause"):
            # Never let this stop the reply - it plays now instead.
            logger.warning("Couldn't keep Feishin paused until the conversation is over")
            return False
        with self._lock:
            self._resume_after = True
        logger.info("Kept Feishin paused until the conversation is over")
        return True

    def cancel_resume(self):
        """Keeps Feishin paused once the assistant has finished - it was asked to pause - and drops anything kept."""
        with self._lock:
            self._resume_after = self._waiting = False
            self._cancelled = True
            self._kept = self._give_back = None
            self._steps = []

    def was_playing(self) -> bool:
        """Whether Feishin was playing when the user started speaking."""
        with self._lock:
            return self._interrupted

    # Moving the music to another player, and taking it from one

    def has_music(self) -> bool:
        """
        Whether Feishin has music for the rest of the house to find: a queue, playing now or
        played within FRESH seconds, and not moved away since it last played.
        """
        state = self._state()
        if state is None or not state["length"]:
            return False
        with self._lock:
            if self._moved_away:
                return False
            if state["playing"]:
                return True
            return self._last_played is not None and self._clock() - self._last_played <= FRESH

    def is_playing(self) -> bool:
        """
        Whether Feishin is playing - which it is while held for the assistant to talk, if it was
        playing before, as it carries on after.
        """
        state = self._state()
        if state is None or not state["length"]:
            return False
        with self._lock:
            return self._interrupted if self._talking else state["playing"]

    def hand_over(self) -> Optional[Dict]:
        """
        Gives up the music, to be played by another player from the same place, and pauses Feishin -
        its queue is left as it is (Feishin has no stop, and clearing would wipe the user's queue).
        It's marked moved away, so it isn't found as music again until Feishin plays.

        Only the window of Feishin's queue the satellite reports goes - at most FEISHIN_WINDOW songs
        around the one playing, not the whole of a longer queue - and only the songs Nova's library
        has, as the other player could play no others.

        Returns:
            Dict as NavidromePlayer.hand_over's: the "queue" of songs from the library and how it was
            "unshuffled" (the same, as Feishin keeps its own shuffle), the "index" of the song
            playing and its "position" in seconds, and the "repeat" and "shuffle" modes. None with
            no music, or none of it in the library.

        Raises:
            RuntimeError: Feishin couldn't be paused, so the music stays where it is rather than
                playing in two places.
        """
        state = self._state()
        given = self._in_window()
        if given is None or state is None:
            return None
        if state["playing"] and self._ask("pause"):
            raise RuntimeError("Feishin couldn't be paused to move its music")
        latest = self._state() or state
        same_song = latest["song"] is not None and state["song"] is not None and latest["song"]["id"] == state["song"]["id"]
        with self._lock:
            # Where it was paused, unless its song isn't in the library, so that the next one goes on from its start.
            if state["song"] is not None and given["queue"][given["index"]]["id"] == state["song"]["id"]:
                given["position"] = self._place(latest if same_song else state)
            self._moved_on()
        logger.info(f"Handed Feishin's music over ({len(given['queue'])} songs)")
        return given

    def _moved_on(self):
        """Its music is another player's now: nothing is left here to carry on. Called with the lock held."""
        self._moved_away = True
        # Nothing's left here to carry on after the reply, to have been playing, or to have been asked for.
        self._resume_after = self._interrupted = self._waiting = False
        self._cancelled = True
        self._kept = self._give_back = None
        self._steps = []

    def handing_over(self) -> Optional[Dict]:
        """
        What hand_over gives, with Feishin left playing - for a phone, which takes some seconds to begin. Of a longer queue
        than the satellite can report it is the whole of it, where Navidrome has that: Feishin keeps it there.
        """
        given, state = self._in_window(), self._state()
        if given is None or state is None or state["length"] <= len(state["queue"]):
            return given
        try:
            kept = self._call("getPlayQueue").get("playQueue", {}).get("entry") or []
        except (requests.RequestException, NavidromeError, ValueError) as e:
            self._log_unasked("the whole of Feishin's queue", e)
            return given
        first, current = state["start"], state["start"] + state["index"]
        if ([song.get("id") for song in kept[first:first + len(state["queue"])]] != state["queue"]
                or not all(song.get("id") for song in kept)):
            # It was kept before the queue was changed.
            return given
        return {**given, "queue": kept, "unshuffled": list(kept), "index": current}

    def _in_window(self) -> Optional[Dict]:
        """The part of Feishin's music the satellite reports, as hand_over gives it."""
        state = self._state()
        if state is None or not self.has_music():
            return None
        songs: List[Dict] = []
        index, playing_found = 0, False
        for place, song_id in enumerate(state["queue"]):
            song = self._song(song_id)
            if song is None:
                continue
            if place < state["index"]:
                index += 1
            elif place == state["index"]:
                playing_found = True
            songs.append(song)
        if index >= len(songs):
            return None
        with self._lock:
            position = self._place(state) if playing_found else 0.0
        return {"queue": songs, "unshuffled": list(songs), "index": index, "position": position,
                "repeat": state["repeat"], "shuffle": state["shuffle"]}

    def now_at(self) -> Optional[Tuple[str, float, bool]]:
        """Where Feishin's music is by now, as NavidromePlayer.now_at has it."""
        state = self._state()
        if state is None or state["song"] is None:
            return None
        with self._lock:
            return state["song"]["id"], self._place(state), state["playing"]

    def goes_on(self) -> bool:
        """Whether Feishin plays, or will once the assistant has finished talking - as NavidromePlayer.goes_on."""
        state = self._state()
        if state is None:
            return False
        with self._lock:
            return self._resume_after if self._talking else state["playing"]

    def is_paused(self) -> bool:
        """Whether Feishin says it has music which was paused - not once it, or its computer, has gone."""
        state = self._state()
        return state is not None and bool(state["length"]) and not self.goes_on()

    def last_heard(self) -> Optional[float]:
        """When Feishin was last heard playing, as NavidromePlayer.last_heard has it."""
        playing = self.is_playing()
        with self._lock:
            return self._clock() if playing else self._last_played

    def let_go(self):
        """
        Pauses Feishin as another player has its music now. Its queue stays, but isn't found as music until it plays again.

        Raises:
            RuntimeError: Feishin couldn't be paused.
        """
        state = self._state()
        if state is not None and state["playing"] and self._ask("pause"):
            raise RuntimeError("Feishin couldn't be paused as its music moved")
        with self._lock:
            self._moved_on()

    def take_over(self, state: Dict) -> Dict:
        """
        Plays what another player handed over in Feishin, from the same place, with its repeat and
        shuffle - put in now, and started once the assistant has finished talking, if it's talking now.

        Args:
            state: What the other player's hand_over gave. One from a phone may have a "give_back", which is called if
                Feishin then isn't seen to start it: the phone's is paused by then.

        Returns:
            Dict with 'success' and a 'message'.
        """
        ids: List[str] = []
        index, position = 0, 0.0
        for place, song in enumerate(state["queue"]):
            if not song.get("id"):
                continue
            if place < state["index"]:
                index += 1
            elif place == state["index"]:
                position = float(state.get("position") or 0.0)
            ids.append(song["id"])
        if index >= len(ids):
            return {"success": False, "message": "There's nothing to play."}
        repeat, shuffle = state.get("repeat"), bool(state.get("shuffle"))

        def start(paused: bool) -> Optional[str]:
            problem = (self._send_queue_from_a_phone(ids, state, paused) if state.get("now_at")
                       else self._send_queue(ids, index, position, paused))
            if problem:
                return problem
            # The music has moved even if these don't take, so they're only noted.
            if repeat in FEISHIN_REPEATS and self._ask("repeat", mode=repeat):
                logger.warning("Couldn't set Feishin's repeat to the music's")
            if self._ask("shuffle", on=shuffle):
                logger.warning("Couldn't set Feishin's shuffle to the music's")
            return None

        problem = self._send_now(start, state.get("give_back"))
        if problem:
            return {"success": False, "message": problem}
        if state.get("give_back") is not None:
            now = self._state()
            with self._lock:
                # Neither while it waits for the assistant, after whom it's looked at, nor once he has said pause.
                watched = not (self._waiting or self._cancelled or self._load_stopped or (now and now["playing"]))
                if watched:
                    self._give_back = state["give_back"]
            if watched:
                self._see_it_start()
        return {"success": True, "message": "Playing"}

    def close(self):
        """
        Stops listening to the satellite. Feishin is left as it is - it plays on through Nova's
        updates and restarts, and has nothing for Nova to save.
        """
        if self.satellite.on_feishin_state == self._heard:
            self.satellite.on_feishin_state = None

    # Feishin's state

    def _heard(self, state: Optional[Dict]):
        """The satellite's listener: a new state from Feishin, or None for no connection to it."""
        with self._lock:
            self._note(state)

    def _note(self, state: Optional[Dict]):
        """
        Takes in a state, if it's new. Called with the lock held.

        Feishin was playing up to now if it is now or was as last heard - so a pause says when it
        stopped. Starting to play again ends being moved away.
        """
        if state is self._latest:
            return
        now = self._clock()
        was_playing = self._latest is not None and self._latest["playing"]
        playing = state is not None and state["playing"]
        if was_playing or playing:
            self._last_played = now
        if playing and not was_playing:
            self._moved_away = False
        if playing:
            self._give_back = None
        self._latest, self._heard_at = state, now
        # A state with no volume yet leaves one set here as it was.
        if state is not None and state["volume"] is not None:
            self._volume = state["volume"]

    def _state(self) -> Optional[Dict]:
        """
        What Feishin is doing as the satellite last said - None for no connection to Feishin, or a
        satellite which has gone, which is no music. Taken in here as well as by the listener, so a
        state is never missed.
        """
        if not self.satellite.connected:
            return None
        state = self.satellite.feishin_state
        with self._lock:
            self._note(state)
        return state

    def _id_at(self, which: str) -> Optional[str]:
        """Feishin's id of the song playing ("this") or the one before it in its queue ("last"), or None."""
        if which not in ("this", "last"):
            raise ValueError(f"No song is called {which!r}")
        state = self._state()
        if state is None or state["song"] is None:
            return None
        if which == "this":
            return state["song"]["id"]
        place = state["index"] - 1
        return state["queue"][place] if 0 <= place < len(state["queue"]) else None

    def _place(self, state: Dict) -> float:
        """
        How far into its song Feishin is, in seconds: where it said, and, if it's playing, how long
        since - it says where it is only every few seconds. Called with the lock held.
        """
        place = state["position"]
        if state["playing"] and state is self._latest:
            place += max(0.0, self._clock() - self._heard_at)
            duration = (state["song"] or {}).get("duration") or 0
            if duration > 0:
                place = min(place, duration)
        return place

    def _controllable(self) -> Tuple[Optional[Dict], Optional[Dict]]:
        """
        Feishin's state, for skipping and going back - None with Feishin not open, which is nothing
        playing, as a control doesn't open it - or what to say instead: no answer from a satellite
        which has gone.
        """
        if not self.satellite.connected:
            return None, {"success": False, "message": NO_ANSWER}
        return self._state(), None

    def _settable(self) -> Optional[Dict]:
        """
        What to say instead of setting Feishin's repeat, shuffle or volume - no answer from a
        satellite which has gone, and Feishin not open, which it isn't opened for - or None to set it.
        """
        if not self.satellite.connected:
            return {"success": False, "message": NO_ANSWER}
        if self._state() is None:
            return {"success": False, "message": NOT_OPEN}
        return None

    # The library

    def _song(self, song_id: str) -> Optional[Dict]:
        """
        A song from Nova's library by its id - a copy, kept for next time - or None if the library
        hasn't got it or couldn't be asked, which is tried again after RETRY_SONG_AFTER.
        """
        with self._lock:
            if song_id in self._songs:
                return dict(self._songs[song_id])
            tried = self._tried.get(song_id)
            if tried is not None and self._clock() - tried < RETRY_SONG_AFTER:
                return None
        try:
            song = self._call("getSong", id=song_id).get("song")
        except NavidromeError as e:
            if e.code != NOT_FOUND:
                self._failure_message(e)
            song = None
        except (requests.RequestException, ValueError) as e:
            self._failure_message(e)
            song = None
        with self._lock:
            if not isinstance(song, dict) or song.get("id") != song_id:
                if len(self._tried) >= MOST_KEPT_SONGS:
                    self._tried.clear()
                self._tried[song_id] = self._clock()
                return None
            if len(self._songs) >= MOST_KEPT_SONGS:
                self._songs.pop(next(iter(self._songs)))
            self._songs[song_id] = song
            self._tried.pop(song_id, None)
            return dict(song)

    # Sending Feishin what to do

    def _ask(self, action: str, wait: Optional[float] = None, **fields) -> Optional[str]:
        """
        Has the satellite do something in Feishin. Never called with the lock held.

        Returns:
            None once it's done, else what to say: one of PROBLEMS.
        """
        if not self.satellite.connected:
            return NO_ANSWER
        try:
            if wait is None:
                answer = self.satellite.ask_feishin(action, **fields)
            else:
                answer = self.satellite.ask_feishin(action, wait=wait, **fields)
        except ValueError as e:
            logger.error(f"Couldn't ask Feishin to {action}: {e}")
            return NO_ANSWER
        if answer is None:
            logger.warning(f"Feishin on the {self.satellite.name} satellite didn't answer {action}")
            return NO_ANSWER
        if answer.get("ok"):
            return None
        problem = answer.get("problem")
        logger.warning(f"Feishin on the {self.satellite.name} satellite couldn't {action}: {problem}")
        return PROBLEMS.get(problem, NO_ANSWER)

    @staticmethod
    def _done(problem: Optional[str], reply: Dict) -> Dict:
        """The reply, if Feishin did it, else what went wrong."""
        return {"success": False, "message": problem} if problem else reply

    def _send_now(self, send: Callable[[bool], Optional[str]], give_back: Optional[Callable[[], None]] = None
                  ) -> Optional[str]:
        """
        Puts songs in Feishin at once, so what the assistant says is what Feishin did, never that it's
        playing when Feishin couldn't. While the assistant talks they go in paused, and are started by
        resume_after_speech once it has finished rather than under the reply. Music asked for is what
        plays then, so a request or a skip kept before it is dropped. One lot of songs goes in at a
        time, so a second waits for the first rather than landing among it.

        Args:
            send: Puts the songs in, left paused if it's given True; says what went wrong, or None.
            give_back: Gives the songs back to where they came from, if they are in and then can't be started.

        Returns:
            What went wrong, or None once the songs are in.
        """
        with self._send_lock:
            with self._lock:
                talking = self._talking
                self._cancelled = False
                if talking:
                    self._sending = True
                    self._kept, self._steps = None, []
                self._give_back = None
            if not talking:
                return send(False)
            try:
                problem = send(True)
            except BaseException:
                with self._lock:
                    self._sending = False
                raise
            with self._lock:
                self._sending = False
                if problem:
                    # Feishin may have lost its queue part way, so nothing is started after the reply,
                    # which says what went wrong.
                    self._resume_after = False
                    self._steps = []
                    return problem
                if self._cancelled:
                    # Paused or moved away while they went in (cancel_resume, hand_over): left paused.
                    return None
                if self._talking:
                    self._waiting = self._resume_after = True
                    self._give_back = give_back
                    return None
                steps, self._steps = self._steps, []
            # The assistant finished while they went in, so nothing else will start them.
            for action, fields in steps:
                problem = problem or self._ask(action, **fields)
            with self._lock:
                if self._cancelled:
                    return problem
                if self._talking:
                    # Talking again already: started once that has finished instead.
                    self._waiting = self._resume_after = True
                    self._give_back = give_back
                    return problem
            return problem or self._ask("resume")

    def _keep_if_talking(self, send: Callable[[], Optional[str]]) -> bool:
        """
        Keeps send for resume_after_speech while the assistant talks, saying whether it did - for a bare
        "play" (_carry_on_later), which can't go in paused as songs can: there's no opening Feishin or
        carrying on its queue without it playing. Music asked for is what plays then, so a skip or going
        back kept before it is dropped.
        """
        with self._lock:
            if self._talking:
                self._kept = send
                self._steps = []
            return self._talking

    def _step(self, action: str, fields: Dict, reply: Dict) -> Dict:
        """
        Skips, goes back or starts the song again in Feishin - or, while the assistant talks, keeps it for
        resume_after_speech, as a play is kept, since Feishin would start playing under the reply.

        Returns:
            The reply, if it's done or kept, else what went wrong.
        """
        with self._lock:
            if self._talking:
                self._steps.append((action, fields))
                return reply
        return self._done(self._ask(action, **fields), reply)

    def _resume(self) -> Tuple[Optional[str], bool]:
        """
        Has Feishin carry on - opened first, if it's closed, with the queue it kept.

        Returns:
            What went wrong, or None; and whether Feishin, once done, says its queue is empty.
        """
        opening = self._state() is None
        # Opening Feishin takes a while.
        problem = self._ask("resume", SONGS_WAIT if opening else None)
        if problem:
            return problem, False
        state = self._state()
        return None, state is not None and not state["length"]

    def _carry_on_later(self) -> Optional[str]:
        """A bare "play" kept while the assistant talked: carries on, or plays the liked songs if Feishin has nothing."""
        problem, empty = self._resume()
        if problem or not empty:
            return problem
        try:
            songs, _ = self.songs_for(None, None)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            return self._failure_message(e)
        if not songs:
            return "I couldn't find anything to play on Navidrome."
        return self._send_queue([song["id"] for song in songs if song.get("id")], 0, 0.0)

    def _play_songs(self, ids: List[str]) -> Optional[str]:
        """Replaces Feishin's queue with these songs, from the first - paused while the assistant talks, as _send_now."""
        return self._send_now(lambda paused: self._send_queue(ids, 0, 0.0, paused))

    def _send_queue(self, ids: List[str], index: int, position: float, paused: bool = False) -> Optional[str]:
        """
        Puts these songs in Feishin in place of its queue, and plays from the one at the index, this
        many seconds in. A line on the link carries at most FEISHIN_CHUNK songs, so a longer queue
        goes as the first chunk from its start, the rest added a chunk at a time, then a jump to the
        song, a seek and carrying on. Starting further on than the first song, Feishin is kept
        paused from the moment it has that first song until then, so the first never plays while
        the rest go in (see FeishinRemote._play_songs). With paused, Feishin is left paused at the
        song once they're all in, for the assistant to finish talking first.

        Returns:
            None once it's playing (or in, with paused), else what to say. Once Feishin has the first chunk, a chunk which
            couldn't be added is only noted, unless the song to start at was in it - then Feishin is
            left paused.
        """
        with self._lock:
            self._loading, self._load_stopped = True, False
        try:
            problem = self._load(ids, index, position, paused)
        finally:
            with self._lock:
                self._loading = False
        if not problem:
            with self._lock:
                self._moved_away = False
        return problem

    def _send_queue_from_a_phone(self, ids: List[str], state: Dict, paused: bool) -> Optional[str]:
        """
        As _send_queue, for music which plays on where it comes from until it plays here: it is put in paused, which takes
        some seconds, and goes on from where it has got to there by the time all of it is in.
        """
        problem = self._send_queue(ids, state["index"], 0.0, True)
        if problem:
            return problem
        index, position = goes_on_from(state)
        if index != state["index"]:
            problem = self._ask("jump", index=index)
        if not problem and position > 0:
            problem = self._ask("seek", position=position)
        if problem:
            logger.warning(f"Feishin has the music, but not where it was: {problem}")
        with self._lock:
            stopped = self._load_stopped
        if paused or stopped:
            # A jump may have started it.
            return self._ask("pause") if index != state["index"] else None
        return self._ask("resume")

    def _load(self, ids: List[str], index: int, position: float, paused: bool) -> Optional[str]:
        """_send_queue's sending, while it's marked as loading."""
        if len(ids) <= FEISHIN_CHUNK:
            return self._ask("play_songs", SONGS_WAIT, ids=ids, index=index, position=position,
                             **({"paused": True} if paused else {}))
        held = paused or index > 0 or position > 0
        problem = self._ask("play_songs", SONGS_WAIT, ids=ids[:FEISHIN_CHUNK], index=0, position=0.0,
                            **({"paused": True} if held else {}))
        if problem:
            return problem
        sent = FEISHIN_CHUNK
        while sent < len(ids):
            problem = self._ask("add_songs", SONGS_WAIT, ids=ids[sent:sent + FEISHIN_CHUNK])
            if problem:
                logger.warning(f"Feishin took {sent} of {len(ids)} songs: {problem}")
                break
            sent += FEISHIN_CHUNK
        if index >= sent:
            # Feishin hasn't the song asked for. Left paused, as it was kept, so a move which
            # falls back to the player it came from never leaves both playing.
            return problem
        problem = self._ask("jump", index=index) if index else None
        if not problem and position > 0:
            problem = self._ask("seek", position=position)
        if problem:
            # It plays all the same, from the start of the queue.
            logger.warning(f"Feishin plays, but not from where it was to: {problem}")
        with self._lock:
            stopped = self._load_stopped
        if stopped or paused:
            # Paused meanwhile, by the user or for Nova talking (which carries it on after), or to be left
            # paused: said again, as the jump may have started it.
            if self._ask("pause"):
                logger.warning("Couldn't keep Feishin paused once its songs were in")
        elif held:
            return self._ask("resume")
        return None
