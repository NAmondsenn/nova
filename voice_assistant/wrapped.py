"""
Wrapped Module.

Makes the user's Wrapped - a recap of their listening, one for each month and one for the
year - saves it, and tells their phone when it's ready. The story page which shows it, and
Nova reading it out, are made from what is saved here.

Each is made from the listening snapshot (see listening.py) and kept as it was, with the
pictures it shows, so it stays the same after SoulSync's stats move on. The artists' pictures
are the snapshot's; the covers of the songs and albums are fetched from SoulSync once, as the
watcher makes it. A monthly one is the last 30 days as SoulSync counts them, with the real
dates shown, and the yearly one is its "Your Year" and its last 12 months: SoulSync's stats
come only in rolling windows, so a calendar month isn't there to ask for. Made at the start of
the 1st, a month's window ends with the month before's last day, which is why a monthly one is
named for that month.

One made before its songs had ids and covers, or whose covers couldn't be fetched as it was
made, is filled in once from Navidrome, which finds each song and album by its title and
artist (fill_in). Every figure in it is kept as it was.

make is pure: it is given the snapshot and the time, reads no clock, fetches nothing and says
the same in any time zone. WrappedStore keeps them; WrappedWatcher, a thread, makes each when
its time comes and fills in those which need it; describe puts a saved one in words for Nova
to read out.

His listening is never logged: a failure says what went wrong, never an artist or a song.
"""

import logging
import os
import re
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from voice_assistant import storage
from voice_assistant.listening import ListeningUnavailable
from voice_assistant.listening_words import _hour_said
from voice_assistant.navidrome import NavidromeLibrary, is_clean, normalise
from voice_assistant.soulsync import SoulSync

# Logger setup
logger = logging.getLogger(__name__)

# Seconds between the watcher's looks at whether a Wrapped is due.
LOOK_EVERY = 3600

# The most monthly Wrappeds kept. Every yearly one is kept: there is one a year.
KEEP_MONTHS = 24

# How many of each list the Wrapped holds.
TOP = 5

# How big a cover is asked of Navidrome when a Wrapped is filled in, in pixels a side. It sends the cover resized to
# this, so it is a small picture whatever the file's own size is: SoulSync passes on none over 512 KiB, which is why
# a Wrapped made through it can lack a cover which this finds.
COVER_SIZE = 600

# What the picture files are called, by the content type they came with.
PICTURE_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_EXTENSION_TYPES = {extension: kind for kind, extension in PICTURE_EXTENSIONS.items()}

# The days of the window a monthly one covers: SoulSync's "30d".
MONTH_DAYS = 30

# The watcher waits until just after midnight on the 1st, so that SoulSync's last half-hour rebuild
# of the month it has just ended is in.
FIRST_LOOK = (0, 5)

# How long after midnight on the 1st the listening snapshot must have been taken for a Wrapped to be made
# from it. SoulSync rebuilds its stats every 30 minutes, so its last rebuild with the month's final plays
# is by 00:30, and Nova reads them as often, so the read after that is by 00:35 at the latest. A snapshot
# from before would miss the end of the month, or, if SoulSync was down, be days old.
SNAPSHOT_READY_AFTER = timedelta(minutes=35)

# Said in the notification, as strftime's would be in the system's language.
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]

# The days of the week, for a busiest day as it is said, as strftime's would be in the system's language.
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# What describe says when there's no Wrapped to read out.
NONE_YET = "Your first Wrapped is made on the 1st of next month."
NO_YEAR_YET = "There's no yearly Wrapped yet."
NO_MONTH_YET = "There's no monthly Wrapped yet."
NOT_A_WHICH = "I can read out your newest Wrapped, the year's, the month's, or one by its year or month."

# The most minutes said as minutes alone: from two hours, about how many hours is said too.
MINUTES_ALONE = 119

# A Wrapped's name: "2026" for a year, "2026-11" for a month. Digits only, so it can't be a path.
_KEY = re.compile(r"[0-9]{4}(-[0-9]{2})?")

# A month in SoulSync's year, e.g. "2026-11".
_MONTH = re.compile(r"[0-9]{4}-[0-9]{2}")


def valid_key(key) -> bool:
    """Whether something is a Wrapped's name - which is all that is ever made into a file name."""
    return isinstance(key, str) and _KEY.fullmatch(key) is not None


def _last_of_previous_month(now: datetime) -> date:
    """The day before the 1st of now's month: the last day of the month a Wrapped made now is for."""
    return now.date().replace(day=1) - timedelta(days=1)


def month_key(now: datetime) -> str:
    """The key of the monthly Wrapped made at this time: the month just ended, e.g. "2026-11" on 1 December."""
    last = _last_of_previous_month(now)
    return f"{last.year}-{last.month:02d}"


def year_key(now: datetime) -> str:
    """The key of the yearly Wrapped made at this time: the year of the month just ended, e.g. "2026"."""
    return str(_last_of_previous_month(now).year)


def time_of_day(hour: Optional[int]) -> Optional[str]:
    """
    Says what sort of listener the hour they listen most at makes them.

    Args:
        hour: 0 to 23, local time, or None.

    Returns:
        e.g. "a night owl", or None with no hour.
    """
    if hour is None:
        return None
    if 5 <= hour <= 11:
        return "an early bird"
    if 12 <= hour <= 17:
        return "an afternoon listener"
    if 18 <= hour <= 22:
        return "an evening listener"
    return "a night owl"


def _dict(value) -> Dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> List:
    return value if isinstance(value, list) else []


