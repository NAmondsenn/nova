"""
Clean Check Module
The library check (decision 0022, section 5, and 0044): every song in Navidrome judged by comparison
with Deezer's releases or heard against its lyrics, one at a time, in the background, and each one
judged clean or unsure swapped quietly for an explicit copy.

Only songs which are new, or whose file has changed since they were last judged (or were judged before
0044's method), are judged. A song whose lyrics have too few swears is passed over without being
listened to - Ears reads the lyrics first. A song judged clean before whose swap couldn't be made is
swapped again without being judged. After the songs, each Left out song last tried 30 days ago is asked
for again. A download's hearing goes ahead: the check waits while one is being heard.

The check says nothing aloud and sends nothing to the phone; how it went is on the settings
page. Its progress is saved after each song, so a restart carries it on from the song it was
on, and the page's Stop ends it once the song it's on is done. With Navidrome out of reach it
tries the same song again each minute for a while, then pauses, to carry on at the next start. It
pauses too once songs in a row can't be heard, as listening isn't working, and the page says why.
"""

import logging
import os
import re
import shutil
import threading
import time
from typing import Callable, Dict, List, Optional

import requests
import yaml

from voice_assistant import paths, storage
from voice_assistant.clean_ear import uncompared
from voice_assistant.clean_store import KINDS, CleanStore, original_of
from voice_assistant.clean_swap import Ears, Swapper, song_name
from voice_assistant.downloads import NAVIDROME_ERRORS, Wanted, _without_clean_note
from voice_assistant.music_folder import HELD_GONE, NEW_COPY, PUT_BACK, Held, MusicFolder
from voice_assistant.navidrome import NavidromeError, NavidromeLibrary

logger = logging.getLogger(__name__)

# How many albums Navidrome is asked for at a time - the most getAlbumList2 gives.
PAGE = 500

# How long a Left out song waits, from when it was listed or last asked for, before SoulSync is asked for
# it again (decision 0044, section 5): 30 days, in seconds.
LEFT_OUT_RETRY_AFTER = 30 * 24 * 3600
# How many Left out songs a check asks for again, the longest waiting first: each can take the song time
# limit, and the rest wait for the next night.
LEFT_OUT_RETRIES_PER_CHECK = 5

# Seconds between looks at whether a download is still being heard, while the check waits.
BUSY_POLL = 5

# With Navidrome out of reach - as after the brain's machine restarts, when the brain can be up before it - the
# same song, or the listing, is tried again this many times, this many seconds apart, before
# the check pauses, rather than every song being used up as not judged.
RETRIES = 10
RETRY_AFTER = 60

# A song not judged because Navidrome couldn't be reached, by the reason Ears gives: "couldn't
# reach Navidrome (ConnectionError)", or the library's "Couldn't ask Navidrome for the song's
# file: ConnectTimeout" - or "...: HTTPError 502" while it starts.
OUT_OF_REACH = re.compile(r"^(couldn't reach Navidrome \(|Couldn't ask Navidrome for [^:]+: "
                          r"(\w*(Connect|Timeout|Proxy)\w*|HTTPError 5\d\d)$)")

# What's kept of each song still to do: enough to hear it (its lyrics are looked up on LRCLIB
# by title, artist and length) and to ask SoulSync for it again - and "swap", for one heard
# clean before, which is swapped without being heard again.
KEPT = ("id", "title", "artist", "artists", "album", "duration")

# How a song ended for the check: done with, to be heard again at the next start as Nova
# stops, or not heard as Navidrome couldn't be reached.
DONE = "done"
AGAIN = "again"
UNREACHED = "unreached"

# Why a check ended early, as the page says it.
NO_NAVIDROME = ("Checking the library needs Navidrome, which isn't set up. "
                "Add its address and user under Music, and its password under Keys.")
SWITCHED_OFF = ("Keeping clean songs out is switched off. Switch on \"Keep clean songs out of the library\" "
                "under Music, to check the library.")
WENT_WRONG = "Something went wrong part way through the library check, so it stopped."
PAUSED = "Navidrome couldn't be reached, so the library check stopped here and carries on next time."
# Songs in a row couldn't be heard, so every song after would fail the same way (see Ears.listening_broken).
LISTENING_BROKEN = "Listening isn't working ({reason}), so the library check stopped here and carries on next time."


