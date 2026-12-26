"""
Brain Update Module.

The brain's side of updating itself, from "Update Nova" (the settings page's button or his
voice) to "I'm updated." The brain's sandbox can't write its own code, run sudo or start a
unit, so it only asks: it waits until Nova is free - nothing recording, speaking, in a
conversation, ringing or waiting for an approval - then drops the file `request` in its
own data folder, which root's nova-update.path answers by starting the updater
(scripts/update_brain.sh). The updater fast-forwards the clone from GitHub - to the newest
release, or the newest code, whichever this install follows - and says how it went in
`brain.json`: "current" (nothing new, so the satellites behind are offered the brain's commit
instead; an install which follows releases is told so, and the newest release's number), "failed"
or "needs_you" (the code wasn't moved, or was taken back), or "ready" (the new code is in place,
and `previous` holds the commit it came from).

On "ready" the brain waits for Nova to be free again, with no limit this time, as giving
up would leave the new code for the next crash to start, notes where he asked, and
restarts itself by exiting 75 for systemd to start the new code. After the restart,
after_start reads what the updater and the take-back left: `taken_back` (the new code
wouldn't start, so nova-takeback.service moved it back) is a failure; `previous` with
the brain on a newer commit is done, and `previous` is removed once the new code has run
for a minute, so the take-back can't revert it on some later, unrelated crash loop. The
satellite he asked at hears "I'm updated." as it is caught up. An update is reported once: a
restart within its first minute keeps the outcome as it was. What root has run for it (setup.sh notes
its units and packages in `rooted`) is taken off the "needs you" note once the brain runs that commit.

An update is started by his asking for it, or by his having put a change to Nova live at the helper's page (see
helper.py), which start_for_change is for. Such a change waits to hear how it went, and so does one which was ready as
he asked for an update himself. Nova can be stopped anywhere on the way, so an update is noted in `run.json` just before
the updater is asked, and by whoever waits for it before that (`begins`). The note stays until how the update went has
been passed on and kept (`ended`), and one found as the brain starts is for an update it was stopped in: after_start
hears the updater to the end if it's still at it, and otherwise tells from what's there how it went. It is passed on as
done only once the brain runs the code and that has held its first minute, so nothing is said to be there which can
still be taken back. An update asked for within that minute waits it out. New code which is in place, and which nothing
could restart into, is neither: that is passed on after the next start. Until then it is kept in `in_place.json`, as
another update he asks for meanwhile takes over `run.json`, and may fail.

The brain restarts for one update MOST_RESTARTS times at most, as exiting 75 clears systemd's own count of its starts.
How often it has is in `run.json` before each restart, so nothing that is read wrongly after one, and no file which
can't be written, has it restart for ever.

Every outcome is kept in `outcome.json` for the settings page, and logged with why.
See docs/decisions/0040.
"""

import datetime
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from voice_assistant import code_version, paths, storage
from voice_assistant.lists import joined

logger = logging.getLogger(__name__)

# What Nova says: the words decision 0040 gave it, with where on the settings page to look.
STARTING = "Updating. I'll be back in a minute."
ALREADY_UPDATING = "I'm already updating."
# Asked for while the new code of the last one could still be taken back, which is waited out first.
JUST_UPDATED = "I've only just updated, so I'll look for anything newer in a minute."
CURRENT = "Already up to date."
CURRENT_UPDATING = "Already up to date; updating {}."
# An install which follows releases, where origin has none yet: not "up to date", which would
# say it had the newest of something.
NO_RELEASE = "There's no release to update to yet."
NO_RELEASE_UPDATING = "There's no release to update to yet; updating {}."
BUSY = "I couldn't update, as I was busy for {}. Ask again when I'm free."
FAILED = "The update didn't work, so I'm still on the old version. The settings page says why, under Updates."
NEEDS_YOU = "The update needs you. The settings page says what to run, under Updates."
UPDATED = "I'm updated."
UPDATED_NEEDS_YOU = " One thing needs you on the settings page, under Updates."
# Said last, after an update which went through or found nothing new, while a phone has a newer app to
# install: no update brings that, only he can.
NEW_PHONE_APP = " There's a new app for your phone: it's under Updates."
# The page's word for a finished update, as there is no satellite to say "I'm updated." at.
PAGE_UPDATED = "Nova is updated."

# Why, as the settings page and the log show it.
# Said after each why which has a command for him, until the page says where a command runs:
# every one is root's, on the brain - without sudo, which a brain set up as root needn't have.
ON_THE_BRAIN = "Run this on the brain, as root."
TAKEN_BACK = "The new code didn't start, so it was taken back."
UPDATER_STOPPED = "The brain's updater was stopped part way, so Nova is still on the code it had."
UNFINISHED = f"The update was stopped part way, so it may not be finished. {ON_THE_BRAIN}"
# How update_brain.sh's note begins when its take-back was refused: the clone was left on the new
# code, with previous kept, and the note names the reset back.
NOT_TAKEN_BACK = "The new code couldn't be taken back."
NOT_INSTALLED = f"The brain's updater isn't installed yet. {ON_THE_BRAIN}"
NOT_A_SERVICE = f"Nova isn't running as a service, so it can't restart itself. {ON_THE_BRAIN}"
RESTART_COMMAND = "systemctl restart nova-backend"
UPDATER_STUCK = "The brain's updater didn't finish within 30 minutes."
UPDATER_FAILED = "The brain's updater failed without saying why."
UPDATER_SILENT = f"The brain's updater stopped without saying how it went. {ON_THE_BRAIN}"
UPDATER_LOG = "journalctl -u nova-update"
NOT_RESTARTED = "The new code is in place, but Nova hasn't been free for {} to restart into it. " + ON_THE_BRAIN
RESTART_BROKE = f"The new code is in place, and will start the next time Nova restarts. {ON_THE_BRAIN}"
RESTARTED_ENOUGH = f"Nova has restarted twice for this update already, so it doesn't again. {ON_THE_BRAIN}"
NOT_COUNTED = ("The new code is in place, but the brain couldn't keep a note that it restarts into it, so it didn't. "
               + ON_THE_BRAIN)
STILL_RUNS_IT = f"The update failed and was taken back, but Nova runs the new code until it's restarted. {ON_THE_BRAIN}"
BROKE = "Something went wrong in the brain while it updated."
NOT_ASKED = "The brain couldn't ask its updater."
# Why an update didn't bring a change, or can't, for who put it on GitHub.
FOLLOWS_RELEASES = "Nova follows releases, so no update brings a change before it's in one."
UNKNOWN_CODE = "Nova can't tell which code she runs, so she can't tell whether an update brought the change."
NOT_RUN = "Nova doesn't run the newest code, though it's on the brain."
WENT_BACK = "The new code was put in place, and has been taken back since."