class _Pictures:
    """The pictures a Wrapped uses, numbered as they are first wanted, each once."""

    def __init__(self, available: Dict[str, Tuple[bytes, str]],
                 fetch: Optional[Callable[[str], Optional[Tuple[bytes, str]]]] = None,
                 saved: Optional[List[Tuple[bytes, str]]] = None):
        """
        Args:
            available: The snapshot's pictures, by the address the stats gave them.
            fetch: Gets a picture which the snapshot hasn't got, by its address, as (bytes, content type), or
                None if it can't: the covers of songs and albums, which the snapshot doesn't fetch. None to use
                only the snapshot's.
            saved: The pictures a Wrapped being filled in already has, in order, which those kept now are numbered
                after. None for one being made, which has none.
        """
        self._available = available
        self._fetch = fetch
        # Each address's number, or None for one with no picture the page could show. Kept for a miss too, so
        # that an address is only ever fetched once, however many entries share the cover.
        self._numbers: Dict[str, Optional[int]] = {}
        self.saved: List[Tuple[bytes, str]] = list(saved or [])

    def number(self, url) -> Optional[int]:
        """
        The picture's number in the Wrapped: from the snapshot, or if it hasn't got it, fetched, the first
        time it is wanted.

        Returns:
            The number, or None if there is no address, neither has the picture, or it isn't one the page
            could show.
        """
        if not isinstance(url, str) or not url:
            return None
        if url not in self._numbers:
            found = self._available.get(url) or (self._fetch(url) if self._fetch is not None else None)
            self._numbers[url] = self._keep(found)
        return self._numbers[url]

    def _keep(self, found) -> Optional[int]:
        """Keeps a picture, as (bytes, content type), if the page could show it, and gives its number: else None."""
        if not found:
            return None
        data, content_type = found
        content_type = str(content_type).split(";")[0].strip().lower()
        if not isinstance(data, bytes) or content_type not in PICTURE_EXTENSIONS:
            return None
        self.saved.append((data, content_type))
        return len(self.saved) - 1


def _artists(items, plays: str, pictures: _Pictures) -> List[Dict]:
    return [{"name": item.get("name"), "plays": item.get(plays), "picture": pictures.number(item.get("image_url"))}
            for item in map(_dict, _list(items)[:TOP])]


def _with_artist(items, plays: str, pictures: _Pictures) -> List[Dict]:
    """
    A list of albums as a Wrapped keeps them.

    Args:
        items: SoulSync's list of albums.
        plays: What it calls the number of plays: "play_count", or "plays" in "Your Year".
        pictures: The Wrapped's pictures, in which each album's cover is numbered.

    Returns:
        The first TOP of them, each as {"name", "artist", "plays", "picture"}: the number of its cover, or None.
    """
    return [{"name": item.get("name"), "artist": item.get("artist"), "plays": item.get(plays),
             "picture": pictures.number(item.get("image_url"))}
            for item in map(_dict, _list(items)[:TOP])]


def _tracks(items, plays: str, pictures: _Pictures) -> List[Dict]:
    """
    A list of songs as a Wrapped keeps them: what _with_artist keeps, and each one's album and song.

    Args:
        items: SoulSync's list of songs.
        plays: What it calls the number of plays: "play_count", or "plays" in "Your Year".
        pictures: The Wrapped's pictures, in which each song's cover is numbered. A song's is its album's, at the
            address the stats give for it.

    Returns:
        The first TOP of them. A song's "song" is SoulSync's id for it, which is its id in Navidrome, where
        the page gets a clip of it from, or None if SoulSync gave none; its "album" is a name, or None; its
        "picture" is the number of its cover, or None.
    """
    tracks = []
    for item in map(_dict, _list(items)[:TOP]):
        album, song = item.get("album"), item.get("id")
        # An album comes as its name, or from some sources as a dict which has one.
        if isinstance(album, dict):
            album = album.get("name")
        tracks.append({"name": item.get("name"), "artist": item.get("artist"), "plays": item.get(plays),
                       "album": album if isinstance(album, str) else None,
                       "song": song if isinstance(song, str) and song else None,
                       "picture": pictures.number(item.get("image_url"))})
    return tracks


def _top_genre(window: Dict) -> Optional[Dict]:
    """The genre most of the plays were in, as {"name", "percentage"}, or None if there is none."""
    genres = [genre for genre in map(_dict, _list(window.get("genres")))
              if genre.get("genre") and isinstance(genre.get("percentage"), (int, float))]
    if not genres:
        return None
    top = max(genres, key=lambda genre: genre["percentage"])
    return {"name": top["genre"], "percentage": top["percentage"]}


def _busiest_day(day) -> Optional[Dict]:
    day = _dict(day)
    return {"date": day["date"], "plays": day.get("plays")} if day.get("date") else None


def _hour(hour) -> Optional[int]:
    return hour if isinstance(hour, int) and not isinstance(hour, bool) and 0 <= hour <= 23 else None


def _days(timeline, start: date, end: date, year: int, month: int) -> List[Dict]:
    """
    The days a month's Wrapped shows, from SoulSync's timeline.

    Args:
        timeline: SoulSync's timeline of the 30 days, an entry {"date", "plays"} for each day.
        start: The first day of the window the Wrapped covers.
        end: Its last day.
        year: The year of the month the Wrapped is for.
        month: The month, 1 to 12.

    Returns:
        {"date", "plays"} for each well-formed entry which is a day of that month and inside the window,
        oldest first. Made late, the window starts part-way into the month and runs on into the next, and
        the timeline can reach back before the month, so not all of its days are the month's.
    """
    days = []
    for entry in map(_dict, _list(timeline)):
        day, plays = _date(entry.get("date")), entry.get("plays")
        if day is None or not _whole(plays) or plays < 0:
            continue
        if start <= day <= end and (day.year, day.month) == (year, month):
            days.append({"date": day.isoformat(), "plays": plays})
    return sorted(days, key=lambda entry: entry["date"])


def _busiest_of(days: List[Dict]) -> Optional[Dict]:
    """
    The busiest of a month's days.

    Args:
        days: As _days gives them.

    Returns:
        The first with the most plays, so the earliest of a tie, as {"date", "plays"} - or None if none has any.
    """
    busiest = max(days, key=lambda day: day["plays"], default=None)
    return {"date": busiest["date"], "plays": busiest["plays"]} if busiest and busiest["plays"] > 0 else None


