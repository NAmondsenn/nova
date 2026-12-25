"""
Plans Module.

Writes a plan note as a conversation goes and saves it to the vault at the end - see
docs/decisions/0042. Once a conversation is
marked, the note is written again after each turn Nova answers, and at the end it is
committed and pushed; a push that fails is tried again every 10 minutes, and what was left
when the brain went down is pushed when it starts.

One writer thread, named "plans", does all of it: every write-up, every file written and
every Vault call. The hooks and mark() only set state under the lock and wake it, so no turn
and no end of a conversation waits for a write or for git. A rewrite asked for while one runs
waits, and several waiting collapse into one with the newest exchanges.
"""

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Dict, List, Optional, Set, Tuple

from voice_assistant import plan_notes
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.plan_notes import PlanEntry
from voice_assistant.vault import Vault

logger = logging.getLogger(__name__)

# How often, in seconds, failed saves are tried again and the clone is pulled.
RETRY_EVERY = 600

# The longest the writer sleeps between looks at the clock, in seconds.
LOOK_EVERY = 60

# The longest stop() waits for the writer's current step, in seconds.
STOP_WAIT = 5

# Told when a marked conversation ends with no note ever written.
NOT_WRITTEN = "I couldn't write up the plan from that conversation, so nothing was saved."


@dataclass
class _Plan:
    """A plan being written: marked, and not yet saved at the end."""

    satellite: str
    # The newest exchanges handed in, and those the file was last written from.
    exchanges: List[Dict] = field(default_factory=list)
    written: Optional[List[Dict]] = None
    name: Optional[str] = None
    folder: Optional[str] = None
    title: str = ""
    # The title which the file name was made from: the first, until the plan has ended.
    named_from: str = ""
    note: Optional[str] = None
    first: Optional[datetime] = None
    ended: bool = False
    # Whether there's work for the writer: newer exchanges, or the end.
    dirty: bool = False


@dataclass
class _Saving:
    """A plan file to be got into the vault: one whose save failed, or a leftover."""

    name: str
    title: str
    # Whether it's in the holding folder rather than the clone.
    waiting: bool
    day: Optional[date] = None
    named_from: str = ""
    # Already committed, in a commit origin lacks: only pushed.
    committed: bool = False
    told: Set[str] = field(default_factory=set)


def _newness(exchanges: List[Dict]) -> Tuple[str, int]:
    """How new a snapshot of the exchanges is: its last turn's time, then its length."""
    return (str(exchanges[-1].get("at", "")) if exchanges else "", len(exchanges))


