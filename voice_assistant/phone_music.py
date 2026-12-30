"""
Phone Music Module.

The music on the user's phone, as a satellite's player like any other: what's asked of it there, and moving music to the
phone and from it (see docs/decisions/0059). The phone keeps the player the user chose, Symfonium, which plays from the
same Navidrome. The app says what plays and does what it's told to that (protocol.py's player messages); whatever is to be
played goes into one playlist of Nova's own in Navidrome, "From Nova", which the app has Symfonium fetch and begin.

Symfonium shows the song and the place in it, never what comes after. So for music which moves from the phone that is
worked out here: from what Nova sent there herself, if that still plays, else from the songs played last, by the smallest
playlist, or the album, which they came from - see PhonePlayer._what_follows.

"From Nova" is the one playlist written here, found by the id kept as it was made and never by its name. It is private,
and marked, so that it is left out of the user's playlists everywhere (navidrome.FOR_THE_PHONE).

What the user listens to is never logged: what is said is counts, never a song or a playlist.
"""

import logging
import random
import threading
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

import requests

from voice_assistant import storage
from voice_assistant.music import MusicStays
from voice_assistant.navidrome import (MOST_SONGS, NavidromeChooser, NavidromeError, NavidromeLibrary, artist_likeness,
                                       normalise)

# Logger setup
logger = logging.getLogger(__name__)

# The playlist Nova sends music to a phone in, and how many songs it holds at most: from the one which plays on.
FROM_NOVA = "From Nova"
MOST_SENT = MOST_SONGS

# What Navidrome's list of what plays has in the name of the phone's player.
SYMFONIUM = "symfonium"

# How many of the songs played last are looked at to find the playlist they came from, and how few still say something.
# One of them may be from elsewhere. And how many are left out of what comes next, as he has just heard them.
MOST_LOOKED_AT = 10
FEWEST_LOOKED_AT = 5
JUST_HEARD = 25

# The longest the playlists are read for that, in seconds, as he waits for the music meanwhile. What was read is kept,
# so it is less the next time.
LONGEST_LOOK = 6.0

# How far apart two lengths of one song may be, in seconds: Navidrome has whole ones.
SAME_LENGTH = 2.5
# How near its end a song is let run out on the phone by itself, in seconds, rather than being skipped there.
NEARLY_OVER = 2.0
# How often at most the phone is told to skip, to catch up with a user who skipped while the music was on its way.
MOST_SKIPS = 3
# How much earlier than Nova's a phone's clock may have a song played, in seconds.
CLOCKS_APART = 60
# Going back this far into a song starts it again, as on Nova's own player.
RESTART_AFTER = 3.0
# How long after it last played, paused music there still counts as music for the rest of the house, in seconds - as
# feishin.FRESH.
FRESH = 3600

NOT_TAKEN = "Your phone's player didn't take it."
NO_SYMFONIUM = "Symfonium isn't on your phone, and that's what I play music with there."
NO_ANSWER = "Your phone didn't answer."
CANT_SEE = "I can't see what plays on your phone yet. Open Nova there, and she asks you to let her."
STILL_CANT_SEE = "I still can't see what plays on your phone."
NOT_IN_LIBRARY = "What's on your phone isn't in your library, so I can't move it."
LIKE_IT = "I couldn't tell which playlist it was, so I'll carry on with songs like it."
NOT_THERE = "I can't change that on your phone. Symfonium has a button for it."
NO_VOLUME = "I can't change how loud your phone's music is. The buttons on its side do."

# What Navidrome failing looks like - see playlist_changes.
NAVIDROME_FAILURES = (requests.RequestException, NavidromeError, ValueError)