def _hours(clock) -> Optional[List[int]]:
    """
    The plays at each hour of the day, over the whole week.

    Args:
        clock: SoulSync's clock, whose grid has a row of 24 hours for each of the 7 days of the week.

    Returns:
        The 24 totals, midnight first - or None if the grid isn't 7 rows of 24 whole numbers of plays.
    """
    grid = _dict(clock).get("grid")
    if not (isinstance(grid, list) and len(grid) == 7):
        return None
    for row in grid:
        if not (isinstance(row, list) and len(row) == 24 and all(_whole(cell) and cell >= 0 for cell in row)):
            return None
    return [sum(row[hour] for row in grid) for hour in range(24)]


def _tallest(hours) -> Optional[int]:
    """The hour with the most plays, the earliest of a tie, or None if no hour has any (or there are none)."""
    if not hours or max(hours) <= 0:
        return None
    return hours.index(max(hours))


def _months_before(months, now: datetime) -> List[Dict]:
    """
    The year's months which are over by now, oldest first, as the story shows them.

    SoulSync's year runs to the day it is read, so made on the 1st it holds the hour or so of the
    month just begun, and it lists them newest first. A month is placed by its "month", e.g.
    "2026-11": one without a month that can be read can't be placed, so it is left out.
    """
    current = f"{now.year}-{now.month:02d}"
    kept = [month for month in map(_dict, _list(months))
            if isinstance(month.get("month"), str) and _MONTH.fullmatch(month["month"])
            and 1 <= int(month["month"][5:]) <= 12 and month["month"] < current]
    return [{"label": month.get("label"), "minutes": month.get("minutes"), "top_artist": month.get("top_artist")}
            for month in sorted(kept, key=lambda month: month["month"])]


def _ended_by(end, now: datetime):
    """The year's last day, no later than the last day of the month before now's. Anything not a date is kept as it is."""
    last = _last_of_previous_month(now)
    try:
        return last.isoformat() if date.fromisoformat(end) > last else end
    except (TypeError, ValueError):
        return end


def make_with_pictures(snapshot, kind: str, now: datetime,
                       fetch: Optional[Callable[[str], Optional[Tuple[bytes, str]]]] = None
                       ) -> Optional[Tuple[Dict, List[Tuple[bytes, str]]]]:
    """
    Makes a Wrapped, and the pictures it shows, from the listening snapshot.

    Args:
        snapshot: The listening Snapshot.
        kind: "year" or "month".
        now: The local time it is made, which names the month or year it is for and, for a month,
            the 30 days it covers.
        fetch: Gets a picture the snapshot hasn't got, as SoulSync's picture does: given its address as the
            stats give it, it returns (bytes, content type), or None if it can't. It is asked for each address
            once, and what it returns is checked as the snapshot's pictures are. The snapshot has only the
            artists' pictures, so this is how the songs' and albums' covers get in. None to use only the
            snapshot's pictures.

    Returns:
        The Wrapped (see make) and its pictures, each as (bytes, content type), numbered as the
        Wrapped's "picture" says: the artists' first, then the songs', the albums' and, for a year, the
        discoveries', as each is first wanted. None if the period had no plays.

    Raises:
        ValueError: If the kind isn't "year" or "month".
    """
    if kind not in ("year", "month"):
        raise ValueError(f"A Wrapped is of a year or a month, not '{kind}'.")
    pictures = _Pictures(snapshot.pictures, fetch)
    if kind == "year":
        year = _dict(snapshot.year)
        totals = _dict(year.get("totals"))
        if not totals.get("plays"):
            return None
        window = _dict(snapshot.windows.get("12m"))
        period = _dict(year.get("period"))
        hours = _hours(window.get("clock"))
        # As for a month, the hour with the most plays over the week, so that it is the tallest of the hour bars:
        # "Your Year"'s own top hour is for when there is no grid.
        peak_hour = _tallest(hours) if hours is not None else _hour(_dict(year.get("top_hour")).get("hour"))
        wrapped = {
            "key": year_key(now), "kind": kind, "made": now.isoformat(timespec="seconds"),
            "period": {"start": period.get("start"), "end": _ended_by(period.get("end"), now)},
            # SoulSync's totals run to the day it was read, so they hold the plays of the month just begun
            # too: an hour or so of a year's, and there's nothing to take them away by.
            "minutes": totals.get("minutes"), "plays": totals.get("plays"), "artists": totals.get("artists"),
            "albums": totals.get("albums"), "tracks": totals.get("tracks"),
            "active_days": totals.get("active_days"),
            "top_artists": _artists(year.get("top_artists"), "plays", pictures),
            "top_tracks": _tracks(year.get("top_tracks"), "plays", pictures),
            "top_albums": _with_artist(year.get("top_albums"), "plays", pictures),
            "top_genre": _top_genre(window), "time_of_day": time_of_day(peak_hour), "peak_hour": peak_hour,
            "longest_streak": _dict(window.get("rhythm")).get("longest_streak"),
            "busiest_day": _busiest_day(year.get("peak_day")),
            "months": _months_before(year.get("months"), now),
            "discoveries": _artists(year.get("discoveries"), "plays", pictures),
        }
        # Left out, not empty, when SoulSync gave nothing to make it from: the page copes with a Wrapped without it.
        if hours is not None:
            wrapped["hours"] = hours
        return wrapped, pictures.saved

    window = _dict(snapshot.windows.get("30d"))
    overview = _dict(window.get("overview"))
    if not overview.get("total_plays"):
        return None
    rhythm = _dict(window.get("rhythm"))
    clock = _dict(window.get("clock"))
    hours = _hours(clock)
    # The hour with the most plays over the whole week, so that it is the tallest of the hour bars. SoulSync's own
    # peak is the busiest hour of a single weekday, which can be hours away from it: it is for when there is no grid.
    peak_hour = _tallest(hours) if hours is not None else _hour(_dict(clock.get("peak")).get("hour"))
    start, end = (now - timedelta(days=MONTH_DAYS)).date(), now.date() - timedelta(days=1)
    last = _last_of_previous_month(now)
    days = _days(window.get("timeline"), start, end, last.year, last.month)
    wrapped = {
        "key": month_key(now), "kind": kind, "made": now.isoformat(timespec="seconds"),
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "minutes": round((overview.get("total_time_ms") or 0) / 60000), "plays": overview.get("total_plays"),
        "artists": overview.get("unique_artists"), "albums": overview.get("unique_albums"),
        "tracks": overview.get("unique_tracks"), "active_days": rhythm.get("active_days"),
        "top_artists": _artists(window.get("top_artists"), "play_count", pictures),
        "top_tracks": _tracks(window.get("top_tracks"), "play_count", pictures),
        "top_albums": _with_artist(window.get("top_albums"), "play_count", pictures),
        "top_genre": _top_genre(window), "time_of_day": time_of_day(peak_hour), "peak_hour": peak_hour,
        "longest_streak": rhythm.get("longest_streak"),
        # One of the days kept, so that the calendar and Nova name the same day: made late, SoulSync's own
        # busiest day of the window can be one in the next month.
        "busiest_day": _busiest_of(days) if days else _busiest_day(rhythm.get("busiest_day")),
    }
    # Left out, not empty, when SoulSync gave nothing to make them from: the page copes with a Wrapped without them.
    if days:
        wrapped["days"] = days
    if hours is not None:
        wrapped["hours"] = hours
    return wrapped, pictures.saved