class Plans:
    """The plan in progress, and the thread which writes it and saves it to the vault."""

    def __init__(self, vault: Vault, waiting: str,
                 write_up: Callable[[List[Dict], Optional[str]], Optional[Tuple[str, str]]],
                 settings: Callable[[], Dict], tell: Callable[[str], None],
                 now: Callable[[], datetime] = datetime.now,
                 clock: Callable[[], float] = time.monotonic):
        """
        Args:
            vault: The brain's clone of the vault.
            waiting: The holding folder for plans written while the clone can't be had.
            write_up: Gives the title and body of a note from the exchanges and the note as
                it stands, or None if it couldn't.
            settings: Gives the plans section of the settings ("enabled").
            tell: Sends a message to his phone.
            now: The time, when an exchange has none.
            clock: Seconds, for when to try again.
        """
        self._vault = vault
        self._waiting = waiting
        self._write_up = write_up
        self._settings = settings
        self._tell = tell
        self._now = now
        self._clock = clock
        self._cond = threading.Condition()
        # The plans marked and not yet ended, by their conversation's number (see
        # OpenConversation.number_at): only that conversation's turns go into each.
        self._marked: Dict[int, _Plan] = {}
        # The highest number of a conversation which has ended, marked or not.
        self._ended_through = 0
        # Plans with work left, oldest first, so one which ended is finished before the next.
        self._plans: List[_Plan] = []
        self._retry: List[_Saving] = []
        self._next_tick = 0.0
        self._recovered = False
        self._busy = False
        self._stopping = False
        self._thread: Optional[threading.Thread] = None
        # Whether a writer thread is running its loop, set and cleared under the lock.
        self._running = False
        self._logged_error = ""
        # Whether the last try at bringing the clone up to date failed, for the plans page. The
        # vault's own last_error can't say: it is kept once the vault is reached again.
        self._fetch_failed = False

    @property
    def ready(self) -> bool:
        """Whether plans are turned on and the vault is set up."""
        return bool(self._settings().get("enabled")) and self._vault.set_up

    @property
    def set_up(self) -> bool:
        """Whether the vault is set up, whether or not plans are turned on - so what's missing can be said."""
        return self._vault.set_up

    @property
    def read_out(self) -> int:
        """How many of the latest plans are read out when he asks what plans he has."""
        return int(self._settings().get("read_out", 3))

    def mark(self, satellite: str, conversation: int) -> str:
        """
        Marks a conversation as one to write up; the write follows its next turn.

        Args:
            satellite: Where it was asked for.
            conversation: Its number, as OpenConversation.number_at gave it when it was asked for.

        Returns:
            "started", "already" if it is being written, "off" if plans aren't ready, or
            "over" if that conversation has ended since, when nothing is marked.
        """
        if not self.ready:
            return "off"
        with self._cond:
            # Its end was handed in already, so no hook will ever finish it.
            if conversation <= self._ended_through:
                return "over"
            if conversation in self._marked:
                return "already"
            plan = _Plan(satellite)
            self._marked[conversation] = plan
            self._plans.append(plan)
        logger.info(f"Plan started at {satellite}")
        return "started"

    def writing(self, conversation: int) -> bool:
        """Whether this conversation is marked and not yet handed in as ended."""
        with self._cond:
            return conversation in self._marked

    def answered(self, exchanges: List[Dict], conversation: int) -> None:
        """
        The hook for each turn Nova answered: hands the exchanges so far to the writer.

        Args:
            exchanges: Every exchange of the conversation so far, oldest first.
            conversation: Its number; the turns of one not marked are left be.
        """
        with self._cond:
            plan = self._marked.get(conversation)
            if plan is None or not exchanges:
                return
            self._take(plan, exchanges)

    def ended(self, exchanges: List[Dict], conversation: int) -> None:
        """
        The hook for the end of a conversation: hands its last exchanges to the writer to
        finish and save. Does nothing else if it wasn't marked.

        Args:
            exchanges: Every exchange of the conversation, oldest first.
            conversation: Its number, after which a mark for it is refused.
        """
        with self._cond:
            self._ended_through = max(self._ended_through, conversation)
            plan = self._marked.pop(conversation, None)
            if plan is None:
                return
            plan.ended = True
            self._take(plan, exchanges or [])
            plan.dirty = True
            self._cond.notify_all()

    def _take(self, plan: _Plan, exchanges: List[Dict]) -> None:
        """Keeps the exchanges if newer than the plan's, and wakes the writer. Under the lock."""
        if exchanges and _newness(exchanges) > _newness(plan.exchanges):
            plan.exchanges = list(exchanges)
            plan.dirty = True
            self._cond.notify_all()

    def start(self) -> None:
        """Starts the writer thread, which first saves what was left from before."""
        with self._cond:
            self._stopping = False
            if self._running:
                # A writer a stop() didn't wait out is still there: it carries on, as the only one.
                self._cond.notify_all()
                return
            self._running = True
            self._next_tick = self._clock() + RETRY_EVERY
            self._thread = threading.Thread(target=self._run, name="plans", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stops the writer thread once its current step is done."""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=STOP_WAIT)

    def latest(self, count: int) -> List[PlanEntry]:
        """The newest plans, in the vault or waiting to reach it."""
        return plan_notes.list_plans(self.folders())[:count]

    def folders(self) -> List[str]:
        """The folders plans are in: the clone's plans folder and the holding folder."""
        return [self._vault.plans_folder, self._waiting]

    def status(self) -> Dict:
        """
        How saving is going, for the settings page.

        Returns:
            "set_up", "enabled" (whether writing plans up is switched on), "fetch_failed" (whether
            the clone couldn't be brought up to date at the last try, so the plans in it may be
            old), "last_ok" (iso time or None), "last_error" and "waiting": the names of plans not
            yet in the vault.
        """
        last_ok = self._vault.last_ok
        with self._cond:
            names = {saving.name for saving in self._retry}
        try:
            names.update(name for name in os.listdir(self._waiting) if name.endswith(".md"))
        except OSError:
            pass
        set_up = self._vault.set_up
        return {"set_up": set_up, "enabled": bool(self._settings().get("enabled")),
                "fetch_failed": set_up and self._fetch_failed,
                "last_ok": last_ok.isoformat() if last_ok else None,
                "last_error": self._vault.last_error, "waiting": sorted(names)}

    def wait_idle(self, timeout: float) -> bool:
        """
        Waits until the writer has nothing to do now. For tests, which move the clock by hand.

        Args:
            timeout: The most seconds to wait.

        Returns:
            Whether it went idle in time.
        """
        until = time.monotonic() + timeout
        with self._cond:
            # Wakes the writer to look at the clock, which may have been moved.
            self._cond.notify_all()
            while not self._idle():
                left = until - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
            return True

    def _idle(self) -> bool:
        """Whether there's nothing for the writer to do now. Under the lock."""
        return not self._busy and not self._due()

    def _due(self) -> bool:
        """Whether there's work for the writer now. Under the lock."""
        return any(plan.dirty for plan in self._plans) or self._clock() >= self._next_tick \
            or (not self._recovered and self._vault.set_up)

    def _run(self) -> None:
        """The writer thread: one job at a time, never dying."""
        while True:
            try:
                with self._cond:
                    while not self._stopping and not self._due():
                        self._cond.wait(min(LOOK_EVERY, max(0.0, self._next_tick - self._clock())))
                    if self._stopping:
                        self._running = False
                        return
                    self._busy = True
                    plan = next((plan for plan in self._plans if plan.dirty), None)
                    recover = plan is None and not self._recovered and self._vault.set_up
                    if recover:
                        self._recovered = True
                    tick = plan is None and not recover
                    if tick:
                        self._next_tick = self._clock() + RETRY_EVERY
                        quiet = not self._marked and not self._plans
                if plan is not None:
                    self._work(plan)
                elif recover:
                    self._recover()
                elif tick:
                    self._try_again()
                    if quiet:
                        self._pull()
            except Exception as e:
                logger.error(f"Plans writer step failed: {type(e).__name__}")
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def _work(self, plan: _Plan) -> None:
        """Writes a plan from its newest exchanges, and if it has ended, saves it."""
        with self._cond:
            exchanges = plan.exchanges
            ended = plan.ended
            plan.dirty = False
        try:
            if exchanges and exchanges != plan.written:
                try:
                    self._rewrite(plan, exchanges)
                except Exception as e:
                    # An ended plan is still saved from the last good note.
                    logger.error(f"Plan rewrite failed: {type(e).__name__}")
            if ended:
                self._finish(plan)
        finally:
            if ended:
                with self._cond:
                    if plan in self._plans:
                        self._plans.remove(plan)

    def _rewrite(self, plan: _Plan, exchanges: List[Dict]) -> None:
        """Writes the note again from the exchanges; a failed write-up leaves the file be."""
        try:
            result = self._write_up(exchanges, plan.note)
        except Exception as e:
            logger.error(f"Plan write-up failed: {type(e).__name__}")
            result = None
        if result is None:
            logger.warning(f"Plan not rewritten this time: {plan.name or 'not yet named'}")
            return
        title, body = result
        if plan.first is None:
            plan.first = self._at(exchanges[0])
        name, folder = plan.name, plan.folder
        if name is None:
            reached = self._fetch()
            folder = self._vault.plans_folder if reached else self._waiting
            name = plan_notes.free_name(self.folders(), plan.first.date(), title)
        text = plan_notes.render(title, body, plan.first.date(), plan.first,
                                 self._at(exchanges[-1]))
        try:
            os.makedirs(folder, exist_ok=True)
            self._put(folder, name, text)
        except OSError as e:
            logger.error(f"Plan couldn't be written: {name} ({type(e).__name__})")
            return
        # Named only once a file is there, so a failed first write leaves nothing to save.
        if plan.name is None:
            plan.name, plan.folder, plan.named_from = name, folder, title
        plan.note = text
        plan.title = " ".join(title.split())
        plan.written = exchanges
        # A plan's name is made from what the conversation was about, so it goes with what's said.
        logger.info(f"Plan written: {plan.name}", extra=TRANSCRIPT)

    def _finish(self, plan: _Plan) -> None:
        """Gets a plan which has ended into the vault, or onto the list to try again."""
        if plan.name is None or not os.path.isfile(os.path.join(plan.folder, plan.name)):
            logger.warning(f"Plan ended with no note on disk: {plan.name or 'never named'}")
            if plan.exchanges:
                self._say(NOT_WRITTEN)
            return
        self._rename(plan)
        saving = _Saving(plan.name, plan.title, plan.folder == self._waiting,
                         plan.first.date() if plan.first else None, plan.named_from)
        if not self._save(saving):
            self._failed(saving)
        # A plan ending is a good time to try the others too.
        self._try_again(but=saving)

    def _rename(self, plan: _Plan) -> None:
        """
        Names an ended plan's file after its last title, before it is ever committed. The first may come from only
        "I want to make a plan", with nothing yet of what it is about.
        """
        if plan_notes.slug(plan.title) == plan_notes.slug(plan.named_from):
            return
        name = plan_notes.free_name(self.folders(), plan.first.date(), plan.title)
        try:
            os.replace(os.path.join(plan.folder, plan.name), os.path.join(plan.folder, name))
        except OSError as e:
            logger.warning(f"Plan kept its first name: {plan.name} ({type(e).__name__})")
            return
        plan.name, plan.named_from = name, plan.title

    def _save(self, saving: _Saving) -> bool:
        """Moves a waiting plan into the clone if it can, then commits and pushes it."""
        try:
            if saving.committed:
                ok = self._vault.push()
            else:
                if saving.waiting and not self._move_in(saving):
                    return False
                ok = self._vault.save(saving.name, f"Add plan: {saving.title}")
                # The file may have moved to another name over a conflict.
                saving.name = self._vault.last_name or saving.name
        except Exception as e:
            # Kept to try again, whatever went wrong.
            logger.error(f"Plan save failed: {saving.name} ({type(e).__name__})")
            return False
        if ok:
            logger.info(f"Plan saved to the vault: {saving.name}", extra=TRANSCRIPT)
            self._logged_error = ""
            # A save pulls before it pushes, so the clone is up to date.
            self._fetch_failed = False
        else:
            self._log_failure(saving.name)
        return ok

    def _move_in(self, saving: _Saving) -> bool:
        """Moves a plan from the holding folder into the clone, under a free name."""
        if not os.path.isfile(os.path.join(self._waiting, saving.name)):
            logger.warning(f"Plan to move in is gone: {saving.name}")
            return False
        if not self._vault.ensure_clone():
            self._log_failure(saving.name)
            return False
        self._vault.pull()
        folder = self._vault.plans_folder
        os.makedirs(folder, exist_ok=True)
        name = saving.name
        if os.path.exists(os.path.join(folder, name)):
            name = self._free_name(saving)
        os.replace(os.path.join(self._waiting, saving.name), os.path.join(folder, name))
        logger.info(f"Plan moved into the vault copy: {saving.name} as {name}", extra=TRANSCRIPT)
        saving.name = name
        saving.waiting = False
        return True

    def _free_name(self, saving: _Saving) -> str:
        """A free name in the clone, from the plan's day and the title it was named from."""
        day, title = saving.day, saving.named_from
        stem = saving.name[:-len(".md")]
        if day is None:
            try:
                day = date.fromisoformat(stem[:10])
            except ValueError:
                day = self._now().date()
        if not title:
            title = stem[11:] if stem[:10] == day.isoformat() else stem
        return plan_notes.free_name([self._vault.plans_folder], day, title)

    def _failed(self, saving: _Saving) -> None:
        """Puts a plan on the list to try again, telling him the first time."""
        with self._cond:
            if saving not in self._retry:
                self._retry.append(saving)
        # An old error would mislead once the vault isn't set up, and none says nothing.
        reason = self._vault.last_error if self._vault.set_up else ""
        reason = reason or "the vault isn't set up"
        self._once(saving, "failed", f"Plan '{saving.title}' is saved on Nova but not in the "
                                     f"vault yet: {reason}. Nova will keep trying.")

    def _try_again(self, but: Optional[_Saving] = None) -> None:
        """Tries every plan on the list again (but one just tried), telling him of each that lands."""
        with self._cond:
            waiting = [saving for saving in self._retry if saving is not but]
        for saving in waiting:
            if not saving.committed and not os.path.isfile(self._path(saving)):
                # Gone from under it: nothing left to save, so it's dropped, not retried for ever.
                logger.warning(f"Plan to save is gone: {saving.name}")
                with self._cond:
                    self._retry.remove(saving)
                self._once(saving, "gone", f"Plan '{saving.title}' couldn't be sent to the "
                                           "vault: its file has gone.")
                continue
            if not self._save(saving):
                continue
            with self._cond:
                self._retry.remove(saving)
            self._once(saving, "landed", f"Plan '{saving.title}' is in the vault now.")

    def _path(self, saving: _Saving) -> str:
        """Where a plan to be saved is on disk."""
        folder = self._waiting if saving.waiting else self._vault.plans_folder
        return os.path.join(folder, saving.name)

    def _recover(self) -> None:
        """Saves what was left from before: plans waiting, files never committed, commits never pushed."""
        busy = self._busy_names()
        found: List[_Saving] = []
        for entry in plan_notes.list_plans([self._waiting]):
            if entry.name not in busy:
                found.append(_Saving(entry.name, entry.title, True))
        if found:
            self._vault.ensure_clone()
        titles = {entry.name: entry.title
                  for entry in plan_notes.list_plans([self._vault.plans_folder])}
        for name in self._vault.leftovers():
            if name not in busy:
                found.append(_Saving(name, titles.get(name, name[:-len(".md")]), False))
        for name in self._vault.ahead_names():
            if name not in busy and name not in {saving.name for saving in found}:
                found.append(_Saving(name, titles.get(name, name[:-len(".md")]), False,
                                     committed=True))
        if found:
            logger.info(f"Plans left from before: {len(found)}")
        for saving in found:
            if self._save(saving):
                self._once(saving, "late", f"Plan '{saving.title}' reached the vault late "
                                           "(Nova was down).")
            else:
                self._failed(saving)

    def _pull(self) -> None:
        """Brings the clone up to date while no plan is being written."""
        if not self._vault.set_up:
            return
        # Made here too, not only at the first plan, so the page lists his plans from the start.
        if not self._fetch():
            self._log_failure("the vault copy")

    def _fetch(self) -> bool:
        """Makes the clone if it isn't there and brings it up to date, keeping whether that worked."""
        reached = self._vault.ensure_clone() and self._vault.pull()
        self._fetch_failed = not reached
        return reached

    def _busy_names(self) -> Set[str]:
        """The files of plans still being written or already on the list, which aren't leftovers."""
        with self._cond:
            return {plan.name for plan in self._plans if plan.name} \
                | {saving.name for saving in self._retry}

    def _once(self, saving: _Saving, kind: str, message: str) -> None:
        """Tells him a message about a plan, if that kind wasn't told about it already."""
        if kind in saving.told:
            return
        saving.told.add(kind)
        self._say(message)

    def _say(self, message: str) -> None:
        """Sends a message to his phone; a failure is only logged."""
        try:
            self._tell(message)
        except Exception as e:
            logger.error(f"Couldn't tell of a plan: {type(e).__name__}")

    def _log_failure(self, what: str) -> None:
        """Logs a failure to reach the vault only when the reason changes."""
        error = self._vault.last_error
        if error != self._logged_error:
            self._logged_error = error
            logger.warning(f"Vault not reached for {what}: {error}")

    def _at(self, exchange: Dict) -> datetime:
        """When an exchange was, or now if it doesn't say."""
        try:
            return datetime.fromisoformat(str(exchange.get("at")))
        except ValueError:
            return self._now()

    @staticmethod
    def _put(folder: str, name: str, text: str) -> None:
        """Writes a file whole: to a temporary name, then into place."""
        path = os.path.join(folder, name)
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(temporary, path)
