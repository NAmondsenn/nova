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
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import requests

from voice_assistant import storage
from voice_assistant.music import MusicStays
from voice_assistant.navidrome import (MOST_SONGS, NavidromeChooser, NavidromeError, NavidromeLibrary, artist_likeness,
                                       is_clean, normalise)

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
# The first songs of a playlist say which it is as well, if all of them are on it: this many at least, with the one which
# plays. They are those which came one after another, with no longer than this between two of their beginnings, in seconds.
FEWEST_FIRST = 3
ONE_SITTING = 1800

# Somebody who shuffles his whole library hears a different artist nearly each time, and what he heard is on no playlist:
# so many artists among ten songs say so. Whether he usually does is told by the last fifty, ten at a time.
DIFFERENT_ARTISTS = 7
MOST_PLAYED = 50
USUALLY = 3
# How many songs Navidrome is asked for of the whole library, by chance. It gives no more at once.
MOST_RANDOM = 500

# The longest all of that may take, in seconds, as he waits for the music meanwhile. What was read of the playlists is
# kept, so it is less the next time. And the longest for the songs which are taken when it has.
LONGEST_LOOK = 6.0
LAST_LOOK = 2.0

# How long a song Navidrome couldn't be asked for is left before it's asked for again, in seconds - unless he asks.
RETRY_SONG_AFTER = 60.0

# For how long after a phone was sent a playlist its player may still begin it, in seconds - see LANDS in the app's
# Player.kt. The next move to it waits for that, or the last one's songs could take the place of this one's.
LANDS = 5.0

# For how long music he asked for at a phone waits for him to let Nova see what plays there, in seconds, and what is said
# then beside how to do that.
WAITS_FOR_ACCESS = 120
ONCE_ON = "Once it's on, I'll play it."

# How far from where it was a phone's song may be shown and still be what was left there as its music went elsewhere, in
# seconds. Further off, he has played it since.
ELSEWHERE = 5.0

# A playlist so many times smaller than another goes before it, if the newest songs are on it, this many with the one which
# plays: he has gone on from the large one, which has them as well, as his liked songs may.
MUCH_SMALLER = 3
NEWEST = 4
# And one is small beside the whole library if that is so many times larger.
SMALL_BESIDE_ALL = 10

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
# Both name the way on by itself, as Nova there no longer asks him once he has said "Not now".
CANT_SEE = ("I can't see what plays on your phone yet. Nova needs notification access there. "
            "You can switch that on in the phone's settings.")
STILL_CANT_SEE = "I still can't see what plays on your phone. Notification access for Nova is off in its settings."
NOT_IN_LIBRARY = "What's on your phone isn't in your library, so I can't move it."
LIKE_IT = "I couldn't tell which playlist it was, so I'll carry on with songs like it."
ANY_SONG = "I couldn't tell in time which playlist it was, so I'll carry on with anything from your library."
NOTHING_AFTER = "I couldn't find anything to go on with, so it's only this song."
NOT_THERE = "I can't change that on your phone. Symfonium has a button for it."
NO_VOLUME = "I can't change how loud your phone's music is. The buttons on its side do."

# What what follows the phone's song may be known by - see PhonePlayer._work_out.
BY_WHAT_WAS_SENT = "what was sent"
BY_THE_ALBUM = "the album"
BY_THE_PLAYLIST = "the playlist"
BY_THE_LIBRARY = "the whole library"
BY_LIKENESS = "likeness"
BY_NO_TIME = "chance, for lack of time"

# What Navidrome failing looks like - see playlist_changes.
NAVIDROME_FAILURES = (requests.RequestException, NavidromeError, ValueError)


# Waits, where the tests have time go by without waiting.
_sleep = time.sleep


def _plain(name: Optional[str]) -> str:
    """A name as two of them are compared: normalise's, or as it is where that leaves nothing, as of another script."""
    return normalise(name or "") or (name or "").strip().casefold()


