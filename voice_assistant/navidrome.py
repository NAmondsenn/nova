"""
Navidrome Module.

Plays music from a Navidrome server - your own music, on your own network - through
the assistant's own speaker.

Navidrome speaks the Subsonic API, which this uses to find what to play and to
fetch it. Each song is asked for as an MP3 - Navidrome converts anything else as it
goes - decoded by ffmpeg, and played through speaker.py like everything else the
assistant says. So pausing it while the assistant talks is instant and needs no
internet, where every Spotify command makes a round trip through Spotify's servers.
"""

import hashlib
import logging
import os
import queue
import random
import re
import secrets
import subprocess
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import quote

import numpy as np
import requests

from voice_assistant import network
from voice_assistant.music import means_liked_songs

# Logger setup
logger = logging.getLogger(__name__)

API_VERSION = "1.16.1"
CLIENT_NAME = "nova"
# The other apps music is heard in, in lower case: Feishin, and Navidrome's own page. Home Assistant, SoulSync and a home
# page ask Navidrome things all day and play nothing, so when they were last seen says nothing of where music was heard.
PLAYING_APPS = ("feishin", "navidromeui")

# Seconds to wait for Navidrome before giving up. It's on the local network, so
# anything slower than this means it's down.
REQUEST_TIMEOUT = 5
# Seconds Navidrome is given to say which songs are like one asked for, as the song waits on it:
# it answered in 0.15 to 0.44 s on his server (25 Dec), and the liked songs follow without it.
SIMILAR_TIMEOUT = 2

# Seconds of a song decoded ahead of what's playing - see Speaker.play_stream.
DECODE_AHEAD = 5.0

# "Previous" this far into a song starts it again, as on most players; sooner than
# this, it goes back to the one before.
RESTART_AFTER = 3.0

# How many of an artist's albums are read when playing the artist, and how many
# songs are queued at most, so a big library isn't read all at once.
MOST_ALBUMS = 10
MOST_SONGS = 200

# Songs in a row which wouldn't play before the queue is given up on, so a broken
# library on repeat can't spin through itself forever.
MOST_FAILURES = 3

# Subsonic's error code for a wrong username or password.
WRONG_LOGIN = 40

# Its error code for a user who isn't allowed to do what was asked - a scan, say,
# which only an admin may start.
NOT_AUTHORISED = 50

# Its error code for something it hasn't got - a song of an id it doesn't know.
DATA_NOT_FOUND = 70

# How many of the newest albums are asked for at a time to see which came in lately, and
# how many such pages at most: 4,000 albums, far more than arrive in a month. Past that,
# what's found is said to be "at least" what came.
NEWEST_ALBUMS = 200
NEWEST_PAGES = 20

# The fractional seconds of a time Navidrome writes - nine digits - which are dropped, as a
# second either way makes no difference to when an album came in.
FRACTION = re.compile(r"(\.\d+)")

# How many songs a playlist Nova makes is given in one request, so the request's address,
# which lists each song's id, stays well short of what a server or proxy in front of it takes.
PLAYLIST_SONGS_AT_ONCE = 100

# What Navidrome keeps as the comment of the one playlist Nova sends music to a phone in (see phone_music.py), and by
# which it is known: it is no playlist of the user's, so it is left out wherever his are listed, played or chosen among.
FOR_THE_PHONE = "Nova's own, for music she sends to a phone. She changes it each time."

# How big a cover is asked for, in pixels a side, for the settings page.
COVER_SIZE = 300

# A clip of a song, for the Wrapped story: this many seconds of it, as an MP3 of this many
# kbit/s at most, unless a clip is asked for at another rate. A clip's size follows from its
# length and rate - 720,000 bytes for 30 seconds at these - so that's where the stream is cut off.
CLIP_SECONDS = 30
CLIP_BITRATE = 192

# Seconds to wait for a whole song's file, fetched at once for listening to it: a
# 50 MB FLAC takes a few seconds on the local network, far more than REQUEST_TIMEOUT.
AUDIO_TIMEOUT = 120

# Words too common in playlist names to tell one from another on their own. Asked
# for "light songs" - Whisper's "liked songs" - "Car Songs" was played, on the
# strength of "songs" alone.
GENERIC_PLAYLIST_WORDS = {"songs", "song", "music", "playlist", "playlists", "mix", "tracks", "track",
                          "list", "my", "some", "tunes"}

# Asking for a playlist shuffled, which it always is - not a word of its name: "Shuffle high playlist" came to
# play_playlist as "Shuffle high", and played "Discovery Shuffle". See without_shuffle.
SHUFFLED = re.compile(r"\b(?:on\s+)?shuffl(?:e|ed|ing)\b", re.IGNORECASE)

# The versions of a song or album which aren't the one asked for unless they're named,
# and the ones which are only the same thing with the swearing taken out. Navidrome
# has no field for them, so they're read from the names - see version_of.
VERSIONS = ("clean", "edited", "radio edit", "censored", "live", "remix", "acoustic", "instrumental", "sped up",
            "slowed", "karaoke", "demo")
CLEAN_VERSIONS = ("clean", "edited", "radio edit", "censored")

# What may follow a clean version's word, in its part of a name, and leave it a clean
# version: "(Clean Album Version)", "(Clean Lyrics)", "(Clean Advance Copy)".
CLEAN_TAILS = ("album", "version", "edit", "edition", "lyrics", "advance copy")

# The words which start a credit, where one isn't bracketed: "Money In The Grave feat. Rick
# Ross". "with" isn't one here, as "Stay With Me" is a title of its own.
CREDIT_WORDS = ("feat", "ft", "featuring")

# Where a name says which version it is: a bracketed part, round or square, or what
# follows a spaced dash - a hyphen, an en dash or an em dash, as tags have each of
# them: "Gooba - Radio Edit", "Gooba \u2013 Radio Edit".
BRACKETED = re.compile(r"\(([^)]*)\)|\[([^\]]*)\]")
DASH = re.compile(" [-\u2013\u2014] ")


# Said for "play my liked songs" when there are none: stars are each Navidrome user's own, so a user
# made for Nova has none of yours.
NO_LIKED_SONGS = ("The Navidrome user I sign in as hasn't liked any songs. Like some as that user, "
                  "or have me sign in as you on the settings page, under Music.")


class NavidromeError(Exception):
    """Navidrome answered, but with an error - a wrong password, say."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


def normalise(name: str) -> str:
    """
    A name reduced to plain lowercase words, for comparing what was said with
    what's in the library: "Beyoncé - Halo (Live)!" -> "beyonce halo live".
    """
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    name = re.sub(r"\s+", " ", name).strip()
    return name[4:] if name.startswith("the ") else name


def likeness(found: str, wanted: str) -> int:
    """
    How well a name in the library matches one asked for: 3 for the same, 2 if
    every word asked for is in it, 1 if some are, 0 if none.
    """
    found, wanted = normalise(found), normalise(wanted)
    if not wanted:
        return 0
    if found == wanted:
        return 3
    found_words, wanted_words = set(found.split()), set(wanted.split())
    if wanted_words <= found_words:
        return 2
    return 1 if found_words & wanted_words else 0


def artist_likeness(found: str, wanted: str) -> int:
    """
    How well an artist matches one asked for, as likeness has it, with the word
    "and" taken out of both names. Claude says "Jay-Z and Kanye West" where the
    library has "JAY-Z & Kanye West", and "Florence and the Machine" for "Florence +
    the Machine" - and an "and" asked for which isn't there would leave a word
    unmatched, and the artist not theirs.

    Args:
        found: The artist in the library, or SoulSync's.
        wanted: The artist as asked for.

    Returns:
        As likeness: 3 for the same, 2 if every word asked for is there, 1 if some
        are, 0 if none.
    """
    def without_and(name: str) -> str:
        # A name which is only "and" is kept, so it can still be matched.
        return " ".join(word for word in normalise(name).split() if word != "and") or normalise(name)

    return likeness(without_and(found), without_and(wanted))


def split_by(query: str) -> Tuple[str, Optional[str]]:
    """'Gooba by 6ix9ine' -> ('Gooba', '6ix9ine'); a title alone has no artist."""
    parts = re.split(r"\s+by\s+", query.strip(), flags=re.IGNORECASE)
    if len(parts) >= 2 and parts[-1]:
        return " by ".join(parts[:-1]), parts[-1]
    return query.strip(), None


def distinctive(name: str) -> str:
    """
    A playlist name without the words almost every playlist name has - "Car Songs"
    -> "car" - so sharing only "songs" doesn't make two names a match.
    """
    return " ".join(word for word in normalise(name).split() if word not in GENERIC_PLAYLIST_WORDS)


def without_shuffle(name: str) -> str:
    """
    A playlist as it was said, without asking for it shuffled: "Shuffle my liked songs" is the
    liked songs, and "high on shuffle" the playlist "high". A name with nothing else keeps the
    word, so "shuffle" still finds "Discovery Shuffle".
    """
    rest = " ".join(SHUFFLED.sub(" ", name).split())
    return rest if distinctive(rest) else name


def best(items: List[Dict], name_key: str, name: str, artist: Optional[str]) -> Optional[Dict]:
    """
    The item which best matches a name, and the artist if one was given - or None
    if nothing matches the name at all.
    """
    scored = [(likeness(item.get(name_key, ""), name) * 2
               + (likeness(item.get("artist", ""), artist) if artist else 0), index, item)
              for index, item in enumerate(items) if likeness(item.get(name_key, ""), name)]
    if not scored:
        return None
    # The highest score, and the earliest of equals - Navidrome lists its best guesses first.
    return max(scored, key=lambda scored_item: (scored_item[0], -scored_item[1]))[2]


def closest_playlist(playlists: List[Dict], name: str) -> Optional[Dict]:
    """
    The playlist which best matches a name as it's spoken, by the words which tell playlists
    apart (see distinctive): "gym" finds "Gym Bangers", and "my songs" finds none, as it
    has no word of its own to go by.

    Args:
        playlists: Navidrome's playlists, each with its name.
        name: The playlist as it was said.

    Returns:
        The playlist, as it was in playlists, or None if none matches.
    """
    wanted = distinctive(name)
    if not wanted:
        return None
    # best reads each name from a field of its item, so the words which tell it apart go in one.
    candidates = [{**playlist, "distinctive": distinctive(playlist.get("name", ""))} for playlist in playlists]
    found = best(candidates, "distinctive", wanted, None)
    return next((playlist for playlist, candidate in zip(playlists, candidates) if candidate is found), None)


def _names_version(text: str, version: str) -> bool:
    """Whether text has the version's words, as whole words: "Alive" has no "live"."""
    return f" {version} " in f" {normalise(text)} "


