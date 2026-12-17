"""
SoulSync Module.

Asks SoulSync for a song or an album Navidrome hasn't got, and how it's getting on.
SoulSync finds music on Soulseek, tags it and files it straight into the folder
Navidrome scans, so a download needs no moving. Nothing here plays or deletes a file.

Both go on SoulSync's wishlist, which is what files a download into the library -
its REST API's own song request only downloads, and leaves the file where it landed.
A song goes through the REST API: a search for the track, the one pick_track chooses
put on the wishlist, and the wishlist started. An album goes through its MCP server,
since the REST API has no album request: find_album searches for it, request_album
puts its tracks on the wishlist, and process_wishlist starts them downloading now
rather than at the wishlist's next run. SoulSync gives no id to follow either by, so
whether one has come down is for Navidrome to say.

For a clean song swapped for another copy (docs/decisions/0022), unwish takes a
request back off the wishlist, and SoulSyncAdmin makes SoulSync forget a file Nova
set aside - only its own row for it, never the file.
"""

import difflib
import logging
import posixpath
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import requests

from voice_assistant import network
from voice_assistant.navidrome import (BRACKETED, CLEAN_VERSIONS, CREDIT_WORDS, DASH, VERSIONS, artist_likeness,
                                       is_clean, likeness, normalise)

# Logger setup
logger = logging.getLogger(__name__)

# Seconds to wait for SoulSync's REST API, which only notes a request and answers.
REQUEST_TIMEOUT = 10

# The wishlist is read this many songs a page (SoulSync's most), and no more than this many
# pages: it held 10 songs on 17 December.
WISHLIST_PAGE_ROWS = 200
WISHLIST_PAGES = 10

# Seconds to wait for its search for a song, which asks Deezer, beyond the local
# network, before it answers - as find_album asks MusicBrainz.
SEARCH_TIMEOUT = 30

# Seconds to wait for its MCP tools: find_album searches MusicBrainz, beyond the
# local network, before it answers.
MCP_TIMEOUT = 30

# The most bytes of a picture that is taken, and the kinds of picture that are: a
# stats picture is for a phone's screen, so half a megabyte is plenty, and anything
# else - a page, an SVG, which can hold a script - is not a picture to pass on.
PICTURE_MOST = 512 * 1024
PICTURE_TYPES = ("image/jpeg", "image/png", "image/webp")

# How many songs a search is asked for: enough for pick_track to find the one asked
# for past the live and demo versions. "Gary Numan - M.E." found the studio one,
# then live and demo ones.
SEARCH_LIMIT = 10

# How many songs a search for a list is asked for: the most SoulSync's Deezer gave a
# page of in the live check (limit 24 gave 24), which Nova pages through itself.
SEARCH_MOST = 24

# The providers SoulSync's watchlist keeps an artist's id for, as it names them, each with its column in a
# watchlist row and in a library artist, in the order its own add of library artists tries them
# (core/watchlist/source_picker.py, as read on 16 November). Amazon's is left out, as its scan never uses it.
PROVIDERS = (("spotify", "spotify_artist_id", "spotify_artist_id"),
             ("itunes", "itunes_artist_id", "itunes_artist_id"),
             ("deezer", "deezer_artist_id", "deezer_id"),
             ("discogs", "discogs_artist_id", "discogs_id"),
             ("musicbrainz", "musicbrainz_artist_id", "musicbrainz_id"))

# Why a song is on SoulSync's wishlist, as its own page shows.
WISHLIST_REASON = "Asked for by voice through Nova"

# How many albums find_album is asked for - the most it takes - so pick_album has
# every edition to choose from, past the clean and deluxe ones. A popular album
# has many: Thriller had eight releases of the album and two of the single.
FIND_ALBUM_LIMIT = 25

# Where SoulSync is set up, said after "... needs SoulSync, which isn't set up." by everything which
# needs it, so that each says the same: its address is a row in Music.
SET_UP = "Add its address on the settings page, under Music, and its key under Keys."

# The reasons said after "I couldn't download X."
NOT_ANSWERING = "I can't reach SoulSync right now."
# An error with no message of SoulSync's own, or an answer that isn't SoulSync's: its REST API switched off, its
# address pointing at something else, or SoulSync failing.
ANSWERED_WITH_ERROR = ("SoulSync answered with an error, so its address on the settings page, under Music, "
                       "and its API switch need checking.")
# An address requests can't ask at all - malformed - or https to a SoulSync which answers plain http.
ADDRESS_WRONG = "SoulSync's address on the settings page, under Music, doesn't look right."
# Spoken, so each names a key as the settings page's Keys do, never by its name in .env - in the one shape
# every refused key, token and password is said in (see home_assistant.TOKEN_REFUSED).
KEY_REFUSED = "SoulSync didn't accept my key. Check it on the settings page, under Keys."
NOT_FOUND = "SoulSync couldn't find it."
MCP_OFF = "SoulSync's MCP server is off, so it can't download albums. Turn it on in SoulSync's settings."

# The reasons a swap couldn't make SoulSync forget a song, listed with it on the settings page.
ADMIN_REFUSED = ("SoulSync didn't accept Nova's admin profile. Check the SoulSync admin password on the settings "
                 "page, under Keys.")
ADMIN_NOT_ALLOWED = "SoulSync didn't let Nova's admin profile remove a song, so it needs admin rights."
NOT_FORGOTTEN = "SoulSync couldn't forget the song's old copy."
NOT_IN_MUSIC_FOLDER = "Nova couldn't tell SoulSync which file it was."

# Words which, anywhere in a note on an album's edition, say it's had the swearing
# taken out - see _is_clean_edition.
CLEAN_EDITION_WORDS = CLEAN_VERSIONS

# The versions of an album which aren't the one asked for unless they're named.
OTHER_VERSIONS = tuple(version for version in VERSIONS if version not in CLEAN_VERSIONS)

# The versions of a song which aren't the one asked for unless they're named: an
# album's (a demo among them - a search for M.E. found "M.E. (Demo Version)" as well
# as the studio one) and an unplugged one. A part ending in "mix" is one too: see
# _another_version.
SONG_VERSIONS = OTHER_VERSIONS + ("unplugged",)

# The parts which name the song itself, not another version of it: on an electronic
# release, "Strobe (Original Mix)" is the original.
ORIGINALS = ("original mix", "original version")

# How version_label shows each of SONG_VERSIONS, as a short capitalised word.
LABELS = {"live": "Live", "remix": "Remix", "acoustic": "Acoustic", "instrumental": "Instrumental",
          "sped up": "Sped up", "slowed": "Slowed", "karaoke": "Karaoke", "demo": "Demo",
          "unplugged": "Unplugged"}

# How a part which credits another artist starts, once normalised - never a version,
# whatever the artist is called: "(with Little Mix)", "(feat. Live Wire)".
CREDITS = ("feat ", "ft ", "featuring ", "with ")

