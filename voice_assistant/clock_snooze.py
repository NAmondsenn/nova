"""
Clock Snooze
Snoozing: what is ringing, or was stopped a moment ago, set to ring again in a while.

This is part of the Clock (see clock.py), which keeps the lock, the timers and alarms
and the saved files. A snoozed one is an ordinary timer or alarm with an id of its own and
"snoozed" set, so it is saved, copied to its satellite and rung as any other is - see
docs/decisions/0056.
"""

import logging
import time
from datetime import datetime
from typing import Any, Dict, List

from voice_assistant.clock_ringing import Where
from voice_assistant.clock_words import format_duration

# So every line logged here keeps the name it had when this code was in clock.py.
logger = logging.getLogger("voice_assistant.clock")

# How long a snooze lasts when neither the user nor timers.snooze_minutes says, in minutes.
SNOOZE_MINUTES = 10
# The longest one asked for by its length may last, in minutes: a day.
LONGEST_SNOOZE = 1440
# How long after something was stopped "snooze" is still taken as about it, in seconds.
JUST_STOPPED = 120


class Snoozing:
    """Part of Clock, which uses the lock and the stores clock.py sets up: snoozing, and cancelling a snooze."""

    @property
    def snooze_minutes(self) -> int:
        """How long a snooze lasts, as timers.snooze_minutes is now - it can be changed as Nova runs."""
        settings = self._config.section("timers") if self._config else {}
        return int(settings.get("snooze_minutes") or SNOOZE_MINUTES)

    def can_snooze(self, satellite: Where = None) -> bool:
        """
        Whether there is anything to snooze: ringing on this satellite, or on any of a list of
        them, or None for anywhere - or stopped there no more than JUST_STOPPED ago.
        """
        with self._lock:
            return bool(self._to_snooze(satellite))

    def snooze(self, minutes: Any = None, satellite: Where = None) -> Dict:
        """
        Stops what's ringing, to ring again in a while on the satellite it rang on - or, with
        nothing ringing, sets what was just stopped to, or moves what was just snoozed. A
        repeating alarm's own next occurrence was set when this one went off, and is left alone.

        Args:
            minutes: How long for, or None for as long as the setting says.
            satellite: Only what rings on this satellite, or on any of a list of them, or None
                for anywhere - see dismiss.

        Returns:
            Dict with 'success' and a spoken 'message'.
        """
        try:
            minutes = self.snooze_minutes if minutes is None else int(minutes)
        except (TypeError, ValueError, OverflowError):
            return {"success": False, "message": "I didn't catch how long to snooze it for."}
        if not 1 <= minutes <= LONGEST_SNOOZE:
            return {"success": False, "message": "I can snooze for anything from a minute to a day."}

        with self._changing():
            snoozed = self._to_snooze(satellite)
            if not snoozed:
                return {"success": False, "message": "There's nothing to snooze."}
            self._ringing = [entry for entry in self._ringing if not any(entry["timer"] is item for item in snoozed)]
            self._just_stopped = [(item, at) for item, at in self._just_stopped
                                  if not any(item is other for other in snoozed)]
            now = time.time()
            for item in snoozed:
                again = self._ring_again(item, now + minutes * 60)
                # Said again straight after, with a length misheard the first time, it's about this one.
                self._just_stopped.append((again, now))
            # The alarms first: a brain lost between the two then finds one both snoozed and ringing,
            # and says it once too often, rather than in neither file.
            if any("hour" in item for item in snoozed):
                self._save_alarms()
            self._save()

        logger.info(f"Snoozed {len(snoozed)} for {minutes} minute(s)")
        return {"success": True, "message": f"Snoozed for {format_duration(minutes * 60)}."}

    def cancel_snooze(self) -> Dict:
        """
        Lets go of everything snoozed, wherever it would ring, and whatever of it is ringing again.

        Returns:
            Dict with 'success' and a spoken 'message'.
        """
        with self._changing():
            timers = [id for id, timer in self._timers.items() if timer.get("snoozed")]
            alarms = [id for id, alarm in self._alarms.items() if alarm.get("snoozed")]
            ringing = [entry for entry in self._ringing if entry["timer"].get("snoozed")]
            count = len(timers) + len(alarms) + len(ringing)
            if not count:
                return {"success": False, "message": "Nothing's snoozed."}
            for id in timers:
                del self._timers[id]
            for id in alarms:
                del self._alarms[id]
            self._ringing = [entry for entry in self._ringing if not any(entry is gone for gone in ringing)]
            if alarms:
                self._save_alarms()
            if timers or ringing:
                self._save()

        logger.info(f"Cancelled {count} snooze(s)")
        return {"success": True, "message": "Snooze cancelled." if count == 1 else f"All {count} snoozes cancelled."}

    def _to_snooze(self, satellite: Where) -> List[Dict]:
        """What "snooze" is about on a satellite: what rings there, or else what was last stopped or snoozed there, if
        it was just now. Called with the lock held."""
        ringing = [entry["timer"] for entry in self._ringing if self._rings_on(entry, satellite)]
        if ringing:
            return ringing
        since = time.time() - JUST_STOPPED
        stopped = [(item, at) for item, at in self._just_stopped
                   if at >= since and self._heard_on(item["satellite"], satellite)]
        # Those stopped together have the same time.
        last = max((at for _, at in stopped), default=None)
        return [item for item, at in stopped if at == last]

    def _note_stopped(self, entries: List[Dict]):
        """Keeps ringing entries which were just stopped, for "snooze" said a moment later. Called with the lock held."""
        now = time.time()
        self._just_stopped = ([(item, at) for item, at in self._just_stopped if at >= now - JUST_STOPPED]
                              + [(entry["timer"], now) for entry in entries])

    def _ring_again(self, item: Dict, due_at: float) -> Dict:
        """
        Sets a timer, reminder or alarm which rang to do so again, under an id of its own, so nothing a satellite
        says of the ring which was stopped can be taken for it. One snoozed already, and still to ring, is moved.
        Called with the lock held.

        Returns:
            The one which will ring.
        """
        if item.get("snoozed"):
            store = self._alarms if "hour" in item else self._timers
            if store.get(item["id"]) is item:
                del store[item["id"]]
        if "hour" not in item:
            # As it was: a reminder says its label again, and a timer how long it was first set for.
            timer = {**{key: value for key, value in item.items()
                        if key not in ("missed_at", "passed_on", "snoozed_from")},
                     "id": self._next_id, "due_at": due_at, "snoozed": True}
            self._timers[self._next_id] = timer
            self._next_id += 1
            return timer
        # Named by the time it will ring at, as any alarm is.
        due = datetime.fromtimestamp(due_at)
        alarm = {"id": self._next_alarm_id, "hour": due.hour, "minute": due.minute, "repeat": None, "due_at": due_at,
                 "satellite": item["satellite"], "snoozed": True}
        # The repeating alarm this was, however often it's snoozed, for cancelling that as this rings.
        repeating = item["id"] if item["repeat"] else item.get("snooze_of")
        if repeating:
            alarm["snooze_of"] = repeating
        self._alarms[self._next_alarm_id] = alarm
        self._next_alarm_id += 1
        return alarm
