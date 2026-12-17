"""
Music Search Module.

Finds songs for Home Assistant's "Find music" card and Nova's page to show (decision 0048):
SoulSync's search turned into rows, with clean versions dropped - by their words, as voice
requests are steered, and by Deezer's own "edited" mark - other versions labelled, and Nova's
own best match first, as voice would have picked it. Each song a search showed is kept by its
id, so a Get names a row and never hands over track data: the track is the one SoulSync gave.

A Get goes to Downloads as the exact track, with the phone as where to say how it went, so the
whole voice path runs - the Navidrome look first, the wishlist, the wait, and 0044's checks and
swaps - and nothing is spoken anywhere. Each song stands at Get, Getting, In library or
Couldn't get; what's being got is kept in memory only, as for voice (0012 point 8).

Board is Home Assistant's one shared search: eight fixed slots, paged with More. Nova's page
asks MusicSearch directly, and its searches are its own, but a song being got shows as Getting
in both.

One lock guards everything shared, and is never held while SoulSync, Deezer or Navidrome is
asked, or anything outside is told of a change.
"""

import functools
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field, replace
from typing import Callable, Dict, List, Optional, Set, Tuple

from voice_assistant import deezer
from voice_assistant.deezer import DEEZER_WAIT, DeezerError
from voice_assistant.downloads import NOT_SET_UP, PHONE, Downloads, Wanted
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.navidrome import normalise, split_by
from voice_assistant.soulsync import (SEARCH_MOST, SongRequest, SoulSync, SoulSyncError, _artists, _name_of,
                                      as_shown, is_clean_track, pick_track, spoken_title, version_label)

# Logger setup
logger = logging.getLogger(__name__)

# Where a song stands, as a row shows it.
GET = "get"
GETTING = "getting"
IN_LIBRARY = "in_library"
FAILED = "failed"

# What a search found nothing for says, in place of rows.
NOTHING_FOUND = "No songs found."

# What a search which failed some other way says: SoulSync answered an error with nothing to
# say, or something unforeseen went wrong.
SEARCH_FAILED = "SoulSync couldn't search."

# How many songs a search shows a page of, as Home Assistant has a slot for each.
ROWS_PER_PAGE = 8

# How many tracks are kept by id, for a Get, a cover or a state to name: nine searches' worth,
# so a row on show is never forgotten before it's tapped.
REMEMBERED = 200

# How many covers are kept, so Home Assistant republishing a page fetches nothing again.
COVERS_KEPT = 64

# Deezer's mark for a song with its swearing taken out (explicit_content_lyrics), and for an
# explicit one, as deezer.marks gives them.
EDITED = 3
EXPLICIT = 1

# A track id Deezer could know: SoulSync's ids are Deezer's, a string of plain digits.
DIGITS = re.compile(r"[0-9]+")


@dataclass
class Row:
    """
    One song a search found, as Home Assistant and the page show it.

    Attributes:
        id: SoulSync's id for the track, which a Get names it by.
        title: The song's title, as SoulSync has it.
        artists: Its artists, in SoulSync's order.
        album: Its album's name, or "" if SoulSync gave none.
        label: Which version it is, when it's another one - "Live", "Sped up" - or None.
        best: Whether it's Nova's own best match for the words searched, which comes first.
        cover: Whether SoulSync gave an address for its cover.
        state: Where it stands: GET, GETTING, IN_LIBRARY or FAILED. A row from find is only
            ever Get, or In library once looked up: where it stands now, Getting among it, is
            MusicSearch.shown's to say, so nothing frozen in a row outlives a wait.
        reason: For FAILED, what was said of it, or None.
    """

    id: str
    title: str
    artists: List[str]
    album: str
    label: Optional[str]
    best: bool
    cover: bool
    state: str = GET
    reason: Optional[str] = None

    @property
    def artist(self) -> Optional[str]:
        """Its first artist, which it's requested, waited on and looked for by - None if it has none."""
        return self.artists[0] if self.artists else None

    @property
    def spoken(self) -> str:
        """
        Its title as voice would ask for it - without a credit or a remaster's part, see
        soulsync.spoken_title - which it's requested, waited on and looked for by, as a voice
        request is: Navidrome may tag it without the credit, and voice asks without one.
        """
        return spoken_title(self.title)

    def as_dict(self) -> Dict:
        """The row as plain values, for JSON and Home Assistant's attributes."""
        return asdict(self)


