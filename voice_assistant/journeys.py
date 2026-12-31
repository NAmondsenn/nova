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

A place said by name was written down by speech to text, which spells one as it sounds, and Google finds some place for
nearly any name. So Claude is asked which place was meant first, told the town the user is in and nothing more of
where (see place_names.py), and Google's place search then finds it, if Nova has a key for that (see
google_places.py). Without that key Google is asked the way by the right name, and the closest of a chain or a kind
can't be told. On foot or by bike a place a very long way off is asked about before its time is given.

Nova never keeps or logs a position. A place is a zone's entity id and name, or the
words the user said, and the user's own place is their person's entity id, which Home
Assistant turns into a position itself. Where a phone says it is goes into the one question to Google and
Google's place search, and nowhere else of Nova's: not into an Action, a reminder, a file or a log line. Home
Assistant, which asks that question, keeps it with the action for as long as its recorder keeps events. A
journey's answer holds a place's name, a time and a distance, and Claude's history has it as it was said, so that the user
can ask about it. The place isn't put in a log line either: only the kind of error.

The same finding of a place is what a call to one goes by - see Journeys.number_of. Its phone number is asked of Google by
itself, only for that, and counted by itself too.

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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Collection, Dict, List, Optional, Tuple, Union

import requests

from voice_assistant.actions import DIAL_IT, LEFT_IT, ONLY_PLACES_CALLED, WHICH_TO_CALL, Action, WhichOne
from voice_assistant.batteries import HOME_FAILURES
from voice_assistant.choices import ChoiceStore
from voice_assistant.clock_words import format_duration, spoken_clock_time
from voice_assistant.config import CHOICES, limit_problem
from voice_assistant.google_calendar import READ_FAILURES, SignInNeeded, _as_said, _sign_in_said
from voice_assistant.google_places import WIDEST, Found
from voice_assistant.home_assistant import ANY_ENTITY, HomeAssistant, NoJourneys, NotAllowed, journey_place
from voice_assistant.place_names import (TELLS_NOTHING, Meant, asked_for, has_the_name, is_asked_for, is_long_for, is_of, kind_types,
                                         same_name, shop, station_type, with_his_word)
from voice_assistant.phone_numbers import may_call, national, spoken
from voice_assistant.protocol import JOURNEY_APPS

# Logger setup
logger = logging.getLogger(__name__)

# What journeys.json holds, by key: the month the count is of, the asks of Google made in it, the
# watched reminders (see the watcher), the satellites which travel with the user and those which don't, as
# each was switched on the settings page - one in neither never was - the day each hint was last said on, and the
# month the count of searches for places is of, and that count, and the same of phone numbers.
JOURNEY_DEFAULTS: Dict[str, Any] = {"month": "", "requests": 0, "watches": {}, "travelling": [], "staying": [],
                                    "hinted": {}, "search_month": "", "searches": 0, "number_month": "", "numbers": 0}

# Config.yaml's journeys: section, as a setting falls back to it.
SETTING_DEFAULTS: Dict[str, Any] = {
    "buffer_minutes": 10, "reminder_minutes": 5, "check_every_minutes": 5, "watch_minutes": 45,
    "change_minutes": 5, "heavy_minutes": 5, "heavy_percent": 20, "monthly_requests": 3000,
    "distance_unit": "miles", "town": "", "place_model": "claude-opus-5-5"}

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
# The most searches for places in a calendar month. Google gives 5,000 a month free.
SEARCHES_A_MONTH = 1000
# And the most phone numbers, of which it gives 1,000 a month free.
NUMBERS_A_MONTH = 500
# How far round the user, in metres, the closest of a chain or a kind is looked for first, and how many are looked at.
CLOSE = 5000
MOST_CLOSE = 20
# How many metres off the closest big shop of a chain's may be to be the one he means. And how much nearer a small one is
# for him to be asked: less than half as far, and by at least so many metres.
BIG_WITHIN = 15000
NEARER_BY = 800
# And how much sooner he is there, as the way there may be no shorter: in less than two thirds of the time, and by at least
# so many seconds.
SOONER_THAN, SOONER_BY = 2 / 3, 180
# What a station is looked for by where none has the name Claude has for it, by Google's type.
ANY_STATION = {"train_station": "railway station", "bus_station": "bus station"}
# How many places are looked through for the one a name was meant as.
MOST_FOUND = 5
# How long, in seconds, a journey's time stands for a yes to "Is that the one?", before it is worked out again.
TIME_STANDS = 120
# A journey longer than this, in seconds, to a place said by name is most likely to another place than was meant.
TOO_LONG = {"walking": 2 * 3600, "cycling": 4 * 3600}
# A postcode and a point on the map, which are nothing to put right.
POSTCODE = re.compile(r"[a-z]{1,2}[0-9][a-z0-9]? ?[0-9][a-z]{2}", re.IGNORECASE)
POINT = re.compile(r"-?[0-9]+(?:\.[0-9]+)?, ?-?[0-9]+(?:\.[0-9]+)?")
# One at the end of an address's town, which for a town itself may be its first half alone: "Whitby YO21".
AFTER_TOWN = re.compile(r"\s*\b(?:[a-z]{1,2}[0-9][a-z0-9]?(?: ?[0-9][a-z]{2})?|[0-9]{4,6})$", re.IGNORECASE)
# What comes between a town's short name and the rest of it: "Stoke-on-Trent".
AFTER_PARTS = ("upon", "on", "under", "in", "by", "le", "next")
# Words which ask for the closest of several, those which ask for one near him, and what goes before what he wants.
CLOSEST = re.compile(r"\b(?:closest|nearest)\b", re.IGNORECASE)
HIM = r"(?:me|us|here|my (?:current )?location|where (?:i am|i'm|we are|we're))"
NEAR_HIM = re.compile(rf"\b(?:nearby|close by|(?:near|near to|close to|round|around) {HIM})\b", re.IGNORECASE)
TO_HIM = re.compile(rf"\bto {HIM}\b", re.IGNORECASE)
ARTICLES = re.compile(r"^(?:(?:the|a|an|any|some|my)\b\s*)+", re.IGNORECASE)
# Words between what he wants and the place it is to be close to: "the nearest Asda to my gran's".
CLOSE_TO = re.compile(r"(?:^|\s)(?:near to|close to|next to|near|by)\s+(?P<round>.+)$", re.IGNORECASE)
CLOSEST_TO = re.compile(r"(?:^|\s)(?:near to|close to|next to|near|by|to)\s+(?P<round>.+)$", re.IGNORECASE)
# What follows a "to" which says what he wants to do there, and not where: "the nearest place to eat".
TO_DO = re.compile(r"(?:eat|drink|park|get|buy|go|stay|sit|sleep|charge|fill|swim|run|walk|play|see|watch|have|do|shop|drop|post|"
                   r"send|pay|withdraw|change|use|rent|hire|wash|print|fix|take|pick|work|study|find|visit|meet|leave)\b", re.IGNORECASE)
# A town at the end of his words: "the nearest Asda in York". "In the woods" has none.
IN_TOWN = re.compile(r"(?:\s+in|,)\s+(?!(?:the|a|an|my|here|town)\b)(?P<town>[^\W\d_][^\d,]*)$", re.IGNORECASE)
# How many metres off a place may be to be near: by the straight line, or by the length of the way there.
NEAR = 50000
# A journey longer than this, in metres, to words which Claude knows no place by is to nowhere he meant: 300 miles on
# foot or by bike and 1,500 by any other way.
ABSURD = {"walking": 300 * 1609.344, "cycling": 300 * 1609.344}
ABSURD_ELSE = 1500 * 1609.344
# An answer to "Which one?", with the words for one of the two.
WHICH_SAID = (r"(?:(?:hey nova|yes|yeah|ok|okay|no|um|oh|well) )*(?:(?:take me to|open|go to|navigate to|i want|i'd like|i'll have|"
              r"i meant|i mean|let's go to|it's|to) )?(?:the |an? )?(?:one )?(?:(?:on|at|in) (?:the )?)?(?:{words})"
              r"(?: one| {chain}| shop| store)?(?: yes| nova)?")
# The words of a name which have no capital in the middle of it.
SMALL_WORDS = {"the", "a", "an", "of", "on", "in", "and", "at", "upon", "under", "by", "to", "le", "near"}
# How Google shortens the last word of a street, and other words which one ends in: "on Example Road", but "at
# Example Retail Park".
STREETS = {"Rd": "Road", "St": "Street", "Ln": "Lane", "Ave": "Avenue", "Dr": "Drive", "Cl": "Close", "Pl": "Place",
           "Sq": "Square", "Ct": "Court", "Cres": "Crescent", "Blvd": "Boulevard", "Pkwy": "Parkway"}
STREET_ENDS = {*STREETS.values(), "Way", "Row", "Hill", "Parade", "Terrace"}
# How Google shortens which end of a street: "High St W".
COMPASS = {"N": "North", "E": "East", "S": "South", "W": "West"}
# A whole address: a number, a street and what comes after it, which is its town.
ADDRESS = re.compile(rf"[0-9]+[a-z]?,? .+ (?:{'|'.join([*STREET_ENDS, *STREETS])})\b,? (?!.*\b(?:{'|'.join([*STREET_ENDS, *STREETS])})$)(?P<town>[a-z].*)",
                     re.IGNORECASE)
# What says which unit or floor of a building a shop is in, and not where that is: "Unit 3-4", "Shop 2B", "Lower Ground".
UNIT = re.compile(r"\b(?:unit|shop|suite|kiosk|stall|store|level|floor|flat|block|no\.?)s?(?: ?\d+[a-z]?| [a-z])\b"
                  r"(?: ?[-\u2013/&] ?(?:\d+[a-z]?|[a-z])\b)*", re.IGNORECASE)