# How busy_reason starts when Nova is talking at a satellite, which the page names its own way.
TALKING_AT = "talking at "
# What an update waits for, as the page has it, while the last one's new code can still be taken back.
FIRST_MINUTE = "the last update's first minute"
# How often it looks whether Nova is free, in seconds.
IDLE_LOOK = 2.0
# How many looks in a row must find Nova free. Two, so a moment free between a turn's
# answer and its reply being said - the reply to an approval is said only once the action
# has run - isn't taken for free.
FREE_LOOKS = 2
# A minute in seconds - the idle wait's setting is in minutes. A name of its own so the
# tests can shorten it.
MINUTE = 60.0
# The idle wait when the setting is missing, and the limits it's held to.
IDLE_WAIT_MINUTES = 10
LEAST_MINUTES, MOST_MINUTES = 1, 60
# How often brain.json is read while the updater runs, in seconds.
STATUS_LOOK = 2.0
# The longest the brain waits for its updater, in seconds.
UPDATER_LONGEST = 1800
# The updater takes the request away as its first step, so one still there after this
# long means nothing is there to take it: the updater isn't installed yet.
PICKED_UP_WITHIN = 30
# The updater writes "checking" as soon as it has taken the request, so a request taken
# with nothing heard for this long means the updater stopped without a word.
UNHEARD_AFTER = 60
# How long the new code must run before it counts as started, in seconds.
STARTED_AFTER = 60
# How long the note of where he asked is kept for, in seconds: the satellite he asked
# at is caught up within a minute of the restart, and "I'm updated." an hour later
# would be news of nothing.
ASKED_KEPT = 3600
# The most often the brain restarts for one update by itself. Once is what it takes, and a second time is for one it was
# stopped in; more than that has read something wrongly, and would go on for ever.
MOST_RESTARTS = 2
# The note of an update which is under way, or whose end hasn't been passed on yet.
RUN = "run.json"
# The notes of those before it whose code is in place, and which the brain hasn't restarted into.
IN_PLACE = "in_place.json"
_RUN_ID = re.compile(r"[0-9a-f]{32}")
# How long systemd gets to say whether it runs the updater, in seconds.
SYSTEMD_WAIT = 5

# The states outcome() gives.
STATES = ("current", "done", "failed", "needs_you", "busy")
FIELDS = ("state", "at", "from", "to", "reason", "command", "message", "updating")


def _now_iso() -> str:
    """The time now, as the updater writes it."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _commit(value) -> Optional[str]:
    """A commit from brain.json: "" (not known, while checking or after a failed fetch) is None."""
    return value if isinstance(value, str) and value else None


def _needs(value) -> List[Dict]:
    """brain.json's needs_you, as a list of {why, command}, leaving out anything else."""
    if not isinstance(value, list):
        return []
    return [{"why": str(entry.get("why") or ""), "command": str(entry.get("command") or "")}
            for entry in value if isinstance(entry, dict)]


def _runs(command: str, script: str) -> bool:
    """
    Whether a note's command is `bash <path>/<script> ...`, as update_brain.sh writes it - or
    `sudo bash <path>/<script> ...`, as it did before, which a brain updated since still holds.
    """
    words = command.split()
    if words[:1] == ["sudo"]:
        words = words[1:]
    return len(words) >= 2 and words[0] == "bash" and os.path.basename(words[1]) == script


def _plain(why: Any) -> str:
    """A why without where its command is run, for who can't run it."""
    return str(why or "").replace(ON_THE_BRAIN, "").strip()