def make(snapshot, kind: str, now: datetime) -> Optional[Dict]:
    """
    Makes a Wrapped from the listening snapshot.

    Args:
        snapshot: The listening Snapshot.
        kind: "year" or "month".
        now: The local time it is made - see make_with_pictures.

    Returns:
        The Wrapped as a dict of what the story shows: key ("2026" or "2026-11", the year or
        month it covers), kind, made, period (start and end dates), minutes, plays, artists,
        albums, tracks, active_days, top_artists (name, plays, and picture - the number of its
        saved picture, or None), top_tracks (name, artist, plays, album, song - the song's id in
        Navidrome, or None - and picture, the number of its cover, or None), top_albums (name, artist,
        plays, picture), top_genre (name, percentage), time_of_day, peak_hour, longest_streak and
        busiest_day (date, plays). It fetches nothing, so only the pictures the snapshot has are in it:
        for the covers of songs and albums, see make_with_pictures.
        A year's has months (label, minutes, top_artist), the ones over by now, oldest first, and
        discoveries as top_artists is, too.
        Both have hours, 24 counts of plays, one for each hour of the day, midnight first, over the whole
        week of the window (a month's 30 days, a year's 12 months): left out if SoulSync gave nothing to
        make it from. Their peak_hour is the tallest of the hours (the earliest of a tie), so that it is
        what the page shows; without hours it is SoulSync's own: a month's busiest hour of a single
        weekday, a year's top hour.
        A month's has days (date, plays), its own days inside its window, oldest first, left out likewise,
        and its busiest_day is the busiest of them; without days it is SoulSync's own.
        None if the period had no plays.
    """
    made = make_with_pictures(snapshot, kind, now)
    return made[0] if made else None


def _sort_key(key: str) -> Tuple[int, int]:
    """Orders keys by when they cover: a year after all its months, so, newest first, before them."""
    return int(key[:4]), int(key[5:]) if len(key) > 4 else 13