# The words which, in a bracketed or dashed part of a song's title, say only which release it
# came from - "(2011 Remaster)", "- Remastered 2009", "[Deluxe Edition]", "(Bonus Track)" -
# which a library's tags may leave out, and no voice request would say: see spoken_title.
EDITION_WORDS = ("remaster", "remastered", "deluxe", "bonus track")

# The words which, ending a version's part, tell nothing apart - "(Acoustic Version)" is the
# acoustic one, as "(Acoustic)" is - as navidrome's CLEAN_TAILS has them after a clean word.
FILLER_WORDS = ("album", "version", "edit", "edition")

# How alike an artist's name must be to the one asked for (difflib's ratio, from 0 to
# 1) to be taken for a mishearing of it - and then only for exactly the title asked
# for. Speech to text heard Gunna as "Gunner", which is 0.73; Mac Miller is 0.26 from
# Fleetwood Mac.
CLOSE_SPELLING = 0.7


# The reasons above which say "I" or "my", as each reads where it is kept or shown and nobody is speaking: a
# swap's reason on the page's Clean songs lists, the listening stats' problem in Home Assistant, the music
# search's status. Said aloud they stay as they are, and what compares a reason compares the said one.
SHOWN = {NOT_ANSWERING: "Nova can't reach SoulSync right now.",
         KEY_REFUSED: "SoulSync didn't accept Nova's key. Check it on the settings page, under Keys."}


def as_shown(reason: Optional[str]) -> Optional[str]:
    """
    Args:
        reason: A reason as it's said aloud - or any other sentence, or None.

    Returns:
        It as it's shown: SHOWN's form for a reason which says "I" or "my", else as it was given.
    """
    return SHOWN.get(reason, reason) if isinstance(reason, str) else reason


class SoulSyncError(Exception):
    """SoulSync couldn't be asked, or couldn't do what it was asked."""

    def __init__(self, reason: Optional[str] = None):
        """
        Args:
            reason: The sentence to say after "I couldn't download X.", or None if
                there's nothing more useful to say than that.
        """
        super().__init__(reason or "SoulSync failed")
        self.reason = reason


@dataclass
class SongRequest:
    """
    A song SoulSync found for what was asked for.

    Attributes:
        title: Its title as SoulSync has it - "endless" for "Endless".
        artist: Its first artist as SoulSync has it - "Gunna" for a misheard
            "Gunner" - or None if it gave none.
        track: The track as SoulSync's search found it, for its wishlist.
    """

    title: str
    artist: Optional[str]
    track: Dict


@dataclass
class AlbumRequest:
    """
    An album SoulSync was asked for.

    Attributes:
        id: SoulSync's id for the request, to follow it by - None, as it gives none.
        tracks: The titles of the album's tracks, as SoulSync gave them - empty, as
            it gives only how many there are.
        track_count: How many tracks SoulSync said the album has.
        queued: How many of them it queued to download - not the ones it already
            had, or was already getting. Those are what's waited for: with two of
            Rumours' eleven in the library, nine is all of it.
    """

    id: Optional[str]
    tracks: List[str]
    track_count: int
    queued: int


def _said(message: Any) -> str:
    """
    SoulSync's own words as a reason, with one full stop: "Nobody had it" ->
    'SoulSync said: Nobody had it.' Whatever it gave is read as text, so an error
    which comes as a number still ends in an answer: 42 -> 'SoulSync said: 42.'
    """
    message = str(message).strip()
    return f"SoulSync said: {message}" + ("" if message.endswith((".", "!", "?")) else ".")


def _names(text: str, words: str) -> bool:
    """Whether text has the word or words, whole: "inexplicit" has no "explicit"."""
    return f" {words} " in f" {normalise(text)} "


def _parts(title: str) -> List[str]:
    """
    Each bracketed or dashed part of a title - after a hyphen, an en dash or an em
    dash alike: "M.E. (Live 79)" -> ["Live 79"]. Each dashed part is one of its own,
    so a credit can't hide a version after it: "Gooba - feat. X - Live" -> ["feat. X",
    "Live"]. A dashed part is read without its own brackets, which are parts of their
    own: "Song - Extended Mix (feat. X)" -> ["feat. X", "Extended Mix"], a mix, as it
    wouldn't end in "mix" with its credit after it.
    """
    parts = [text for brackets in BRACKETED.findall(title) for text in brackets if text]
    dashed = [BRACKETED.sub("", part).strip() for part in DASH.split(title)[1:]]
    return parts + [part for part in dashed if part]


def _edition_notes(candidate: Dict) -> List[str]:
    """
    What says which edition an album find_album found is: its MusicBrainz
    disambiguation, a free note such as "clean, deluxe edition", and each bracketed
    or dashed part of its title. Each is read on its own, so a ")" in the
    disambiguation can't run into the title's brackets.
    """
    return _parts(candidate.get("title") or "") + [str(candidate.get("disambiguation") or "")]


def _is_clean_edition(candidate: Dict) -> bool:
    """
    Whether an album find_album found has had the swearing taken out. A clean word
    anywhere in a note on the edition counts - "Clean Edition", "clean / Target
    exclusive" - unlike in a track's title, where version_of takes "(feat. Clean
    Bandit)" for a credit.
    """
    return any(_names(note, word) for note in _edition_notes(candidate) for word in CLEAN_EDITION_WORDS)


def _version(candidate: Dict) -> Optional[str]:
    """
    Which other version of an album find_album found is - "live", "remix" and so on,
    as VERSIONS names them - from its edition notes, or from MusicBrainz's secondary
    types, which is where it says an album is live or a remix album.
    """
    notes = _edition_notes(candidate) + [str(kind) for kind in candidate.get("secondary_types") or []]
    return next((version for version in OTHER_VERSIONS if any(_names(note, version) for note in notes)), None)


def pick_album(candidates: List[Dict], title: str, artist: Optional[str]) -> Optional[Dict]:
    """
    The album find_album found which is the one asked for - never a clean edition,
    and a live album, a remix album or the like only when the title asked names it.
    Of the rest, the closest is scored as navidrome.best scores. Among equals, an
    album comes before a single or an EP of the same name - "Thriller" is both - then
    an edition MusicBrainz notes as explicit, then the earliest, since SoulSync lists
    its best guesses first.

    Args:
        candidates: Albums as find_album lists them, each with its title, artists,
            type, disambiguation and secondary types.
        title: The album as asked for.
        artist: Its artist, or None if only the title was given.

    Returns:
        One of the candidates, or None if none of them will do.
    """
    scored = []
    for index, candidate in enumerate(candidates):
        version = _version(candidate)
        if _is_clean_edition(candidate) or (version and not _names(title, version)):
            continue
        title_score = likeness(candidate.get("title") or "", title)
        # Each artist on their own, and - for "Jay-Z and Kanye West", whom MusicBrainz
        # lists as two - all of them together.
        names = [str(name) for name in candidate.get("artists") or []]
        names += [" ".join(names)] if len(names) > 1 else []
        artist_score = max((artist_likeness(name, artist) for name in names), default=0) if artist else 0
        # Asked for by an artist, an album is theirs only with every word of their
        # name, as navidrome's _asked_for has it - Mac Miller's isn't Fleetwood
        # Mac's. Downloaded, an album nobody asked for would be in the library for good.
        if not title_score or (artist and artist_score < 2):
            continue
        is_album = str(candidate.get("type") or "").lower() == "album"
        explicit = any(_names(note, "explicit") for note in _edition_notes(candidate))
        scored.append(((title_score * 2 + artist_score, is_album, explicit, -index), candidate))
    return max(scored, key=lambda scored_candidate: scored_candidate[0])[1] if scored else None