class FromNova:
    """
    Nova's one playlist for phones, and what she last sent each of them in it. One for the brain, as a phone connects
    afresh all the time.
    """

    def __init__(self, path: str):
        """
        Args:
            path: The record of the playlist's id, from_nova.json in the data folder.
        """
        self._path = path
        # Held while the playlist is written, as there is only the one.
        self._lock = threading.Lock()
        # What was last sent to each phone, by the satellite's name: the "state" a player handed over, "at", when, by the
        # clock on the wall, and "playlist", the name of the one it is from, if it is one.
        self._sent: Dict[str, Dict] = {}
        # The phones the user has been told of how to let Nova see what plays.
        self._told: Set[str] = set()
        # The songs of the playlists read to tell which one a phone plays, by id, with when each was changed last.
        self.read: Dict[str, Tuple[str, List[Dict]]] = {}

    def fill(self, library: NavidromeLibrary, song_ids: List[str]):
        """
        Has the playlist hold these songs, making it if there is none yet or it was deleted.

        Raises:
            requests.RequestException, NavidromeError or ValueError: As NavidromeLibrary's do.
            OSError: The id of a new one couldn't be kept, so nothing was put in it.
        """
        with self._lock:
            try:
                record = storage.load_json(self._path, {})
            except (OSError, ValueError):
                # A new one is made, never one found by its name, which may be the user's.
                logger.warning("The record of the playlist for phones couldn't be read, so a new one is made")
                record = {}
            playlist_id = record.get("id") if isinstance(record, dict) else None
            if not isinstance(playlist_id, str) or library.playlist_with_id(playlist_id) is None:
                playlist_id = library.make_playlist(FROM_NOVA)
                storage.save_json(self._path, {"id": playlist_id})
            library.fill_for_phone(playlist_id, song_ids)

    def note(self, phone: str, state: Dict, playlist: Optional[str]):
        """Notes what a phone has just begun to play, for music which moves from it again."""
        self._sent[phone] = {"state": state, "at": time.time(), "playlist": playlist}

    def sent(self, phone: str) -> Optional[Dict]:
        """What a phone was last sent, or None if it has played something else since."""
        return self._sent.get(phone)

    def heard(self, phone: str, title: Optional[str]):
        """A phone plays a song of this title: what it was sent isn't what plays there any more if that has none such."""
        sent = self._sent.get(phone)
        if sent is not None and title and normalise(title) not in {
                normalise(song.get("title") or "") for song in sent["state"]["queue"]}:
            sent["left"] = True

    def cant_see(self, phone: str) -> str:
        """What is said when what plays on a phone can't be seen: how to mend that, the first time."""
        if phone in self._told:
            return STILL_CANT_SEE
        self._told.add(phone)
        return CANT_SEE