class WrappedStore:
    """The saved Wrappeds, as a file for each and one for each of its pictures, in one folder."""

    def __init__(self, folder: str):
        """
        Args:
            folder: Where they are kept, e.g. wrapped inside Nova's data folder. Made when the first is saved.
        """
        self._folder = folder
        self._lock = threading.Lock()

    def _path(self, key: str) -> str:
        return os.path.join(self._folder, f"{key}.json")

    def _picture_names(self, key: str) -> List[Tuple[int, str]]:
        """Each saved picture file's number and name for a key, one for each file - two can share a number."""
        found = []
        try:
            names = os.listdir(self._folder)
        except OSError:
            return found
        for name in names:
            matched = re.fullmatch(re.escape(key) + r"-([0-9]+)\.(jpg|png|webp)", name)
            if matched:
                found.append((int(matched[1]), name))
        return found

    def _picture_files(self, key: str) -> Dict[int, str]:
        """Each saved picture's number and file name for a key."""
        return dict(self._picture_names(key))

    def save(self, wrapped: Dict, pictures: List[Tuple[bytes, str]]):
        """
        Saves a Wrapped with its pictures, each file atomically, and so that the Wrapped itself
        - which is what makes it count as there - is written last. Replaces one with the same key.
        Then forgets the monthly ones beyond the newest KEEP_MONTHS, with their pictures.

        Args:
            wrapped: As make gives it.
            pictures: Its pictures in order, each as (bytes, content type): the one numbered n is
                saved as <key>-<n>.jpg, png or webp.

        Raises:
            ValueError: If the key isn't one, or a picture is of a type which isn't kept.
            OSError: If it couldn't be written.
        """
        key = wrapped.get("key")
        if not valid_key(key):
            raise ValueError("A Wrapped needs a key like 2026 or 2026-11.")
        extensions = []
        for _, content_type in pictures:
            extension = PICTURE_EXTENSIONS.get(str(content_type).split(";")[0].strip().lower())
            if extension is None:
                raise ValueError(f"A picture of type {content_type} can't be kept.")
            extensions.append(extension)
        with self._lock:
            storage.private_folder(self._folder)
            for number, ((data, _), extension) in enumerate(zip(pictures, extensions)):
                self._write(os.path.join(self._folder, f"{key}-{number}.{extension}"), data)
            # Any left from one which this replaces, with its own pictures.
            wanted = {f"{key}-{number}.{extension}" for number, extension in enumerate(extensions)}
            for name in self._picture_files(key).values():
                if name not in wanted:
                    self._remove(os.path.join(self._folder, name))
            storage.save_json(self._path(key), wrapped)
            self._prune()

    def load(self, key) -> Optional[Dict]:
        """A saved Wrapped, or None if there isn't one by that key - or it can't be read, or isn't a key."""
        if not valid_key(key):
            return None
        try:
            return _dict(storage.load_json(self._path(key), None)) or None
        except (OSError, ValueError):
            return None

    def mark_told(self, key):
        """
        Notes that the phone was told of a Wrapped: its "told" becomes true, the rest and its pictures
        as they were, written atomically. Nothing is done for one which isn't there.
        """
        with self._lock:
            wrapped = self.load(key)
            if wrapped is not None:
                storage.save_json(self._path(key), {**wrapped, "told": True})

    def keys(self) -> List[str]:
        """The keys of the Wrappeds which can be read, newest first: a year before its months."""
        try:
            names = os.listdir(self._folder)
        except OSError:
            return []
        keys = [name[:-5] for name in names if name.endswith(".json") and valid_key(name[:-5])]
        return [key for key in sorted(keys, key=_sort_key, reverse=True) if self.load(key) is not None]

    def picture(self, key, number) -> Optional[Tuple[bytes, str]]:
        """
        A saved Wrapped's picture.

        Args:
            key: The Wrapped's.
            number: Its place in the Wrapped's "picture", from 0.

        Returns:
            The bytes and the content type, or None if there is none.
        """
        if not valid_key(key) or isinstance(number, bool) or not isinstance(number, int) or number < 0:
            return None
        name = self._picture_files(key).get(number)
        if name is None:
            return None
        try:
            return self._read(name)
        except OSError:
            return None

    def pictures_of(self, key) -> List[Tuple[bytes, str]]:
        """
        Every picture a saved Wrapped has, in the order of their numbers, as save takes them. Save numbers them 0, 1,
        2 and so on, so the nth is the one numbered n, and saving these again with more after them numbers the new
        ones on.

        Args:
            key: The Wrapped's.

        Returns:
            Each as (bytes, content type): none for a key which isn't one, or a Wrapped without any.

        Raises:
            OSError: If one couldn't be read, or they aren't numbered 0, 1, 2 and so on, each once: one is missing,
                or two share a number. None is left out, nor chosen between, as saving the rest again would number
                them afresh and so give the entries which point at them other pictures.
        """
        if not valid_key(key):
            return []
        names = self._picture_names(key)
        if sorted(number for number, _ in names) != list(range(len(names))):
            raise OSError(f"The pictures of the Wrapped {key} aren't numbered 0, 1, 2 and so on, each once")
        files = dict(names)
        return [self._read(files[number]) for number in sorted(files)]

    def _read(self, name: str) -> Tuple[bytes, str]:
        """A picture file's bytes and content type. Raises OSError if it can't be read."""
        with open(os.path.join(self._folder, name), "rb") as file:
            return file.read(), _EXTENSION_TYPES[name.rsplit(".", 1)[1]]

    def _prune(self):
        """Forgets the monthly Wrappeds past the newest KEEP_MONTHS. Under the lock."""
        try:
            names = os.listdir(self._folder)
        except OSError:
            return
        months = sorted((name[:-5] for name in names if name.endswith(".json") and valid_key(name[:-5])
                         and len(name) == len("2026-11.json")), key=_sort_key, reverse=True)
        for key in months[KEEP_MONTHS:]:
            for name in self._picture_files(key).values():
                self._remove(os.path.join(self._folder, name))
            self._remove(self._path(key))

    @staticmethod
    def _remove(path: str):
        try:
            os.remove(path)
        except OSError:
            logger.warning(f"Couldn't remove {os.path.basename(path)} from the Wrapped folder")

    @staticmethod
    def _write(path: str, data: bytes):
        """Writes bytes to a file atomically, readable by this user only - as storage.save_text does text."""
        handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".picture-", suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise


def _text(value) -> Optional[str]:
    """The value if it is a string which isn't empty, else None."""
    return value if isinstance(value, str) and value else None


def _needs_filling(wrapped: Optional[Dict]) -> bool:
    """
    Whether a saved Wrapped is yet to be filled in. It isn't once it has been. It is if it was made before songs had
    ids - a top song has no "song" at all, where one made since has None for a song SoulSync gave no id for - or if a
    top song or album has no cover: None in one made since, whose cover couldn't be fetched, and missing in one made
    before there were covers.
    """
    wrapped = _dict(wrapped)
    if wrapped.get("filled"):
        return False
    songs = [_dict(song) for song in _list(wrapped.get("top_tracks"))]
    albums = [_dict(album) for album in _list(wrapped.get("top_albums"))]
    lacks_a_song = any("song" not in song for song in songs)
    return lacks_a_song or any(not _whole(entry.get("picture")) for entry in songs + albums)


def _best(copies, song_id: Optional[str] = None, album: Optional[str] = None) -> Dict:
    """
    The copy of a song to use of those Navidrome has. A Wrapped which knows which release its song is of - by the id
    it keeps, or else its album - gets that one, so that the cover and album it is given are of the release it
    plays and not a single's or a compilation's: the copy with the id, whatever it is marked as, else the copies on
    the album, from which one is chosen as follows. A Wrapped which knows neither, as an old one doesn't, gets the
    first copy which isn't a clean version - an explicit one, or one not marked either way - before any clean one,
    as the user would rather hear it.

    Args:
        copies: Navidrome's copies of the song, as find_songs gives them.
        song_id: The id the Wrapped keeps for the song, if it has one.
        album: The album the Wrapped keeps for the song, if it has one.

    Returns:
        The copy, or {} if there are none.
    """
    copies = [copy for copy in _list(copies) if isinstance(copy, dict)]
    same = next((copy for copy in copies if song_id and copy.get("id") == song_id), None)
    if same is not None:
        return same
    if album:
        copies = [copy for copy in copies if normalise(_text(copy.get("album")) or "") == normalise(album)] or copies
    return next((copy for copy in copies if not is_clean(copy)), copies[0] if copies else {})


