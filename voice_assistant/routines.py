"""
Routines Module.

The user's own routines: several things done at once, from a few words - "good
morning" - or at a time of their choosing. Each step is something the user could
say to Nova - "what's the weather", "turn on the kitchen lights", "play my morning
playlist" - and is done just as if they had said it (see Conversation.run_routine),
so a routine can do anything Nova can, with nothing of its own to learn. A step like
"run goodnight" reaches Home Assistant's scripts through Assist, as the user would by
voice - so only those exposed to Assist, and checked by the guard (see ha_guard.py).

Kept in routines.json in the data folder (see paths.py), readable by this user only,
and made and changed from the settings page. Beside it, routines-missed.json keeps
any which came due while their satellite was away, until it's back - see missed.
"""

import logging
import os
import re
import threading
import uuid
from datetime import datetime
from typing import Callable, Dict, List, Optional, Set

from voice_assistant import paths, storage
from voice_assistant.logging_setup import TRANSCRIPT

# Logger setup
logger = logging.getLogger(__name__)

ROUTINES_FILE = os.path.join(paths.DATA_DIR, "routines.json")

# The most routines kept, steps in one, and ways to start one, and the longest name
# and step - far more than anyone would make by hand, but a limit.
MOST_ROUTINES = 30
MOST_STEPS = 10
MOST_PHRASES = 5
LONGEST_NAME = 60
LONGEST_STEP = 200

# The days each kind of repeat runs on, Monday being 0 - as for an alarm.
REPEATS = {"daily": range(7), "weekdays": range(5), "weekends": (5, 6)}

# How late a timed routine may still run by itself, in seconds - one whose time passed while Nova wasn't
# running runs once it is, within this. The hour a satellite away is given (MISSED_ROUTINE_GRACE in brain.py).
LATE_GRACE = 3600

# A routine asked for by its name: "run my good morning routine".
BY_NAME = re.compile(r"(?:(?:run|start|do)\s+)?(?:(?:my|the)\s+)?(.+?)\s+routine")


