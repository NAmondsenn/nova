"""
Clean Swap Module
Hears a song against its lyrics to judge it clean or explicit (Ears), and swaps a clean copy
for an explicit one (Swapper), for a download and for the library check - decision 0022,
sections 1 to 4 and 8.

Ears fetches what it needs from Navidrome - the file's size and time, the lyrics, the sound -
and gives the sound to the listening worker, then keeps the verdict with the file's size and
time, so a song is only heard again once its file changes. Every failure to hear a song is
"not judged" with a plain reason, never a guess: a song judged clean gets moved out of the
library.

The Swapper sets the clean copy aside in the music folder's .nova-held, has Navidrome and
SoulSync forget it, asks SoulSync for it again and hears what comes, a set number of times.
Only a copy heard explicit is kept: one heard unsure, or not heard, or clean on the last try, is
set aside too and the original clean copy put back (section 8). The user must never end up
without a copy of a song he had: however a swap ends without an explicit copy, his original -
the first copy set aside - goes back where it was, every later copy stays held, and nothing is
ever deleted. Each step is saved before it's taken, so a restart carries a swap on, or puts the
song back.
"""

import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, replace
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

import requests

from voice_assistant import clean_compare, deezer, music
from voice_assistant.clean_ear import Thresholds, Verdict, count_lyric_swears, judge
from voice_assistant.clean_store import CleanStore
from voice_assistant.downloads import NAVIDROME_ERRORS, POLL_EVERY, SCAN_AFTER, Wanted, song_limit, swap_said
from voice_assistant.listener import DECODE_PREVIEW, ListenError, Listener, decode
from voice_assistant.music_folder import HELD, HELD_GONE, NEW_COPY, PUT_BACK, Held, MusicFolder, MusicFolderError
from voice_assistant.navidrome import BRACKETED, NavidromeError, NavidromeLibrary
from voice_assistant.nemotron import RATE
from voice_assistant.soulsync import NOT_FORGOTTEN, SoulSync, SoulSyncAdmin, SoulSyncError

logger = logging.getLogger(__name__)

# Fewer words than this heard in a whole song means the listening went wrong, not that the
# song is clean: a clean edit still has its other words - Gunna's clean "endless" gave 321 -
# and judging near-silence would call any song clean, and swap it for nothing.
HEARD_ENOUGH = 30

# How long the worker is given for a song: three times its length and a minute. Nemotron took
# about 35 s for a two-minute song on two of pve2's cores, so this is only for a stuck worker.
TIMEOUT_TIMES = 3
TIMEOUT_MORE = 60

# Which of several copies' verdicts says most of a download, best first: one copy heard
# explicit (or with nothing to bleep) is the download, whatever the others are; a copy only
# judged clean when no other copy could be anything else.
BEST_FIRST = ("explicit", "too_few", "unsure", "not_judged", "clean")

# Seconds Navidrome is given, once asked to scan, to stop listing a copy set aside. Its
# watcher usually sees the move within seconds.
DROP_WAIT = 120

# How many more times SoulSync is asked for a song which came down clean, when the settings
# don't say - as config.yaml has it.
SWAP_TRIES = 2

# Why a swap couldn't be made, as the page's list and the download's sentence give it:
# "... and I couldn't swap it: Navidrome still lists it."
NO_ADMIN = "SoulSync admin profile isn't set up"
NO_SOULSYNC = "SoulSync isn't set up"
NO_NAVIDROME = "Navidrome isn't set up"
STILL_LISTED = "Navidrome still lists it"
NOT_IN_TIME = "SoulSync didn't bring another copy in time"
NOT_SAVED = "Nova couldn't save the swap's progress"
NAVIDROME_UNASKED = "Navidrome couldn't be asked"
ALREADY_SWAPPING = "Nova is already swapping it"
WENT_WRONG = "something went wrong part way, so Nova carries it on later"
# A restart came between moving the copy and saving where it went: never guessed at.
WHERE_NOT_SAVED = f"set aside, but where wasn't saved - look in {HELD}"

# The steps of a swap, saved as each starts, so a restart carries it on from there: moving the
# copy into .nova-held, waiting for Navidrome to stop listing it, having SoulSync forget it,
# asking SoulSync for it again, and watching for what comes - and putting the copy back, once
# that has failed, to be tried again.
SETTING_ASIDE = "setting_aside"
DROPPING = "dropping"
FORGETTING = "forgetting"
FETCHING = "fetching"
WATCHING = "watching"
PUTTING_BACK = "putting_back"

# Which list each way a swap ends goes on, if any. "unsure" is the new copy set aside, the original
# put back; Ears lists an unsure song as it's heard, but without the original's id.
LISTS = {"swapped": "swapped", "only_clean": "only_clean", "couldnt": "couldnt", "not_judged": "couldnt",
         "unsure": "unsure"}


def song_name(song: Dict) -> str:
    """How a song is named on the page's lists: "Gunna - endless", or its title alone."""
    title, artist = song.get("title") or "", song.get("artist") or ""
    return f"{artist} - {title}" if artist else title


def listening_library(config) -> Callable[[], Optional[NavidromeLibrary]]:
    """
    Makes the one NavidromeLibrary that listening and swapping share - Navidrome limits how
    often its own API can be signed in to, and a library signs in once and keeps its token -
    made again only when the settings it's made from change.

    Args:
        config: Configs loaded from config.yaml - navidrome.url and navidrome.username, read
            each time, with NAVIDROME_PASSWORD.

    Returns:
        What gives the library, or None while Navidrome isn't set up.
    """
    lock = threading.Lock()
    kept: Dict[str, object] = {}

    def library() -> Optional[NavidromeLibrary]:
        if music._missing(config, "navidrome"):
            return None
        settings = config.section("navidrome")
        made_from = (settings["url"].strip(), settings["username"].strip(), os.getenv("NAVIDROME_PASSWORD"))
        with lock:
            if kept.get("made_from") != made_from:
                kept["made_from"] = made_from
                kept["library"] = NavidromeLibrary(*made_from)
            return kept["library"]

    return library