def _filled_song(song: Dict, library: NavidromeLibrary, pictures: _Pictures) -> Dict:
    """
    A top song with the id, album and cover it lacks found in Navidrome, by its title and artist. What it has is kept,
    and the copy found is the one of the release it has: see _best.

    Args:
        song: The song as the Wrapped has it.
        library: Navidrome's library to look in.
        pictures: The Wrapped's pictures, in which the cover found is numbered.

    Returns:
        The song with "album", "song" and "picture", each None if it hadn't it and Navidrome hasn't it either.
        Navidrome isn't asked for a song which has all three.

    Raises:
        requests.RequestException: If Navidrome couldn't be reached.
        NavidromeError: If it answered with an error.
    """
    song_id, album, picture = _text(song.get("song")), _text(song.get("album")), song.get("picture")
    found: Dict = {}
    # Only a song which lacks something is looked for, and only if it has a title to look for it by.
    if not (song_id and album and _whole(picture)) and _text(song.get("name")):
        found = _best(library.find_songs(song["name"], _text(song.get("artist"))), song_id, album)
    return {**song, "album": album or _text(found.get("album")), "song": song_id or _text(found.get("id")),
            "picture": picture if _whole(picture) else pictures.number(found.get("coverArt"))}


def _filled_album(album: Dict, library: NavidromeLibrary, pictures: _Pictures) -> Dict:
    """
    A top album with the cover it lacks found in Navidrome, by its name and artist: the cover of the first of its
    tracks which isn't a clean version and has one - an explicit edition's, or one not marked either way, as the
    user would rather have it - else of the first which has one.

    Args:
        album: The album as the Wrapped has it.
        library: Navidrome's library to look in.
        pictures: The Wrapped's pictures, in which the cover found is numbered.

    Returns:
        The album with its "picture", which is None if it hadn't one and Navidrome hasn't one either. Navidrome
        isn't asked for an album which has one.

    Raises:
        requests.RequestException: If Navidrome couldn't be reached.
        NavidromeError: If it answered with an error.
    """
    if _whole(album.get("picture")):
        return album
    art = None
    if _text(album.get("name")):
        tracks = library.find_album_tracks(album["name"], _text(album.get("artist")))
        # Each track has its album's cover, or its own. A clean edition's is the last resort: it is taken only if
        # every track with a cover is clean.
        covered = [track for track in map(_dict, _list(tracks)) if _text(track.get("coverArt"))]
        chosen = next((track for track in covered if not is_clean(track)), covered[0] if covered else None)
        art = _text(chosen.get("coverArt")) if chosen else None
    return {**album, "picture": pictures.number(art)}


def fill_in(store: WrappedStore, key: str, library: NavidromeLibrary) -> bool:
    """
    Fills in the songs and covers of a saved Wrapped from Navidrome, once: one made before songs had ids, or whose
    covers couldn't be fetched as it was made. Each top song is looked for by its title and artist, and each top
    album by its name and artist, and gains what it lacks of its id, album and cover (see _filled_song and
    _filled_album). What it has is kept: the ids SoulSync gave, the covers it had and every figure, "told" too. The
    new pictures are numbered after the saved ones and saved with them. It is marked "filled" after this one
    attempt, whether or not everything was found, so that Navidrome is asked about a Wrapped once. If Navidrome
    fails part-way nothing is saved or marked, and it is tried again.

    Args:
        store: The saved Wrappeds.
        key: The Wrapped's.
        library: Navidrome's library to look in.

    Returns:
        Whether it was filled in and saved. False, with Navidrome not asked, for a Wrapped which isn't saved, has
        been filled in, or has every top song's id and every song's and album's cover.

    Raises:
        requests.RequestException: If Navidrome couldn't be reached.
        NavidromeError: If it answered with an error.
        ValueError: If its answer couldn't be read.
        OSError: If the Wrapped's pictures couldn't be read or aren't numbered 0, 1, 2 and so on, each once (see
            WrappedStore.pictures_of), or it couldn't be saved. It is left as it was, and Navidrome isn't asked.
    """
    wrapped = store.load(key)
    if wrapped is None or not _needs_filling(wrapped):
        return False
    saved = store.pictures_of(key)
    # The covers are numbered by Navidrome's id for each, as a Wrapped made is by SoulSync's address: one which several
    # songs and albums share is fetched and kept once.
    pictures = _Pictures({}, lambda art_id: library.cover_art(art_id, COVER_SIZE), saved)
    filled = dict(wrapped)
    # The songs before the albums, as a Wrapped made now numbers them.
    for name, fill in (("top_tracks", _filled_song), ("top_albums", _filled_album)):
        if isinstance(wrapped.get(name), list):
            filled[name] = [fill(entry, library, pictures) if isinstance(entry, dict) else entry
                            for entry in wrapped[name]]
    store.save({**filled, "filled": True}, pictures.saved)
    logger.info(f"Filled in the Wrapped {key}, finding {_many(len(pictures.saved) - len(saved), 'picture')}")
    return True