@dataclass
class Found:
    """
    What a search found.

    Attributes:
        rows: The songs, the best match first; none when there's a problem.
        problem: Why there are no rows, as it's shown - NOT_SET_UP, one of SoulSync's reasons (as
            soulsync.as_shown gives it), SEARCH_FAILED or NOTHING_FOUND - or None.
    """

    rows: List[Row]
    problem: Optional[str] = None


@dataclass
class BoardView:
    """
    What Home Assistant's Board shows now.

    Attributes:
        query: The words last searched, or "" once cleared.
        status: "Searching", "1 to 8 of 19", a problem, "No songs found.", or "" with nothing searched.
        slots: The rows on show, each a copy, with None for an empty slot - always a page long.
    """

    query: str
    status: str
    slots: List[Optional[Row]] = field(default_factory=list)


def _tell(on_change: Callable[[], None], what: str):
    """Tells of a change, logging anything it raises, as a listener's failure is never the search's."""
    try:
        on_change()
    except Exception:
        logger.exception(f"Telling of a change to the music search failed ({what})")


class MusicSearch:
    """Turns SoulSync's search into rows, keeps what it showed by id, and gets a song when asked."""

    def __init__(self, soulsync: Callable[[], Optional[SoulSync]], downloads: Downloads,
                 marks: Callable[..., Dict[int, int]] = deezer.marks,
                 fetch_cover: Callable[..., Tuple[bytes, str]] = deezer.cover,
                 on_change: Callable[[], None] = lambda: None):
        """
        Args:
            soulsync: Makes the SoulSync to ask, or gives None if it isn't set up - as it is
                then, so a change on the settings page is used straight away.
            downloads: Where a Get goes, and what says whether a song is had or being got.
            marks: Deezer's marks for a search's words - deezer.marks.
            fetch_cover: Fetches a cover from its address - deezer.cover.
            on_change: Told whenever a song's state changes other than by a search - a Get,
                a Get's end, or the end of another request for a song shown Getting - on
                whichever thread it changed. A search's own rows are the caller's to show.
        """
        self._soulsync = soulsync
        self._downloads = downloads
        self._marks = marks
        self._fetch_cover = fetch_cover
        self._on_change = on_change
        self.lock = threading.Lock()
        # Each track a search showed, by its id, with its row as last shown, oldest first.
        self._tracks: "OrderedDict[str, Tuple[Dict, Row]]" = OrderedDict()
        # Where a song stands, by id, when it's more than Get: a Get's own state, and In library
        # as looked up. A new search shows a song afresh, but a Get still waiting stays Getting.
        self._states: Dict[str, Tuple[str, Optional[str]]] = {}
        # The songs shown Getting as another request is getting them - by voice, or a Get of
        # another of SoulSync's ids for the same song - by id, with the title and first artist
        # that request is waited on by. Each stays Getting until a watch for that song ends.
        self._elsewhere: Dict[str, Tuple[str, Optional[str]]] = {}
        # Covers fetched, by id, oldest first.
        self._covers: "OrderedDict[str, Tuple[bytes, str]]" = OrderedDict()
        # Boards to tell, as well as on_change, when another request's end changes a song.
        self._boards: List[Callable[[], None]] = []
        downloads.add_watch_ended(self._watch_ended)

    # A search

    def find(self, query: str) -> Found:
        """
        Searches SoulSync for songs, as "Find music" asks: the words split on " by " as voice
        splits them, and sent as voice sends them. Never raises.

        Args:
            query: The words typed - "Song One by Artist One", or a title alone.

        Returns:
            Up to SEARCH_MOST rows, the best match first, each Get - shown gives where each
            stands now; or none, and why.
        """
        try:
            found = self._find(query)
        except Exception:
            logger.exception("Searching for music failed")
            found = Found([], SEARCH_FAILED)
        logger.info(f"Searched for '{query}'", extra=TRANSCRIPT)
        if found.problem:
            logger.info(f"Searched, no songs: {found.problem}")
        else:
            logger.info(f"Searched, {len(found.rows)} song{'' if len(found.rows) == 1 else 's'}")
        return found

    def _find(self, query: str) -> Found:
        """The search itself, as find describes it - which logs and answers what this raises."""
        soulsync = self._soulsync()
        if soulsync is None:
            return Found([], NOT_SET_UP)
        title, artist = split_by(query)
        words = f"{artist} - {title}" if artist else query
        # Deezer is asked alongside SoulSync, with the same words, so its ids are SoulSync's.
        marks = self._ask_marks(words)
        try:
            tracks = soulsync.search_tracks(words, SEARCH_MOST)[:SEARCH_MOST]
        except SoulSyncError as e:
            # A search's problem is only ever shown, under its box and on Home Assistant's card.
            return Found([], as_shown(e.reason) or SEARCH_FAILED)
        tracks = self._keep(tracks, marks())
        best = pick_track(tracks, title, artist)
        if best is not None:
            # By identity: the very track pick_track chose.
            tracks.insert(0, tracks.pop(next(index for index, track in enumerate(tracks) if track is best)))
        rows = [self._row(track, track is best) for track in tracks]
        if not rows:
            return Found([], NOTHING_FOUND)
        self._remember(tracks, rows)
        # Being got by voice, or by a Get of another id for the same song, it's Getting too.
        for row in rows:
            self._mark_if_waiting(row.id, row.spoken, row.artist)
        return Found(rows)

    def _ask_marks(self, words: str) -> Callable[[], Dict[int, int]]:
        """
        Asks Deezer for its marks on a thread of its own, at once.

        Args:
            words: The words sent to SoulSync.

        Returns:
            What gives the marks, waiting for them until DEEZER_WAIT seconds after they were
            asked for - deezer.marks' own wait is per read, not in all - and giving none if
            Deezer was slow, down or answered something unreadable, when the words rule alone
            keeps the clean ones out, and the check after landing catches any it misses.
        """
        answer: Dict[str, Dict[int, int]] = {}

        def ask():
            try:
                found = self._marks(words)
                if isinstance(found, dict):
                    answer["marks"] = found
            except DeezerError as e:
                logger.warning(f"Couldn't ask Deezer which songs are edited, so only their words are gone by: {e}")
            except Exception:
                logger.exception("Asking Deezer which songs are edited failed")

        thread = threading.Thread(target=ask, daemon=True, name="deezer marks")
        thread.start()
        deadline = time.monotonic() + DEEZER_WAIT

        def wait() -> Dict[int, int]:
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                logger.warning("Deezer didn't say which songs are edited in time, so only their words are gone by")
            return answer.get("marks") or {}

        return wait

    @staticmethod
    def _keep(tracks: List[Dict], marks: Dict[int, int]) -> List[Dict]:
        """
        The tracks to show, in SoulSync's order: none clean by its words or Deezer's mark, none
        without an id, and each song once - the same title, artists and album however they're
        cased - as the one Deezer marks explicit if any is, else the first.
        """
        def mark(track: Dict) -> Optional[int]:
            track_id = str(track["id"])
            return marks.get(int(track_id)) if DIGITS.fullmatch(track_id) else None

        kept: "OrderedDict[Tuple[str, str, str], Dict]" = OrderedDict()
        seen: Set[str] = set()
        for track in tracks:
            if not track.get("id") or str(track["id"]) in seen:
                continue
            seen.add(str(track["id"]))
            if is_clean_track(track) or mark(track) == EDITED:
                continue
            key = (normalise(_name_of(track.get("name"))), normalise(", ".join(_artists(track))),
                   normalise(_name_of(track.get("album"))))
            if key not in kept or (mark(track) == EXPLICIT and mark(kept[key]) != EXPLICIT):
                kept[key] = track
        return list(kept.values())

    @staticmethod
    def _row(track: Dict, best: bool) -> Row:
        """A track as a row, at Get."""
        return Row(id=str(track["id"]), title=_name_of(track.get("name")), artists=_artists(track),
                   album=_name_of(track.get("album")), label=version_label(track), best=best,
                   cover=bool(track.get("image_url")))

    def _remember(self, tracks: List[Dict], rows: List[Row]):
        """
        Keeps a search's tracks by id, forgetting the oldest past REMEMBERED, and shows each
        afresh: a song this module's Get is still getting stays Getting, anything else said of
        it goes.
        """
        with self.lock:
            for track, row in zip(tracks, rows):
                self._tracks[row.id] = (track, replace(row, artists=list(row.artists)))
                self._tracks.move_to_end(row.id)
                if (self._states.get(row.id) or (None,))[0] != GETTING:
                    self._states.pop(row.id, None)
            while len(self._tracks) > REMEMBERED:
                old, _ = self._tracks.popitem(last=False)
                self._elsewhere.pop(old, None)
                # A Get still waiting is told when it ends, and then forgotten.
                if (self._states.get(old) or (None,))[0] != GETTING:
                    self._states.pop(old, None)

    def _mark_if_waiting(self, track_id: str, title: str, artist: Optional[str]) -> bool:
        """
        Shows a song Getting if another request is getting it, until a watch for it ends; a mark
        for one no longer waited on goes. A Get of this id is its own state, and isn't marked.

        Args:
            track_id: The row's id.
            title: Its title as voice would ask for it (Row.spoken), as is_waiting_for is asked.
            artist: Its first artist, as is_waiting_for is asked.

        Returns:
            Whether it's marked Getting.
        """
        with self.lock:
            if (self._states.get(track_id) or (None,))[0] == GETTING:
                return False
        if self._downloads.is_waiting_for(title, artist):
            with self.lock:
                if track_id in self._tracks:
                    self._elsewhere[track_id] = (title, artist)
            # Asked again once marked: a watch which ended between the two found no mark to clear.
            if self._downloads.is_waiting_for(title, artist):
                return True
        with self.lock:
            self._elsewhere.pop(track_id, None)
        return False

    def _watch_ended(self, title: str, artist: Optional[str]):
        """
        A watch's end, told by Downloads for every request: each song shown Getting as that one
        was getting it is In library if Navidrome has it now, else Get again - unless another
        request for it still waits.

        Args:
            title: The ended request's title.
            artist: Its artist, or None.
        """
        key = Wanted(title, artist, "track").key
        with self.lock:
            ids = [track_id for track_id, (shown_title, shown_artist) in self._elsewhere.items()
                   if Wanted(shown_title, shown_artist, "track").key == key]
            if not ids:
                return
            shown_title, shown_artist = self._elsewhere[ids[0]]
        # An album of the same name, say, ended; or the song was asked for again.
        if self._downloads.is_waiting_for(shown_title, shown_artist):
            return
        had = self._downloads.already_have(shown_title, shown_artist)
        with self.lock:
            for track_id in ids:
                if self._elsewhere.pop(track_id, None) is None:
                    continue
                if had and track_id in self._tracks and track_id not in self._states:
                    self._states[track_id] = (IN_LIBRARY, None)
            boards = list(self._boards)
        _tell(self._on_change, "another request's end")
        for on_change in boards:
            _tell(on_change, "another request's end")

    def look_up(self, rows: List[Row]):
        """
        Asks Navidrome whether it has each song at Get, and marks those it has In library, in
        place - a copy heard clean not counting, so a song had only clean stays at Get and a Get
        runs 0044's swap for it. Navidrome is asked one song at a time, without the lock.

        Args:
            rows: The rows on show.
        """
        for row in rows:
            with self.lock:
                # Already known - being got, or looked up for another search - so not asked.
                if row.state != GET or row.id in self._states or row.id in self._elsewhere:
                    continue
                title, artist = row.spoken, row.artist
            if not self._downloads.already_have(title, artist):
                continue
            with self.lock:
                # Unless a Get started meanwhile.
                if row.id in self._states or row.id in self._elsewhere:
                    continue
                row.state = IN_LIBRARY
                if row.id in self._tracks:
                    self._states[row.id] = (IN_LIBRARY, None)

    # A Get

    def get(self, track_id: str) -> Row:
        """
        Gets a song a search showed: the exact track, handed to Downloads with the phone as
        where to say how it went. Pressed again while it's being got, nothing more is asked.

        Args:
            track_id: The row's id.

        Returns:
            The row as it stands now: Getting - by this Get, or by another request already
            getting the same song - unless Downloads couldn't start it.

        Raises:
            KeyError: For an id no search showed, or one long forgotten.
        """
        with self.lock:
            track, shown = self._tracks[track_id]
            row = replace(shown, artists=list(shown.artists), state=GETTING, reason=None)
            if (self._states.get(track_id) or (None,))[0] == GETTING:
                return row
            # Claimed before Downloads is asked, so a second press meanwhile asks nothing.
            self._states[track_id] = (GETTING, None)
            track = dict(track)
        logger.info(f"Get pressed for {row.title}" + (f" by {row.artist}" if row.artist else ""))
        # Asked for by its title as voice would say it, with SoulSync's own as the track
        # chosen - which Downloads looks for in Navidrome as well - exactly as voice asks.
        spoken = row.spoken
        try:
            started = self._downloads.start(Wanted(spoken, row.artist, "track"), PHONE,
                                            chosen=SongRequest(row.title, row.artist, track),
                                            done=functools.partial(self._done, track_id, spoken, row.artist))
        except Exception:
            self._unclaim(track_id)
            raise
        if started is not True:
            # Already being got - by voice, or as another of SoulSync's ids for the same song - so
            # it's Getting while that waits, as a mark, with nothing of this Get's own to keep.
            self._unclaim(track_id)
            if started is False and self._mark_if_waiting(track_id, spoken, row.artist):
                _tell(self._on_change, "a Get of a song already being got")
            else:
                row.state = GET
            return row
        _tell(self._on_change, "a Get")
        return row

    def _unclaim(self, track_id: str):
        """Takes back the Getting a Get claimed, when Downloads didn't start a watch for it."""
        with self.lock:
            if (self._states.get(track_id) or (None,))[0] == GETTING:
                del self._states[track_id]

    def _done(self, track_id: str, title: str, artist: Optional[str], last: str):
        """
        A Get's end, told by Downloads once its watch is over: In library if Navidrome has it
        now, else Couldn't get, with the last thing said of it.

        Args:
            track_id: The row's id.
            title: Its title as it was requested (Row.spoken).
            artist: Its first artist, as it was requested.
            last: The last message said of it, or "" if Nova stopped first.
        """
        state = (IN_LIBRARY, None) if self._downloads.already_have(title, artist) else (FAILED, last.strip() or None)
        with self.lock:
            if track_id in self._tracks:
                self._states[track_id] = state
            else:
                self._states.pop(track_id, None)
        _tell(self._on_change, "a Get's end")

    def state_of(self, track_id: str) -> Tuple[str, Optional[str]]:
        """
        Where a song a search showed stands now, for the page to refresh its rows by.

        Args:
            track_id: The row's id.

        Returns:
            The state, and for FAILED what was said of it.

        Raises:
            KeyError: For an id no search showed, or one forgotten and no longer being got.
        """
        with self.lock:
            state = self._states.get(track_id)
            if state is not None:
                return state
            if track_id in self._elsewhere:
                return GETTING, None
            if track_id not in self._tracks:
                raise KeyError(track_id)
            return GET, None

    def shown(self, rows: List[Row]) -> List[Row]:
        """
        Rows as they stand now, for an answer: copies, with each song's Get and Getting, and
        In library as looked up for any search.

        Args:
            rows: Rows from find, looked up or not.

        Returns:
            A copy of each, in the same order.
        """
        with self.lock:
            return [self._shown(row) for row in rows]

    def _shown(self, row: Row) -> Row:
        """A copy of a row with where it stands now. Called with the lock held."""
        if row.id in self._states:
            state, reason = self._states[row.id]
        elif row.id in self._elsewhere:
            state, reason = GETTING, None
        else:
            state, reason = row.state, row.reason
        return replace(row, artists=list(row.artists), state=state, reason=reason)

    # Covers

    def cover_of(self, track_id: str) -> Optional[Tuple[bytes, str]]:
        """
        A song's cover, fetched by the brain from Deezer, as the page can't fetch it itself.

        Args:
            track_id: The row's id.

        Returns:
            The image's bytes and its type, or None for an id not remembered, a song with no
            cover, or one that couldn't be fetched (tried again next time).
        """
        with self.lock:
            if track_id in self._covers:
                self._covers.move_to_end(track_id)
                return self._covers[track_id]
            remembered = self._tracks.get(track_id)
            url = remembered[0].get("image_url") if remembered else None
        if not url or not isinstance(url, str):
            return None
        try:
            picture = self._fetch_cover(url)
        except DeezerError as e:
            logger.warning(f"Couldn't fetch a song's cover: {e}")
            return None
        except Exception:
            logger.exception("Fetching a song's cover failed")
            return None
        with self.lock:
            self._covers[track_id] = picture
            self._covers.move_to_end(track_id)
            while len(self._covers) > COVERS_KEPT:
                self._covers.popitem(last=False)
        return picture


