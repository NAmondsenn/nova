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
Only an explicit copy is kept (decision 0044, section 4): one judged clean or unsure, or not
judged, on any try, is set aside too, and a clean copy never goes back. However a swap ends
without an explicit copy, the original - the first copy set aside - and every later copy stay in
.nova-held, the song is listed as Left out with why, and nothing is ever deleted. Only a copy
which couldn't be moved at all stays in the library, listed under Couldn't swap. Each step is
saved before it's taken, so a restart carries a swap on.
"""

import logging
import os
import threading
import time
import uuid
from copy import deepcopy
from dataclasses import asdict, replace
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

import requests

from voice_assistant import clean_compare, deezer, music
from voice_assistant import lyrics as lyrics_module
from voice_assistant.clean_ear import Thresholds, Verdict, count_lyric_swears, judge, uncompared
from voice_assistant.clean_store import CleanStore, original_of
from voice_assistant.downloads import NAVIDROME_ERRORS, POLL_EVERY, SCAN_AFTER, Wanted, song_limit, swap_said
from voice_assistant.listener import DECODE_PREVIEW, ListenError, Listener, decode
from voice_assistant.music_folder import HELD, MusicFolder, MusicFolderError
from voice_assistant.navidrome import BRACKETED, NavidromeError, NavidromeLibrary
from voice_assistant.nemotron import RATE
from voice_assistant.soulsync import NOT_FORGOTTEN, SoulSync, SoulSyncAdmin, SoulSyncError, as_shown

logger = logging.getLogger(__name__)

# Fewer words than this heard in a whole song means the listening went wrong, not that the
# song is clean: a clean edit still has its other words - Gunna's clean "endless" gave 321 -
# and judging near-silence would call any song clean, and swap it for nothing.
HEARD_ENOUGH = 30

# How long the worker is given for a song: three times its length and a minute. Nemotron took
# about 35 s for a two-minute song on two cores of the brain's machine, so this is only for a stuck worker.
TIMEOUT_TIMES = 3
TIMEOUT_MORE = 60

# Which of several copies' verdicts says most of a download, best first: one copy heard
# explicit (or with nothing to bleep) is the download, whatever the others are; a copy only
# judged clean when no other copy could be anything else.
BEST_FIRST = ("explicit", "too_few", "unsure", "not_judged", "clean")

# How many times the same file may fail to be checked - its listening or decoding going wrong, for a
# song whose lyrics have swears - before it counts as doubt, and so as clean (decision 0044).
FAILURES_ALLOWED = 3
# What a not judged verdict's detail says when the failure counts towards that: the listening went wrong,
# not Navidrome being out of reach, which is tried again without counting.
LISTEN_FAILED = "listening failed"
# Songs in a row whose listening fails before listening counts as not working: the library check then stops,
# and no failure counts towards doubt until a song is heard to the end again - a broken worker or ffmpeg
# would otherwise fail every song the same way, and take each out on its third night.
FAILED_IN_A_ROW = 3

# The reason of the verdict a file put back from Left out is given: his word, which no check judges
# again until the file changes (decision 0044, section 6). It starts with one of clean_store.GIVEN_BY_HAND.
ON_HIS_WORD = "marked explicit on your word: you put it back from the Left out list"

# A song of more than this many seconds isn't compared with Deezer's releases: its decoded samples
# alone would be 60 MB a minute, and a mix that long is no single release anyway.
LONG_SONG = 15 * 60

# Seconds Navidrome is given, once asked to scan, to stop listing a copy set aside. Its
# watcher usually sees the move within seconds.
DROP_WAIT = 120

# How many more times SoulSync is asked for a song which came down clean, when the settings
# don't say - as config.yaml has it.
SWAP_TRIES = 2

# Why a swap couldn't be made, as the page's list and the download's sentence give it:
# "... and I couldn't swap it: Navidrome still lists it."
NO_ADMIN = "the SoulSync admin profile isn't set up"
NO_SOULSYNC = "SoulSync isn't set up"
# A swap whose copy is already set aside, when SoulSync or its admin profile isn't set up: nothing can
# be forgotten or asked for, but the clean copy is out all the same (decision 0044). Said after "I
# couldn't get an explicit copy:", which already says none was asked for.
NO_SOULSYNC_ASKED = NO_SOULSYNC
NO_ADMIN_ASKED = NO_ADMIN
NO_NAVIDROME = "Navidrome isn't set up"
STILL_LISTED = "Navidrome still lists it"
NOT_IN_TIME = "SoulSync didn't bring another copy in time"
STOPPED_WAITING = "the library check was stopped before another copy came"
NOT_SAVED = "Nova couldn't save the swap's progress"
NAVIDROME_UNASKED = "Navidrome couldn't be asked"
ALREADY_SWAPPING = "Nova is already swapping it"
WENT_WRONG = "something went wrong part way, so Nova carries it on later"
# A restart came between moving the copy and saving where it went: never guessed at.
# The page's name for the folder, with its own, as this is where it has to be found.
WHERE_NOT_SAVED = f"set aside, but where wasn't saved - look in the holding folder ({HELD})"

# The steps of a swap, saved as each starts, so a restart carries it on from there: moving the
# copy into .nova-held, waiting for Navidrome to stop listing it, having SoulSync forget it,
# asking SoulSync for it again, and watching for what comes.
SETTING_ASIDE = "setting_aside"
DROPPING = "dropping"
FORGETTING = "forgetting"
FETCHING = "fetching"
WATCHING = "watching"
# A step swaps saved before decision 0044 may be at: the original being put back, which no swap
# does now. Whatever was set aside stays held, and the swap ends as it was heading to.
PUTTING_BACK = "putting_back"

# Which list each way a swap ends goes on. "only_clean" is the store's key for the page's "Left
# out" list, kept so the files already on disk still read: every try came down clean or unsure,
# or something failed after the original was set aside - "left_out", with its reason.
LISTS = {"swapped": "swapped", "only_clean": "only_clean", "left_out": "only_clean", "couldnt": "couldnt"}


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


def _why(error: Exception) -> str:
    """What went wrong, plain enough to log: the message of the errors Nova raises for it, else the error's kind alone."""
    if isinstance(error, (deezer.DeezerError, clean_compare.CompareError, ListenError)):
        return str(error)
    return type(error).__name__


