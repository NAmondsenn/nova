"""
Clean Store Module
What Nova has heard of each song, the lists the settings page shows, the swaps in progress and
the library check's progress and what the nightly check and weekly note have done, kept in one JSON file in the data folder (decision 0022,
sections 4 and 5) - and the steps an update takes once.

A swap's saved state says which file was moved where, so a restart can carry it on or put the
song back. Losing it could leave a song in the holding folder for good, so every save is atomic
(storage.save_json) and a file which can't be read is set aside, never trusted and never
allowed to stop Nova starting.

Verdicts and Held are stored as plain dicts (dataclasses.asdict); turning them back is the
caller's job.
"""

import copy
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from voice_assistant import storage
from voice_assistant.clean_ear import Verdict

logger = logging.getLogger(__name__)

# The lists the settings page shows: songs swapped for an explicit copy, songs which only come
# down clean, songs it couldn't decide on, and songs it couldn't swap.
KINDS = ("swapped", "only_clean", "unsure", "couldnt")
# What a verdict's reason starts with when it was given by hand and not by Nova's own checks: the hand
# checks of 20 Nov 2026 ("checked by hand 20 Nov 2026: matches an explicit copy") and a Put back on his
# word. No check judges such a verdict again (decision 0044, sections 6 and 7). A Put back's reason said
# "his word" until it was written for whoever reads the page, and the file keeps each as it was given, so
# both are read.
GIVEN_BY_HAND = ("checked by hand", "marked explicit on his word", "marked explicit on your word")
# The version of how songs are judged, kept with each verdict. 0044 made it 2: a verdict kept before it has no
# number, and is judged again once (see rejudge_due) - a number on each rather than one for the whole store, so a
# check stopped or a restart part way through goes on with those still to do.
METHOD = 2
# A list never grows past this; the oldest entries fall off the end - bar those which hold copies in .nova-held.
LIST_LIMIT = 200

# The type each field of the check's saved progress must have; one that hasn't is left out,
# so a hand-edited "done": "3" can't break the check.
CHECK_TYPES = {"running": (bool,), "paused": (bool,), "done": (int,), "total": (int,), "current": (str, type(None)),
               "queue": (list, type(None)), "last_finished": (int, float, type(None)), "error": (str, type(None))}
# The same for the nightly check's and weekly note's record (see clean_schedule.py), so a hand-edited
# "night_done": 20261117 can't break them.
SCHEDULE_TYPES = {"night_done": (str,), "week_sent": (str,), "note_at": (int, float)}


def switched_on(settings: Dict) -> bool:
    """
    Whether keeping clean songs out of the library is switched on - the settings page's "Keep clean songs out of
    the library", clean_check.enabled. Anything but true is off, so a setting missing keeps every song.

    Args:
        settings: The clean_check section of the settings, as they are now.
    """
    return isinstance(settings, dict) and settings.get("enabled") is True