def words(text: str) -> str:
    """Text as it's compared with what was said: in lower case, without punctuation."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", (text or "").lower())).strip()


def _same(one: str, other: str) -> bool:
    """
    Whether two of those are the same words, however they're split - speech-to-text
    hears "goodnight" as "Good night" one time and "Goodnight" the next.
    """
    return one.replace(" ", "") == other.replace(" ", "")


def _checked(given: Dict) -> Dict:
    """
    A routine as it's kept, from what the settings page sent.

    Raises:
        ValueError, saying what's wrong with it.
    """
    name = re.sub(r"\s+", " ", str(given.get("name") or "")).strip()
    if not name:
        raise ValueError("A routine needs a name.")
    if len(name) > LONGEST_NAME:
        raise ValueError("That name's too long.")

    phrases = given.get("phrases") or []
    if isinstance(phrases, str):
        phrases = phrases.split(",")
    phrases = list(dict.fromkeys(phrase for phrase in (words(str(said)) for said in phrases) if phrase))
    if len(phrases) > MOST_PHRASES:
        raise ValueError(f"A routine can be started {MOST_PHRASES} ways at most.")

    at = str(given.get("at") or "").strip()
    found = re.fullmatch(r"(\d{1,2}):(\d\d)", at)
    if at and not (found and int(found[1]) < 24 and int(found[2]) < 60):
        raise ValueError("That isn't a time.")
    repeat = str(given.get("repeat") or "daily")
    if repeat not in REPEATS:
        raise ValueError(f"It can run {', '.join(REPEATS)}.")

    steps = given.get("steps") or []
    if isinstance(steps, str):
        steps = steps.splitlines()
    steps = [step for step in (re.sub(r"\s+", " ", str(step)).strip() for step in steps) if step]
    if not steps:
        raise ValueError("A routine needs something to do - a step a line.")
    if len(steps) > MOST_STEPS:
        raise ValueError(f"A routine can have {MOST_STEPS} steps at most.")
    if any(len(step) > LONGEST_STEP for step in steps):
        raise ValueError("One of those steps is too long.")

    # The satellite it runs on at its time, by name - or None for the default one (see
    # SatellitePasswords).
    satellite = str(given.get("satellite") or "").strip()
    if len(satellite) > LONGEST_NAME:
        raise ValueError("That satellite's name is too long.")

    known = str(given.get("id") or "")
    return {"id": known if re.fullmatch(r"[a-z0-9]{1,16}", known) else uuid.uuid4().hex[:8], "name": name,
            "phrases": phrases, "at": f"{int(found[1]):02d}:{found[2]}" if at else "", "repeat": repeat,
            "steps": steps, "satellite": satellite or None}


class Routines:
    """The user's routines."""

    def __init__(self, path: str = None, let_in: Optional[Callable[[str], bool]] = None):
        """
        Args:
            path: Where they're kept - routines.json in the data folder unless given.
            let_in: Whether a satellite is still let in, or None to take every one
                as let in. Asked under the routines' lock as one is saved, which a
                satellite's removal takes to move its routines once it's gone from
                the file (see forget_satellite) - so one saved for it as it's
                removed is saved first and moved, or refused, never left on none.
        """
        self.path = path or ROUTINES_FILE
        self.let_in = let_in
        self._lock = threading.Lock()
        self._routines: List[Dict] = self._load()
        # The day each one last ran by itself, so it runs once at its time, however often due() is asked
        # and however often Nova restarts that day - kept beside the routines.
        self._ran_path = os.path.join(os.path.dirname(self.path), "routines-ran.json")
        self._ran: Dict[str, str] = self._load_ran()
        # Those which came due while their satellite was away - see missed.
        self._missed_path = os.path.join(os.path.dirname(self.path), "routines-missed.json")
        self._missed: List[Dict] = self._load_missed()

    def _load(self) -> List[Dict]:
        try:
            kept = storage.load_json(self.path, default={}).get("routines", [])
        except (OSError, ValueError, AttributeError) as e:
            # Kept aside, or the next routine saved would be written over them all - the page shows this line.
            kept = storage.keep_aside(self.path)
            logger.error("Couldn't read the routines, so starting without them"
                         + (f"; the file is kept as {kept}" if kept else "") + f": {e}")
            return []
        # One at a time, so one which doesn't make sense doesn't lose the rest.
        routines = []
        for routine in kept:
            try:
                routines.append(_checked(routine))
            except (ValueError, AttributeError) as e:
                logger.error(f"Left out a routine which didn't make sense: {e}")
        # The next save would write the file without those left out, so it's copied as it was.
        if len(routines) < len(kept):
            copy = storage.keep_aside(self.path, copy=True)
            if copy:
                logger.error(f"The routines file as it was, with those left out, is kept as {copy}")
        return routines

    def _load_ran(self) -> Dict[str, str]:
        if not os.path.exists(self._ran_path):
            # A Nova which never kept them: those whose time has passed today count as run, as they may have,
            # and the file is made, so a start before any has run isn't taken for this.
            today = datetime.now().date().isoformat()
            ran = {routine["id"]: today for routine in self._routines if self._passed_today(routine, datetime.now())}
            self._save_ran(ran)
            return ran
        try:
            ran = storage.load_json(self._ran_path, default={})
            return {key: value for key, value in ran.items() if isinstance(value, str)}
        except (OSError, ValueError, AttributeError) as e:
            logger.error(f"Couldn't read when the routines last ran, so taking it they haven't today: {e}")
            return {}

    def _save_ran(self, ran: Dict[str, str]):
        """Keeps the day each routine last ran for the next start - with the lock held, but for the first."""
        try:
            storage.save_json(self._ran_path, ran)
        except (OSError, TypeError) as e:
            logger.error(f"Couldn't save when the routines last ran: {e}")

    @staticmethod
    def _passed_today(routine: Dict, now: datetime) -> bool:
        """Whether a timed routine's time today has come, on one of its days."""
        if not routine["at"] or now.weekday() not in REPEATS[routine["repeat"]]:
            return False
        return now.strftime("%H:%M") >= routine["at"]

    def _load_missed(self) -> List[Dict]:
        try:
            missed = storage.load_json(self._missed_path, default=[])
            return [entry for entry in missed
                    if isinstance(entry, dict) and isinstance(entry.get("due_at"), (int, float))]
        except (OSError, ValueError, TypeError) as e:
            logger.error(f"Couldn't read the routines missed while a satellite was away, so starting without: {e}")
            return []

    def _save_missed(self):
        """Keeps what's been missed for the next start. Called with the lock held."""
        try:
            storage.save_json(self._missed_path, self._missed)
        except (OSError, TypeError) as e:
            logger.error(f"Couldn't save the routines missed while a satellite was away: {e}")

    def missed(self, routine: Dict, satellite: str, due_at: float):
        """
        Notes a routine which came due while its satellite was away, until it's back
        - see take_missed. Only the latest time each was missed is kept.

        Args:
            routine: The routine, as due() gave it.
            satellite: The satellite it runs on, by name.
            due_at: When it came due, as an epoch timestamp.
        """
        entry = {"id": routine["id"], "name": routine["name"], "at": routine["at"], "satellite": satellite,
                 "due_at": due_at}
        with self._lock:
            self._missed = [kept for kept in self._missed
                            if (kept.get("id"), kept.get("satellite")) != (entry["id"], satellite)] + [entry]
            self._save_missed()
        logger.info(f"The {routine['name']} routine is kept until the {satellite} satellite's back", extra=TRANSCRIPT)

    def take_missed(self, satellite: str) -> List[Dict]:
        """
        The routines which came due while a satellite was away, let go of here.

        Args:
            satellite: The satellite, by name.

        Returns:
            Each as missed noted it - its id, name and time ("at"), the satellite,
            and when it came due ("due_at") - oldest first.
        """
        with self._lock:
            taken = [entry for entry in self._missed if entry.get("satellite") == satellite]
            if taken:
                self._missed = [entry for entry in self._missed if entry.get("satellite") != satellite]
                self._save_missed()
        return sorted(taken, key=lambda entry: entry["due_at"])

    def forget_satellite(self, name: Optional[str], to_satellite: Optional[str] = None) -> int:
        """
        Runs each routine on a satellite which has been removed on the default one
        instead, and moves those kept for it while it was away to the default - or,
        with no satellite left, to none, for the next one added.

        Args:
            name: The satellite, by name - or None to give those kept for no
                satellite to the next one added.
            to_satellite: Where those kept for it go: the default, or None.

        Returns:
            How many routines now run on the default.
        """
        with self._lock:
            moved = [routine for routine in self._routines if name and routine["satellite"] == name]
            if moved:
                routines = [dict(routine, satellite=None) if routine["satellite"] == name else routine
                            for routine in self._routines]
                try:
                    storage.save_json(self.path, {"routines": routines}, indent=1)
                except OSError as e:
                    # Still run on the default until the brain restarts, and caught
                    # again then - see Brain._give_out_orphans.
                    logger.error(f"Couldn't save the routines moved off the {name} satellite: {e}")
                self._routines = routines
            kept = [entry for entry in self._missed if entry.get("satellite") == name]
            if kept:
                # As missed() keeps them: each routine once for a satellite, the
                # later time it was missed counting.
                latest: Dict = {}
                for entry in ([entry for entry in self._missed if entry.get("satellite") != name]
                              + [dict(entry, satellite=to_satellite) for entry in kept]):
                    key = (entry.get("id"), entry.get("satellite"))
                    if key not in latest or entry["due_at"] > latest[key]["due_at"]:
                        latest[key] = entry
                self._missed = list(latest.values())
                self._save_missed()
        if moved:
            logger.info(f"{len(moved)} routine(s) which ran on the {name} satellite run on the default now")
        return len(moved)

    def missed_satellites(self) -> Set[Optional[str]]:
        """
        Returns:
            Each satellite something is kept for, as it came due while it was away -
            None for those kept for the next one added.
        """
        with self._lock:
            return {entry.get("satellite") for entry in self._missed}

    def all(self) -> List[Dict]:
        """Every routine, by name."""
        with self._lock:
            return [dict(routine) for routine in self._routines]

    def get(self, routine_id: str) -> Optional[Dict]:
        with self._lock:
            return next((dict(routine) for routine in self._routines if routine["id"] == routine_id), None)

    def called(self, text: str) -> Optional[Dict]:
        """
        The routine something said starts - by one of its own ways of being started,
        or asked for by name - or None.
        """
        said = words(text)
        named = BY_NAME.fullmatch(said)
        with self._lock:
            for routine in self._routines:
                if (any(_same(said, phrase) for phrase in routine["phrases"])
                        or (named and _same(named[1], words(routine["name"])))):
                    return dict(routine)
        return None

    def due(self, now: Optional[datetime] = None) -> List[Dict]:
        """
        The routines whose time it is, each only once that day - or whose time passed while Nova wasn't
        running, up to LATE_GRACE ago. One later than that doesn't run, and the log, which the settings
        page shows, says so.
        """
        now = now or datetime.now()
        today = now.date().isoformat()
        found, marked = [], False
        with self._lock:
            for routine in self._routines:
                if not self._passed_today(routine, now) or self._ran.get(routine["id"]) == today:
                    continue
                self._ran[routine["id"]] = today
                marked = True
                hour, minute = (int(part) for part in routine["at"].split(":"))
                if (now - now.replace(hour=hour, minute=minute, second=0, microsecond=0)).total_seconds() < LATE_GRACE:
                    found.append(dict(routine))
                else:
                    logger.warning(f"The {routine['name']} routine didn't run at {routine['at']} today, "
                                   f"as Nova wasn't running then")
            if marked:
                self._save_ran(self._ran)
        return found

    def save(self, given: Dict) -> Dict:
        """
        Adds a routine, or changes one given with its id - checked first, so it can't
        be started by the same words as another.

        Returns:
            Dict with 'success', a 'message' and, once saved, the 'routine'.
        """
        try:
            routine = _checked(given)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        with self._lock:
            satellite = routine["satellite"]
            if satellite and self.let_in is not None and not self.let_in(satellite):
                return {"success": False, "message": f"There's no satellite called {satellite}."}
            others = [other for other in self._routines if other["id"] != routine["id"]]
            if len(others) >= MOST_ROUTINES:
                return {"success": False, "message": f"Nova keeps {MOST_ROUTINES} routines at most."}
            for other in others:
                if _same(words(other["name"]), words(routine["name"])):
                    return {"success": False, "message": f"There's already a routine called {other['name']}."}
                shared = next((phrase for phrase in routine["phrases"]
                               if any(_same(phrase, theirs) for theirs in other["phrases"])), None)
                if shared:
                    return {"success": False, "message": f"“{shared}” already starts {other['name']}."}
            routines = sorted(others + [routine], key=lambda kept: kept["name"].lower())
            try:
                storage.save_json(self.path, {"routines": routines}, indent=1)
            except OSError as e:
                logger.error(f"Couldn't save the routines: {e}")
                return {"success": False, "message": "Couldn't save that. Recent problems, under Status, says why."}
            earlier = next((other for other in self._routines if other["id"] == routine["id"]), None)
            self._routines = routines
            # One new, or given a new time or new days, which has passed today starts tomorrow - due() would
            # otherwise take it for one Nova was down for, and run it at once.
            if self._passed_today(routine, datetime.now()) and (earlier is None or earlier["at"] != routine["at"]
                                                                or earlier["repeat"] != routine["repeat"]):
                self._ran[routine["id"]] = datetime.now().date().isoformat()
                self._save_ran(self._ran)
        logger.info(f"Saved the {routine['name']} routine", extra=TRANSCRIPT)
        return {"success": True, "message": f"Saved {routine['name']}.", "routine": routine}

    def remove(self, routine_id: str) -> Dict:
        with self._lock:
            gone = next((routine for routine in self._routines if routine["id"] == routine_id), None)
            if gone is None:
                return {"success": False, "message": "That's already gone."}
            routines = [routine for routine in self._routines if routine is not gone]
            try:
                storage.save_json(self.path, {"routines": routines}, indent=1)
            except OSError as e:
                logger.error(f"Couldn't save the routines: {e}")
                return {"success": False, "message": "Couldn't remove that. Recent problems, under Status, says why."}
            self._routines = routines
        logger.info(f"Removed the {gone['name']} routine", extra=TRANSCRIPT)
        return {"success": True, "message": f"Removed {gone['name']}."}