FLOOR = re.compile(r"\b(?:(?:lower|upper) ground(?: floor)?|(?:lower |upper )?(?:ground|first|second|third|top|\d(?:st|nd|rd|th)) floor)\b",
                   re.IGNORECASE)
# Words of a shop's name which an address may have after the building's.
SHOP_WORDS = {"local", "express", "metro", "superstore"}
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
NEEDS_PLACES = "To find the closest one I need a Google Places key. It goes under Keys, in the settings."
OVER_SEARCHES = "I've looked for all the places I'm allowed this month."
COULDNT_SEARCH = "I couldn't look for the closest one right now."
# The same of a place he wants called.
NEEDS_PLACES_TO_CALL = "To find a number I need a Google Places key. It goes under Keys, in the settings."
OVER_NUMBERS = "I've looked up all the numbers I'm allowed this month."
COULDNT_LOOK_UP = "I couldn't look the number up right now."
NOT_CAUGHT_PLACE = "I didn't catch which place to call."
IS_THAT_IT = " Is that the one?"
WHICH_ONE = " Which one?"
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
OKAY = "Okay."
IN_NOTIFICATIONS = "It's in your notifications."
# What the user could allow on his phone, each said once a day at most.
ALLOW_LOCATION = "Allow location in the Nova app and I can work it out from where you are."
ALLOW_ON_TOP = "Allow Nova to appear on top and I can open it for you."
# What Claude's history has in place of the reminder to leave for a journey from where the user is.
LEAVE_REMINDER_SET = "I set the reminder to leave."


class OverCap(Exception):
    """Nova has asked Google as many times as the month's setting allows."""


class _Refused(Exception):
    """Carries the answer to give instead of a journey, from wherever it's found out it can't be."""

    def __init__(self, message: str, success: bool = False, ask_first: Optional[Action] = None, no_way: bool = False):
        super().__init__(message)
        # Whether it is as Google knows no way there, so nothing should be opened either.
        self.no_way = no_way
        self.answer = {"success": success, "message": message, **({"ask_first": ask_first} if ask_first else {})}


class _Asks(_Refused):
    """Carries the question whether a place is the one, in place of a journey. No way there is opened before his yes."""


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
    return value.strip() if isinstance(default, str) else int(value)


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


@dataclass(frozen=True)
class _End:
    """
    One end of a journey.

    Attributes:
        kept: A zone's or the user's person's entity id, a place's name, or FROM_THE_PHONE. It is what may be kept,
            compared and asked again later: never a point.
        said: What it is called, or "" for a start nobody named.
        activity: The name to find a place's activity by.
        point: Its latitude and longitude, if Google is to be asked by those: where the phone says it is, or a place
            which was searched for.
        named: Whether it was said by name and is no zone.
        closest: Whether it is the closest of a chain or a kind.
        short: What a reminder calls it, for the closest one: the chain alone, as which shop it is says where he is.
        known: Whether Claude put a name to it. Else it is only the words he said.
        town: The town it is in, by its address or else as Claude has it, or "".
        parts: The address of what was found, by its parts, from the street or the like to the town.
        meant_in: The town Claude has it in, or "".
        is_town: Whether it is a town itself, by Claude or by Google.
        guessed: Whether its name is one the quick answer made of other words, which is wrong too often to be sure of.
        found: Whether Google's place search found one with the name which was meant, or None if that couldn't be asked.
        away: How far it is, in metres by the straight line, from where the journey starts, or a start by name from
            where he is. None if that isn't known.
        sort: What the chain calls its small shop which this is: "Express".
        smaller: The small shop of the chain's which is a lot nearer than this big one, for him to say which. None if
            there is none, and once he has.
        google_id: What Google knows it by, or "".
        its_name: What Google calls it, or "" if it wasn't found.
        kind_in: The town he said with a kind of place, "" for none, where it is whatever was found for that. None for one
            by name or of a chain.
    """
    kept: str
    said: str = ""
    activity: str = ""
    point: Optional[Tuple[float, float]] = None
    named: bool = False
    closest: bool = False
    short: str = ""
    known: bool = False
    town: str = ""
    parts: Tuple[str, ...] = ()
    meant_in: str = ""
    is_town: bool = False
    guessed: bool = False
    found: Optional[bool] = None
    away: Optional[float] = None
    sort: str = ""
    smaller: Optional["_End"] = None
    google_id: str = ""
    its_name: str = ""
    kind_in: Optional[str] = None

    @property
    def called(self) -> str:
        """What a reminder calls it."""
        return self.short or self.said

    @property
    def with_town(self) -> str:
        """What it is called, with its town if that isn't in it already: he is asked whether it is the one."""
        words = set(re.findall(r"\w+", self.said.casefold()))
        its_own = not set(re.findall(r"\w+", self.town.casefold())) - words or (
            self.said.endswith(" station") and _names_town(self.said, self.town))
        return self.said if its_own else f"{self.said}, {self.town}"

    @property
    def asked(self) -> str:
        """What Google is asked for."""
        return self.kept if self.point is None else f"{self.point[0]:.5f},{self.point[1]:.5f}"


@dataclass(frozen=True)
class _Trip:
    """
    A journey whose ends are settled, which a yes to "Is that the one?" goes on from as it is.

    Attributes:
        start: Where from.
        to: Where to.
        town: The town he is in, or "".
        asked: What was asked, as the params of journey_there.
        sure: Whether he has just said that it is the one.
        measured: Whether it is from where the phone is, so that the phone can measure against its length.
        note: What is to be said of where it is from.
        found: The journey, if it has been worked out, and when, by time.monotonic().
        told: Whether he has been told how long it takes, as he was asked which of two.
        tool: What goes on with it once he has said which place he means, or that it is the one.
    """
    start: _End
    to: _End
    town: str = ""
    asked: Dict = field(default_factory=dict)
    sure: bool = False
    measured: bool = False
    note: str = ""
    found: Optional[Dict] = None
    found_at: float = 0.0
    told: bool = False
    tool: str = "journey_there"

    @property
    def way(self) -> str:
        return _way(self.to.said, self.start.said)


def _clean(words: str) -> str:
    """A place's name from Claude or Google, as it may go to Google Maps and be said: no brackets, and no curly marks."""
    return journey_place(words.replace("\u2019", "'").replace("\u2018", "'"))


def _town_words(town: str) -> List[str]:
    """A town's words, in small letters: Leeds for the "City of Leeds"."""
    return re.findall(r"\w+", re.sub(r"^city of ", "", town.casefold()))


def _short_town(town: List[str]) -> List[str]:
    """A town's words as it is called for short: "Stoke" for "Stoke-on-Trent"."""
    return next((town[:place] for place, word in enumerate(town) if place and word in AFTER_PARTS), town)


def _same_town(one: str, other: str) -> bool:
    """Whether two names are of one town: "Stoke" is "Stoke-on-Trent", but "Newport" isn't "Newport Pagnell"."""
    first, second = _town_words(one), _town_words(other)
    return bool(first and second) and (first == second or first == _short_town(second) or second == _short_town(first))


def _closest_of(words: str) -> Optional[Tuple[str, str]]:
    """
    What he wants the closest of, by his own words, and what it is to be close to.

    Args:
        words: A place, as he said it.

    Returns:
        ("Asda", "") for "the closest Asda to me", ("Asda", "my gran's") for "the nearest Asda to my gran's" or "my gran's
        nearest Asda", and "" for what is wanted if he didn't say. None where he asks for no closest one.
    """
    def bare(part: str) -> str:
        return ARTICLES.sub("", part.strip()).strip()

    his = " ".join(NEAR_HIM.sub(" ", words).split())
    asked = CLOSEST.search(his)
    if asked is None:
        if his != " ".join(words.split()):
            return bare(his), ""
        some = re.match(r"(?:a|an|any|some)\s+(?P<what>.+)$", his, re.IGNORECASE)
        by = CLOSE_TO.search(some["what"]) if some else None
        return (bare(some["what"][:by.start()]), by["round"].strip()) if by and by.start() else None
    before, after = his[:asked.start()].strip(), TO_HIM.sub("", his[asked.end():]).strip()
    by = CLOSEST_TO.search(after)
    if by and not (re.search(r"(?:^|\s)to\s+$", after[:by.start("round")]) and TO_DO.match(by["round"])):
        return bare(after[:by.start()]) or bare(before), by["round"].strip()
    if bare(before) and bare(after):
        # "My gran's nearest Asda", and "the Asda nearest work".
        whose = before.casefold().startswith("my ") or re.search(r"(?:'s|s')$", before)
        return (bare(after), before) if whose else (bare(before), after)
    return bare(after) or bare(before), ""


def _names_town(words: str, town: str) -> bool:
    """Whether his own words have the whole name of a town in them, or its short name: "Stoke" is Stoke-on-Trent."""
    said = f" {' '.join(_town_words(words))} "
    names = {" ".join(_town_words(town)), " ".join(_short_town(_town_words(town)))} - TELLS_NOTHING - {""}
    return any(f" {name} " in said for name in names)


def _town_said(words: str, meant_in: str) -> str:
    """The town his own words have the place in: "in York", ", York", an address's, or the one Claude has it in if he said it."""
    by = IN_TOWN.search(words) or ADDRESS.fullmatch(words)
    # "The Asda in Example Road" has none, nor has "the walk in centre".
    if by and by["town"].split()[-1].capitalize() not in STREET_ENDS and not set(_town_words(by["town"])) <= TELLS_NOTHING:
        return by["town"]
    return meant_in if _names_town(words, meant_in) else ""