class PhonePlayer(NavidromeChooser):
    """The music on a phone, through its app."""

    name = "Symfonium"
    # Navidrome is on the local network, and the phone is asked by its own link.
    needs_internet = False
    # It plays and keeps its queue by itself, as Feishin does.
    plays_on_its_own = True
    # What's said when its volume is to be changed, as the app has no say over it.
    no_volume = NO_VOLUME

    def __init__(self, url: str, username: str, password: str, satellite, from_nova: FromNova,
                 clock: Callable[[], float] = time.monotonic):
        """
        Args:
            url: Navidrome's address.
            username: The Navidrome user to sign in as - the one Symfonium is signed in as.
            password: Its password.
            satellite: The phone's RemoteSatellite, one whose knows_player is True.
            from_nova: The brain's playlist for phones.
            clock: Says the time in seconds, as the "said" of a player does.
        """
        super().__init__(url, username, password)
        self.satellite = satellite
        self.from_nova = from_nova
        self._clock = clock
        # Guards what follows. The phone is never asked anything while it's held.
        self._lock = threading.Lock()
        # While Nova talks there: whether music played as the user began to speak, and what is to begin after.
        self._talking = False
        self._interrupted = False
        self._kept: Optional[Callable[[], None]] = None
        # When it was last heard playing on this connection, and whether its music has been moved away since.
        self._last_played: Optional[float] = None
        self._was_playing = False
        self._moved_away = False
        # The library's song for the last ones shown, by what the phone says of it.
        self._known: Dict[Tuple, Optional[Dict]] = {}
        # Where in its song the last music sent there was as it began, in seconds.
        self._began_at = 0.0
        # Which move to the phone is wanted, by a mark of its own, and whether the phone is beginning something now.
        self._wanted: Optional[object] = None
        self._starting = False
        # Told what to say when music which was to begin by itself didn't - set by the session.
        self.on_stopped: Optional[Callable[[str], None]] = None
        satellite.on_player = self._heard
        if satellite.player is not None:
            self._heard(satellite.name, satellite.player)

    # What the phone says

    def begin(self):
        """Asks the phone what plays, from when it says each change. Once, as it has connected."""
        self.satellite.ask_player()

    def _heard(self, name: str, player: Dict):
        playing = self._plays(player)
        with self._lock:
            if playing or self._was_playing:
                self._last_played = self._clock()
            if playing and not self._was_playing:
                self._moved_away = False
            self._was_playing = playing
        # Another app's is no sign of it: what he listens to goes on after a video.
        if player.get("app") is not None and player["symfonium"]:
            self.from_nova.heard(name, player["title"])

    @staticmethod
    def _plays(player: Optional[Dict]) -> bool:
        """Whether a player plays, which it does while it only waits for Nova to finish."""
        return bool(player and player.get("app") is not None and player["playing"])

    def _player(self, asking: bool = False) -> Optional[Dict]:
        """
        What the phone last said plays there, or None for a phone which has gone or hasn't answered.

        Args:
            asking: Whether the user has just spoken of the music there, so the phone is asked afresh.
        """
        if not self.satellite.connected:
            return None
        if asking:
            return self.satellite.ask_player(wanted=True) or self.satellite.player
        return self.satellite.player

    def _place(self, player: Dict) -> float:
        """How far into its song a player is by now, in seconds."""
        place = player["position"] / 1000
        if player["playing"] and not player["hushed"]:
            place += max(0.0, self._clock() - player["said"])
        return min(place, player["duration"] / 1000) if player["duration"] else place

    def _cant(self, player: Optional[Dict]) -> Optional[Dict]:
        """What to say if nothing is known of what plays there, else None."""
        if player is None:
            return {"success": False, "message": NO_ANSWER}
        if not player["access"]:
            return {"success": False, "message": self.from_nova.cant_see(self.satellite.name)}
        return None

    # What's asked for there

    def play(self, query: Optional[str] = None, search_type: Optional[str] = None, offering: bool = False) -> Dict:
        """Plays something on the phone, or carries on with what it has - as NavidromePlayer.play."""
        if not query:
            player = self._player(asking=True)
            if player is None:
                return {"success": False, "message": NO_ANSWER}
            if not player["access"] or player["app"] is not None:
                return self._after_talking(self._carry_on) or {"success": True, "message": "Resumed playback",
                                                               "silent": True}
        try:
            songs, said = self.songs_for(query, search_type, offering)
        except NAVIDROME_FAILURES as e:
            return {"success": False, "message": self._failure_message(e)}
        if not songs:
            result = {"success": False, "message": f"I couldn't find {query or 'anything to play'} on Navidrome."}
            if query:
                result["missing"] = True
            return result
        return self._play_songs(songs, said, None)

    def play_playlist(self, name: str, exact: bool = False, playlist_id: Optional[str] = None) -> Dict:
        """Plays one of the user's playlists on the phone, shuffled - as NavidromePlayer.play_playlist."""
        try:
            songs, said = self.playlist_songs(name, exact, playlist_id)
        except NAVIDROME_FAILURES as e:
            return {"success": False, "message": self._failure_message(e)}
        if not songs:
            return self.not_found(name, exact, playlist_id)
        return self._play_songs(songs, said, said)

    def _play_songs(self, songs: List[Dict], said: str, playlist: Optional[str]) -> Dict:
        """
        Has the phone play these songs, from the first: at once, or once Nova has finished talking there, as the music
        takes the sound from her. They are put in the playlist before that is said, so it is ready by then.

        Args:
            songs: The songs, as Navidrome describes them.
            said: What to say is playing.
            playlist: The name of the playlist they are, or None if they are none.
        """
        state = {"queue": songs, "unshuffled": list(songs), "index": 0, "position": 0.0, "repeat": "off", "shuffle": False}
        problem = self._write(songs)
        if problem:
            return {"success": False, "message": problem}
        return (self._after_talking(lambda: self._start(state, playlist))
                or {"success": True, "message": f"Playing {said}"})

    def _after_talking(self, do: Callable[[], Optional[str]]) -> Optional[Dict]:
        """
        Does something which has music begin there: at once, or, while Nova talks there, once she has finished - when what
        goes wrong is said by itself.

        Args:
            do: Does it, and gives what to say if it went wrong - "" for nothing - or None.

        Returns:
            What went wrong, as a reply, or None if it's done or kept.
        """
        def later():
            problem = do()
            if problem and self.on_stopped is not None:
                self.on_stopped(problem)

        with self._lock:
            if self._talking:
                self._kept = later
                return None
        problem = do()
        return None if problem is None else {"success": False, "message": problem or NOT_TAKEN}

    def _carry_on(self) -> Optional[str]:
        return self._tell("play")

    def _write(self, songs: List[Dict]) -> Optional[str]:
        """Puts songs in the playlist for phones, as many as it holds. Gives what to say if that failed, else None."""
        began = time.monotonic()
        try:
            self.from_nova.fill(self, [song["id"] for song in songs[:MOST_SENT]])
        except NAVIDROME_FAILURES as e:
            return self._failure_message(e)
        except OSError as e:
            logger.error(f"Couldn't keep the id of the playlist for phones: {e}")
            return "I couldn't get the music ready for your phone."
        logger.info(f"Put {min(len(songs), MOST_SENT)} songs in the playlist for phones in {time.monotonic() - began:.1f}s")
        return None

    def _start(self, state: Dict, playlist: Optional[str], at: Optional[float] = None, still: bool = False
               ) -> Optional[str]:
        """
        Has the phone begin the playlist, which has the songs already, and waits for it to say that it plays.

        Args:
            state: The music, as NavidromePlayer.handing_over gives it.
            playlist: The name of the user's playlist it is, or None.
            at: How far into the first song it is where the music comes from, in seconds, or None for its start.
            still: Whether it is paused there, so that the place stands still.

        Returns:
            None once it plays, "" if something else was asked of the phone meanwhile, else what to say.
        """
        song = state["queue"][state["index"]]
        duration = song.get("duration")
        with self._lock:
            self._starting = True
        try:
            answer = self.satellite.play_playlist(
                FROM_NOVA, {"title": song.get("title"), "artist": song.get("artist"), "album": song.get("album"),
                            "duration": int(duration * 1000) if duration else None},
                at=None if at is None else int(at * 1000), still=still)
        finally:
            with self._lock:
                self._starting = False
        if answer is not None and answer["ok"]:
            self.from_nova.note(self.satellite.name, state, playlist)
            self._began_at = answer.get("position", 0) / 1000
            return None
        problem = None if answer is None else answer["problem"]
        # Without a song's name: only how the phone answered.
        logger.info(f"The {self.satellite.name} satellite's player didn't begin what it was sent: {problem or 'no answer'}")
        if problem == "dropped":
            return ""
        if problem == "not_allowed":
            return self.from_nova.cant_see(self.satellite.name)
        return NO_SYMFONIUM if problem == "no_player" else NOT_TAKEN

    def _tell(self, action: str, to: Optional[int] = None, nothing: str = "Nothing's playing.") -> Optional[str]:
        """
        Tells the phone's player something.

        Returns:
            None once it's passed on, else what to say: nothing, if there's no player to tell.
        """
        answer = self.satellite.tell_player(action, to) if self.satellite.connected else None
        if answer is None:
            return NO_ANSWER
        if answer["ok"]:
            return None
        if answer["problem"] == "not_allowed":
            return self.from_nova.cant_see(self.satellite.name)
        return nothing if answer["problem"] == "no_player" else NOT_TAKEN

    @staticmethod
    def _done(problem: Optional[str], reply: Dict) -> Dict:
        return {"success": False, "message": problem} if problem else reply

    def pause(self) -> Dict:
        """Pauses the phone's music, whatever plays it, and keeps music which was still to begin there from it."""
        with self._lock:
            self._kept = None
        paused = {"success": True, "message": "Paused", "chime": True}
        problem = self._tell("pause", nothing="")
        # With no player there it is quiet already.
        return paused if problem == "" else self._done(problem, paused)

    def skip(self) -> Dict:
        return self._done(self._tell("next", nothing="There's nothing playing to skip."),
                          {"success": True, "message": "Skipped", "silent": True})

    def previous(self) -> Dict:
        player = self.satellite.player
        if player and player.get("app") is not None and self._place(player) > RESTART_AFTER:
            return self.restart()
        return self._done(self._tell("previous", nothing="There's nothing to go back to."),
                          {"success": True, "message": "Previous song", "silent": True})

    def restart(self) -> Dict:
        return self._done(self._tell("seek", 0, nothing="There's nothing playing to start again."),
                          {"success": True, "message": "Starting it again", "silent": True})

    def repeat(self, mode: str) -> Dict:
        return {"success": False, "message": NOT_THERE}

    def shuffle(self, enabled: bool) -> Dict:
        return {"success": False, "message": NOT_THERE}

    def current_track(self) -> Dict:
        """What the phone has, playing or paused, as its player names it."""
        player = self._player()
        if player is None or not player["access"]:
            player = self._player(asking=True)
            problem = self._cant(player)
            if problem:
                return problem
        if player["app"] is None or not player["title"]:
            return {"success": False, "message": "Nothing's playing."}
        return {"success": True, "track": player["title"], "artist": player["artist"] or "someone"}

    def song_at(self, which: str) -> Optional[Dict]:
        """
        The song on the phone, or the one which played before it, as Navidrome describes it - None for none, or one the
        library hasn't got.

        Args:
            which: "this" or "last", as NavidromePlayer.song_at takes it.

        Raises:
            ValueError: If which is anything else.
        """
        if which not in ("this", "last"):
            raise ValueError(f"No song is called {which!r}")
        player = self._player()
        if player is None or player.get("app") is None:
            return None
        song = self._song(player)
        if which == "this":
            return song
        try:
            before = next((each for each in self.last_played(2) if song is None or each["id"] != song["id"]), None)
            return self.song(before["id"]) if before else None
        except NAVIDROME_FAILURES as e:
            self._failure_message(e)
            return None

    def has_song_at(self, which: str) -> bool:
        """Whether the phone has a song, whether or not the library does - see FeishinPlayer.has_song_at."""
        player = self._player()
        return which == "this" and bool(player and player.get("app") is not None and player["title"])

    # For the settings page and Home Assistant

    def now_playing(self) -> Optional[Dict]:
        """
        The phone's music, as NavidromePlayer.now_playing has it - None for nothing, or while it can't be seen. Nor is what
        another app plays shown, a video or a podcast say, as Home Assistant keeps what it's told.
        """
        player = self._player()
        if not player or player.get("app") is None or not player["title"] or not player["symfonium"]:
            return None
        song = self._song(player) or {}
        return {"track": player["title"], "artist": player["artist"] or "", "album": player["album"] or "",
                "playing": player["playing"], "position": round(self._place(player), 1),
                "duration": player["duration"] / 1000 if player["duration"] else None, "cover": song.get("coverArt")}

    def cover(self) -> Optional[Tuple[bytes, str]]:
        now = self.now_playing()
        return self._cover_art(now["cover"]) if now else None

    def get_volume(self) -> Optional[int]:
        """None, as the phone doesn't say how loud its music is."""
        return None

    def set_volume(self, percent) -> Dict:
        return {"success": False, "message": self.no_volume}

    # Making way for the assistant - see MusicHold. The phone pauses its music by itself while Nova has the sound there.

    def pause_for_speech(self):
        playing = self._plays(self._player())
        with self._lock:
            self._talking, self._interrupted, self._kept = True, playing, None

    def resume_after_speech(self):
        """Begins what was asked for while Nova talked, on a thread of its own, as that takes some seconds."""
        with self._lock:
            self._talking = False
            kept, self._kept = self._kept, None
        if kept is not None:
            threading.Thread(target=kept, daemon=True, name="phone-music").start()

    def hold_for_speech(self) -> bool:
        """Whether music asked for in an open conversation waits for its end, as it does if any was."""
        with self._lock:
            return self._kept is not None

    def cancel_resume(self):
        with self._lock:
            self._kept = None

    def was_playing(self) -> bool:
        with self._lock:
            return self._interrupted

    # Moving the music, to the phone and from it

    def has_music(self) -> bool:
        """
        Whether the phone has music for the rest of the house to find: playing now, or within FRESH seconds on this
        connection, and not moved away since.
        """
        player = self._player()
        if not player or player.get("app") is None or not player["title"]:
            return False
        with self._lock:
            if self._moved_away:
                return False
            return player["playing"] or (self._last_played is not None and self._clock() - self._last_played <= FRESH)

    def is_playing(self) -> bool:
        return self._plays(self._player())

    def now_at(self) -> Optional[Tuple[str, float, bool]]:
        """
        Where the phone's music is by now, as NavidromePlayer.now_at has it. The id is "" for a song which hasn't been
        looked up, as another than the one which is being moved hasn't.
        """
        player = self._player()
        if not player or player.get("app") is None or not player["title"]:
            return None
        song = self._known.get(self._shown(player)) or {}
        return song.get("id") or "", self._place(player), player["playing"] and not player["hushed"]

    def hand_over(self) -> Optional[Dict]:
        """Gives up the phone's music, as NavidromePlayer.hand_over does, and pauses it."""
        state = self.handing_over()
        if state is not None:
            self.let_go()
        return state

    def handing_over(self) -> Optional[Dict]:
        """
        The phone's music for another player, left playing there until that one has it.

        Returns:
            As NavidromePlayer.handing_over's, with "now_at", which says where it is by now, and "say", if something is to
            be said of what follows. None with no music.

        Raises:
            MusicStays: It can't be moved, with why.
        """
        player = self._player(asking=True)
        problem = self._cant(player)
        if problem:
            raise MusicStays(problem["message"])
        if player["app"] is None or not player["title"]:
            return None
        song = self._song(player)
        if song is None:
            raise MusicStays(NOT_IN_LIBRARY)
        state, why = self._what_follows(song)
        logger.info(f"What follows the phone's song is known by {why}: {len(state['queue']) - state['index'] - 1} songs")
        state = {**state, "position": self._place(player), "now_at": self.now_at}
        return {**state, "say": LIKE_IT} if why == "likeness" else state

    def let_go(self):
        """
        Pauses the phone's music, as another player has it now.

        Raises:
            RuntimeError: The phone didn't take that.
        """
        # Once more, as two musics at once would be left otherwise.
        if self._tell("pause", nothing="") and self._tell("pause", nothing=""):
            raise RuntimeError("the phone's music couldn't be paused as it moved")
        with self._lock:
            self._moved_away, self._interrupted = True, False

    def why_not(self) -> Optional[str]:
        """What to say if it's known already that the phone can't take music, else None."""
        player = self._player()
        if player is None or not player["access"]:
            player = self._player(asking=True)
        problem = self._cant(player)
        return problem["message"] if problem else None

    def expect(self) -> Callable[[], bool]:
        """Music is to come here. Gives what says whether it is still wanted: not once stop_taking was called."""
        with self._lock:
            self._wanted = mark = object()
        return lambda: self._wanted is mark

    def stop_taking(self):
        """Music which is on its way here isn't wanted any more, as the user has just said where else it is to be."""
        with self._lock:
            on_its_way = self._wanted is not None and self._starting
            self._wanted = None
        if on_its_way:
            self._tell("pause")

    def take_over(self, state: Dict) -> Dict:
        """
        Plays what another player is handing over, from where it has got to there by the time it begins, which takes some
        seconds. That one is left to its caller to stop, and only once this has worked.

        Args:
            state: What the other player's handing_over gave, with "now_at", its own, and "wanted", as expect gave it.

        Returns:
            Dict with 'success' and a 'message', which is "" if something else was asked of the phone meanwhile.
        """
        now_at, wanted, index = state["now_at"], state["wanted"], state["index"]
        # Another song may begin there while the first lot goes in. Then they go in anew from that one, once.
        for _ in range(2):
            problem = self._write(state["queue"][index:])
            if problem:
                return {"success": False, "message": problem}
            now = now_at()
            later = None if now is None else self._further_on(state["queue"], index, now[0])
            if later is None or later == index:
                break
            index = later
        same = now is not None and now[0] == state["queue"][index].get("id")
        place, goes_on = (now[1], now[2]) if same else (state["position"] if now is None else 0.0, False)
        state = {key: value for key, value in state.items() if key not in ("now_at", "wanted")}
        problem = self._start({**state, "index": index}, None, at=place, still=not goes_on) if wanted() else ""
        if problem is not None:
            return {"success": False, "message": problem}
        if not wanted():
            self._tell("pause")
            return {"success": False, "message": ""}
        with self._lock:
            self._wanted = None
        self._catch_up(state["queue"], index, now_at)
        return {"success": True, "message": "Playing"}

    @staticmethod
    def _further_on(queue: List[Dict], index: int, song_id: str) -> Optional[int]:
        """The place of a song in a queue, from this one on, or None."""
        return next((place for place in range(index, len(queue)) if queue[place].get("id") == song_id), None)

    def _catch_up(self, queue: List[Dict], index: int, now_at: Callable):
        """
        Skips on the phone what the user has skipped where the music came from while it was on its way. A song which only
        ended there ends here as well, a moment later.
        """
        now, duration = now_at(), queue[index].get("duration")
        further = self._further_on(queue, index, now[0]) if now else None
        if further is None or (duration and self._began_at > duration - NEARLY_OVER):
            return
        for _ in range(min(further - index, MOST_SKIPS)):
            self._tell("next")

    # What plays there, and what comes after it

    @staticmethod
    def _shown(player: Dict) -> Tuple:
        return player["title"], player["artist"], player["album"], player["duration"]

    def _song(self, player: Dict) -> Optional[Dict]:
        """
        The library's song for what the phone shows, which is right where Navidrome's word of what plays isn't it.

        Returns:
            The song as Navidrome describes it, or None if the library hasn't got it or couldn't be asked.
        """
        shown = self._shown(player)
        if shown in self._known:
            return self._known[shown]
        try:
            song = next((each for each in self.playing_on(SYMFONIUM) if self._fits(each, player)), None)
            if song is None and player["title"]:
                found = [each for each in self.find_songs(player["title"], player["artist"]) if self._fits(each, player)]
                album = normalise(player["album"] or "")
                song = next((each for each in found if normalise(each.get("album") or "") == album),
                            found[0] if found else None)
        except NAVIDROME_FAILURES as e:
            # Not kept, so it's asked again.
            self._failure_message(e)
            return None
        if len(self._known) >= JUST_HEARD:
            self._known.pop(next(iter(self._known)))
        self._known[shown] = song
        return song

    @staticmethod
    def _fits(song: Dict, player: Dict) -> bool:
        """Whether a song of the library is what a player shows: by its title and length, or its artist with no length."""
        if normalise(song.get("title") or "") != normalise(player["title"] or ""):
            return False
        if song.get("duration") and player["duration"]:
            return abs(song["duration"] - player["duration"] / 1000) <= SAME_LENGTH
        return not player["artist"] or artist_likeness(song.get("artist") or "", player["artist"]) > 0

    def _what_follows(self, song: Dict) -> Tuple[Dict, str]:
        """
        Works out what comes after the phone's song, which its player doesn't show.

        First what Nova sent there, if that is still what plays: its own order goes on. Else the songs played last say what
        it is: an album, if they came in its order, which goes on; or the smallest playlist, his liked songs among them,
        which has the song and the last ten in it, or fewer down to five, but for one. That one goes on shuffled, without
        what he has just heard. Else songs like it.

        Args:
            song: The song, as Navidrome describes it.

        Returns:
            The music as NavidromePlayer.handing_over gives it, and what it is known by: "what was sent", "the album",
            "the playlist" or "likeness".
        """
        try:
            # One more, as the song itself may be among them by now.
            heard = [each for each in self.last_played(JUST_HEARD + 1) if each["id"] != song["id"]][:JUST_HEARD]
        except NAVIDROME_FAILURES as e:
            self._log_unasked("the songs played last", e)
            heard = []
        sent = self.from_nova.sent(self.satellite.name)
        since = [each["id"] for each in heard if sent and each["played"] >= sent["at"] - CLOCKS_APART]
        index = self._where_in(sent, song, since) if sent else None
        if index is not None:
            return {**sent["state"], "index": index}, "what was sent"
        for find, why in ((lambda: self._album_after(song, heard), "the album"),
                          (lambda: self._playlist_of(song, heard, sent, since), "the playlist"),
                          (lambda: self._then_like_ones([song])[1:], "likeness")):
            try:
                found = find()
            except NAVIDROME_FAILURES as e:
                self._log_unasked("what follows the phone's song", e)
                continue
            if found:
                break
        else:
            found = []
        after = found if why == "the album" else self._unheard(found, song, heard, shuffled=why == "the playlist")
        queue = [song] + after[:MOST_SONGS - 1]
        return {"queue": queue, "unshuffled": list(queue), "index": 0, "position": 0.0, "repeat": "off",
                "shuffle": False}, why

    @staticmethod
    def _unheard(songs: List[Dict], song: Dict, heard: List[Dict], shuffled: bool) -> List[Dict]:
        """Of these the ones he hasn't just heard - or, of a playlist with none such, those, the longest ago first."""
        ago = {each["id"]: place for place, each in enumerate(heard)}
        others = [each for each in songs if each.get("id") and each["id"] != song["id"]]
        unheard = [each for each in others if each["id"] not in ago]
        if not unheard:
            return sorted(others, key=lambda each: -ago[each["id"]])
        if shuffled:
            random.shuffle(unheard)
        return unheard

    def _where_in(self, sent: Dict, song: Dict, since: List[str]) -> Optional[int]:
        """
        Where the phone's song is in what Nova sent there, or None if it can't be told that this is what still plays: the
        user may have begun one of those songs himself, with others after it.

        Args:
            sent: What was sent, as FromNova.note keeps it.
            song: The song.
            since: The ids of the songs played since, the last one first.
        """
        if sent.get("left"):
            return None
        queue, first = sent["state"]["queue"], sent["state"]["index"]
        index = self._further_on(queue, first, song["id"])
        if index is None:
            return None
        # What was played since has to come before it there, in that order. One may be from elsewhere.
        strangers, before = 0, index
        for song_id in since[:FEWEST_LOOKED_AT]:
            place = next((each for each in range(before - 1, first - 1, -1) if queue[each].get("id") == song_id), None)
            if place is None:
                strangers += 1
            else:
                before = place
        return index if strangers <= 1 else None

    def _album_after(self, song: Dict, heard: List[Dict]) -> List[Dict]:
        """
        The rest of the song's album, if the songs before it there were what was played just before it, in that order: two
        of them at least, or all there are. None otherwise.
        """
        if not song.get("albumId") or not heard or heard[0]["albumId"] != song["albumId"]:
            return []
        songs = self._album_songs(song["albumId"])
        index = self._further_on(songs, 0, song["id"])
        if not index:
            return []
        before = [each.get("id") for each in reversed(songs[:index])][:2]
        return songs[index + 1:] if [each["id"] for each in heard[:len(before)]] == before else []

    def _playlist_of(self, song: Dict, heard: List[Dict], sent: Optional[Dict], since: List[str]) -> List[Dict]:
        """
        The songs of the playlist the phone plays from, or none if that can't be told.

        Args:
            song: The song which plays.
            heard: The songs played before it, the last one first.
            sent: What Nova last sent there. Its playlist is tried first, by what was played since.
            since: The ids of those played since then.
        """
        until = time.monotonic() + LONGEST_LOOK
        found = []
        if sent and sent["playlist"] and not sent.get("left"):
            named = self._playlist_named(sent["playlist"])
            if self._holds(named, song, since[:MOST_LOOKED_AT]):
                return named
        if len(heard) < FEWEST_LOOKED_AT:
            return []
        liked, _ = self._liked_songs()
        found.append(liked)
        # The smallest first, so that these have been read if there is no time for all.
        for playlist in sorted(self._playlists(), key=lambda each: each.get("songCount") or 0):
            if time.monotonic() > until:
                logger.warning("Not all playlists could be read in time to tell which one the phone plays")
                break
            if (playlist.get("songCount") or FEWEST_LOOKED_AT) >= FEWEST_LOOKED_AT:
                found.append(self._songs_of(playlist))
        for many in range(min(len(heard), MOST_LOOKED_AT), FEWEST_LOOKED_AT - 1, -1):
            last = [each["id"] for each in heard[:many]]
            fitting = [songs for songs in found if self._holds(songs, song, last)]
            if fitting:
                return min(fitting, key=len)
        return []

    @staticmethod
    def _holds(songs: List[Dict], song: Dict, last: List[str]) -> bool:
        """Whether a playlist has a song on it, and those played last but for one."""
        ids = {each.get("id") for each in songs}
        return song["id"] in ids and sum(each not in ids for each in last) <= 1

    def _playlist_named(self, name: str) -> List[Dict]:
        """The songs of the playlist Nova played by this name, as playlist_songs gave it - his liked songs as well."""
        liked, said = self._liked_songs() if name == "your liked songs" else ([], "")
        if said:
            return liked
        return next((self._songs_of(playlist) for playlist in self._playlists() if playlist.get("name") == name), [])

    def _songs_of(self, playlist: Dict) -> List[Dict]:
        """The songs on a playlist, read again only once it has changed."""
        changed = str(playlist.get("changed") or "")
        kept = self.from_nova.read.get(playlist["id"])
        if kept is None or not changed or kept[0] != changed:
            kept = self.from_nova.read[playlist["id"]] = (changed, self.playlist_entries(playlist["id"]))
        return kept[1]

    def close(self):
        """Stops listening to the phone, whose music plays on."""
        with self._lock:
            self._kept = None
        if self.satellite.on_player == self._heard:
            self.satellite.on_player = None