class Ears:
    """Hears one song at a time against its lyrics, and keeps what it made of each."""

    def __init__(self, config, library_factory: Callable[[], Optional[NavidromeLibrary]], listener: Listener,
                 lyrics_factory: Callable, store: CleanStore):
        """
        Args:
            config: Configs loaded from config.yaml - the clean_check thresholds, read at each song.
            library_factory: Gives the NavidromeLibrary to ask, or None if it isn't set up - see
                listening_library.
            listener: The listening worker, whose lock is held across a whole song.
            lyrics_factory: Makes a song's Lyrics from the library - lyrics.Lyrics.
            store: Where each verdict is kept.
        """
        self.config = config
        self._library = library_factory
        self.listener = listener
        self._lyrics = lyrics_factory
        self.store = store
        # How many downloads are being heard, or waiting to be: the library check waits while
        # there are any, so a download is said sooner.
        self._downloads = 0
        self._count_lock = threading.Lock()

    def busy_with_download(self) -> bool:
        """Whether a download's song is being heard, or waiting for the worker."""
        with self._count_lock:
            return self._downloads > 0

    def hear(self, song: Dict, download: bool = False) -> Verdict:
        """
        Judges a song by ear, and keeps the verdict with its file's size and time.

        Args:
            song: The song as Navidrome lists it, with its 'id', 'title' and 'artist'.
            download: Whether it's a download's, which goes ahead of the library check.

        Returns:
            The Verdict. "not_judged" ones - no lyrics, or listening that failed - say why, and
            aren't kept, so the song is tried again.
        """
        if download:
            with self._count_lock:
                self._downloads += 1
        try:
            # Held from the file to the verdict, so the size and time kept are the file heard.
            with self.listener.lock:
                verdict, file = self._hear(song)
                self._keep(song, file, verdict)
                return verdict
        finally:
            if download:
                with self._count_lock:
                    self._downloads -= 1

    def hear_copies(self, copies: List[Dict], download: bool = False) -> Tuple[Verdict, Dict]:
        """
        Hears the copies of a song that landed, in turn, until one is explicit or has nothing to
        bleep - which is the download - and says which verdict says most of them.

        Args:
            copies: The new copies, as Navidrome lists them; at least one.
            download: Whether they're a download's.

        Returns:
            The verdict best for the download, by BEST_FIRST, and the copy it's of - the first
            of them, if every copy heard was clean.
        """
        best: Optional[Tuple[Verdict, Dict]] = None
        for copy in copies:
            verdict = self.hear(copy, download)
            if best is None or BEST_FIRST.index(verdict.kind) < BEST_FIRST.index(best[0].kind):
                best = (verdict, copy)
            if verdict.kind in ("explicit", "too_few"):
                break
        return best

    def _hear(self, song: Dict) -> Tuple[Verdict, Optional[Dict]]:
        """
        The verdict, and the song's file as Navidrome gave it - None if it couldn't.

        A song whose lyrics have a swear, or which has no lyrics, is compared with Deezer's
        releases of it first (decision 0044, section 1); only when that says nothing is it heard.
        """
        library = self._library()
        if library is None:
            return Verdict("not_judged", 0, 0, "Navidrome isn't set up"), None
        file, lyrics = None, None
        thresholds = Thresholds.from_config(self.config)
        try:
            file = library.song_file(song["id"])
            lyrics, _source = self._lyrics(library).for_song(song)
            swears = 0 if lyrics is None else count_lyric_swears(lyrics)
            # Lyrics with no swear at all are left in, whatever Deezer's releases are.
            if lyrics is not None and swears == 0:
                return judge(lyrics, None, thresholds), file
            # Decoded once, for the comparison and for the ear.
            samples = decode(library.audio(song["id"]))
            kind, detail = self._compare(song, samples)
            if kind:
                return Verdict(kind, swears, 0, how="compared", detail=detail), file
            # The comparison said nothing: with fewer swears than the minimum, or no lyrics, that
            # leaves the song as it would be without one, and nothing is listened to.
            if lyrics is None or swears < thresholds.minimum:
                return judge(lyrics, None, thresholds), file
            kept = self._heard_before(song, file)
            if kept is not None:
                return kept, file
            heard = self.listener.transcribe(samples, timeout=TIMEOUT_TIMES * len(samples) / RATE + TIMEOUT_MORE)
        except (NavidromeError, ListenError) as e:
            return self._not_judged(lyrics, thresholds, str(e)), file
        except MusicFolderError as e:
            return self._not_judged(lyrics, thresholds, e.reason), file
        except requests.RequestException as e:
            # Its kind alone: the error itself can hold a signed address.
            return self._not_judged(lyrics, thresholds, f"couldn't reach Navidrome ({type(e).__name__})"), file
        if len(heard.split()) < HEARD_ENOUGH:
            return self._not_judged(lyrics, thresholds, "heard too little"), file
        return judge(lyrics, heard, thresholds), file

    def _compare(self, song: Dict, samples) -> Tuple[Optional[str], str]:
        """
        Lines a song up with Deezer's releases of it - found by artist and length, their
        previews fetched and decoded - and says what they make of it.

        Args:
            song: The song, with its 'title' and 'artist'.
            samples: The song decoded.

        Returns:
            "explicit" or "clean" with the releases and numbers it went by, or None with why not.
            Nothing which goes wrong here fails the song: it is logged plainly and the ear judges.
        """
        name = song_name(song)
        try:
            found = [version for version in deezer.versions(song.get("artist") or "", song.get("title") or "",
                                                            len(samples) / RATE)
                     if version.explicit_content_lyrics in (1, 3)]
            if not found:
                logger.info(f"Compared {name}: Deezer has no explicit or edited release of it")
                return None, "no releases on Deezer"
            previews = [(version.explicit_content_lyrics, decode(deezer.preview(version.preview), DECODE_PREVIEW))
                        for version in found]
            answer = clean_compare.run(samples, previews, clean_compare.Thresholds.from_config(self.config))
        except (deezer.DeezerError, clean_compare.CompareError, ListenError) as e:
            logger.info(f"Couldn't compare {name} with Deezer: {e}")
            return None, str(e)
        detail = "; ".join(
            f"{'explicit' if kind == 1 else 'edited'} release {preview.get('median', 0):.2f} "
            + ("matches" if preview.get("matches") else "differs" if preview.get("differs") else "another recording")
            for (kind, _), preview in zip(previews, answer.get("previews") or []))
        logger.info(f"Compared {name} with Deezer: {answer.get('verdict') or 'nothing said'} ({detail})")
        return answer.get("verdict"), detail

    def _heard_before(self, song: Dict, file: Dict) -> Optional[Verdict]:
        """The verdict an earlier hearing of this very file (same size and time) gave, so it is not heard again."""
        record = self.store.verdict(song["id"])
        if (not record or record.get("how") != "heard" or record.get("size") != file["size"]
                or record.get("updated") != file["updated"]):
            return None
        saved = record.get("verdict") or {}
        if saved.get("kind") not in ("explicit", "clean", "unsure"):
            return None
        try:
            return Verdict(saved["kind"], int(saved.get("expected", 0)), int(saved.get("heard", 0)),
                           str(saved.get("reason") or ""))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _not_judged(lyrics: Optional[str], thresholds: Thresholds, reason: str) -> Verdict:
        """Not judged, with why - and how many swears the lyrics have, once they're known."""
        if lyrics is None:
            return Verdict("not_judged", 0, 0, reason)
        return replace(judge(lyrics, None, thresholds), reason=reason)

    def _keep(self, song: Dict, file: Optional[Dict], verdict: Verdict):
        """
        Keeps a verdict with the file's size and time, and puts an unsure song on the page's
        list. A store that can't be saved to is logged: the verdict still stands for now.
        """
        name = song_name(song)
        logger.info(f"Heard {name}: {verdict.kind}, {verdict.heard} of {verdict.expected} swears"
                    + (f" ({verdict.reason})" if verdict.reason else ""))
        if verdict.kind == "not_judged" or file is None:
            return
        try:
            self.store.set_verdict(song["id"], file["size"], file["updated"], verdict, name)
            if verdict.kind == "unsure":
                self.store.add("unsure", name, f"heard {verdict.heard} of its {verdict.expected} swears",
                               song_id=song["id"])
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't keep what was heard of {name}: {type(e).__name__}")