def _is_guess(words: str, place: Meant) -> bool:
    """Whether a name is one the quick answer made of other words than his, a town he said with them aside."""
    by = IN_TOWN.search(words) or ADDRESS.fullmatch(words)
    name = re.sub(r"(?:\s+in|,)\s*$", "", words[:by.start("town")], flags=re.IGNORECASE) if by else words
    # "Pharmacy" is what he said with "chemist".
    same_kind = place.what == "kind" and kind_types(name) and kind_types(name) == kind_types(place.name)
    return place.quick and not same_kind and not any(same_name(each, place.name) for each in (words, name))


def _is_sure(words: str, place: _End, by_road: Optional[float], agreed: bool = False) -> bool:
    """
    Whether Nova is sure that a place is the one he meant. Only then is a journey to it, or from it, told as certain, and
    a map opened: anything else is asked about first, by its name and its town. See Journeys._be_sure, which every
    answer goes through. There are these five reasons and no others.

    Args:
        words: The place as he said it.
        place: What it came to.
        by_road: How long the journey is, in metres, or None if that can't be had.
        agreed: Whether he has said yes today to this place for these words.
    """
    # Where only the way there is known, the straight line is no longer than that.
    away = by_road if place.away is None else place.away
    near = away is not None and away <= NEAR
    said = _town_said(words, place.meant_in)
    there = any(_names_town(said, part) for part in place.parts)
    if not agreed and (place.guessed or place.found and said and not there and not place.is_town):
        # Its name is a guess, or it is in another town than he said, near him or not.
        return False
    return bool(
        # Settled without a guess.
        agreed or any(plain.fullmatch(words) for plain in (POSTCODE, POINT, ADDRESS))
        # A town, however far.
        or place.is_town
        # Found by its name, near where he starts from or in the town he said.
        or place.found and (near or there or _names_town(words, place.town))
        # Nobody could look, but Claude put a name to it and it is no long way.
        or place.found is None and place.known and by_road is not None and by_road <= NEAR)


def _capitals(name: str) -> str:
    """
    A name as it's written, where it is as speech to text or Nova's own rules left it, all in small letters - but not
    "the station", which is no name.
    """
    if name != name.lower() or set(re.findall(r"\w+", name)) <= TELLS_NOTHING:
        return name
    if POSTCODE.fullmatch(name):
        return name.upper()
    return re.sub(r"[^\W\d_][\w']*", lambda word: word[0] if word[0] in SMALL_WORDS else word[0][0].upper() + word[0][1:], name)


def _spoken(name: str) -> str:
    """A name as speech to text writes it in an answer: small letters, "and" for "&", and no marks but an apostrophe."""
    return " ".join(re.sub(r"[^\w' ]", " ", name.lower().replace("&", " and ")).split())


def _in_full(name: str) -> str:
    """A name with its last word as it's said, where Google shortens a street's: "10 Example Rd"."""
    first, _, last = name.rpartition(" ")
    return f"{first} {STREETS.get(last, last)}" if first else name


def _apart(one: Tuple[float, float], other: Tuple[float, float]) -> float:
    """How far apart two points are by the straight line, in metres, near enough for a country's distances."""
    across = (one[1] - other[1]) * math.cos(math.radians((one[0] + other[0]) / 2))
    return math.hypot(one[0] - other[0], across) * 111195


def _parts(address: str) -> List[str]:
    """An address's parts, from the street or the like to the town, without the country and the postcode."""
    # Each part by itself, as a whole address may be longer than a place's name can be.
    parts = [_clean(part) for part in address.split(",")]
    if parts[-1] in ("UK", "United Kingdom"):
        parts.pop()
    while parts:
        # The postcode is after the town, or a part of its own.
        parts[-1] = AFTER_TOWN.sub("", parts[-1])
        if parts[-1]:
            break
        parts.pop()
    parts = [part for part in parts if part]
    return parts


def _in_small_letters(part: str) -> str:
    """A part of an address with what is all in capitals as it's written elsewhere: "MARKET PLACE". "BP" stays as it is."""
    loud = [word for word in part.split() if word.isupper() and word.isalpha()]
    if not any(len(word) > 3 for word in loud):
        return part
    return " ".join(word if word not in loud else word.lower() if word.lower() in SMALL_WORDS
                    else word if len(word) < 3 and word not in ("ST", "RD") else word.capitalize() for word in part.split())


def _street(part: str, name: str) -> str:
    """
    A street or a building of a shop's address as somebody would say it: with no number, unit or floor, and without the
    shop's name, which Google may have in it once more, in capitals.

    Args:
        part: The part of the address: "Unit 3 North Rd", "TESCO METRO MARKET PLACE".
        name: The shop's name.

    Returns:
        "North Road", "Market Place", or "" if nothing worth saying is left.
    """
    words = FLOOR.sub(" ", UNIT.sub(" ", part)).split()
    its_name = set(re.findall(r"[\w']+", name.casefold())) | SHOP_WORDS
    loud = [word for word in words if word.isupper() and word.isalpha() and len(word) > 1]
    calm = [word for word in words if word not in loud]
    if loud and calm and {word.casefold() for word in loud} <= {word.casefold() for word in calm} | its_name:
        # It says again what is there already.
        words = calm
    while words and words[0] in loud and words[0].casefold() in its_name:
        words = words[1:]
    while len(words) > 1 and words[-1].casefold() in SHOP_WORDS:
        words.pop()
    street = _in_full(_in_small_letters(re.sub(r"^\d+\w?(?:\s?[-\u2013/]\s?\d+\w?)?(?:\s+|$)", "", " ".join(words))))
    street = street.strip(" -&/")
    if not re.search(r"[^\W\d_]", street):
        return ""
    again = {word.casefold() for word in street.split()} <= its_name and street.split()[-1] not in STREET_ENDS
    return "" if again else street


def _where(address: str, name: str = "") -> Tuple[str, str, str]:
    """
    Which of a chain's branches one is, from its address as Google writes it: "2 Example Rd, Leeds LS1 1AA, UK".

    Args:
        address: The address.
        name: The shop's name, which isn't said again as a part of where it is.

    Returns:
        How that is said, " on Example Road", " at Example Retail Park" or " in Leeds", or "" if it can't be told. And
        the street or the like, and the town, each "" if there is none.
    """
    parts = _parts(address)
    if not parts:
        return "", "", ""
    town = _in_small_letters(parts[-1])
    if len(parts) == 1:
        return f" in {town}", "", town
    street = next(filter(None, (_street(part, name) for part in reversed(parts[:-1]))), "")
    if not street:
        return "", "", town
    return f" {'on' if street.split()[-1] in STREET_ENDS else 'at'} {street}", street, town


def _said_in_full(text: str) -> str:
    """
    What is said of where a place is with the street in full, for a call: "on High Street West" for Google's "at High St W". Only
    what is the end of a street after "on" or "at" is written out, so "St James Retail Park" stays as it is.
    """
    ends, ways = "|".join([*STREETS, *sorted(STREET_ENDS)]), "|".join([*COMPASS, *COMPASS.values()])
    street = rf" (?:at|on) ((?:St\. |[^,.])*?\S) ({ends})(?: ({ways}))?(?=[,.]|$| in )"
    return re.sub(street, lambda found: " ".join(filter(None, (
        " on", found[1], STREETS.get(found[2], found[2]), COMPASS.get(found[3], found[3])))), text)


def _plain_name(name: str, town: str) -> str:
    """
    A place's name without the parts between dashes which say nothing of it but its town: "Domino's Pizza" for "Domino's
    Pizza - Leeds - Central". "Example Police - Hitch Lane Police Station" has both of its, with a comma.
    """
    nothing = TELLS_NOTHING | set(_town_words(town)) | {"branch", "store"}
    parts = [part.strip() for part in re.split(r"\s+[-\u2013\u2014|]\s+", name) if part.strip()]
    telling = [part for part in parts if not set(re.findall(r"\w+", part.casefold())) <= nothing]
    return ", ".join(telling or parts[:1]) or name


def _station_name(name: str) -> str:
    """A station's name with the word, where Google has it by its town's alone: "Newcastle station"."""
    return name if re.search(r"\b(?:station|interchange)\b", name, re.IGNORECASE) else f"{name} station"