def _name_of(value: Any) -> str:
    """
    A name SoulSync gives either as it is or as a dict with a "name" - as an album
    comes from Deezer as a string, and from other sources as a dict.
    """
    if isinstance(value, dict):
        value = value.get("name")
    return str(value) if value else ""


def _artists(track: Dict) -> List[str]:
    """The names of a track's artists, as SoulSync's search lists them."""
    return [name for name in map(_name_of, track.get("artists") or []) if name]


def _spelt_like(name: str, artist: str) -> bool:
    """Whether an artist's name is spelt closely enough like the one asked for to be a mishearing of it."""
    return difflib.SequenceMatcher(None, normalise(name), normalise(artist)).ratio() >= CLOSE_SPELLING


def _versions_named(part: str) -> List[str]:
    """
    The versions a part of a song's name, or of its album's, names: each of SONG_VERSIONS
    it names, or if none, the part itself when it ends in "mix", as "Extended Mix" and
    "Club Mix" do. An original mix, or an original version, is no version at all - see
    ORIGINALS - and nor is a credit, however its artist is called - see CREDITS.

    Args:
        part: One bracketed or dashed part, as _parts has it.

    Returns:
        The versions, normalised, in SONG_VERSIONS' order; none for a part which names none.
    """
    words = normalise(part)
    if words in ORIGINALS or words.startswith(CREDITS):
        return []
    versions = [version for version in SONG_VERSIONS if _names(words, version)]
    if not versions and words.endswith("mix"):
        versions = [words]
    return versions


def _another_version(parts: List[str], title: str) -> bool:
    """
    Whether a part of a song's name, or of its album's, says it's a version other than
    the one asked for: one of SONG_VERSIONS, or a mix - a part ending in "mix", as
    "Extended Mix" and "Club Mix" do - which the title asked doesn't name. A remix is
    a remix by any name, so "remix" asked for takes "(Made Up Remix)", but a mix has to
    be named as it is: "Blue Monday extended mix" isn't its club mix. An original mix,
    or an original version, is no other version at all - see ORIGINALS - and nor is
    a credit, however its artist is called - see CREDITS.

    Args:
        parts: The bracketed and dashed parts of the song's name and its album's.
        title: The song as asked for.
    """
    return any(not _names(title, version) for part in parts for version in _versions_named(part))


def version_label(track: Dict) -> Optional[str]:
    """
    Which version of a song a track from SoulSync's search is, for a list to show: read
    from its name and its album's as _another_version reads them. A part naming several
    versions gives the first of SONG_VERSIONS it names ("Live Acoustic" is "Live").

    Args:
        track: The track as the search lists it, its album a plain string or a dict.

    Returns:
        A short capitalised word - "Live", "Sped up", or a mix's own words, "Extended Mix" -
        or None for the plain song, a credit, or an original mix.
    """
    for part in _parts(_name_of(track.get("name"))) + _parts(_name_of(track.get("album"))):
        versions = _versions_named(part)
        if versions:
            return LABELS.get(versions[0]) or versions[0].title()
    return None


def spoken_title(title: str) -> str:
    """
    A song's title as voice would ask for it, from the full one SoulSync's search gave: its
    own words, without a credit, a remaster's part or an original mix's. A Get is requested,
    waited on and looked for in Navidrome by this, as a voice request is by the words said, so
    the two meet, and a copy tagged without the credit is still found: "Song One (feat. Artist
    Two)" and "Song One - 2011 Remaster" are "Song One", "Song One feat. Artist Two" is "Song
    One". A version keeps its own words, as they tell one remix or live take from another:
    "Song One (Made Up Remix) [feat. Artist Two]" is "Song One Made Up Remix", and a copy
    tagged "Song One (Other Remix)" isn't it; "Song One (Made Up ft. Artist Two Remix)" is
    "Song One Made Up Remix" too, "Song One (Live ft. Artist Two Remix)" is "Song One Live
    Remix", and "Song One (Acoustic Version)" is "Song One Acoustic". Only a version part which also names an edition
    is cut to its version's word: "Song One - Live at the Arena / 2011 Remaster" is "Song One
    Live". Any other part stays, as it may be what tells two songs apart.

    Args:
        title: The title as SoulSync has it.

    Returns:
        The shorter title, or the title as it was if nothing of its own would be left.
    """
    # The words before any bracket or spaced dash, cut at an unbracketed credit, as
    # navidrome's _own_words cuts them - but as written, for anything said of it.
    own = DASH.split(BRACKETED.sub("", title), 1)[0].split()
    words = own[:next((index for index, word in enumerate(own) if index and normalise(word) in CREDIT_WORDS),
                      len(own))]
    for part in _parts(title):
        versions = _versions_named(part)
        edition = any(_names(part, word) for word in EDITION_WORDS)
        if versions and edition:
            # Its own words are tangled with the edition's, so only the version's word is kept.
            words.append(LABELS.get(versions[0]) or versions[0].title())
        elif versions:
            # Its own words, as far as any credit in it: "Made Up Remix", "Live at the Arena".
            said = part.split()
            kept = said[:next((index for index, word in enumerate(said)
                               if index and normalise(word) in CREDIT_WORDS), len(said))]
            # Without a closing "Version" or the like, while what's left still names the version.
            while len(kept) > 1 and normalise(kept[-1]) in FILLER_WORDS and _versions_named(" ".join(kept[:-1])):
                kept.pop()
            # A version's word the cut at a credit dropped is put back - "Made Up ft. Artist Two
            # Remix" is "Made Up Remix", "Live ft. Artist Two Remix" is "Live Remix" - else a
            # held "(Live)" would count as had. In the order the part has them. A mix (the whole
            # part, not a word of LABELS) is put back as its last word only when nothing's named.
            named = _versions_named(" ".join(kept))
            lost = sorted((version for version in versions
                           if version not in named and (version in LABELS or not named)),
                          key=lambda version: normalise(part).find(version))
            kept.extend(LABELS.get(version) or said[-1] for version in lost)
            words.extend(kept)
        elif not (normalise(part) in ORIGINALS or normalise(part).startswith(CREDITS) or edition):
            words.append(part.strip())
    return " ".join(words) or title