class Outcome(str):
    """
    How a swap ended - "swapped", "only_clean", "unsure", "not_judged" or "couldnt" - or
    "stopped", when Nova stopped part way and the swap is carried on at its next start. It's
    the word itself, so it compares as one, with why in its reason: Outcome("couldnt",
    "Navidrome still lists it") == "couldnt".
    """

    reason: str

    def __new__(cls, kind: str, reason: str = "") -> "Outcome":
        outcome = super().__new__(cls, kind)
        outcome.reason = reason
        return outcome


STOPPED = Outcome("stopped")

# What a swap needs: the music folder, SoulSync with its key, SoulSync's admin profile and
# Navidrome.
Parts = Tuple[MusicFolder, SoulSync, SoulSyncAdmin, NavidromeLibrary]


def _album(song: Dict) -> Optional[str]:
    """
    A song's album as SoulSync is asked to prefer it, without its version notes: SoulSync's
    tagging adds "(clean)" to an album which isn't, and a candidate on "ASTROWORLD" would
    never match "ASTROWORLD (clean)".
    """
    album = " ".join(BRACKETED.sub(" ", song.get("album") or "").split())
    return album or None


def _copy(song: Dict, rel: str) -> Dict:
    """The copy of a song being swapped, as it's saved: its Navidrome id, names and file."""
    return {"id": song["id"], "title": song.get("title") or "", "artist": song.get("artist") or "", "rel": rel}


def _held(saved: Dict) -> Held:
    """A Held as it was saved, its sidecars made pairs again - a JSON round trip makes them lists."""
    return Held(saved["original"], saved["held"], [tuple(pair) for pair in saved.get("sidecars") or []])


