"""
Journeys Module
How long a journey takes, and when to leave for it - "what time do I leave for work?" and
"how long's the drive to my gran's?" - see docs/decisions/0025, and 0058 for those asked at a phone.

Everything about a journey comes from Home Assistant: its zones are the places Nova knows by
name, its Google Maps Travel Time integration works out the time (see HomeAssistant.journey),
and Google's own calendars, which Nova already reads, say when the user needs to be somewhere -
an activity's next event starts when its calendar says. Nova asks Google through Home
Assistant and never directly, and counts each ask by calendar month so that a month's free
requests are never passed.

A place is found among Home Assistant's zones by the zone's name, or by the calendar's word for the activity
the zone is named as ("shift" for a Work zone). A place which only a zone could be - "my gran's", or a word for
one of the calendar's activities - and which no zone is, is refused rather than sent to Google, and so is an
entity's id said as a place: a zone is only ever found by its name.

A journey starts from the place the user names, found in the same way, else from home, or from the user on a
satellite which travels with them: a phone and a Mac, unless that is switched off for one. A phone is
asked where it is, and else the user is where Home Assistant has them. A start which was named is said back
with the answer.

A place said by name which Google finds no way to may have been written down wrong by speech to text. Claude is asked
which place was meant, and Google once more by that name, which the answer then goes by.

Nova never keeps or logs a position. A place is a zone's entity id and name, or the
words the user said, and the user's own place is their person's entity id, which Home
Assistant turns into a position itself. Where a phone says it is goes into the one question to Google and
nowhere else of Nova's: not into an Action, a reminder, a file or a log line. Home Assistant, which asks that question,
keeps it with the action for as long as its recorder keeps events. A journey's answer holds a time and a
distance, so nothing here can leak one - though one from the user's own place says how far they are from
somewhere, so it is private, kept from Claude as where their phone is. The place isn't put in a
log line either: only the kind of error.

At a phone the way there can be opened as well, in Waze or Google Maps: offered after the time it takes, or
done at once if that is what was asked. Never at anything else, and never unless the user asked it aloud there.

Its answers are {"success", "message"} dicts like pc.py's, with an "ask_first" Action for
"Want a reminder?", which only a yes said next runs. Public transport gets a journey time and
nothing more: Google doesn't say which one to catch, so no time to leave can be told from it.

Its settings are the journeys: section of config.yaml, read at each use through the settings
function it's given, a missing or unusable one being its default.

JourneyWatcher is the thread which looks at the traffic while a "Leave for ..." reminder waits,
moves the reminder when the time to leave changes, and says so.
"""

import logging
import math
import re
import threading
import time as clock_time
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Collection, Dict, List, Optional, Tuple

import requests

from voice_assistant.actions import LEFT_IT, Action
from voice_assistant.batteries import HOME_FAILURES
from voice_assistant.choices import ChoiceStore
from voice_assistant.clock_words import format_duration, spoken_clock_time
from voice_assistant.config import CHOICES, limit_problem
from voice_assistant.google_calendar import READ_FAILURES, SignInNeeded, _as_said, _sign_in_said
from voice_assistant.home_assistant import ANY_ENTITY, HomeAssistant, NoJourneys, NotAllowed, journey_place
from voice_assistant.protocol import JOURNEY_APPS

# Logger setup
logger = logging.getLogger(__name__)

# What journeys.json holds, by key: the month the count is of, the asks of Google made in it, the
# watched reminders (see the watcher), the satellites which travel with the user and those which don't, as
# each was switched on the settings page - one in neither never was - and the day each hint was last said on.
JOURNEY_DEFAULTS: Dict[str, Any] = {"month": "", "requests": 0, "watches": {}, "travelling": [], "staying": [],
                                    "hinted": {}}

# Config.yaml's journeys: section, as a setting falls back to it.
SETTING_DEFAULTS: Dict[str, Any] = {
    "buffer_minutes": 10, "reminder_minutes": 5, "check_every_minutes": 5, "watch_minutes": 45,
    "change_minutes": 5, "heavy_minutes": 5, "heavy_percent": 20, "monthly_requests": 3000,
    "distance_unit": "miles"}

# Each way of travelling Nova says, and Home Assistant's word for it.
HOME_MODES = {"driving": "driving", "walking": "walking", "cycling": "bicycling", "transit": "transit"}
# What each is called in "The drive to Work is...".
NOUNS = {"driving": "drive", "walking": "walk", "cycling": "cycle"}
# How a time is said to be worked out, where it isn't a drive - on a walk nobody need have said so.
BY = {"walking": " on foot", "cycling": " by bike", "transit": " by public transport"}
# What a unit is called, in the singular and the plural, and how many metres it is.
UNITS = {"miles": ("mile", "miles", 1609.344), "km": ("km", "km", 1000)}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# A time to leave this near, or past, is a time to go, not one to set a reminder for.
LEAVE_NOW = timedelta(minutes=2)
# How far ahead an activity's next event may be found.
LOOK_AHEAD = timedelta(hours=24)
# Seconds between the watcher's passes over the reminders it watches. Each reminder is looked at for the traffic
# only as often as check_every_minutes says: this is only how soon after that one is noticed to be due.
PASS_EVERY = 60
# The soonest a moved reminder may ring, from the look which moved it.
MOVE_AT_LEAST = 60
# How long the user must still be away, after the first reading which had him gone, before he is taken to have left:
# a pass on. A tracker which flaps for a minute - a router's while the phone sleeps - would otherwise drop a
# reminder he asked for, without a word.
AWAY_FOR = PASS_EVERY

# "From here", as _zone_key leaves it, which names no place: where the satellite's journeys start anyway.
HERE = ("here", "where i am", "current location")
# What the user calls their own home, as _as_said leaves it, whose zone is Home Assistant's own - "home" too, as
# that zone has the name the house was given in Home Assistant's settings, which needn't be "Home".
OWN_HOME = ("home", "my home", "my house", "my place", "my flat", "our home", "our house", "our place", "our flat",
            "the house", "mine", "ours")