def out_of_reach(error: Exception) -> bool:
    """Whether a request failed because Navidrome couldn't be reached, rather than answered."""
    if isinstance(error, (requests.ConnectionError, requests.Timeout)):
        return True
    status = getattr(getattr(error, "response", None), "status_code", None)
    return isinstance(error, requests.HTTPError) and isinstance(status, int) and status >= 500


# The step keep_switched_on takes once, as the clean songs file notes it.
SWITCH_KEPT_ON = "switch_kept_on"
# The file in the data folder's update folder which holds the commit an update came from, while the update can
# still be taken back (see brain_update.py): there from the updater's "ready" until the new code has run a minute.
PREVIOUS = "previous"


def keep_switched_on(config, store: CleanStore, path: Optional[str] = None, update_folder: Optional[str] = None):
    """
    Keeps clean songs out for an install which already did before the switch came, once, as it updates: the
    switch ships off, so a new install sends nothing to Deezer or LRCLIB until it's asked to, but one whose clean
    songs file shows the check has run (a verdict, a list entry or a swap) is switched on in its own settings file,
    unless that names the switch already. Noted in the clean songs file once done, so switching it off on the page
    later, which takes the line out as off is the default, is never undone. What fails is logged, and the switch
    stays as it is - off keeps every song - to be tried again at the next start.

    While the update can still be taken back it is switched on in the running settings only, and neither written
    nor noted: the version before refuses a setting it doesn't know, so a take-back to it would never start again.
    The next start, once the update has held, writes it - unless it was saved on the page meanwhile, which notes
    the step done (see Brain.apply_settings).

    Args:
        config: The running settings, which are switched on too.
        store: The clean songs file.
        path: The install's own settings file, ~/.config/nova/config.yaml unless given.
        update_folder: The data folder's update folder, where PREVIOUS is, ~/.local/share/nova/update unless given.
    """
    if store.done_once(SWITCH_KEPT_ON):
        return
    path = path or paths.CONFIG_FILE
    update_folder = update_folder or os.path.join(paths.DATA_DIR, "update")
    if store.judged_any():
        try:
            with open(path) as file:
                settings = yaml.safe_load(file) or {}
            existed = True
        except FileNotFoundError:
            settings, existed = {}, False
        except (OSError, yaml.YAMLError) as e:
            logger.error(f"Couldn't read {path} to keep clean songs out as before: {type(e).__name__}")
            return
        if not isinstance(settings, dict) or not isinstance(settings.get("clean_check") or {}, dict):
            logger.error(f"Couldn't keep clean songs out as before: {path} isn't settings as Nova writes them")
            return
        if "enabled" not in (settings.get("clean_check") or {}):
            if os.path.lexists(os.path.join(update_folder, PREVIOUS)):
                config.apply({("clean_check", "enabled"): True})
                logger.info("Keeping clean songs out is switched on, as it was before the switch came; it's saved in "
                            "the settings once the update can no longer be taken back")
                return
            settings["clean_check"] = {**(settings.get("clean_check") or {}), "enabled": True}
            # The settings page's own header: imported here, as the page imports most of Nova.
            from voice_assistant.settings_page import SETTINGS_HEADER
            try:
                # The file as it was kept beside it, as the settings page and kept_settings keep it.
                if existed:
                    shutil.copyfile(path, path + ".bak")
                    os.chmod(path + ".bak", 0o600)
                storage.save_text(path, SETTINGS_HEADER + yaml.safe_dump(settings, sort_keys=False, allow_unicode=True))
            except OSError as e:
                logger.error(f"Couldn't keep clean songs out as before, in {path}: {type(e).__name__}")
                return
            config.apply({("clean_check", "enabled"): True})
            logger.info("Keeping clean songs out is switched on, as it was before the switch came")
    try:
        store.note_once(SWITCH_KEPT_ON)
    except OSError as e:
        logger.error(f"Couldn't note that the clean songs switch was kept: {type(e).__name__}")