def _says_version(part: str, version: str) -> bool:
    """
    Whether a bracketed or dashed part of a name says it's this version.

    A clean version's word must end the part, bar CLEAN_TAILS: "(Clean)", "(Clean
    Album Version)", "(Clean Lyrics)" and "(Radio Edit)" say so, but
    "(feat. Clean Bandit)" and "(Clean Bandit Remix)" only credit an artist called
    Clean. Taking those for clean versions would have an explicit song reported as
    a clean one.
    """
    if version in CLEAN_VERSIONS:
        tails = "|".join(CLEAN_TAILS)
        return re.search(rf"(?:^| ){version}(?: (?:{tails}))*$", normalise(part)) is not None
    return _names_version(part, version)


def version_of(name: str) -> Optional[str]:
    """
    The first of VERSIONS which a title or album name says it is, in a bracketed
    part or after a spaced dash (a hyphen, an en dash or an em dash): "Gooba
    (Clean)" -> "clean", "Gooba - Live at Wembley" -> "live". Anywhere else the
    word is only part of the title, so Taylor Swift's "Clean" and "Edited
    Highlights" are no version of anything.

    A clean version's word counts only when nothing but CLEAN_TAILS comes after it
    in its part: "(Clean Version)", "(Clean Lyrics)", "(Edited Album Version)" and
    "(Live - Radio Edit)" are clean versions, but "(feat. Clean Bandit)" is no
    version and "(Clean Bandit Remix)" is a remix.

    Args:
        name: A song's title or an album's name.

    Returns:
        The version, as spelt in VERSIONS, or None if the name says none.
    """
    name = name or ""
    # Each part on its own, so "(Radio) (Edit)" isn't taken for a radio edit.
    parts = [text for brackets in BRACKETED.findall(name) for text in brackets]
    dashed = DASH.split(name, 1)
    if len(dashed) == 2:
        # Without its brackets, which are parts of their own: "Gooba - Radio Edit
        # (feat. X)" is a radio edit, which a credit after it would otherwise hide.
        parts.append(BRACKETED.sub("", dashed[1]))
    return next((version for version in VERSIONS if any(_says_version(part, version) for part in parts)), None)


def marked_clean(name: str) -> bool:
    """Whether a title or album name says it's a clean version."""
    return version_of(name) in CLEAN_VERSIONS


def is_clean(track: Dict) -> bool:
    """
    Whether a track is a clean version. Navidrome's own mark wins - its explicitStatus,
    "explicit" or "clean", from the file's tags. Most songs with nothing to bleep
    carry no mark at all, so an unmarked track is clean only if its title or its
    album's name says so.

    Args:
        track: A song as Navidrome describes it, with its title, album and explicitStatus.
    """
    status = (track.get("explicitStatus") or "").strip().lower()
    if status in ("clean", "explicit"):
        return status == "clean"
    return marked_clean(track.get("title") or "") or marked_clean(track.get("album") or "")


def _own_words(name: str) -> List[str]:
    """
    The words of a song's title which are its own: not those in brackets, nor after a
    spaced dash, nor after an unbracketed credit - "Gooba (Live - Radio Edit)" and "Money
    In The Grave feat. Rick Ross" are "gooba" and "money in the grave". The brackets go
    first, so a dash inside them doesn't cut the title short.
    """
    words = normalise(DASH.split(BRACKETED.sub("", name), 1)[0]).split()
    cut = next((index for index, word in enumerate(words) if index and word in CREDIT_WORDS), len(words))
    return words[:cut]


def _wider_title(name: str, titles: List[str]) -> bool:
    """
    Whether a song's title has words of its own (see _own_words) which none of the titles
    wanted has: "Endless Love" is wider than "Endless", and another song. "Endless (feat.
    X)" and "Endless - 2011 Remaster" aren't wider, and nor is "Sweet Dreams (Are Made of
    This)" for "Sweet Dreams".

    Args:
        name: The song's title in the library.
        titles: The titles it may be: the one asked for, and the one SoulSync found for it,
            which may have more words - "Endless Love" for "Endless".
    """
    own = set(_own_words(name))
    return not any(own <= set(normalise(title).split()) for title in titles)


def same_song(a: Dict, b: Dict) -> bool:
    """
    Whether two songs are the same one: the same id, or else the same title, version
    and artist - so the clean copy of a song is the song, but its live version or a
    longer title ("Endless Love" for "Endless") isn't. A song with no id to go by and
    no title of its own (see _own_words) is never the same as another.

    Args:
        a: A song as Navidrome describes it, with its id, title and artist.
        b: Another.
    """
    if a.get("id") and a.get("id") == b.get("id"):
        return True

    def identity(song: Dict) -> Tuple[List[str], Optional[str], str]:
        title = song.get("title") or ""
        version = version_of(title)
        # A clean version is the song with the swearing taken out, so it counts as the song itself;
        # any other version is a song of its own.
        return _own_words(title), None if version in CLEAN_VERSIONS else version, normalise(song.get("artist") or "")

    own = identity(a)
    return bool(own[0]) and own == identity(b)


def _asked_for(item: Dict, name_key: str, title: str, artist: Optional[str], also: Optional[str] = None) -> bool:
    """
    Whether a song or album found is what was asked for: its name has every word of
    the title, it's by the artist if one was given, and it isn't a live version,
    remix or the like unless the title says so. A clean version always is, as the
    same thing without the swearing. A song isn't one with more words to its title,
    which is another song: "Endless Love" isn't "Endless". An album's name may have
    more, as "Rumours (Deluxe Edition)" has. The song SoulSync found for it - also - may
    have more words than was asked for, and then it is the one asked for.
    """
    name = item.get(name_key) or ""
    if likeness(name, title) < 2 or (artist and artist_likeness(item.get("artist") or "", artist) < 2):
        return False
    if name_key == "title" and _wider_title(name, [title] + ([also] if also else [])):
        return False
    version = version_of(name)
    return version is None or version in CLEAN_VERSIONS or _names_version(title, version)


def _arrived(item: Dict) -> Optional[float]:
    """
    When an album or a song came into Navidrome, in seconds since the epoch, from its created
    time - e.g. "2026-11-15T20:01:02.123456789Z" - or None if it hasn't one, or can't be read.
    A time without an offset is taken for UTC, which is how Navidrome writes them.
    """
    return _time_of(item.get("created"))