def is_clean_track(track: Dict) -> bool:
    """
    Whether a track from SoulSync's search is a clean version, as navidrome reads a track
    in the library - by its title or its album's - and as pick_track does.

    Args:
        track: The track as the search lists it, its album a plain string or a dict.
    """
    return is_clean({"title": _name_of(track.get("name")), "album": _name_of(track.get("album"))})


def pick_track(candidates: List[Dict], title: str, artist: Optional[str]) -> Optional[Dict]:
    """
    The song SoulSync's search found which is the one asked for. It has every word of
    the title, and isn't a clean version, nor a live one, a remix, a demo, a mix or the
    like unless the title asked names it - by its own name or its album's, as a plain
    "M.E." on a live album is live. Asked for by an artist, it's theirs, with every word
    of their name, as an album is - or, with exactly the title asked for, by a name
    spelt closely like it, as speech to text heard Gunna as "Gunner".

    Of those, with only a title asked for, the first in SoulSync's order of its best
    guesses is taken: an exact title further down may be a cover, or another act's
    song. With an artist, it's taken in passes, the first of the earliest in SoulSync's
    order: the artist's own with exactly the title, then theirs with more words to it,
    then a close spelling. So Fleetwood Mac's own "Dreams" is taken over "Fleetwood
    Bac"'s listed above it, and Gunna's "endless" over his "Endless Love". Downloaded,
    a song nobody asked for would be in the library for good.

    Args:
        candidates: Songs as SoulSync's search lists them, each with its name,
            artists and album.
        title: The song as asked for.
        artist: Its artist, or None if only the title was given, when anyone's will do.

    Returns:
        One of the candidates, or None if none of them will do.
    """
    # Each candidate which will do at all, with whether its title is exactly the one
    # asked for, whether it's the artist's own, and whether it's by a close spelling.
    usable = []
    for candidate in candidates:
        name, album = _name_of(candidate.get("name")), _name_of(candidate.get("album"))
        title_score = likeness(name, title)
        if title_score < 2 or _another_version(_parts(name) + _parts(album), title):
            continue
        # As navidrome reads a track in the library: its title or its album's naming a clean version.
        if is_clean_track(candidate):
            continue
        if not artist:
            return candidate
        # Each artist on their own, and all of them together, as pick_album has it.
        names = _artists(candidate)
        names += [" ".join(names)] if len(names) > 1 else []
        theirs = any(artist_likeness(found, artist) >= 2 for found in names)
        misheard = any(_spelt_like(found, artist) for found in names)
        usable.append((candidate, title_score == 3, theirs, misheard))
    # A close spelling only ever with exactly the title, so a guess at the artist and a
    # guess at the title never make a song nobody asked for.
    for will_do in (lambda exact, theirs, misheard: exact and theirs,
                    lambda exact, theirs, misheard: theirs,
                    lambda exact, theirs, misheard: exact and misheard):
        for candidate, exact, theirs, misheard in usable:
            if will_do(exact, theirs, misheard):
                return candidate
    return None


def _ask(send: Callable, url: str, timeout: float, quiet: bool = False, **request) -> Tuple[int, Any]:
    """
    One request to SoulSync, through a session's post, get, patch or delete.

    Args:
        send: The session's method, e.g. session.post.
        url: Where on SoulSync, in full.
        timeout: Seconds to wait for its answer.
        quiet: Whether a failure is logged only for debugging, for a request asked again
            and again whose caller logs a failure itself.
        request: What goes with it, e.g. json={...} or params={...}.

    Returns:
        The status code, and the JSON SoulSync answered with - None if it wasn't JSON.

    Raises:
        SoulSyncError: If SoulSync couldn't be reached.
    """
    try:
        # On the local network, so it's still asked with only the internet down,
        # but not with no network at all - see NavidromeLibrary._call.
        if not network.online():
            raise requests.ConnectionError("No network connection")
        response = send(url, timeout=timeout, **request)
    except requests.RequestException as e:
        # Only the kind of error, never the error itself, which can hold the
        # request - and with it the key or the admin's password.
        logger.log(logging.DEBUG if quiet else logging.ERROR, f"SoulSync request failed: {type(e).__name__}")
        # An SSLError is a ConnectionError too, but SoulSync answered: not the way its address said.
        if isinstance(e, requests.exceptions.SSLError):
            raise SoulSyncError(ADDRESS_WRONG) from None
        raise SoulSyncError(NOT_ANSWERING if isinstance(e, (requests.ConnectionError, requests.Timeout))
                            else ADDRESS_WRONG) from None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def _utc_seconds(stamp: Any) -> Optional[float]:
    """
    A time SoulSync gave - "2026-12-17 12:08:44" or "2026-12-17T12:08:44", UTC when it says
    no zone - in seconds since the epoch, or None if there isn't one or it can't be read.
    """
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


