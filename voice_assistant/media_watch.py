"""
Media Watch Module
What's playing in each satellite's room, from decisions 1 and 2 of docs/decisions/0010.

Speech from a film or a video can sound enough like "Hey Nova" to wake it, so while
something plays in a satellite's room that satellite is told to be surer of its wake word.
Home Assistant is the only source: any media player it puts in the room counts while it's
playing, so a TV added later counts by itself, with no list kept anywhere. Nova's own
music doesn't count - a player on any satellite's own device, Spotify playing on one
of the satellites' own speakers, or a player showing a song Nova has at a satellite: a
computer shows Nova's music, and Feishin's, in its own media player, which is on a device
of its own rather than Nova's. Nor does a computer's own player while its satellite has
found that its microphone doesn't hear its speaker: what plays there is in headphones,
which Home Assistant can't tell from its speakers.
"""

import logging
import threading
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from voice_assistant.batteries import HOME_FAILURES
from voice_assistant.home_assistant import HomeAssistant

logger = logging.getLogger(__name__)


def _title(title) -> str:
    """A player's title, or a song's, as the two are compared - in any case and spacing; empty for none."""
    return title.strip().casefold() if isinstance(title, str) else ""


def _what_counts(players: List[Dict]) -> List[Tuple]:
    """
    What a list of players is compared by: each one's entity, room, device, source and title,
    in order. Not its name - a player renamed while it plays changes nothing for the wake word.
    The title does, as a film started on a computer whose player showed Nova's song changes
    nothing else of it.
    """
    return sorted((p["entity_id"], p["area"] or "", p["device"] or "", p["source"] or "", _title(p.get("title")))
                  for p in players)


class MediaWatcher:
    """
    Reads every few seconds which media players are playing, wherever they are, and says
    when that changes. Which of them count is worked out for each satellite as it asks -
    see playing_in. Whenever Home Assistant can't be read twice in a row, nothing is playing -
    Nova keeps its normal wake word, as it would with no watcher.
    """

    def __init__(self, home: HomeAssistant, on_change: Callable[[], None], every: float = 3.0):
        """
        Args:
            home: Home Assistant, for what's playing.
            on_change: Called each time what's playing changes - a player starting or
                stopping, or moving room, device or source.
            every: Seconds between checks.
        """
        self._home = home
        self._on_change = on_change
        self._every = every
        self._players: List[Dict] = []
        self._down = False
        # How many reads of Home Assistant in a row have failed - see _read.
        self._misses = 0
        # The kind of error the thread, and the read, last logged, while it keeps happening - see _pass and _read.
        self._failing: Optional[type] = None
        self._read_failing: Optional[type] = None
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def playing(self) -> List[Dict]:
        """
        Returns:
            Every player playing, as HomeAssistant.playing_media() last gave them - empty
            before the first read, or after two in a row which failed.
        """
        return list(self._players)

    def playing_in(self, area: Optional[str], devices: Iterable[Optional[str]],
                   speakers: Iterable[Optional[str]], songs: Iterable[Optional[str]] = (),
                   in_ears: Iterable[Optional[str]] = ()) -> List[str]:
        """
        What counts as playing for one satellite.

        Args:
            area: The satellite's room, e.g. "Bedroom", or None if it isn't known.
            devices: Every connected satellite's own device id - None for one not known.
            speakers: Every connected satellite's Spotify speaker, e.g. "Voice-Assistant".
            songs: The title of the song each connected satellite's own player has, playing
                or paused - None for one with none.
            in_ears: The Home Assistant devices of each connected computer whose satellite
                last found that its microphone doesn't hear its speaker - see
                Session.playing_here. What such a computer plays is in nobody's room.

        Returns:
            The names of the players in that room, on none of the satellites' devices, not
            Spotify playing on a satellite's own speaker, not showing a song Nova has -
            one of those songs, or what Spotify's player on a satellite's speaker shows - and
            not on a computer whose sound is in its user's ears, in order, e.g. ["Bedroom TV"].
            Empty if the room isn't known.
        """
        if not area:
            return []
        own_devices = {device for device in devices if device}
        own_speakers = {speaker.strip().lower() for speaker in speakers if speaker}
        own_songs = {_title(song) for song in songs}
        unheard = {device for device in in_ears if device}
        here = []
        for player in self._players:
            source = player["source"]
            if player["device"] in own_devices or (isinstance(source, str) and source.strip().lower() in own_speakers):
                # Nova's own, wherever it is - and its song is Nova's, wherever else it's shown.
                own_songs.add(_title(player.get("title")))
            elif player["area"] == area and player["device"] not in unheard:
                here.append(player)
        own_songs.discard("")
        return sorted(player["name"] for player in here if _title(player.get("title")) not in own_songs)

    def check(self):
        """
        Reads what's playing once, and calls on_change if it has changed. A read which
        fails - Home Assistant not answering, or a bug - counts as nothing playing, and is
        logged once until a read works again. The first Home Assistant read to fail keeps
        the last answer, so one that is merely slow changes nothing.

        Raises:
            Exception: Whatever on_change raises - a bug, which the thread logs.
        """
        found = self._read()
        changed = _what_counts(found) != _what_counts(self._players)
        # Kept before on_change is called, as what it sends the satellites asks playing_in().
        self._players = found
        if changed:
            self._on_change()

    def start(self):
        """Starts the daemon thread which checks every few seconds."""
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="media")
        self._thread.start()

    def stop(self):
        """Stops the thread, waiting briefly for a check already under way to end."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self):
        while not self._stopping.is_set():
            self._pass()
            self._stopping.wait(self._every)

    def _pass(self):
        """One pass of the thread, in which no error may end the thread."""
        try:
            self.check()
        except Exception as e:
            # A bug would otherwise fill the log with the same traceback every few seconds.
            if type(e) is not self._failing:
                logger.exception("Checking what's playing failed, will try again")
            self._failing = type(e)
        else:
            self._failing = None

    def _read(self) -> List[Dict]:
        """
        Returns:
            Every player playing. For a read of Home Assistant which fails, the last
            answer - or none, if the read before failed too. None if anything else goes
            wrong reading it.
        """
        try:
            found = self._home.playing_media()
            # Put in order here, so a player of the wrong shape fails the read - and, read after read, leaves
            # nothing counting - rather than check(), which would keep the last list, and the stronger wake
            # word with it, for good.
            _what_counts(found)
        except HOME_FAILURES as e:
            self._misses += 1
            if self._misses == 1:
                # One read over its two seconds, say, mustn't drop the stronger wake word for a whole cycle:
                # the last answer stands until the next read fails too.
                return list(self._players)
            # A line every three seconds for a night of Home Assistant being restarted would bury the log.
            if not self._down:
                logger.warning(f"Couldn't read what's playing from Home Assistant, so nothing counts as playing: {e}")
            self._down = True
            return []
        except Exception as e:
            # A bug, so with its traceback - once while it keeps happening, as for Home Assistant being down.
            if type(e) is not self._read_failing:
                logger.exception("Reading what's playing failed, so nothing counts as playing")
            self._read_failing = type(e)
            return []
        self._read_failing = None
        self._misses = 0
        if self._down:
            logger.info("Home Assistant answers again, so what's playing is watched again.")
            self._down = False
        return found
