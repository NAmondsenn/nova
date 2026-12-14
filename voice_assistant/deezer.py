"""
Deezer Module
Finds the releases of a song on Deezer's public catalogue and fetches their 30 second previews,
for telling an explicit file from a clean one by lining it up with them (decision 0044,
section 1). Deezer marks each release itself, with explicit_content_lyrics: 1 explicit,
3 edited ("clean"), 0 with nothing to censor. Needs no account or key.

The search is Deezer's plain one, "artist title": its fielded search missed half the songs, and
a clean edit can have a title of its own, so a release is matched by its artist and length.
"""

import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

# Logger setup
logger = logging.getLogger(__name__)

SEARCH = "https://api.deezer.com/search"

# Seconds to wait for Deezer, on the internet.
TIMEOUT = 10

# How many results Deezer is asked for. Its plain search lists a song's releases among the
# first few, so a few more than that is enough: the calibration behind decision 0044 took the
# first 10 and found every release it was looking for.
LIMIT = 25

# How far, in seconds, a release's length can be from the file's and still be its recording.
LENGTH_WINDOW = 3

# The most bytes of a preview taken. A preview is 30 seconds of mp3, around 500 KB.
PREVIEW_LIMIT = 2 * 1024 * 1024

# Seconds in all a preview has to arrive in: TIMEOUT is only the wait for each piece, so a
# server sending a byte at a time would otherwise hold the check for as long as it liked.
PREVIEW_DEADLINE = 30

# The hosts a preview is fetched from, with their subdomains, and no others.
PREVIEW_HOSTS = ("dzcdn.net", "deezer.com")

# Seconds Deezer is given when a search is waiting on it for a list of songs: short, so a slow
# Deezer costs the list its marks (and the caller can decide what to do) rather than the wait.
DEEZER_WAIT = 5

# The hosts a cover is fetched from: Deezer's, as for a preview.
COVER_HOSTS = ("dzcdn.net", "deezer.com")

# The most bytes of a cover taken. A 500 pixel cover is tens of KB; this is a ceiling, not a size.
COVER_MOST = 512 * 1024

# The types a cover may be. Not SVG: it can carry script, and the page would be showing it.
COVER_TYPES = ("image/jpeg", "image/png", "image/webp")

# What joins several artists in a name, or a guest to the main one: "A & B", "A, B", "A feat. B".
SEPARATORS = re.compile(r"\s*(?:,|&|\band\b|\bfeat\.?|\bft\.?|\bfeaturing\b|\bx\b|•)\s*", re.IGNORECASE)


class DeezerError(Exception):
    """Deezer couldn't be asked, or a preview couldn't be taken. Its message is the reason, plain enough to be said."""


@dataclass
class Version:
    """One release of a song on Deezer."""
    explicit_content_lyrics: int  # 1 explicit, 3 edited, 0 or other where there's nothing to censor.
    title: str
    album: str
    preview: str  # The URL of its 30 second preview.
    id: int  # Deezer's id for the track.


def versions(artist: str, title: str, length_seconds: float, session=None) -> List[Version]:
    """
    The releases of a song on Deezer which have a preview.

    Args:
        artist: The song's artist, as in his library - "A & B" and "A feat. B" are looked
            for under "A" too.
        title: The song's title.
        length_seconds: The file's length, which a release is within LENGTH_WINDOW seconds of.
        session: What Deezer is asked through - a requests.Session, or None for a new one.

    Returns:
        The matching releases, in Deezer's order; none where there are none.

    Raises:
        DeezerError: Deezer couldn't be asked, or answered something unreadable.
    """
    owned = session is None
    session = session or requests.Session()
    try:
        return _search(session, artist, title, length_seconds)
    finally:
        if owned:
            session.close()


def _search(session, artist: str, title: str, length_seconds: float) -> List[Version]:
    """The work of versions, with the session it is to use."""
    results = _results(session, f"{artist} {title}", TIMEOUT)
    names = _names(artist)
    found = []
    for result in results:
        version = _version(result, names, length_seconds)
        if version:
            found.append(version)
    return found


def _results(session, query: str, timeout: float) -> list:
    """What Deezer's search lists for the words, as it gave them: its "data" list."""
    try:
        response = session.get(SEARCH, params={"q": query, "limit": LIMIT}, timeout=timeout)
        response.raise_for_status()
        results = response.json().get("data")
    except (requests.RequestException, ValueError, AttributeError) as e:
        logger.warning(f"Couldn't search Deezer: {type(e).__name__}")
        raise DeezerError("couldn't search Deezer") from e
    if not isinstance(results, list):
        raise DeezerError("Deezer's answer wasn't a list of songs")
    return results