class SoulSync:
    """Asks SoulSync for songs and albums, and how they're getting on."""

    def __init__(self, url: str, key: str):
        """
        Args:
            url: SoulSync's address, e.g. "http://soulsync.local:8008".
            key: Its API key, SOULSYNC_API_KEY - one with admin scope, as a key that
                can only read can't request anything.
        """
        self.url = url.rstrip("/")
        self._session = requests.Session()
        self._session.headers["Authorization"] = f"Bearer {key}"

    @classmethod
    def from_config(cls, config, key: Optional[str]) -> Optional["SoulSync"]:
        """
        The SoulSync config.yaml points at, or None if it isn't set up.

        Args:
            config: Configs loaded from config.yaml - soulsync.url.
            key: SOULSYNC_API_KEY from .env.

        Returns:
            A SoulSync, or None without both an address and a key.
        """
        url, key = (config.section("soulsync").get("url") or "").strip(), (key or "").strip()
        if not url or not key:
            if url or key:
                logger.warning("Downloading music needs both soulsync.url and SOULSYNC_API_KEY, and only one is set")
            return None
        return cls(url, key)

    # Talking to SoulSync

    def _send(self, path: str, timeout: float, body: Dict, quiet: bool = False) -> Tuple[int, Any]:
        """
        One request to SoulSync: a POST of the body, as nearly everything Nova asks of
        it is. The errors, and what is logged, are as _ask has them.

        Args:
            path: Where on SoulSync, e.g. "/api/v1/wishlist".
            timeout: Seconds to wait for its answer.
            body: The JSON to post.
            quiet: As for _ask.

        Returns:
            The status code, and the JSON SoulSync answered with - None if it wasn't JSON.

        Raises:
            SoulSyncError: If SoulSync couldn't be reached.
        """
        return _ask(self._session.post, f"{self.url}{path}", timeout, quiet, json=body)

    def _get(self, path: str, timeout: float, params: Dict, quiet: bool = False) -> Tuple[int, Any]:
        """
        One read from SoulSync: a GET with query parameters, as its stats are asked for.
        Everything else is as _send has it.

        Args:
            path: Where on SoulSync, e.g. "/api/stats/cached".
            timeout: Seconds to wait for its answer.
            params: The query, e.g. {"range": "7d"}.
            quiet: As for _ask.

        Returns:
            The status code, and the JSON SoulSync answered with - None if it wasn't JSON.

        Raises:
            SoulSyncError: If SoulSync couldn't be reached.
        """
        return _ask(self._session.get, f"{self.url}{path}", timeout, quiet, params=params)

    @staticmethod
    def _read(status: int, answer: Any, quiet: bool = False) -> Dict:
        """
        What SoulSync answered, if it wasn't an error. However it was asked, an
        error is in "error": a code and a message, from the REST API or JSON-RPC, or
        now and then a plain string. A 403 is a key it knows but won't let do this -
        one which can only read - so it's the key to check, as for a 401.

        Args:
            status: The status code it answered with.
            answer: The JSON it answered with, or None.
            quiet: As for _ask.

        Raises:
            SoulSyncError: If it was an error.
        """
        level = logging.DEBUG if quiet else logging.ERROR
        error = answer.get("error") if isinstance(answer, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if status in (401, 403) or code == "AUTH_REQUIRED":
            logger.log(level, "SoulSync refused its key")
            raise SoulSyncError(KEY_REFUSED)
        if status >= 400 or error or not isinstance(answer, dict) or answer.get("success") is False:
            message = error.get("message") if isinstance(error, dict) else error if isinstance(error, str) else None
            logger.log(level, f"SoulSync answered with an error: HTTP {status}" + (f", {code}" if code else ""))
            if message:
                raise SoulSyncError(_said(message))
            raise SoulSyncError(ANSWERED_WITH_ERROR if status >= 400 or not isinstance(answer, dict) else None)
        return answer

    def _mcp(self, tool: str, arguments: Dict) -> Dict:
        """
        Calls one of SoulSync's MCP tools. Its MCP server answers each POST with
        one JSON-RPC reply, with no session to start first.

        Args:
            tool: The tool's name, e.g. "find_album".
            arguments: What it's called with.

        Returns:
            The tool's structuredContent.

        Raises:
            SoulSyncError: If it couldn't be called, or the tool failed.
        """
        status, answer = self._send("/mcp", MCP_TIMEOUT, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                          "params": {"name": tool, "arguments": arguments}})
        if status == 404:
            logger.error("SoulSync's MCP server is switched off")
            raise SoulSyncError(MCP_OFF)
        result = self._read(status, answer).get("result")
        if not isinstance(result, dict):
            logger.error(f"SoulSync's {tool} answered without a result")
            raise SoulSyncError()
        if result.get("isError"):
            text = " ".join(str(part.get("text") or "") for part in result.get("content") or []
                            if isinstance(part, dict)).strip()
            logger.error(f"SoulSync's {tool} failed")
            raise SoulSyncError(_said(text) if text else None)
        content = result.get("structuredContent")
        return content if isinstance(content, dict) else {}

    # What the listening stats read

    def stats(self, path: str, **params) -> Dict:
        """
        One of SoulSync's stats answers, which its own Stats page is drawn from.

        Args:
            path: Where on SoulSync, e.g. "/api/stats/cached".
            params: The query, e.g. range="7d".

        Returns:
            What it answered, as _read has it.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or answered with an error.
        """
        return self._read(*self._get(path, REQUEST_TIMEOUT, params))

    def _is_mine(self, url: str) -> bool:
        """Whether an absolute address is SoulSync's own: the same scheme, host and port as its address."""
        theirs, mine = urlsplit(url), urlsplit(self.url)
        ports = {"http": 80, "https": 443}
        return (theirs.scheme == mine.scheme and theirs.hostname is not None and theirs.hostname == mine.hostname
                and (theirs.port or ports.get(theirs.scheme)) == (mine.port or ports.get(mine.scheme)))

    def picture(self, url: str) -> Optional[Tuple[bytes, str]]:
        """
        A picture from the stats - an artist's, as SoulSync's page shows it - fetched
        with the key, which SoulSync wants for a picture too. The stats give its address
        as a path on SoulSync, "/api/navidrome/cover/<id>", as recorded on 15 November.

        It is taken only from SoulSync itself, as a path or as an absolute address with
        its scheme, host and port, so a stats answer can't make Nova send its key
        anywhere else; it is never followed to another address; and only a JPEG, PNG or
        WebP of PICTURE_MOST bytes or fewer is passed on.

        Args:
            url: The picture's address as the stats give it.

        Returns:
            The picture's bytes and content type, or None if it isn't SoulSync's, isn't
            there, isn't a picture or is too big. Never raises: a picture missing leaves
            the stats as they are.
        """
        try:
            if isinstance(url, str) and url.startswith("/") and not url.startswith("//"):
                url = f"{self.url}{url}"
            elif not isinstance(url, str) or not self._is_mine(url):
                return None
            if not network.online():
                return None
            # Not followed on a redirect, which could lead anywhere the key should not go.
            response = self._session.get(url, timeout=REQUEST_TIMEOUT, stream=True, allow_redirects=False)
            try:
                kind = str(response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if response.status_code != 200 or kind not in PICTURE_TYPES:
                    return None
                content = b""
                for chunk in response.iter_content(64 * 1024):
                    content += chunk
                    if len(content) > PICTURE_MOST:
                        return None
                return content, kind
            finally:
                response.close()
        except Exception as e:
            # Only the kind of error, as for a request: the address could hold the key's place.
            logger.warning(f"A SoulSync picture couldn't be fetched: {type(e).__name__}")
            return None

    # Following artists, so SoulSync's watchlist downloads their new releases

    def watched_artists(self) -> List[Dict]:
        """
        Every artist on SoulSync's watchlist.

        Returns:
            Each row as GET /api/watchlist/artists gives it: its own "id", "artist_name", and an id of
            each provider SoulSync has one for, by the watchlist columns in PROVIDERS.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or didn't give the list.
        """
        artists = self._read(*self._get("/api/watchlist/artists", REQUEST_TIMEOUT, {})).get("artists")
        if not isinstance(artists, list):
            logger.error("SoulSync's watchlist answered without its artists")
            raise SoulSyncError()
        return [artist for artist in artists if isinstance(artist, dict)]

    def library_artist(self, artist_id: str) -> Optional[Dict]:
        """
        An artist of SoulSync's library, by the id its listening stats give - which, on a library read
        from Navidrome, is Navidrome's and never only digits, so the watchlist can't take it as it is.

        Args:
            artist_id: The library artist's id.

        Returns:
            The artist as GET /api/v1/library/artists/<id> gives it, with its "name" and each
            provider's id it has, by the library columns in PROVIDERS - or None if there's no such artist.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or answered with an error.
        """
        status, answer = self._get(f"/api/v1/library/artists/{quote(str(artist_id), safe='')}", REQUEST_TIMEOUT, {})
        if status == 404:
            return None
        data = self._read(status, answer).get("data")
        artist = data.get("artist") if isinstance(data, dict) else None
        return artist if isinstance(artist, dict) else None

    def follow(self, artist: Dict) -> Optional[Dict]:
        """
        Puts a library artist on SoulSync's watchlist. It is added by the first of its provider ids in
        SoulSync's own order, with that provider named - a bare number would be read as the primary
        source's id, whichever provider's it is - then each of its other ids is linked to the same row.
        SoulSync's scan tries each source in turn, and finds an artist it has no id for by searching that
        source for the name and taking the first answer, so with every id it never has to guess.

        Args:
            artist: The artist as library_artist gives it.

        Returns:
            The artist's new watchlist row, or None if it has no provider id to add it by, or SoulSync
            didn't list it after.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or refused the add.
        """
        name = str(artist.get("name") or "").strip()
        ids = [(source, str(artist[column]).strip()) for source, _, column in PROVIDERS
               if str(artist.get(column) or "").strip()]
        if not name or not ids:
            return None
        (source, artist_id), others = ids[0], ids[1:]
        self._read(*self._send("/api/watchlist/add", REQUEST_TIMEOUT,
                               {"artist_id": artist_id, "artist_name": name, "source": source}))
        for other_source, other_id in others:
            try:
                self._read(*self._send(f"/api/watchlist/artist/{quote(artist_id, safe='')}/link-provider",
                                       REQUEST_TIMEOUT, {"provider": other_source, "provider_id": other_id}))
            except SoulSyncError:
                # Followed all the same: the scan finds that source's id itself.
                logger.warning(f"SoulSync didn't link a followed artist's {other_source} id")
        column = dict((source, column) for source, column, _ in PROVIDERS)[source]
        return next((row for row in self.watched_artists() if str(row.get(column) or "") == artist_id), None)

    def unfollow(self, row: Dict):
        """
        Takes an artist off SoulSync's watchlist, by the first of its provider ids - SoulSync removes
        every row holding it, which is only this one, as an add never makes a second row for an id.

        Args:
            row: The artist's watchlist row, as watched_artists or follow gives it.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or refused.
        """
        artist_id = next((str(row[column]) for _, column, _ in PROVIDERS if row.get(column)), None)
        if artist_id is None:
            logger.error("A watchlist row with no provider id can't be removed")
            return
        self._read(*self._send("/api/watchlist/remove", REQUEST_TIMEOUT, {"artist_id": artist_id}))

    # Playlists SoulSync writes into Navidrome itself, which a song added by hand would be lost from

    def remade_playlists(self) -> List[str]:
        """
        The playlists SoulSync makes again on its own schedule - "Daily Mix 1", "Hidden Gems" - which
        throws away anything added to them by hand.

        Returns:
            Their names, as SoulSync gives them.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, refused its key, or didn't give the list.
        """
        playlists = self._read(*self._get("/api/personalized/playlists", REQUEST_TIMEOUT, {})).get("playlists")
        if not isinstance(playlists, list):
            logger.error("SoulSync's remade playlists answered without a list of playlists")
            raise SoulSyncError()
        return [str(playlist["name"]) for playlist in playlists if isinstance(playlist, dict) and playlist.get("name")]

    def mirrors(self) -> List[Dict]:
        """
        The playlists SoulSync mirrors from a streaming service into Navidrome, each of which it syncs
        again as it likes - replacing what the playlist holds unless it's been set to append only.

        Returns:
            Each as {"id": int, "server_playlist_id": Optional[str], "sync_name": str, "sync_mode": Optional[str]}:
            its id to change it by, the Navidrome playlist it writes - None before its first sync - the name it
            gives that playlist, and how it syncs ("replace", "append" or "reconcile", or None if never set).

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, refused its key, or didn't give a list of mirrors.
        """
        status, answer = self._get("/api/mirrored-playlists", REQUEST_TIMEOUT, {})
        # Unlike everything else it answers, this is a bare list. Anything else is an error or a refusal, which
        # _read says; if it gives no reason, the answer is a shape this doesn't know.
        if not (200 <= status < 300 and isinstance(answer, list)):
            self._read(status, answer)
            logger.error("SoulSync's mirrored playlists answered with something other than a list")
            raise SoulSyncError()
        # One row which isn't a mirror, or has no id to change it by, and the list can't be trusted to name
        # every playlist SoulSync overwrites.
        if not all(isinstance(row, dict) and isinstance(row.get("id"), int) for row in answer):
            logger.error("SoulSync's mirrored playlists answered with a row which isn't a mirror")
            raise SoulSyncError()
        return [{"id": row["id"],
                 "server_playlist_id": str(row["server_playlist_id"]) if row.get("server_playlist_id") else None,
                 "sync_name": str(row.get("sync_name") or ""),
                 "sync_mode": row["sync_mode"] if isinstance(row.get("sync_mode"), str) else None}
                for row in answer]

    def set_append(self, mirror_id: int) -> None:
        """
        Switches a mirror to append only, so SoulSync's next sync adds to the playlist rather than
        replacing what it holds - and a song Nova added stays.

        Args:
            mirror_id: The mirror's id, from mirrors.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, refused its key, or answered with an error.
        """
        status, answer = _ask(self._session.patch, f"{self.url}/api/mirrored-playlists/{mirror_id}/preferences",
                              REQUEST_TIMEOUT, json={"sync_mode": "append"})
        # Its answer to a success isn't known, so any 2xx is done unless it says otherwise - which only
        # a JSON object can, as _read has it.
        if isinstance(answer, dict) or not 200 <= status < 300:
            self._read(status, answer)

    # What the assistant asks for

    def search_tracks(self, query: str, limit: int) -> List[Dict]:
        """
        Searches SoulSync for songs by the words given, as they are.

        Args:
            query: The words to search for.
            limit: How many songs to ask for.

        Returns:
            The songs as SoulSync lists them, in its order.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, refused its key, or answered with an error.
        """
        status, answer = self._send("/api/v1/search/tracks", SEARCH_TIMEOUT, {"query": query, "limit": limit})
        data = self._read(status, answer).get("data")
        tracks = data.get("tracks") if isinstance(data, dict) else None
        return [track for track in tracks if isinstance(track, dict)] if isinstance(tracks, list) else []

    def find_song(self, title: str, artist: Optional[str], album: Optional[str] = None) -> SongRequest:
        """
        Finds the song asked for: searches SoulSync for it, and takes the one
        pick_track chooses. Nothing is requested yet - see request_song - so Navidrome
        can be looked in again by the title asked for and SoulSync's artist.

        With an album, pick_track chooses first from the songs on it, then from all of
        them: a clean track of ASTROWORLD is swapped for SICKO MODE on ASTROWORLD, not
        the single SoulSync lists above it, if it can be.

        Args:
            title: The song's title as asked for.
            artist: Its artist, or None if only the title was given.
            album: The album it should preferably be on, or None if any will do.

        Returns:
            The SongRequest, named as SoulSync has the song.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or found nothing that will do.
        """
        tracks = self.search_tracks(f"{artist} - {title}" if artist else title, SEARCH_LIMIT)
        # An album of nothing but marks, "!!!", normalises to "", as would any album SoulSync
        # lists as "???": no album to prefer.
        want = normalise(album) if album else ""
        on_album = [track for track in tracks
                    if want and normalise(_name_of(track.get("album"))) == want]
        track = (on_album and pick_track(on_album, title, artist)) or pick_track(tracks, title, artist)
        if track is None:
            raise SoulSyncError(NOT_FOUND)
        artists = _artists(track)
        return SongRequest(_name_of(track.get("name")), artists[0] if artists else None, track)

    def request_song(self, song: SongRequest):
        """
        Asks SoulSync for a song find_song found: puts it on the wishlist, and starts
        the wishlist, which downloads it, tags it and files it into the library.

        Args:
            song: The SongRequest find_song gave.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or refused.
        """
        track = dict(song.track)
        if isinstance(track.get("album"), str):
            # Given Deezer's plain string, SoulSync tagged the album as the song's own
            # title - M.E.'s as "M.E." rather than The Pleasure Principle.
            track["album"] = {"name": track["album"]}
        status, answer = self._send("/api/v1/wishlist", REQUEST_TIMEOUT,
                                    {"track_data": track, "source_type": "api", "failure_reason": WISHLIST_REASON})
        name = f"{song.title} by {song.artist}" if song.artist else song.title
        if status == 409:
            # Nothing is written, but it's on its way all the same.
            logger.info(f"{name} is already on SoulSync's wishlist, so it's waited for as it is")
        else:
            self._read(status, answer)
            logger.info(f"SoulSync is getting {name} ({track.get('id')})")
        try:
            self.process_wishlist()
        except SoulSyncError as e:
            # It's on the wishlist either way, so it still comes down - only later.
            logger.warning("SoulSync's wishlist couldn't be started, so the song waits for its next run"
                           + (f" ({e.reason})" if e.reason else ""))

    def process_wishlist(self):
        """
        Starts SoulSync's wishlist now, rather than at its next run, putting nothing on it.
        SoulSync counts it as a run started by hand, which tries every track on the wishlist
        then, those it was leaving for later after failing included. Asked while a run is
        going, it answers 409 and does nothing: that run took its wishlist as it was when it
        began (live on 15 December). That's no failure, so it's logged only for debugging.
        A failure is logged only for debugging too: its callers log it themselves.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or refused.
        """
        status, answer = self._send("/api/v1/wishlist/process", REQUEST_TIMEOUT, {}, quiet=True)
        if status == 409:
            logger.debug("SoulSync's wishlist is already running")
            return
        self._read(status, answer, quiet=True)

    def wishlist_tried(self, track_id: str) -> Tuple[bool, Optional[float]]:
        """
        Whether a song is still on SoulSync's wishlist, and when SoulSync last tried to get
        it. SoulSync stamps a try when it fails, with SQLite's CURRENT_TIMESTAMP (UTC, to the
        second, "2026-12-17 12:08:44"), and takes a song off once it has it. A failure is
        logged only for debugging, as for process_wishlist.

        Args:
            track_id: The id it went on the wishlist with: its track's "id" from the search.

        Returns:
            Whether it's on the wishlist, and when it was last tried, in seconds since the
            epoch - None if never, or not since a run started by hand cleared it.

        Raises:
            SoulSyncError: If the wishlist couldn't be read.
        """
        for page in range(1, WISHLIST_PAGES + 1):
            answer = self._read(*self._get("/api/v1/wishlist", REQUEST_TIMEOUT,
                                           {"page": page, "limit": WISHLIST_PAGE_ROWS}, quiet=True), quiet=True)
            data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
            for track in data.get("tracks") or []:
                if isinstance(track, dict) and str(track_id) in (str(track.get("track_id")),
                                                                 str(track.get("spotify_track_id"))):
                    return True, _utc_seconds(track.get("last_attempted"))
            pages = answer.get("pagination") if isinstance(answer.get("pagination"), dict) else {}
            if not pages.get("has_next"):
                break
        return False, None

    def unwish(self, track_id: str) -> bool:
        """
        Takes a song request_song asked for back off SoulSync's wishlist, so a swap
        that gave up on it can't have it land later beside the copy put back.

        Args:
            track_id: The id it went on the wishlist with: its track's "id" from the
                search, Deezer's.

        Returns:
            True if SoulSync took it off; False, with a warning, if it wasn't there or
            couldn't be asked. Never raises: the copy is put back either way.
        """
        if not track_id:
            logger.warning("A song couldn't be taken off SoulSync's wishlist: it has no id")
            return False
        try:
            # One part of the address, whatever the id holds, so it can't point anywhere else.
            status, _ = _ask(self._session.delete, f"{self.url}/api/v1/wishlist/{quote(str(track_id), safe='')}",
                             REQUEST_TIMEOUT)
        except Exception as e:
            logger.warning(f"{track_id} couldn't be taken off SoulSync's wishlist: {type(e).__name__}")
            return False
        if 200 <= status < 300:
            logger.info(f"Took {track_id} off SoulSync's wishlist")
            return True
        # A 404 is nothing there at that id.
        logger.warning(f"{track_id} couldn't be taken off SoulSync's wishlist: HTTP {status}")
        return False

    def library_tracks(self, title: str, artist: str) -> List[Dict]:
        """
        SoulSync's own rows for a song - its record of what the library has, which its
        wishlist checks before it downloads anything.

        Args:
            title: The song's title.
            artist: Its artist.

        Returns:
            The rows, each with its "id" and "file_path" ("/app/Transfer/<path in the
            music folder>").

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or answered with an error.
        """
        data = self._read(*self._get("/api/v1/library/tracks", REQUEST_TIMEOUT,
                                     {"title": title, "artist": artist})).get("data")
        tracks = data.get("tracks") if isinstance(data, dict) else None
        return [track for track in tracks if isinstance(track, dict)] if isinstance(tracks, list) else []

    def request_album(self, title: str, artist: Optional[str]) -> AlbumRequest:
        """
        Asks SoulSync for an album: finds it, requests the one pick_album chooses,
        and starts it downloading.

        Args:
            title: The album as asked for.
            artist: Its artist, or None if only the title was given.

        Returns:
            The AlbumRequest, with how many tracks SoulSync said the album has and
            how many of them it queued.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, found nothing that will
                do, or refused.
        """
        found = self._mcp("find_album", {"query": f"{artist} - {title}" if artist else title,
                                         "limit": FIND_ALBUM_LIMIT})
        albums = found.get("albums") if isinstance(found.get("albums"), list) else []
        album = pick_album([album for album in albums if isinstance(album, dict)], title, artist)
        if album is None or not album.get("album_id"):
            raise SoulSyncError(NOT_FOUND)
        requested = self._mcp("request_album", {"album_id": album["album_id"]})
        track_count = requested.get("tracks") or album.get("tracks") or 0
        # An answer which doesn't say how many it queued is taken as the whole album.
        queued = track_count if requested.get("queued") is None else requested["queued"]
        logger.info(f"SoulSync is getting {album.get('title')} by {', '.join(map(str, album.get('artists') or []))} "
                    f"({album['album_id']}): {queued} of {track_count} tracks queued")
        # With none queued there's nothing new for it to start: every track is had or already on its way.
        if int(queued) > 0:
            try:
                self._mcp("process_wishlist", {})
            except SoulSyncError:
                # It's on the wishlist either way, so it still comes down - only later.
                logger.warning("SoulSync's wishlist couldn't be started, so the album waits for its next run")
        return AlbumRequest(None, [], int(track_count), int(queued))


class SoulSyncAdmin:
    """
    Signs in to SoulSync as Nova's admin profile, to make it forget a song Nova set
    aside. Its key can't: removing a row from SoulSync's library is for a profile with
    admin rights, signed in with a password, as its own pages do. Without this its
    wishlist drops the request for the song again as "already owned", as it did live
    on 16 November.
    """

    def __init__(self, url: str, profile: str, password: str, session=None):
        """
        Args:
            url: SoulSync's address, e.g. "http://soulsync.local:8008".
            profile: The admin profile's name, from the settings page.
            password: Its password, SOULSYNC_ADMIN_PASSWORD - never logged or shown.
            session: The requests.Session to ask through, which keeps the
                "soulsync_session" cookie the sign-in sets; a new one if None.
        """
        self.url = url.rstrip("/")
        self.profile = profile
        self._password = password
        self._session = session if session is not None else requests.Session()
        self._signed_in = False

    def __repr__(self) -> str:
        return f"SoulSyncAdmin(url={self.url!r}, profile={self.profile!r})"

    @classmethod
    def from_config(cls, config, password: Optional[str]) -> Optional["SoulSyncAdmin"]:
        """
        Nova's SoulSync admin, as config.yaml and .env set it up, or None if they don't.

        Args:
            config: Configs loaded from config.yaml - soulsync.url and clean_check.soulsync_admin.
            password: SOULSYNC_ADMIN_PASSWORD from .env.

        Returns:
            A SoulSyncAdmin, or None without the address, the profile or the password.
        """
        url = (config.section("soulsync").get("url") or "").strip()
        profile = (config.section("clean_check").get("soulsync_admin") or "").strip()
        password = password or ""
        if not url or not profile or not password:
            if profile or password:
                logger.warning("Swapping a clean song needs soulsync.url, clean_check.soulsync_admin and "
                               "SOULSYNC_ADMIN_PASSWORD, and not all are set")
            return None
        return cls(url, profile, password)

    def _sign_in(self):
        """
        Signs in as the admin profile; the session keeps the cookie SoulSync answers with.

        Raises:
            SoulSyncError: If SoulSync couldn't be asked, or refused the profile.
        """
        status, answer = _ask(self._session.post, f"{self.url}/api/auth/login", REQUEST_TIMEOUT,
                              json={"username": self.profile, "password": self._password})
        if status in (401, 403) or (isinstance(answer, dict) and answer.get("success") is False):
            logger.error(f"SoulSync refused Nova's admin profile: HTTP {status}")
            raise SoulSyncError(ADMIN_REFUSED)
        if status != 200:
            logger.error(f"SoulSync's sign-in answered with an error: HTTP {status}")
            raise SoulSyncError()
        self._signed_in = True

    def _remove(self, row_id: Any):
        """
        Removes one of SoulSync's rows - its record only. Nothing goes with the DELETE:
        delete_file would delete the file, and blacklist would keep SoulSync from ever
        getting the song again. A 401 or 403 is a session run out, so it signs in again,
        once. A row already gone (404) is as good as removed.

        Args:
            row_id: The row's "id", as library_tracks lists it.

        Raises:
            SoulSyncError: If it couldn't be removed.
        """
        url = f"{self.url}/api/library/track/{quote(str(row_id), safe='')}"
        for _ in range(2):
            if not self._signed_in:
                self._sign_in()
            status, answer = _ask(self._session.delete, url, REQUEST_TIMEOUT)
            if status not in (401, 403):
                break
            self._signed_in = False
        else:
            logger.error(f"SoulSync wouldn't let Nova's admin profile remove a row: HTTP {status}")
            raise SoulSyncError(ADMIN_NOT_ALLOWED)
        if status == 404:
            return
        error = answer.get("error") if isinstance(answer, dict) else None
        refused = error or (isinstance(answer, dict) and answer.get("success") is False)
        if 200 <= status < 300 and not refused:
            return
        message = error.get("message") if isinstance(error, dict) else error if isinstance(error, str) else None
        logger.error(f"SoulSync couldn't remove a row: HTTP {status}")
        raise SoulSyncError(_said(message) if message else NOT_FORGOTTEN)

    def forget(self, soulsync: SoulSync, title: str, artist: str, rel_path: str) -> bool:
        """
        Makes SoulSync forget the file of a song Nova set aside: finds SoulSync's row
        for it, by title and artist with the key, and removes only that row. The file
        isn't touched - it's already in Nova's holding folder.

        A row is the file's when its path ends with the file's path in the music
        folder, from a folder: SoulSync files it as "/app/Transfer/<path>", where
        Navidrome has "<path>". "Travis Scott/ASTROWORLD/03 SICKO MODE.flac" is
        "/app/Transfer/Travis Scott/ASTROWORLD/03 SICKO MODE.flac"'s, and "3 SICKO
        MODE.flac" is no one's.

        Args:
            soulsync: The SoulSync asked with the key, for the rows.
            title: The song's title, as SoulSync's search for its rows is asked.
            artist: Its artist.
            rel_path: Its file's path in the music folder, as Navidrome gives it.

        Returns:
            True if no row is left for the file - none there at all counts - and
            False, with a warning, if one is still listed after its removal.

        Raises:
            SoulSyncError: If the path isn't one inside the music folder, SoulSync
                couldn't be asked, refused the admin profile, or couldn't remove the row.
                With several rows for the file, those before the one that failed may
                already be removed: a raise doesn't mean nothing was forgotten.
        """
        rel = posixpath.normpath(rel_path) if rel_path else ""
        # A path from the root, or out of the music folder, would match nothing of the
        # song's, or something that isn't it.
        if not rel_path or rel_path.startswith("/") or rel in (".", "..") or rel.startswith("../"):
            logger.error("A song's path to forget wasn't one inside the music folder")
            raise SoulSyncError(NOT_IN_MUSIC_FOLDER)

        def rows() -> List[Dict]:
            return [row for row in soulsync.library_tracks(title, artist)
                    if posixpath.normpath(str(row.get("file_path") or "")).endswith("/" + rel)]

        found = rows()
        # A row with no id can't be removed, so it's still listed below, and that's said.
        for row in found:
            if row.get("id") is not None:
                self._remove(row["id"])
        if found and rows():
            logger.warning(f"SoulSync still lists {title} by {artist} after it was removed")
            return False
        if found:
            logger.info(f"SoulSync forgot {title} by {artist}")
        return True