class WrappedWatcher:
    """
    Looks once an hour, and once as it starts, at whether a Wrapped is due: the month just ended's,
    and in the month the user chose, the year's. A due one which isn't in the store is made, with
    the covers it shows fetched through SoulSync, saved and the phone told. Each is made once, in
    the month it is due in - a look later in the month, after Nova was off at midnight, still makes
    it - and a month which went by without one is not made after. Whether the phone has been told
    is kept in the saved Wrapped, so a restart neither loses a notification which waited or was
    refused nor sends one twice. A saved one which is without its songs' ids or covers - from
    before there were any, or whose covers couldn't be fetched - is filled in once from Navidrome
    (see fill_in), at the end of a look, as soon as Navidrome can be asked.
    """

    def __init__(self, listening, store: WrappedStore, ntfy, settings: Callable[[], Dict],
                 clock: Callable[[], float] = time.time,
                 soulsync: Optional[Callable[[], Optional[SoulSync]]] = None,
                 library: Optional[Callable[[], Optional[NavidromeLibrary]]] = None,
                 page_url: Optional[Callable[[], str]] = None):
        """
        Args:
            listening: Gives the snapshot to make from: its require() raises ListeningUnavailable
                until SoulSync has been read, when the look is tried again an hour later.
            store: Where they are kept.
            ntfy: Tells the phone - its phone topic, quiet() for the user's night and
                send(topic, message, title, click=) - or None with no ntfy, when the Wrapped is made
                and nobody told.
            settings: Gives the wrapped section of the settings as they are now, read at each look
                so that a change on the settings page is used straight away: enabled, monthly,
                yearly_month, and link where page_url isn't given.
            clock: Gives the current epoch time, only replaced by the tests.
            soulsync: Gives SoulSync as it is set up now, or None if it isn't, asked once at each look which
                makes a Wrapped: the covers of its songs and albums, which the snapshot hasn't got, are fetched
                through it. None, or one which gives None, makes it without them.
            library: Gives Navidrome's library as it is set up now, or None if it isn't, for finding the songs
                and covers of a Wrapped which was made without them.
            page_url: Gives the settings page's address as it is now, for the notification's link, or ""
                when it isn't known - the brain's, which is worked out where none is set (see
                page_address.py). None takes the settings' link.
        """
        self._listening = listening
        self._store = store
        self._ntfy = ntfy
        self._settings = settings
        self._clock = clock
        self._soulsync = soulsync
        self._library = library
        self._page_url = page_url
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        """Starts the daemon thread, which looks at once and then every LOOK_EVERY seconds."""
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="wrapped")
        self._thread.start()

    def stop(self):
        """Stops the thread, waiting briefly for a look already under way to end."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self):
        while not self._stopping.is_set():
            try:
                self.look()
            except Exception:
                logger.exception("Looking for a Wrapped to make failed, will try again")
            self._stopping.wait(LOOK_EVERY)

    def look(self):
        """
        One look: makes whichever Wrapped is due and not yet made, then tells the phone of each of this
        month's which it hasn't been told of - which isn't done at night, so one made just after
        midnight waits for the first look outside quiet hours. Last, any saved one which needs it is
        filled in from Navidrome.
        """
        # The local time as the system's zone has it - the 1st is the user's, not UTC's.
        now = datetime.fromtimestamp(self._clock())
        settings = _dict(self._settings())
        if settings.get("enabled", True) is False:
            return
        if now.day == 1 and (now.hour, now.minute) < FIRST_LOOK:
            return
        wanted = []
        if settings.get("monthly", True) is not False:
            wanted.append(("month", month_key(now)))
        if self._yearly_month(settings) == now.month:
            wanted.append(("year", year_key(now)))
        self._make([(kind, key) for kind, key in wanted if self._store.load(key) is None], now)
        # Only this month's: one from an earlier month which was never told of is stale news.
        for _, key in wanted:
            wrapped = self._store.load(key)
            # Only a Wrapped which says it wasn't told of: one with no note was made before there was one.
            if wrapped is not None and wrapped.get("told") is False:
                try:
                    self._tell(key, settings)
                except Exception:
                    logger.exception(f"Telling the phone of the Wrapped {key} failed, will try again")
        self._fill_in()

    def _fill_in(self):
        """
        Fills in each saved Wrapped which needs it, whichever month it is for: Navidrome's library, as it is set up
        now, is made once for the look and only if one needs it. One which can't be filled in now, as Navidrome
        can't be asked, is left as it was for the next look.
        """
        if self._library is None:
            return
        due = [key for key in self._store.keys() if _needs_filling(self._store.load(key))]
        library = self._library() if due else None
        if library is None:
            return
        for key in due:
            try:
                fill_in(self._store, key, library)
            except Exception as error:
                # Its kind only: Navidrome's own errors can hold the address asked, with the token in it, and any
                # other can hold the name of what was being looked for.
                logger.warning(f"Couldn't fill in the Wrapped {key} yet ({type(error).__name__})")

    def _make(self, due: List[Tuple[str, str]], now: datetime):
        """Makes and saves each Wrapped in due, as not yet told of. One not made is tried again at the next look."""
        if not due:
            return
        try:
            snapshot = self._listening.require()
        except ListeningUnavailable:
            # Not why: that can be SoulSync's own words, and those are never logged.
            logger.info("No Wrapped made yet, listening isn't available")
            return
        # Made now or made late, the numbers must hold the whole month: Listening keeps its last good snapshot
        # however old, so this is the watcher's to check. Tried again at the next look.
        ready = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + SNAPSHOT_READY_AFTER
        if snapshot.at is None or datetime.fromtimestamp(snapshot.at) < ready:
            logger.info("No Wrapped made yet, the listening stats are from before the month's last rebuild")
            return
        # SoulSync as it is set up now, made once for the look however many are due: the covers of the songs and
        # albums, which the snapshot hasn't got, are fetched through it as each Wrapped is made and kept with it.
        client = self._soulsync() if self._soulsync is not None else None
        fetch = client.picture if client is not None else None
        for kind, key in due:
            try:
                made = make_with_pictures(snapshot, kind, now, fetch)
                if made is None:
                    logger.info(f"No Wrapped for {key}: there were no plays")
                    continue
                wrapped, pictures = made
                self._store.save({**wrapped, "told": False}, pictures)
                logger.info(f"Made the {kind}'s Wrapped {key}")
            except Exception:
                logger.exception(f"Making the Wrapped {key} failed, will try again")

    @staticmethod
    def _yearly_month(settings: Dict) -> Optional[int]:
        month = settings.get("yearly_month", 12)
        return month if isinstance(month, int) and not isinstance(month, bool) else None

    @staticmethod
    def _message(key: str) -> str:
        what = MONTH_NAMES[int(key[5:]) - 1] if len(key) > 4 and 1 <= int(key[5:]) <= 12 else key[:4]
        return f"Your {what} Wrapped is ready."

    def _tell(self, key: str, settings: Dict):
        """
        Tells the phone a Wrapped is ready, and notes in the store that it has been, so that it is told
        once, whatever restarts. Left for the next look if there is nowhere to tell, it is night, or ntfy
        doesn't take it.
        """
        # Read once, so a topic cleared on the settings page meanwhile is never sent to as "".
        phone = getattr(self._ntfy, "phone", "") if self._ntfy else ""
        if not phone:
            # With no ntfy, or no topic for the phone, there's nowhere to say it: a topic set later
            # in the month is told then.
            logger.info(f"The Wrapped {key} is ready, with no phone topic to tell")
            return
        if self._ntfy.quiet():
            logger.info(f"The Wrapped {key} is ready, and will be told of once it isn't night")
            return
        link = self._page_url() if self._page_url is not None else settings.get("link")
        link = link.strip().rstrip("/") if isinstance(link, str) else ""
        click = f"{link}/wrapped?key={key}" if link else ""
        if self._ntfy.send(phone, self._message(key), title="Wrapped", click=click):
            self._store.mark_told(key)


def _name(key: str) -> str:
    """A Wrapped's key as it is said: "2026", or "November 2026" for "2026-11"."""
    month = int(key[5:]) if len(key) > 4 else 0
    return f"{MONTH_NAMES[month - 1]} {key[:4]}" if 1 <= month <= 12 else key