def best_heard(heard: List[Tuple[Verdict, Dict]]) -> Tuple[Verdict, Dict]:
    """The verdict which says most of a song's copies, by BEST_FIRST - the first of them on a tie - and its copy."""
    return min(heard, key=lambda pair: BEST_FIRST.index(pair[0].kind))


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
        # Whether listening is known to work - a song heard to the end since it last failed for itself, or for
        # FAILED_IN_A_ROW songs in a row - and how many songs in a row it has failed for, with the last reason.
        # Only a failure while it works counts towards doubt: it is then the song's, not the listening's.
        self._listening_works = False
        self._failed_in_a_row = 0
        self._last_failure = ""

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
                verdict = self._count_failure(song, file, verdict)
                self._keep(song, file, verdict)
                return verdict
        finally:
            if download:
                with self._count_lock:
                    self._downloads -= 1

    def listening_broken(self) -> Optional[str]:
        """
        Why listening isn't working, once FAILED_IN_A_ROW songs in a row have failed to be heard - the last
        one's reason, e.g. "the listening stopped part way through" - or None while it works, or no song has
        failed that often. The library check stops on it, as every song after would fail the same way.
        """
        return self._last_failure if self._failed_in_a_row >= FAILED_IN_A_ROW else None

    def hear_each(self, copies: List[Dict], download: bool = False) -> List[Tuple[Verdict, Dict]]:
        """
        Hears every copy of a song that landed, in turn - one explicit doesn't spare the others, as
        each clean or unsure one must still be set aside (decision 0044).

        Args:
            copies: The new copies, as Navidrome lists them; at least one.
            download: Whether they're a download's.

        Returns:
            Each copy with its verdict, in the order given.
        """
        return [(self.hear(copy, download), copy) for copy in copies]

    def hear_copies(self, copies: List[Dict], download: bool = False) -> Tuple[Verdict, Dict]:
        """
        Hears every copy of a song that landed and says which verdict says most of them.

        Args:
            copies: The new copies, as Navidrome lists them; at least one.
            download: Whether they're a download's.

        Returns:
            The verdict best for the download, by BEST_FIRST, and the copy it's of - the first
            of them, if every copy heard was clean.
        """
        return best_heard(self.hear_each(copies, download))

    def _hear(self, song: Dict) -> Tuple[Verdict, Optional[Dict]]:
        """
        The verdict, and the song's file as Navidrome gave it - None if it couldn't.

        A song whose lyrics have a swear, or which has no lyrics, is compared with Deezer's
        releases of it first (decision 0044, section 1); only when that says nothing is it heard.
        Deezer is asked first, by the length Navidrome gives, and the song is decoded only if
        there is a release to compare it with or the ear is to hear it.
        """
        library = self._library()
        if library is None:
            return Verdict("not_judged", 0, 0, "Navidrome isn't set up"), None
        file, lyrics = None, None
        thresholds = Thresholds.from_config(self.config)
        try:
            file = library.song_file(song["id"])
            if self.store.on_his_word(file.get("path"), file.get("size")):
                return Verdict("explicit", 0, 0, ON_HIS_WORD, how="word"), file
            lyrics, source = self._lyrics(library).for_song(song)
            swears = 0 if lyrics is None else count_lyric_swears(lyrics)
            # Lyrics with no swear at all are left in, whatever Deezer's releases are.
            if lyrics is not None and swears == 0:
                return judge(lyrics, None, thresholds), file
            kind, detail, samples, settled = self._compare(library, song)
            # LRCLIB not answering isn't "no lyrics": nothing is kept of the song as one without, so the next check asks again.
            settled = settled and source != lyrics_module.COULDNT_ASK
            if kind:
                return Verdict(kind, swears, 0, how="compared", detail=detail), file
            # The comparison said nothing: with fewer swears than the minimum, or no lyrics, that
            # leaves the song as it would be without one, and nothing is listened to.
            if lyrics is None or swears < thresholds.minimum:
                verdict = judge(lyrics, None, thresholds)
                if lyrics is None and settled:
                    # Nothing to judge it by, and nothing more to ask Deezer: kept with the file's size
                    # and time, so the check doesn't ask again until the file changes.
                    verdict = replace(verdict, how="compared", detail=detail)
                # A comparison which couldn't be made leaves the verdict unstamped, to be made again.
                return replace(verdict, settled=settled and verdict.settled), file
            kept = self._heard_before(song, file)
            if kept is not None:
                return replace(kept, settled=settled), file
            if samples is None:
                samples = decode(library.audio(song["id"]))
            heard = self.listener.transcribe(samples, timeout=TIMEOUT_TIMES * len(samples) / RATE + TIMEOUT_MORE)
        except NavidromeError as e:
            return self._not_judged(lyrics, thresholds, str(e)), file
        except ListenError as e:
            self._listening_failed(str(e), e.broken)
            return self._not_judged(lyrics, thresholds, str(e), counts=self._listening_works), file
        except MusicFolderError as e:
            return self._not_judged(lyrics, thresholds, e.reason), file
        except requests.RequestException as e:
            # Its kind alone: the error itself can hold a signed address.
            return self._not_judged(lyrics, thresholds, f"couldn't reach Navidrome ({type(e).__name__})"), file
        if len(heard.split()) < HEARD_ENOUGH:
            self._listening_failed("heard too little", broken=False)
            return self._not_judged(lyrics, thresholds, "heard too little", counts=self._listening_works), file
        self._listening_works, self._failed_in_a_row = True, 0
        return replace(judge(lyrics, heard, thresholds), settled=settled), file

    def _listening_failed(self, reason: str, broken: bool):
        """
        Notes a song which couldn't be heard. Listening is no longer known to work once it failed for itself
        (ListenError.broken) or for FAILED_IN_A_ROW songs in a row - and the one which makes the row isn't
        counted towards doubt either.
        """
        self._failed_in_a_row += 1
        self._last_failure = reason
        if broken or self._failed_in_a_row >= FAILED_IN_A_ROW:
            self._listening_works = False

    def _compare(self, library: NavidromeLibrary, song: Dict) -> Tuple[Optional[str], str, Optional[object], bool]:
        """
        Lines a song up with Deezer's releases of it - found by artist and length, their
        previews fetched and decoded - and says what they make of it.

        Deezer is asked first, with the length Navidrome gives; the song is decoded only when there
        are releases to compare it with, and a song of over 15 minutes isn't compared at all - its
        samples alone would be hundreds of megabytes - but left to the ear's rules.

        Args:
            library: Navidrome, for the song's sound.
            song: The song, with its 'id', 'title', 'artist' and, if known, 'duration'.

        Returns:
            "explicit" or "clean" or None, what it went by or why not, the song decoded if it was
            (so the ear needn't), and whether the question was settled - True when Deezer was asked
            and had nothing, or the song was too long, False when something went wrong and it may be
            asked again. Nothing which goes wrong here fails the song: it is logged plainly and the
            ear judges. Errors fetching the song's own sound are raised, as the ear's would be.
        """
        name = song_name(song)
        duration = song.get("duration")
        samples = None
        if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
            # No length from Navidrome: it comes from the sound.
            samples = decode(library.audio(song["id"]))
            duration = len(samples) / RATE
        if duration > LONG_SONG:
            logger.info(f"{name} is too long to compare with Deezer's releases, so the ear rules apply")
            return None, "too long to compare", samples, True
        try:
            found = [version for version in deezer.versions(song.get("artist") or "", song.get("title") or "",
                                                            duration)
                     if version.explicit_content_lyrics in (1, 3)]
        except Exception as e:
            # Whatever goes wrong, the song isn't failed for it: the ear judges.
            logger.info(f"Couldn't search Deezer for {name}: {_why(e)}")
            return None, _why(e), samples, False
        if not found:
            logger.info(f"Compared {name}: Deezer has no explicit or edited release of it")
            return None, "no releases on Deezer", samples, True
        if samples is None:
            samples = decode(library.audio(song["id"]))
        try:
            previews = [(version.explicit_content_lyrics, decode(deezer.preview(version.preview), DECODE_PREVIEW))
                        for version in found]
            answer = clean_compare.run(samples, previews, clean_compare.Thresholds.from_config(self.config))
        except Exception as e:
            logger.info(f"Couldn't compare {name} with Deezer: {_why(e)}")
            return None, _why(e), samples, False
        detail = "; ".join(
            f"{'explicit' if kind == 1 else 'edited'} release {preview.get('median', 0):.2f} "
            + ("matches" if preview.get("matches") else "differs" if preview.get("differs") else "another recording")
            for (kind, _), preview in zip(previews, answer.get("previews") or []))
        logger.info(f"Compared {name} with Deezer: {answer.get('verdict') or 'nothing said'} ({detail})")
        return answer.get("verdict"), detail, samples, True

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
    def _not_judged(lyrics: Optional[str], thresholds: Thresholds, reason: str, counts: bool = False) -> Verdict:
        """
        Not judged, with why - and how many swears the lyrics have, once they're known.

        Args:
            lyrics: The song's lyrics, or None.
            thresholds: The settings to judge by.
            reason: Why.
            counts: Whether the failure counts towards doubt - this song's listening failed while
                listening works - see _count_failure.
        """
        if lyrics is None:
            return Verdict("not_judged", 0, 0, reason)
        return replace(judge(lyrics, None, thresholds), reason=reason, detail=LISTEN_FAILED if counts else "")

    def _count_failure(self, song: Dict, file: Optional[Dict], verdict: Verdict) -> Verdict:
        """
        Counts a failure to listen to a song whose lyrics have enough swears to judge it by, for its
        file, while listening is known to work: the third such failure counts as doubt, and so as clean,
        so a song which can never be heard isn't left in for good. Anything else is given back as it is.

        Returns:
            The verdict, or an "unsure" one in its place on the third failure.
        """
        if verdict.kind != "not_judged" or verdict.detail != LISTEN_FAILED or file is None:
            return verdict
        name = song_name(song)
        try:
            failures = self.store.note_failure(song["id"], file["size"], file["updated"], verdict, name)
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't count that {name} failed to be checked: {type(e).__name__}")
            return replace(verdict, detail="")
        if failures < FAILURES_ALLOWED:
            logger.info(f"{name} couldn't be checked ({verdict.reason}): try {failures} of {FAILURES_ALLOWED}")
            return replace(verdict, detail="")
        logger.info(f"{name} couldn't be checked {failures} times, so it counts as doubt")
        return Verdict("unsure", verdict.expected, 0, f"couldn't be checked {failures} times: {verdict.reason}")

    def _keep(self, song: Dict, file: Optional[Dict], verdict: Verdict):
        """
        Keeps a verdict with the file's size and time, and puts an unsure song on the page's
        list - and a song heard clean while the comparison with Deezer couldn't be made, which
        stays in the library until it can be (see uncompared). A store that can't be saved to is
        logged: the verdict still stands for now.
        """
        name = song_name(song)
        logger.info(f"Heard {name}: {verdict.kind}, {verdict.heard} of {verdict.expected} swears"
                    + (f" ({verdict.reason})" if verdict.reason else ""))
        if file is None or (verdict.kind == "not_judged" and verdict.how != "compared"):
            return
        try:
            self.store.set_verdict(song["id"], file["size"], file["updated"], verdict, name)
            if verdict.kind == "unsure" or uncompared(verdict):
                reason = verdict.reason or f"heard {verdict.heard} of its {verdict.expected} swears"
                if uncompared(verdict):
                    reason += "; it couldn't be compared with Deezer, so it stays in until it can be"
                self.store.add("unsure", name, reason, song_id=song["id"])
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't keep what was heard of {name}: {type(e).__name__}")