class CleanStore:
    """
    Thread-safe. A change is made to a copy and saved before it is kept, so a save which fails
    leaves the store as it was; the state is never changed in place, and everything handed
    out is a copy.
    """

    def __init__(self, path: str, clock: Optional[Callable[[], float]] = None):
        """
        Args:
            path: The file to keep it all in, e.g. clean_songs.json in the data folder.
            clock: Gives the time in epoch seconds, to stamp each list entry with when it was
                added; the wall clock by default.
        """
        self.path = path
        self._clock = clock or time.time
        self._lock = threading.RLock()
        # Set when the file is there but couldn't be read or set aside: it may hold swaps with
        # songs in .nova-held, so it's never written over, and nothing is saved until a restart.
        self._no_saves = False
        self._state = self._load()

    def verdict(self, song_id: str) -> Optional[Dict]:
        """
        Args:
            song_id: Navidrome's id for the song.

        Returns:
            What was heard of it, e.g. {"size": 4096, "updated": "2026-11-10T09:30:00Z",
            "name": "Gunna - Endless", "how": "heard", "detail": "", "verdict": {"kind": "clean",
            "expected": 12, "heard": 1, "reason": ""}}, or None if it hasn't been judged. A
            record saved before 0044 has no "how", and reads as "heard".
        """
        with self._lock:
            record = copy.deepcopy(self._state["verdicts"].get(song_id))
        if record is not None:
            record.setdefault("how", "heard")
            record.setdefault("detail", "")
        return record

    def set_verdict(self, song_id: str, size: int, updated: str, verdict: Verdict, name: str):
        """
        Keeps what was heard of a song, replacing any earlier verdict.

        Args:
            song_id: Navidrome's id for the song.
            size: The file's size in bytes, from Navidrome's native API.
            updated: Navidrome's updatedAt for it, as given, e.g. "2026-11-10T09:30:00.123456789Z".
            verdict: What was made of it, with how it was judged - "compared" with Deezer's
                releases, or "heard" - and the numbers it went by.
            name: What the song is called, e.g. "Gunna - Endless".

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        record = {"size": size, "updated": updated, "name": name, "verdict": _plain(verdict),
                  "how": getattr(verdict, "how", "heard"), "detail": getattr(verdict, "detail", "")}
        # A verdict whose comparison with Deezer couldn't be made isn't stamped, so it is judged again.
        if getattr(verdict, "settled", True):
            record["method"] = METHOD
        with self._lock:
            verdicts = dict(self._state["verdicts"])
            verdicts[song_id] = record
            self._keep("verdicts", verdicts)
            # A song now judged explicit (or too_few, or settled not_judged) is no longer in doubt, so its old
            # entry on the Unsure list goes: Love Bomb stayed listed after the re-judging found it explicit.
            if record["verdict"].get("kind") not in ("clean", "unsure") and getattr(verdict, "settled", True):
                self.discard("unsure", song_id)

    def note_failure(self, song_id: str, size: int, updated: str, verdict: Verdict, name: str) -> int:
        """
        Counts one more time a file couldn't be checked, e.g. its listening or decoding failed, for a
        song whose lyrics have swears - decision 0044 counts the third as doubt. The song stays unknown
        to known(), so the check tries it again, until the verdict is set.

        Args:
            song_id: Navidrome's id for the song.
            size: The file's size now.
            updated: Navidrome's updatedAt for it now.
            verdict: The "not_judged" verdict of this try, with why.
            name: What the song is called, e.g. "Gunna - Endless".

        Returns:
            How many tries have failed for this very file (same size and updated), this one included.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            record = self._state["verdicts"].get(song_id) or {}
            same = record.get("size") == size and record.get("updated") == updated
            earlier = record.get("failures") if same and isinstance(record.get("failures"), int) else 0
            failures = earlier + 1
            verdicts = dict(self._state["verdicts"])
            verdicts[song_id] = {"size": size, "updated": updated, "name": name, "verdict": _plain(verdict),
                                 "how": "heard", "detail": "", "failures": failures}
            self._keep("verdicts", verdicts)
        return failures

    def known(self, song_id: str, size: int, updated: str) -> bool:
        """
        Args:
            song_id: Navidrome's id for the song.
            size: The file's size now.
            updated: Navidrome's updatedAt for it now.

        Returns:
            True if it was judged with exactly this size and updated, so the file is the one
            which was heard. A changed file is not known, nor is one only counted as failed.
        """
        with self._lock:
            record = self._state["verdicts"].get(song_id)
        return (record is not None and record.get("size") == size and record.get("updated") == updated
                and not record.get("failures"))

    def rejudge_due(self, song_id: str) -> bool:
        """
        Args:
            song_id: Navidrome's id for the song.

        Returns:
            True if the song's verdict was made before decision 0044's method and is to be judged again once
            (section 7): every one which isn't explicit, and every one which was heard, whether explicit or not.
            One given by hand ("checked by hand", "marked explicit on your word") stands, and so does one which
            only counts failed tries, which is tried again anyway.
        """
        record = self.verdict(song_id)
        if record is None or record.get("failures") or self.given_by_hand(song_id):
            return False
        method = record.get("method")
        if isinstance(method, int) and not isinstance(method, bool) and method >= METHOD:
            return False
        return (record.get("verdict") or {}).get("kind") != "explicit" or record.get("how") == "heard"

    def drop_verdict(self, song_id: str):
        """
        Forgets what was judged of a song, so the next check judges its file afresh. One not there is no error.

        Args:
            song_id: Navidrome's id for the song.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            if song_id in self._state["verdicts"]:
                verdicts = dict(self._state["verdicts"])
                del verdicts[song_id]
                self._keep("verdicts", verdicts)

    def given_by_hand(self, song_id: str) -> bool:
        """
        Args:
            song_id: Navidrome's id for the song.

        Returns:
            True if its stored verdict was given by hand ("checked by hand ...", "marked explicit on your
            word ...", or "his word" as one kept earlier says), which no check judges again.
        """
        record = self.verdict(song_id) or {}
        reason = (record.get("verdict") or {}).get("reason")
        return isinstance(reason, str) and reason.startswith(GIVEN_BY_HAND)

    def on_his_word(self, path: Any, size: Any) -> bool:
        """
        Args:
            path: The file's path as Navidrome gives it, relative to its library.
            size: The file's size now, in bytes.

        Returns:
            True if he put this file back from the Left out list and it hasn't changed since: the same
            path and size. Keyed by the file rather than Navidrome's id, which may be new once the file is
            scanned again, and not by Navidrome's updatedAt, which a scan moves on without the file changing.
        """
        with self._lock:
            word = self._state["words"].get(path) if isinstance(path, str) else None
        return word is not None and word.get("size") == size and not isinstance(size, bool)

    def mark_take_out(self, song_id: str):
        """
        Notes that a clean copy was left in the library beside an explicit one, so the check takes it out with
        no new fetch (swap with fetch False) instead of asking SoulSync again as for a song with no explicit copy.

        Args:
            song_id: Navidrome's id for the clean copy.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            if song_id not in self._state["take_out"]:
                self._keep("take_out", {**self._state["take_out"], song_id: True})

    def take_out_only(self, song_id: str) -> bool:
        """Whether the clean copy is only to be taken out, an explicit copy being in the library already."""
        with self._lock:
            return song_id in self._state["take_out"]

    def clear_take_out(self, song_id: str):
        """
        Forgets that a copy is only to be taken out, once it has been. One not noted is no error.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            if song_id in self._state["take_out"]:
                self._keep("take_out", {k: v for k, v in self._state["take_out"].items() if k != song_id})

    def give_word(self, path: str, size: int, name: str):
        """
        Records that he says this file is explicit, so no check takes it out until the file changes.

        Args:
            path: The file's path as Navidrome gives it, relative to its library.
            size: The file's size in bytes.
            name: What the song is called, e.g. "Gunna - Endless".

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            words = dict(self._state["words"])
            words[path] = {"size": size, "name": name, "at": self._clock()}
            self._keep("words", words)

    def judged_any(self) -> bool:
        """Whether Nova has judged a song, listed one or begun a swap: the clean songs check has run here."""
        with self._lock:
            return bool(self._state["verdicts"] or self._state["swaps"] or any(self._state["lists"].values()))

    def done_once(self, name: str) -> bool:
        """
        Args:
            name: A step an update takes once, e.g. "switch_kept_on".

        Returns:
            Whether it has been taken.
        """
        with self._lock:
            return self._state["once"].get(name) is True

    def note_once(self, name: str):
        """
        Notes a step an update takes once as taken, so it isn't taken again.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            self._keep("once", {**self._state["once"], name: True})

    def listed(self, kind: str) -> List[Dict]:
        """
        Args:
            kind: "swapped", "only_clean", "unsure" or "couldnt".

        Returns:
            That list, newest first, e.g. [{"name": "Gunna - Endless", "reason": ""}].

        Raises:
            ValueError for any other kind.
        """
        _check_kind(kind)
        with self._lock:
            return copy.deepcopy(self._state["lists"][kind])

    def add(self, kind: str, name: str, reason: str = "", **extra):
        """
        Puts a song at the front of a list. A name is on a list once: adding it again moves it
        to the front with the new reason (and the new extra), and the oldest entries past 200
        fall off.

        Args:
            kind: "swapped", "only_clean", "unsure" or "couldnt".
            name: What the song is called, e.g. "Gunna - Endless".
            reason: Why, shown on the page, e.g. "SoulSync found no explicit copy".
            **extra: Anything else the page shows, e.g. song_id. The entry also gets "at", the
                time it was added in epoch seconds, unless one is given here: the weekly note
                counts the week's entries by it. Entries saved before this have none, and count
                as old. A Couldn't swap or Unsure entry listed again for the same reason keeps its
                first time: a song which can't be swapped is tried again at every check, and is
                news only once.

        Raises:
            ValueError for any other kind. OSError if it couldn't be saved; the store is as it was.
        """
        _check_kind(kind)
        entry = {"at": self._clock(), **extra, "name": name, "reason": reason}
        with self._lock:
            # Left out entries are told apart by the song, not its name: two songs can share one, and
            # each holds files which Put back and a retry need.
            by_song = kind == "only_clean" and extra.get("song_id") is not None

            def same(other: Dict) -> bool:
                return other.get("song_id") == extra["song_id"] if by_song else other.get("name") == name

            # An entry which holds copies in .nova-held is their only record, so one of the same name which
            # replaces it takes them over rather than dropping them.
            replaced = [e for e in self._state["lists"][kind] if same(e)]
            if kind in ("couldnt", "unsure") and "at" not in extra:
                first = next((e.get("at") for e in replaced if e.get("reason") == reason and "at" in e), None)
                if first is not None:
                    entry["at"] = first
            lost = [saved for e in replaced for saved in e.get("held") or () if isinstance(saved, dict)]
            if lost:
                have = [saved for saved in entry.get("held") or () if isinstance(saved, dict)]
                known = {(saved.get("original"), saved.get("held")) for saved in have}
                entry["held"] = have + [saved for saved in lost if (saved.get("original"), saved.get("held")) not in known]
            entries = [entry] + [e for e in self._state["lists"][kind] if not same(e)]
            lists = dict(self._state["lists"])
            lists[kind] = copy.deepcopy(_capped(entries))
            self._keep("lists", lists)

    def discard(self, kind: str, song_id: str):
        """
        Takes a song off a list by its Navidrome id, so a song which has since ended another way
        isn't on two. One not there is no error.

        Args:
            kind: "swapped", "only_clean", "unsure" or "couldnt".
            song_id: The id the entry was added with.

        Raises:
            ValueError for any other kind. OSError if it couldn't be saved; the store is as it was.
        """
        _check_kind(kind)
        with self._lock:
            entries = [e for e in self._state["lists"][kind] if e.get("song_id") != song_id]
            if len(entries) != len(self._state["lists"][kind]):
                lists = dict(self._state["lists"])
                lists[kind] = entries
                self._keep("lists", lists)

    def swaps(self) -> List[Dict]:
        """
        Returns:
            The swaps in progress, oldest first. Each has key, name, title, artist, album, held
            (a Held as a dict), tries, track_id, asked_at and limit.
        """
        with self._lock:
            return copy.deepcopy(self._state["swaps"])

    def save_swap(self, swap: Dict):
        """
        Keeps a swap's progress, replacing the swap with the same key, or adding it.

        Args:
            swap: The swap, with the key the caller chose for it (a string).

        Raises:
            ValueError if it has no key. OSError or TypeError if it couldn't be saved; the
            store is as it was.
        """
        if not isinstance(swap, dict) or not isinstance(swap.get("key"), str):
            raise ValueError("A swap needs a string key")
        swap = copy.deepcopy(swap)
        with self._lock:
            swaps = list(self._state["swaps"])
            for position, saved in enumerate(swaps):
                if saved.get("key") == swap["key"]:
                    swaps[position] = swap
                    break
            else:
                swaps.append(swap)
            self._keep("swaps", swaps)

    def end_swap(self, key: str):
        """
        Forgets a swap which is over, finished or put back. One not there is no error.

        Args:
            key: The swap's key.

        Raises:
            OSError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            swaps = [s for s in self._state["swaps"] if s.get("key") != key]
            if len(swaps) != len(self._state["swaps"]):
                self._keep("swaps", swaps)

    def check(self) -> Dict:
        """
        Returns:
            The library check's progress as last saved: running, done, total, current, queue
            (song ids still to do) and last_finished; empty if there has been none.
        """
        with self._lock:
            return copy.deepcopy(self._state["check"])

    def save_check(self, state: Dict):
        """
        Keeps the library check's progress.

        Args:
            state: running, done, total, current, queue and last_finished.

        Raises:
            OSError or TypeError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            self._keep("check", copy.deepcopy(state))

    def schedule(self) -> Dict:
        """
        Returns:
            What the nightly check and the weekly note have done, as last saved: night_done, the
            day of the last night's check ("2026-11-17"), week_sent, the day the last weekly note
            was due ("2026-11-16"), and note_at, when it was dealt with (epoch seconds); empty if
            nothing yet.
        """
        with self._lock:
            return copy.deepcopy(self._state["schedule"])

    def save_schedule(self, record: Dict):
        """
        Keeps what the nightly check and the weekly note have done.

        Args:
            record: night_done, week_sent and note_at.

        Raises:
            OSError or TypeError if it couldn't be saved; the store is as it was.
        """
        with self._lock:
            self._keep("schedule", copy.deepcopy(record))

    def _keep(self, part: str, value: Any):
        """
        Saves the whole file with one part changed, and only then keeps the change.

        Raises:
            OSError if it couldn't be saved, or the file couldn't be read as Nova started.
        """
        if self._no_saves:
            raise OSError(f"{self.path} couldn't be read, so it isn't written over")
        new = dict(self._state)
        # Through JSON, so what is held is what a reload would give: a Held's sidecar
        # tuples are lists then, and should be before as well.
        new[part] = json.loads(json.dumps(value))
        storage.save_json(self.path, new)
        self._state = new

    def _load(self) -> Dict:
        """
        Returns:
            What the file holds, with each part of the right type: a part which isn't starts
            empty with a warning. A file which isn't JSON, or isn't a dictionary, is set aside
            and everything starts empty. One which can't be read at all starts empty too, but
            is left as it is and never saved over.
        """
        state = {"verdicts": {}, "lists": {kind: [] for kind in KINDS}, "swaps": [], "check": {}, "schedule": {},
                 "words": {}, "take_out": {}, "once": {}}
        try:
            saved = storage.load_json(self.path, {})
        except ValueError as e:
            logger.warning(f"Couldn't read {self.path}, starting empty: {e}")
            self._set_aside()
            return state
        except OSError as e:
            # Not corrupt but unreadable for now, e.g. PermissionError: its swaps may be the only
            # record of where songs are held, so it's left whole for the next start to read.
            logger.error(f"Couldn't read {self.path} ({type(e).__name__}), so nothing is saved to it "
                         f"until Nova restarts")
            self._no_saves = True
            return state
        if not isinstance(saved, dict):
            logger.warning(f"{self.path} isn't a dictionary, starting empty")
            self._set_aside()
            return state

        for part in ("verdicts", "check", "schedule", "words", "take_out", "once"):
            if part in saved:
                if isinstance(saved[part], dict):
                    state[part] = saved[part]
                else:
                    logger.warning(f"{self.path} has a '{part}' which isn't a dictionary, so it starts empty")
        # A verdict that isn't a dictionary, or whose verdict isn't, would break known() and the check.
        verdicts = {song_id: record for song_id, record in state["verdicts"].items()
                    if isinstance(record, dict) and isinstance(record.get("verdict", {}), dict)}
        if len(verdicts) != len(state["verdicts"]):
            logger.warning(f"{self.path} had {len(state['verdicts']) - len(verdicts)} unusable verdicts, left out")
        # "how" and "detail" came with decision 0044: a record without them, or with ones of the
        # wrong type, reads as heard.
        for record in verdicts.values():
            if not isinstance(record.get("how"), str):
                record.pop("how", None)
            if not isinstance(record.get("detail"), str):
                record.pop("detail", None)
            if not isinstance(record.get("method"), int) or isinstance(record.get("method"), bool):
                record.pop("method", None)
            if not isinstance(record.get("failures"), int) or isinstance(record.get("failures"), bool):
                record.pop("failures", None)
        state["verdicts"] = verdicts
        # A word with no size can't tell whether its file has changed, so it isn't kept.
        state["words"] = {path: word for path, word in state["words"].items()
                          if isinstance(word, dict) and isinstance(word.get("size"), int)}
        state["check"] = self._typed(state["check"], CHECK_TYPES, "check")
        state["schedule"] = self._typed(state["schedule"], SCHEDULE_TYPES, "schedule")
        if "lists" in saved:
            if isinstance(saved["lists"], dict):
                for kind in KINDS:
                    state["lists"][kind] = self._entries(saved["lists"].get(kind, []), kind)
            else:
                logger.warning(f"{self.path} has 'lists' which isn't a dictionary, so they start empty")
        if "swaps" in saved:
            # A swap with no key can't be found again to be ended, so it isn't carried on.
            state["swaps"] = self._entries(saved["swaps"], "swaps", needs="key")
        return state

    def _typed(self, fields: Dict, types: Dict, what: str) -> Dict:
        """
        The fields of a saved part which are of their type - a bool is no number - with any
        others left out, and a warning.
        """
        kept = {field: value for field, value in fields.items()
                if field not in types or (isinstance(value, types[field])
                                          and not (isinstance(value, bool) and bool not in types[field]))}
        if len(kept) != len(fields):
            logger.warning(f"{self.path} had {what} fields of the wrong type, left out: "
                           f"{sorted(set(fields) - set(kept))}")
        return kept

    def _entries(self, found: Any, what: str, needs: str = "name") -> List[Dict]:
        """The dicts in a saved list which have the key they need; anything else is dropped with a warning."""
        if not isinstance(found, list):
            logger.warning(f"{self.path} has '{what}' which isn't a list, so it starts empty")
            return []
        kept = [e for e in found if isinstance(e, dict) and needs in e]
        if len(kept) != len(found):
            logger.warning(f"{self.path} had {len(found) - len(kept)} unusable entries in '{what}', left out")
        return kept

    def _set_aside(self):
        """
        Renames an unreadable file to clean_songs.json.bad, or .bad.1, .bad.2 and so on if one is
        already there, so a file is never overwritten and can still be looked at. If it can't be
        renamed it is left, and nothing is saved over it until a restart.
        """
        target = self.path + ".bad"
        number = 0
        while os.path.exists(target):
            number += 1
            target = f"{self.path}.bad.{number}"
        try:
            os.rename(self.path, target)
        except OSError as e:
            logger.error(f"Couldn't set {self.path} aside, so nothing is saved to it until Nova restarts: {e}")
            self._no_saves = True
        else:
            logger.warning(f"Kept the unreadable file as {target}")


def original_of(entry: Dict) -> Optional[Dict]:
    """
    The record of a Left out entry's original among the copies it holds: the first with the song's own id,
    else the first copy (a swap holds the original first). Put back and a retry read it.

    Args:
        entry: A Left out entry, with its song_id and held list.

    Returns:
        The held record (a Held as a dict, with its id), or None if the entry holds none.
    """
    held = [saved for saved in entry.get("held") or () if isinstance(saved, dict)]
    return next((saved for saved in held if saved.get("id") == entry.get("song_id")), held[0] if held else None)


def _capped(entries: List[Dict]) -> List[Dict]:
    """
    The newest LIST_LIMIT entries - except that an entry which holds copies in .nova-held is never
    dropped, as it's the only record of where they are; the others make room for them.
    """
    if len(entries) <= LIST_LIMIT:
        return entries
    room = LIST_LIMIT - sum(1 for entry in entries if entry.get("held"))
    kept = []
    for entry in entries:
        if entry.get("held"):
            kept.append(entry)
        elif room > 0:
            kept.append(entry)
            room -= 1
    return kept


def _check_kind(kind: str):
    if kind not in KINDS:
        raise ValueError(f"Not a list: {kind!r}")


def _plain(verdict: Any) -> Dict:
    """A Verdict as a plain dict, or a dict as it is."""
    if isinstance(verdict, dict):
        return dict(verdict)
    return {"kind": verdict.kind, "expected": verdict.expected, "heard": verdict.heard,
            "reason": verdict.reason}
