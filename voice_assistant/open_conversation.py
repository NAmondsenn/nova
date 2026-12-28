"""
Open Conversation Module.

Whether an open conversation is on, where, and the facts that end it - see
docs/decisions/0039. In one Nova listens after
every reply, with no wake word or press, until he ends it or it ends itself. There is one
for the whole brain, as only one conversation is allowed at a time, and sessions, the
language model, Home Assistant's switch and the brain's own threads all ask it and tell
it, each on a thread of its own.

OpenConversation only keeps the facts and works out from them: it plays no sound, sends
nothing and writes nothing to disk, so what was said in a conversation is let go when it
ends, after the step given to it has had the whole of it. What each fact does - saying
"I'll leave it there.", the falling sound, closing the microphone - is for whoever calls
end() to do, so there is one place which decides a conversation is over and many which
carry it out.
"""

import logging
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# The most turns in a row Claude may judge not meant for Nova before the conversation ends.
# Each costs a request with the whole history, and a film playing to an empty room says
# nothing a quiet spell would catch, as these turns don't put it off.
NOT_FOR_ME_MOST = 3


class OpenConversation:
    """Whether a conversation is on, at which satellite, and what has been said in it."""

    def __init__(self, settings: Callable[[], Dict], now: Callable[[], float] = time.monotonic,
                 ended: Optional[Callable[[List[Dict], int], None]] = None,
                 changed: Optional[Callable[[], None]] = None,
                 answered: Optional[Callable[[List[Dict], int], None]] = None):
        """
        Args:
            settings: Returns the `conversation` section of the config as it is now. Read
                each time a value is needed, so a save on the settings page is used at once.
            now: The time, by time.monotonic() - given so tests can move it.
            ended: Called with the exchanges of a conversation as it ends and its number (see
                number_at) - the hook a plan is saved from. None means nothing is called.
            changed: Called, with no arguments, just after a conversation starts or ends - the
                hook which has the brain's quiet-others thread look again at once, not at its
                next round. None means nothing is called.
            answered: Called with a copy of the exchanges so far after each turn Nova
                answers and the conversation's number - the hook a plan is kept up to date
                from. None means nothing is called.
        """
        self._settings = settings
        self._now = now
        self._ended = ended
        self._changed = changed
        self._answered = answered
        # When the last conversation at each satellite ended, by `now` - see ended_at.
        self._ended_at: Dict[str, float] = {}
        # Sessions, the brain's threads and Home Assistant's switch all come here.
        self._lock = threading.Lock()
        # The number of the latest conversation started, counted from 1 - see number_at.
        self._number = 0
        self._reset(None)

    def _reset(self, satellite: Optional[str], by: Optional[object] = None):
        """Starts afresh at a satellite, or with none on (None), started by `by`. Call with the lock held."""
        self._satellite = satellite
        self._by = by
        self._exchanges: List[Dict] = []
        self._not_for_me = 0
        self._bigger = False
        # Counted from the start, so a conversation nobody speaks in still ends.
        self._last_answered = self._now()

    @property
    def satellite(self) -> Optional[str]:
        """The satellite a conversation is on at, or None if none is."""
        with self._lock:
            return self._satellite

    def ended_at(self, satellite: str) -> Optional[float]:
        """
        When the last conversation at a satellite ended, as `now` has it, or None if none
        has. The language model, which isn't told when one ends, counts the age of what was
        said in it from here. Kept for each satellite, as each one's language model notices
        an end only when it next uses its history, by when another satellite's may have ended.
        """
        with self._lock:
            return self._ended_at.get(satellite)

    @property
    def enabled(self) -> bool:
        """Whether conversations can be started at all, as `enabled` is set now."""
        return bool(self._settings().get("enabled", True))

    @property
    def switch_itself(self) -> bool:
        """Whether Claude may move the conversation up to the bigger model by itself, as `switch_itself` is set now."""
        return bool(self._settings().get("switch_itself", True))

    @property
    def bigger(self) -> bool:
        """Whether the conversation has moved up to the bigger model."""
        with self._lock:
            return self._bigger

    def move_up(self, satellite: Optional[str], number: Optional[int] = None) -> bool:
        """
        Moves the conversation up to the bigger model, if one is on at this satellite.

        Args:
            satellite: Where the turn which asks for it was heard. A turn still being answered when
                its conversation ended from another thread - and another began, at this satellite
                or another - must not leave the bigger model on for what follows.
            number: Which conversation that turn was heard in (see number_at), which tells it from
                another begun at the same satellite since. None for whichever is on there.

        Returns:
            Whether it was moved, False if none is on there, or it isn't that one.
        """
        return self._move(satellite, True, number)

    def move_down(self, satellite: Optional[str], number: Optional[int] = None) -> bool:
        """
        Moves the conversation back to the usual model, if one is on at this satellite.

        Args:
            satellite: Where the turn which asks for it was heard.
            number: Which conversation that turn was heard in, as for move_up.

        Returns:
            Whether it was moved, False if none is on there, or it isn't that one.
        """
        return self._move(satellite, False, number)

    def _move(self, satellite: Optional[str], bigger: bool, number: Optional[int] = None) -> bool:
        with self._lock:
            if satellite is None or self._satellite != satellite or self._another(number):
                return False
            self._bigger = bigger
            return True

    def _another(self, number: Optional[int]) -> bool:
        """
        Whether a turn heard in conversation `number` was heard in another than the one on now, so what it
        asks for isn't this one's - never for None, a turn which doesn't say. Call with the lock held.
        """
        return number is not None and number != self._number

    def on_at(self, satellite: Optional[str]) -> bool:
        """Whether a conversation is on at this satellite. False for None."""
        with self._lock:
            return satellite is not None and self._satellite == satellite

    def number_at(self, satellite: Optional[str]) -> Optional[int]:
        """
        Which conversation is on at this satellite: its number, which no other conversation
        since the brain started has had, and which the hooks are handed with its exchanges.
        Something asked for in one conversation is tied to it by this, so it can't fall to
        the next if this one ends first.

        Returns:
            The number, or None if none is on there (or for None).
        """
        with self._lock:
            if satellite is None or self._satellite != satellite:
                return None
            return self._number

    def start(self, satellite: str, by: Optional[object] = None) -> str:
        """
        Starts a conversation at a satellite, if none is on and they are allowed.

        Args:
            satellite: Where.
            by: Whatever started it - the ActionExecutor of the session whose turn asked - so a
                session let go of can tell one it started itself from a newer session's (see
                end). None for nothing in particular.

        Returns:
            "started", "already here" (one is on at this satellite), "elsewhere" (one is on
            at another) or "off" (`enabled` is false).
        """
        enabled = self._settings().get("enabled", True)
        with self._lock:
            if not enabled:
                return "off"
            if self._satellite is not None:
                return "already here" if self._satellite == satellite else "elsewhere"
            self._number += 1
            self._reset(satellite, by)
        self._tell_changed()
        return "started"

    def end(self, reason: str, satellite: Optional[str] = None, by: Optional[object] = None,
            number: Optional[int] = None) -> bool:
        """
        Ends the conversation, handing what was said in it to the `ended` step.

        Args:
            reason: Why: "said", "switch", "idle", "not for nova", "muted", "gone",
                "music" (the user played some on his phone), "pressed" (a press on his
                headphones, on a walk) or "failed" (a turn went wrong).
            satellite: Where it is to be ended. If given and the conversation is on
                elsewhere, it is left be - a satellite going just as one starts at another
                can't end that one.
            by: If given, it is ended only if this started it (see start), so a session let
                go of ends only one it started itself.
            number: If given, it is ended only if it is this one (see number_at), so a turn
                which asks for the end of its own conversation never ends the next.

        Returns:
            False if none was on (there, if given, started by `by`, if given, and with this
            number, if given), when nothing is called.
        """
        cap = self._cap()
        with self._lock:
            if self._satellite is None or satellite not in (None, self._satellite) or self._another(number):
                return False
            if by is not None and self._by is not by:
                return False
            exchanges = self._exchanges[-cap:]
            number = self._number
            self._ended_at[self._satellite] = self._now()
            self._reset(None)
        # Before the step, which may take a while, so whatever waits on the change isn't held up by it.
        self._tell_changed()
        # Outside the lock, as the step may take a while or come back here.
        if self._ended is not None:
            try:
                self._ended(exchanges, number)
            except Exception as e:
                # What ends a conversation is its own business: a plan which couldn't be
                # saved must not leave the microphone open.
                logger.error(f"The step for a conversation which ended ({reason}) failed: {type(e).__name__}")
        return True

    def _tell_changed(self):
        """Calls `changed` if there is one. Outside the lock, as it may come back here."""
        if self._changed is not None:
            try:
                self._changed()
            except Exception as e:
                # A thread which couldn't be woken must not stop a conversation starting or ending.
                logger.error(f"The step for a conversation starting or ending failed: {type(e).__name__}")

    def answered(self, user: str, assistant: str, model: str, satellite: Optional[str] = None,
                 number: Optional[int] = None):
        """
        Notes a turn Nova answered, which puts off the quiet spell and ends the run of turns
        not meant for it. Does nothing if no conversation is on.

        Args:
            user: What he said.
            assistant: What Nova replied.
            model: The model which answered.
            satellite: Where the turn was heard. If given and the conversation is on
                elsewhere, the turn is from one which has ended, and is left out of this one.
            number: Which conversation the turn was heard in (see number_at). If given and
                another is on now, even at the same satellite, the turn is left out of it too.
        """
        cap = self._cap()
        with self._lock:
            if self._satellite is None or satellite not in (None, self._satellite) or self._another(number):
                return
            self._exchanges.append({"user": user, "assistant": assistant,
                                    "at": datetime.now().isoformat(timespec="seconds"), "model": model})
            # Past the cap the oldest go, as the history is sent with every turn.
            del self._exchanges[:-cap]
            self._not_for_me = 0
            self._last_answered = self._now()
            exchanges = list(self._exchanges)
            number = self._number
        # Outside the lock, as the step may take a while or come back here.
        if self._answered is not None:
            try:
                self._answered(exchanges, number)
            except Exception as e:
                # A plan which couldn't be kept up to date must not stop the turn.
                logger.error(f"The step for a conversation's turn failed: {type(e).__name__}")

    def not_for_nova(self, satellite: Optional[str] = None, number: Optional[int] = None) -> bool:
        """
        Notes a turn Claude judged not meant for Nova. It doesn't put off the quiet spell.

        Args:
            satellite: Where the turn was heard. If given and the conversation is on
                elsewhere, the turn is from one which has ended, and isn't counted.
            number: Which conversation the turn was heard in, as for answered: one of another
                than the one on now isn't counted either.

        Returns:
            True if it is the NOT_FOR_ME_MOST-th in a row, when the caller is to end the
            conversation. False if none is on.
        """
        with self._lock:
            if self._satellite is None or satellite not in (None, self._satellite) or self._another(number):
                return False
            self._not_for_me += 1
            return self._not_for_me >= NOT_FOR_ME_MOST

    def idle_in(self) -> float:
        """
        Returns:
            Seconds until the quiet spell since the last turn Nova answered ends the
            conversation - 0 or less if it is due, infinity if none is on.
        """
        minutes = self._settings().get("idle_minutes", 5)
        with self._lock:
            if self._satellite is None:
                return float("inf")
            return self._last_answered + minutes * 60 - self._now()

    def model(self, usual: str) -> str:
        """Returns the bigger model while a conversation is on and has moved up, else the usual one."""
        bigger_model = self._settings().get("bigger_model", "claude-sonnet-5-5")
        with self._lock:
            # Only in a conversation, so an ordinary request is never answered by the bigger model.
            return bigger_model if self._bigger and self._satellite is not None else usual

    def _cap(self) -> int:
        """Returns the most exchanges one conversation remembers."""
        return max(1, int(self._settings().get("history_exchanges", 100)))