def describe(store: WrappedStore, which=None) -> Dict:
    """
    Says what a saved Wrapped holds, for Claude to read a short version of it out from.

    Args:
        store: The saved Wrappeds.
        which: "year" for the newest yearly one, "month" for the newest monthly one, a key such
            as "2026" or "2026-10", or None for the newest of all. Claude can give anything.

    Returns:
        {"success": True, "message": the facts}, or {"success": False, "message": a sentence to
        say} if there's no such Wrapped - or none at all yet - or which isn't one of those.
    """
    keys = store.keys()
    if not keys:
        return {"success": False, "message": NONE_YET}
    if which is None or which == "":
        key = keys[0]
    elif which in ("year", "month"):
        found = [key for key in keys if (len(key) == 4) == (which == "year")]
        if not found:
            return {"success": False, "message": NO_YEAR_YET if which == "year" else NO_MONTH_YET}
        key = found[0]
    elif valid_key(which):
        key = which
    else:
        return {"success": False, "message": NOT_A_WHICH}
    wrapped = store.load(key)
    if wrapped is None:
        return {"success": False, "message": f"There's no Wrapped for {_name(key)}."}
    return {"success": True, "message": " ".join(_facts(wrapped, key))}


def _facts(wrapped: Dict, key: str) -> List[str]:
    """Each fact of a Wrapped as a sentence, each only if the Wrapped has it."""
    period = _period(_dict(wrapped.get("period")))
    said = [f"Your {_name(key)} Wrapped" + (f", for {period}." if period else ".")]
    minutes, plays = wrapped.get("minutes"), wrapped.get("plays")
    if _number(minutes):
        said.append(f"You listened for {_minutes(round(minutes))}" + (f", in {_many(plays, 'play')}." if _whole(plays) else "."))
    artists = _named(wrapped.get("top_artists"))
    if artists:
        said.append(f"Top artist: {_with_plays(artists[0])}.")
        if len(artists) > 1:
            said.append(f"After them: {_listed([artist['name'] for artist in artists[1:]])}.")
    for what, entries in (("song", wrapped.get("top_tracks")), ("album", wrapped.get("top_albums"))):
        top = _named(entries)
        if top:
            said.append(f"Top {what}: {_with_plays(top[0], by=True)}.")
    listener, hour = wrapped.get("time_of_day"), _hour(wrapped.get("peak_hour"))
    if isinstance(listener, str) and hour is not None:
        said.append(f"You're {listener}: you listen most around {_hour_said(hour)}.")
    genre = _dict(wrapped.get("top_genre"))
    if isinstance(genre.get("name"), str) and _number(genre.get("percentage")):
        said.append(f"Top genre: {genre['name']}, {round(genre['percentage'])}% of your plays.")
    streak = wrapped.get("longest_streak")
    if _whole(streak) and streak > 0:
        said.append(f"Longest streak: {_many(streak, 'day')} in a row.")
    busiest = _dict(wrapped.get("busiest_day"))
    day = _date(busiest.get("date"))
    if day is not None and _whole(busiest.get("plays")):
        said.append(f"Busiest day: {DAY_NAMES[day.weekday()]} {day.day} {MONTH_NAMES[day.month - 1]}, "
                    f"with {_many(busiest['plays'], 'play')}.")
    found = _named(wrapped.get("discoveries"))
    if found:
        said.append(f"Artists you found this year: {_listed([artist['name'] for artist in found])}.")
    counts = [_many(wrapped[what], what[:-1]) for what in ("artists", "albums", "tracks") if _whole(wrapped.get(what))]
    if counts:
        said.append(f"In all: {_listed(counts)}.")
    return said


def _period(period: Dict) -> Optional[str]:
    """A Wrapped's dates as they are said: "1 November to 30 November 2026", the year only once if it's the same."""
    start, end = _date(period.get("start")), _date(period.get("end"))
    if start is None or end is None:
        return None
    first = f"{start.day} {MONTH_NAMES[start.month - 1]}" + (f" {start.year}" if start.year != end.year else "")
    return f"{first} to {end.day} {MONTH_NAMES[end.month - 1]} {end.year}"


def _minutes(minutes: int) -> str:
    """Minutes as said in a Wrapped: "95 minutes", or from two hours "12,400 minutes, about 207 hours"."""
    said = _many(minutes, "minute")
    return said if minutes <= MINUTES_ALONE else f"{said}, about {_many(round(minutes / 60), 'hour')}"


def _named(entries) -> List[Dict]:
    """The entries of a Wrapped's list which have a name."""
    return [entry for entry in map(_dict, _list(entries)) if isinstance(entry.get("name"), str) and entry["name"]]


def _with_plays(entry: Dict, by: bool = False) -> str:
    """An artist, song or album as said: "Song A by Artist One, with 40 plays", each part only if it's there."""
    artist = entry.get("artist")
    said = entry["name"] + (f" by {artist}" if by and isinstance(artist, str) and artist else "")
    return said + (f", with {_many(entry['plays'], 'play')}" if _whole(entry.get("plays")) else "")


def _listed(things: List[str]) -> str:
    """Things as a list is said: "A", "A and B", "A, B and C"."""
    return things[0] if len(things) == 1 else ", ".join(things[:-1]) + " and " + things[-1]


def _many(number: int, what: str) -> str:
    """A number of something, with its thousands marked: "1 play", "12,400 minutes"."""
    return f"{number:,} {what}" + ("" if number == 1 else "s")


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _date(value) -> Optional[date]:
    """A day as the Wrapped has it, "2026-11-13", or None if it isn't one."""
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
