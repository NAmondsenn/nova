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
from typing import List, Optional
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
    try:
        response = session.get(SEARCH, params={"q": f"{artist} {title}", "limit": LIMIT}, timeout=TIMEOUT)
        response.raise_for_status()
        results = response.json().get("data")
    except (requests.RequestException, ValueError, AttributeError) as e:
        logger.warning(f"Couldn't search Deezer: {type(e).__name__}")
        raise DeezerError("couldn't search Deezer") from e
    if not isinstance(results, list):
        raise DeezerError("Deezer's answer wasn't a list of songs")
    names = _names(artist)
    found = []
    for result in results:
        version = _version(result, names, length_seconds)
        if version:
            found.append(version)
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
    if not _allowed(url):
        raise DeezerError("the preview isn't on a Deezer address")
    owned = session is None
    session = session or requests.Session()
    try:
        return _fetch(session, url)
    finally:
        if owned:
            session.close()


def _fetch(session, url: str) -> bytes:
    """The work of preview, with the session it is to use."""
    deadline = time.monotonic() + PREVIEW_DEADLINE
    try:
        # Redirects are not followed: one could lead off Deezer's hosts.
        response = session.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
        with response:
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                raise DeezerError("the preview moved")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > PREVIEW_LIMIT:
                    raise DeezerError("the preview is too big")
                if time.monotonic() > deadline:
                    raise DeezerError("the preview is too slow to come")
    except requests.RequestException as e:
        logger.warning(f"Couldn't fetch a Deezer preview: {type(e).__name__}")
        raise DeezerError("couldn't fetch the preview") from e
    return bytes(data)


def _allowed(url) -> bool:
    """Whether a preview address is https on Deezer's own hosts."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and any(host == name or host.endswith("." + name) for name in PREVIEW_HOSTS)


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