@dataclass
class _Phone:
    """
    What is known of a phone from one of its connections to the next.

    Attributes:
        sent: What it was last sent: the "state" a player handed over, "at", when, by the clock on the wall, and "playlist",
            the name of the one it is from, if it is one. "left", once something else played there.
        last_played: When it was last heard playing music, by the player's clock, or None.
        was_playing: Whether it was, as it was last heard.
        moved_away: What went elsewhere from there, by its title and how far into it that was, in seconds, or None once
            something else is there, or it has played again.
        uses: How often something was done with the music there, by the user or for him.
        landed: Until when what it was last sent may still begin there, by the player's clock. For ever, while its answer
            is waited for.
        tried: Whether what it was last sent hasn't begun. What is heard there up to then is no music of his.
        asked: What he asked for that waits for the access: how to play it, given the phone's player, until when, by its
            clock, and the uses there had been by then. Or None.
    """
    sent: Optional[Dict] = None
    last_played: Optional[float] = None
    was_playing: bool = False
    moved_away: Optional[Tuple[str, float]] = None
    uses: int = 0
    landed: float = 0.0
    tried: bool = False
    asked: Optional[Tuple[Callable[["PhonePlayer"], Dict], float, int]] = None


class FromNova:
    """
    Nova's one playlist for phones, what she last sent each of them in it, and what else is to outlast a connection, as a
    phone connects afresh all the time. One for the brain.
    """

    def __init__(self, path: str):
        """
        Args:
            path: The record of the playlist's id, from_nova.json in the data folder.
        """
        self._path = path
        # Held while the playlist is written, as there is only the one.
        self._lock = threading.Lock()
        self._phones: Dict[str, _Phone] = {}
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

    def phone(self, name: str) -> _Phone:
        """What is known of the phone of this name."""
        return self._phones.setdefault(name, _Phone())

    def note(self, phone: str, state: Dict, playlist: Optional[str]):
        """Notes what a phone has just begun to play, for music which moves from it again."""
        self.phone(phone).sent = {"state": state, "at": time.time(), "playlist": playlist}

    def sent(self, phone: str) -> Optional[Dict]:
        """What a phone was last sent, or None if it has played something else since."""
        sent = self.phone(phone).sent
        return None if sent is None or sent.get("left") else sent

    def heard(self, phone: str, title: Optional[str]):
        """A phone plays a song of this title: what it was sent isn't what plays there any more if that has none such."""
        sent = self.phone(phone).sent
        if sent is not None and title and _plain(title) not in {_plain(song.get("title")) for song in sent["state"]["queue"]}:
            sent["left"] = True

    def forget_what_waits(self):
        """Other music was asked for, so none is to begin by itself on any phone once Nova may see what plays there."""
        for phone in list(self._phones.values()):
            phone.asked = None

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
        # Its music, as it was heard on any connection. The first word on this one may be of music begun anew since.
        self._phone = from_nova.phone(satellite.name)
        self._first = True
        # The library's song for the last ones shown, by what the phone says of it, and when one which Navidrome couldn't
        # be asked for was tried.
        self._known: Dict[Tuple, Optional[Dict]] = {}
        self._tried: Dict[Tuple, float] = {}
        # The song which was last handed over, which now_at tells from others.
        self._moving: Optional[Dict] = None
        # Where in its song the last music sent there was as it began, in seconds.
        self._began_at = 0.0
        # Why that didn't begin, as the phone said it, or None.
        self._refused: Optional[str] = None
        # Whether the music being asked for is what waited for the access.
        self._waited = False
        # Which move to the phone is wanted, by a mark of its own, and whether the phone is beginning something now.
        self._wanted: Optional[object] = None
        self._starting = False
        # Told what to say when music which was to begin by itself didn't - set by the session.
        self.on_stopped: Optional[Callable[[str], None]] = None
        # Told that music which waited for the access has begun - set by the session.
        self.on_begun: Optional[Callable[[], None]] = None
        satellite.on_player = self._heard
        if satellite.player is not None:
            self._heard(satellite.name, satellite.player)

    # What the phone says

    def begin(self) -> bool:
        """Asks the phone what plays, from when it says each change, as it has connected. Says whether it answered."""
        return self.satellite.ask_player() is not None

    def _heard(self, name: str, player: Dict):
        playing, phone = self._is_music(player) and player["playing"], self._phone
        with self._lock:
            last = None
            if not playing and self._is_music(player) and "paused_for" in player:
                # It may have been paused with Nova closed, long before this is heard.
                last = self._clock() - player["paused_for"] / 1000
            elif playing or phone.was_playing:
                last = self._clock()
            # What it plays as it tries to begin what it was sent, and is left paused on, he hasn't listened to.
            his = not phone.tried or (last is not None and last > phone.landed)
            if his and last is not None:
                phone.last_played = last
            if his and playing and (self._first or not phone.was_playing):
                phone.moved_away = None
                phone.uses += 1
            elif his and phone.moved_away is not None and self._is_music(player) and (
                    _plain(player["title"]) != phone.moved_away[0]
                    or abs(self._place(player) - phone.moved_away[1]) > ELSEWHERE):
                # He has played something there since, with Nova closed.
                phone.moved_away = None
            phone.was_playing, self._first = playing, False
        # Another app's is no sign of it: what he listens to goes on after a video.
        if player["access"]:
            self._play_what_waited()
        if self._is_music(player):
            self.from_nova.heard(name, player["title"])

    @staticmethod
    def _plays(player: Optional[Dict]) -> bool:
        """Whether a player plays, in any app, which it does while it only waits for Nova to finish."""
        return bool(player and player.get("app") is not None and player["playing"])

    @staticmethod
    def _is_music(player: Optional[Dict]) -> bool:
        """Whether a player has a song of the user's music, which only Symfonium does: a video or a podcast is none."""
        return bool(player and player.get("app") is not None and player["symfonium"] and player["title"])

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

    def _without_access(self, again: Callable[["PhonePlayer"], Dict]) -> Optional[Dict]:
        """
        What to say if Nova may not see what plays there, before anything is claimed, or if the phone doesn't answer, else
        None. The music is then kept, to begin by itself once he lets her.

        Args:
            again: Asks a player for the music again.
        """
        player = self._player()
        if player is None or not player["access"]:
            player = self._player(asking=True)
        problem = self._cant(player)
        if problem is None or player is None:
            return problem
        return {"success": False, "message": self.wait_for_access(problem["message"], again)}

    def wait_for_access(self, problem: str, again: Callable[["PhonePlayer"], Optional[Dict]], then: str = ONCE_ON) -> str:
        """
        Keeps music until Nova may see what plays there.

        Args:
            problem: How that is said.
            again: Asks a player for the music again, and gives what came of it, or None if it has seen to that itself.
            then: What is said to happen then.

        Returns:
            What to say.
        """
        with self._lock:
            self._phone.asked = again, self._clock() + WAITS_FOR_ACCESS, self._phone.uses
        return f"{problem} {then}"

    def _play_what_waited(self):
        """He has let Nova see what plays: what he asked for before begins now, if he has done nothing else there since."""
        with self._lock:
            asked, self._phone.asked = self._phone.asked, None
        if asked is None or self._clock() > asked[1] or self._phone.uses != asked[2]:
            return

        def play():
            # Said once the phone plays, which it may do only after Nova has finished talking there - see _play_songs.
            self._waited = True
            result = asked[0](self)
            self._waited = False
            if result is not None and not result["success"] and self.on_stopped is not None:
                self.on_stopped(result["message"])

        # On a thread of its own, as this is the link's.
        threading.Thread(target=play, daemon=True, name="phone-waited").start()

    def play(self, query: Optional[str] = None, search_type: Optional[str] = None, offering: bool = False) -> Dict:
        """Plays something on the phone, or carries on with what it has - as NavidromePlayer.play."""
        self._used()
        if not query:
            player = self._player(asking=True)
            if player is None:
                return {"success": False, "message": NO_ANSWER}
            if not player["access"] or player["app"] is not None:
                return self._after_talking(self._carry_on) or {"success": True, "message": "Resumed playback",
                                                               "silent": True}
        refused = self._without_access(lambda player: player.play(query, search_type))
        if refused:
            return refused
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
        self._used()
        refused = self._without_access(lambda player: player.play_playlist(name, exact, playlist_id))
        if refused:
            return refused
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

        waited = self._waited

        def start() -> Optional[str]:
            problem = self._start(state, playlist)
            if problem is None and waited and self.on_begun is not None:
                self.on_begun()
            if self._refused != "not_allowed":
                return problem
            # He has taken it back only just now, or the phone hadn't said so yet.
            return self.wait_for_access(problem, lambda player: player._play_songs(songs, said, playlist))

        return self._after_talking(start) or {"success": True, "message": f"Playing {said}"}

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
            self._starting = self._phone.tried = True
            self._phone.landed = float("inf")
        try:
            answer = self.satellite.play_playlist(
                FROM_NOVA, {"title": song.get("title"), "artist": song.get("artist"), "album": song.get("album"),
                            "duration": int(duration * 1000) if duration else None},
                at=None if at is None else int(at * 1000), still=still)
        finally:
            with self._lock:
                self._starting = False
                self._phone.landed = self._clock() + LANDS
        self._refused = None if answer is None or answer["ok"] else answer["problem"]
        if answer is not None and answer["ok"]:
            self._begun(state, playlist)
            self._began_at = answer.get("position", 0) / 1000
            return None
        problem = None if answer is None else answer["problem"]
        # Without a song's name: only how the phone answered.
        logger.info(f"The {self.satellite.name} satellite's player didn't begin what it was sent: {problem or 'no answer'}")
        if problem == "dropped":
            return ""
        if problem == "not_allowed":
            return self.from_nova.cant_see(self.satellite.name)
        if answer is None:
            return NO_ANSWER
        return NO_SYMFONIUM if problem == "no_player" else NOT_TAKEN

    def _begun(self, state: Dict, playlist: Optional[str]):
        """Notes that the phone plays what it was sent."""
        with self._lock:
            phone = self._phone
            phone.tried, phone.moved_away, phone.last_played = False, None, self._clock()
            phone.uses += 1
        self.from_nova.note(self.satellite.name, state, playlist)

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
        self._used()
        with self._lock:
            # Nor is music which is still on its way there wanted.
            self._kept = self._wanted = None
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
        if player is None or player.get("app") is None or not player["title"]:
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
        if not self._is_music(player):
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
        Whether the phone has music for the rest of the house to find: playing now, or within FRESH seconds, on
        whichever connection, and not moved away since.
        """
        player, phone = self._player(), self._phone
        if not self._is_music(player):
            return False
        with self._lock:
            if phone.moved_away is not None:
                return False
            return player["playing"] or (phone.last_played is not None and self._clock() - phone.last_played <= FRESH)

    def _used(self):
        with self._lock:
            self._phone.uses += 1

    def uses(self) -> int:
        """How often something was done with the music there, for telling whether anything was since."""
        return self._phone.uses

    def last_heard(self) -> Optional[float]:
        """When the phone's music was last heard, as NavidromePlayer.last_heard has it."""
        return self._clock() if self.is_playing() and not self.only_tries() else self._phone.last_played

    def only_tries(self) -> bool:
        """Whether what plays there now may be the phone trying to begin what it was sent, and so nothing he listens to."""
        with self._lock:
            return self._phone.tried and self._clock() <= self._phone.landed

    def is_paused(self) -> bool:
        """Whether the phone says it has music which is paused."""
        player = self._player()
        return self._is_music(player) and not player["playing"]

    def can_be_carried_on(self) -> bool:
        """Whether the phone has music for whoever has it in his hand: however old, unless it was moved away since."""
        return self._is_music(self._player()) and self._phone.moved_away is None

    def is_playing(self) -> bool:
        player = self._player()
        return self._is_music(player) and player["playing"]

    def goes_on(self) -> bool:
        """Whether the phone's music plays - as NavidromePlayer.goes_on."""
        return self.is_playing()

    def now_at(self) -> Optional[Tuple[str, float, bool]]:
        """
        Where the phone's music is by now, as NavidromePlayer.now_at has it. The id is "" for a song which hasn't been
        looked up, as another than the one which is being moved hasn't.
        """
        player = self._player()
        if not self._is_music(player):
            return None
        # A player may say its song's length or album a moment late, so it isn't what it was looked up by which counts.
        song = (self._moving if self._moving is not None and self._fits(self._moving, player)
                else self._known.get(self._shown(player))) or {}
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
        if not self._is_music(player):
            return None
        try:
            song, state, why = self._what_follows(lambda: self._look_up(player),
                                                  time.time() - self._place(player) if player["playing"] else None)
        except NAVIDROME_FAILURES as e:
            raise MusicStays(self._failure_message(e)) from None
        if song is None:
            raise MusicStays(NOT_IN_LIBRARY)
        self._moving = song
        logger.info(f"What follows the phone's song is known by {why}: {len(state['queue']) - state['index'] - 1} songs")
        state = {**state, "position": self._place(player), "now_at": self.now_at}
        say = {BY_LIKENESS: LIKE_IT, BY_NO_TIME: ANY_SONG}.get(why)
        if say and state["index"] + 1 >= len(state["queue"]):
            say = NOTHING_AFTER
        return {**state, "say": say} if say else state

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
            player = self.satellite.player
            self._phone.moved_away = (_plain(player["title"]), self._place(player)) if self._is_music(player) else None
            self._interrupted = False

    def take_back(self) -> Optional[str]:
        """Has the phone's music go on again, as the other player didn't start it. What to say if it doesn't, or None."""
        with self._lock:
            self._phone.moved_away = None
        return self._tell("play")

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
            Dict with 'success' and a 'message', which is "" if something else was asked of the phone meanwhile, and, if it
            was refused there, 'no_access', whether that was for want of the access.
        """
        now_at, wanted, index = state["now_at"], state["wanted"], state["index"]
        # What was sent just before may still begin there, and would take the place of this.
        while wanted() and (left := self._phone.landed - self._clock()) > 0:
            _sleep(min(left, 0.2))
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
            return {"success": False, "message": problem, "no_access": self._refused == "not_allowed"}
        if not wanted():
            self._tell("pause")
            return {"success": False, "message": ""}
        with self._lock:
            self._wanted = None
        self._catch_up(state["queue"], index, now_at)
        return {"success": True, "message": "Playing"}

    def took(self, state: Dict) -> bool:
        """Whether the phone plays what it was sent, though its answer never came: a song of that, from where it began on."""
        player = self._player()
        if not self.is_playing() or not any(self._fits(song, player) for song in state["queue"][state["index"]:]):
            return False
        self._begun(state, None)
        return True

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
        tried = self._tried.get(shown)
        if tried is not None and self._clock() - tried < RETRY_SONG_AFTER:
            return None
        try:
            return self._look_up(player)
        except NAVIDROME_FAILURES as e:
            self._failure_message(e)
            self._tried = {shown: self._clock()}
            return None

    def _look_up(self, player: Dict) -> Optional[Dict]:
        """_song's looking up, however lately that failed. Raises NAVIDROME_FAILURES if Navidrome couldn't be asked."""
        shown = self._shown(player)
        if shown in self._known:
            return self._known[shown]
        song = next((each for each in self.playing_on(SYMFONIUM) if self._fits(each, player)), None)
        if song is None:
            # The search by what was said has no words to go by in a title of another script.
            found = (self.find_songs(player["title"], player["artist"]) if normalise(player["title"])
                     else self._search(player["title"], songs=20).get("song") or [])
            found = [each for each in found if self._fits(each, player)]
            song = next((each for each in found if _plain(each.get("album")) == _plain(player["album"])),
                        found[0] if found else None)
        self._tried = {}
        if len(self._known) >= JUST_HEARD:
            self._known.pop(next(iter(self._known)))
        self._known[shown] = song
        return song

    @staticmethod
    def _fits(song: Dict, player: Dict) -> bool:
        """Whether a song of the library is what a player shows: by its title and length, or its artist with no length."""
        if _plain(song.get("title")) != _plain(player["title"]):
            return False
        if song.get("duration") and player["duration"]:
            return abs(song["duration"] - player["duration"] / 1000) <= SAME_LENGTH
        return not player["artist"] or artist_likeness(song.get("artist") or "", player["artist"]) > 0

    def _what_follows(self, find: Callable[[], Optional[Dict]], began: Optional[float] = None
                      ) -> Tuple[Optional[Dict], Dict, str]:
        """
        Finds the phone's song in the library, and works out what comes after it, which its player doesn't show, all of it
        within LONGEST_LOOK: see _work_out. If only the first is done by then it's the whole library, by chance.

        Args:
            find: Finds the song, as Navidrome describes it, or gives None for one the library hasn't got.
            began: When it began, in seconds since the epoch, or None for music which is paused.

        Returns:
            The song, or None, the music as NavidromePlayer.handing_over gives it, and what it is known by, one of the names
            beginning BY_.

        Raises:
            NAVIDROME_FAILURES: Navidrome couldn't be asked for the song, or not in time.
        """
        songs: List[Optional[Dict]] = []
        found: List[Tuple[Dict, str]] = []
        failed: List[Exception] = []

        def work():
            try:
                songs.append(find())
                if songs[0] is not None:
                    found.append(self._work_out(songs[0], began))
            except Exception as e:
                failed.append(e)
                logger.warning(f"Couldn't work out what the phone plays: {type(e).__name__}")

        # On a thread of its own, as each of many questions to Navidrome may take its time.
        looking = threading.Thread(target=work, daemon=True, name="what-follows")
        looking.start()
        looking.join(LONGEST_LOOK)
        if not songs:
            raise failed[0] if failed and isinstance(failed[0], NAVIDROME_FAILURES) else requests.Timeout()
        song = songs[0]
        if song is None:
            return None, {}, ""
        if found:
            return song, *found[0]
        logger.warning("What follows the phone's song wasn't known in time")
        library = self._if_asked("songs from the whole library", lambda: self._whole_library(LAST_LOOK, but=[song])) or []
        return song, self._after(song, library), BY_NO_TIME

    @staticmethod
    def _after(song: Dict, after: List[Dict]) -> Dict:
        """A song and what comes after it, as NavidromePlayer.handing_over gives music."""
        queue = [song] + after[:MOST_SONGS - 1]
        return {"queue": queue, "unshuffled": list(queue), "index": 0, "position": 0.0, "repeat": "off", "shuffle": False}

    def _work_out(self, song: Dict, began: Optional[float]) -> Tuple[Dict, str]:
        """
        Tells what the phone plays from, in this order.

        What Nova sent there, if that is still what plays: its own order goes on. Else, by the songs played last: an album,
        if they came in its order, which goes on; or the smallest playlist, his liked songs among them, which has the song
        and the last ten on it, or fewer down to five, but for one; or, of a playlist he has just begun, the smallest with
        all he has heard since; or, if he has gone on from a playlist to another, that one, by three songs of it at least.
        Else, unless he has gone on to something she can't tell, or to a playlist which is small beside it, the whole library, if so many artists came that he shuffles that, or he usually does.
        A playlist and the library go on shuffled, a playlist with what he has just heard last. Else songs like it.
        """
        # One more, as the song itself may be among them by now.
        heard = [each for each in self._if_asked("the songs played last", lambda: self.last_played(MOST_PLAYED + 1)) or []
                 if each["id"] != song["id"]][:MOST_PLAYED]
        sent = self.from_nova.sent(self.satellite.name)
        since = [each["id"] for each in heard if sent and each["played"] >= sent["at"] - CLOCKS_APART]
        index = self._where_in(sent, song, since) if sent else None
        if index is not None:
            return {**sent["state"], "index": index}, BY_WHAT_WAS_SENT
        after = self._if_asked("an album", lambda: self._album_after(song, heard))
        if after:
            return self._after(song, after), BY_THE_ALBUM
        just = heard[:JUST_HEARD]
        found = (self._if_asked("a playlist", lambda: self._playlist_named(sent["playlist"]))
                 if sent and sent["playlist"] else None) or []
        if self._holds(found, song, since[:MOST_LOOKED_AT], but=1):
            return self._after(song, self._unheard(found, song, just, shuffled=True)), BY_THE_PLAYLIST
        first = self._first_songs(heard, began)
        playlists = self._if_asked("his playlists", self._his_playlists) if heard else None
        found = self._playlist_of(song, heard, first, playlists or [])
        if found:
            return self._after(song, self._unheard(found, song, just, shuffled=True)), BY_THE_PLAYLIST
        # Without his playlists it can't be told that it is none of them.
        switched = self._switched(song, heard, playlists) if first is None and playlists is not None else None
        if switched:
            return self._after(song, self._unheard(switched, song, just, shuffled=True)), BY_THE_PLAYLIST
        everything = playlists is not None and switched is None and (self._many_artists(heard[:MOST_LOOKED_AT]) if first is None
                                                else self._usually_everything(heard, playlists))
        if everything:
            small = self._if_asked("the size of the library", lambda: self._small_playlist(song, heard, playlists))
            if small:
                return self._after(song, self._unheard(small, song, just, shuffled=True)), BY_THE_PLAYLIST
            library = self._if_asked("songs from the whole library", lambda: self._whole_library(but=[song] + just))
            if library:
                return self._after(song, library), BY_THE_LIBRARY
        return self._after(song, self._unheard(self._then_like_ones([song])[1:], song, just, shuffled=False)), BY_LIKENESS

    def _if_asked(self, what: str, ask: Callable[[], List]) -> Optional[List]:
        """What Navidrome says, or None if it couldn't be asked: then the next way is tried."""
        try:
            return ask()
        except NAVIDROME_FAILURES as e:
            self._log_unasked(what, e)
            return None

    @staticmethod
    def _first_songs(heard: List[Dict], began: Optional[float]) -> Optional[List[Dict]]:
        """
        The songs played before this one since he began to listen, the last one first - or None once those are enough to
        go by the last ones.
        """
        songs, next_one = [], began
        for each in heard:
            if next_one is not None and next_one - each["played"] > ONE_SITTING:
                break
            songs.append(each)
            next_one = each["played"]
            if len(songs) >= FEWEST_LOOKED_AT:
                return None
        return songs

    @staticmethod
    def _many_artists(ten: List[Dict]) -> bool:
        """Whether ten songs are by so many artists as when everything is shuffled."""
        return len(ten) == MOST_LOOKED_AT and len({_plain(each["artist"]) for each in ten}) >= DIFFERENT_ARTISTS

    def _usually_everything(self, heard: List[Dict], playlists: List[List[Dict]]) -> bool:
        """Whether he mostly shuffles his whole library, by each ten of the songs played last: many artists, on no playlist."""
        tens = [heard[start:start + MOST_LOOKED_AT] for start in range(0, MOST_PLAYED, MOST_LOOKED_AT)]
        ids = [{each.get("id") for each in songs} for songs in playlists]
        return sum(self._many_artists(ten) and not any(sum(each["id"] not in some for each in ten) <= 1 for some in ids)
                   for ten in tens) >= USUALLY

    def _whole_library(self, wait: Optional[float] = None, but: Sequence[Dict] = ()) -> List[Dict]:
        """
        Songs of the whole library, by chance: never a clean version, nor a song twice, as two albums may have it.

        Args:
            wait: The longest to wait for Navidrome, in seconds, or None for as long as usual.
            but: Songs to leave out, with every copy of them.

        Raises:
            NAVIDROME_FAILURES: Navidrome couldn't be asked.
        """
        found = self._call("getRandomSongs", size=MOST_RANDOM, **({"timeout": wait} if wait else {})
                           ).get("randomSongs", {}).get("song") or []
        had = {(_plain(each.get("title")), _plain(each.get("artist"))) for each in but}
        songs = []
        for each in found:
            name = _plain(each.get("title")), _plain(each.get("artist"))
            if name not in had and not is_clean(each):
                had.add(name)
                songs.append(each)
        return songs

    @staticmethod
    def _unheard(songs: List[Dict], song: Dict, heard: List[Dict], shuffled: bool) -> List[Dict]:
        """
        Of these the ones he hasn't just heard. Of a playlist, which is then shuffled, those as well after them, the longest
        ago first, so that a small one doesn't leave him with silence - and so it is where he has heard all of them.
        """
        ago = {each["id"]: place for place, each in enumerate(heard)}
        others = [each for each in songs if each.get("id") and each["id"] != song["id"]]
        unheard = [each for each in others if each["id"] not in ago]
        if unheard and not shuffled:
            return unheard
        random.shuffle(unheard)
        return unheard + sorted((each for each in others if each["id"] in ago), key=lambda each: -ago[each["id"]])

    def _where_in(self, sent: Dict, song: Dict, since: List[str]) -> Optional[int]:
        """
        Where the phone's song is in what Nova sent there, or None if it can't be told that this is what still plays: the
        user may have begun one of those songs himself, with others after it.

        Args:
            sent: What was sent, as FromNova.note keeps it.
            song: The song.
            since: The ids of the songs played since, the last one first.
        """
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

    def _his_playlists(self) -> List[List[Dict]]:
        """The songs of each playlist the phone may play from, his liked songs first."""
        liked, _ = self._liked_songs()
        return [liked] + [self._songs_of(playlist) for playlist in self._playlists()
                          if (playlist.get("songCount") or FEWEST_FIRST) >= FEWEST_FIRST]

    def _playlist_of(self, song: Dict, heard: List[Dict], first: Optional[List[Dict]], playlists: List[List[Dict]]
                     ) -> List[Dict]:
        """
        The songs of the playlist the phone plays from, or none if that can't be told.

        Args:
            song: The song which plays.
            heard: The songs played before it, the last one first.
            first: Those since he began to listen, if they are few - see _first_songs.
            playlists: The songs of each playlist.
        """
        # How many of the last are looked at, and how many of those may be from elsewhere.
        looks = [(many, 1) for many in range(min(len(heard), MOST_LOOKED_AT), FEWEST_LOOKED_AT - 1, -1)]
        if first is not None and len(first) >= FEWEST_FIRST - 1:
            looks.append((len(first), 0))
        for many, but in looks:
            fitting = self._with_all(playlists, song, heard[:many], but)
            if fitting:
                found = min(fitting, key=len)
                small = min(self._with_all(playlists, song, heard[:NEWEST - 1], 0), key=len, default=found)
                return small if len(small) * MUCH_SMALLER <= len(found) else found
        return []

    def _with_all(self, playlists: List[List[Dict]], song: Dict, last: List[Dict], but: int) -> List[List[Dict]]:
        """The playlists with a song on them, and those played last, but for so many."""
        return [songs for songs in playlists if self._holds(songs, song, [each["id"] for each in last], but)]

    def _small_playlist(self, song: Dict, heard: List[Dict], playlists: List[List[Dict]]) -> List[Dict]:
        """
        The smallest playlist with this song and the last three on it, if it's so small beside the library that a shuffle of
        everything would hardly give them: he has gone on to it from that, or from a few songs of this and that.
        """
        size = self.library_size() or 0
        return min((songs for songs in self._with_all(playlists, song, heard[:NEWEST - 1], 0)
                    if len(songs) * SMALL_BESIDE_ALL <= size), key=len, default=[])

    def _switched(self, song: Dict, heard: List[Dict], playlists: List[List[Dict]]) -> Optional[List[Dict]]:
        """
        Whether he has gone on from one playlist to something else among the last ten songs, which by then look like a
        shuffle of everything: the older ones of them are on a playlist, and not the newest, four at most and this one.

        Returns:
            The songs of the smallest playlist with all the newest on it, if they are enough to say - else none - or None
            if he hasn't.
        """
        ten = heard[:MOST_LOOKED_AT]
        for but in (0, 1):
            for newest in range(FEWEST_LOOKED_AT):
                older = [each["id"] for each in ten[newest:]]
                if len(older) < FEWEST_LOOKED_AT or not any(
                        sum(each not in some for each in older) <= but
                        for some in ({each.get("id") for each in songs} for songs in playlists)):
                    continue
                if newest + 1 < FEWEST_FIRST:
                    return []
                return min(self._with_all(playlists, song, ten[:newest], 0), key=len, default=[])
        return None

    @staticmethod
    def _holds(songs: List[Dict], song: Dict, last: List[str], but: int) -> bool:
        """Whether a playlist has a song on it, and those played last, but for so many."""
        ids = {each.get("id") for each in songs}
        return song["id"] in ids and sum(each not in ids for each in last) <= but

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