class Board:
    """
    Home Assistant's one shared search: the rows of the last search, a page at a time, in
    fixed slots - so the phone and the desktop dashboards show the same.
    """

    def __init__(self, search: MusicSearch, rows_per_page: int = ROWS_PER_PAGE,
                 on_change: Callable[[], None] = lambda: None):
        """
        Args:
            search: The search it shows, whose lock it shares.
            rows_per_page: How many slots there are.
            on_change: Told when what it shows changes: a search started, its rows found, their
                states looked up, More, and Clear - outside the lock, on whichever thread.
        """
        self._search = search
        self._lock = search.lock
        self._rows_per_page = rows_per_page
        self._on_change = on_change
        with self._lock:
            # Told, too, when another request's end changes a song it may show.
            search._boards.append(on_change)
        self._query = ""
        self._rows: List[Row] = []
        self._problem: Optional[str] = None
        self._searching = False
        self._page = 0
        # Which search is the newest: one which ends after a newer one started is dropped.
        self._generation = 0
        # The ids looked up in Navidrome for this search, so a page is looked up once.
        self._looked: Set[str] = set()

    def search(self, query: str):
        """
        Starts a search on a thread of its own, at once showing Searching. A newer search, or a
        Clear, replaces it, however long it takes. Blank words clear the board.

        Args:
            query: The words typed.
        """
        query = (query or "").strip()
        if not query:
            self.clear()
            return
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._query, self._rows, self._problem = query, [], None
            self._searching, self._page = True, 0
            self._looked = set()
        _tell(self._on_change, "a search started")
        threading.Thread(target=self._run, args=(generation, query), daemon=True, name="music search").start()

    def _run(self, generation: int, query: str):
        """A search, then the first page's look-up, each shown as it's done - unless a newer one started."""
        found = self._search.find(query)
        with self._lock:
            if generation != self._generation:
                return
            self._rows, self._problem, self._searching = found.rows, found.problem, False
        _tell(self._on_change, "a search's rows")
        self._look_up_page(generation)

    def _look_up_page(self, generation: int):
        """Looks up the songs on show not yet looked up, and shows what was found - unless a newer search started."""
        with self._lock:
            if generation != self._generation:
                return
            rows = [row for row in self._on_show() if row.id not in self._looked]
            self._looked.update(row.id for row in rows)
        if not rows:
            return
        self._search.look_up(rows)
        with self._lock:
            if generation != self._generation:
                return
        _tell(self._on_change, "a look-up")

    def _on_show(self) -> List[Row]:
        """The rows of the page on show. Called with the lock held."""
        start = self._page * self._rows_per_page
        return self._rows[start:start + self._rows_per_page]

    def more(self):
        """Shows the next page, or the first after the last, and looks up its songs on a thread of its own."""
        with self._lock:
            if self._rows:
                pages = -(-len(self._rows) // self._rows_per_page)
                self._page = (self._page + 1) % pages
            generation = self._generation
        _tell(self._on_change, "More")
        threading.Thread(target=self._look_up_page, args=(generation,), daemon=True, name="music search").start()

    def clear(self):
        """Empties the slots and the words, dropping a search still running."""
        with self._lock:
            self._generation += 1
            self._query, self._rows, self._problem = "", [], None
            self._searching, self._page = False, 0
            self._looked = set()
        _tell(self._on_change, "Clear")

    def get_slot(self, n: int):
        """
        Gets the song in a slot, as a tap on its Get. Nothing for an empty slot, or a song since forgotten.

        Args:
            n: The slot, from 1.
        """
        with self._lock:
            shown = self._on_show()
            track_id = shown[n - 1].id if 1 <= n <= len(shown) else None
        if track_id is None:
            return
        try:
            self._search.get(track_id)
        except KeyError:
            logger.warning(f"Slot {n}'s song is no longer remembered, so it wasn't got")

    def cover_of(self, track_id: str) -> Optional[Tuple[bytes, str]]:
        """A shown song's cover, as MusicSearch.cover_of gives it - which may fetch it, so not on a quick path."""
        return self._search.cover_of(track_id)

    def view(self) -> BoardView:
        """What the board shows now: copies, so they're never changed while they're published."""
        with self._lock:
            if self._searching:
                status = "Searching"
            elif self._problem:
                status = self._problem
            elif self._rows:
                start = self._page * self._rows_per_page
                end = min(start + self._rows_per_page, len(self._rows))
                status = f"{start + 1} to {end} of {len(self._rows)}"
            else:
                status = ""
            slots: List[Optional[Row]] = [self._search._shown(row) for row in self._on_show()]
            return BoardView(self._query, status, slots + [None] * (self._rows_per_page - len(slots)))