WHERE_TO = "Where to?"
WHERE_FROM = "Where from?"
NOT_CAUGHT_WHERE = "I didn't catch where to."
NOT_CAUGHT_FROM = "I didn't catch where from."
SAME_PLACE = "That starts and ends at the same place."
ALREADY_THERE = "You're already there."
NO_DAY = "I didn't catch which day."
NEEDS_GOOGLE_MAPS = "Journeys need Google Maps Travel Time, which isn't set up in Home Assistant."
OVER_CAP = "I've asked Google for all the journeys I'm allowed this month."
NO_JOURNEY_TIME = "I couldn't get a journey time."
WHERE_ARE_YOU = "I can't tell where you are right now."
NO_CALENDAR = "I can't read your calendar right now."
NO_TIME = "I didn't catch what time you need to be there."
TIME_GONE = "That time's already gone."
NO_TRANSIT_TIME = " I can't say which one to catch, so I can't give a time to leave."
WHEN_THERE = " When do you need to be there?"
OFFER = " Want a reminder?"
# A place Home Assistant has the user at which is older than this is said to be, at their phone.
OLD_PLACE = 15 * 60
# What a reminder's origin is, in place of where the phone was: that is never kept.
FROM_THE_PHONE = "here"
SO_LEAVE_NOW = "so you need to leave now."
# What each map app is called, and what's said of opening one.
APP_NAMES = {"waze": "Waze", "maps": "Maps"}
COULDNT_OPEN = "I couldn't open it on your phone."
OPENING_IT = "Okay, I'll open it."
IN_NOTIFICATIONS = "It's in your notifications."
# What the user could allow on his phone, each said once a day at most.
ALLOW_LOCATION = "Allow location in the Nova app and I can work it out from where you are."
ALLOW_ON_TOP = "Allow Nova to appear on top and I can open it for you."
# What Claude's history has in place of a journey worked out from where the user is - see told_claude -
# of one refused once it was known to be from there, and of the reminder to leave for one.
FROM_WHERE_YOU_ARE = "I said how long the journey takes from where you are."
NOT_WORKED_OUT = "I couldn't work that journey out."
LEAVE_REMINDER_SET = "I set the reminder to leave."


class OverCap(Exception):
    """Nova has asked Google as many times as the month's setting allows."""


# What look raises when a journey can't be had.
LOOK_FAILURES = (OverCap, NoJourneys, NotAllowed, ValueError, requests.RequestException)


class _Refused(Exception):
    """Carries the answer to give instead of a journey, from wherever it's found out it can't be."""

    def __init__(self, message: str, success: bool = False):
        super().__init__(message)
        self.answer = {"success": success, "message": message}


def setting(settings: Callable[[], Dict], name: str) -> Any:
    """
    One of the journeys: settings, as it is now.

    Args:
        settings: Gives the section as it stands, e.g. lambda: config.section("journeys").
        name: The setting, e.g. "buffer_minutes".

    Returns:
        What it is, or its default if the section can't be read, or it's missing or isn't
        something config.yaml and the settings page would have kept.
    """
    default = SETTING_DEFAULTS[name]
    try:
        value = (settings() or {}).get(name)
    except (KeyError, TypeError, AttributeError):
        return default
    if value is None:
        return default
    choices = CHOICES.get(("journeys", name))
    if choices:
        return str(value).lower() if str(value).lower() in choices else default
    if limit_problem("journeys", name, value):
        return default
    return int(value)


def _month() -> str:
    """The calendar month it is here, e.g. "2026-11" - the one the count of asks is of."""
    return datetime.now().strftime("%Y-%m")


def _asked(state: Dict, month: str) -> int:
    """
    How many journeys the store says were asked in a month.

    Args:
        state: The store's state, whose "month" and "requests" are read.
        month: The month, e.g. "2026-11".

    Returns:
        The count for that month, or 0 for a month which isn't the stored one. A count below 0 reads as 0,
        so a hand-edited file can only raise the count it reads, never lower what was spent.
    """
    return max(0, state["requests"]) if state["month"] == month else 0


def _tidy(words: str) -> str:
    """
    Words as a place or an activity is matched: as a request is tidied, with a leading "my " or
    "the " dropped, and a curly apostrophe - which a phone's keyboard puts in a zone's name - made straight.
    """
    said = _as_said(words.replace("\u2019", "'").replace("\u2018", "'"))
    for lead in ("my ", "the "):
        if said.startswith(lead):
            return said[len(lead):]
    return said


def _zone_key(words: str) -> str:
    """
    A place's words as they're compared with a zone's name, with no apostrophes at all: speech to text drops
    them, so "my grans" is "Gran's". Only for comparing - the place said back is the zone's own name.
    """
    return _tidy(words).replace("'", "")


def _houseless(key: str) -> str:
    """
    A _zone_key with the "house" dropped from someone's: "mums house" is "mums", as either is said of the one
    place. Only after an s, as the apostrophe is gone: "opera house" isn't "opera".
    """
    return re.sub(r"(?<=s) house$", "", key)


def _unknown(words: str) -> str:
    """What's said of a place which only a zone could be, and which no zone is - the words as they were said."""
    return f"I don't know where {' '.join(words.split())} is. Add it as a zone in Home Assistant."


def _label(place: str, start: str = "") -> str:
    """
    What the reminder to leave for a place is called, which is how one already set is found. One to leave a
    start which was named, home apart, has it too, so neither is taken for the other.
    """
    return f"Leave {start} for {place}" if start else f"Leave for {place}"


def _way(place: str, start: str = "") -> str:
    """Where a journey goes, as it's said: "to Work", or "from Uni to Work" if the start was named."""
    return f"from {start} to {place}" if start else f"to {place}"


@dataclass
class _Trip:
    """
    Where a journey goes, as Google is asked and as it's said, which a misheard name put right changes in both.

    Attributes:
        origin: Where from, as HomeAssistant.journey has it.
        destination: Where to.
        place: What the destination is called.
        start: What the origin is called, if one was named, else empty.
    """
    origin: str
    destination: str
    place: str
    start: str = ""

    @property
    def way(self) -> str:
        return _way(self.place, self.start)