def marks(query: str, session=None, timeout: float = DEEZER_WAIT) -> Dict[int, int]:
    """
    Deezer's own mark on each song a search finds, for keeping clean versions out of a list.

    SoulSync's track ids are Deezer's, so a song in its list is looked up here by id.

    Args:
        query: The words searched, the same as were sent to SoulSync.
        session: What Deezer is asked through - a requests.Session, or None for a new one.
        timeout: Seconds to wait for Deezer.

    Returns:
        Deezer's id for each song -> its explicit_content_lyrics (1 explicit, 3 edited, 0 or
        other where there's nothing to censor). A result with no whole-number id or label is left out.

    Raises:
        DeezerError: Deezer couldn't be asked, or answered something unreadable.
    """
    owned = session is None
    session = session or requests.Session()
    try:
        results = _results(session, query, timeout)
    finally:
        if owned:
            session.close()
    found = {}
    for result in results:
        if not isinstance(result, dict):
            continue
        deezer_id, label = result.get("id"), result.get("explicit_content_lyrics")
        # bool is an int to Python, and neither is a mark.
        if all(isinstance(value, int) and not isinstance(value, bool) for value in (deezer_id, label)):
            found[deezer_id] = label
    return found


def preview(url: str, session=None) -> bytes:
    """
    Fetches a release's preview, as the mp3 Deezer serves.

    Args:
        url: The preview's address, from a Version. Only https, on a host of Deezer's.
        session: What it's fetched through - a requests.Session, or None for a new one.

    Returns:
        The file's bytes.

    Raises:
        DeezerError: The address isn't Deezer's, the fetch failed, or the file is over
            PREVIEW_LIMIT bytes.
    """
    if not _allowed(url, PREVIEW_HOSTS):
        raise DeezerError("the preview isn't on a Deezer address")
    owned = session is None
    session = session or requests.Session()
    try:
        return _fetch(session, url, PREVIEW_LIMIT, "preview")[0]
    finally:
        if owned:
            session.close()


def cover(url: str, session=None) -> Tuple[bytes, str]:
    """
    Fetches a song's cover, for the page to show through the brain.

    Args:
        url: The cover's address, from SoulSync. Only https, on a host of Deezer's.
        session: What it's fetched through - a requests.Session, or None for a new one.

    Returns:
        The image's bytes and its type (image/jpeg, image/png or image/webp).

    Raises:
        DeezerError: The address isn't Deezer's, the fetch failed, the file is over
            COVER_MOST bytes, or it isn't a JPEG, PNG or WebP.
    """
    if not _allowed(url, COVER_HOSTS):
        raise DeezerError("the cover isn't on a Deezer address")
    owned = session is None
    session = session or requests.Session()
    try:
        return _fetch(session, url, COVER_MOST, "cover", COVER_TYPES)
    finally:
        if owned:
            session.close()


def _fetch(session, url: str, limit: int, what: str, types: Optional[tuple] = None) -> Tuple[bytes, str]:
    """
    The work of preview and cover, with the session it is to use.

    Returns:
        The bytes, and the response's Content-Type without its parameters, lower case.
        With types given, any other type is refused before the body is read.
    """
    deadline = time.monotonic() + PREVIEW_DEADLINE
    try:
        # Redirects are not followed: one could lead off Deezer's hosts.
        response = session.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
        with response:
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                raise DeezerError(f"the {what} moved")
            # Headers are read only where a type is asked for: a preview's isn't checked.
            kind = ""
            if types is not None:
                kind = str(response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if kind not in types:
                    raise DeezerError(f"the {what} isn't a kind of picture that's allowed")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > limit:
                    raise DeezerError(f"the {what} is too big")
                if time.monotonic() > deadline:
                    raise DeezerError(f"the {what} is too slow to come")
    except requests.RequestException as e:
        logger.warning(f"Couldn't fetch a Deezer {what}: {type(e).__name__}")
        raise DeezerError(f"couldn't fetch the {what}") from e
    return bytes(data), kind


def _allowed(url, hosts: tuple) -> bool:
    """Whether an address is https on one of the hosts, or their subdomains."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and any(host == name or host.endswith("." + name) for name in hosts)


def _fold(name: str) -> str:
    """A name in lower case with its accents off, so "Beyonc\u00e9" and "Beyonce" are one."""
    return "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c)).strip()


def _names(artist: str) -> List[str]:
    """The artist as written, then each name in it, folded: "A & B" is looked for as "a & b", "a" and "b"."""
    names = [_fold(artist)] + [_fold(part) for part in SEPARATORS.split(artist)]
    return [name for name in dict.fromkeys(names) if name]


def _named(by: str, names: List[str]) -> bool:
    """Whether any of the names is in an artist's name as a whole word: "gunna" is in "Gunna & Lil Baby" but not "Gunnar"."""
    by = _fold(by)
    return any(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", by) for name in names)


def _version(result, names: List[str], length_seconds: float) -> Optional[Version]:
    """The release as a Version if it's the song by artist, length and preview - else None."""
    if not isinstance(result, dict):
        return None
    by = (result.get("artist") or {}).get("name") if isinstance(result.get("artist"), dict) else None
    length = result.get("duration")
    link = result.get("preview")
    if not isinstance(by, str) or not _named(by, names):
        return None
    if isinstance(length, bool) or not isinstance(length, (int, float)) or abs(length - length_seconds) > LENGTH_WINDOW:
        return None
    if not isinstance(link, str) or not link:
        return None
    album = result.get("album")
    try:
        label = int(result.get("explicit_content_lyrics") or 0)
        deezer_id = int(result.get("id") or 0)
    except (TypeError, ValueError):
        return None
    return Version(explicit_content_lyrics=label, title=str(result.get("title") or ""),
                   album=str(album.get("title") or "") if isinstance(album, dict) else "",
                   preview=link, id=deezer_id)