class Outcome(str):
    """
    How a swap ended - "swapped", "only_clean", "left_out" or "couldnt" - or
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
        # What says a swap's watch is to be given up, by the swap's key - only for a retry the page's Stop can reach.
        self._cancel: Dict[str, Callable[[], bool]] = {}

    def stop(self):
        """Ends every swap at its next step, as Nova stops. Each is saved, to be carried on at the next start."""
        self._stopping.set()

    def swap(self, song: Dict, wanted: Wanted, satellite: Optional[str], quiet: bool,
             others: Sequence[Dict] = (), fetch: bool = True) -> Outcome:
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
            others: Other copies which landed with it, judged clean or unsure too: each is set aside
                and forgotten in turn, as the copies of a try are.
            fetch: False when an explicit copy is already in the library, which needs no other:
                the copies are only taken out, and the swap ends "swapped" once they are.

        Returns:
            "swapped" for an explicit copy (or one with nothing to bleep); "only_clean" when every
            try came down clean or unsure; "left_out", with its reason, when anything else went
            wrong once the original was set aside; "couldnt", with its reason, when the original
            couldn't be moved or nothing was set up to move it; or "stopped", as Nova stops.
            Whenever it ends without an explicit copy, the original and every copy the tries
            brought stay in .nova-held, and no clean copy goes back. Each but "stopped" is on the
            page's lists, bar "couldnt" for a song a saved swap already handles ("Nova is already
            swapping it").
        """
        name = song_name(song)
        # Without SoulSync or its admin profile the clean copy is still set aside, and left out: only a
        # missing music folder or Navidrome, which a swap can't be made without, leaves it where it is.
        parts = self._parts(partial=True)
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
            return self._start(song, name, wanted, satellite, quiet, parts, others, fetch)
        finally:
            with self._running_lock:
                self._starting.discard(song["id"])

    def retry(self, entry: Dict, cancel: Optional[Callable[[], bool]] = None) -> Optional[Outcome]:
        """
        Asks again for a song which is Left out (decision 0044, section 5): its original is already
        in .nova-held, so nothing is moved first. SoulSync forgets the original's row, if it hasn't, and
        the row of every other copy held - the last try's were only set aside, and SoulSync's wishlist
        would drop the request as already owned while it has a row for one - then the song is fetched
        through the wishlist and every copy judged, as a swap does.

        An explicit copy ends it "swapped": the entry leaves the Left out list for Swapped, and the
        copies held stay held. Otherwise it ends as a swap does, with every new copy set aside too, and
        the entry stays on the Left out list with its time of trying moved on, so it isn't asked again
        for another 30 days.

        Args:
            entry: A Left out entry as the store keeps it - with its song_id, name, title, artist,
                album, forgotten and held (the original first).
            cancel: Says whether to give up waiting for a copy, e.g. the page's Stop: the watch then ends as
                if none came, with everything held and listed.

        Returns:
            How it ended, or None if it didn't start: the entry isn't one which can be retried, the music
            folder, Navidrome, SoulSync or its admin profile isn't set up (the try isn't used up), or a
            swap already handles the song.
        """
        held = [saved for saved in entry.get("held") or () if isinstance(saved, dict)]
        song_id, title = entry.get("song_id"), entry.get("title")
        name = entry.get("name") or title or ""
        original = original_of({**entry, "held": held})
        if not (original and original.get("original") and original.get("held") and song_id and title):
            return None
        forgotten = bool(entry.get("forgotten"))
        artist = entry.get("artist") or ""
        # Each copy whose row SoulSync may still have, the original first; one with no row is soon done.
        rows = ([] if forgotten else [original]) + [saved for saved in held if saved is not original
                                                    and isinstance(saved.get("original"), str)]
        forget = [{"id": saved.get("id"), "title": title, "artist": artist, "rel": saved["original"]}
                  for saved in rows]
        parts = self._parts(admin_needed=bool(forget))
        if isinstance(parts, str):
            logger.info(f"{name} isn't asked for again now: {parts}")
            return None
        with self._running_lock:
            if song_id in self._starting or self._swapping(song_id):
                return None
            self._starting.add(song_id)
        try:
            swap = {"key": uuid.uuid4().hex, "stage": FORGETTING if forget else FETCHING, "song_id": song_id,
                    "name": name, "named": name, "satellite": None, "quiet": True, "title": title,
                    "artist": artist, "album": entry.get("album"),
                    "copy": forget[0] if forget else {"id": song_id, "title": title, "artist": artist,
                                                      "rel": original["original"]},
                    "held": deepcopy(held), "tries": 0, "forgotten": forgotten,
                    "retry": {"at": entry.get("at"), "tried": entry.get("tried")}}
            if forget[1:]:
                swap["forget_too"] = forget[1:]
            with self._running_lock:
                self._running.add(swap["key"])
                if cancel is not None:
                    self._cancel[swap["key"]] = cancel
            try:
                if not self._save(swap):
                    return None
                logger.info(f"Asking for {name} again, which has been left out since it was last tried")
                return self._carry_on(swap, parts)
            finally:
                with self._running_lock:
                    self._running.discard(swap["key"])
                    self._cancel.pop(swap["key"], None)
        finally:
            with self._running_lock:
                self._starting.discard(song_id)

    def busy_with(self, song_id: str) -> bool:
        """
        Whether a swap or a retry has the song in hand: starting, running or saved. Put back asks, as a swap
        is saved only once it has begun.
        """
        with self._running_lock:
            return song_id in self._starting or self._swapping(song_id)

    def hold(self, song_id: str) -> bool:
        """
        Takes a song against any swap or retry which might start on it, for Put back - atomically with a
        swap's own start, so one can't begin between Put back's look and its move. Give it back with release.

        Returns:
            False if a swap or retry has the song in hand already, and nothing is held.
        """
        with self._running_lock:
            if song_id in self._starting or self._swapping(song_id):
                return False
            self._starting.add(song_id)
            return True

    def release(self, song_id: str):
        """Gives back a song taken with hold."""
        with self._running_lock:
            self._starting.discard(song_id)

    def _swapping(self, song_id: str) -> bool:
        """Whether a saved swap handles the song: as the song it swaps, or a copy a later try brought."""
        for swap in self.store.swaps():
            pending = [copy.get("id") for copy in swap.get("pending") or () if isinstance(copy, dict)]
            if song_id in [swap.get("song_id"), (swap.get("copy") or {}).get("id"), *pending]:
                return True
        return False

    def _start(self, song: Dict, name: str, wanted: Wanted, satellite: Optional[str], quiet: bool,
               parts: Parts, others: Sequence[Dict], fetch: bool) -> Outcome:
        """Saves a new swap of a song and runs it - see swap."""
        try:
            rel = parts[3].song_file(song["id"])["path"]
            pending = [_copy(other, parts[3].song_file(other["id"])["path"]) for other in others]
        except NavidromeError as e:
            return self._list(name, song["id"], "couldnt", str(e))
        swap = {"key": uuid.uuid4().hex, "stage": SETTING_ASIDE, "song_id": song["id"], "name": name,
                "named": wanted.name, "satellite": satellite, "quiet": quiet, "title": wanted.title,
                "artist": wanted.artist, "album": _album(song), "copy": _copy(song, rel), "held": [], "tries": 0}
        if pending:
            swap["pending"] = pending
        if not fetch:
            swap["fetch"] = False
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
        goes on watching while its time limit lasts, and is left out once it's past; one moved
        but not yet fetched for goes on, as does one about to set aside a later try's copy, or
        the copies of a try not judged explicit. One whose copy moved before where it went was
        saved is left out, if one was set aside before it, and says where to look. Without the
        music folder they're all left for later, as nothing can be set aside. Swaps running now
        are left alone.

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
        """One saved swap, carried on or left out - None if it ended with nothing to say."""
        if self._original_back_in_place(swap, folder):
            parts = self._parts(partial=True)
            if isinstance(parts, str):
                return self._end(swap, "couldnt", parts)
            return self._carry_on(swap, parts)
        stage = swap.get("stage")
        if stage == SETTING_ASIDE:
            rel = (swap.get("copy") or {}).get("rel")
            in_place = bool(rel) and os.path.lexists(os.path.join(folder.root, rel))
            if not swap.get("held"):
                if in_place:
                    # Stopped before the first copy moved: nothing to carry on or leave out.
                    self._end_saved(swap)
                    logger.info(f"The swap of {swap.get('name')} hadn't moved anything, so it's ended")
                    return None
                return self._end(swap, "couldnt", WHERE_NOT_SAVED)
            if not in_place:
                # A later try's copy moved before where it went was saved: never guessed at, and
                # the original stays held.
                return self._leave_out(swap, (folder, self._soulsync(), None, self._library()), WHERE_NOT_SAVED)
            # A later try's copy, not moved yet: it needs only the music folder, so the swap carries
            # on from that try, and ends when it has forgotten what it can.
            parts = self._parts(partial=True)
            if isinstance(parts, str):
                return self._leave_out(swap, (folder, self._soulsync(), None, self._library()), parts)
            return self._carry_on(swap, parts)
        # Watching and leaving out need no admin profile; every other step leads to forgetting a copy, which does.
        parts = self._parts(admin_needed=stage not in (WATCHING, PUTTING_BACK))
        if isinstance(parts, str):
            # Can't be carried on: the original and the copies set aside stay held, and it's left out.
            return self._leave_out(swap, (folder, self._soulsync(), None, self._library()), parts,
                                   unwish=stage == WATCHING)
        return self._carry_on(swap, parts)

    def _original_back_in_place(self, swap: Dict, folder: MusicFolder) -> bool:
        """
        Sets a swap saved by the Nova before 0044 to set its original aside again, if that Nova put it
        back before it stopped: it's gone from .nova-held and is at its own path, a clean copy in the
        library. Listing it as held would give paths with nothing at them.

        Args:
            swap: The saved swap, changed in place.
            folder: The music folder.

        Returns:
            Whether it was.
        """
        held = swap.get("held") or []
        if not held or not isinstance(held[0], dict) or not held[0].get("original") or not held[0].get("held"):
            return False
        if os.path.lexists(os.path.join(folder.root, HELD, held[0]["held"])):
            return False
        if not os.path.lexists(os.path.join(folder.root, held[0]["original"])):
            return False
        logger.info(f"The original of {swap.get('name')} was put back before the swap stopped, so it's set aside again")
        rel = held[0]["original"]
        swap["held"] = held[1:]
        swap["copy"] = {"id": swap.get("song_id"), "title": swap.get("title") or "", "artist": swap.get("artist") or "",
                        "rel": rel}
        swap["pending"] = []
        swap["stage"] = SETTING_ASIDE
        # The original is set aside again as the first of the held copies, where Put back and a retry read it.
        swap["reholding"] = True
        if not swap.get("rejected"):
            swap["rejected"] = {"kind": "left_out", "reason": swap.get("reason") or WENT_WRONG, "listed": None,
                                "ids": []}
        self._save(swap)
        return True

    def _tell(self, swap: Dict, outcome: Optional[Outcome]):
        """Says how a download's swap carried on after a restart ended. The library check's say nothing."""
        if outcome is None or outcome == STOPPED or swap.get("quiet", True):
            return
        try:
            self._say(swap.get("satellite"), swap_said(swap.get("named") or swap.get("name") or "", outcome))
        except Exception:
            logger.exception(f"How the swap of {swap.get('name')} ended couldn't be said")

    def _parts(self, admin_needed: bool = True, partial: bool = False) -> Union[Parts, str]:
        """
        What a swap needs, or why it can't be made - nothing is moved without all of it.

        Args:
            admin_needed: False for a swap only watching, which can go on without the admin
                profile; the admin is then None if it isn't set up, and a copy that needs
                forgetting isn't moved.
            partial: True for a swap which sets a copy aside: it needs only the music folder and
                Navidrome, and SoulSync and the admin are None if they aren't set up.
        """
        folder = self._folder()
        problem = folder.usable() if folder is not None else "no music folder is set"
        if problem:
            return problem
        admin = self._admin()
        if admin is None and admin_needed and not partial:
            return NO_ADMIN
        soulsync = self._soulsync()
        if soulsync is None and not partial:
            return NO_SOULSYNC
        library = self._library()
        if library is None:
            return NO_NAVIDROME
        return folder, soulsync, admin, library

    def lacks(self) -> Optional[str]:
        """
        What swapping lacks now, said as the page's lists say it - the music folder, Navidrome, SoulSync or its
        admin profile - or None. Without the first two a clean song is only listed; without the others it is
        taken out but no explicit copy is asked for. Read from the settings and keys as they are, as the
        settings page asks every minute: nothing is made, so nothing is logged.
        """
        folder = self._folder()
        problem = folder.usable() if folder is not None else "no music folder is set"
        if problem:
            return problem
        if self._library() is None:
            return NO_NAVIDROME
        if not (self.config.section("soulsync").get("url") or "").strip() \
                or not (os.getenv("SOULSYNC_API_KEY") or "").strip():
            return NO_SOULSYNC
        if not (self.config.section("clean_check").get("soulsync_admin") or "").strip() \
                or not os.getenv("SOULSYNC_ADMIN_PASSWORD"):
            return NO_ADMIN
        return None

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
                try:
                    held = folder.set_aside(swap["copy"]["rel"])
                except MusicFolderError as e:
                    # Nothing of this copy moved: set_aside puts back what it moved. With nothing
                    # set aside yet, nothing moved at all, and the clean file stays - the one way
                    # one does - to be tried again. Otherwise the copy which wouldn't move is still
                    # in the library, listed as couldn't swap so a check takes it out later, and the
                    # original and the copies set aside before it are left out.
                    if swap["held"]:
                        stuck = swap["copy"].get("id")
                        outcome = self._leave_out(swap, parts, e.reason)
                        # After the swap ended, which takes the song's own entry off the couldn't swap
                        # list - and a copy filed where the original was has the original's id.
                        self._list(swap["name"], stuck, "couldnt", e.reason)
                        return outcome
                    return self._end(swap, "couldnt", e.reason)
                # With the copy's id, so the library check knows it.
                record = {**asdict(held), "id": swap["copy"].get("id")}
                if swap.pop("reholding", False):
                    swap["held"].insert(0, record)
                else:
                    swap["held"].append(record)
                if not rejected:
                    self._next(swap, DROPPING)
                elif swap.get("pending"):
                    # Another copy the same try brought, set aside in its turn.
                    swap["copy"] = swap["pending"].pop(0)
                    self._save(swap)
                else:
                    # Nothing to forget or fetch for these: the swap ends as the copies were judged.
                    return self._leave_out(swap, parts, None)
            elif stage == DROPPING:
                dropped = self._dropped(library, swap["copy"])
                if dropped is None:
                    break
                if not dropped:
                    return self._leave_out(swap, parts, STILL_LISTED)
                self._next(swap, FORGETTING)
            elif stage == FORGETTING:
                if soulsync is None:
                    return self._leave_out(swap, parts, NO_SOULSYNC_ASKED)
                if admin is None:
                    return self._leave_out(swap, parts, NO_ADMIN_ASKED)
                copy = swap["copy"]
                try:
                    reason = None if admin.forget(soulsync, copy["title"], copy["artist"], copy["rel"]) \
                        else NOT_FORGOTTEN
                except SoulSyncError as e:
                    reason = e.reason or "SoulSync couldn't be asked"
                if reason:
                    return self._leave_out(swap, parts, reason)
                # The original is the first copy forgotten; a later retry forgets it first if it wasn't.
                swap["forgotten"] = True
                if swap.get("forget_too"):
                    # A retry's other held copies, each forgotten in its turn before the song is asked for.
                    swap["copy"] = swap["forget_too"].pop(0)
                    self._next(swap, FORGETTING)
                elif swap.get("pending"):
                    # Another clean copy the same try brought, set aside in its turn.
                    swap["copy"] = swap["pending"].pop(0)
                    self._next(swap, SETTING_ASIDE)
                elif swap.get("fetch") is False:
                    # An explicit copy is in the library already: these were only to be taken out.
                    return self._end(swap, "swapped", "")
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
                    why = STOPPED_WAITING if swap.get("cancelled") else NOT_IN_TIME
                    if swap["tries"] > 1:
                        # Every try which landed came down clean, and the last didn't land: the song
                        # only comes down clean (seen live on 17 Nov), so it's left out.
                        landed = swap["tries"] - 1
                        swap["rejected"] = {"kind": "only_clean", "listed": None, "ids": [],
                                            "reason": f"{landed} {'copy' if landed == 1 else 'copies'} came "
                                                      f"down clean, and {why}"}
                        return self._leave_out(swap, parts, None, unwish=True)
                    return self._leave_out(swap, parts, why, unwish=True)
                ended = self._judge(swap, library, new, parts)
                if ended:
                    return ended
            elif stage == PUTTING_BACK:
                return self._leave_out(swap, parts, swap.get("reason"))
            else:
                return self._leave_out(swap, parts, f"its saved step, {stage!r}, wasn't one Nova knows")
        return STOPPED

    def _fetch(self, swap: Dict, soulsync: SoulSync, library: NavidromeLibrary, parts: Parts) -> Optional[Outcome]:
        """Asks SoulSync for the song again, saved as watching first - None once it's asked for."""
        try:
            request = soulsync.find_song(swap["title"], swap["artist"], swap["album"])
        except SoulSyncError as e:
            # Nothing was put on the wishlist, so there's nothing to take off it.
            return self._leave_out(swap, parts, e.reason or "SoulSync couldn't be asked")
        # Looked for by the title asked for, SoulSync's artist and the title it found - which may
        # have more words, "Endless Love" for "Endless" - as a download is, and only what isn't
        # listed now counts.
        before = self._listed(library, Wanted(swap["title"], request.artist, "track", request.title))
        if before is None:
            # Without it, a copy already there could be taken for the one asked for.
            return self._leave_out(swap, parts, NAVIDROME_UNASKED)
        swap.update(stage=WATCHING, tries=swap["tries"] + 1, track_id=request.track.get("id"),
                    sought_artist=request.artist, sought_title=request.title, before=sorted(before),
                    asked_at=self._now(), limit=song_limit(self.config))
        # Before asking, so a restart which comes before the answer still takes it off the wishlist.
        self._save(swap)
        try:
            soulsync.request_song(request)
        except SoulSyncError as e:
            return self._leave_out(swap, parts, e.reason or "SoulSync couldn't be asked", unwish=True)
        logger.info(f"Asked SoulSync for {swap['name']} again, try {swap['tries']}")
        return None

    def _judge(self, swap: Dict, library: NavidromeLibrary, new: List[Dict], parts: Parts) -> Optional[Outcome]:
        """
        Hears the copies SoulSync brought and ends the swap by what they are: an explicit one
        is swapped in; one not judged is set aside with the rest, and the swap ends with the
        original left out; and when they're all clean or unsure - doubt counts as clean - with
        tries to spare, each is set aside in turn, and None is returned to fetch again.
        """
        heard = self.ears.hear_each(new, download=not swap["quiet"])
        if self._stopping.is_set():
            # Heard as the worker was closed: not judged, but only because Nova is stopping.
            return STOPPED
        verdict, copy = best_heard(heard)
        if verdict.kind in ("explicit", "too_few"):
            # Any other copy which landed with it, clean or unsure, is set aside: no clean song stays in.
            bad = [other for other_verdict, other in heard if other_verdict.kind in ("clean", "unsure")]
            if bad:
                return self._set_aside_all(swap, parts, bad, bad[0], "clean copy",
                                           rejected={"kind": "swapped", "reason": "", "listed": None,
                                                     "ids": [other.get("id") for other in bad]})
            return self._end(swap, "swapped", "")
        if verdict.kind not in ("clean", "unsure"):
            # Not judged: with nothing to say it's explicit, it can't be kept.
            return self._reject(swap, parts, new, copy, "left_out", verdict.reason,
                                listed=f"couldn't check the copy SoulSync brought: {verdict.reason}")
        if swap["tries"] > self._tries():
            # Every try came down clean or unsure: the last try's copies are set aside as the earlier
            # ones were, and nothing goes back - seen live on 17 Nov, when the last try's MP3, as
            # clean, was kept in the place of his FLAC. Their ids are listed, so the library check
            # knows them - SoulSync may file them somewhere else, under another id.
            return self._reject(swap, parts, new, copy, "only_clean",
                                f"{swap['tries']} copies came down clean or not plainly explicit")
        # Only ever when every copy heard was clean or unsure: each goes, the one given first.
        return self._set_aside_all(swap, parts, new, copy, "clean copy")

    def _reject(self, swap: Dict, parts: Parts, new: List[Dict], copy: Dict, kind: str, reason: str,
                listed: Optional[str] = None) -> Optional[Outcome]:
        """
        Sets aside every copy a try brought, none of which was judged explicit - or the last
        try's clean ones: the swap is saved as rejecting first, and each copy is set aside in
        turn by _run, which then ends the swap with them and the original left out, as the
        copies were judged. Nothing is deleted.

        Args:
            swap: The swap.
            parts: The music folder, SoulSync, its admin and Navidrome.
            new: The copies the try brought.
            copy: The one the verdict is of.
            kind: How the swap ends once the copies are set aside, "left_out" or "only_clean".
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
            # Nothing of these copies moved: they stay in the library, for a check to swap, and the
            # original and the earlier ones stay held.
            return self._leave_out(swap, parts, f"couldn't find the {what} SoulSync brought: {e}")
        swap.update(stage=SETTING_ASIDE, copy=files[0], pending=files[1:])
        if not self._save(swap):
            # Nothing new moves without where it goes being saved; the copies stay in the library,
            # for a check to swap, and the original and the earlier ones stay held.
            return self._leave_out(swap, parts, NOT_SAVED)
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
            cancel = self._cancel.get(swap["key"])
            if cancel is not None and cancel():
                swap["cancelled"] = True
                return []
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

    def _leave_out(self, swap: Dict, parts, reason: Optional[str], unwish: bool = False) -> Outcome:
        """
        Ends a swap without an explicit copy (decision 0044, section 4): takes its request off
        SoulSync's wishlist, if it made one, so nothing lands later; and leaves the original and
        every copy set aside in .nova-held. No clean copy goes back. The song is listed as Left
        out, with the titles and held paths Put back and a later retry need.

        Args:
            swap: The swap.
            parts: The music folder, SoulSync, its admin and Navidrome - SoulSync None if it
                isn't set up, when the wishlist is left alone.
            reason: Why it couldn't go on; None, for a swap which set aside copies not judged
                explicit (or only clean), when nothing went wrong and it ends as they were judged.
            unwish: Whether SoulSync was asked for it, so it comes off the wishlist.

        Returns:
            "couldnt", with the reason, when nothing was set aside - the original is still where
            it was, and a check tries it again; else "only_clean" or "left_out" with the reason.
        """
        soulsync = parts[1]
        rejected = swap.get("rejected")
        given = reason
        if reason is None:
            reason = rejected["reason"] if rejected else WENT_WRONG
        if unwish and swap.get("track_id"):
            if soulsync is not None:
                soulsync.unwish(swap["track_id"])
            else:
                logger.warning(f"{swap['name']} couldn't be taken off SoulSync's wishlist, as it isn't set up")
        if rejected and given is None and rejected.get("kind") == "swapped":
            # The clean copies which landed beside an explicit one are set aside: the song is swapped.
            return self._end(swap, "swapped", "")
        if swap.get("fetch") is False:
            # Only clean copies beside an explicit one which is in the library were to be taken out: whatever
            # stopped that, the song is swapped, and any copy left in the library is noted below, for the next check to take out.
            logger.info(f"{swap['name']} still has an explicit copy, though taking its clean ones out stopped: {reason}")
            # The copies still in the library are noted, so the library check takes them out without asking
            # SoulSync for another explicit copy, which is already there.
            left = [copy["id"] for copy in swap.get("pending") or () if isinstance(copy, dict) and copy.get("id")]
            if swap.get("stage") == SETTING_ASIDE and (swap.get("copy") or {}).get("id"):
                left.append(swap["copy"]["id"])
            for song_id in left:
                try:
                    self.store.mark_take_out(song_id)
                except OSError as e:
                    logger.error(f"Couldn't note that {swap['name']} has a clean copy to take out: {type(e).__name__}")
            return self._end(swap, "swapped", "")
        held = swap.get("held") or []
        if not held:
            return self._end(swap, "couldnt", reason)
        # The copies a try brought and every one set aside after the original are listed, so the
        # library check knows them. Those a swap meant to set aside are, whatever else went wrong:
        # after a failure to find them, they are still in the library, and the check must swap them.
        kept = [saved.get("id") for saved in held[1:]]
        if rejected and given is None:
            kept += rejected.get("ids") or []
        kept = [copy_id for copy_id in dict.fromkeys(kept) if copy_id]
        # A swap saved by the Nova before 0044 may carry a rejected kind of "unsure" or "not_judged": only
        # "only_clean" is a kind of its own now, and anything else is left out.
        kind = "only_clean" if rejected and given is None and rejected.get("kind") == "only_clean" else "left_out"
        return self._end(swap, kind, reason, listed=rejected.get("listed") if rejected and given is None else None,
                         kept=kept, held=held, title=swap.get("title"), artist=swap.get("artist"),
                         album=swap.get("album"), forgotten=bool(swap.get("forgotten")))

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
        if kind not in LISTS and swap.get("held"):
            # Never end a swap which set copies aside without listing it: they'd be held and forgotten.
            kind = "left_out"
        logger.info(f"The swap of {swap['name']} ended {kind}" + (f": {reason}" if reason else ""))
        if kind in LISTS:
            # Ears listed a copy heard unsure under its own name and id: with the swap's entry, which
            # has every copy's id, that would be two.
            # Every copy the swap set aside - the explicit one's company, too - has left the library, so it
            # is no longer unsure.
            ids = list(extra.get("kept") or ())
            if kind == "swapped":
                ids += [saved.get("id") for saved in swap.get("held") or () if isinstance(saved, dict)]
                ids += (swap.get("rejected") or {}).get("ids") or []
            for copy_id in dict.fromkeys(copy_id for copy_id in ids if copy_id):
                try:
                    self.store.discard("unsure", copy_id)
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the Unsure list: {type(e).__name__}")
            if kind == "swapped" and swap.get("fetch") is False:
                # Taken out, whether or not it was noted for the check to take out.
                for saved in swap.get("held") or ():
                    try:
                        self.store.clear_take_out((saved or {}).get("id") or "")
                    except OSError as e:
                        logger.error(f"Couldn't clear a note of {swap['name']}: {type(e).__name__}")
            if kind == "swapped" and swap.get("song_id"):
                # A Left out song asked for again which came down explicit leaves that list for this one.
                try:
                    self.store.discard("only_clean", swap["song_id"])
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the Left out list: {type(e).__name__}")
            if LISTS[kind] != "couldnt" and swap.get("song_id"):
                # A put-back which failed was listed as couldn't swap at once: it mustn't stay on two lists.
                try:
                    self.store.discard("couldnt", swap["song_id"])
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the Couldn't swap list: {type(e).__name__}")
            if swap.get("song_id"):
                # Ears listed an unsure song as it was heard; swapped or left out, it mustn't stay there.
                try:
                    self.store.discard("unsure", swap["song_id"])
                except (OSError, ValueError) as e:
                    logger.error(f"Couldn't take {swap['name']} off the Unsure list: {type(e).__name__}")
            if kind == "swapped" and (swap.get("retry") or swap.get("fetch") is False) and swap.get("held"):
                # The copies stay held, and listed - it's the only record of where they are.
                extra.setdefault("held", deepcopy(swap["held"]))
            if swap.get("retry") and LISTS[kind] == "only_clean":
                # Asked for again and still left out: when it was tried is kept apart from when it was
                # first listed, which the weekly note counts by and which is not a new entry.
                extra.update(**({"at": swap["retry"]["at"]} if swap["retry"].get("at") else {}))
                # Stopped from the page isn't a try which brought no copy: it keeps its old time, and so is
                # asked for at the next check.
                if not swap.get("cancelled"):
                    extra["tried"] = self._now()
                elif swap["retry"].get("tried"):
                    extra["tried"] = swap["retry"]["tried"]
            # The outcome keeps the reason as it's said; the page's list has it as it's read.
            self._list(swap["name"], swap.get("song_id"), LISTS[kind], listed or as_shown(reason), **extra)
        return Outcome(kind, reason)

    def _list(self, name: str, song_id: Optional[str], kind: str, reason: str, **extra) -> Outcome:
        """Puts a song on one of the page's lists; a list that can't be saved is logged."""
        if kind == "couldnt" and song_id:
            # A song which couldn't be swapped isn't also unsure: Ears listed it so when it was heard.
            try:
                self.store.discard("unsure", song_id)
            except (OSError, ValueError) as e:
                logger.error(f"Couldn't take {name} off the Unsure list: {type(e).__name__}")
        try:
            self.store.add(kind, name, reason, song_id=song_id, **extra)
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't list {name} as {kind}: {type(e).__name__}")
        return Outcome(kind, reason)