def _time_of(said) -> Optional[float]:
    """A time as Navidrome writes it, in seconds since the epoch, or None if it is none - see _arrived."""
    try:
        at = datetime.fromisoformat(FRACTION.sub("", str(said or "")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()


def goes_on_from(state: Dict) -> Tuple[int, float]:
    """
    Where music which another player handed over is to go on. One which plays on until the other has it, as a phone does,
    gives a "now_at" with it, which says where it is by now.

    Args:
        state: What the other player gave, as NavidromePlayer.handing_over gives it.

    Returns:
        The place of the song in its queue, and how far into that song, in seconds. If another song has begun there
        meanwhile it is the start of the next one here, as a phone's own order isn't known.
    """
    index, now = state["index"], state["now_at"]() if state.get("now_at") else None
    if now is None:
        return index, float(state.get("position") or 0.0)
    if now[0] == state["queue"][index].get("id"):
        return index, now[1]
    return min(index + 1, len(state["queue"]) - 1), 0.0


class NavidromeLibrary:
    """
    Asks Navidrome what it holds, and to scan for more - without playing any of it - and
    keeps the one playlist Nova makes there (see new_music.py).
    """

    def __init__(self, url: str, username: str, password: str):
        """
        Args:
            url: Navidrome's address, e.g. "http://navidrome.local:4533".
            username: The Navidrome user to sign in as.
            password: Its password.
        """
        self.url = url.rstrip("/")
        self.username = username
        self._password = password
        self._session = requests.Session()
        # The native API's token, from signing in to it once - see song_file - and the lock
        # which lets only one thread sign in for a new one: listening and swapping share a
        # library, and Navidrome limits how often it can be signed in to.
        self._native_token: Optional[str] = None
        self._native_lock = threading.Lock()

    # Talking to Navidrome

    def _sign_in(self) -> Dict[str, str]:
        """
        The parameters which sign each request in. The password itself is never
        sent - only a hash of it with a random salt, new each time, as the Subsonic
        API has it.
        """
        salt = secrets.token_hex(8)
        token = hashlib.md5((self._password + salt).encode()).hexdigest()
        return {"u": self.username, "t": token, "s": salt, "v": API_VERSION, "c": CLIENT_NAME, "f": "json"}

    def _call(self, endpoint: str, *, timeout: float = REQUEST_TIMEOUT, **params) -> Dict:
        """
        One Subsonic API request, given timeout seconds.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer wasn't JSON, or wasn't a Subsonic response.
        """
        # On the local network, so it's still asked with only the internet down - but
        # not with no network at all, which only waited out looking its name up. See
        # HomeAssistant._request.
        if not network.online():
            raise requests.ConnectionError("No network connection")
        response = self._session.get(f"{self.url}/rest/{endpoint}", params={**self._sign_in(), **params},
                                     timeout=timeout)
        response.raise_for_status()
        answer = response.json()
        body = answer.get("subsonic-response") if isinstance(answer, dict) else None
        # Any other shape, a list say, is an answer that couldn't be read, which callers handle
        # as ValueError, as they do JSON that isn't; one without it at all is an unknown error.
        if not isinstance(answer, dict) or not isinstance(body, (dict, type(None))):
            raise ValueError("Navidrome's answer wasn't a Subsonic response")
        body = body or {}
        if body.get("status") != "ok":
            error = body.get("error") or {}
            raise NavidromeError(error.get("message") or "unknown error", error.get("code"))
        return body

    @staticmethod
    def _failure_message(error: Exception) -> str:
        """
        What to say when Navidrome couldn't be asked. Only the kind of error is
        logged, never the error itself, which can hold the request's address -
        and with it the signed-in token.
        """
        logger.error(f"Navidrome request failed: {type(error).__name__}"
                     + (f" ({error})" if isinstance(error, NavidromeError) else ""))
        if isinstance(error, NavidromeError) and error.code == WRONG_LOGIN:
            return "Navidrome didn't accept my password. Check it on the settings page, under Keys."
        if isinstance(error, (requests.ConnectionError, requests.Timeout)):
            return "I can't reach Navidrome right now."
        return "Navidrome had a problem with that."

    @staticmethod
    def _cant_ask(what: str, error: Exception) -> NavidromeError:
        """
        The error to raise when Navidrome couldn't be asked for something: the kind of
        error and any HTTP status, never the error itself, which can hold the address
        and with it the token - "Couldn't ask Navidrome for the song's file: HTTPError 500".
        It's raised "from None", so a traceback doesn't show the original either.
        """
        if isinstance(error, NavidromeError):
            return NavidromeError(f"Couldn't ask Navidrome for {what}: {error}", error.code)
        if isinstance(error, ValueError):
            return NavidromeError(f"Couldn't read Navidrome's answer for {what}")
        status = getattr(getattr(error, "response", None), "status_code", None)
        return NavidromeError(f"Couldn't ask Navidrome for {what}: {type(error).__name__}"
                              + (f" {status}" if status else ""))

    def _search(self, query: str, songs: int = 0, albums: int = 0, artists: int = 0) -> Dict:
        return self._call("search3", query=query, songCount=songs, albumCount=albums,
                          artistCount=artists).get("searchResult3") or {}

    def _album_songs(self, album_id: str) -> List[Dict]:
        return self._call("getAlbum", id=album_id).get("album", {}).get("song") or []

    def _playlists(self) -> List[Dict]:
        """
        The playlists Navidrome lists for the user Nova signs in as, his own and others' public ones, without the one
        Nova sends music to a phone in. Raises as _call does.
        """
        found = self._call("getPlaylists").get("playlists", {}).get("playlist") or []
        return [playlist for playlist in found if playlist.get("comment") != FOR_THE_PHONE]

    # Finding what's there, for a download

    def _matches(self, kind: str, most: int, name_key: str, title: str, artist: Optional[str],
                 also: Optional[str] = None) -> List[Dict]:
        """
        The songs or albums a search finds which are what was asked for - see
        _asked_for. The title and artist are searched together, and the title alone
        if nothing they find is what was asked for - _find_song's way, a little
        wider: the library may spell the artist differently from how it was said.

        Args:
            kind: "song" or "album".
            most: How many Navidrome is asked for.
            name_key: "title" for a song, "name" for an album.
            title: The title or album as asked for.
            artist: The artist as asked for, or None.
            also: The title SoulSync found for a song, if it has more words than was asked for.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        for query in ([f"{title} {artist}", title] if artist else [title]):
            found = self._search(query, **{f"{kind}s": most}).get(kind) or []
            matches = [item for item in found if _asked_for(item, name_key, title, artist, also)]
            if matches:
                return matches
        return []

    def find_songs(self, title: str, artist: Optional[str], also: Optional[str] = None) -> List[Dict]:
        """
        The songs in Navidrome which are the one asked for - every copy, so a clean
        one and an explicit one are both there to tell apart with is_clean, but no
        song with more words to its title: see _asked_for.

        Args:
            title: The song's title as asked for.
            artist: Its artist, or None if only the title was given.
            also: The title SoulSync found for it, which may have more words than was
                asked for: "Endless Love" for "Endless" is the song asked for, when
                SoulSync found it, and no other song when it found "endless".

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        return self._matches("song", 20, "title", title, artist, also)

    def find_album_tracks(self, title: str, artist: Optional[str]) -> List[Dict]:
        """
        Every track of each album in Navidrome which is the one asked for, each with
        its album's name, for is_clean to read - and its id and artist, as albumId and
        albumArtist, so an explicit edition and a clean one beside it are told apart,
        and named by the album's artist rather than a track's.

        Args:
            title: The album's name as asked for.
            artist: Its artist, or None if only the name was given.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        albums = self._matches("album", 10, "name", title, artist)
        return [{**track, "album": album.get("name") or "", "albumId": album["id"],
                 "albumArtist": album.get("artist") or ""}
                for album in albums for track in self._album_songs(album["id"])]

    def newest_albums(self, since: float) -> Tuple[List[Dict], bool]:
        """
        The albums which came into Navidrome at or after a time, newest first, read a
        page of NEWEST_ALBUMS at a time until a page reaches back past the time, or
        runs out, or NEWEST_PAGES have been read.

        Args:
            since: The time, in seconds since the epoch.

        Returns:
            Each album's id, name, artist and songCount - and whether that's all of
            them: False if NEWEST_PAGES of them came in, when there may be more. An
            album with no readable created time isn't counted, as there's no saying
            when it came.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        found = []
        for page in range(NEWEST_PAGES):
            albums = self._call("getAlbumList2", type="newest", size=NEWEST_ALBUMS,
                                offset=page * NEWEST_ALBUMS).get("albumList2", {}).get("album") or []
            older = False
            # The whole page is read, not only up to the first older album, in case one is a little out of order.
            for album in albums:
                arrived = _arrived(album)
                if arrived is None:
                    continue
                if arrived < since:
                    older = True
                    continue
                found.append({"id": album.get("id"), "name": album.get("name") or "",
                              "artist": album.get("artist") or "", "songCount": album.get("songCount") or 0})
            if older or len(albums) < NEWEST_ALBUMS:
                return found, True
        return found, False

    def arrived_songs(self, since: float, most: int) -> List[str]:
        """
        The songs which came into Navidrome at or after a time: those of the albums
        newest_albums finds, newest album first, each album's in its own order.

        Args:
            since: The time, in seconds since the epoch.
            most: How many songs at most - the newest.

        Returns:
            The songs' ids. A song with a created time of its own before the time is
            left out, being an older song of an album which has had more added since.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        songs = []
        for album in self.newest_albums(since)[0]:
            for song in self._album_songs(album["id"]):
                arrived = _arrived(song)
                if song.get("id") and (arrived is None or arrived >= since):
                    songs.append(song["id"])
                if len(songs) >= most:
                    return songs
        return songs

    def playlist_with_id(self, playlist_id: str) -> Optional[Dict]:
        """
        The playlist of this id, if Navidrome still has it and it belongs to the user Nova
        signs in as - never another user's, even one Navidrome would let an admin change -
        or None. Nova only ever writes a playlist it recorded the id of when it made it
        (see new_music.py), so this is asked by id and never by name.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
        """
        if not playlist_id:
            return None
        playlists = self._call("getPlaylists").get("playlists", {}).get("playlist") or []
        return next((playlist for playlist in playlists if playlist.get("id") == playlist_id
                     and self._owns(playlist)), None)

    def _owns(self, playlist: Dict) -> bool:
        """Whether a playlist as Navidrome lists it is the signed-in user's own - as Nova only changes those."""
        return str(playlist.get("owner") or "").casefold() == self.username.casefold()

    def make_playlist(self, name: str) -> str:
        """
        Makes a new, empty playlist of this name, always a new one whatever else is called
        that, and gives its id for the caller to record before it's filled.

        Args:
            name: The playlist's name.

        Returns:
            The new playlist's id.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error, or didn't say which playlist it
                made and it couldn't be told from those which were there before.
        """
        before = {playlist.get("id") for playlist in self._call("getPlaylists").get("playlists", {}).get(
            "playlist") or []}
        made = self._call("createPlaylist", name=name).get("playlist") or {}
        if made.get("id"):
            return made["id"]
        # A server too old to say what it made: the one of this exact name which wasn't there before,
        # the newest if more, and never a playlist which was.
        wanted = normalise(name)
        playlists = self._call("getPlaylists").get("playlists", {}).get("playlist") or []
        new = [playlist for playlist in playlists if playlist.get("id") not in before and wanted
               and normalise(playlist.get("name") or "") == wanted and self._owns(playlist)]
        if not new:
            raise NavidromeError("the playlist made wasn't found")
        # Newest by the time Navidrome gives it, else the last it lists.
        return max(enumerate(new), key=lambda at: (str(at[1].get("created") or at[1].get("changed") or ""), at[0]))[1]["id"]

    def replace_playlist(self, playlist_id: str, song_ids: List[str]):
        """
        Makes the playlist of this id, one Nova made, hold just these songs, in this order,
        and public so whichever Navidrome user listens sees it. No other playlist is touched.

        Args:
            playlist_id: The playlist's id, as make_playlist gave it.
            song_ids: The songs, at least one.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error - part way, the playlist may
                hold only some of the songs until it's made again.
        """
        self._fill(playlist_id, song_ids)
        self._call("updatePlaylist", playlistId=playlist_id, public="true")

    def fill_for_phone(self, playlist_id: str, song_ids: List[str]):
        """
        Makes the playlist of this id, the one Nova sends music to a phone in, hold just these songs, in this order. It is
        marked as that and made private first, each time, so it is never seen among the user's with songs in it. No other
        playlist is touched.

        Args:
            playlist_id: The playlist's id, as make_playlist gave it.
            song_ids: The songs, at least one.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        self._call("updatePlaylist", playlistId=playlist_id, comment=FOR_THE_PHONE, public="false")
        self._fill(playlist_id, song_ids)

    def _fill(self, playlist_id: str, song_ids: List[str]):
        """Has a playlist hold just these songs, at least one, in this order. Raises as _call does."""
        first, rest = song_ids[:PLAYLIST_SONGS_AT_ONCE], song_ids[PLAYLIST_SONGS_AT_ONCE:]
        # Given a playlist's id, Navidrome's createPlaylist replaces its songs with those given.
        self._call("createPlaylist", playlistId=playlist_id, songId=first)
        for start in range(0, len(rest), PLAYLIST_SONGS_AT_ONCE):
            self._call("updatePlaylist", playlistId=playlist_id, songIdToAdd=rest[start:start + PLAYLIST_SONGS_AT_ONCE])

    def others_playlists(self) -> List[Dict]:
        """
        The playlists Navidrome lists which belong to other users - which Nova can play, if they're
        public, but never changes - so it can say that's why. Raises as all_playlists does.
        """
        return [playlist for playlist in self._playlists() if not self._owns(playlist)]

    def all_playlists(self) -> List[Dict]:
        """
        The playlists which belong to the user Nova signs in as - never another user's,
        public or not, which Nova doesn't change (see playlist_with_id).

        Returns:
            Navidrome's playlists, each with its id and name, as it lists them.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        return [playlist for playlist in self._playlists() if self._owns(playlist)]

    def playlist_entries(self, playlist_id: str) -> List[Dict]:
        """
        The songs on the playlist of this id, in its order.

        Args:
            playlist_id: The playlist's id.

        Returns:
            The songs as Navidrome describes them - none for an empty playlist. A song on it
            twice is listed twice, and its place in the list is its index for remove_entries.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error, such as there being no such playlist.
            ValueError: If its answer couldn't be read.
        """
        return self._call("getPlaylist", id=playlist_id).get("playlist", {}).get("entry") or []

    def add_songs(self, playlist_id: str, song_ids: List[str]):
        """
        Adds songs to the end of the playlist of this id.

        Args:
            playlist_id: The playlist's id.
            song_ids: The songs to add, in order.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error - part way, only some may be added.
            ValueError: If its answer couldn't be read.
        """
        for start in range(0, len(song_ids), PLAYLIST_SONGS_AT_ONCE):
            self._call("updatePlaylist", playlistId=playlist_id,
                       songIdToAdd=song_ids[start:start + PLAYLIST_SONGS_AT_ONCE])

    def remove_entries(self, playlist_id: str, indexes: List[int]):
        """
        Takes the songs at these places off the playlist of this id, in one request.

        Args:
            playlist_id: The playlist's id.
            indexes: The places to take off, from 0, as playlist_entries lists them - read just
                before, as the places move when the playlist changes.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        if not indexes:
            return
        # Last first, so taking one off doesn't move the place of the next; and each place once,
        # as a place given twice would take off the song which comes to it as well.
        self._call("updatePlaylist", playlistId=playlist_id, songIndexToRemove=sorted(set(indexes), reverse=True))

    def delete_playlist(self, playlist_id: str):
        """
        Deletes the playlist of this id.

        Args:
            playlist_id: The playlist's id.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        self._call("deletePlaylist", id=playlist_id)

    def set_starred(self, song_id: str, starred: bool):
        """
        Likes a song - stars it - or unlikes it.

        Args:
            song_id: The song's id.
            starred: True to like it, False to unlike it.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        self._call("star" if starred else "unstar", id=song_id)

    def is_starred(self, song_id: str) -> bool:
        """
        Whether the song of this id is liked, as Navidrome has it.

        Args:
            song_id: The song's id.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error.
            ValueError: If its answer couldn't be read.
        """
        song = self._call("getSong", id=song_id).get("song")
        return isinstance(song, dict) and bool(song.get("starred"))

    def start_scan(self) -> bool:
        """
        Asks Navidrome to scan its folders for new music, which it does in its own time.

        Returns:
            True if Navidrome took the request, False if it couldn't be asked or
            refused - which only an admin is allowed to ask of it.
        """
        try:
            self._call("startScan")
        except (requests.RequestException, NavidromeError, ValueError) as e:
            if isinstance(e, NavidromeError) and e.code == NOT_AUTHORISED:
                logger.warning("Navidrome refused to scan: the user Nova signs in as needs to be an admin for that")
            else:
                self._failure_message(e)
            return False
        return True

    # What a song is, for listening to it (decision 0022)

    def _native_sign_in(self) -> str:
        """
        Signs in to Navidrome's own API, which the Subsonic signing doesn't open, and
        keeps the token it hands out.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it refused the username or password, or gave no token.
        """
        response = self._session.post(f"{self.url}/auth/login",
                                      json={"username": self.username, "password": self._password},
                                      timeout=REQUEST_TIMEOUT)
        if response.status_code == 401:
            raise NavidromeError("Navidrome didn't accept the username or password", WRONG_LOGIN)
        response.raise_for_status()
        body = response.json()
        token = body.get("token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise NavidromeError("Navidrome's sign-in gave no token")
        self._native_token = token
        return token

    def _native_token_for(self, refused: Optional[str]) -> str:
        """
        The native API's token to ask with: the one kept, unless it's the one just refused,
        when it's signed in for a new one - unless another thread already has.

        Args:
            refused: The token Navidrome just refused, or None.

        Raises:
            As _native_sign_in.
        """
        with self._native_lock:
            if self._native_token and self._native_token != refused:
                return self._native_token
            self._native_token = None
            return self._native_sign_in()

    def library_size(self) -> Optional[int]:
        """How many songs the library has, or None if Navidrome doesn't say. Raises as _native does."""
        # As the pages of Navidrome's own site have it, beside the first song.
        said = self._native_answer("song", _start=0, _end=1).headers.get("X-Total-Count") or ""
        return int(said) if said.isdecimal() else None

    def last_heard_on(self, client: str, since: float, but: Sequence[str] = ()) -> bool:
        """
        Whether it was in this app that a song was heard last, since a time. Navidrome doesn't keep which app a song was
        played in, only when each app was last heard of: so it was that one if no other which plays music was since the
        song began.

        Args:
            client: The app's name, or part of it, in lower case, e.g. "symfonium".
            since: The time, in seconds since the epoch.
            but: Other apps, named so, which are known not to have been it.

        Raises:
            As _native does.
        """
        songs = self.last_played(1)
        if not songs or songs[0]["played"] < since:
            return False
        players = self._native("player")
        if not isinstance(players, list):
            raise ValueError("Navidrome's answer wasn't a list of players")
        seen = [str(player.get("client") or player.get("name") or "").lower() for player in players
                if isinstance(player, dict) and (_time_of(player.get("lastSeen")) or 0.0) >= songs[0]["played"]]
        others = [name for name in seen if any(app in name for app in PLAYING_APPS) and not any(app in name for app in but)]
        return any(client in name for name in seen) and not others

    def _native(self, what: str, **params):
        """What Navidrome's own API answers, as its JSON says it - see _native_answer."""
        return self._native_answer(what, **params).json()

    def _native_answer(self, what: str, **params) -> requests.Response:
        """
        Navidrome's own API's answer.

        Args:
            what: The path under /api/, with anything from outside in it quoted.
            **params: What to ask with, if anything.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached, or refused.
            NavidromeError: If it couldn't be signed in to.
            ValueError: If its answer couldn't be read.
        """
        if not network.online():
            raise requests.ConnectionError("No network connection")
        # A 401 is a token Navidrome no longer takes, so it's signed in again - once,
        # so a token it won't take even fresh is an error rather than a loop.
        refused = None
        for _ in range(2):
            token = self._native_token_for(refused)
            response = self._session.get(f"{self.url}/api/{what}", headers={"x-nd-authorization": f"Bearer {token}"},
                                         timeout=REQUEST_TIMEOUT, **({"params": params} if params else {}))
            if response.status_code != 401:
                break
            refused = token
        response.raise_for_status()
        return response

    def last_played(self, most: int) -> List[Dict]:
        """
        The songs the user Nova signs in as played last, on whatever plays from Navidrome, the last one first. A player tells
        Navidrome of a song once most of it, or some minutes of it, have been heard, so one which was skipped isn't here.

        Args:
            most: How many at most.

        Returns:
            Each song's "id", "title", "artist", "album" and "albumId", with "played", when, in seconds since the epoch.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it couldn't be signed in to.
            ValueError: If its answer couldn't be read.
        """
        # Only its own API has them in the order they were played.
        found = self._native("song", _start=0, _end=most, _sort="play_date", _order="DESC")
        if not isinstance(found, list):
            raise ValueError("Navidrome's answer wasn't a list of songs")
        songs = []
        for song in found:
            played = _time_of(song.get("playDate")) if isinstance(song, dict) else None
            if played is not None and isinstance(song.get("id"), str):
                songs.append({**{key: song.get(key) or "" for key in ("id", "title", "artist", "album", "albumId")},
                              "played": played})
        return sorted(songs, key=lambda song: song["played"], reverse=True)[:most]

    def playing_on(self, client: str) -> List[Dict]:
        """
        The songs which play now in an app, for the user Nova signs in as, as that app told Navidrome.

        Args:
            client: The app's name, or part of it, in lower case, e.g. "symfonium".

        Raises:
            As playlist_entries does.
        """
        entries = self._call("getNowPlaying").get("nowPlaying", {}).get("entry") or []
        return [song for song in entries if client in str(song.get("playerName") or "").lower()
                and str(song.get("username") or "").casefold() == self.username.casefold()]

    def song_file(self, song_id: str) -> Dict:
        """
        Where a song's file really is, from Navidrome's own API. The Subsonic path is
        built from the tags - "Gunna/The Last Wun (explicit)/01 - Endless.mp3" - and
        isn't where the file is.

        It signs in once and keeps the token, signing in again only when Navidrome no
        longer takes it - after a restart of Navidrome, say.

        Args:
            song_id: Navidrome's id for the song.

        Returns:
            Dict with the file's 'path' as Navidrome gives it, relative to its library
            ("Gunna/The Last Wun/endless.mp3"), its 'size' in bytes, and 'updated',
            Navidrome's updatedAt as given ("2026-11-15T10:00:00Z").

        Raises:
            NavidromeError: If Navidrome couldn't be asked, refused, or answered without
                them. Its message never holds the address, token or password.
        """
        try:
            # Quoted whole, so an id can only ever name a song: "../auth/login" is asked
            # for as "..%2Fauth%2Flogin", not as another address.
            song = self._native(f"song/{quote(song_id, safe='')}")
        except (requests.RequestException, NavidromeError, ValueError) as e:
            raise self._cant_ask("the song's file", e) from None
        path, size, updated = (song.get("path"), song.get("size"), song.get("updatedAt")) \
            if isinstance(song, dict) else (None, None, None)
        if not isinstance(path, str) or not path or isinstance(size, bool) or not isinstance(size, int) \
                or not isinstance(updated, str):
            raise NavidromeError("Navidrome's answer for the song's file had no path, size or time")
        return {"path": path, "size": size, "updated": updated}

    def audio(self, song_id: str) -> bytes:
        """
        A song's file as it's stored - FLAC as FLAC - rather than converted, so what's
        listened to is what's in the library.

        Args:
            song_id: Navidrome's id for the song.

        Returns:
            The file's bytes.

        Raises:
            NavidromeError: If Navidrome couldn't be asked, or sent something other than
                audio - an error, say, which the stream sends as JSON. Its message never
                holds the address or token.
        """
        try:
            if not network.online():
                raise requests.ConnectionError("No network connection")
            response = self._session.get(f"{self.url}/rest/stream",
                                         params={**self._sign_in(), "id": song_id, "format": "raw"},
                                         timeout=AUDIO_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as e:
            raise self._cant_ask("the song's audio", e) from None
        if not response.headers.get("Content-Type", "").startswith("audio"):
            raise NavidromeError("Navidrome sent something other than audio for the song")
        return response.content

    def lyrics(self, song_id: str) -> Optional[str]:
        """
        A song's lyrics as Navidrome has them, from the .lrc or .txt beside it - or its
        tags.

        Args:
            song_id: Navidrome's id for the song.

        Returns:
            The lines of the first copy with any words, joined with newlines - one copy
            only, as a .lrc and a .txt beside the same song would count every swear
            twice. None for a song with none, or one Navidrome refuses to say - "Song
            not found", say.

        Raises:
            NavidromeError: If Navidrome couldn't be asked, or refused the password. Its
                message never holds the address or token.
        """
        try:
            body = self._call("getLyricsBySongId", id=song_id)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            # A wrong password isn't a song without lyrics: LRCLIB's would be taken
            # instead, and the error said nowhere.
            if isinstance(e, NavidromeError) and e.code != WRONG_LOGIN:
                return None
            raise self._cant_ask("the lyrics", e) from None
        found = body.get("lyricsList")
        entries = found.get("structuredLyrics") if isinstance(found, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            lines = entry.get("line") if isinstance(entry, dict) else None
            lines = [line["value"] for line in (lines if isinstance(lines, list) else [])
                     if isinstance(line, dict) and isinstance(line.get("value"), str)]
            if any(line.strip() for line in lines):
                return "\n".join(lines)
        return None

    # A song's details, a clip of it and a cover - for the Wrapped story and the settings page

    def song(self, song_id: str) -> Optional[Dict]:
        """
        A song as Navidrome describes it - its title, artist, album, duration and cover.

        Args:
            song_id: Navidrome's id for the song.

        Returns:
            The song as Navidrome gives it, or None if it has no such song - one taken out of
            the library since the id was kept.

        Raises:
            requests.RequestException: If Navidrome couldn't be reached.
            NavidromeError: If it answered with an error, other than not having the song.
            ValueError: If its answer couldn't be read.
        """
        try:
            song = self._call("getSong", id=song_id).get("song")
        except NavidromeError as e:
            # Only this says the song's gone: a wrong password says nothing of it.
            if e.code == DATA_NOT_FOUND:
                return None
            raise
        return song if isinstance(song, dict) else None

    def clip(self, song_id: str, start: int, seconds: int = CLIP_SECONDS, bitrate: int = CLIP_BITRATE) -> bytes:
        """
        Part of a song as an MP3, from part way in. Navidrome converts it as it sends it, so
        the stream is cut off at the length wanted rather than downloaded to its end - a song
        can be an hour long.

        Args:
            song_id: Navidrome's id for the song.
            start: How many seconds into the song the clip starts.
            seconds: How long the clip is, at most: less if the song ends first.
            bitrate: How many kbit/s it's asked for at, at most: one an MP3 is made at, as one between
                two isn't made at exactly that, and the clip is cut at the size of `seconds` at this
                rate. A song which is already an MP3 at this rate or less is sent as stored, from its
                start, whatever start says, unless this is under its own rate. The settings page's
                _clip_start_and_rate chooses it for a Wrapped's clip.

        Returns:
            The MP3's bytes: seconds * bitrate * 1000 / 8 of them at most - 720,000 for 30 seconds at
            CLIP_BITRATE.

        Raises:
            NavidromeError: If Navidrome couldn't be asked, or sent something other than audio - an
                error, say, which the stream sends as JSON - or no audio at all. Its message never
                holds the address or token.
        """
        most = seconds * bitrate * 1000 // 8
        clip = bytearray()
        response = None
        try:
            if not network.online():
                raise requests.ConnectionError("No network connection")
            response = self._session.get(f"{self.url}/rest/stream",
                                         params={**self._sign_in(), "id": song_id, "format": "mp3",
                                                 "maxBitRate": bitrate, "timeOffset": start},
                                         timeout=REQUEST_TIMEOUT, stream=True)
            response.raise_for_status()
            if not response.headers.get("Content-Type", "").startswith("audio/"):
                raise NavidromeError("Navidrome sent something other than audio for the song's clip")
            for piece in response.iter_content(65536):
                clip += piece
                if len(clip) >= most:
                    break
        except requests.RequestException as e:
            raise self._cant_ask("the song's clip", e) from None
        finally:
            # Let go whether it was read to its end or cut off, so Navidrome stops converting the rest.
            if response is not None:
                response.close()
        if not clip:
            raise NavidromeError("Navidrome sent no audio for the song's clip")
        # The last piece read can run past the end of the clip.
        return bytes(clip[:most])

    def cover_art(self, art_id: str, size: int = COVER_SIZE) -> Optional[Tuple[bytes, str]]:
        """
        A cover as Navidrome has it - a song's, an album's or a playlist's.

        Args:
            art_id: The cover's id, as a song, album or playlist gives it as its "coverArt".
            size: How big it's asked for, in pixels a side.

        Returns:
            The picture and its type, or None if Navidrome couldn't be asked, hasn't got it, or
            sent something other than a picture - an error, say, which it sends as JSON.
        """
        try:
            if not network.online():
                raise requests.ConnectionError("No network connection")
            response = self._session.get(f"{self.url}/rest/getCoverArt",
                                         params={**self._sign_in(), "id": art_id, "size": size},
                                         timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as e:
            self._failure_message(e)
            return None
        kind = response.headers.get("Content-Type", "")
        return (response.content, kind) if kind.startswith("image/") else None


class NavidromeChooser(NavidromeLibrary):
    """
    Chooses the songs to play for what was asked for, whoever then plays them: Nova's own
    player, or another one which plays Navidrome's songs. It reads the covers and the playlists'
    names either one shows, too.
    """

    # How often music was asked of it, for telling what it plays by itself - see PhoneMoves.came_back.
    asks = 0

    def _find_song(self, query: str, offering: bool = False) -> Tuple[List[Dict], str]:
        """
        A song, followed by more by the same artist, shuffled - as Spotify carries on
        with something similar once the song asked for has finished.

        The nearest is played, so a title misheard still finds its song - unless a download
        can be offered instead, when one by another artist than the one named, or which has
        only some of the title's words, isn't the song asked for, and none is found.
        """
        title, artist = split_by(query)
        found = self._search(f"{title} {artist}" if artist else title, songs=20).get("song") or []
        if not found and artist:
            found = self._search(title, songs=20).get("song") or []
        song = best(found, "title", title, artist)
        if not song:
            return [], ""
        if offering and ((artist and artist_likeness(song.get("artist", ""), artist) < 2)
                         or likeness(song.get("title", ""), title) < 2):
            return [], ""
        more = [other for other in self._search(song.get("artist", ""), songs=50).get("song") or []
                if other.get("id") != song.get("id")]
        random.shuffle(more)
        return self._then_like_ones([song] + more), f"{song.get('title')} by {song.get('artist')}"

    def _then_like_ones(self, songs: List[Dict]) -> List[Dict]:
        """
        A song and its artist's, then songs like it from the library, then the liked songs shuffled,
        at most MOST_SONGS - so a song with little else by its artist doesn't leave the music
        stopped when it ends. Navidrome finds the like ones from its own artist info, closest first;
        a version of a song nobody asked for, a live one say, isn't one of them. What Navidrome
        can't say is gone without: the song is played all the same.
        """
        queue = list(songs)
        # By id, and by title and artist, as Navidrome can give a copy of a song from another album.
        queued = {song.get("id") for song in songs} | {self._title_and_artist(song) for song in songs}
        try:
            similar = self._call("getSimilarSongs", id=songs[0].get("id"), count=50,
                                 timeout=SIMILAR_TIMEOUT).get("similarSongs", {}).get("song") or []
        except (requests.RequestException, NavidromeError, ValueError) as e:
            self._log_unasked("which songs are like the one asked for", e)
            similar = []
        try:
            liked, _ = self._liked_songs()
        except (requests.RequestException, NavidromeError, ValueError) as e:
            self._log_unasked("the liked songs to follow a song", e)
            liked = []
        for song in [song for song in similar if not version_of(song.get("title", ""))] + liked:
            if len(queue) >= MOST_SONGS:
                break
            if song.get("id") not in queued and self._title_and_artist(song) not in queued:
                queue.append(song)
                queued |= {song.get("id"), self._title_and_artist(song)}
        return queue

    @staticmethod
    def _title_and_artist(song: Dict) -> Tuple[str, str]:
        return normalise(song.get("title", "")), normalise(song.get("artist", ""))

    @staticmethod
    def _log_unasked(what: str, error: Exception) -> None:
        """Logs what Navidrome couldn't be asked for by the kind of error only - see _failure_message."""
        logger.info(f"Navidrome couldn't be asked for {what}: {type(error).__name__}"
                    + (f" ({error})" if isinstance(error, NavidromeError) else ""))

    def _find_artist(self, query: str) -> Tuple[List[Dict], str]:
        """Everything by an artist, shuffled."""
        found = self._search(query, artists=5).get("artist") or []
        most = max((likeness(each.get("name", ""), query) for each in found), default=0)
        if not most:
            return [], ""
        # Only the artists as like what was asked for as the best are chosen among, and of them only one with
        # albums can be played. A multi-artist tag such as "Drake/Birdman" makes track artists with none, and
        # "Drake/" reads as "drake" to likeness just as "Drake" does, so the first of equals could be the one
        # with nothing. A worse match is never the one played instead: "Future", only on features, has none, and
        # "Future Islands" sharing a word with it isn't who was asked for. One which doesn't say how many
        # albums it has is kept, so a server which leaves albumCount out is no worse off.
        tied = [each for each in found if likeness(each.get("name", ""), query) == most
                and each.get("albumCount") != 0]
        if not tied:
            return [], ""
        # The one named exactly - with the slashes and the rest which likeness ignores - is the one meant,
        # even when another of the same likeness has albums too; else the first, as Navidrome lists its best
        # guesses first.
        artist = next((each for each in tied if each.get("name", "").strip().lower() == query.strip().lower()),
                      tied[0])
        albums = self._call("getArtist", id=artist["id"]).get("artist", {}).get("album") or []
        songs = [song for album in albums[:MOST_ALBUMS] for song in self._album_songs(album["id"])]
        random.shuffle(songs)
        return songs, artist.get("name", query)

    def _find_album(self, query: str) -> Tuple[List[Dict], str]:
        """An album, in order."""
        title, artist = split_by(query)
        albums = self._search(f"{title} {artist}" if artist else title, albums=10).get("album") or []
        album = best(albums, "name", title, artist)
        if not album:
            return [], ""
        return self._album_songs(album["id"]), f"{album.get('name')} by {album.get('artist')}"

    def _find_playlist(self, name: str, exact: bool = False, playlist_id: Optional[str] = None
                       ) -> Tuple[List[Dict], str]:
        """
        One of the user's playlists, or their starred songs, shuffled.

        Args:
            name: The playlist's name.
            exact: Whether only a playlist of just this name will do, however it's cased or
                punctuated, and never the starred songs - for a name from the settings, which
                is the playlist itself, not a spoken guess at one. Nova's own of the name comes
                before another user's.
            playlist_id: The id of the playlist Nova made, which is then the only one played,
                whatever it's called now (see new_music.py); none if it's gone.
        """
        if playlist_id is None and not exact and means_liked_songs(without_shuffle(name)):
            return self._liked_songs()
        playlists = self._playlists()
        if playlist_id is not None:
            playlist = next((found for found in playlists if found.get("id") == playlist_id), None)
        elif exact:
            wanted = normalise(name)
            named = [found for found in playlists if wanted and normalise(found.get("name", "")) == wanted]
            playlist = next((found for found in named if self._owns(found)), named[0] if named else None)
        else:
            # A playlist of the whole name comes first, so "Discovery Shuffle" isn't a "Discovery" of his - as it
            # is with words almost every name has, "my Discovery Shuffle playlist".
            wanted, own = normalise(name), distinctive(name)
            whole = [found for found in playlists if wanted and normalise(found.get("name", "")) == wanted] \
                or [found for found in playlists if own and distinctive(found.get("name", "")) == own]
            playlist = whole[0] if whole else closest_playlist(playlists, without_shuffle(name))
        if not playlist:
            return [], ""
        songs = self._call("getPlaylist", id=playlist["id"]).get("playlist", {}).get("entry") or []
        random.shuffle(songs)
        return songs, playlist.get("name", name)

    def _find_genre(self, genre: str) -> Tuple[List[Dict], str]:
        """A genre or mood: a playlist of that name if there is one, or songs tagged with it."""
        songs, said = self._find_playlist(genre)
        if songs:
            return songs, said
        songs = self._call("getSongsByGenre", genre=genre, count=MOST_SONGS).get("songsByGenre", {}).get("song") or []
        random.shuffle(songs)
        return songs, f"some {genre}"

    def _liked_songs(self) -> Tuple[List[Dict], str]:
        songs = self._call("getStarred2").get("starred2", {}).get("song") or []
        random.shuffle(songs)
        return songs, "your liked songs"

    def songs_for(self, query: Optional[str], search_type: Optional[str],
                  offering: bool = False) -> Tuple[List[Dict], str]:
        """
        The songs to queue for something asked for.

        Args:
            query: What to play, e.g. "Gooba by 6ix9ine", or None for the liked songs - or,
                with none of those, random ones from the library.
            search_type: "track", "artist", "album" or "playlist" (a genre or mood).
            offering: Whether a download of a song Navidrome hasn't got can be offered, when only
                the song itself will do - see _find_song.

        Returns:
            The songs, at most MOST_SONGS, and what to say is playing - empty if nothing
            was found. Raises what the finders do: requests.RequestException,
            NavidromeError or ValueError, for Navidrome not being asked.
        """
        if not query:
            songs, said = self._liked_songs()
            if not songs:
                songs = self._call("getRandomSongs", size=MOST_SONGS).get("randomSongs", {}).get("song") or []
                said = "something from your library"
        elif search_type == "artist":
            songs, said = self._find_artist(query)
        elif search_type == "album":
            songs, said = self._find_album(query)
        elif search_type == "playlist":
            songs, said = self._find_genre(query)
        else:
            songs, said = self._find_song(query, offering)
        return songs[:MOST_SONGS], said

    @staticmethod
    def not_found(name: str, exact: bool = False, playlist_id: Optional[str] = None) -> Dict:
        """
        What's said when playlist_songs found none: the playlist isn't there - or, for the liked songs,
        there are none. Navidrome hasn't got it, which isn't the same as not being able to ask.
        """
        if playlist_id is None and not exact and means_liked_songs(without_shuffle(name)):
            return {"success": False, "message": NO_LIKED_SONGS, "missing": True}
        return {"success": False, "message": f"You don't have a playlist called {name}.", "missing": True}

    def playlist_songs(self, name: str, exact: bool = False, playlist_id: Optional[str] = None
                       ) -> Tuple[List[Dict], str]:
        """
        The songs to queue for one of the user's playlists, shuffled.

        Args:
            name: The playlist name as the user said it.
            exact: Whether only a playlist of just this name will do - see _find_playlist.
            playlist_id: Only the playlist of this id - see _find_playlist.

        Returns:
            The songs, at most MOST_SONGS, and the playlist's name - empty if there is
            none. Raises what songs_for does.
        """
        songs, said = self._find_playlist(name, exact, playlist_id)
        return songs[:MOST_SONGS], said

    # The last cover fetched, by its id - see _cover_art.
    _cover: Optional[Tuple[str, Tuple[bytes, str]]] = None

    def _cover_art(self, art: Optional[str]) -> Optional[Tuple[bytes, str]]:
        """
        A song's cover, by its cover id, as an image and its type - or None, without one, or if
        Navidrome couldn't be asked. The last one is kept, so the settings page only has it
        fetched once a song.
        """
        if not art:
            return None
        if self._cover is not None and self._cover[0] == art:
            return self._cover[1]
        found = self.cover_art(art)
        # Only a cover found is kept, so one which couldn't be fetched is asked for again.
        if found is not None:
            self._cover = (art, found)
        return found

    def playlist_covers(self, names: List[str]) -> Dict[str, Optional[Tuple[bytes, str]]]:
        """
        The covers of the user's playlists named - Navidrome's own, made from what's in each -
        for the Nova view's playlist tiles. One ask for the playlists, then one for each cover;
        the first which fails ends it, so a Navidrome which is down costs one wait, not one a cover.

        Returns:
            By name: the picture and its type, or None for a playlist with no cover. One which
            couldn't be read is left out.
        """
        covers: Dict[str, Optional[Tuple[bytes, str]]] = {}
        try:
            found = self._playlists()
            art = {playlist.get("name"): playlist.get("coverArt") for playlist in found}
            for name in names:
                if not art.get(name):
                    covers[name] = None
                    continue
                if not network.online():
                    raise requests.ConnectionError("No network connection")
                response = self._session.get(f"{self.url}/rest/getCoverArt",
                                             params={**self._sign_in(), "id": art[name], "size": COVER_SIZE},
                                             timeout=REQUEST_TIMEOUT)
                try:
                    response.raise_for_status()
                except requests.HTTPError:
                    # Navidrome answered, but not with this cover: the rest are still asked for.
                    continue
                kind = response.headers.get("Content-Type", "")
                covers[name] = (response.content, kind) if kind.startswith("image/") else None
        except (requests.RequestException, NavidromeError) as e:
            self._failure_message(e)
        return covers

    def playlists(self) -> List[str]:
        """The names of the user's playlists, for the settings page to offer - none if Navidrome couldn't be asked."""
        try:
            found = self._playlists()
        except (requests.RequestException, NavidromeError) as e:
            self._failure_message(e)
            return []
        return sorted({playlist["name"] for playlist in found if playlist.get("name")}, key=str.lower)


class NavidromePlayer(NavidromeChooser):
    """Finds music on Navidrome and plays it through the assistant's speaker."""

    name = "Navidrome"
    # It's on the local network, so it carries on with the internet down.
    needs_internet = False

    def __init__(self, url: str, username: str, password: str, speaker, volume):
        """
        Args:
            url: Navidrome's address, e.g. "http://navidrome.local:4533".
            username: The Navidrome user to sign in as.
            password: Its password.
            speaker: The Speaker to play through.
            volume: The VolumeControl, which keeps the music's own volume.
        """
        super().__init__(url, username, password)
        self.speaker = speaker
        self.volume = volume

        self._lock = threading.Condition()
        # What's playing and what's next, in the order it'll be played, and the
        # order it was in before any shuffling.
        self._queue: List[Dict] = []
        self._unshuffled: List[Dict] = []
        self._index = 0
        # How far into its song the playing one began, in seconds - not 0 for music
        # another player handed over part way through. See hand_over.
        self._offset = 0.0
        # Changed by anything which changes what plays next - skipping, a new
        # request - so the song which was stopped for it doesn't move the queue on
        # as well, as if it had finished by itself.
        self._turn = 0
        self._playback = None
        self._paused = False
        # While the assistant is talking, and whether the music carries on after it -
        # see pause_for_speech.
        self._talking = False
        self._resume_after = False
        self._interrupted = False
        # Whether music was asked for while the assistant talked - see asked_for.
        self._asked_while_talking = False
        # How much of the music volume it plays at - see set_share.
        self._share = 1.0
        self._repeat = "off"
        self._shuffle = False
        # Set as another player has its music now (let_go), until it plays again: the queue is kept, but it's no
        # longer the music of the house - see has_music.
        self._moved_away = False
        # When it was last paused after it had played, by the clock, for which music was heard last - see last_heard.
        self._clock = time.monotonic
        self._last_heard: Optional[float] = None
        # The last cover fetched, by its id, so the settings page only has it fetched
        # once a song - see _cover_art.
        self._cover: Optional[Tuple[str, Tuple[bytes, str]]] = None
        # Set by close, which ends _play_queue's thread. Without it, the thread waited
        # for something to play for ever, and held the whole of a satellite's old
        # session after it connected again.
        self._closed = False
        # Set when the music stopped by itself as Navidrome couldn't be reached: the song at
        # the index waits, paused, for play to carry on with it - see _play_queue.
        self._stopped = False
        # Whether ffmpeg couldn't be started, which is logged once - see _decode.
        self._ffmpeg_failed = False
        # Told why, in a sentence to say, when the music stops by itself - set by the session.
        # Called from the player's own thread, never with the lock held.
        self.on_stopped: Optional[Callable[[str], None]] = None

        threading.Thread(target=self._play_queue, daemon=True, name="navidrome").start()

    @classmethod
    def from_config(cls, config, password: Optional[str], speaker, volume) -> Optional["NavidromePlayer"]:
        """
        The Navidrome config.yaml points at, or None if it isn't set up.

        Args:
            config: Configs loaded from config.yaml - navidrome.url and username.
            password: NAVIDROME_PASSWORD from .env.
            speaker: The Speaker to play through.
            volume: The VolumeControl.

        Returns:
            A NavidromePlayer, or None without an address, a username and a password.
        """
        settings = config.section("navidrome")
        url, username = (settings.get("url") or "").strip(), (settings.get("username") or "").strip()
        if not url or not username:
            logger.warning("music.player is navidrome, but navidrome.url or navidrome.username isn't set")
            return None
        if not password:
            logger.warning("music.player is navidrome, but NAVIDROME_PASSWORD isn't in .env")
            return None
        logger.info(f"Navidrome at {url}, as {username}")
        return cls(url, username, password, speaker, volume)

    # What the assistant asks for

    def play(self, query: Optional[str] = None, search_type: Optional[str] = None, offering: bool = False) -> Dict:
        """
        Plays something, or carries on with what was playing.

        Args:
            query: What to play, e.g. "Gooba by 6ix9ine", or None to carry on - or,
                with nothing to carry on with, to play the liked songs.
            search_type: "track", "artist", "album" or "playlist" (a genre or mood).
            offering: Whether a download can be offered for a song Navidrome hasn't got - see songs_for.

        Returns:
            Dict with 'success' and a 'message' - silent when carrying on, since the
            music coming back says so.
        """
        self.asks += 1
        try:
            if not query:
                with self._lock:
                    if self._index < len(self._queue):
                        self._carry_on()
                        return {"success": True, "message": "Resumed playback", "silent": True}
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
        self._start(songs)
        logger.info(f"Playing {said} ({len(songs)} song{'s' if len(songs) != 1 else ''} queued)")
        return {"success": True, "message": f"Playing {said}"}

    def play_playlist(self, name: str, exact: bool = False, playlist_id: Optional[str] = None) -> Dict:
        """
        Plays one of the user's playlists, shuffled.

        Args:
            name: The playlist name as the user said it.
            exact: Whether only a playlist of just this name is played - see _find_playlist -
                rather than the closest to what was said.
            playlist_id: Play only the playlist of this id - Nova's own New Music, as it recorded
                the id when it made it - and say it's missing if it's gone, not look by name.
        """
        self.asks += 1
        try:
            songs, said = self.playlist_songs(name, exact, playlist_id)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            return {"success": False, "message": self._failure_message(e)}
        if not songs:
            return self.not_found(name, exact, playlist_id)
        self._start(songs)
        return {"success": True, "message": f"Playing {said}"}

    def pause(self) -> Dict:
        with self._lock:
            self._set_paused(True)
        return {"success": True, "message": "Paused", "chime": True}

    def skip(self) -> Dict:
        with self._lock:
            if self._index >= len(self._queue):
                return {"success": False, "message": "There's nothing playing to skip."}
            following = self._index + 1
            if following >= len(self._queue) and self._repeat == "all":
                following = 0
            self._jump(following)
        return {"success": True, "message": "Skipped", "silent": True}

    def previous(self) -> Dict:
        with self._lock:
            if not self._queue:
                return {"success": False, "message": "There's nothing to go back to."}
            # Once the queue has run out, the last song is the one to go back to.
            index = min(self._index, len(self._queue) - 1)
            if self._place() > RESTART_AFTER or index == 0:
                self._jump(index)
                return {"success": True, "message": "Starting it again", "silent": True}
            self._jump(index - 1)
        return {"success": True, "message": "Previous song", "silent": True}

    def restart(self) -> Dict:
        with self._lock:
            if self._index >= len(self._queue):
                return {"success": False, "message": "There's nothing playing to start again."}
            self._jump(self._index)
        return {"success": True, "message": "Starting it again", "silent": True}

    def repeat(self, mode: str) -> Dict:
        mode = "all" if mode in ("all", "context", "playlist", "album") else mode
        messages = {"off": "Repeat off", "track": "Repeating this song", "all": "Repeating everything"}
        if mode not in messages:
            return {"success": False, "message": f"I don't know how to repeat '{mode}'."}
        with self._lock:
            self._repeat = mode
        return {"success": True, "message": messages[mode], "chime": True}

    def shuffle(self, enabled: bool) -> Dict:
        """Shuffles what's still to come, or puts it back in its own order."""
        with self._lock:
            self._shuffle = enabled
            if self._index < len(self._queue):
                current = self._queue[self._index]
                if enabled:
                    rest = self._queue[self._index + 1:]
                    random.shuffle(rest)
                    self._queue = self._queue[:self._index + 1] + rest
                else:
                    self._queue = list(self._unshuffled)
                    self._index = next((index for index, song in enumerate(self._queue) if song is current), 0)
        return {"success": True, "message": "Shuffle on" if enabled else "Shuffle off", "chime": True}

    def current_track(self) -> Dict:
        with self._lock:
            if self._index >= len(self._queue):
                return {"success": False, "message": "Nothing's playing."}
            song = self._queue[self._index]
        return {"success": True, "track": song.get("title", "something"), "artist": song.get("artist", "someone")}

    def song_at(self, which: str) -> Optional[Dict]:
        """
        The song playing, or the one before it in the queue - for adding to a playlist, or liking,
        by voice. A paused song is the one playing, whoever paused it.

        Args:
            which: "this" for the song at the queue's place, "last" for the one before it - the
                song which played just before, if the queue has just moved on, or which has just
                ended, if it has run out.

        Returns:
            The song as Navidrome describes it, or None - for "this" with nothing queued, or
            the queue run out; for "last" with no song before the one playing.

        Raises:
            ValueError: If which is anything but "this" or "last".
        """
        if which not in ("this", "last"):
            raise ValueError(f"No song is called {which!r}")
        with self._lock:
            place = self._index - 1 if which == "last" else self._index
            return self._queue[place] if 0 <= place < len(self._queue) else None

    # For the settings page

    def now_playing(self) -> Optional[Dict]:
        """
        The song playing, for the settings page - None with nothing queued.

        Returns:
            Dict of its "track", "artist" and "album"; whether it's "playing" - which
            it is while paused for the assistant to talk, as it carries on after;
            its "position" and "duration" in seconds; and its "cover" id, if any.
        """
        with self._lock:
            if self._index >= len(self._queue):
                return None
            song = self._queue[self._index]
            playing = not self._paused or (self._talking and self._resume_after)
            place = self._place()
        return {"track": song.get("title") or "Something", "artist": song.get("artist") or "",
                "album": song.get("album") or "", "playing": playing, "position": round(place, 1),
                "duration": song.get("duration"), "cover": song.get("coverArt")}

    def cover(self) -> Optional[Tuple[bytes, str]]:
        """
        The cover of the song playing, as an image and its type - or None, without
        one, or if Navidrome couldn't be asked.
        """
        with self._lock:
            song = self._queue[self._index] if self._index < len(self._queue) else {}
        return self._cover_art(song.get("coverArt"))

    def get_volume(self) -> int:
        return self.volume.percent("music")

    def set_volume(self, percent) -> Dict:
        result = self.volume.set("music", percent)
        with self._lock:
            if self._playback is not None:
                self._playback.volume = self._loudness()
        return result

    def set_share(self, share: float):
        """
        Plays the music at a share of its volume from now on - turned down while a conversation goes on
        over music asked for in it, and back to all of it, 1, once that's over (see Session._let_music_play).
        The volume itself is left as it is, so a change made meanwhile is the one it comes back up to.

        Args:
            share: How much of the volume, from 0 to 1.
        """
        with self._lock:
            self._share = share
            if self._playback is not None:
                self._playback.volume = self._loudness()

    def _loudness(self) -> float:
        """How loud the music plays: its volume, at the share it's given. Called with the lock held."""
        return self.volume.get("music") * self._share

    # Making way for the assistant - see MusicHold

    def pause_for_speech(self):
        """
        Pauses the music while the assistant talks. Anything asked for meanwhile -
        a new song, the next one - waits too, so it starts once the reply is over
        rather than under it.
        """
        with self._lock:
            self._interrupted = self._index < len(self._queue) and not self._paused
            # Only music which was actually playing comes back afterwards. Music the
            # user had already stopped used to start again after the next thing they
            # said, because every conversation ended by un-pausing it.
            self._resume_after = self._interrupted
            self._asked_while_talking = False
            self._talking = True
            self._set_paused(True)

    def resume_after_speech(self):
        """Lets the music carry on, if it was playing or asked for while the assistant talked."""
        with self._lock:
            self._talking = False
            self._asked_while_talking = False
            if self._resume_after:
                self._resume_after = False
                self._set_paused(False)

    def cancel_resume(self):
        """Keeps the music paused once the assistant has finished - it was asked to pause."""
        with self._lock:
            self._resume_after = self._asked_while_talking = False

    def asked_for(self) -> bool:
        """
        Whether music has been asked for while the assistant talks - a song, a playlist, or carrying on -
        which is waiting for it to finish, rather than music which was only playing as it began. So a
        conversation, which could go on for half an hour, can let it play before it ends.
        """
        with self._lock:
            return self._talking and self._asked_while_talking

    def _carry_on(self):
        """
        Plays on - straight away, or once the assistant has finished talking. Called
        with the lock held.
        """
        if self._talking:
            self._resume_after = self._asked_while_talking = True
        else:
            self._set_paused(False)

    def was_playing(self) -> bool:
        """Whether music was playing when the user started speaking."""
        return self._interrupted

    # Moving the music to another player, and taking it from one

    def has_music(self) -> bool:
        """
        Whether there's a song to play, now or when it's carried on - playing or paused. Not one whose music has gone on
        elsewhere since: only a "play" here has that queue go on again.
        """
        with self._lock:
            return self._index < len(self._queue) and not self._moved_away

    def is_playing(self) -> bool:
        """
        Whether music is playing - which it is while held for the assistant to talk, if
        it was playing before, as it carries on after.
        """
        with self._lock:
            if not self.has_music():
                return False
            return self._interrupted if self._talking else not self._paused

    def hand_over(self) -> Optional[Dict]:
        """
        Gives up the music, to be played by another player from the same place, and stops.

        Returns:
            Dict of the "queue" and how it was "unshuffled", the "index" of the song
            playing and its "position" in seconds, and the "repeat" and "shuffle" modes - the
            lists copies, so the two players never share one. None, with no music.
        """
        with self._lock:
            state = self.handing_over()
            if state is None:
                return None
            self._queue, self._unshuffled = [], []
            # Nothing's left here to carry on after the reply, to have been playing, or to have been asked for.
            self._resume_after = self._interrupted = self._asked_while_talking = False
            self._jump(0)
        return state

    def handing_over(self) -> Optional[Dict]:
        """What hand_over gives, with the music left playing - for a phone, which takes some seconds to begin."""
        with self._lock:
            if not self.has_music():
                return None
            return {"queue": list(self._queue), "unshuffled": list(self._unshuffled), "index": self._index,
                    "position": self._place(), "repeat": self._repeat, "shuffle": self._shuffle}

    def now_at(self) -> Optional[Tuple[str, float, bool]]:
        """
        Where the music is by now: the song's id, how far into it, in seconds, and whether it is going on - not while it is
        paused, nor held for the assistant to talk. None with no music.
        """
        with self._lock:
            if not self.has_music():
                return None
            return self._queue[self._index].get("id") or "", self._place(), not self._paused

    def let_go(self):
        """Stops the music as another player has it now, keeping the queue, paused where it is."""
        with self._lock:
            self._resume_after = self._interrupted = self._asked_while_talking = False
            self._set_paused(True)
            self._moved_away = True

    def goes_on(self) -> bool:
        """Whether the music plays, or will once the assistant has finished talking - not once it was asked to pause."""
        with self._lock:
            return self.has_music() and (self._resume_after if self._talking else not self._paused)

    def is_paused(self) -> bool:
        """Whether there's music which was asked to pause - not for one whose satellite has gone, which has none."""
        with self._lock:
            return self.has_music() and not self.goes_on()

    def last_heard(self) -> Optional[float]:
        """When this music was last heard, by the clock all players go by, or None if it never was."""
        with self._lock:
            return self._clock() if self.is_playing() else self._last_heard

    def take_over(self, state: Dict) -> Dict:
        """
        Plays what another player handed over, from the same place - as _start does, so
        once the assistant has finished talking, if it's talking now.

        Args:
            state: What the other player's hand_over gave.

        Returns:
            Dict with 'success' and a 'message'.
        """
        index, position = goes_on_from(state)
        with self._lock:
            self._repeat, self._shuffle = state["repeat"], state["shuffle"]
            self._start(state["queue"], index, position, state["unshuffled"])
        return {"success": True, "message": "Playing"}

    def close(self):
        """Stops the music, for good - the player's own thread ends."""
        with self._lock:
            self._closed = True
            self._queue, self._index = [], 0
            self._jump(0)

    # Playing the queue - called with the lock held

    def _set_paused(self, paused: bool):
        if paused and not self._paused and self._index < len(self._queue):
            # Not again for music which was paused already, or a word said to Nova would make an old queue look new.
            self._last_heard = self._clock()
        self._paused = paused
        if not paused:
            self._moved_away = False
        if self._playback is not None:
            self._playback.paused = paused
        if not paused and self._stopped:
            # Carried on after Navidrome couldn't be reached: the song it stopped at is tried again.
            self._stopped = False
            self._lock.notify_all()

    def _place(self) -> float:
        """
        How far into the song at the index the music is, in seconds. Called with the lock held.

        It's where the song began as well as how far it's got, since a song which another
        player handed over part way began there: moved at 60 seconds and again 10 seconds
        later, it's at 70, not 10. A speaker which can't say how far it has got counts none
        of it as played.
        """
        playback = self._playback
        rate = getattr(playback, "sample_rate", 0)
        return self._offset + (getattr(playback, "position", 0) / rate if rate else 0.0)

    def _start(self, songs: List[Dict], index: int = 0, start: float = 0.0, unshuffled: Optional[List[Dict]] = None):
        """
        Plays these instead of whatever was queued - paused while the assistant is talking.

        Args:
            songs: The queue, in the order it's to be played.
            index: The song in it to start with.
            start: How many seconds into that song to start.
            unshuffled: The queue in its own order, if that isn't how it's to be played.
        """
        with self._lock:
            self._unshuffled = list(songs if unshuffled is None else unshuffled)
            self._queue = list(songs)
            self._moved_away = False
            self._paused = self._talking
            if self._talking:
                self._resume_after = self._asked_while_talking = True
            self._jump(index, start)

    def _jump(self, index: int, start: float = 0.0):
        """
        Plays the song at this place in the queue, stopping the one playing.

        Args:
            index: The song to play.
            start: How many seconds into it to start - only for the song jumped to, so any
                other jump, skipping or a new request, starts a song at its beginning.
        """
        self._index = index
        self._offset = max(0.0, start)
        self._turn += 1
        self._stopped = False
        if self._playback is not None:
            self._playback.stop()
            # None of the new song has played, whatever the stopped one had - see hand_over.
            self._playback = None
        self._lock.notify_all()

    def _play_queue(self):
        """Plays the queue, a song at a time, until the player's closed."""
        failures = 0
        # The first of the songs in a row which wouldn't play: the turn it was played in, and its place.
        first_failed = (0, 0)
        while True:
            with self._lock:
                while (self._index >= len(self._queue) or self._stopped) and not self._closed:
                    self._lock.wait()
                if self._closed:
                    return
                song, turn = self._queue[self._index], self._turn
                playback = self.speaker.play_stream(self._decode(song, self._offset), volume=self._loudness(),
                                                    kind="music", paused=self._paused, most_ahead=DECODE_AHEAD)
                self._playback = playback

            # Not playback.wait(), which gives up on a sound which stops moving -
            # as a paused song rightly does, for as long as it likes.
            while not playback.wait(timeout=1.0):
                pass

            if getattr(playback, "lost", False):
                # The satellite went, or couldn't be told of the song: the song didn't end, so
                # the queue isn't moved on through songs which can't be sent either, and is kept
                # with the song's place - the last the satellite said - for hand_over to give,
                # until something else is played, or it's handed over or closed.
                with self._lock:
                    while self._turn == turn and not self._closed:
                        self._lock.wait()
                continue

            # Songs in a row which wouldn't play are bad files, or Navidrome gone: it's asked
            # which before the lock is taken, as the asking can take seconds.
            unreachable = None
            if playback.duration == 0 and failures + 1 >= MOST_FAILURES:
                unreachable = self._why_unreachable()

            stopped = None
            with self._lock:
                if self._turn != turn:
                    continue
                # It finished by itself: on to the next, unless none of it played.
                failures = failures + 1 if playback.duration == 0 else 0
                if failures == 1:
                    first_failed = (turn, self._index)
                if failures >= MOST_FAILURES and unreachable:
                    # Not the songs' fault, so the queue is kept, paused at the first which
                    # wouldn't play, for play to carry on with once Navidrome is back.
                    logger.warning(f"{failures} songs in a row wouldn't play as Navidrome couldn't be reached, "
                                   f"so the music is stopped where it was")
                    if first_failed[0] == turn and first_failed[1] < len(self._queue):
                        self._index = first_failed[1]
                    self._paused = self._stopped = True
                    self._resume_after = self._interrupted = self._asked_while_talking = False
                    failures, stopped = 0, unreachable
                elif failures >= MOST_FAILURES:
                    logger.error(f"{failures} songs in a row wouldn't play, so the queue is stopped")
                    self._queue, failures = [], 0
                elif self._repeat != "track":
                    following = self._index + 1
                    self._index = 0 if following >= len(self._queue) and self._repeat == "all" else following
                if self._index < len(self._queue):
                    # Whatever plays next, even this song repeated, starts from its beginning
                    # with none of it played - see _place. A queue which has run out keeps
                    # its last song as played through, which is how previous knows to play
                    # that again rather than the one before.
                    self._offset = 0.0
                    self._playback = None
            if stopped and self.on_stopped is not None:
                try:
                    self.on_stopped(stopped)
                except Exception as e:
                    logger.error(f"Couldn't say the music had stopped: {e}")

    def _why_unreachable(self) -> Optional[str]:
        """
        Whether Navidrome can be asked anything now, for songs in a row which wouldn't play.

        Returns:
            None if it answers. If it doesn't, what to say about the music which has stopped.
        """
        try:
            self._call("ping")
            return None
        except (requests.RequestException, NavidromeError, ValueError) as e:
            self._failure_message(e)
            if isinstance(e, requests.RequestException):
                return "I can't reach Navidrome, so the music has stopped. Ask me to play once it's back."
            return "Navidrome had a problem, so the music has stopped. Ask me to play once it's back."

    def _open_song(self, song_id: str) -> requests.Response:
        """Starts downloading a song from Navidrome, as an MP3 whatever it's stored as."""
        if not network.online():
            raise requests.ConnectionError("No network connection")
        response = self._session.get(f"{self.url}/rest/stream",
                                     params={**self._sign_in(), "id": song_id, "format": "mp3", "maxBitRate": 320},
                                     timeout=REQUEST_TIMEOUT, stream=True)
        response.raise_for_status()
        if not response.headers.get("Content-Type", "").startswith("audio"):
            response.close()
            raise NavidromeError("Navidrome sent something other than audio")
        return response

    def _decode(self, song: Dict, start: float = 0.0) -> Iterator[np.ndarray]:
        """
        A song as stereo audio at the speaker's rate, a piece at a time.

        The download and the decoding are kept apart: the song downloads as fast as
        Navidrome sends it, into memory - a few megabytes - while ffmpeg only
        decodes as fast as it's played. Feeding the download straight into ffmpeg
        would hold the connection still for as long as the music was paused, and
        Navidrome would give up on it.

        Args:
            song: The song to play.
            start: How many seconds into it to start, for music handed over part way. It's
                asked of ffmpeg after the input, which skips what's before as it decodes it,
                since a download isn't something it could jump about in.
        """
        response = ffmpeg = messages = None
        try:
            response = self._open_song(song["id"])
            seek = ["-ss", f"{start:.3f}"] if start > 0 else []
            # What ffmpeg says goes to a file, not a pipe: a badly damaged song has it say
            # a line or two for every bad frame, and once a pipe nobody reads till the end
            # was full, ffmpeg waited on it, the music stopped with no word, and the song's
            # threads and ffmpeg were never freed.
            messages = tempfile.TemporaryFile()
            try:
                ffmpeg = subprocess.Popen(
                    ["ffmpeg", "-loglevel", "error", "-i", "pipe:0", *seek, "-f", "f32le", "-ac", "2",
                     "-ar", str(self.speaker.sample_rate), "pipe:1"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=messages)
            except OSError as e:
                # Missing, most likely: no fault of Navidrome's, which it was logged as. Once, as
                # every song after it fails the same way.
                if not self._ffmpeg_failed:
                    self._ffmpeg_failed = True
                    logger.error(f"Couldn't start ffmpeg, which plays Navidrome's music: {e}")
                return
            downloaded: "queue.Queue[Optional[bytes]]" = queue.Queue()
            threading.Thread(target=self._download, args=(response, downloaded), daemon=True,
                             name="navidrome-download").start()
            threading.Thread(target=self._pass_on, args=(downloaded, ffmpeg.stdin), daemon=True,
                             name="navidrome-decode").start()

            frame = 8  # two channels of four-byte samples
            leftover = b""
            decoded = False
            while True:
                data = os.read(ffmpeg.stdout.fileno(), 65536)
                if not data:
                    break
                data = leftover + data
                whole = len(data) - len(data) % frame
                leftover = data[whole:]
                if whole:
                    decoded = True
                    yield np.frombuffer(data[:whole], dtype="<f4").reshape(-1, 2)
            if not decoded:
                ffmpeg.wait()
                messages.seek(0)
                logger.error(f"Couldn't play '{song.get('title')}': "
                             f"{messages.read(2000).decode(errors='replace').strip()}")
        except (requests.RequestException, NavidromeError, OSError) as e:
            self._failure_message(e)
        finally:
            if ffmpeg is not None:
                if ffmpeg.poll() is None:
                    ffmpeg.kill()
                ffmpeg.wait()
                ffmpeg.stdout.close()
            if messages is not None:
                messages.close()
            if response is not None:
                response.close()

    @staticmethod
    def _download(response: requests.Response, into: "queue.Queue[Optional[bytes]]"):
        """Downloads a song into memory as fast as Navidrome sends it."""
        try:
            for chunk in response.iter_content(65536):
                into.put(chunk)
        except (requests.RequestException, OSError, ValueError) as e:
            logger.warning(f"A song stopped downloading part way: {type(e).__name__}")
        finally:
            into.put(None)

    @staticmethod
    def _pass_on(downloaded: "queue.Queue[Optional[bytes]]", into):
        """Hands the download to ffmpeg as fast as it decodes it."""
        try:
            while (chunk := downloaded.get()) is not None:
                into.write(chunk)
        except (BrokenPipeError, ValueError, OSError):
            # ffmpeg was stopped - the song was skipped.
            pass
        finally:
            try:
                into.close()
            except OSError:
                pass