def updater_runs() -> Optional[bool]:
    """Whether systemd is running the brain's updater just now, or None if it can't be asked."""
    try:
        done = subprocess.run(["systemctl", "is-active", "nova-update.service"], capture_output=True, text=True,
                              timeout=SYSTEMD_WAIT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    state = done.stdout.strip()
    # It is "activating" for as long as its one command runs.
    return True if state in ("activating", "active", "deactivating") else \
        False if state in ("inactive", "failed") else None


@dataclass
class _Run:
    """One update, from being asked for until how it went has been passed on."""
    id: str
    # Where it was asked for, or None for the settings page.
    satellite: Optional[str]
    # Whether it's for a change he put live at the helper's page, and not asked for as an update.
    change: bool = False
    # Which file brain.json was before the updater was asked, so that what it says of this update is told apart.
    before: Optional[Tuple[int, int]] = None
    # The commit the brain ran as it was asked for.
    source: Optional[str] = None
    # The commit the updater moved the code to, where it was stopped before it said so itself.
    target: Optional[str] = None
    # How often the brain has restarted for it.
    restarts: int = 0
    # Whether it has been noted, by who waits for it and in run.json.
    noted: bool = False
    # Whether the brain was stopped in it, and has taken it up since.
    taken_up: bool = False


class BrainUpdate:
    """Updates the brain when it is free, and says how it went.

    Safe to use from any thread: start is under a lock, so a press of the page's button and
    a voice command together run one update.
    """

    def __init__(self, brain, version: Optional[str], folder: str, settings: Callable[[], Dict],
                 project: str = paths.PROJECT_DIRECTORY, phone_behind: Callable[[], bool] = lambda: False):
        """
        Args:
            brain: The brain, for busy_reason, offer_all, spoken_name, _say_update, _say_change_update,
                _satellite_caught_up, default_satellite, keep_music_for_update and restart_for_update.
            version: The commit the brain runs, read once as it started, or None if it
                can't tell.
            folder: The update folder, shared with the updater and the take-back.
            settings: Gives the `updates` settings as they are now, so a change on the
                settings page is used straight away.
            project: The brain's project folder, for the command that installs the updater.
            phone_behind: Whether there is a new app for him to install on a phone - see
                Updates.phone_behind.
        """
        self.brain = brain
        self.version = version
        self.folder = folder
        self._settings = settings
        self.project = project
        self._phone_behind = phone_behind
        self._lock = threading.Lock()
        self._running = False
        # Held while run.json is written or removed, so that no update's note goes with another's.
        self._note_lock = threading.Lock()
        # Who waits for an update, set as they're made. begins has them note that one is about to be started, by its
        # id, and gives how many wait for it. ended has them told how that went - whether the brain runs what GitHub
        # had, and why not - and gives whether that is kept.
        self.begins: Callable[[str], int] = lambda run: 0
        self.ended: Callable[[str, bool, str], bool] = lambda run, ok, why: True
        # Whether after_start has been, so that what an earlier start left is known. And the update whose end is still
        # to be passed on, by its id.
        self._ready = False
        self._current: Optional[str] = None
        # Whether the new code's first minute is waited for, see _hold.
        self._holding = False
        # The updater's note that it couldn't take its new code back, and which commit that is, see _to_take_back.
        self._not_taken_back: List[Dict] = []
        self._stuck_at: Optional[str] = None
        # The commits put in place by updates which the brain couldn't restart into, by the ids of those. How they went
        # isn't known before it has started again, whatever an update since comes to. Read before the page is there, as
        # a press writes it anew.
        self._in_place: Dict[str, str] = self._read_in_place()
        # What is said, and where, once the satellite he asked at is caught up after a
        # restart, and whether it's a change's - see after_start and caught_up.
        self._to_say: Optional[Tuple[str, str, bool]] = None
        # What the update is waiting for Nova to be done with, while it waits - see waiting.
        self._waiting: Optional[Dict] = None

    def _path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    @property
    def running(self) -> bool:
        """Whether an update is going on, from start until it ends - or the brain restarts."""
        with self._lock:
            return self._running

    @property
    def under_way(self) -> bool:
        """Whether an update is going on, or the code the last one brought can still be taken back."""
        return not self._ready or self.running or self._holding

    @property
    def waiting(self) -> Optional[Dict]:
        """What the update waits for Nova to finish, for the settings page, or None if it isn't waiting.

        Returns:
            {"what", "satellite"}: what is "talking" (with the satellite it is at),
            "a conversation", "something ringing" or "an approval" (satellite None) -
            the words of Brain.busy_reason, taken apart so the page can name the satellite.
        """
        with self._lock:
            return dict(self._waiting) if self._waiting else None

    def _wait_for(self, reason: Optional[str]) -> None:
        """Notes what the update waits for, from a busy_reason, or None once Nova is free."""
        if reason is None:
            waiting = None
        elif reason.startswith(TALKING_AT):
            waiting = {"what": "talking", "satellite": reason[len(TALKING_AT):]}
        else:
            waiting = {"what": reason, "satellite": None}
        with self._lock:
            self._waiting = waiting

    # Starting.

    def start(self, asked_at: Optional[str]) -> str:
        """
        Starts updating the brain, unless it already is.

        Args:
            asked_at: The satellite he asked at, where the outcome is said - or None for
                the settings page, where it is shown instead.

        Returns:
            What to tell him.
        """
        with self._lock:
            # The page is there a moment before after_start, which sees to an update she was stopped in.
            if self._running or not self._ready and os.path.exists(self._path(RUN)):
                return ALREADY_UPDATING
            self._running = True
        waits = self._in_first_minute()
        where = f"the {asked_at} satellite" if asked_at else "the settings page"
        logger.info(f"Updating the brain, as asked at {where}")
        run = _Run(uuid.uuid4().hex, asked_at)
        self._set_off(run, lambda: self._ask(run))
        return JUST_UPDATED if waits else STARTING

    def start_for_change(self, asked_at: Optional[str]) -> Optional[str]:
        """
        Starts updating the brain for a change to Nova which he has put live at the helper's page - unless an update
        is under way, or what the last one brought can still be taken back, when it does nothing. To be called again
        until begins has been, as only then is one started.

        Args:
            asked_at: The satellite he asked for the change at, or None for the default one.

        Returns:
            Why no update here can bring it, or None.
        """
        with self._lock:
            if not self._ready or self._running:
                return None
        if str((self._settings() or {}).get("follow")).lower() == "releases":
            return FOLLOWS_RELEASES
        if self.version is None:
            return UNKNOWN_CODE
        # The updater can be at it with no update under way here, as after a start in the middle of one.
        if self._in_first_minute() or updater_runs():
            return None
        with self._lock:
            if self._running:
                return None
            self._running = True
        logger.info("Updating the brain, as a change to Nova has been put live")
        run = _Run(uuid.uuid4().hex, asked_at or self.brain.default_satellite(), change=True)
        self._set_off(run, lambda: self._ask(run))
        return None

    def knows(self, run: str) -> bool:
        """Whether how an update went, by the id begins was given, may still be passed on to `ended`."""
        with self._lock:
            return not self._ready or self._running or self._current == run or run in self._in_place

    def waits_for_start(self, run: str) -> bool:
        """Whether an update, by the id begins was given, put its code in place and the brain has yet to start on it."""
        with self._lock:
            return run in self._in_place

    def _set_off(self, run: _Run, hear: Callable[[], Optional[Dict]]) -> None:
        """Sees an update to its end on a thread of its own, with _running set. Hear is as _run_and_end has it."""
        try:
            threading.Thread(target=self._run_and_end, args=(run, hear), daemon=True, name="brain-update").start()
        except Exception:
            with self._lock:
                self._running = False
            raise

    def _run_and_end(self, run: _Run, hear: Callable[[], Optional[Dict]]):
        """
        Sees an update to its end, however it goes - unless the brain is restarting into the new code. Hear gives what
        the updater says of it, once it has, or None if it wasn't asked after all.
        """
        restarting = False
        try:
            status = hear()
            restarting = status is not None and self._finish(run, status)
        except Exception:
            logger.exception("The brain's update went wrong")
            file, said = self._status()
            if not run.noted or file == run.before:
                # From some update before it.
                said = {}
            if run.change and not run.noted:
                # Noted now, as an update would be tried for the same change again and again.
                self.begins(run.id)
                run.noted = True
            self._keep("failed", BROKE, message=FAILED)
            self._end(run, dict(said, state="failed", error=BROKE))
            self._tell(run, FAILED)
        finally:
            # Still running while the brain restarts, so a press meanwhile starts nothing.
            if not restarting:
                with self._lock:
                    self._running = False

    def _idle_minutes(self) -> int:
        """The idle wait's setting, held to its limits, or its default if it isn't a whole number."""
        try:
            minutes = int((self._settings() or {}).get("idle_wait_minutes", IDLE_WAIT_MINUTES))
        except (TypeError, ValueError):
            minutes = IDLE_WAIT_MINUTES
        return max(LEAST_MINUTES, min(MOST_MINUTES, minutes))

    def _wait_free(self, longest: Optional[float], overdue: Optional[Callable[[], None]] = None) -> bool:
        """
        Waits until Nova is free: busy_reason gives None on FREE_LOOKS looks in a row.

        The turn which asked by voice is busy itself - "thinking" as the action runs,
        then "speaking" its reply - so the wait simply goes on looking until it has
        ended; it only takes those seconds of the limit.

        Args:
            longest: The longest to wait, in seconds, or None for no limit.
            overdue: If given, called once the limit has passed, and the wait carries
                on with no limit rather than giving up.

        Returns:
            Whether Nova is free; False if it was still busy once the limit passed.
        """
        try:
            return self._look_until_free(longest, overdue)
        finally:
            # Whichever way the wait ends, the page mustn't go on saying it waits.
            self._wait_for(None)

    def _look_until_free(self, longest: Optional[float], overdue: Optional[Callable[[], None]]) -> bool:
        """The looking of _wait_free, noting what it waits for as it goes."""
        give_up = None if longest is None else time.monotonic() + longest
        free = 0
        # Logged once when the wait starts and once when it ends, not on each change of
        # reason: a ringing timer at a satellite flips it every couple of seconds.
        began = None
        failure = None
        while True:
            try:
                reason = self.brain.busy_reason()
                failure = None
            except Exception as e:
                # Not knowing is counted as busy, so nothing restarts under a recording -
                # logged only as it starts or changes, so one which goes on doesn't fill the log.
                if repr(e) != failure:
                    logger.exception("Couldn't tell whether Nova is busy, so taking it for busy")
                failure = repr(e)
                reason = "something unknown"
            self._wait_for(reason)
            if reason is None:
                free += 1
                if free >= FREE_LOOKS:
                    if began is not None:
                        logger.info(f"The brain's update waited {time.monotonic() - began:.0f} seconds "
                                    f"for Nova to be free")
                    return True
            else:
                free = 0
                if began is None:
                    began = time.monotonic()
                    logger.info(f"The brain's update is waiting for {reason}")
            if give_up is not None and time.monotonic() >= give_up:
                if overdue is None:
                    logger.info(f"The brain's update gave up after {longest:.0f} seconds of waiting "
                                f"for {reason}")
                    return False
                overdue()
                give_up = None
            time.sleep(IDLE_LOOK)

    def _idle_limit(self) -> Tuple[float, str]:
        """The longest an update he asked for waits for Nova to be free, in seconds and in words."""
        minutes = self._idle_minutes()
        return minutes * MINUTE, "1 minute" if minutes == 1 else f"{minutes} minutes"

    def _ask(self, run: _Run) -> Optional[Dict]:
        """
        Waits until the last update can't be taken back any more and Nova is free, notes the update, and asks the
        updater.

        Returns:
            What the updater said, or None if it wasn't asked: Nova was busy for too long, or the change it was for
            doesn't wait for it any more.
        """
        while self._in_first_minute():
            self._wait_for(FIRST_MINUTE)
            time.sleep(IDLE_LOOK)
        if run.change:
            # Nobody is there to ask again when she's free, so it's never given up on.
            self._wait_free(None)
            self._tell(run, STARTING)
            self._wait_free(None)
        else:
            longest, said = self._idle_limit()
            if not self._wait_free(longest):
                self._keep("busy", f"Nova was busy for {said}, so the update didn't start.", message=BUSY.format(said))
                self._tell(run, BUSY.format(said))
                return None
        waiting = self.begins(run.id)
        if run.change and not waiting:
            logger.info("The change the brain was to be updated for doesn't wait for it any more, so it isn't")
            return None
        run.before, run.source, run.noted = self._status()[0], self.version, True
        with self._lock:
            self._current = run.id
        # Those before it first, as its own note may take the place of theirs.
        if not self._note_in_place() or not self._note(run):
            # Stopped in it, the brain couldn't tell how it went.
            return {"state": "failed", "error": NOT_ASKED, "from": self.version}
        return self._ask_updater()

    def _note(self, run: _Run) -> bool:
        """Keeps an update in run.json, for a brain which starts in the middle of it. Returns whether it's kept."""
        try:
            with self._note_lock:
                storage.save_json(self._path(RUN), {"id": run.id, "satellite": run.satellite, "change": run.change,
                                                    "before": run.before, "from": run.source, "to": run.target,
                                                    "restarts": run.restarts})
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't note the brain's update: {e}")
            return False
        return True

    def _note_in_place(self) -> bool:
        """Keeps which updates' code waits for a restart in in_place.json, or removes that. Returns whether it's so."""
        if not self._in_place:
            self._remove(IN_PLACE)
            return True
        try:
            storage.save_json(self._path(IN_PLACE), self._in_place)
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't note the brain's updates which are in place: {e}")
            return False
        return True

    def _read_in_place(self) -> Dict[str, str]:
        """What in_place.json holds, leaving out anything else."""
        try:
            loaded = storage.load_json(self._path(IN_PLACE), {})
        except (OSError, ValueError):
            return {}
        return {run: commit for run, commit in (loaded.items() if isinstance(loaded, dict) else ())
                if _RUN_ID.fullmatch(run) and _commit(commit)}

    def _finish(self, run: _Run, status: Dict) -> bool:
        """
        Deals with what the updater said: keeps how the update went, passes it on and says it - or, with new code in
        place, restarts into it.

        Returns:
            Whether the brain is restarting.
        """
        state = status.get("state")
        source, target = _commit(status.get("from")), _commit(status.get("to"))
        needs = _needs(status.get("needs_you"))
        if state == "ready":
            # What's in place has installed well, also where that was refused a take-back before.
            self._not_taken_back = []
        if state == "current" and target != self.version \
                and (self._read("previous") == self.version or target in self._in_place.values()) \
                and code_version.running_version(self.project) == target:
            # An update before this one put it in place, and she was never restarted into it.
            source, left = self.version, self._to_take_back()
            if left:
                # Its install had failed, and it's only there as it couldn't be taken back.
                state, needs, status = "needs_you", left, dict(status, error=left[0]["why"])
            else:
                state = "ready"
        if state == "current":
            # What was offered, not whether the brain was behind, decides what is said and shown: a
            # satellite behind or retried is updated even when the brain is current.
            names = self.brain.offer_all()
            # The updater says "releases" when this install follows them, and names the newest
            # when there is one (scripts/update_brain.sh). One from before releases says neither.
            no_release = status.get("follow") == "releases" and not status.get("newest")
            if names:
                said = NO_RELEASE_UPDATING if no_release else CURRENT_UPDATING
                message = said.format(joined([self.brain.spoken_name(name) for name in names]))
            else:
                message = NO_RELEASE if no_release else CURRENT
            # What the update before still needs root for stays on the page until it's done.
            before = self.outcome()
            left = (self._still_needed(before["needs_you"])
                    if before["state"] in ("done", "current") and before["to"] == self.version else [])
            message += (UPDATED_NEEDS_YOU if left else "") + self._new_phone_app()
            self._keep("current", None, left, source=source, target=target, message=message, updating=names,
                       no_release=no_release)
            self._end(run, status)
            self._tell(run, message)
            return False
        if state == "needs_you" and target == self.version and str(status.get("error")).startswith(NOT_TAKEN_BACK):
            # She started on the new code while the updater was at it, and it couldn't be taken back.
            self._keep("done", status.get("error"), needs, source, target, PAGE_UPDATED + UPDATED_NEEDS_YOU)
            self._end(run, status)
            self._tell(run, UPDATED + UPDATED_NEEDS_YOU)
            return False
        if state == "needs_you" and str(status.get("error")).startswith(NOT_TAKEN_BACK) \
                and self._there(target) is False:
            # He has taken it back by hand since the updater said so. Where that can't be told he's still told of it.
            state, needs, status = "failed", [], dict(status, error=WENT_BACK)
        if state == "needs_you":
            self._keep("needs_you", status.get("error"), needs, source, target, NEEDS_YOU)
            self._end(run, status)
            self._tell(run, NEEDS_YOU)
            return False
        if state != "ready":
            if run.taken_up and run.source != self.version and self._there(self.version) is False:
                # She started on the new code while the updater was at it, and it has been taken back since.
                logger.info("Restarting into the code the brain's updater went back to, once Nova is free")
                self._wait_free(None)
                if self._restart(run) is None:
                    # How it went is told from the old code, from what's noted, so none of it is lost on the way.
                    return True
                self._keep("needs_you", STILL_RUNS_IT, [{"why": STILL_RUNS_IT, "command": RESTART_COMMAND}], source,
                           target, NEEDS_YOU)
                self._end(run, status)
                self._tell(run, NEEDS_YOU)
                return False
            self._keep("failed", status.get("error") or UPDATER_FAILED, needs, source, target, FAILED)
            self._end(run, status)
            self._tell(run, FAILED)
            return False

        # The new code is in place: the restart waits until Nova is free however long that
        # takes, as giving up would leave the new code for the next crash to start. Past the
        # idle limit, the page says so and what to run, and the wait carries on; the
        # outcome is replaced as the brain is back.
        logger.info(f"The brain's new code ({code_version.short(target)}) is in place, so restarting into it "
                    f"once Nova is free")
        longest, said = self._idle_limit()

        def overdue():
            why = NOT_RESTARTED.format(said)
            self._keep("needs_you", why, [{"why": why, "command": RESTART_COMMAND}], source, target, NEEDS_YOU)

        self._wait_free(longest, overdue)
        if self._there(target) is False:
            # Put back by hand meanwhile: a restart would find the old code, and this update still to be finished.
            self._keep("failed", WENT_BACK, source=target, target=self.version, message=FAILED)
            self._end(run, dict(status, error=WENT_BACK))
            self._tell(run, FAILED)
            return False
        try:
            storage.save_json(self._path("asked.json"), {"satellite": run.satellite, "at": time.time(), "said": False,
                                                         **({"change": True} if run.change else {})})
        except (OSError, TypeError) as e:
            # Only "I'm updated." is lost; the page still shows how it went.
            logger.warning(f"Couldn't note where the update was asked for: {e}")
        why = self._restart(run)
        if why is None:
            logger.info(f"Restarting into the brain's new code ({code_version.short(target)})")
            return True
        self._remove("asked.json")
        # Not "still on the old version": the new code is on disk, and starts at the next restart.
        self._keep("needs_you", why, [{"why": why, "command": RESTART_COMMAND}], source, target, NEEDS_YOU)
        if why == RESTARTED_ENOUGH or target == self.version or status.get("follow") == "releases":
            self._end(run, status)
        elif target is not None:
            # Not passed on: it has neither failed nor been done until she starts again.
            with self._lock:
                self._in_place[run.id] = target
        self._tell(run, NEEDS_YOU)
        return False

    def _restart(self, run: _Run) -> Optional[str]:
        """
        Restarts the brain for an update, with the music kept for after it - MOST_RESTARTS times at most, whatever is
        read of the update after each. How often is noted before, so one which can't be noted isn't made.

        Returns:
            None if it's restarting, or why it isn't, for him.
        """
        if run.restarts >= MOST_RESTARTS:
            return RESTARTED_ENOUGH
        run.restarts += 1
        if not self._note(run):
            return NOT_COUNTED
        self._keep_music()
        try:
            if self.brain.restart_for_update():
                return None
            why = NOT_A_SERVICE
        except Exception:
            logger.exception("Couldn't restart the brain for its update")
            why = RESTART_BROKE
        self._resume_music()
        return why

    def _there(self, commit: Optional[str]) -> Optional[bool]:
        """
        Whether the code in the brain's clone, which is what it would next start on, has a commit in it - or None if
        that can't be told.
        """
        there = code_version.running_version(self.project)
        return None if there is None or commit is None else code_version.holds(self.project, there, commit)

    def _to_take_back(self) -> List[Dict]:
        """
        The updater's note that it couldn't take its new code back, with what he's to run, for as long as the clone is
        on that commit and the brain doesn't run it - or []. Not looked for after a start, as what's in the clone then
        is what the brain runs.
        """
        if not self._not_taken_back or self._stuck_at == self.version:
            return []
        return self._not_taken_back if code_version.running_version(self.project) == self._stuck_at else []

    def _end(self, run: _Run, status: Dict) -> None:
        """
        Passes on how an update which is over went, by what the brain runs - after its first minute, if that's code
        which can still be taken back. Status is what the updater said of it.
        """
        previous = self.may_go_back_to()
        if previous is None:
            self._pass_on(run, *self._brought(run, status))
        else:
            self._hold(previous, run, status)

    def _brought(self, run: _Run, status: Dict) -> Tuple[bool, str]:
        """
        Whether the brain runs what GitHub had as the updater last looked, and would start on it again, and why not.
        However the update ended: what she runs she runs. An update which never got to see what there was tells nothing
        of that, so it's taken for not brought.
        """
        if status.get("follow") == "releases":
            return False, FOLLOWS_RELEASES
        why, target = status.get("error"), _commit(status.get("to")) or run.target
        if target is None:
            return False, why or UPDATER_STOPPED
        if self._there(target) is False:
            return False, why or WENT_BACK
        holds = code_version.holds(self.project, self.version, target)
        return holds, "" if holds else why or NOT_RUN

    def _in_first_minute(self) -> bool:
        """
        Whether the code the brain runs is in the first minute after an update - and as it starts, before after_start
        has read what the last one left, whether it may be.
        """
        return self._holding or not self._ready and self.may_go_back_to() is not None

    def _hold(self, previous: str, run: Optional[_Run], status: Dict) -> None:
        """
        Has _started called once the new code has run STARTED_AFTER seconds, with what's given. Not while the updater
        may still be at it, which is waited for as long as ever, as it can take back what the brain runs. If that can't
        be timed no update is held back for it, and what's left to do is done after the next start.
        """
        began = time.monotonic()

        def wait():
            timer = threading.Timer(STARTED_AFTER, over)
            timer.daemon = True
            try:
                timer.start()
            except Exception as e:
                logger.error(f"Couldn't time the first minute of the brain's new code: {type(e).__name__}")
                self._holding = False

        def over():
            now = status
            if status.get("state") == "checking":
                now = self._status()[1]
                if now.get("state") == "checking" and time.monotonic() - began < UPDATER_LONGEST \
                        and updater_runs() is not False:
                    wait()
                    return
            try:
                self._started(previous, run, now)
            finally:
                self._holding = False

        self._holding = True
        wait()

    def _pass_on(self, run: Optional[_Run], ok: bool, why: str = "") -> None:
        """
        Passes on how an update went to who waits for it, and forgets the update once that's kept. Not kept, that's
        tried again every now and then, and if she's stopped first it's told from what's there. Those whose code was
        in place before it are passed on as well, if they can be by now. Never raises.
        """
        self._pass_on_in_place()
        if run is None or not run.noted:
            return
        try:
            kept = self.ended(run.id, ok, _plain(why))
        except Exception:
            logger.exception("Couldn't pass on how the brain's update went")
            kept = False
        with self._lock:
            if self._current == run.id:
                self._current = None
        with self._note_lock:
            noted = self._noted()
            mine = noted is not None and noted.id == run.id
            if mine and kept:
                self._remove(RUN)
        # Another noted since took along what waited for this one.
        if mine and not kept:
            timer = threading.Timer(STARTED_AFTER, self._pass_on, args=(run, ok, why))
            timer.daemon = True
            timer.start()

    def _pass_on_in_place(self) -> None:
        """
        Passes on how the updates went whose code the brain couldn't restart into: done if it runs it by now, and not
        if it's gone. Still in place and not started, they go on waiting. Not for the first minute of new code.
        """
        with self._lock:
            waiting = dict(self._in_place)
        for run, commit in waiting.items():
            gone = self._there(commit) is False
            if not gone and not code_version.holds(self.project, self.version, commit):
                continue
            try:
                kept = self.ended(run, not gone, WENT_BACK if gone else "")
            except Exception:
                logger.exception("Couldn't pass on how the brain's update went")
                kept = False
            if kept:
                with self._lock:
                    self._in_place.pop(run, None)
        if len(self._in_place) != len(waiting):
            self._note_in_place()

    def _keep_music(self) -> None:
        """Keeps the music playing for after the restart, never raising."""
        try:
            self.brain.keep_music_for_update()
        except Exception:
            logger.exception("Couldn't keep the music playing for after the update")

    def _resume_music(self) -> None:
        """Plays on the music kept for a restart which isn't going to happen, never raising."""
        try:
            self.brain.resume_kept_music()
        except Exception:
            logger.exception("Couldn't carry on the music kept for the update")

    def _status(self) -> Tuple[Optional[Tuple[int, int]], Dict]:
        """
        brain.json as it is now: which file it is (its inode and change time, as the
        updater replaces it whole each time) and what it says - ({} for nothing, or a
        file which can't be read, never raising).
        """
        path = self._path("brain.json")
        try:
            stat = os.stat(path)
            loaded = storage.load_json(path, {})
        except (OSError, ValueError):
            return None, {}
        return (stat.st_ino, stat.st_mtime_ns), loaded if isinstance(loaded, dict) else {}

    def _ask_updater(self) -> Dict:
        """Drops the request, and waits for the updater to say how it went, which it returns as _hear does."""
        before_file, _ = self._status()
        try:
            storage.save_text(self._path("request"), _now_iso() + "\n")
        except OSError as e:
            logger.warning(f"Couldn't ask the brain's updater: {e}")
            return {"state": "failed", "error": NOT_ASKED, "from": self.version}
        logger.info("Asked the brain's updater")
        return self._hear(before_file)

    def _hear(self, before_file: Optional[Tuple[int, int]]) -> Dict:
        """
        Waits for the updater, which has been asked, to say how it went.

        brain.json may be left from an earlier run, so only one written since - another
        file, as the updater replaces it whole each time - which isn't "checking" is this
        run's answer. Its `at` isn't compared, as the clock may have been put back.

        Args:
            before_file: Which file brain.json was before the updater was asked, as _status gives it.

        Returns:
            What the updater said: brain.json, or one made here when it never answered.
        """
        asked = time.monotonic()
        heard = False
        taken_at = None
        while True:
            file, status = self._status()
            if file is not None and file != before_file:
                if status.get("state") != "checking":
                    logger.info(f"The brain's updater says {status.get('state')}")
                    return status
                heard = True
            now = time.monotonic()
            waited = now - asked
            unanswered = not heard and os.path.exists(self._path("request"))
            if not heard and not unanswered:
                taken_at = taken_at or now
                if now - taken_at >= UNHEARD_AFTER:
                    return {"state": "failed", "error": UPDATER_SILENT, "from": self.version,
                            "needs_you": [{"why": UPDATER_SILENT, "command": UPDATER_LOG}]}
            if (unanswered and waited >= PICKED_UP_WITHIN) or waited >= UPDATER_LONGEST:
                self._remove("request")
                if heard:
                    return {"state": "failed", "error": UPDATER_STUCK, "from": self.version}
                return {"state": "needs_you", "error": NOT_INSTALLED, "from": self.version,
                        "needs_you": [{"why": NOT_INSTALLED,
                                       "command": f"bash {os.path.join(self.project, 'update.sh')}"}]}
            time.sleep(STATUS_LOOK)

    # After a restart.

    def after_start(self) -> None:
        """
        Reads what an update left, once the brain is ready: the take-back's note that the
        new code wouldn't start, or `previous`, which the new code running says is done.
        Notes what to say at the satellite he asked at, for caught_up. An update the brain was
        stopped in the middle of is taken up where it is. Never raises.
        """
        try:
            self._after_start()
        except Exception:
            logger.exception("Couldn't read how the brain's last update went")
            with self._lock:
                self._current = None
            previous = self.may_go_back_to()
            if previous is not None and not self._holding:
                # What was taken back later, for some other crash, would be good code.
                self._hold(previous, None, {})
        finally:
            with self._lock:
                self._ready = True

    def _after_start(self):
        file, status = self._status()
        previous = self._read("previous")
        taken_back = self._read("taken_back")
        if taken_back is not None and taken_back != self.version:
            # From some earlier take-back, as the brain doesn't run the commit it went back
            # to: counted, it would keep previous for ever.
            logger.warning(f"Ignoring an old note of a take-back to {code_version.short(taken_back)}, as the brain "
                           f"runs {code_version.short(self.version)}")
            self._remove("taken_back")
            taken_back = None
        # What the updater said of the update which is noted.
        word, run = status, self._noted()
        if run is None:
            # Whatever is there says nothing.
            self._remove(RUN)
        else:
            with self._lock:
                self._current = run.id
            word = self._said_of(run, file, status, previous)
            if word:
                # Else brain.json is from an update before this one.
                status = word
                if word.get("state") == "checking" and previous is not None and previous != self.version \
                        and previous == word.get("from"):
                    # The updater moved the code, which can only have been to this, and was stopped before it said so.
                    # Kept, as nothing else tells once the first minute is over.
                    run.target = self.version
                    self._note(run)
            hear = self._rest_of(run, word, previous, taken_back)
            if hear is not None:
                with self._lock:
                    # One pressed on the page before this, and noted already, sees to itself.
                    pressed, self._running = self._running, True
                if not pressed:
                    logger.info("The brain was stopped in the middle of its update, so it's taken up from there")
                    self._set_off(run, hear)
                return
        target = _commit(status.get("to"))
        # Which code couldn't be taken back is said only of code the brain runs.
        needs = [need for need in _needs(status.get("needs_you"))
                 if target == self.version or not need["why"].startswith(NOT_TAKEN_BACK)]
        if taken_back is None and previous is not None and previous == self.version and status.get("state") != "ready":
            self._stale(previous, status)
            self._settle_started(status)
            self._pass_on(run, False, word.get("error") or UPDATER_STOPPED)
            return
        asked, said_already, for_change = self._asked()
        if taken_back is not None or (previous is not None and previous == self.version):
            # The take-back moved the code back - noted, or not, if its note never came. The
            # failure is said where he asked even if "I'm updated." was, as that was wrong.
            # From the new code, which wouldn't start, back to the version now running.
            self._keep("failed", TAKEN_BACK, source=target, target=self.version, message=FAILED)
            # Before what says so goes.
            self._pass_on(run, False, TAKEN_BACK)
            self._remove("taken_back")
            said = FAILED
            said_already = False
        elif previous is not None:
            if status.get("state") == "checking":
                # A power cut or a kill after the code moved: it runs, but a package, a model or
                # root's part may be missing, and the next press finds nothing newer to install.
                needs = [{"why": UNFINISHED,
                          "command": f"bash {os.path.join(self.project, 'update.sh')} --no-pull"}] + needs
            needs = self._still_needed(needs)
            kept = self.outcome()
            if kept["state"] == "done" and kept["to"] == self.version and kept["from"] == previous:
                # This update was reported by an earlier start (the brain was stopped and started
                # again within its first minute), so it isn't logged, kept or said again: that
                # would move "Last updated" on to the restart. Only what root has done since is
                # taken off its note.
                self._settle_done(kept)
                # Unless that start's "I'm updated." was queued and never said, as the satellite
                # hadn't caught up before this one: it is still owed, once.
                left = self._still_needed(kept["needs_you"])
                said = None if said_already else UPDATED + (UPDATED_NEEDS_YOU if left else "") + self._new_phone_app()
            else:
                also = (UPDATED_NEEDS_YOU if needs else "") + self._new_phone_app()
                self._keep("done", needs[0]["why"] if needs else None, needs, previous, self.version,
                           PAGE_UPDATED + also)
                said = UPDATED + also
        else:
            # An ordinary start, so there's nothing to say - and a note of where an update
            # was asked for is from one which never restarted. The kept note of what needs
            # root may be settled since, though: root's own run restarts the brain, usually
            # after previous has gone.
            kept = self.outcome()
            if kept["state"] in ("done", "current") and kept["to"] == self.version:
                self._settle_done(kept)
            self._settle_started(status)
            self._remove("asked.json")
            # The new code had held its first minute, and that was still to be passed on. Or he has gone elsewhere by
            # hand since, and it's no news any more.
            self._pass_on(run, *(self._brought(run, word) if run is not None else (False,)))
            return
        if previous is not None and previous == self.version:
            # Nothing is left to take back.
            self._remove("previous")
            self._remove("asked.json")
        elif previous is not None:
            # Only once the new code has run a while: until then the take-back may still
            # need it, should the new code fail to start again.
            self._hold(previous, run, word)
        if said is not None and asked is not None and not said_already:
            with self._lock:
                self._to_say = (asked, said, for_change)
        elif asked is None:
            self._remove("asked.json")

    def _noted(self) -> Optional[_Run]:
        """The update run.json holds, whose end hasn't been passed on yet, or None."""
        try:
            loaded = storage.load_json(self._path(RUN), {})
        except (OSError, ValueError):
            return None
        id = loaded.get("id") if isinstance(loaded, dict) else None
        if not isinstance(id, str) or not _RUN_ID.fullmatch(id):
            return None
        satellite, before, restarts = loaded.get("satellite"), loaded.get("before"), loaded.get("restarts")
        return _Run(id, satellite if isinstance(satellite, str) else None, loaded.get("change") is True,
                    tuple(before) if isinstance(before, list) else None, _commit(loaded.get("from")),
                    _commit(loaded.get("to")),
                    # Not knowing how often it was, it isn't done again.
                    restarts if type(restarts) is int and restarts >= 0 else MOST_RESTARTS, noted=True, taken_up=True)

    def _said_of(self, run: _Run, file: Optional[Tuple[int, int]], status: Dict, previous: Optional[str]) -> Dict:
        """
        What the updater has said of an update the brain was stopped in, as if it had said it of the code she ran as it
        was asked for - or {} for nothing yet.

        Args:
            run: The update.
            file, status: What _status gives.
            previous: The commit that file holds.
        """
        if file == run.before:
            return {}
        state, target = status.get("state"), _commit(status.get("to"))
        # Code an earlier update had put in place, which was then restarted into. Or it couldn't be taken back by the
        # updater, and has been by him.
        found = state == "current" and target is not None and run.source is not None and target != run.source
        undone = state == "needs_you" and str(status.get("error")).startswith(NOT_TAKEN_BACK) \
            and previous == self.version and self._there(target) is False
        return dict(status, state="ready", **{"from": run.source}) if found or undone else status

    def _rest_of(self, run: _Run, status: Dict, previous: Optional[str],
                 taken_back: Optional[str]) -> Optional[Callable[[], Dict]]:
        """
        What's still to come of an update the brain was stopped in, for _run_and_end to hear - or None if what it left
        tells how it went already: the new code runs, or has been taken back.

        Args:
            run: The update.
            status: What _said_of gives.
            previous, taken_back: The commits those files hold.
        """
        # Nothing said yet is as good as being at it.
        state, moved = status.get("state") or "checking", previous is not None and previous != self.version
        if state == "checking":
            runs = os.path.exists(self._path("request")) or updater_runs()
            if runs or runs is None and not moved and taken_back is None:
                return lambda: self._hear(run.before)
        # Its last word is there, or it was stopped before it had one, so there's nothing to wait for.
        if moved or taken_back is not None:
            return None
        target = _commit(status.get("to"))
        if run.source is not None and self.version not in (run.source, _commit(status.get("from")), target):
            # He has gone elsewhere by hand since, and what became of it says nothing of what she runs now. Where the
            # updater went from is no such place: it's what an update before had put there, and she has started on it.
            return None
        if state == "checking":
            return None if previous is not None else \
                lambda: {"state": "failed", "error": UPDATER_STOPPED, "from": self.version}
        if state == "ready":
            # Its code is there and she runs the one before: it was taken back, unless it came just after she had
            # started on that. With nothing to go back to its first minute was over.
            return (lambda: status) if previous is not None and self._there(target) is not False else None
        return lambda: status

    def _stale(self, previous: str, status: Dict) -> None:
        """
        Clears a note of where to go back to which names the commit the brain runs, when the
        updater never said "ready": it notes that before it moves the code, so a power cut or a
        kill in between leaves it, with nothing taken back. Kept as a failure only when that run
        is the updater's last word and the brain hasn't already kept one for it - else it is from
        a run already reported.
        """
        logger.warning(f"The brain's updater noted {code_version.short(previous)} to go back to and stopped before "
                       f"it said the update was ready, so nothing was taken back")
        self._remove("previous")
        self._remove("asked.json")
        if status.get("state") == "checking" and self.outcome()["state"] != "failed":
            self._keep("failed", UPDATER_STOPPED, source=self.version, target=_commit(status.get("to")),
                       message=FAILED)

    def may_go_back_to(self) -> Optional[str]:
        """
        The commit the take-back would move the code back to, were the new code to stop starting
        now: what `previous` holds, from the updater's move until the new code has run
        STARTED_AFTER - or None, when no update can be taken back. The settings page asks before
        it saves a setting, as the code gone back to must be able to read the settings file.
        """
        previous = self._read("previous")
        return previous if previous and previous != self.version else None

    def _rooted(self) -> List[str]:
        """
        What root has installed for the commit the brain runs now, from the `rooted` file.

        setup.sh's install_service ("units") and install_system_packages ("packages") write
        one line each, as the service user, when run as root on the brain: the commit and
        what was done. The brain only reads it - it never clears its own note unprompted.
        """
        done = []
        for line in (self._read("rooted") or "").splitlines():
            commit, _, what = line.partition(" ")
            if commit and commit == self.version and what:
                done.append(what.strip())
        return done

    def _still_needed(self, needs: List[Dict]) -> List[Dict]:
        """Leaves out what root has since done: update.sh is the units, setup.sh the system packages."""
        done = self._rooted()
        if not done:
            return needs
        settled = {"update.sh": "units", "setup.sh": "packages"}
        return [entry for entry in needs
                if not any(_runs(entry["command"], name) and what in done for name, what in settled.items())]

    def _new_phone_app(self) -> str:
        """NEW_PHONE_APP if a phone has a newer app to install, else "" - and never an update's undoing."""
        try:
            return NEW_PHONE_APP if self._phone_behind() else ""
        except Exception as e:
            logger.warning(f"Couldn't tell whether a phone has a new app to install: {e}")
            return ""

    def _settle_done(self, kept: Dict, needs: Optional[List[Dict]] = None,
                     said: str = "What the brain's update needed root for has been done") -> None:
        """
        Takes off a kept "done" or "current" outcome the notes root has since dealt with - or, if given,
        leaves it only the notes given - leaving its time as it was and logging nothing as an
        update.
        """
        if needs is None:
            needs = self._still_needed(kept["needs_you"])
        if needs == kept["needs_you"]:
            return
        first = needs[0] if needs else {}
        kept.update(needs_you=needs, reason=first.get("why"), command=first.get("command"),
                    message=(PAGE_UPDATED if kept["state"] == "done" else CURRENT)
                    + (UPDATED_NEEDS_YOU if needs else ""))
        logger.info(said + (", apart from the rest" if needs else ""))
        try:
            storage.save_json(self._path("outcome.json"), kept)
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't keep how the brain's update went: {e}")

    def _settle_started(self, status: Dict) -> None:
        """
        Takes off the kept outcome what a start sees to: that the brain ran code which was gone, and that new code
        couldn't be taken back, as by now the brain runs that or he has taken it back. What's left is that the update
        failed. Status is what the updater last said.
        """
        kept = self.outcome()
        gone = [need for need in kept["needs_you"]
                if need["why"] == STILL_RUNS_IT or need["why"].startswith(NOT_TAKEN_BACK)]
        if not gone:
            return
        needs = [need for need in kept["needs_you"] if need not in gone]
        if kept["state"] in ("done", "current"):
            self._settle_done(kept, needs, "What the brain's update needed him for has been seen to by its start")
            return
        reason = kept["reason"] or ""
        for need in gone:
            reason = reason.replace(need["why"], "")
        reason = " ".join(reason.split()) or status.get("state") == "failed" and status.get("error") or WENT_BACK
        kept.update(needs_you=needs, reason=reason, command=needs[0]["command"] if needs else None)
        if kept["state"] == "needs_you" and not needs:
            kept.update(state="failed", message=FAILED)
        try:
            storage.save_json(self._path("outcome.json"), kept)
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't keep how the brain's update went: {e}")

    def _started(self, previous: str, run: Optional[_Run], status: Dict):
        """
        Removes `previous` once the new code has run STARTED_AFTER seconds - if it is still
        the same one - and the note of where he asked with it, as nothing can now be taken back.
        What waited for the update is told only now that it's done. Status is what the updater said of it.
        """
        if self._read("previous") == previous:
            # A take-back which was refused left a note naming the reset back, which would now
            # move a brain that works back to the code before - so it goes, and any other stays.
            kept = self.outcome()
            if kept["state"] in ("done", "current") and kept["to"] == self.version:
                self._settle_done(kept, [entry for entry in kept["needs_you"]
                                         if not entry["why"].startswith(NOT_TAKEN_BACK)],
                                  "The brain's new code held, so the note to take it back by hand is gone")
            self._remove("previous")
            self._remove("asked.json")
            logger.info(f"The brain's new code has run for {STARTED_AFTER} seconds, so it is no longer taken "
                        f"back if it stops")
        self._pass_on(run, *(self._brought(run, status) if run is not None else (False,)))

    def _asked(self) -> Tuple[Optional[str], bool, bool]:
        """
        The satellite the update was asked at, from asked.json, if it was noted within
        ASKED_KEPT, whether "I'm updated." has been said there already, and whether it was for a
        change he put live and not asked for as an update.
        """
        try:
            loaded = storage.load_json(self._path("asked.json"), {})
        except (OSError, ValueError):
            return None, False, False
        if not isinstance(loaded, dict):
            return None, False, False
        satellite, at = loaded.get("satellite"), loaded.get("at")
        if not isinstance(satellite, str) or not isinstance(at, (int, float)) or time.time() - at > ASKED_KEPT:
            return None, False, False
        return satellite, loaded.get("said") is True, loaded.get("change") is True

    def caught_up(self, name: str) -> None:
        """
        Says how the update went at the satellite he asked at, once it is caught up after
        the restart - once only, on a thread of its own so its session isn't held up. The
        note of where he asked is kept, marked said, until the new code has run its minute,
        so a crash and start meanwhile doesn't say it again, and a take-back still says
        that it failed.

        Args:
            name: The satellite just caught up.
        """
        with self._lock:
            if self._to_say is None or self._to_say[0] != name:
                return
            satellite, message, for_change = self._to_say
            self._to_say = None
        if message == FAILED:
            self._remove("asked.json")
        else:
            try:
                loaded = storage.load_json(self._path("asked.json"), {})
                if isinstance(loaded, dict) and loaded:
                    storage.save_json(self._path("asked.json"), dict(loaded, said=True))
            except (OSError, ValueError, TypeError) as e:
                logger.warning(f"Couldn't note that the update was said: {e}")
        threading.Thread(target=self._say, args=(satellite, message, for_change), daemon=True,
                         name="update-said").start()

    # What's kept.

    def outcome(self) -> Dict:
        """
        How the last update went, for the settings page.

        Returns:
            {"state", "at", "from", "to", "reason", "command", "message", "updating", "needs_you",
            "no_release"}: state is one of STATES, or None (with everything else None) if there
            has been none, or its file can't be read. needs_you lists each {why, command}; reason
            and command are the first's, or why it failed. message is the sentence Nova
            says for it, for the page to show - None from an outcome kept before it was.
            no_release is whether a current brain which follows releases found none to update to.
        """
        empty = {field: None for field in FIELDS}
        empty["needs_you"] = []
        empty["no_release"] = False
        try:
            loaded = storage.load_json(self._path("outcome.json"), {})
        except (OSError, ValueError):
            return empty
        if not isinstance(loaded, dict) or loaded.get("state") not in STATES:
            return empty
        kept = {field: loaded.get(field) for field in FIELDS}
        if not isinstance(kept["message"], str):
            kept["message"] = None
        kept["needs_you"] = _needs(loaded.get("needs_you"))
        names = loaded.get("updating")
        kept["updating"] = [name for name in names if isinstance(name, str)] if isinstance(names, list) else []
        kept["no_release"] = loaded.get("no_release") is True
        return kept

    def _keep(self, state: str, reason: Optional[str], needs: Optional[List[Dict]] = None,
              source: Optional[str] = None, target: Optional[str] = None, message: Optional[str] = None,
              updating: Optional[List[str]] = None, no_release: bool = False):
        """Keeps an outcome in outcome.json, and logs it with why. Never raises.

        The message is kept with it as the page isn't there to hear it said, and has
        no other way to know how a press of its button ended. A current brain keeps the
        names of the satellites it offered the update to as "updating", and whether it
        follows releases and found none, for the page's line by the button.
        """
        needs = needs or []
        new = [need for need in needs if need["why"].startswith(NOT_TAKEN_BACK)]
        if new:
            self._not_taken_back, self._stuck_at = new, target
        else:
            # What he's to take back by hand he's told of until he has, whatever an update since came to.
            left = self._not_taken_back = self._to_take_back()
            needs, reason = needs + left, " ".join([reason] + [need["why"] for need in left]) if reason else reason
        first = needs[0] if needs else {}
        outcome = {"state": state, "at": _now_iso(), "from": source or self.version, "to": target,
                   "reason": reason or first.get("why"), "command": first.get("command"), "message": message,
                   "updating": list(updating or []), "needs_you": needs, "no_release": no_release}
        moved = f"{code_version.short(outcome['from'])} to {code_version.short(target)}"
        if state in ("current", "done") and not needs:
            logger.info(f"The brain's update: {state} ({moved})")
        else:
            commands = "; ".join(entry["command"] for entry in needs)
            logger.warning(f"The brain's update: {state} ({moved}): {outcome['reason']}"
                           + (f" - run: {commands}" if commands else ""))
        try:
            storage.save_json(self._path("outcome.json"), outcome)
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't keep how the brain's update went: {e}")

    def _tell(self, run: _Run, message: str) -> None:
        """Says something of an update where it was asked for: at once, or once that satellite is back after a start."""
        if not run.taken_up or run.satellite is None:
            self._say(run.satellite, message, run.change)
            return
        with self._lock:
            self._to_say = (run.satellite, message, run.change)
        if self.brain._satellite_caught_up(run.satellite):
            self.caught_up(run.satellite)

    def _say(self, satellite: Optional[str], message: str, for_change: bool = False):
        """Says something at the satellite he asked at, through the brain. Never raises."""
        try:
            if for_change:
                self.brain._say_change_update(satellite, message, NEEDS_YOU in message or UPDATED_NEEDS_YOU in message)
            else:
                self.brain._say_update(satellite, message)
        except Exception:
            logger.exception("Couldn't say how the brain's update went")

    def _read(self, name: str) -> Optional[str]:
        """A small file in the update folder, stripped, or None if it isn't there or can't be read."""
        try:
            with open(self._path(name)) as file:
                return file.read().strip() or None
        except OSError:
            return None

    def _remove(self, name: str):
        """Removes a file from the update folder, if it is there."""
        try:
            os.remove(self._path(name))
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning(f"Couldn't remove update/{name}: {e}")