def _minutes(seconds: int) -> int:
    """A journey's seconds as minutes, rounded up, and never less than one."""
    return max(1, -(-int(seconds) // 60))


def told_claude(said: str, worked_out: bool = True) -> str:
    """
    What Claude's history has in place of a journey worked out from where the user is, as
    devices.told_claude is for where a device is: that it was said, and the question it ended
    with, if it did, so that Claude can carry the answer to "When do you need to be there?".

    Args:
        said: The answer, as it was said.
        worked_out: Whether it was - not, for one refused once it was known to be from where
            the user is, which Claude would otherwise be told was said.

    Returns:
        e.g. "I said how long the journey takes from where you are. When do you need to be there?"
    """
    if not worked_out:
        return NOT_WORKED_OUT
    asked = next((question for question in (WHEN_THERE, OFFER) if said.endswith(question.strip())), "")
    return FROM_WHERE_YOU_ARE + asked


def _with_note(message: str, note: str) -> str:
    """An answer with a sentence more, before the question it ends with if it does."""
    if not note:
        return message
    asked = next((question for question in (WHEN_THERE, OFFER) if message.endswith(question)), "")
    return f"{message[:len(message) - len(asked)]} {note}{asked}"


def _day_said(day: date, now: datetime) -> str:
    """A day as it's said after an event or a time: "today", "tomorrow" or "on Friday"."""
    days = (day - now.date()).days
    if days <= 0:
        return "today"
    return "tomorrow" if days == 1 else f"on {WEEKDAYS[day.weekday()]}"


def _when(when: datetime, now: datetime) -> str:
    """A time as it's said, with its day if it isn't today."""
    said = spoken_clock_time(when.hour, when.minute)
    return said if when.date() <= now.date() else f"{said} {_day_said(when.date(), now)}"


def _day(said: str, now: datetime) -> Optional[date]:
    """
    The day asked about, from what the tool was given.

    Args:
        said: "YYYY-MM-DD".
        now: The time now, local.

    Returns:
        The date, or None if it isn't one, or it's before today.
    """
    said = said.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", said):
        return None
    try:
        day = datetime.strptime(said, "%Y-%m-%d").date()
    except ValueError:
        return None
    return day if day >= now.date() else None


def _arrival(said: str, now: datetime) -> Optional[datetime]:
    """
    The time to be there, from what the tool was given.

    Args:
        said: "HH:MM", meaning its next occurrence, or "YYYY-MM-DD HH:MM", both local.
        now: The time now, local.

    Returns:
        A local datetime, or None if it isn't either.
    """
    said = said.strip()
    try:
        if re.fullmatch(r"\d{1,2}:\d{2}", said):
            clock = time(*(int(part) for part in said.split(":")))
            when = datetime.combine(now.date(), clock).astimezone()
            # A time already gone today is the next day's.
            return when if when > now else datetime.combine(now.date() + timedelta(days=1), clock).astimezone()
        return datetime.strptime(said, "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        return None


class Journeys:
    """
    Works out a journey, and when to leave for it, for the tools which answer the user.

    Attributes:
        home: HomeAssistant, or anything with its zones, people and journey.
        calendar: GoogleCalendar, or None if Nova hasn't one - then only a time said can be arrived by.
        clock: The Clock which will set the reminder, or None - then none is offered.
        store: journeys.json, as JOURNEY_DEFAULTS.
    """

    def __init__(self, home, calendar, clock, store: ChoiceStore, settings: Callable[[], Dict],
                 goes_out: Callable[[str], bool] = lambda satellite: False,
                 places_meant: Callable[[List[str]], Optional[List[str]]] = lambda heard: None):
        """
        Args:
            home: HomeAssistant.
            calendar: GoogleCalendar, or None.
            clock: Clock, or None.
            store: The ChoiceStore of journeys.json.
            settings: Gives the journeys: section as it is now, so a change on the settings page
                is used at the next ask.
            goes_out: Whether a satellite is one which goes out with the user, as a phone and a Mac do, so it
                travels with them until that is switched off. None does, by default.
            places_meant: Asks Claude which real place was most likely said for each name Google finds no way to,
                as place_names.meant answers: "" for none, and None for them all if it couldn't say - as it never
                can by default. It may take some seconds, so it is called with no lock held.
        """
        self.home = home
        self.calendar = calendar
        self.clock = clock
        self.store = store
        self.settings = settings
        self.goes_out = goes_out
        self.places_meant = places_meant
        # What each name Claude was asked about came to, by its _zone_key, for as long as the brain runs: the place's
        # right name, or "" for one which goes by the name it was heard as. Never saved, and never logged.
        self._came_to: Dict[str, str] = {}

    def _setting(self, name: str) -> Any:
        return setting(self.settings, name)

    def travels(self, satellite: Optional[str]) -> bool:
        """
        Whether a satellite goes where the user goes, so its journeys start from the user, not from home: as it
        was switched on the settings page or, if it never was, whether it is one which goes out.
        """
        if not satellite:
            return False
        if satellite in self.store.get("travelling"):
            return True
        return satellite not in self.store.get("staying") and bool(self.goes_out(satellite))

    def set_travels(self, satellite: str, on: bool) -> None:
        """
        Marks a satellite as one which travels with the user, or not.

        Raises:
            OSError: If it can't be saved. Nothing is changed.
        """
        self.store.change(lambda state: self._switch(state, satellite, on))

    def forget_travels(self, satellite: str) -> None:
        """
        Forgets that a satellite was switched either way, as for one which is removed: another of its name is new.

        Raises:
            OSError: If it can't be saved. Nothing is changed.
        """
        self.store.change(lambda state: self._switch(state, satellite, None))

    @staticmethod
    def _switch(state: Dict, satellite: str, on: Optional[bool]) -> None:
        """Puts a satellite on the list of those switched on, or off, or on neither for None."""
        for key, there in (("travelling", on is True), ("staying", on is False)):
            state[key] = [name for name in state[key] if name != satellite] + ([satellite] if there else [])

    def _once_a_day(self, satellite: Optional[str], hint: str) -> str:
        """What the user could allow on his phone, or "" if it was said there today already."""
        key, today = f"{satellite}: {hint}", date.today().isoformat()
        with self.store.lock:
            if self.store.state["hinted"].get(key) == today:
                return ""
            self.store.keep(lambda state: state["hinted"].update({key: today}), "day a hint was said")
        return hint

    def used(self) -> Dict[str, int]:
        """
        How many journeys have been asked of Google this month, and how many may be.

        Reads the count the way look counts by it, and changes nothing.

        Returns:
            Dict with 'requests', the asks this month, and 'cap', the monthly_requests setting as it is now.
        """
        month, cap = _month(), self._setting("monthly_requests")
        with self.store.lock:
            return {"requests": _asked(self.store.state, month), "cap": cap}

    def look(self, origin: str, destination: str, mode: str, departure: Optional[str] = None) -> Optional[Dict]:
        """
        Asks Home Assistant for a journey, which asks Google, and counts it.

        Args:
            origin: Where from, as HomeAssistant.journey has it.
            destination: Where to.
            mode: "driving", "walking", "cycling" or "transit".
            departure: "HH:MM" to leave at - driving only - or None for now.

        Returns:
            HomeAssistant.journey's answer: seconds, clear_seconds and metres, or None for no route.

        Raises:
            OverCap: If this month's asks have reached monthly_requests. Nothing is asked.
            NoJourneys, NotAllowed, ValueError, requests.RequestException: As HomeAssistant.journey.
        """
        month, cap = _month(), self._setting("monthly_requests")
        with self.store.lock:
            state = self.store.state
            count = _asked(state, month)
            if count >= cap:
                raise OverCap()
            # Counted before it's asked, so an ask which fails or is never answered is still counted.
            self.store.keep(lambda new: new.update(month=month, requests=count + 1), "count of journeys asked")
        return self.home.journey(origin, destination, HOME_MODES.get(mode, mode), departure)

    def ask(self, place: str, mode: str = "driving", leave: bool = False, arrive_at: Optional[str] = None,
            satellite: Optional[str] = None, now: Optional[datetime] = None, day: Optional[str] = None,
            offer: bool = True, start: Optional[str] = None, phone=None, open_in: Optional[str] = None,
            settled: Collection[str] = ()) -> Dict:
        """
        How long a journey takes, or when to leave for it - or, asked to be taken there, that and the way opened.

        Args:
            place: Where to, as it was said - a zone's name, or any place.
            mode: "driving", "walking", "cycling" or "transit".
            leave: Whether the time to leave was asked for, and not just how long it takes.
            arrive_at: When to be there, local, "HH:MM" or "YYYY-MM-DD HH:MM" - or None to use the
                place's activity on the calendar.
            satellite: The satellite it was asked on, which says where from.
            now: The time now, local - only given by the tests.
            day: The day asked about, "YYYY-MM-DD", or None for the next day from now. Only used to
                find the place's activity on the calendar: with leave, and without arrive_at, which
                already says its day.
            offer: Whether a time to leave may offer a reminder or say one is set. False for a caller
                which only reads the answer, as the daily article does.
            start: Where from, as it was said - a zone's name, or any place - or None if none was named, to
                start from home, or from the user on a satellite which travels.
            phone: The phone it was asked aloud at, as the RemoteSatellite it is, if that can say where it is
                and open the way there - or None for anything else, where neither is spoken of.
            open_in: With a phone, that the way there is to be opened: one of JOURNEY_APPS, or "best" for the
                usual one for the mode. None if only the time was asked.
            settled: The destinations, in lower case, whose way he has had opened or turned down on this drive or
                walk, which isn't offered again.

        Returns:
            Dict with 'success' and the 'message' to say - never a time to leave unless it was
            worked out - and 'ask_first', the Action which sets the reminder, if one is offered.
            'private' is True on any answer once it is worked out from where the user is. At a phone
            'question' is the offer to open the way there, with 'ask_first' what a yes does, and 'opens'
            the Action which opens it once the answer has been said, if that is what was asked.
        """
        now = (now or datetime.now()).astimezone()
        from_user, from_phone, note = False, False, ""
        try:
            if mode not in HOME_MODES:
                raise _Refused("I can only work out journeys by car, on foot, by bike or by public transport.")
            destination, place_said, name = self._place(place or "")
            start_said = ""
            if leave and phone is not None and phone.said_home and (start is None or _zone_key(start) in HERE):
                # It is home, so the reminder to leave is watched for the traffic, which one from the phone can't be.
                origin, from_phone = "zone.home", True
            elif start is None or _zone_key(start) in HERE:
                origin, note = self._origin(satellite, phone)
                from_user = origin != "zone.home"
                # And by the phone itself, so that a distance from there is one it can measure against.
                from_phone = from_user and not ANY_ENTITY.fullmatch(origin)
            else:
                origin, start_said, _ = self._place(start, WHERE_FROM, NOT_CAUGHT_FROM)
            trip = _Trip(origin, destination, place_said, start_said)
            if start_said and destination.casefold() == origin.casefold():
                answer = {"success": True, "message": SAME_PLACE}
            elif destination == origin and phone is not None and open_in and not start_said:
                # A phone which doesn't travel starts from home as Google is asked, and he may be anywhere.
                answer = {"success": True, "message": OPENING_IT,
                          "opens": self._way_there(destination, place_said, mode, open_in)}
            elif destination == origin:
                # "How long to get home?" from home: there's nothing to ask Google.
                answer = {"success": True, "message": ALREADY_THERE}
            elif phone is not None and open_in and not start_said:
                answer = self._take_there(trip, mode, open_in, from_phone)
            elif not leave or mode == "transit":
                found = self._google(trip, mode)
                words, metres = self._time_words(found, mode, trip.way), found["metres"]
                answer = {"success": True, "message": words + (NO_TRANSIT_TIME if leave else "")}
                if phone is not None and not start_said:
                    answer.update(self._offer_way(trip, mode, metres if from_phone else None, settled))
            else:
                answer = self._leave(trip, name, mode, arrive_at, day, satellite, now, offer)
                metres = answer.pop("metres", None)
                if phone is not None and not start_said and SO_LEAVE_NOW in answer["message"]:
                    answer.update(self._offer_way(trip, mode, metres if from_phone else None, settled))
            if answer["message"] != ALREADY_THERE:
                answer["message"] = _with_note(answer["message"], note)
        except _Refused as refused:
            answer = refused.answer
        if from_user:
            # How far the user is from a place says where they are, which Claude's history - sent to Anthropic
            # with every later request - is never told: the answer is the user's alone, as where their phone is.
            answer = {**answer, "private": True}
        return answer

    @staticmethod
    def _way_there(destination: str, place: str, mode: str, app: str = "best", metres: Optional[int] = None) -> Action:
        """
        What opens the way to a place: in Waze by car and in Google Maps by any other, unless an app was named. For a
        place which is no zone it has the journey's metres, if they are from where the phone is: the phone finds the
        place by its name and tells it from another of that name by them.
        """
        if app not in JOURNEY_APPS:
            app = "waze" if mode == "driving" else "maps"
        params = {"place": place, "destination": destination, "mode": mode, "app": app}
        if metres is not None and not ANY_ENTITY.fullmatch(destination):
            params["metres"] = metres
        return Action("open_journey", params)

    def _offer_way(self, trip: _Trip, mode: str, metres: Optional[int], settled: Collection[str]) -> Dict:
        """
        The question whether to open the way there, for the end of an answer said at a phone. Nothing for one of the
        settled, as he would be asked it each time he wants to know how long he still has to go.
        """
        if trip.destination.casefold() in settled:
            return {}
        opens = self._way_there(trip.destination, trip.place, mode, metres=metres)
        return {"question": f"Shall I open it in {APP_NAMES[opens.params['app']]}?", "ask_first": opens}

    def _take_there(self, trip: _Trip, mode: str, app: str, from_phone: bool) -> Dict:
        """
        The answer to "take me to ...": the time in one short sentence, and the way opened once that is said. A
        time which can't be had doesn't keep it from being opened, as the map app works out its own - but a place
        Google finds no way to does. With from_phone the origin is where the phone says it is.
        """
        metres = None
        try:
            found = self._google(trip, mode, none_is_refused=False)
        except _Refused as refused:
            said = refused.answer["message"]
        else:
            if found is None:
                raise _Refused(f"I couldn't find a way {trip.way}.")
            metres = found["metres"] if from_phone else None
            by = BY.get(mode, "")
            said = f"It's {format_duration(_minutes(found['seconds']) * 60)} {trip.way}{by}."
        opens = self._way_there(trip.destination, trip.place, mode, app, metres)
        return {"success": True, "message": said, "opens": opens,
                "told_claude": f"I said how long it takes, and I'm opening it in {APP_NAMES[opens.params['app']]}."}

    def open_way(self, place: str, destination: str, mode: str, app: str, phone,
                 satellite: Optional[str] = None, metres: Optional[int] = None) -> Dict:
        """
        Opens the way to a place in a map app on the user's phone, already navigating there.

        Args:
            place: What the place is called.
            destination: What was asked of Google - a zone's id, or the words.
            mode: How they travel.
            app: One of JOURNEY_APPS.
            phone: The phone, as the RemoteSatellite it is.
            satellite: The phone's name.
            metres: How long the journey is from where the phone is, or None if that isn't known.

        Returns:
            Dict with 'success' and the 'message' to say, and 'as_asked', True if nothing needs saying of it: it was
            simply opened in the app it was to be, which he sees, or he began to say something else to Nova.
        """
        spot = None
        if ANY_ENTITY.fullmatch(destination):
            # A zone's name is the user's own word for it - "Work" - which a map app would look for in the world.
            try:
                spot = self.home.zone_spot(destination)
            except HOME_FAILURES as e:
                logger.warning(f"Couldn't read where a zone is, to open the way there: {type(e).__name__}")
            if spot is None:
                return {"success": False, "message": COULDNT_OPEN}
        far = {"metres": metres} if spot is None and metres is not None else {}
        opened = phone.open_journey(app, place, mode, spot, **far)
        if opened is None or opened["shown"] == "none":
            logger.warning(f"The way to a place couldn't be opened on the phone: "
                           f"{'no answer' if opened is None else 'nothing to open it in, or nowhere to show it'}")
            return {"success": False, "message": COULDNT_OPEN}
        if opened["shown"] == "dropped":
            return {"success": True, "message": LEFT_IT, "as_asked": True}
        instead = app == "waze" and opened["app"] == "maps"
        if opened["shown"] == "open":
            message = "I can't open Waze on your phone, so I'm opening Maps." if instead else f"Opening {APP_NAMES[app]}."
            return {"success": True, "message": message, "as_asked": not instead}
        message = ("I can't open Waze on your phone, so it's in your notifications to open in Maps." if instead
                   else IN_NOTIFICATIONS)
        hint = "" if opened["on_top"] else self._once_a_day(satellite, ALLOW_ON_TOP)
        return {"success": True, "message": f"{message} {hint}".strip(), "as_asked": False}

    def _failure(self, error: Exception) -> _Refused:
        """The answer for a journey Home Assistant couldn't give, with the error's kind logged once - never the place."""
        if isinstance(error, OverCap):
            return _Refused(OVER_CAP)
        if isinstance(error, NoJourneys):
            return _Refused(NEEDS_GOOGLE_MAPS)
        logger.warning(f"Couldn't get a journey: {type(error).__name__}")
        if isinstance(error, (NotAllowed, ValueError)):
            return _Refused(NO_JOURNEY_TIME)
        return _Refused(HomeAssistant.failure_message(error))

    def _place(self, words: str, none_said: str = WHERE_TO, not_caught: str = NOT_CAUGHT_WHERE) -> Tuple[str, str, str]:
        """
        Finds the place said, among Home Assistant's zones by name.

        An entity's id is refused before anything is looked up. Then a zone is found by its name, else by its
        name with or without the "house" of someone's ("my gran's house" is Gran's), else as home by what the
        user calls their own ("my house"), else by the calendar's word for the activity it is named as ("shift" is
        Work). Else words for one of the calendar's activities, and words which begin "my ", are refused, and any
        others go to Google as said - or, for a name misheard before, by the name it came to.

        Args:
            words: The place, as it was said.
            none_said: What to answer if there is no place in the words.
            not_caught: What to answer if they are an entity's id.

        Returns:
            What to ask Google for - a zone's id, else the words cleaned of what mustn't go to it -
            what to say back, and the name to find the place's activity by.
        """
        if ANY_ENTITY.fullmatch(words.strip().lower()):
            # "person.kit" or "zone.work" from Claude: a zone is only ever found by its name, and a person - whose
            # id Home Assistant would turn into where their phone is - is never where to.
            raise _Refused(not_caught)
        tidy = _zone_key(words)
        if tidy:
            try:
                zones = self.home.zones()
            except (requests.RequestException, ValueError) as e:
                raise self._failure(e) from e
            for zone in zones:
                if _zone_key(zone["name"]) == tidy:
                    return zone["id"], zone["name"], zone["name"]
            for zone in zones:
                if _houseless(_zone_key(zone["name"])) == _houseless(tidy):
                    return zone["id"], zone["name"], zone["name"]
            if _as_said(words) in OWN_HOME:
                name = next((zone["name"] for zone in zones if zone["id"] == "zone.home"), "Home")
                return "zone.home", name, name
            # No zone is named so: the calendar's word for an activity ("shift") is the zone named as that
            # activity ("Work"). A zone's own name was tried first, so it always wins over a word.
            activity = self._activity_for_word(words)
            if activity is not None:
                for zone in zones:
                    if _zone_key(zone["name"]) == _zone_key(activity):
                        return zone["id"], zone["name"], zone["name"]
                # The activity's calendar would still give its start, and sent to Google as words, "work" would be
                # a confident time to leave for wherever Google guessed, which never names the place.
                raise _Refused(_unknown(words))
        if _as_said(words).startswith("my "):
            # "My gran's" is a place of the user's own, which only a zone can be: sent to Google as words, a
            # misheard one - "my grans" - would be a confident drive to the wrong place, said back as the same.
            raise _Refused(_unknown(words))
        sent = journey_place(words)
        if not sent:
            raise _Refused(none_said)
        if ANY_ENTITY.fullmatch(sent.lower()):
            # An entity's id once what mustn't go to Google was cut from around it. Home Assistant's guard lets
            # a person's through as a start, for the user's own, so it is stopped here.
            raise _Refused(not_caught)
        sent = self._came_to.get(_zone_key(sent)) or sent
        return sent, sent, sent

    def _activity_for_word(self, words: str) -> Optional[str]:
        """
        The activity which the words are the calendar's word for.

        Args:
            words: The place as said, e.g. "my shift".

        Returns:
            The activity, e.g. "work", or None if Nova has no calendar, it can't be read (that is no
            activity, and is said, if it matters, when the arrival time is looked for), or the words
            are no activity's word.
        """
        if self.calendar is None:
            return None
        try:
            # Google's list is read, if it's old, before it's looked in, as _next_start does.
            self.calendar.calendars()
            return self.calendar.activity_words().get(_tidy(words)) or None
        except READ_FAILURES as e:
            logger.warning(f"Couldn't read the calendar's words for a place: {type(e).__name__}")
            return None

    def _origin(self, satellite: Optional[str], phone=None) -> Tuple[str, str]:
        """
        Where the journey starts, and what's to be said of that.

        Args:
            satellite: The satellite it was asked on.
            phone: The phone it was asked aloud at, if it can say where it is, or None.

        Returns:
            Home, or where the user is on a satellite which travels: the "latitude,longitude" the phone says, else
            their person's id. And a sentence, or nothing: that it is from where they were a while ago, and that
            they could allow location, both only at a phone.
        """
        if not self.travels(satellite):
            return "zone.home", ""
        here = phone.ask_where() if phone is not None else None
        if here and "latitude" in here:
            return f"{here['latitude']:.5f},{here['longitude']:.5f}", ""
        hint = self._once_a_day(satellite, ALLOW_LOCATION) if here and here["problem"] == "refused" else ""
        try:
            people = self.home.people()
            if (phone is None and satellite not in self.store.get("travelling")
                    and (not people or people[0]["state"] == "home")):
                # One which nobody has switched on, with the user at home, or nobody in Home Assistant to follow:
                # it is home, and its reminders to leave go on being watched for the traffic.
                return "zone.home", ""
            person = people[0]["id"]
        except HOME_FAILURES + (IndexError,) as e:
            logger.warning(f"Couldn't tell where the user is: {type(e).__name__}")
            raise _Refused(f"{WHERE_ARE_YOU} {hint}".strip()) from e
        old = self._old_place(person) if phone is not None else ""
        return person, f"{old} {hint}".strip()

    def _old_place(self, person: str) -> str:
        """That Home Assistant's place for the user is an old one, as a sentence, or "" if it isn't or can't be told."""
        try:
            seen = self.home.person_seen(person)
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't tell how old the user's place is: {type(e).__name__}")
            return ""
        age = 0 if seen is None else clock_time.time() - seen
        return f"That's from where you were {format_duration(int(age // 60) * 60)} ago." if age > OLD_PLACE else ""

    def _google(self, trip: _Trip, mode: str, departure: Optional[str] = None,
                none_is_refused: bool = True) -> Optional[Dict]:
        """
        A journey through look, its failures made into the answers which say so. Where there is no way as the trip
        has it, a misheard name in it is put right, so what is said is worked out from the trip after this. Not for a
        departure, which is only ever asked once Google has found the way.
        """
        try:
            found = self.look(trip.origin, trip.destination, mode, departure)
        except LOOK_FAILURES as e:
            raise self._failure(e) from e
        if found is None and departure is None:
            found = self._put_right(trip, mode)
        if found is None and none_is_refused:
            raise _Refused(f"I couldn't find a way {trip.way}.")
        return found

    def _put_right(self, trip: _Trip, mode: str) -> Optional[Dict]:
        """
        Asks Claude which places were meant by the names in a trip Google finds no way for, and Google once more.

        Only a place said by name is asked about: not a zone, nor where the user is, nor a name asked about before.

        Args:
            trip: The trip, which goes by the right names once a way is found, and is else left as it was.
            mode: How they travel.

        Returns:
            The journey, or None if there is no other name for them, or no way by it either.
        """
        heard = [end for end in (trip.origin if trip.start else "", trip.destination)
                 # One in numbers alone is a position, which Claude is never given.
                 if any(char.isalpha() for char in end) and not ANY_ENTITY.fullmatch(end)
                 and _zone_key(end) not in self._came_to]
        meant = self.places_meant(heard) if heard else None
        if meant is None:
            return None
        right = {}
        for name, said in zip(heard, meant):
            said = journey_place(said)
            if said and not ANY_ENTITY.fullmatch(said.lower()) and _zone_key(said) != _zone_key(name):
                right[name] = said
        if not right:
            self._came_to.update({_zone_key(name): "" for name in heard})
            return None
        origin, destination = (right.get(end, end) for end in (trip.origin, trip.destination))
        if origin.casefold() == destination.casefold():
            raise _Refused(SAME_PLACE, success=True)
        try:
            found = self.look(origin, destination, mode)
        except LOOK_FAILURES as e:
            logger.warning(f"Couldn't get a journey by the name put right: {type(e).__name__}")
            return None
        if found is None:
            return None
        logger.info("Google found the way by the name Claude put right")
        # The right name is itself known now, so it isn't asked about when there's no way to it on foot, say.
        self._came_to.update({_zone_key(name): "" for name in (*heard, *right.values())})
        self._came_to.update({_zone_key(name): said for name, said in right.items()})
        trip.place = right.get(trip.destination, trip.place)
        trip.start = right.get(trip.origin, trip.start)
        trip.origin, trip.destination = origin, destination
        return found

    def _distance(self, metres: int) -> str:
        """A distance as it's said: to a tenth under 10, else whole, in the unit chosen."""
        singular, plural, size = UNITS[self._setting("distance_unit")]
        far = metres / size
        far = round(far) if far >= 10 else round(far, 1)
        # Nine point nine five is ten, and six point oh isn't something to say.
        number = f"{far:.0f}" if far == int(far) else f"{far:.1f}"
        return f"{number} {singular if far == 1 else plural}"

    def _time_words(self, found: Dict, mode: str, way: str) -> str:
        """A journey's time, its distance, and if the traffic's heavy, which it was said as it is now."""
        duration = format_duration(_minutes(found["seconds"]) * 60)
        if mode == "transit":
            return f"Public transport {way} takes {duration}."
        return f"The {NOUNS[mode]} {way} is {duration}, {self._distance(found['metres'])}." \
            + self._heavy(found, mode)

    def _heavy(self, found: Dict, mode: str) -> str:
        """Says so if a drive is over its time on a clear road by both of heavy_minutes and heavy_percent."""
        clear = found["clear_seconds"]
        if mode != "driving" or clear is None:
            return ""
        over = found["seconds"] - clear
        if over < self._setting("heavy_minutes") * 60 or over < clear * self._setting("heavy_percent") / 100:
            return ""
        minutes = int(over / 60 + 0.5)
        return f" Traffic's heavy: that's {minutes} minute{'' if minutes == 1 else 's'} more than on a clear road."

    def _next_start(self, activity: str, now: datetime,
                    day: Optional[date] = None) -> Optional[Tuple[str, str, Optional[datetime]]]:
        """
        When the place's activity next starts, from its calendar.

        Args:
            activity: The name the place is known by, as said.
            now: The time now, local.
            day: The day asked about, or None for the next day from now.

        Returns:
            None if Nova has no calendar or it has no such activity. Else the activity's word,
            its calendar's name, and the start of its next timed event which begins after now and
            within a day - or, with a day, the first on that day which begins after now, however
            far off - or None if there is none. An event in progress, or all day, isn't it.

        Raises:
            READ_FAILURES: If the calendar can't be read.
        """
        if self.calendar is None:
            return None
        # Google's list is read, if it's old, before it's looked in.
        self.calendar.calendars()
        activities = self.calendar.activity_calendars()
        said = _tidy(activity)
        word = self.calendar.activity_words().get(said) or said
        if word not in activities:
            return None
        calendar = activities[word]
        first, days = (now.date(), 2) if day is None else (day, 1)
        events = self.calendar.events(first, days, calendar_ids=[calendar["id"]])
        starts = [event["start"].astimezone() for event in events
                  if not event["all_day"] and isinstance(event["start"], datetime) and now < event["start"]
                  # A day's read has an event which began the day before and runs into it: that isn't the day's.
                  and (event["start"] <= now + LOOK_AHEAD if day is None
                       else event["start"].astimezone().date() == day)]
        return word, calendar.get("name") or word.capitalize(), min(starts) if starts else None

    def _leave(self, trip: _Trip, name: str, mode: str, arrive_at: Optional[str], day: Optional[str],
               satellite: Optional[str], now: datetime, offer: bool = True) -> Dict:
        """
        When to leave: the arrival time less the journey and the buffer, and the offer of a reminder.
        """
        before, after, activity, arrival = "", "", None, None
        if arrive_at:
            arrival = _arrival(arrive_at, now)
            if arrival is None:
                raise _Refused(NO_TIME)
            if arrival <= now:
                raise _Refused(TIME_GONE)
        else:
            on = None
            if day is not None:
                on = _day(day, now)
                if on is None:
                    raise _Refused(NO_DAY)
            try:
                found = self._next_start(name, now, on)
            except READ_FAILURES as e:
                logger.warning(f"Couldn't read the calendar for a journey: {type(e).__name__}")
                # A sign-in Google no longer takes won't pass by itself, so it's said as the calendar says it.
                before = (_sign_in_said(e)["message"] if isinstance(e, SignInNeeded) else NO_CALENDAR) + " "
            else:
                if found is None:
                    after = WHEN_THERE
                elif found[2] is None:
                    before = f"You've no {found[0]} {'in the next day' if on is None else _day_said(on, now)}. "
                else:
                    activity, arrival = found[1], found[2]
        found = self._google(trip, mode)
        place, start, way = trip.place, trip.start, trip.way
        if arrival is None:
            return {"success": True, "message": before + self._time_words(found, mode, way) + after}
        minutes, buffer = _minutes(found["seconds"]), timedelta(minutes=self._setting("buffer_minutes"))
        # Made local again after the sum, which keeps the arrival's offset: across a clock change that is an hour out
        # of what the clock will show, so the time said, and asked of Google, would be one which doesn't come.
        leave_by = (arrival - timedelta(minutes=minutes) - buffer).astimezone().replace(second=0, microsecond=0)
        about = ""
        if mode == "driving" and leave_by - now >= timedelta(minutes=self._setting("watch_minutes")):
            # Too far off for the traffic now to say much: how it's expected to be at the time of leaving.
            forecast = self._google(trip, mode, f"{leave_by:%H:%M}", none_is_refused=False)
            if forecast is not None:
                found, about = forecast, "about "
                minutes = _minutes(found["seconds"])
                leave_by = (arrival - timedelta(minutes=minutes) - buffer).astimezone().replace(second=0, microsecond=0)
        duration = about + format_duration(minutes * 60)
        leaving_from = f" from {start}" if start else ""
        sentence = f"{activity} starts at {_when(arrival, now)}. The {NOUNS[mode]}{leaving_from} is {duration}, " \
            if activity else f"The {NOUNS[mode]} {way} is {duration}, "
        later = leave_by - now >= LEAVE_NOW
        if not later:
            sentence += SO_LEAVE_NOW
        else:
            sentence += f"so leave by {_when(leave_by, now)}"
            sentence += "." if activity else f" to be there for {_when(arrival, now)}."
        # What the traffic is like now is no use for a time of leaving which was asked for later.
        message = sentence + (self._heavy(found, mode) if not about else "")
        # The metres are for ask alone, which takes them out.
        answer = {"success": True, "message": message, "metres": found["metres"]}
        if later and offer and self.clock is not None:
            # One reminder for one arrival: asked again, it's told when the one already set rings, not offered
            # another. One which rings after this arrival is for a later one.
            leaving = "" if trip.origin == "zone.home" else start
            rings = self.clock.reminder_due(_label(place, leaving))
            if rings is not None and rings <= arrival.timestamp():
                set_for = _when(datetime.fromtimestamp(rings).astimezone(), now)
                answer["message"] += f" Your reminder's set for {set_for}."
                return answer
            # The user's own position isn't kept for a reminder, which needs no more than that it was theirs.
            params = {"place": place, "destination": trip.destination,
                      "origin": trip.origin if ANY_ENTITY.fullmatch(trip.origin) or start else FROM_THE_PHONE, "mode": mode,
                      "arrive": arrival.timestamp(), "leave_by": leave_by.timestamp(),
                      "watch": mode == "driving" and trip.origin == "zone.home"}
            if leaving:
                params["start"] = leaving
            answer["message"] += OFFER
            answer["ask_first"] = Action("set_leave_reminder", params)
        return answer

    def remind(self, place: str, destination: str, origin: str, mode: str, arrive: float, leave_by: float,
               watch: bool, satellite: Optional[str] = None, now: Optional[datetime] = None, start: str = "") -> Dict:
        """
        Sets the reminder to leave, on the user's yes to "Want a reminder?" - the params of the
        Action ask offered - and, for a drive from home, keeps it to be watched for the traffic.

        Args:
            place: What the place is called, for "Leave for Work" and for saying it back.
            destination: What was asked of Google - a zone's id or the words.
            origin: Where from - zone.home, the user's person, FROM_THE_PHONE for where their phone was, or the
                place they named, as destination is.
            mode: How they travel.
            arrive: When they need to be there, in epoch seconds.
            leave_by: When they need to leave, in epoch seconds.
            watch: Whether the traffic is looked at as the time to leave nears - see the watcher.
            satellite: The satellite it rings on, the one it was asked on.
            now: The time now, local - only given by the tests.
            start: What the place it starts from is called, if one other than home was named.

        Returns:
            Dict with 'success' and the 'message' to say: "I'll remind you at 8:15." - or the
            clock's own refusal, a clash or a satellite which is gone, as it was given. 'private'
            is True on one from where the user is, as ask's answer was: when it rings, less the
            arrival, is how far away they are.
        """
        now = (now or datetime.now()).astimezone()
        private = origin == FROM_THE_PHONE or origin.startswith("person.")
        rings = leave_by - self._setting("reminder_minutes") * 60
        # A moment which is here or all but is a minute on, so it still rings - the clock won't set one gone.
        # Rounded up: the time to leave is on a whole minute and now isn't, so rounding down could ring a moment
        # before the minute, and say the one before.
        seconds = max(60, math.ceil(rings - now.timestamp()))
        reply = self.clock.set_timer(duration_seconds=seconds, label=_label(place, start), is_reminder=True,
                                     satellite=satellite, private=private)
        if not reply.get("success"):
            return reply
        if watch:
            # The journey was looked at for the ask a moment ago, so that is its last look: one set inside the watch
            # window isn't looked at again within the minute.
            watched = {"destination": destination, "origin": origin, "place": place, "arrive": arrive,
                       "leave_by": leave_by, "satellite": satellite, "seen_home": False, "looked": now.timestamp()}
            self.store.keep(lambda state: state["watches"].update({str(reply["id"]): watched}),
                            "journey being watched")
        ringing = datetime.fromtimestamp(now.timestamp() + seconds).astimezone()
        answer = {"success": True, "message": f"I'll remind you at {_when(ringing, now)}."}
        if private:
            answer["private"] = True
        return answer


class JourneyWatcher:
    """
    Watches the reminders to leave which Journeys.remind keeps: while one waits, looks at the traffic from
    time to time, moves it when the time to leave has changed enough to matter, and says so. It also drops
    one once Home Assistant says the user has left - at home inside the watch window, then away: they've gone,
    so the reminder is of no use - and forgets one which has rung or been cancelled.

    Each look is of one watch, and one watch which fails never stops the others, nor the thread.
    """

    def __init__(self, journeys: Journeys, say: Callable[[Optional[str], str], None],
                 home_now: Callable[[], Optional[bool]], settings: Callable[[], Dict]):
        """
        Args:
            journeys: The Journeys which keeps the watches, asks Google and holds the clock.
            say: Says a message on the satellite which set the reminder (None for the default one), and
                wherever else it should reach the user - see Brain._say_journey. It must not raise.
            home_now: Whether the user is at home now, None if that can't be told - see football_watch.user_home.
            settings: Gives the journeys: section as it is now, read at each use.
        """
        self._journeys = journeys
        self._say = say
        self._home_now = home_now
        self._settings = settings
        # The watches whose failure to look has been logged, so it is once for each and not every look.
        self._warned = set()
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _setting(self, name: str) -> Any:
        return setting(self._settings, name)

    def check(self, now: float) -> None:
        """
        Does one pass: for each watched reminder, whatever it is time for (see _watch).

        Args:
            now: The time now, in epoch seconds.
        """
        clock, store = self._journeys.clock, self._journeys.store
        watches = store.get("watches")
        if clock is None or not watches:
            return
        at_home = []
        for key, watch in watches.items():
            try:
                self._watch(clock, key, watch, now, at_home)
            except Exception:
                # One watch's trouble is its own: the rest are still looked at.
                logger.exception("Watching a reminder to leave failed")

    def _forget(self, key: str) -> None:
        """Stops watching a reminder."""
        self._warned.discard(key)
        self._journeys.store.keep(lambda state: state["watches"].pop(key, None), "journey no longer watched")

    def _update(self, key: str, **changes: Any) -> None:
        """Saves what has changed of a watch - if it is still there - before anything else is done about it."""
        def change(state: Dict):
            if key in state["watches"]:
                state["watches"][key].update(changes)
        self._journeys.store.keep(change, "journey being watched")

    def _at_home(self, at_home: list) -> Optional[bool]:
        """Whether the user is home, asked once in a pass - the list is that pass's note of the answer."""
        if not at_home:
            try:
                at_home.append(self._home_now())
            except Exception:
                logger.exception("Couldn't tell whether the user is home")
                at_home.append(None)
        return at_home[0]

    def _watch(self, clock, key: str, watch: Dict, now: float, at_home: list) -> None:
        """
        One look at one watched reminder, in this order: forget it if it's gone; leave it alone if its time has come;
        go no further before the watch window; see where the user is; go no further if it was looked at within
        check_every_minutes; look at the traffic and, if the time to leave has changed, move the reminder.

        Args:
            clock: The Clock which holds the reminder.
            key: The reminder's id, as a string, which the watch is kept by.
            watch: The watch, as Journeys.remind keeps it, with "looked", the time of the last look - the time it was
                set, until the first.
            now: The time now, in epoch seconds.
            at_home: This pass's note of whether the user is home, for _at_home.
        """
        try:
            due = clock.timer_due(int(key))
        except ValueError:
            due = None
        if due is None:
            # It has rung, or been cancelled or removed.
            self._forget(key)
            return
        if due <= now:
            # Due, but the clock hasn't rung it yet, and a reminder in that moment can't be moved: it is about
            # to ring, and the next look forgets it.
            return
        timer_id = int(key)
        if watch["leave_by"] - now >= self._setting("watch_minutes") * 60:
            # Before the window, where the user is says nothing of this journey: out at eleven for a time to leave
            # at five, they will be back. So it isn't asked, nor kept, nor acted on.
            return

        home = self._at_home(at_home)
        if home:
            changes = {}
            if not watch.get("seen_home"):
                changes["seen_home"] = True
            if watch.get("away_since") is not None:
                # Home again after a reading which had him away: that one was a blip.
                changes["away_since"] = None
            if changes:
                self._update(key, **changes)
                watch.update(changes)
        elif home is False and watch.get("seen_home"):
            if watch.get("away_since") is None:
                self._update(key, away_since=now)
                watch["away_since"] = now
            elif now - watch["away_since"] >= AWAY_FOR:
                # At home in the window and now away, still: they have left for it.
                clock.drop_timer(timer_id)
                self._forget(key)
                logger.info("Dropped the reminder to leave, as Home Assistant says the user has left")
                return

        if now - watch.get("looked", 0) < self._setting("check_every_minutes") * 60:
            return
        # Saved first, so a restart doesn't ask again at once, and a look which fails is tried again as often as
        # any other and not on every pass.
        self._update(key, looked=now)

        found = self._look(key, watch)
        if found is None:
            return
        self._warned.discard(key)

        minutes = _minutes(found["seconds"])
        # Aware, as _leave's is: a clock change between now and the arrival doesn't move the time to leave by an hour.
        leave_by = datetime.fromtimestamp(watch["arrive"]).astimezone() \
            - timedelta(minutes=minutes + self._setting("buffer_minutes"))
        new = leave_by.replace(second=0, microsecond=0).timestamp()
        if abs(new - watch["leave_by"]) < self._setting("change_minutes") * 60:
            return
        place, here = watch["place"], datetime.fromtimestamp(now).astimezone()
        if new - now < LEAVE_NOW.total_seconds():
            clock.drop_timer(timer_id)
            self._forget(key)
            self._say(watch.get("satellite"), f"Traffic to {place} is heavier now. You need to leave now.")
            return
        rings = max(new - self._setting("reminder_minutes") * 60, now + MOVE_AT_LEAST)
        if not clock.move_timer(timer_id, rings):
            # It rang, or was cancelled, just now.
            self._forget(key)
            return
        # Saved before it's said, so a restart doesn't say it twice.
        self._update(key, leave_by=new)
        earlier = new < watch["leave_by"]
        now_said = _when(datetime.fromtimestamp(new).astimezone(), here)
        was_said = _when(datetime.fromtimestamp(watch["leave_by"]).astimezone(), here)
        self._say(watch.get("satellite"), f"Traffic to {place} {'is heavier now' if earlier else 'has eased'}. "
                  f"Leave by {now_said}, not {was_said}.")

    def _look(self, key: str, watch: Dict) -> Optional[Dict]:
        """
        Looks at the drive.

        Returns:
            The journey, or None if it couldn't be had - then the reminder is left as it is, and the failure
            is logged, by its kind and never the place, once for the watch until a look works.
        """
        try:
            found = self._journeys.look(watch["origin"], watch["destination"], "driving")
        except Exception as e:
            reason = type(e).__name__
        else:
            if found is not None:
                return found
            reason = "no route"
        if key not in self._warned:
            self._warned.add(key)
            logger.warning(f"Couldn't look at the traffic for a reminder to leave: {reason}")
        return None

    def start(self) -> None:
        """Starts the daemon thread which makes a pass every PASS_EVERY seconds."""
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="journeys")
        self._thread.start()

    def stop(self) -> None:
        """Stops the thread, waiting briefly for a pass already under way to end."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._pass()
            self._stopping.wait(PASS_EVERY)

    def _pass(self) -> None:
        """One pass of the thread, in which no error may end the thread."""
        try:
            self.check(clock_time.time())
        except Exception:
            logger.exception("Watching reminders to leave failed, will try again")