def _minutes(seconds: int) -> int:
    """A journey's seconds as minutes, rounded up, and never less than one."""
    return max(1, -(-int(seconds) // 60))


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
                 places_meant: Callable[[List[str], str, Callable[[List[Meant]], None]],
                                        Optional[List[Meant]]] = lambda heard, town, remember: None,
                 find_places: Optional[Callable[[str, Optional[Tuple[float, float]], int, int, bool],
                                                List[Found]]] = None,
                 find_number: Callable[[str], Optional[str]] = lambda place: None):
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
            places_meant: Asks Claude which places were meant by names speech to text wrote, given the town the user is
                in or "", and what remembers its careful answer, perhaps later. It gives what place_names.meant does -
                None if it couldn't say, as it never can by default.
            find_places: Google's place search, as google_places.search from its text on, or None with no key for it.
                Both may take some seconds, so they are called with no lock held.
            find_number: Google's phone number of a place, as google_places.phone_number from its place on. The same goes
                for it.
        """
        self.home = home
        self.calendar = calendar
        self.clock = clock
        self.store = store
        self.settings = settings
        self.goes_out = goes_out
        self.places_meant = places_meant
        self.find_places = find_places
        self.find_number = find_number
        # The places he has said yes to, by his words and what they came to, and the day he did.
        self._agreed: Dict[Tuple[str, str], date] = {}
        # What each name was meant as by Claude's careful answer, by its _zone_key and the town the user was in, in
        # small letters, for as long as the brain runs. Never saved, and never logged.
        self._came_to: Dict[Tuple[str, str], Meant] = {}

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

    def once_a_day(self, satellite: Optional[str], hint: str) -> str:
        """What the user could allow or switch on on his phone, or "" if it was said there today already."""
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

    def _search(self, text: str, near: Optional[Tuple[float, float]], radius: int, count: int,
                closest: bool = False) -> List[Found]:
        """
        Searches Google for places, and counts it.

        Args:
            text, near, radius, count, closest: As google_places.search has them.

        Raises:
            _Refused: If there is no key for it, this month's searches have reached SEARCHES_A_MONTH, or it failed.
        """
        if self.find_places is None:
            raise _Refused(NEEDS_PLACES)
        self._count("search_month", "searches", SEARCHES_A_MONTH, OVER_SEARCHES)
        try:
            return self.find_places(text, near, radius, count, closest)
        except (requests.RequestException, ValueError) as e:
            # The status says a key which Google won't take from it being down.
            status = getattr(getattr(e, "response", None), "status_code", "")
            logger.warning(f"Couldn't search Google for a place: {type(e).__name__} {status}".rstrip())
            raise _Refused(COULDNT_SEARCH) from e

    def _count(self, of_month: str, key: str, most: int, over: str) -> None:
        """
        Counts something asked of Google itself, before it's asked, as a journey is.

        Args:
            of_month, key: What the store has the month and the count by.
            most: The most in a month.
            over: What is said once there have been as many.

        Raises:
            _Refused: If there have.
        """
        month = _month()
        with self.store.lock:
            state = self.store.state
            count = max(0, state[key]) if state[of_month] == month else 0
            if count >= most:
                raise _Refused(over)
            self.store.keep(lambda new: new.update({of_month: month, key: count + 1}), f"count of {key}")

    def number_of(self, place: str, satellite: Optional[str], phone, known: Optional[_Trip] = None) -> Dict:
        """
        A place's phone number, for a call to it. The place is found as one of a journey's is, and he is asked which of two
        shops as he is there. Whether it is the one is never asked by itself, as he is always asked whether to call it, by
        its name, its town and its number: one Nova isn't sure of is said to be the nearest she found.

        Args:
            place: The place, as it was said.
            satellite: The phone's name.
            phone: The phone it was asked aloud at.
            known: The place of two which he has just said it is, as call_there's params have it. It isn't looked for again.

        Returns:
            Dict with 'success' and the 'message' to say, and if it may be called 'number', the number in its one form,
            and 'name', what the place is called. Or with 'ask_first', the answers to "Which one?". 'look_further' is True
            where there was no number to be had here and the web may have it.
        """
        try:
            to = known.to if known is not None else self._named_to_call(place)
        except _Refused as refused:
            return refused.answer
        try:
            trip = known if known is not None else self._found_to_call(to, satellite, phone)
            to = trip.to
            if known is None and to.smaller is not None and to.found:
                raise self._which_one(trip, "driving", None)
            # A sort of place in a town he named, "football pitches in Leeds", is the web's to tell, unless he wants the
            # closest one: with none named it is the closest to him. Nor is one which was found instead of what he named
            # asked about.
            is_one = to.google_id and to.found is not False and not (to.kind_in and _closest_of(to.activity) is None)
            written = self._number(to.google_id) if is_one else None
        except _Refused as refused:
            answer = refused.answer
            return ({**answer, "message": _said_in_full(answer["message"])} if answer.get("ask_first")
                    else {**answer, "look_further": True})
        # As somebody would say it, which Google's name with the branch and the town in it isn't.
        plain = _plain_name(to.its_name, to.town) if to.its_name else ""
        in_his_town = to.closest and _same_town(to.town, trip.town)
        if plain and (to.its_name in to.said or plain != to.its_name):
            # One he calls by the first part alone is said whole, as which police station it is matters.
            # Its name is its own, "Dr. Patel & Partners", and only what comes after it is where it is.
            before, _, after = to.said.partition(to.its_name)
            to = replace(to, said=f"{before}{plain}{_said_in_full(after)}" if to.its_name in to.said else plain)
        if to.closest and not to.its_name.casefold().startswith("the "):
            to = replace(to, said=to.said.removeprefix("the "))
        name = plain if to.closest else to.said.removesuffix(f", {to.town}") if to.town else to.said
        if not written:
            return {"success": False, "message": f"I couldn't find a number for {name if is_one else to.activity}.",
                    "look_further": True}
        sure = known is not None or _is_sure(to.activity, to, None, self._agreed.get(self._agreement(to)) == date.today())
        # Which he may not have meant to be the closest.
        any_near = to.kind_in is not None and CLOSEST.search(to.activity) is None
        called = to.said if in_his_town and (sure or any_near) else to.with_town
        if to.town and called.endswith(f", {to.town}"):
            called = f"{called.removesuffix(f', {to.town}')} in {to.town}"
        sentence = called[0].upper() + called[1:]
        number = national(written)
        if not may_call(number):
            said = written.strip() if number.startswith("+") else spoken(number)
            return {"success": False, "message": f"{sentence} is on {said}. I can't call that one, {DIAL_IT}"}
        if not sure or any_near:
            sentence = f"The nearest I found is {called}"
        return {"success": True, "message": f"{sentence}, {spoken(number)}.", "number": number, "name": name}

    def _named_to_call(self, place: str) -> _End:
        """
        The place he wants called, still to be found.

        Raises:
            _Refused: If it is none which could be, as "my dentist" and a zone of his aren't.
        """
        # "My GP" is no place of his own to add a zone for, but a surgery near him like "the doctors", whatever name that has.
        his = re.sub(r"^my\s+", "", place.strip(), flags=re.IGNORECASE)
        surgery = "doctor" in kind_types(his)
        to = self._place(his if surgery else place, WHICH_TO_CALL, NOT_CAUGHT_PLACE, unknown=lambda words: ONLY_PLACES_CALLED)
        if not to.named:
            raise _Refused(f"I don't have a number for {to.said}. Say what the place is called and I'll look it up.")
        return replace(to, kept=f"the closest {ARTICLES.sub('', to.kept)}") if surgery else to

    def _found_to_call(self, to: _End, satellite: Optional[str], phone) -> _Trip:
        """
        That place, found round where he is.

        Raises:
            _Refused: If it can't be.
        """
        if self.find_places is None:
            raise _Refused(NEEDS_PLACES_TO_CALL)
        here = phone.ask_where(name=True) if self.travels(satellite) else None
        town, near = self._round_here(satellite, phone, here)
        begin, to = self._put_right(_End(FROM_THE_PHONE), to, town, near)
        return _Trip(begin, to, town, asked={"place": to.activity}, tool="call_there")

    def _number(self, place: str) -> Optional[str]:
        """
        Asks Google for a place's phone number, and counts it.

        Raises:
            _Refused: If this month's have reached NUMBERS_A_MONTH, or it failed.
        """
        self._count("number_month", "numbers", NUMBERS_A_MONTH, OVER_NUMBERS)
        try:
            return self.find_number(place)
        except (requests.RequestException, ValueError) as e:
            status = getattr(getattr(e, "response", None), "status_code", "")
            logger.warning(f"Couldn't ask Google for a phone number: {type(e).__name__} {status}".rstrip())
            raise _Refused(COULDNT_LOOK_UP) from e

    def ask(self, place: str, mode: str = "driving", leave: bool = False, arrive_at: Optional[str] = None,
            satellite: Optional[str] = None, now: Optional[datetime] = None, day: Optional[str] = None,
            offer: bool = True, start: Optional[str] = None, phone=None, open_in: Optional[str] = None,
            settled: Collection[str] = (), known: Optional[_Trip] = None) -> Dict:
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
            known: The journey he has said yes to "Is that the one?" of, as journey_there's params have it. Nothing of
                where from and where to is then worked out again, nor how long it takes if that was a moment ago.

        Returns:
            Dict with 'success' and the 'message' to say - never a time to leave unless it was
            worked out - and 'ask_first', the Action which sets the reminder, if one is offered.
            At a phone 'question' is the offer to open the way there, with 'ask_first' what a yes does, and 'opens'
            the Action which opens it once the answer has been said, if that is what was asked. For a place a very
            long walk or cycle off it is "Is that the one?" instead, with the Action which gives all that on a yes.
        """
        now = (now or datetime.now()).astimezone()
        try:
            if mode not in HOME_MODES:
                raise _Refused("I can only work out journeys by car, on foot, by bike or by public transport.")
            if known is not None:
                trip = replace(known, sure=True)
                self._agreed.update({self._agreement(end): date.today() for end in (trip.start, trip.to) if end.named})
            else:
                trip = self._settle(place or "", start, leave, satellite, phone)
                asked = {"place": place, "mode": mode, "leave": leave, "arrive_at": arrive_at, "day": day, "start": start,
                         "open_in": open_in}
                trip = replace(trip, asked={name: value for name, value in asked.items() if value})
            answer = self._answer(trip, mode, leave, arrive_at, satellite, now, day, offer, phone, open_in, settled)
            if answer["message"] != ALREADY_THERE:
                answer["message"] = _with_note(answer["message"], trip.note)
        except _Refused as refused:
            answer = refused.answer
        # Claude has it word for word in its history, so he can ask about it: "how far was that one?"
        return answer

    def _settle(self, place: str, start: Optional[str], leave: bool, satellite: Optional[str], phone) -> _Trip:
        """
        Where a journey is from and to, each place said by name put right and found. Args as ask's.

        Raises:
            _Refused: If either can't be told.
        """
        to = self._place(place)
        begin = None if start is None or _zone_key(start) in HERE else self._place(start, WHERE_FROM, NOT_CAUGHT_FROM)
        by_name = to.named or begin is not None and begin.named
        # It is home, so the reminder to leave is watched for the traffic, which one from the phone can't be.
        leaves_home = begin is None and leave and phone is not None and phone.said_home
        here = None
        if phone is not None and self.travels(satellite) and (
                begin is None and not leaves_home or by_name and not (leaves_home and self._setting("town"))):
            # Its town is looked up only for a name to be put right by.
            here = phone.ask_where(name=True) if by_name else phone.ask_where()
        note, town = "", ""
        if leaves_home:
            begin = _End("zone.home")
        elif begin is None:
            begin, note = self._origin(satellite, phone, here)
        # And by the phone itself, so that a distance from there is one it can measure against.
        measured = leaves_home or begin.kept == FROM_THE_PHONE and begin.point is not None
        if by_name:
            town, near = self._round_here(satellite, phone, here)
            begin, to = self._put_right(begin, to, town, near)
        return _Trip(begin, to, town, measured=measured, note=note)

    def _answer(self, trip: _Trip, mode: str, leave: bool, arrive_at: Optional[str], satellite: Optional[str], now: datetime,
                day: Optional[str], offer: bool, phone, open_in: Optional[str], settled: Collection[str]) -> Dict:
        """What is said of a journey whose ends are settled. Args and what it gives as ask's."""
        begin, to = trip.start, trip.to
        if to.kept.casefold() == begin.kept.casefold() and begin.said:
            answer = {"success": True, "message": SAME_PLACE}
        elif to.kept == begin.kept and not to.named and phone is not None and open_in:
            # A phone which doesn't travel starts from home as Google is asked, and he may be anywhere.
            answer = {"success": True, "message": OPENING_IT, "opens": self._way_there(to, mode, open_in)}
        elif to.kept == begin.kept and not to.named:
            # "How long to get home?" from home: there's nothing to ask Google.
            answer = {"success": True, "message": ALREADY_THERE}
        elif trip.told and phone is not None and not begin.said and (open_in or not leave):
            # He has the time, so all that is left is the way there.
            metres = trip.found["metres"] if trip.measured else None
            answer = {"success": True, "message": OKAY, **self._offer_way(to, mode, metres, settled)}
            if open_in:
                answer = {"success": True, "message": OPENING_IT,
                          "opens": self._way_there(to, mode, open_in, metres)}
        elif phone is not None and open_in and not begin.said:
            answer = self._take_there(trip, mode, open_in)
        elif not leave or mode == "transit":
            found = self._google(trip, mode)
            words, metres = self._time_words(found, mode, trip.way), found["metres"]
            answer = {"success": True, "message": words + (NO_TRANSIT_TIME if leave else "")}
            if phone is not None and not begin.said:
                answer.update(self._offer_way(to, mode, metres if trip.measured else None, settled))
        else:
            answer = self._leave(trip, mode, arrive_at, day, satellite, now, offer)
            metres = answer.pop("metres", None)
            if phone is not None and not begin.said and SO_LEAVE_NOW in answer["message"]:
                answer.update(self._offer_way(to, mode, metres if trip.measured else None, settled))
        return answer

    @staticmethod
    def _to_say_yes_to(trip: _Trip) -> Action:
        """What a yes to "Is that the one?" does, or an answer to "Which one?"."""
        return Action(trip.tool, {**trip.asked, "known": trip})

    @staticmethod
    def _way_there(to: _End, mode: str, app: str = "best", metres: Optional[int] = None) -> Action:
        """
        What opens the way to a place: in Waze by car and in Google Maps by any other, unless an app was named. For a
        place which was searched for it has its point. For one known by its name alone it has the journey's metres, if
        they are from where the phone is: the phone finds the place by its name and tells it from another of that name
        by them.
        """
        if app not in JOURNEY_APPS:
            app = "waze" if mode == "driving" else "maps"
        params = {"place": to.said, "destination": to.kept, "mode": mode, "app": app}
        if to.point is not None:
            params.update(latitude=to.point[0], longitude=to.point[1])
        elif metres is not None and to.named:
            params["metres"] = metres
        return Action("open_journey", params)

    def _offer_way(self, to: _End, mode: str, metres: Optional[int], settled: Collection[str]) -> Dict:
        """
        The question whether to open the way there, for the end of an answer said at a phone. Nothing for one of the
        settled, as he would be asked it each time he wants to know how long he still has to go.
        """
        if to.kept.casefold() in settled:
            return {}
        opens = self._way_there(to, mode, metres=metres)
        return {"question": f"Shall I open it in {APP_NAMES[opens.params['app']]}?", "ask_first": opens}

    def _take_there(self, trip: _Trip, mode: str, app: str) -> Dict:
        """
        The answer to "take me to ...": the time in one short sentence, and the way opened once that is said. A
        time which can't be had doesn't keep it from being opened, as the map app works out its own - but a place
        Google finds no way to does.
        """
        metres = None
        try:
            found = self._google(trip, mode)
        except _Asks:
            raise
        except _Refused as refused:
            if refused.no_way:
                raise
            said = refused.answer["message"]
        else:
            metres = found["metres"] if trip.measured else None
            by = BY.get(mode, "")
            said = f"It's {format_duration(_minutes(found['seconds']) * 60)} {trip.way}{by}."
        opens = self._way_there(trip.to, mode, app, metres)
        return {"success": True, "message": said, "opens": opens}

    def open_way(self, place: str, destination: str, mode: str, app: str, phone,
                 satellite: Optional[str] = None, metres: Optional[int] = None, latitude: Optional[float] = None,
                 longitude: Optional[float] = None) -> Dict:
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
            latitude, longitude: The place's point, if it was searched for, or None.

        Returns:
            Dict with 'success' and the 'message' to say, and 'as_asked', True if nothing needs saying of it: it was
            simply opened in the app it was to be, which he sees, or he began to say something else to Nova.
        """
        spot = None if latitude is None or longitude is None else (latitude, longitude)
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
        hint = "" if opened["on_top"] else self.once_a_day(satellite, ALLOW_ON_TOP)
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

    def _place(self, words: str, none_said: str = WHERE_TO, not_caught: str = NOT_CAUGHT_WHERE,
               unknown: Callable[[str], str] = _unknown) -> _End:
        """
        Finds the place said, among Home Assistant's zones by name.

        An entity's id is refused before anything is looked up. Then a zone is found by its name, else by its
        name with or without the "house" of someone's ("my gran's house" is Gran's), else as home by what the
        user calls their own ("my house"), else by the calendar's word for the activity it is named as ("shift" is
        Work). Else words for one of the calendar's activities, and words which begin "my ", are refused, and any
        others are a place said by name, still to be put right.

        Args:
            words: The place, as it was said.
            none_said: What to answer if there is no place in the words.
            not_caught: What to answer if they are an entity's id.
            unknown: Gives what to answer to words for a place which only a zone could be, and which none is.

        Returns:
            The place: a zone, else the words cleaned of what mustn't go to Google.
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
                    return _End(zone["id"], zone["name"], zone["name"])
            for zone in zones:
                if _houseless(_zone_key(zone["name"])) == _houseless(tidy):
                    return _End(zone["id"], zone["name"], zone["name"])
            if _as_said(words) in OWN_HOME:
                name = next((zone["name"] for zone in zones if zone["id"] == "zone.home"), "Home")
                return _End("zone.home", name, name)
            # No zone is named so: the calendar's word for an activity ("shift") is the zone named as that
            # activity ("Work"). A zone's own name was tried first, so it always wins over a word.
            activity = self._activity_for_word(words)
            if activity is not None:
                for zone in zones:
                    if _zone_key(zone["name"]) == _zone_key(activity):
                        return _End(zone["id"], zone["name"], zone["name"])
                # The activity's calendar would still give its start, and sent to Google as words, "work" would be
                # a confident time to leave for wherever Google guessed, which never names the place.
                raise _Refused(unknown(words))
        if _as_said(words).startswith("my ") and not re.match(r"my (?:.*(?:'s|s'?) )?(?:nearest|closest) ", _as_said(words)):
            # "My gran's" is a place of the user's own, which only a zone can be: sent to Google as words, a
            # misheard one - "my grans" - would be a confident drive to the wrong place, said back as the same.
            raise _Refused(unknown(words))
        sent = journey_place(words)
        if not sent:
            raise _Refused(none_said)
        if ANY_ENTITY.fullmatch(sent.lower()):
            # An entity's id once what mustn't go to Google was cut from around it. Home Assistant's guard lets
            # a person's through as a start, for the user's own, so it is stopped here.
            raise _Refused(not_caught)
        return _End(sent, sent, sent, named=True)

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

    def at_home(self, satellite: Optional[str], said: Optional[bool] = None) -> bool:
        """
        Whether the user is at home at a satellite, so that the town he lives in is the one he is in.

        Args:
            satellite: The satellite.
            said: Whether it says that it's at home itself, or None for one which doesn't say.

        Returns:
            What it says. Else whether it stays in the house, or Home Assistant has him at home, if that can be asked.
        """
        if said is not None:
            return said
        return not self.travels(satellite) or self._person()[0]

    def _person(self) -> Tuple[bool, Optional[Dict]]:
        """Whether Home Assistant has the user at home, and his person there: False and None if that can't be told."""
        try:
            person = self.home.people()[0]
        except HOME_FAILURES + (IndexError,) as e:
            logger.warning(f"Couldn't tell whether the user is home: {type(e).__name__}")
            return False, None
        return person["state"] == "home", person

    def _round_here(self, satellite: Optional[str], phone, here: Optional[Dict]) -> Tuple[str, Optional[Tuple[float, float]]]:
        """
        The town the user is in, for Claude, and the point round which a place is searched for.

        Args:
            satellite: The satellite it was asked on.
            phone: The phone it was asked aloud at, or None.
            here: What the phone answered to where it is, or None if it wasn't asked or didn't answer.

        Returns:
            The town, or "" if it isn't known, as out of the house without a phone to ask it isn't: it needn't be the
            one he lives in. And where the phone is, or home for a user who is there, or where Home Assistant has him,
            or None.
        """
        at_home = not self.travels(satellite) or phone is not None and phone.said_home
        if here and "latitude" in here:
            return here.get("town") or (self._setting("town") if at_home else ""), (here["latitude"], here["longitude"])
        person = None
        if not at_home:
            at_home, person = self._person()
        if at_home:
            return self._setting("town"), self._spot("zone.home")
        return "", self._spot(person["id"]) if person else None

    def _spot(self, entity: str) -> Optional[Tuple[float, float]]:
        """
        Where a zone or the user's person is, to search for places round it: None if it can't be read, or places can't be
        searched for.
        """
        if self.find_places is None:
            return None
        try:
            return self.home.person_spot(entity) if entity.startswith("person.") else self.home.zone_spot(entity)
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't read where to look for a place near: {type(e).__name__}")
            return None

    def _put_right(self, begin: _End, to: _End, town: str, near: Optional[Tuple[float, float]]) -> Tuple[_End, _End]:
        """
        The ends of a journey, each which was said by name as the place that was meant, found if it can be.

        Args:
            begin: Where from.
            to: Where to.
            town: The town the user is in, or "".
            near: Where he is, or None.

        Returns:
            Both, one which Claude had no answer for as it was.

        Raises:
            _Refused: If the closest of a chain or a kind can't be found, or what it is to be close to.
        """
        ends = [end for end in (begin, to) if end.named]
        # What he wants the closest of, by his own words, for each end which is that, and the place it is to be close to.
        closest = {}
        for end in ends:
            parts = _closest_of(end.kept)
            if parts is not None:
                if not parts[0]:
                    raise _Refused(WHERE_TO)
                closest[end.kept] = self._to_be_close_to(*parts)
            elif re.match(r"the .", end.kept, re.IGNORECASE) and CLOSE_TO.search(end.kept):
                # "The Asda by my gran's" too, but not "the pub by the river", which may be its name.
                by = CLOSE_TO.search(end.kept)
                whose = self._place(by["round"])
                if not whose.named:
                    closest[end.kept] = ARTICLES.sub("", end.kept[:by.start()]).strip(), whose
        # What Claude is asked, by each end: his words, without the place which is asked about by itself.
        asked = {end.kept: f"the closest {closest[end.kept][0]}" if closest.get(end.kept, ("", None))[1] else end.kept
                 for end in ends}
        names = [*asked.values(), *(by.kept for _, by in closest.values() if by is not None and by.named)]
        meant = {words: self._known(words, town) for words in names}
        # One in numbers alone may be a point, which Claude is never given.
        heard = [words for words, place in meant.items() if place is None and not POSTCODE.fullmatch(words)
                 and any(char.isalpha() for char in words)]

        def remember(places: List[Meant]) -> None:
            self._came_to.update({(_zone_key(words), town.casefold()): place
                                  for words, place in zip(heard, places) if _clean(place.name)})

        answers = self.places_meant(heard, town, remember) if heard else None
        meant.update({words: place for words, place in zip(heard, answers or ()) if _clean(place.name)})

        def found(end: _End, start: Optional[Tuple[float, float]], near: Optional[Tuple[float, float]]) -> _End:
            place, by = meant[asked[end.kept]], None
            if end.kept in closest:
                what, by = closest[end.kept]
                guess = place is not None and _is_guess(what, place)
                place = self._as_closest(what, place, end.kept)
            elif place is None or place.one_place:
                return self._find(end, place, town, start, near)
            else:
                # Claude takes it for a chain or a kind, which his words don't say.
                guess = _is_guess(ARTICLES.sub("", end.kept), place)
                place, close = self._as_closest(place.name, place, end.kept), CLOSE_TO.search(end.kept)
                by = self._place(close["round"]) if close else None
            if self.find_places is None:
                raise _Refused(NEEDS_PLACES)
            if by is not None:
                by = self._find(by, meant.get(by.kept), town, near, near) if by.named else replace(by, point=self._spot(by.kept))
            elif begin.said and end is to:
                # The closest one to where he sets off, which he needn't be at.
                by = begin
            if by is not None and by.point is None and not place.town:
                # One close to where he is now would be said as if it were the one he asked for.
                raise _Refused(f"I couldn't find {by.said} to look round.")
            return self._closest(replace(end, guessed=guess), place, town, start, near if by is None else by.point, None if by is begin else by)

        if begin.named:
            begin = found(begin, near, near)
        elif begin.said and to.named:
            begin = replace(begin, point=self._spot(begin.kept))
        if to.named:
            start = begin.point if begin.said else near
            to = found(to, start, start or near)
        # A zone goes to Google Maps as what it is.
        return begin if begin.named or not begin.said else replace(begin, point=None), to

    def _to_be_close_to(self, what: str, by: str) -> Tuple[str, Optional[_End]]:
        """What he wants the closest of, and the zone or the place by name it is to be close to, None for himself."""
        if not by:
            return what, None
        whose = self._place(by)
        if whose.named:
            # "Grans nearest Asda", without the apostrophe, reads as the Gran's nearest to Asda.
            other = self._place(what)
            if not other.named:
                return by, other
        return what, whose

    @staticmethod
    def _as_closest(words: str, place: Optional[Meant], said: str) -> Meant:
        """
        What is wanted the closest of, where his own words say closest. It is that whatever Claude made of it: sent to
        Google Maps as a place's name, "the closest az dar" is somewhere on the other side of the world.

        Args:
            words: What he wants, by his words.
            place: Claude's answer, or None if there was none.
            said: All of his words. Only a town which is in them counts: one Claude gave by itself is of some other place.
        """
        in_town = IN_TOWN.search(said)
        if in_town:
            words = IN_TOWN.sub("", words).strip() or words
        name = place.name if place is not None else words
        parts = _closest_of(name)
        name = parts[0] if parts and parts[0] else name
        town = in_town["town"].strip() if in_town else place.town if place is not None and _names_town(said, place.town) else ""
        # Not known for a chain or a kind it is taken for a chain, so what is found with another name is asked about. But
        # his own word for a kind says that it is one.
        what = "chain" if place is None or place.one_place else place.what
        if kind_types(words) and what == "chain":
            name, what = ARTICLES.sub("", words), "kind"
        if what == "chain":
            name = with_his_word(name, words)
        return Meant(_capitals(name) if what == "chain" else name, _capitals(town), "", what)

    def _known(self, words: str, town: str) -> Optional[Meant]:
        """What a name was meant as, if that needs no asking: Claude's before, or with its town after a comma."""
        name, _, there = words.rpartition(",")
        there = there.strip()
        # A town has no number in its name, as the end of "Flat 2, 10 Example Road" has, and is no street.
        if (name and there and _closest_of(words) is None and limit_problem("journeys", "town", there) is None
                and there.split()[-1].capitalize() not in STREET_ENDS):
            # Put right by Claude's journey tool, which gives the town only where the user did.
            return Meant(name.strip(), there, "", "place")
        return self._came_to.get((_zone_key(words), town.casefold()))

    def _find(self, end: _End, place: Optional[Meant], town: str, start: Optional[Tuple[float, float]],
              near: Optional[Tuple[float, float]]) -> _End:
        """
        An end of a journey as the one place it was meant as: by Google's place search, or else by its right name.

        Args:
            end: The end, as it was heard.
            place: What it was meant as, or None if Claude couldn't say, and the words he said are looked for.
            town: The town the user is in, or "", which goes without saying.
            start: Where the journey starts, or None if that isn't known.
            near: Where to look round, or None.
        """
        # Claude gives a name back as it was where it knows no place by it.
        known = place is not None and (bool(place.town or place.county) or place.what == "town"
                                       or _zone_key(place.name) != _zone_key(end.kept))
        place = place or Meant(end.kept, "", "", "place")
        its_own = place.what == "town" or same_name(place.name, place.town)
        area = place.county if its_own else place.town or place.county
        name, whole = _clean(place.name), _clean(", ".join(filter(None, (place.name, area))))
        said_town = _town_said(end.activity, place.town)
        # Claude's town is a guess where it wasn't told his, and the best known place of a name is in London. So Google
        # Maps isn't sent there, and it is never said: that is for his own word and for what was found.
        kept = whole if its_own or said_town or town else name
        end = replace(end, kept=kept or end.kept, said=_capitals(_in_full(name)) or end.said, known=known,
                      town=_clean(place.town) if said_town and not its_own else "", meant_in=place.town,
                      is_town=place.what == "town", guessed=_is_guess(end.activity, place))
        if ANY_ENTITY.fullmatch(end.kept.lower()):
            return replace(end, kept=end.activity, said=end.activity)
        station = station_type(place.name, place.town)
        # Whether his own words say station and nothing else, but for a town.
        any_station = bool(station) and station_type(end.activity, said_town) == station

        def fits(each: Found) -> bool:
            # It has the name. "The station" is a railway one, which may be called by its town alone. And a town is a
            # town, and not what is called after it.
            return ((not station or station in each.types) and (each.is_town or not end.is_town)
                    and (has_the_name(place.name, each.name, place.town) or station and _same_town(each.name, place.town)))

        # By its name alone first, round where he is, as Google passes that over for a town in the words. Only where there
        # is none near is Claude's town asked for, or where he said one, or is nowhere that is known.
        alone = near is not None and not its_own and not said_town and name != whole
        fitting, stations, looked = [], [], False
        texts = ([name] if alone else []) + [whole or end.kept]
        if any_station and near is not None and not said_town:
            texts.append(ANY_STATION[station])
        for text in texts:
            by_type = text in ANY_STATION.values()
            try:
                found = self._search(text, near, CLOSE if by_type else WIDEST, MOST_FOUND,
                                     closest=by_type) if self.find_places is not None else None
            except _Refused:
                # Google Maps takes the name as well.
                found = None
            looked = looked or found is not None
            found = [each._replace(name=_in_full(each.name)) for each in found or ()]
            stations += [each for each in found if station in each.types]
            # Where none has the name, "the station" is the nearest there is.
            fitting += stations if by_type else [each for each in found if fits(each)]
            if any(_apart(near, each.spot) <= NEAR for each in fitting if near is not None):
                break

        def fit(each: Found) -> Tuple[bool, ...]:
            its, said = _parts(each.address), _town_said(end.activity, place.town)
            return (any(_names_town(said, part) for part in its), same_name(place.name, each.name),
                    start is not None and _apart(start, each.spot) <= NEAR, any(_same_town(part, place.town) for part in its))

        # Of two which fit as well, "the station" is the nearer one.
        if any_station and start is not None:
            fitting.sort(key=lambda each: _apart(start, each.spot))
        one = max(fitting, key=fit, default=None)
        if one is not None and any_station and (said_town or start is not None and _apart(start, one.spot) <= min(
                _apart(start, each.spot) for each in stations)):
            # The nearest station is what "the station" says, whichever name Claude has for it.
            end = replace(end, guessed=False)
        if one is not None:
            its_name = _station_name(one.name) if station else one.name
            its_name = place.name if is_long_for(one.name, place.name) else its_name
            there = _clean(_where(one.address)[2]) or end.town
            if there and not end.is_town and not (end.kept == whole and _same_town(there, place.town)):
                # It goes by the town it is in, whichever Claude took that to be.
                end = replace(end, kept=_clean(f"{place.name}, {there}"))
            end = replace(end, said=_capitals(_clean(its_name)) or end.said, town=there, parts=tuple(_parts(one.address)),
                          point=one.spot, google_id=one.id, its_name=_clean(one.name),
                          is_town=end.is_town or one.is_town and same_name(place.name, one.name),
                          away=_apart(start, one.spot) if start else None)
        end = replace(end, found=one is not None if looked else None)
        # A town goes by its name, and a place in the town he is in without that.
        if (end.town and not end.is_town and not _same_town(end.town, town) and not same_name(end.town, end.said)
                and not (station and _names_town(end.said, end.town))):
            end = replace(end, said=f"{end.said}, {end.town}")
        return end

    def _closest(self, end: _End, place: Meant, town: str, start: Optional[Tuple[float, float]],
                 near: Optional[Tuple[float, float]], by: Optional[_End]) -> _End:
        """
        The closest of a chain or a kind, by the straight line to it.

        Args:
            end, place, town, start: As _find's.
            near: What it is to be close to: where the journey starts, or another place's point.
            by: That other place, or None.

        Raises:
            _Refused: If there is none, or nothing to look round.
        """
        there = place.town or ("" if near else town)
        if near is None and not there:
            raise _Refused(WHERE_ARE_YOU)
        wanted = asked_for(place.name) if place.what == "chain" else None
        found = self._all_close(place, wanted.chain if wanted and wanted.by_size else place.name, there, near)
        fits = True
        if place.town:
            # Google gives those of the next town as well.
            its = [each for each in found if any(_names_town(place.town, part) for part in _parts(each.address))]
            found, fits = its or found, bool(its)
        elif near is not None:
            found = [each for each in found if _apart(near, each.spot) <= NEAR]
        if not found:
            what = _clean(place.name)
            if place.what == "kind":
                some = "any" if not kind_types(what) or what.endswith("s") else "an" if what[0].lower() in "aeiou" else "a"
                what = f"{some} {what}"
            where = f"in {_clean(place.town)}" if place.town else f"near {by.said}" if by else "near you"
            raise _Refused(f"I couldn't find {what} {where}.")

        def away(each: Found) -> float:
            return _apart(near, each.spot) if near is not None else 0.0

        # Nor is it the one if what it is to be close to may be another place.
        sure_of_by = by is None or not by.named or _is_sure(by.activity, by, None)
        one, small = min(found, key=away), None
        if place.what == "chain":
            its = {each: shop(place.name, each.name, each.types) for each in found}
            own = [each for each in found if its[each] and its[each].kind != "other"]
            if wanted and not (wanted.by_size and own):
                # "Big Yellow" is the whole of a chain's name, where there is one of that.
                own += [each for each in found if is_asked_for(wanted, each.name, each.types)]
                near_him = own
            else:
                near_him = [each for each in own if its[each].kind == "big" and away(each) <= BIG_WITHIN]
                small = min((each for each in own if its[each].kind == "small"), key=away, default=None)
            chains = own or [each for each in found if its[each] or wanted and shop(wanted.chain, each.name, each.types)]
            one, fits = min(near_him or chains or found, key=away), fits and bool(own)
            if small is not None and not (near_him and near is not None and sure_of_by and away(small) < away(one) / 2
                                          and away(one) - away(small) >= NEARER_BY):
                small = None

        def as_end(each: Found) -> _End:
            name = _clean(each.name) or _clean(place.name)
            where, street, part = _where(each.address, name)
            said = f"{'' if name.lower().startswith('the ') else 'the '}{name}"
            if place.what == "kind" and "train_station" in kind_types(place.name):
                said = _station_name(name)
            if by is not None:
                said, where = f"{said} nearest to {by.said}", f",{where}" if where else ""
            said += where
            if part and (by is not None or place.town) and not _same_town(part, town) and part not in where:
                said += f", {part}"
            return replace(end, kept=_clean(", ".join(filter(None, (name, street, part)))), said=said, point=each.spot,
                           google_id=each.id, its_name=name, kind_in=place.town if place.what == "kind" else None, closest=True, short=_clean(place.name), town=part, parts=tuple(_parts(each.address)), found=fits and sure_of_by,
                           away=_apart(start, each.spot) if start else None)

        if small is None:
            return as_end(one)
        sort, chain = its[small].called, _clean(place.name)
        named = f"{sort} {chain}" if sort == "Little" else f"{chain} {sort}" if sort else f"small {chain}"
        return replace(as_end(one), smaller=replace(as_end(small), short=named, sort=sort))

    def _all_close(self, place: Meant, name: str, there: str, near: Optional[Tuple[float, float]]) -> List[Found]:
        """
        Those of a chain or a kind which are about. For a chain Google is asked in two ways at once: for the closest,
        which may all be cash machines and small shops, and for those which fit the words best, which are the big ones. For
        a kind Google has a type for only those of the type count, and the second is asked where the first has none.

        Args:
            place: What is wanted.
            name: What the closest are looked for by: its name, without a "big" which no shop is called.
            there: The town to look in, or "".
            near: Where to look round, or None, which Google can't order by.

        Raises:
            _Refused: If no search could be made.
        """
        both = [(name, True), (place.name, False)] if near is not None else [(name, True)]
        ways = both if place.what == "chain" else both[:1]
        types = set(kind_types(place.name)) if place.what == "kind" else set()

        def one_way(way: Tuple[str, bool]) -> Union[List[Found], _Refused]:
            try:
                return self._search(f"{way[0]}, {there}" if there else way[0], near, CLOSE, MOST_CLOSE, closest=way[1])
            except _Refused as refused:
                return refused

        with ThreadPoolExecutor(len(ways), thread_name_prefix="places") as pool:
            answers = list(pool.map(one_way, ways))
        if types and isinstance(answers[0], list):
            def of_type(some: List[Found]) -> List[Found]:
                return [each for each in some if is_of(types, each)]

            some = of_type(answers[0])
            if some or len(both) == 1:
                return some
            second = one_way(both[1])
            if isinstance(second, _Refused):
                raise second
            return of_type(second)
        lists = [answer for answer in answers if isinstance(answer, list)]
        if not lists:
            raise answers[0]
        # Both give many of the same.
        return list({(each.name, each.spot): each for some in lists for each in some}.values())

    def _origin(self, satellite: Optional[str], phone, here: Optional[Dict]) -> Tuple[_End, str]:
        """
        Where the journey starts, and what's to be said of that.

        Args:
            satellite: The satellite it was asked on.
            phone: The phone it was asked aloud at, if it can say where it is, or None.
            here: What it answered to that, or None if it didn't.

        Returns:
            Home, or where the user is on a satellite which travels: the point the phone says, else
            their person's id. And a sentence, or nothing: that it is from where they were a while ago, and that
            they could allow location, both only at a phone.
        """
        if not self.travels(satellite):
            return _End("zone.home"), ""
        if here and "latitude" in here:
            return _End(FROM_THE_PHONE, point=(here["latitude"], here["longitude"])), ""
        hint = self.once_a_day(satellite, ALLOW_LOCATION) if here and here["problem"] == "refused" else ""
        try:
            people = self.home.people()
            if (phone is None and satellite not in self.store.get("travelling")
                    and (not people or people[0]["state"] == "home")):
                # One which nobody has switched on, with the user at home, or nobody in Home Assistant to follow:
                # it is home, and its reminders to leave go on being watched for the traffic.
                return _End("zone.home"), ""
            person = people[0]["id"]
        except HOME_FAILURES + (IndexError,) as e:
            logger.warning(f"Couldn't tell where the user is: {type(e).__name__}")
            raise _Refused(f"{WHERE_ARE_YOU} {hint}".strip()) from e
        old = self._old_place(person) if phone is not None else ""
        return _End(person), f"{old} {hint}".strip()

    def _old_place(self, person: str) -> str:
        """That Home Assistant's place for the user is an old one, as a sentence, or "" if it isn't or can't be told."""
        try:
            seen = self.home.person_seen(person)
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't tell how old the user's place is: {type(e).__name__}")
            return ""
        age = 0 if seen is None else clock_time.time() - seen
        return f"That's from where you were {format_duration(int(age // 60) * 60)} ago." if age > OLD_PLACE else ""

    def _google(self, trip: _Trip, mode: str, departure: Optional[str] = None) -> Optional[Dict]:
        """
        A journey through look, its failures made into the answers which say so - or as it was a moment ago. Every
        answer comes through here, so it is where he is asked about a place Nova isn't sure of. With a departure, which
        is only asked once that is settled, no journey is None and not an answer.
        """
        if departure is None and trip.found is not None and clock_time.monotonic() - trip.found_at < TIME_STANDS:
            return trip.found
        try:
            found = self.look(trip.start.asked, trip.to.asked, mode, departure)
        except (OverCap, NoJourneys, NotAllowed, ValueError, requests.RequestException) as e:
            failure = self._failure(e)
            self._be_sure(trip, mode, None)
            raise failure from e
        if departure is None:
            if found is None:
                raise _Refused(f"I couldn't find a way {trip.way}.", no_way=True)
            self._be_sure(trip, mode, found)
        return found

    @staticmethod
    def _agreement(end: _End) -> Tuple[str, str]:
        """What a yes to a place is remembered by: his words and what they came to."""
        return _zone_key(end.activity), end.kept.casefold()

    def _be_sure(self, trip: _Trip, mode: str, found: Optional[Dict]) -> None:
        """
        Lets a journey be told as certain, and its way be opened, only if Nova is sure of both its places - see _is_sure -
        and asks about them otherwise, by their names and their towns. So it does about a place by name which is a very
        long walk or cycle off, as another of the name was most likely meant.

        Args:
            trip: The journey.
            mode: How they travel.
            found: How long it is, or None if that can't be had.

        Raises:
            _Asks: With the question, and the Action a yes to it runs.
            _Refused: If it is so far to words which are no place that nobody meant that.
        """
        named = [end for end in (trip.to, trip.start) if end.named]
        if trip.sure or not named:
            return
        length = None if found is None else found["metres"]
        agreed = [self._agreed.get(self._agreement(end)) == date.today() for end in named]
        unsure = [end for end, yes in zip(named, agreed) if not _is_sure(end.activity, end, length, yes)]
        nowhere = next((end for end in unsure if not end.known and not end.closest and not end.found), None)
        if nowhere is not None and length is not None and length > ABSURD.get(mode, ABSURD_ELSE):
            raise _Asks(f"I don't know a place called {nowhere.said}. {WHERE_TO}")
        long = not agreed[0] and found is not None and found["seconds"] > TOO_LONG.get(mode, math.inf)
        if not unsure and not long and trip.to.smaller is None:
            return
        if trip.to.smaller is not None and trip.to.found and not set(unsure) - {trip.to}:
            asked = self._which_one(trip, mode, found)
            if asked is not None:
                raise asked
            if not unsure and not long:
                return
        ends = unsure or named[:1]
        asks = ends[0].with_town + (f", from {ends[1].with_town}" if len(ends) > 1 else "")
        far = "" if found is None else (f"{self._distance(found['metres'])}, {format_duration(_minutes(found['seconds']) * 60)}"
                                        f"{BY.get(mode, ' by car')}")
        known = trip if found is None else replace(trip, found=found, found_at=clock_time.monotonic())
        raise _Asks(f"The nearest I found is {asks}{far}.{IS_THAT_IT}", success=True, ask_first=self._to_say_yes_to(known))

    def _which_one(self, trip: _Trip, mode: str, found: Optional[Dict]) -> Optional[_Asks]:
        """
        The question which of a chain's shops he means: the closest big one, or a small one which is a lot nearer.

        Args:
            trip: The journey to the big one.
            mode: How they travel.
            found: How long that is, or None if it can't be had.

        Returns:
            The question to raise, with what each answer to it does. None if he is at the small one hardly sooner.
        """
        big, small = replace(trip.to, smaller=None), trip.to.smaller
        by_small = None
        if found is not None:
            try:
                by_small = self.look(trip.start.asked, small.asked, mode)
            except (OverCap, NoJourneys, NotAllowed, ValueError, requests.RequestException) as e:
                self._failure(e)
        if by_small is not None and not (by_small["seconds"] < found["seconds"] * SOONER_THAN
                                         and found["seconds"] - by_small["seconds"] >= SOONER_BY):
            return None
        times = [format_duration(_minutes(each["seconds"]) * 60) if each else "" for each in (found, by_small)]
        # Each as it is said, " on Example Road", and its street alone, or its town where there is none.
        places = [_where(", ".join(end.parts), end.kept.partition(",")[0]) for end in (big, small)]
        where = [said for said, _, _ in places]
        there = big.said.partition(" nearest to ")[2].partition(",")[0]
        message = f"The closest big {big.short}{f' to {there}' if there else ''} is"
        parts = [part for part in (where[0].strip(), f"{times[0]}{BY.get(mode, '')}" if times[0] else "") if part]
        message += f" {', '.join(parts) or 'further off'}."
        article = "an" if small.short[0].lower() in "aeiou" else "a"
        message += f" There's {article} {small.short}{where[1]}, {f'{times[1]} away' if times[1] else 'which is closer'}.{WHICH_ONE}"
        now = clock_time.monotonic()

        def goes_on(end: _End, how_long: Optional[Dict]) -> Action:
            return self._to_say_yes_to(replace(trip, to=end, found=how_long, found_at=now, told=how_long is not None))

        streets = [_spoken(street or part) for _, street, part in places]
        names = [_spoken(end.kept.partition(",")[0]) for end in (big, small)]
        chain = _spoken(big.short)
        firsts = ["big", "bigger", "biggest", "large", "larger", "largest", "main", "normal", "proper", "superstore", "supermarket",
                  "first", "further", "farther", "furthest", f"big {chain}", chain, names[0]]
        seconds = ["small", "smaller", "smallest", "little", "second", "closer", "closest", "nearer", "nearest", _spoken(small.sort),
                   _spoken(small.short), names[1], *(["petrol station"] if "petrol" in names[1] else [])]
        if streets[0] != streets[1]:
            firsts.append(streets[0])
            seconds.append(streets[1])
        answers = tuple((WHICH_SAID.format(words="|".join(re.escape(each) for each in words if each), chain=re.escape(chain)), action)
                        for words, action in ((firsts, goes_on(big, found)), (seconds, goes_on(small, by_small))))
        again = f"Which one, the big one or the {small.sort or 'small one'}?"
        return _Asks(message, success=True, ask_first=WhichOne(answers, again))

    def _distance(self, metres: int) -> str:
        """
        A distance as it's said after a comma, ", 6.4 miles": to a tenth under 10, else whole, in the unit chosen. Nothing
        for one under a tenth, as "0 miles" is no distance.
        """
        singular, plural, size = UNITS[self._setting("distance_unit")]
        far = metres / size
        if far < 0.1:
            return ""
        far = round(far) if far >= 10 else round(far, 1)
        # Nine point nine five is ten, and six point oh isn't something to say.
        number = f"{far:.0f}" if far == int(far) else f"{far:.1f}"
        return f", {number} {singular if far == 1 else plural}"

    def _time_words(self, found: Dict, mode: str, way: str) -> str:
        """A journey's time, its distance, and if the traffic's heavy, which it was said as it is now."""
        duration = format_duration(_minutes(found["seconds"]) * 60)
        if mode == "transit":
            return f"Public transport {way} takes {duration}."
        return f"The {NOUNS[mode]} {way} is {duration}{self._distance(found['metres'])}." \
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

    def _leave(self, trip: _Trip, mode: str, arrive_at: Optional[str], day: Optional[str],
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
                found = self._next_start(trip.to.activity, now, on)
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
        start, way = trip.start.said, trip.way
        if arrival is None:
            return {"success": True, "message": before + self._time_words(found, mode, way) + after}
        minutes, buffer = _minutes(found["seconds"]), timedelta(minutes=self._setting("buffer_minutes"))
        # Made local again after the sum, which keeps the arrival's offset: across a clock change that is an hour out
        # of what the clock will show, so the time said, and asked of Google, would be one which doesn't come.
        leave_by = (arrival - timedelta(minutes=minutes) - buffer).astimezone().replace(second=0, microsecond=0)
        about = ""
        if mode == "driving" and leave_by - now >= timedelta(minutes=self._setting("watch_minutes")):
            # Too far off for the traffic now to say much: how it's expected to be at the time of leaving.
            forecast = self._google(trip, mode, f"{leave_by:%H:%M}")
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
            leaving = "" if trip.start.kept == "zone.home" else trip.start.called
            rings = self.clock.reminder_due(_label(trip.to.called, leaving))
            if rings is not None and rings <= arrival.timestamp():
                set_for = _when(datetime.fromtimestamp(rings).astimezone(), now)
                answer["message"] += f" Your reminder's set for {set_for}."
                return answer
            # No point is kept for a reminder: neither the user's, of which it needs no more than that it was theirs,
            # nor a place's which was searched for.
            params = {"place": trip.to.called, "destination": trip.to.kept, "origin": trip.start.kept, "mode": mode,
                      "arrive": arrival.timestamp(), "leave_by": leave_by.timestamp(),
                      "watch": mode == "driving" and trip.start.kept == "zone.home"}
            if leaving:
                params["start"] = leaving
            if trip.to.closest or trip.start.closest:
                params["his_alone"] = True
            answer["message"] += OFFER
            answer["ask_first"] = Action("set_leave_reminder", params)
        return answer

    def remind(self, place: str, destination: str, origin: str, mode: str, arrive: float, leave_by: float,
               watch: bool, satellite: Optional[str] = None, now: Optional[datetime] = None, start: str = "",
               his_alone: bool = False) -> Dict:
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
            his_alone: Whether it is private though it is from home, as for the closest of a chain or a kind.

        Returns:
            Dict with 'success' and the 'message' to say: "I'll remind you at 8:15." - or the
            clock's own refusal, a clash or a satellite which is gone, as it was given. 'private'
            is True on one from where the user is: when it rings, less the arrival, is how far away they are, and it
            stands in the clock's list for as long as it waits.
        """
        now = (now or datetime.now()).astimezone()
        private = his_alone or origin == FROM_THE_PHONE or origin.startswith("person.")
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