class CleanCheck:
    """Checks the whole library for clean songs, one at a time, on a thread of its own."""

    def __init__(self, ears: Ears, swapper: Swapper, store: CleanStore,
                 library_factory: Callable[[], Optional[NavidromeLibrary]],
                 folder_factory: Callable[[], Optional[MusicFolder]] = lambda: None,
                 wait: Optional[Callable[[float], bool]] = None, now: Callable[[], float] = time.time,
                 switched_on: Callable[[], bool] = lambda: False):
        """
        Args:
            ears: Hears each song - the brain's own, so the check and the downloads take turns.
            swapper: Swaps a song heard clean.
            store: Where the check's progress, and the page's lists, are kept.
            library_factory: Gives the NavidromeLibrary, or None if it isn't set up.
            folder_factory: Gives the MusicFolder from the settings as they are now, for how
                many songs are held.
            wait: Waits the seconds given - for a download to be heard, or for Navidrome - and
                says whether the check is stopping: by default the wait of the event stop and
                close set.
            now: The wall clock, in seconds - for when the last check finished.
            switched_on: Whether keeping clean songs out is switched on now (clean_store.switched_on): off, no
                check starts or carries on, and one running ends after the song it's on.
        """
        self._ears = ears
        self._switched_on = switched_on
        self._swapper = swapper
        self._store = store
        self._library = library_factory
        self._folder = folder_factory
        self._now = now
        self._lock = threading.Lock()
        # One Put back at a time, so a double press can't move a song twice.
        self._put_back_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        # The page's Stop: the check ends after the song it's on, and isn't carried on.
        self._stop_asked = threading.Event()
        # Nova stopping: the check ends as soon as it can, and is carried on at the next start.
        self._closing = threading.Event()
        # Cuts a wait short, for either of them.
        self._woken = threading.Event()
        self._wait = wait or self._woken.wait
        self._progress = self._saved()

    def start(self) -> Dict:
        """
        Starts a check of the whole library, in the background - or carries on one paused as
        Navidrome couldn't be reached, from the song it was on.

        Returns:
            {"success", "message"} - refused while a check is running, without Navidrome, or as
            Nova stops.
        """
        if self._library() is None:
            return {"success": False, "message": NO_NAVIDROME}
        if not self._switched_on():
            return {"success": False, "message": SWITCHED_OFF}
        with self._lock:
            if self._thread is not None:
                return {"success": False, "message": "The library check is already running."}
            if self._closing.is_set():
                return {"success": False, "message": "Nova is stopping, so the library can't be checked now."}
            if self._progress.get("paused"):
                self._progress = {**self._progress, "running": True, "paused": False, "error": None}
                message = "Carrying on the library check."
            else:
                self._progress = {"running": True, "paused": False, "done": 0, "total": 0, "current": None,
                                  "queue": None, "last_finished": self._progress.get("last_finished"),
                                  "error": None}
                message = "Checking the library."
            self._save()
            self._go()
        logger.info(message)
        return {"success": True, "message": message}

    def stop(self) -> Dict:
        """
        Ends the check once the song it's on is done - the page's Stop. It isn't carried on at
        the next start. A check paused as Navidrome couldn't be reached is dropped, with its
        saved queue, so the next Start checks the whole library afresh.

        Returns:
            {"success", "message"}.
        """
        with self._lock:
            if self._thread is None and self._progress.get("paused"):
                self._progress = {**self._progress, "running": False, "paused": False, "current": None,
                                  "queue": None, "error": None}
                self._save()
                logger.info("The paused library check was dropped")
                return {"success": True, "message": "The paused library check is dropped."}
            if self._thread is None:
                return {"success": False, "message": "The library check isn't running."}
            self._stop_asked.set()
            self._woken.set()
        logger.info("The library check will stop after this song")
        return {"success": True, "message": "The library check will stop after this song."}

    def close(self):
        """
        Ends the check as Nova stops, kept as it is to be carried on at the next start. A song
        cut short by the listening worker closing is heard again then.
        """
        self._closing.set()
        self._woken.set()

    def resume(self):
        """
        Carries on a check a restart stopped, or one paused as Navidrome couldn't be reached:
        from its saved queue, or from listing the library again if it hadn't one yet.
        """
        with self._lock:
            progress = self._progress
            if self._thread is not None or self._closing.is_set() \
                    or not (progress.get("running") or progress.get("paused")):
                return
            if not self._switched_on():
                # Kept as it is, to carry on if it's switched on again.
                logger.info("The library check isn't carried on, as keeping clean songs out is switched off")
                return
            self._progress = {**progress, "running": True, "paused": False, "error": None}
            logger.info(f"Carrying on the library check, {progress.get('done', 0)} of "
                        f"{progress.get('total', 0)} songs done")
            self._go()

    def state(self) -> Dict:
        """
        Returns:
            How the check is going, for the settings page: running; phase - "listing" while
            the songs are being listed, "checking" while they're heard, else None; done, total,
            current (the song being heard, "Gunna - endless", or None); last_finished (seconds
            since the epoch, or None); paused, when Navidrome couldn't be reached and the check
            carries on at the next start or Start; error (a sentence saying why the last check
            ended early, or None); the four lists - swapped, only_clean, unsure and couldnt,
            newest first - held, how many songs wait in the music folder's .nova-held (0 if
            the folder isn't usable), and lacks, what swapping lacks now, e.g. "no music folder
            is set", or None (see Swapper.lacks).
        """
        with self._lock:
            progress = dict(self._progress)
        running = bool(progress.get("running"))
        state = {"running": running,
                 "phase": ("listing" if progress.get("queue") is None else "checking") if running else None,
                 "done": progress.get("done", 0), "total": progress.get("total", 0),
                 "current": progress.get("current"), "last_finished": progress.get("last_finished"),
                 "paused": bool(progress.get("paused")), "error": progress.get("error")}
        for kind in KINDS:
            state[kind] = self._store.listed(kind)
        # "Left out" is the entries which hold their copies (decision 0044). One saved before that has
        # its original still in the library, so it's shown under Couldn't swap until it's swapped.
        left_out = state["only_clean"]
        state["only_clean"] = [entry for entry in left_out if entry.get("held")]
        state["couldnt"] = state["couldnt"] + [entry for entry in left_out if not entry.get("held")]
        state["held"] = self._held()
        state["lacks"] = self._swapper.lacks()
        return state

    def put_back(self, song_id: str) -> Dict:
        """
        Puts a Left out song's original back where it was, on his word that it is explicit (decision
        0044, section 6): the original and its lyrics return to their own path through the music folder's
        move, which never overwrites; Navidrome is asked to scan; the song comes off the Left out list; and
        the file is recorded as explicit on his word, by its path and size, so no check takes it out again
        until the file changes. The copies of the tries stay in .nova-held.

        It is quick - a few file moves and one request to Navidrome, which doesn't wait for the scan - so
        the settings page asks it on the request's own thread.

        Args:
            song_id: Navidrome's id for the song, as its Left out entry has it.

        Returns:
            {"success", "message"}. Nothing moves, and the entry stays, if something now sits at the
            original's path, the original has left the holding folder, a retry is asking for the song, or
            the music folder isn't usable.
        """
        with self._put_back_lock:
            entry = next((e for e in self._store.listed("only_clean")
                          if e.get("song_id") == song_id and e.get("held")), None)
            if entry is None:
                return {"success": False, "message": "That song isn't on the Left out list."}
            name = entry.get("name") or "That song"
            # Held, so a retry can't start on the song meanwhile - and asked again for the entry after, as a
            # retry which ended just before may have taken it off the list.
            if self._being_swapped(song_id) or not self._swapper.hold(song_id):
                return {"success": False, "message": f"{name} is being asked for again, so it can't be put back "
                                                     f"until that ends."}
            try:
                entry = next((e for e in self._store.listed("only_clean")
                              if e.get("song_id") == song_id and e.get("held")), None)
                if entry is None:
                    return {"success": False, "message": "That song isn't on the Left out list."}
                return self._put_back_held(entry, name)
            finally:
                self._swapper.release(song_id)

    def _put_back_held(self, entry: Dict, name: str) -> Dict:
        """Put back, with the song held against a swap or a retry - see put_back."""
        try:
            saved = original_of(entry)
            held = Held(saved["original"], saved["held"], [tuple(pair) for pair in saved.get("sidecars") or ()])
            folder = self._folder()
            problem = folder.usable() if folder is not None else "no music folder is set"
            if problem:
                return {"success": False, "message": f"Couldn't put {name} back: {problem}."}
            result = folder.put_back(held)
        except (KeyError, TypeError, ValueError):
            return {"success": False, "message": f"Couldn't put {name} back: what Nova saved of it isn't readable."}
        if result == NEW_COPY:
            logger.info(f"{name} wasn't put back: a file is already at its path")
            return {"success": False, "message": f"A file is already at {held.original}, so nothing was moved. "
                                                 f"Take it away first if you want {name} back."}
        if result == HELD_GONE:
            return {"success": False, "message": f"The original of {name} isn't in the holding folder any more, "
                                                 f"so there is nothing to put back."}
        if result != PUT_BACK:
            return {"success": False, "message": f"Couldn't put {name} back: {result}."}
        logger.info(f"{name} was put back on the user's word that it is explicit")
        return {"success": True, "message": self._word_kept(folder, held, entry, name)}

    def _word_kept(self, folder: MusicFolder, held: Held, entry: Dict, name: str) -> str:
        """
        Once the original is back: records it as explicit on his word, takes the song off the Left out
        list, drops what was judged of its id, and asks Navidrome to scan. What fails is said, not raised.

        Returns:
            What the page says.
        """
        notes = []
        try:
            # By the file's path and size, which Navidrome gives however it numbers the song after its
            # scan - its id may be new and its updatedAt moves on with every scan.
            self._store.give_word(held.original, os.path.getsize(os.path.join(folder.root, held.original)), name)
        except OSError as e:
            logger.error(f"Couldn't keep that {name} is explicit on the user's word: {type(e).__name__}")
            notes.append("Nova couldn't save that it's explicit, so a check may judge it again")
        try:
            # The clean verdict kept for its id would take it out again if the scan gave the file that id.
            self._store.drop_verdict(entry["song_id"])
            # His word settles a song which was listed as unsure.
            self._store.discard("unsure", entry["song_id"])
            # The tries' copies stay in .nova-held, so they stay listed - the only record of where they are -
            # and are listed before the Left out entry goes, so a list which can't be saved loses nothing.
            original = original_of(entry)
            tries = [saved for saved in entry["held"] if saved != original]
            # Always listed, so a put back leaves a trace on the page even when no try brought a copy. Its time
            # is 0, so the weekly note doesn't count it as a swap.
            if tries:
                self._store.add("swapped", name, "put back on your word; the copies its tries brought are in "
                                "the holding folder", song_id=entry["song_id"], held=tries, at=0)
            else:
                self._store.add("swapped", name, "put back on your word", song_id=entry["song_id"], at=0)
            self._store.discard("only_clean", entry["song_id"])
        except OSError as e:
            logger.error(f"Couldn't take {name} off the Left out list: {type(e).__name__}")
            notes.append("Nova couldn't take it off the Left out list")
        library = self._library()
        if library is None or not library.start_scan():
            notes.append("Navidrome couldn't be asked to scan, so it shows at its next scan")
        else:
            notes.append("Navidrome is scanning")
        return f"{name} is back in the library as explicit. " + ". ".join(notes) + "."

    def _held(self) -> int:
        """How many songs are in .nova-held, or 0 if the music folder isn't usable."""
        try:
            folder = self._folder()
            if folder is None or folder.usable():
                return 0
            return folder.held_count()
        except OSError as e:
            logger.warning(f"Couldn't count the songs held: {type(e).__name__}")
            return 0

    def _saved(self) -> Dict:
        """The progress last saved, or none."""
        saved = self._store.check()
        if not isinstance(saved.get("queue"), (list, type(None))):
            logger.warning("The saved library check's queue wasn't a list, so it's listed again")
            saved["queue"] = None
        return saved

    def _go(self):
        """Runs the check on a thread of its own. Called with the lock held."""
        self._stop_asked.clear()
        self._woken.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="clean-check")
        self._thread.start()

    def _run(self):
        try:
            self._check()
        except Exception:
            # Ended rather than left running, or each start would carry the same failure on.
            logger.exception("The library check failed")
            self._end(error=WENT_WRONG)
        finally:
            with self._lock:
                self._thread = None

    def _check(self):
        """Lists the songs to hear, if they aren't yet, then hears each in turn."""
        library = self._library()
        if library is None:
            self._end(error=NO_NAVIDROME)
            return
        if self._progress.get("queue") is None:
            queue = self._listed(library)
            if queue is None:
                return
            self._update(queue=queue, total=len(queue))
            logger.info(f"The library check has {len(queue)} songs to hear or swap")
        failures = 0
        while self._progress["queue"]:
            if not self._switched_on():
                # Switched off on the page: as its Stop, after the song it was on.
                self._stop_asked.set()
            if self._ending() or not self._downloads_heard():
                break
            song = self._progress["queue"][0]
            with self._lock:
                self._progress["current"] = song_name(song)
            ended = self._one(library, song)
            if ended == AGAIN:
                break
            if ended == UNREACHED:
                if failures >= RETRIES:
                    # Stop pressed during the last try ends the check, as it would at any other song.
                    if self._ending():
                        break
                    self._pause(PAUSED)
                    return
                failures += 1
                logger.info(f"Navidrome couldn't be reached for {song_name(song)}, so it's tried again "
                            f"in {RETRY_AFTER} s ({failures} of {RETRIES})")
                if self._wait(RETRY_AFTER) or self._ending():
                    break
                continue
            failures = 0
            self._update(queue=self._progress["queue"][1:], done=self._progress.get("done", 0) + 1)
            broken = self._ears.listening_broken()
            if broken:
                self._pause(LISTENING_BROKEN.format(reason=broken))
                return
        if not self._progress["queue"] and not self._ending() and self._switched_on():
            self._retry_left_out()
        self._ended()

    def _due_for_retry(self) -> List[Dict]:
        """
        The Left out entries to ask SoulSync for again: those which hold their copies and whose last try - or,
        with none yet, when they were listed - is 30 days or more ago, the longest waiting first. An entry with
        no time counts as old.
        """
        due = []
        for entry in self._store.listed("only_clean"):
            if not entry.get("held") or not entry.get("song_id"):
                continue
            tried = next((entry[key] for key in ("tried", "at")
                          if isinstance(entry.get(key), (int, float)) and not isinstance(entry.get(key), bool)), 0)
            if self._now() - tried >= LEFT_OUT_RETRY_AFTER:
                due.append((tried, entry))
        return [entry for _tried, entry in sorted(due, key=lambda pair: pair[0])]

    def _retry_left_out(self):
        """
        Asks again for the Left out songs which are due (decision 0044, section 5), one at a time, after the
        library's songs: at most LEFT_OUT_RETRIES_PER_CHECK a night, the longest waiting first, as each can take
        the song's time limit (10 minutes). A download which is being heard goes first, and a stop ends it
        before the next song - and cuts short the watch of the one being asked for.
        """
        for song_id in [entry["song_id"] for entry in self._due_for_retry()][:LEFT_OUT_RETRIES_PER_CHECK]:
            if self._ending() or not self._downloads_heard():
                return
            # Read afresh: it may have been put back, or swapped, while the one before was asked for.
            entry = next((e for e in self._due_for_retry() if e["song_id"] == song_id), None)
            if entry is None or self._being_swapped(song_id):
                continue
            name = entry.get("name") or song_id
            if self._explicit_copy_had(entry):
                self._already_had(entry, name)
                continue
            with self._lock:
                self._progress["current"] = f"{name} (asking for it again)"
            try:
                outcome = self._swapper.retry(entry, cancel=self._stop_asked.is_set)
            except Exception:
                # One song's surprise mustn't end the check.
                logger.exception(f"The library check couldn't ask for {name} again")
                continue
            if outcome is not None:
                logger.info(f"The library check asked for {name} again and it ended {outcome}"
                            + (f": {outcome.reason}" if outcome.reason else ""))

    def _explicit_copy_had(self, entry: Dict) -> bool:
        """
        Whether Navidrome lists a copy of a Left out song, by its title and artist, which Nova judged explicit
        with the file it has now, or which he put back on his word - downloaded since under another id, or put
        there by hand. The library's songs are judged before the retries, so each has a fresh verdict by then.
        Only explicit counts: too few swears, or nothing to judge, says nothing of a song once judged clean.
        False if Navidrome can't be asked, when the song is asked for again as before.
        """
        library = self._library()
        if library is None or not entry.get("title"):
            return False
        try:
            for copy in library.find_songs(entry["title"], entry.get("artist") or None):
                file = library.song_file(copy["id"])
                if self._store.on_his_word(file.get("path"), file.get("size")):
                    return True
                if self._store.known(copy["id"], file.get("size"), file.get("updated")) and ((
                        self._store.verdict(copy["id"]) or {}).get("verdict") or {}).get("kind") == "explicit":
                    return True
        except NAVIDROME_ERRORS as e:
            logger.info(f"Couldn't look for an explicit copy of {entry.get('name')} in Navidrome "
                        f"({type(e).__name__}), so it's asked for again")
        return False

    def _already_had(self, entry: Dict, name: str):
        """
        Takes a Left out song with an explicit copy in the library now off the Left out list, for Clean and
        swapped, with nothing asked of SoulSync - its copies held and listed, as Put back leaves them.
        """
        logger.info(f"{name} has an explicit copy in the library now, so it isn't asked for again")
        try:
            # Listed before the Left out entry goes, so a list which can't be saved loses no held copy. Its time is
            # 0, so the weekly note doesn't count it as Nova's swap.
            self._store.add("swapped", name, "the explicit version is already in the library", song_id=entry["song_id"],
                            held=entry["held"], at=0)
            self._store.discard("only_clean", entry["song_id"])
        except OSError as e:
            logger.error(f"Couldn't take {name} off the Left out list: {type(e).__name__}")

    def _listed(self, library: NavidromeLibrary) -> Optional[List[Dict]]:
        """
        The songs to do, listed again each minute while Navidrome is out of reach, a set number
        of times - None if the check ended or paused meanwhile, as it's left saved.
        """
        failures = 0
        while True:
            try:
                queue = self._list(library)
            except NAVIDROME_ERRORS as e:
                # Only the kind of error, never the error itself, which can hold the signed address.
                if out_of_reach(e) and failures < RETRIES:
                    failures += 1
                    logger.info(f"Navidrome couldn't be reached to list the songs ({type(e).__name__}), so it's "
                                f"tried again in {RETRY_AFTER} s ({failures} of {RETRIES})")
                    if self._wait(RETRY_AFTER) or self._ending():
                        self._ended()
                        return None
                    continue
                why = str(e) if isinstance(e, NavidromeError) else type(e).__name__
                logger.warning(f"Couldn't list the songs in Navidrome: {why}")
                if self._ending():
                    self._ended()
                    return None
                self._pause(PAUSED if out_of_reach(e) else
                            f"Navidrome couldn't list the songs ({why}), so the library check stopped "
                            f"here and carries on next time.")
                return None
            if queue is None:
                self._ended()
            return queue

    def _list(self, library: NavidromeLibrary) -> Optional[List[Dict]]:
        """
        Every song in Navidrome not judged already with the file it has now, album by album,
        each song once - and those heard clean before whose swap couldn't be made.

        Returns:
            The songs, as KEPT keeps them, or None if the check is stopping.

        Raises:
            requests.RequestException, NavidromeError or ValueError if Navidrome couldn't be asked.
        """
        songs, seen, offset = [], set(), 0
        while True:
            albums = library._call("getAlbumList2", type="alphabeticalByName", size=PAGE,
                                   offset=offset).get("albumList2", {}).get("album") or []
            for album in albums:
                if self._ending():
                    return None
                for song in library._album_songs(album["id"]):
                    if song.get("id") in seen:
                        continue
                    seen.add(song.get("id"))
                    todo = self._todo(library, song)
                    if todo:
                        kept = {key: song[key] for key in KEPT if key in song}
                        songs.append({**kept, "swap": True} if todo == "swap" else kept)
            if len(albums) < PAGE:
                return songs
            offset += PAGE

    def _todo(self, library: NavidromeLibrary, song: Dict) -> Optional[str]:
        """
        What a song needs: "hear" if it's new or its file changed, "swap" if it was heard clean
        with this file and its swap couldn't be made, or None. One whose file Navidrome won't
        give is heard anyway, which says why it can't be judged.

        Args:
            library: Navidrome.
            song: The song.

        Raises:
            requests.ConnectionError: Navidrome couldn't be reached for the file, so the caller
                waits and tries again rather than hearing the song as not judged.
        """
        try:
            file = library.song_file(song["id"])
        except NavidromeError as e:
            # The library's own words, e.g. "Couldn't ask Navidrome for the song's file: ConnectTimeout".
            if OUT_OF_REACH.match(str(e)):
                raise requests.ConnectionError() from None
            return "hear"
        if not self._store.known(song["id"], file["size"], file["updated"]) or self._store.rejudge_due(song["id"]):
            # Or judged before decision 0044's way of judging, which is done once more for each (section 7).
            return "hear"
        kind = ((self._store.verdict(song["id"]) or {}).get("verdict") or {}).get("kind")
        if kind in ("explicit", "too_few"):
            # A song judged before the store dropped Unsure entries on a new verdict (Love Bomb, found explicit
            # by the one-off re-judging) may still be listed as unsure: it is plainly not, so the entry goes.
            try:
                self._store.discard("unsure", song["id"])
            except OSError as e:
                logger.error(f"Couldn't take {song_name(song)} off the Unsure list: {type(e).__name__}")
        if kind in ("clean", "unsure"):
            # Doubt counts as clean (decision 0044, section 3).
            return "swap"
        return None

    def _being_swapped(self, song_id: str) -> bool:
        """
        Whether a saved swap - carried on after a restart, say - is handling the song: as the
        song it swaps, or a copy a later try brought - or one the swapper has just begun, before it is saved.
        """
        if self._swapper.busy_with(song_id):
            return True
        for swap in self._store.swaps():
            pending = [copy.get("id") for copy in swap.get("pending") or () if isinstance(copy, dict)]
            if song_id in [swap.get("song_id"), (swap.get("copy") or {}).get("id"), *pending]:
                return True
        return False

    def _downloads_heard(self) -> bool:
        """Waits while a download is being heard. False if the check is stopping meanwhile."""
        while self._ears.busy_with_download():
            if self._wait(BUSY_POLL) or self._ending():
                return False
        return not self._ending()

    def _one(self, library: NavidromeLibrary, song: Dict) -> str:
        """
        Hears one song - unless it was heard clean before - and swaps it quietly if it's clean.

        Args:
            library: Navidrome, to look again at a song queued to swap.
            song: The song, as the queue keeps it.

        Returns:
            DONE; AGAIN if Nova is stopping and it's to be heard again at the next start; or
            UNREACHED if Navidrome couldn't be reached to hear it.
        """
        name = song_name(song)
        try:
            if self._being_swapped(song["id"]):
                # Its swap's own outcome goes on the page's lists.
                logger.info(f"The library check leaves {name} to the swap already under way")
                return DONE
            needs = "hear"
            if song.get("swap"):
                if self._closing.is_set():
                    return AGAIN
                # The queue can be hours old, or from before a restart: a new copy may have landed
                # in its place since, which has never been heard, or it may have come down only clean.
                try:
                    needs = self._todo(library, song)
                except requests.ConnectionError:
                    return UNREACHED
                if needs is None:
                    logger.info(f"The library check leaves {name}, which needs nothing now")
                    return DONE
            if needs == "hear":
                verdict = self._ears.hear({key: value for key, value in song.items() if key != "swap"})
                if self._closing.is_set() and verdict.kind in ("not_judged", "clean", "unsure"):
                    # Cut short as the worker closed - or heard clean, but with no time to swap it.
                    return AGAIN
                if verdict.kind == "not_judged" and OUT_OF_REACH.match(verdict.reason):
                    return UNREACHED
                if verdict.kind not in ("clean", "unsure"):
                    return DONE
                if uncompared(verdict):
                    # The ear alone, with Deezer out of reach: Ears listed it as unsure, and the next check judges it again.
                    logger.info(f"The library check leaves {name} in, as it couldn't be compared with Deezer")
                    return DONE
            # Asked for by its title without the clean note, as SoulSync names the explicit copy.
            wanted = Wanted(_without_clean_note(song.get("title") or ""), song.get("artist") or None, "track")
            # A clean copy left beside an explicit one, which couldn't be taken out then, is only taken out now.
            outcome = self._swapper.swap({key: value for key, value in song.items() if key != "swap"},
                                         wanted, None, quiet=True, fetch=not self._store.take_out_only(song["id"]))
            if outcome == "stopped" and self._closing.is_set():
                # Heard again at the next start: by then its saved swap has been carried on, and
                # the check leaves it to that - or, if nothing had moved yet, ended, and the
                # song is swapped afresh.
                return AGAIN
            logger.info(f"The library check's swap of {name} ended {outcome}"
                        + (f": {outcome.reason}" if outcome.reason else ""))
        except Exception:
            # One song's surprise mustn't end the check.
            logger.exception(f"The library check couldn't check {name}")
        return DONE

    def _ending(self) -> bool:
        return self._stop_asked.is_set() or self._closing.is_set()

    def _ended(self):
        """
        Ends the check as it stood: kept running, to carry on, if Nova is stopping; otherwise
        finished, or stopped by the page's Stop.
        """
        if self._closing.is_set():
            self._save_now()
            logger.info("The library check stopped as Nova stops, and carries on at its next start")
        elif self._stop_asked.is_set():
            self._end()
            logger.info("The library check was stopped")
        else:
            self._end(finished=True)
            logger.info(f"The library check finished: {self._progress.get('done', 0)} songs done")

    def _pause(self, error: str):
        """Pauses the check with its queue, to carry on at the next start, or Start."""
        self._update(running=False, paused=True, current=None, error=error)
        logger.warning(f"The library check paused: {error}")

    def _end(self, error: Optional[str] = None, finished: bool = False):
        """Saves the check as over, with why it ended early or when it finished."""
        changes = {"running": False, "paused": False, "current": None, "queue": None, "error": error}
        if finished:
            changes["last_finished"] = self._now()
        self._update(**changes)

    def _update(self, **changes):
        """Changes the progress, and saves it."""
        with self._lock:
            self._progress = {**self._progress, **changes}
            self._save()

    def _save_now(self):
        with self._lock:
            self._save()

    def _save(self):
        """
        Saves the progress, called with the lock held. A failure is only logged: the check goes
        on, and at worst a restart hears a song or two again.
        """
        try:
            self._store.save_check(self._progress)
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Couldn't save the library check's progress: {type(e).__name__}")