class Swapper:
    """Swaps a song heard clean for an explicit copy, one step saved at a time."""

    def __init__(self, config, ears: Ears, folder_factory: Callable[[], Optional[MusicFolder]],
                 soulsync_factory: Callable[[], Optional[SoulSync]],
                 admin_factory: Callable[[], Optional[SoulSyncAdmin]],
                 library_factory: Callable[[], Optional[NavidromeLibrary]], store: CleanStore,
                 say: Callable[[Optional[str], str], None], now: Callable[[], float] = time.time,
                 wait: Optional[Callable[[float], bool]] = None):
        """
        Args:
            config: Configs loaded from config.yaml - clean_check.swap_tries, and the song time
                limit under music, read as each swap needs them.
            ears: Hears each copy SoulSync brings.
            folder_factory: Gives the MusicFolder from the settings as they are now.
            soulsync_factory: Gives the SoulSync to ask with the key, or None if it isn't set up.
            admin_factory: Gives Nova's SoulSyncAdmin, or None if it isn't set up.
            library_factory: Gives the NavidromeLibrary, or None if it isn't set up.
            store: Where each swap's progress and outcome are kept.
            say: Says how a download's swap carried on after a restart ended, given the
                satellite which asked - as Downloads says a download's outcome.
            now: The wall clock, in seconds - a swap's time limit outlives a restart.
            wait: Waits the seconds given between looks, and says whether Nova is stopping -
                by default the wait of the event stop sets, which it cuts short.
        """
        self.config = config
        self.ears = ears
        self._folder = folder_factory
        self._soulsync = soulsync_factory
        self._admin = admin_factory
        self._library = library_factory
        self.store = store
        self._say = say
        self._now = now
        self._stopping = threading.Event()
        self._wait = wait or self._stopping.wait
        # The keys of the swaps running now, which resume leaves alone: it reads the saved
        # swaps on a thread of its own as Nova starts, when a download's may be under way.
        self._running: Set[str] = set()
        self._running_lock = threading.Lock()
        # What was last logged of the swaps left for later, so it isn't logged again and again.
        self._left_for_later: Optional[str] = None
        # The songs swap is starting on and hasn't saved yet, so two can't start on one at once.
        self._starting: Set[str] = set()

    def stop(self):
        """Ends every swap at its next step, as Nova stops. Each is saved, to be carried on at the next start."""
        self._stopping.set()

    def swap(self, song: Dict, wanted: Wanted, satellite: Optional[str], quiet: bool) -> Outcome:
        """
        Swaps a copy of a song heard clean: sets it aside, has Navidrome and SoulSync forget it,
        asks SoulSync for it again and hears what comes - up to clean_check.swap_tries more
        times while each comes down clean.

        Args:
            song: The clean copy, as Navidrome lists it, with its 'id', 'title', 'artist' and 'album'.
            wanted: The song as SoulSync is to be asked for it - for a download, the title asked
                for and SoulSync's artist - and as it's named if a restart says how it ended.
            satellite: The satellite which asked for the download, or None.
            quiet: True for the library check, whose swaps say nothing, even after a restart.

        Returns:
            "swapped" for an explicit copy (or one with nothing to bleep); "only_clean" when every
            try came down clean; "unsure" or "not_judged" when the new copy couldn't be judged
            explicit; "couldnt", with its reason, when it was put back or never moved; or
            "stopped", as Nova stops. Whenever it ends without an explicit copy, every copy the
            tries brought is set aside and the original clean copy put back. Each but "stopped" is on
            the page's lists, bar "couldnt" for a song a saved swap already handles ("Nova is
            already swapping it").
        """
        name = song_name(song)
        parts = self._parts()
        if isinstance(parts, str):
            return self._list(name, song["id"], "couldnt", parts)
        # A download's swap watching for a copy, which then lands with the old one's id, must
        # never have that copy set aside by a second swap. Not listed: the first swap lists it.
        with self._running_lock:
            if song["id"] in self._starting or self._swapping(song["id"]):
                logger.info(f"{name} is already being swapped, so it's left to that swap")
                return Outcome("couldnt", ALREADY_SWAPPING)
            self._starting.add(song["id"])
        try:
            return self._start(song, name, wanted, satellite, quiet, parts)
        finally:
            with self._running_lock:
                self._starting.discard(song["id"])

    def _swapping(self, song_id: str) -> bool:
        """Whether a saved swap handles the song: as the song it swaps, or a copy a later try brought."""
        for swap in self.store.swaps():
            pending = [copy.get("id") for copy in swap.get("pending") or () if isinstance(copy, dict)]
            if song_id in [swap.get("song_id"), (swap.get("copy") or {}).get("id"), *pending]:
                return True
        return False

    def _start(self, song: Dict, name: str, wanted: Wanted, satellite: Optional[str], quiet: bool,
               parts: Parts) -> Outcome:
        """Saves a new swap of a song and runs it - see swap."""
        try:
            rel = parts[3].song_file(song["id"])["path"]
        except NavidromeError as e:
            return self._list(name, song["id"], "couldnt", str(e))
        swap = {"key": uuid.uuid4().hex, "stage": SETTING_ASIDE, "song_id": song["id"], "name": name,
                "named": wanted.name, "satellite": satellite, "quiet": quiet, "title": wanted.title,
                "artist": wanted.artist, "album": _album(song), "copy": _copy(song, rel), "held": [], "tries": 0}
        # Saved before anything moves, so a restart part way never loses where a song went -
        # and if it can't be saved, nothing moves.
        with self._running_lock:
            self._running.add(swap["key"])
        try:
            if not self._save(swap):
                return self._list(name, song["id"], "couldnt", NOT_SAVED)
            logger.info(f"Swapping {name}, which was heard clean")
            return self._carry_on(swap, parts)
        finally:
            with self._running_lock:
                self._running.discard(swap["key"])

    def resume(self, begin: Optional[Callable[[Dict], None]] = None,
               end: Optional[Callable[[Dict], None]] = None):
        """
        Carries on each swap Nova was part way through when it stopped: one watching for a copy
        goes on watching while its time limit lasts, and is put back once it's past; one moved
        but not yet fetched for goes on, as does one about to set aside a later try's copy, or
        the copies of a try not heard explicit before the original goes back. One whose copy
        moved before where it went was saved puts back the original, if one was set aside before
        it, and says where to look. Without the music folder they're all left for
        later, as nothing can be put back. Swaps running now are left alone.

        Args:
            begin: Told of each saved swap as it's carried on, e.g. for Downloads to count
                a download's as still being got.
            end: Told of it once it's over, or Nova stops.
        """
        with self._running_lock:
            saved = [swap for swap in self.store.swaps() if swap.get("key") not in self._running]
            self._running.update(swap.get("key") for swap in saved)
        try:
            self._resume_all(saved, begin, end)
        finally:
            with self._running_lock:
                self._running.difference_update(swap.get("key") for swap in saved)

    def _resume_all(self, saved: List[Dict], begin: Optional[Callable[[Dict], None]],
                    end: Optional[Callable[[Dict], None]]):
        """Carries on the saved swaps given, one at a time - see resume."""
        if not saved:
            return
        folder = self._folder()
        problem = folder.usable() if folder is not None else "no music folder is set"
        if problem:
            # Once until the reason changes: resume runs as each download starts.
            left = f"{len(saved)} swap{'' if len(saved) == 1 else 's'} left for later, as {problem}"
            if left != self._left_for_later:
                logger.warning(left)
                self._left_for_later = left
            return
        self._left_for_later = None
        logger.info(f"Carrying on {len(saved)} swap{'' if len(saved) == 1 else 's'} Nova was part way through")
        for swap in saved:
            if self._stopping.is_set():
                return
            self._told(begin, swap)
            try:
                outcome = self._resume(swap, folder)
            except Exception:
                # One swap's surprise mustn't keep the others from being carried on.
                logger.exception(f"Carrying on the swap of {swap.get('name')} failed")
                continue
            finally:
                self._told(end, swap)
            self._tell(swap, outcome)

    @staticmethod
    def _told(whom: Optional[Callable[[Dict], None]], swap: Dict):
        """Tells resume's begin or end of a swap; what they do wrong is only logged."""
        if whom is None:
            return
        try:
            whom(swap)
        except Exception:
            logger.exception(f"Telling of the swap of {swap.get('name')} failed")

    def _resume(self, swap: Dict, folder: MusicFolder) -> Optional[Outcome]:
        """One saved swap, carried on or put back - None if it ended with nothing to say."""
        stage = swap.get("stage")
        if stage == SETTING_ASIDE:
            rel = (swap.get("copy") or {}).get("rel")
            in_place = bool(rel) and os.path.lexists(os.path.join(folder.root, rel))
            if not swap.get("held"):
                if in_place:
                    # Stopped before the first copy moved: nothing to carry on or put back.
                    self._end_saved(swap)
                    logger.info(f"The swap of {swap.get('name')} hadn't moved anything, so it's ended")
                    return None
                return self._end(swap, "couldnt", WHERE_NOT_SAVED)
            if not in_place:
                # A later try's copy moved before where it went was saved: never guessed at, but the
                # original goes back, so the library isn't left without the song.
                return self._put_back(swap, (folder, self._soulsync(), None, self._library()), WHERE_NOT_SAVED)
            # A later try's copy, not moved yet: the swap carries on from that try.
            if swap.get("rejected"):
                # Setting aside copies which weren't heard explicit needs only the music folder: nothing
                # is forgotten or fetched, and the original goes back after them.
                return self._carry_on(swap, (folder, self._soulsync(), None, self._library()))
        # Watching and putting back need no admin profile; every other step leads to forgetting a
        # copy, which does.
        parts = self._parts(admin_needed=stage not in (WATCHING, PUTTING_BACK))
        if isinstance(parts, str):
            if stage == SETTING_ASIDE:
                # The copy this try brought is still in the library, and the original goes back
                # beside it where its path is free; the earlier ones stay held.
                return self._put_back(swap, (folder, self._soulsync(), None, self._library()), parts)
            # Can't be carried on, but the copy can still go back - for one already putting back,
            # with the reason it first had.
            reason = (swap.get("reason") or parts) if stage == PUTTING_BACK else parts
            return self._put_back(swap, (folder, self._soulsync(), None, self._library()), reason,
                                  unwish=stage == WATCHING)
        return self._carry_on(swap, parts)

    def _tell(self, swap: Dict, outcome: Optional[Outcome]):
        """Says how a download's swap carried on after a restart ended. The library check's say nothing."""
        if outcome is None or outcome == STOPPED or swap.get("quiet", True):
            return
        try:
            self._say(swap.get("satellite"), swap_said(swap.get("named") or swap.get("name") or "", outcome))
        except Exception:
            logger.exception(f"How the swap of {swap.get('name')} ended couldn't be said")

    def _parts(self, admin_needed: bool = True) -> Union[Parts, str]:
        """
        What a swap needs, or why it can't be made - nothing is moved without all of it.

        Args:
            admin_needed: False for a swap only watching, which can go on without the admin
                profile; the admin is then None if it isn't set up, and a copy that needs
                forgetting isn't moved.
        """
        folder = self._folder()
        problem = folder.usable() if folder is not None else "no music folder is set"
        if problem:
            return problem
        admin = self._admin()
        if admin is None and admin_needed:
            return NO_ADMIN
        soulsync = self._soulsync()
        if soulsync is None:
            return NO_SOULSYNC
        library = self._library()
        if library is None:
            return NO_NAVIDROME
        return folder, soulsync, admin, library

    def _carry_on(self, swap: Dict, parts: Parts) -> Outcome:
        """
        Runs a swap on from its saved step. Something unforeseen leaves it saved as it is, to
        be carried on later, rather than acted on half understood.
        """
        try:
            return self._run(swap, parts)
        except Exception:
            logger.exception(f"Swapping {swap['name']} failed part way; it's carried on at Nova's next start")
            return self._list(swap["name"], swap.get("song_id"), "couldnt", WENT_WRONG)

    def _run(self, swap: Dict, parts: Parts) -> Outcome:
        """Each step of a swap in turn, from the one saved, until it ends or Nova stops."""
        folder, soulsync, admin, library = parts
        while not self._stopping.is_set():
            stage = swap["stage"]
            if stage == SETTING_ASIDE:
                rejected = swap.get("rejected")
                if admin is None and not rejected:
                    # It would need forgetting before another try: left where it is, and the
                    # original goes back beside it where its path is free.
                    return self._put_back(swap, parts, NO_ADMIN)
                try:
                    held = folder.set_aside(swap["copy"]["rel"])
                except MusicFolderError as e:
                    # Nothing of this copy moved: set_aside puts back what it moved. Copies set
                    # aside by earlier tries stay held, as clean as this one. The original goes back
                    # where its path is free; if the copy which wouldn't move is still there, both
                    # are kept. With nothing set aside yet, nothing moved at all.
                    if swap["held"]:
                        return self._put_back(swap, parts, e.reason)
                    return self._end(swap, "couldnt", e.reason)
                # With the copy's id, so one put back in place of an original gone from .nova-held is
                # known to the library check.
                swap["held"].append({**asdict(held), "id": swap["copy"].get("id")})
                if not rejected:
                    self._next(swap, DROPPING)
                elif swap.get("pending"):
                    # Another copy the same try brought, set aside in its turn.
                    swap["copy"] = swap["pending"].pop(0)
                    self._save(swap)
                else:
                    # Nothing to forget or fetch for these: the original goes back, saved as such first.
                    swap["reason"] = None
                    self._next(swap, PUTTING_BACK)
            elif stage == DROPPING:
                dropped = self._dropped(library, swap["copy"])
                if dropped is None:
                    break
                if not dropped:
                    return self._put_back(swap, parts, STILL_LISTED)
                self._next(swap, FORGETTING)
            elif stage == FORGETTING:
                if admin is None:
                    return self._put_back(swap, parts, NO_ADMIN)
                copy = swap["copy"]
                try:
                    reason = None if admin.forget(soulsync, copy["title"], copy["artist"], copy["rel"]) \
                        else NOT_FORGOTTEN
                except SoulSyncError as e:
                    reason = e.reason or "SoulSync couldn't be asked"
                if reason:
                    return self._put_back(swap, parts, reason)
                if swap.get("pending"):
                    # Another clean copy the same try brought, set aside in its turn.
                    swap["copy"] = swap["pending"].pop(0)
                    self._next(swap, SETTING_ASIDE)
                else:
                    self._next(swap, FETCHING)
            elif stage == FETCHING:
                ended = self._fetch(swap, soulsync, library, parts)
                if ended:
                    return ended
            elif stage == WATCHING:
                new = self._watch(library, swap)
                if new is None:
                    break
                if not new:
                    if swap["tries"] > 1:
                        # Every try which landed came down clean, and the last didn't land: the song
                        # only comes down clean (seen live on 17 Nov), so the check leaves it for good.
                        # Kept with the swap, so an original which can't go back yet ends so too.
                        landed = swap["tries"] - 1
                        swap["rejected"] = {"kind": "only_clean", "listed": None, "ids": [],
                                            "reason": f"{landed} {'copy' if landed == 1 else 'copies'} came "
                                                      f"down clean, and {NOT_IN_TIME}"}
                        return self._put_back(swap, parts, None, unwish=True)
                    return self._put_back(swap, parts, NOT_IN_TIME, unwish=True)
                ended = self._judge(swap, library, new, parts)
                if ended:
                    return ended
            elif stage == PUTTING_BACK:
                # A reason of None is the rejection's own: the original goes back and the swap ends
                # as the new copy was heard.
                return self._put_back(swap, parts, swap["reason"] if "reason" in swap else WENT_WRONG)
            else:
                return self._put_back(swap, parts, f"its saved step, {stage!r}, wasn't one Nova knows")
        return STOPPED

    def _fetch(self, swap: Dict, soulsync: SoulSync, library: NavidromeLibrary, parts: Parts) -> Optional[Outcome]:
        """Asks SoulSync for the song again, saved as watching first - None once it's asked for."""
        try:
            request = soulsync.find_song(swap["title"], swap["artist"], swap["album"])
        except SoulSyncError as e:
            # Nothing was put on the wishlist, so there's nothing to take off it.
            return self._put_back(swap, parts, e.reason or "SoulSync couldn't be asked")
        # Looked for by the title asked for, SoulSync's artist and the title it found - which may
        # have more words, "Endless Love" for "Endless" - as a download is, and only what isn't
        # listed now counts.
        before = self._listed(library, Wanted(swap["title"], request.artist, "track", request.title))
        if before is None:
            # Without it, a copy already there could be taken for the one asked for.
            return self._put_back(swap, parts, NAVIDROME_UNASKED)
        swap.update(stage=WATCHING, tries=swap["tries"] + 1, track_id=request.track.get("id"),
                    sought_artist=request.artist, sought_title=request.title, before=sorted(before),
                    asked_at=self._now(), limit=song_limit(self.config))
        # Before asking, so a restart which comes before the answer still takes it off the wishlist.
        self._save(swap)
        try:
            soulsync.request_song(request)
        except SoulSyncError as e:
            return self._put_back(swap, parts, e.reason or "SoulSync couldn't be asked", unwish=True)
        logger.info(f"Asked SoulSync for {swap['name']} again, try {swap['tries']}")
        return None

    def _judge(self, swap: Dict, library: NavidromeLibrary, new: List[Dict], parts: Parts) -> Optional[Outcome]:
        """
        Hears the copies SoulSync brought and ends the swap by what they are: an explicit one
        is swapped in; one heard unsure, or not heard, is set aside with the rest and the
        original put back; and when they're all clean with tries to spare, each is set aside in
        turn, and None is returned to fetch again.
        """
        verdict, copy = self.ears.hear_copies(new, download=not swap["quiet"])
        if self._stopping.is_set():
            # Heard as the worker was closed: not judged, but only because Nova is stopping.
            return STOPPED
        if verdict.kind in ("explicit", "too_few"):
            return self._end(swap, "swapped", "")
        if verdict.kind == "unsure":
            # Only an explicit copy is swapped in, so this one goes the way of a clean one, and the
            # original comes back; Ears has listed it as unsure.
            return self._reject(swap, parts, new, copy, "unsure",
                                f"heard {verdict.heard} of its {verdict.expected} swears")
        if verdict.kind != "clean":
            return self._reject(swap, parts, new, copy, "not_judged", verdict.reason,
                                listed=f"couldn't check the copy SoulSync brought: {verdict.reason}")
        if swap["tries"] > self._tries():
            # Every try came down clean: the last try's copies are set aside as the earlier ones
            # were, and his original goes back - seen live on 17 Nov, when his FLAC was left held
            # and the last try's MP3, as clean, kept in its place. Their ids are listed, so the
            # library check knows them as only clean, not as clean songs it couldn't swap -
            # SoulSync may file them somewhere else, under another id.
            return self._reject(swap, parts, new, copy, "only_clean", f"{swap['tries']} copies came down clean")
        # Clean is only ever the verdict when every copy heard was clean: each goes, the one
        # given first.
        return self._set_aside_all(swap, parts, new, copy, "clean copy")

    def _reject(self, swap: Dict, parts: Parts, new: List[Dict], copy: Dict, kind: str, reason: str,
                listed: Optional[str] = None) -> Optional[Outcome]:
        """
        Sets aside every copy a try brought, none of which was heard explicit - or the last
        try's clean ones - so the original clean copy can go back: the swap is saved as
        rejecting first, and each copy is set aside in turn by _run, which then puts the
        original back and ends the swap as the copies were heard. Nothing is deleted.

        Args:
            swap: The swap.
            parts: The music folder, SoulSync, its admin and Navidrome.
            new: The copies the try brought.
            copy: The one the verdict is of.
            kind: How the swap ends once the original is back, "unsure", "not_judged" or "only_clean".
            reason: Why, as the outcome gives it.
            listed: The reason as the page's list gives it, if not the same.

        Returns:
            None while there is more to do, or the outcome if the swap ended here.
        """
        # The copies' ids go on the list the swap ends on, so the library check leaves them be.
        ids = [other.get("id") for other in [copy] + [other for other in new if other.get("id") != copy.get("id")]]
        return self._set_aside_all(swap, parts, new, copy, "copy",
                                   rejected={"kind": kind, "reason": reason, "listed": listed, "ids": ids})

    def _set_aside_all(self, swap: Dict, parts: Parts, new: List[Dict], copy: Dict, what: str,
                       rejected: Optional[Dict] = None) -> Optional[Outcome]:
        """
        Saves a swap as about to set aside each of the copies a try brought, the one given
        first, with where each is. Returns None once it's saved, or the outcome if it couldn't be.
        """
        copies = [copy] + [other for other in new if other.get("id") != copy.get("id")]
        if rejected:
            swap["rejected"] = rejected
        try:
            files = [_copy(other, parts[3].song_file(other["id"])["path"]) for other in copies]
        except NavidromeError as e:
            # Nothing of these copies moved: they stay in the library, the earlier ones held, and the
            # original goes back where its path is free.
            return self._put_back(swap, parts, f"couldn't find the {what} SoulSync brought: {e}")
        swap.update(stage=SETTING_ASIDE, copy=files[0], pending=files[1:])
        if not self._save(swap):
            # Nothing new moves without where it goes being saved; the copies stay in the library,
            # and the original goes back where its path is free.
            return self._put_back(swap, parts, NOT_SAVED)
        return None

    def _tries(self) -> int:
        """How many more times SoulSync is asked for a clean song, from the settings as they are now."""
        tries = self.config.section("clean_check").get("swap_tries")
        return SWAP_TRIES if tries is None else int(tries)

    def _dropped(self, library: NavidromeLibrary, copy: Dict) -> Optional[bool]:
        """
        Asks Navidrome to scan, then whether it has stopped listing a copy set aside, every
        POLL_EVERY seconds for DROP_WAIT.

        Returns:
            True once it has, False if it still does after DROP_WAIT, None if Nova is stopping.
        """
        library.start_scan()
        started = self._now()
        while not self._wait(POLL_EVERY):
            listed = self._listed(library, Wanted(copy["title"], copy["artist"] or None, "track"))
            if listed is not None and copy["id"] not in listed:
                return True
            if self._now() - started >= DROP_WAIT:
                return False
        return None

    def _watch(self, library: NavidromeLibrary, swap: Dict) -> Optional[List[Dict]]:
        """
        Looks for a new copy in Navidrome every POLL_EVERY seconds, as a download is watched,
        until its time limit from when SoulSync was asked - with one scan in time for the last
        look, as SoulSync never says it's done.

        Returns:
            The new copies, or [] once the limit has passed without any; None if Nova is stopping.
        """
        sought = Wanted(swap["title"], swap.get("sought_artist"), "track", swap.get("sought_title"))
        before = set(swap.get("before") or ())
        scanned = False
        while not self._wait(POLL_EVERY):
            listed = self._found(library, sought)
            new = [song for song in listed or [] if song.get("id") not in before]
            if new:
                return new
            waited = self._now() - swap["asked_at"]
            if waited >= swap["limit"]:
                return []
            if not scanned and waited >= swap["limit"] - SCAN_AFTER - POLL_EVERY:
                scanned = True
                library.start_scan()
        return None

    def _listed(self, library: NavidromeLibrary, sought: Wanted) -> Optional[Set[str]]:
        """The ids of the copies of a song Navidrome lists, or None if it couldn't be asked."""
        found = self._found(library, sought)
        return None if found is None else {song.get("id") for song in found}

    @staticmethod
    def _found(library: NavidromeLibrary, sought: Wanted) -> Optional[List[Dict]]:
        """The copies of a song Navidrome lists, or None if it couldn't be asked this time."""
        try:
            return library.find_songs(sought.title, sought.artist, also=sought.also)
        except NAVIDROME_ERRORS as e:
            NavidromeLibrary._failure_message(e)
            logger.warning(f"Couldn't look for {sought.name} in Navidrome this time, so the swap waits on")
            return None

    def _put_back(self, swap: Dict, parts, reason: Optional[str], unwish: bool = False) -> Outcome:
        """
        Ends a swap without an explicit copy: takes its request off SoulSync's wishlist, if it
        made one, so nothing lands later beside the copy put back; puts back the original, the
        first copy set aside - the copies of the tries after it stay held; and asks Navidrome to
        scan for it.

        Args:
            swap: The swap.
            parts: The music folder, SoulSync, its admin and Navidrome - SoulSync or Navidrome
                None if they aren't set up, when that part is left out.
            reason: Why it couldn't go on; None, for a swap which set aside copies not heard
                explicit (or only clean), when nothing went wrong and it ends as they were heard.
            unwish: Whether SoulSync was asked for it, so it comes off the wishlist.

        Returns:
            "couldnt", with the reason and what became of the copy set aside - or, with a reason
            of None and the original put back, how the copies were heard ("unsure", "not_judged"
            or "only_clean"). A copy which couldn't be put back keeps the swap saved, to be tried
            again as swaps are carried on.
        """
        folder, soulsync, _admin, library = parts
        rejected = swap.get("rejected")
        given = reason
        if reason is None:
            reason = rejected["reason"] if rejected else WENT_WRONG
        if unwish and swap.get("track_id"):
            if soulsync is not None:
                soulsync.unwish(swap["track_id"])
            else:
                logger.warning(f"{swap['name']} couldn't be taken off SoulSync's wishlist, as it isn't set up")
        put, original = self._put_original(folder, swap.get("held") or [])
        if library is not None:
            library.start_scan()
        if put in (None, PUT_BACK) and original:
            said = reason
        elif put == PUT_BACK:
            said = f"{reason}, and the original has gone from {HELD}, so the copy set aside last was put back"
        elif put == NEW_COPY:
            said = (f"{reason}, and a new file is where it was, so both are kept: the new file, "
                    f"and the old copy in {HELD}")
        elif put == HELD_GONE:
            said = f"{reason}, and the copy set aside has gone from {HELD}"
        else:
            said = f"{reason}, and it couldn't be put back ({put}), so it's still in {HELD}"
        if put not in (None, PUT_BACK) or not original:
            logger.warning(f"Putting {swap['name']} back: {put}" + ("" if original else ", the original being gone"))
        if put not in (None, PUT_BACK, NEW_COPY, HELD_GONE):
            # A real failure, e.g. "couldn't move the song: Read-only file system": ending the swap
            # would leave the copy held for good, so it's kept and tried again. A new copy where it
            # was keeps both, and a copy emptied from .nova-held would never be found: both end.
            # Quiet from here, as how it ended has just been said: tries made as each download
            # starts mustn't say it again.
            swap.update(stage=PUTTING_BACK, reason=given, quiet=True)
            self._save(swap)
            return self._list(swap["name"], swap.get("song_id"), "couldnt", said)
        if rejected and given is None and put in (None, PUT_BACK) and original:
            return self._end(swap, rejected["kind"], rejected["reason"], listed=rejected.get("listed"),
                             kept=rejected.get("ids") or [])
        # The copies a rejected swap meant to set aside are listed, so the library check leaves them be.
        extra = {"kept": rejected.get("ids") or []} if rejected else {}
        if put == PUT_BACK and not original:
            # The copy put back in the original's place, and the others held, are listed, so the library
            # check leaves them for 30 days rather than swapping again the next night. Held records saved
            # before they had ids have the copy last set aside's.
            later = [saved.get("id") for saved in swap["held"][1:]] + [(swap.get("copy") or {}).get("id")]
            extra["kept"] = list(dict.fromkeys(extra.get("kept", []) + [copy_id for copy_id in later if copy_id]))
        elif put == PUT_BACK and original:
            # Marked, so the library check leaves the song for a while rather than fetching again the
            # next night what most likely won't come then either.
            extra["original_back"] = True
        return self._end(swap, "couldnt", said, **extra)

    @staticmethod
    def _put_original(folder: MusicFolder, held: List[Dict]) -> Tuple[Optional[str], bool]:
        """
        Puts back the original, the first copy set aside. If it has gone from .nova-held - emptied
        by hand - the latest copy set aside which is still there goes back instead, so the library
        is never left without the song: setting aside the last try's copy, to put the original
        back, would otherwise leave none. Something already at the original's path means it went
        back before a restart, or the store couldn't forget the swap: it counts as put back, and
        nothing more moves.

        Returns:
            What put_back said - None with nothing set aside - and whether it was of the original.
        """
        if not held:
            return None, True
        put = folder.put_back(_held(held[0]))
        if put != HELD_GONE:
            return put, True
        if os.path.lexists(os.path.join(folder.root, held[0]["original"])):
            return PUT_BACK, True
        for later in reversed(held[1:]):
            other = folder.put_back(_held(later))
            if other != HELD_GONE:
                return other, False
        return HELD_GONE, True

    def _next(self, swap: Dict, stage: str):
        """Moves a swap on to its next step, saved."""
        swap["stage"] = stage
        self._save(swap)

    def _save(self, swap: Dict) -> bool:
        """
        Saves a swap's progress. Once a copy has moved a failure is only logged, and the swap
        carries on: stopping would leave the song held with less known about it.

        Returns:
            Whether it was saved.
        """
        try:
            self.store.save_swap(swap)
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't save the swap of {swap['name']} at {swap['stage']}: {type(e).__name__}")
            return False
        return True

    def _end_saved(self, swap: Dict):
        """Forgets a swap which is over. If that can't be saved, the next start finds it ended as it is."""
        try:
            self.store.end_swap(swap["key"])
        except OSError as e:
            logger.error(f"Couldn't forget the finished swap of {swap.get('name')}: {type(e).__name__}")

    def _end(self, swap: Dict, kind: str, reason: str, listed: Optional[str] = None, **extra) -> Outcome:
        """
        Ends a swap: forgets its progress and puts it on the page's list for how it ended.

        Args:
            swap: The swap.
            kind: How it ended.
            reason: Why, as the outcome gives it.
            listed: The reason as the page's list gives it, if not the same.
            **extra: Anything else the list keeps, e.g. the kept copies' ids.
        """
        self._end_saved(swap)
        logger.info(f"The swap of {swap['name']} ended {kind}" + (f": {reason}" if reason else ""))
        if kind in LISTS:
            # Ears listed a copy heard unsure under its own name and id: with the swap's entry, which
            # has every copy's id, that would be two.
            for copy_id in extra.get("kept") or ():
                try:
                    self.store.discard("unsure", copy_id)
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the unsure list: {type(e).__name__}")
            if LISTS[kind] != "couldnt" and swap.get("song_id"):
                # A put-back which failed was listed as couldn't swap at once: it mustn't stay on two lists.
                try:
                    self.store.discard("couldnt", swap["song_id"])
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the couldn't swap list: {type(e).__name__}")
            if LISTS[kind] != "unsure" and swap.get("song_id"):
                # A swap rejected as unsure over 30 days ago left the original on Unsure; tried again and
                # "swapped" or "couldn't swap", it mustn't stay on two lists.
                try:
                    self.store.discard("unsure", swap["song_id"])
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the unsure list: {type(e).__name__}")
            self._list(swap["name"], swap.get("song_id"), LISTS[kind], listed or reason, **extra)
        return Outcome(kind, reason)

    def _list(self, name: str, song_id: Optional[str], kind: str, reason: str, **extra) -> Outcome:
        """Puts a song on one of the page's lists; a list that can't be saved is logged."""
        try:
            self.store.add(kind, name, reason, song_id=song_id, **extra)
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't list {name} as {kind}: {type(e).__name__}")
        return Outcome(kind, reason)
