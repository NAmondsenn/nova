"""
Journeys Test
Working out how long a journey takes and when to leave for it, with a fake Home Assistant which notes every
journey asked of it and answers as each test says, a fake calendar and a real ChoiceStore in a temporary
folder - so nothing ever asks Google. The places are made up: Work, Uni, Gran's and the Metrocentre.
"""

import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

from voice_assistant import clock as clock_module
from voice_assistant import journeys
from voice_assistant.actions import Action, Choice
from voice_assistant.choices import ChoiceStore
from voice_assistant.clock import Clock
from voice_assistant.clock_words import format_duration, spoken_clock_time
from voice_assistant.config import Config
from voice_assistant.google_calendar import NotSignedIn, SignInNeeded
from voice_assistant.google_places import Found
from voice_assistant.home_assistant import CANT_REACH, NoJourneys, NotAllowed
from voice_assistant.journeys import JOURNEY_DEFAULTS, JourneyWatcher, Journeys, OverCap
from voice_assistant.place_names import Meant

ZONES = [{"id": "zone.home", "name": "Home"}, {"id": "zone.work", "name": "Work"},
         {"id": "zone.uni", "name": "Uni"}, {"id": "zone.grans", "name": "Gran's"}]
# A drive of 24 minutes over 10,300 metres - 6.4 miles - which Google says is 20 minutes on a clear road.
DRIVE = {"seconds": 1440, "clear_seconds": 1200, "metres": 10300}
SETTINGS = {"buffer_minutes": 10, "reminder_minutes": 5, "check_every_minutes": 5, "watch_minutes": 45,
            "change_minutes": 5, "heavy_minutes": 5, "heavy_percent": 20, "monthly_requests": 3000,
            "distance_unit": "miles", "town": "", "place_model": "claude-opus-5-5"}


def at(year, month, day, hour, minute=0, second=0):
    """A local time on the machine, which is Europe/London or UTC when the tests run."""
    return datetime(year, month, day, hour, minute, second).astimezone()


# A Wednesday morning.
EIGHT = at(2026, 11, 18, 8)
SEVEN = at(2026, 11, 18, 7)


class FakeHome:
    """Home Assistant as far as journeys goes: zones, people, and a journey which is whatever it's given."""

    def __init__(self, answer=DRIVE, zones=ZONES, people=None):
        self.answer = answer
        self.zone_list = zones
        self.people_list = [{"id": "person.sam", "name": "Sam", "state": "home", "devices": []}] if people is None \
            else people
        self.asked = []

    def zones(self):
        if isinstance(self.zone_list, Exception):
            raise self.zone_list
        return list(self.zone_list)

    def people(self):
        if isinstance(self.people_list, Exception):
            raise self.people_list
        return list(self.people_list)

    def journey(self, origin, destination, mode="driving", departure=None):
        self.asked.append((origin, destination, mode, departure))
        answers = self.answer if isinstance(self.answer, list) else [self.answer]
        answer = answers[min(len(self.asked), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeCalendar:
    """The calendar's activities, and each one's events as a test gives them."""

    def __init__(self, events=(), activities=("Work",), failure=None):
        self.event_list = list(events)
        self.names = activities
        self.failure = failure
        self.read = []

    def calendars(self):
        if self.failure:
            raise self.failure
        return []

    def activity_calendars(self):
        return {name.lower(): {"id": f"{name.lower()}-id", "name": name} for name in self.names}

    def activity_words(self):
        words = {name.lower(): name.lower() for name in self.names}
        words.update({"shift": "work", "shifts": "work"} if "Work" in self.names else {})
        words.update({"lectures": "uni", "classes": "uni"} if "Uni" in self.names else {})
        return words

    def events(self, first, days, calendar_ids=None):
        self.read.append((first, days, calendar_ids))
        return list(self.event_list)


def event(start, all_day=False, summary="Shift"):
    return {"summary": summary, "start": start, "end": None, "all_day": all_day, "calendar": "Work",
            "calendar_id": "work-id"}


@pytest.fixture
def store(tmp_path):
    return ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS)


class NoReminders:
    """A clock with no reminder waiting, which is all an ask ever asks of one."""

    def reminder_due(self, label):
        return None


def make(store, home=None, calendar=None, clock=True, settings=None, **kwargs):
    """Journeys over fakes; the clock is only ever asked whether a reminder to leave is waiting."""
    settings = dict(SETTINGS, **(settings or {}))
    return Journeys(home or FakeHome(), calendar, NoReminders() if clock else None, store, lambda: settings, **kwargs)


def ask(journey, place, mode="driving", now=EIGHT, **kwargs):
    return journey.ask(place, mode, now=now, **kwargs)


def work_at(start):
    return FakeCalendar([event(start)])


# --- The words of a journey time.


@pytest.mark.parametrize("mode,words", [
    ("driving", "The drive to Work is 24 minutes, 6.4 miles."),
    ("walking", "The walk to Work is 24 minutes, 6.4 miles."),
    ("cycling", "The cycle to Work is 24 minutes, 6.4 miles."),
])
def test_a_journey_time_says_the_way_the_time_and_the_distance(store, mode, words):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home), "work", mode)
    assert answer == {"success": True, "message": words}
    # Cycling is Home Assistant's bicycling.
    assert home.asked == [("zone.home", "zone.work", "bicycling" if mode == "cycling" else mode, None)]


def test_public_transport_gives_a_time_and_no_distance(store):
    home = FakeHome({"seconds": 2100, "clear_seconds": None, "metres": 9000})
    assert ask(make(store, home), "uni", "transit") == {"success": True, "message": "Public transport to Uni takes 35 minutes."}
    assert home.asked == [("zone.home", "zone.uni", "transit", None)]


def test_public_transport_asked_when_to_leave_says_it_cant(store):
    home = FakeHome({"seconds": 2100, "clear_seconds": None, "metres": 9000})
    calendar = work_at(at(2026, 11, 18, 9))
    answer = ask(make(store, home, calendar), "work", "transit", leave=True)
    assert answer == {"success": True, "message": "Public transport to Work takes 35 minutes. "
                                                  "I can't say which one to catch, so I can't give a time to leave."}
    # No arrival time is looked for and no reminder offered: there is no time to leave to remind of.
    assert calendar.read == []
    assert len(home.asked) == 1


@pytest.mark.parametrize("seconds,said", [(1440, "24 minutes"), (1441, "25 minutes"), (1380, "23 minutes"),
                                          (10, "1 minute"), (0, "1 minute"), (5400, "1 hour and 30 minutes"),
                                          (3601, "1 hour and 1 minute")])
def test_minutes_are_rounded_up_and_never_none(store, seconds, said):
    home = FakeHome({"seconds": seconds, "clear_seconds": None, "metres": 1000})
    assert ask(make(store, home), "work")["message"].startswith(f"The drive to Work is {said}, ")


@pytest.mark.parametrize("unit,metres,said", [
    ("miles", 10300, "6.4 miles"), ("km", 10300, "10 km"), ("km", 6449, "6.4 km"), ("miles", 22530, "14 miles"),
    ("miles", 1609, "1 mile"), ("km", 1000, "1 km"), ("km", 1040, "1 km"), ("miles", 4828, "3 miles"),
    ("miles", 16093, "10 miles"), ("miles", 16000, "9.9 miles"), ("km", 9960, "10 km"), ("km", 500, "0.5 km")])
def test_a_distance_is_said_in_the_unit_set(store, unit, metres, said):
    home = FakeHome({"seconds": 600, "clear_seconds": None, "metres": metres})
    answer = ask(make(store, home, settings={"distance_unit": unit}), "work")
    assert answer["message"] == f"The drive to Work is 10 minutes, {said}."


# --- Heavy traffic.


@pytest.mark.parametrize("seconds,clear,said", [
    (1800, 1500, " Traffic's heavy: that's 5 minutes more than on a clear road."),
    # At exactly both thresholds: 5 minutes, and a fifth of 1,500 seconds is 300.
    (1799, 1500, ""),
    # Over by 5 minutes, but not by a fifth: 5 of 60.
    (3900, 3600, ""),
    # Over by a fifth, but not by 5 minutes: 4 of 20.
    (1440, 1200, ""),
    (1500, 1200, " Traffic's heavy: that's 5 minutes more than on a clear road."),
    (1650, 1200, " Traffic's heavy: that's 8 minutes more than on a clear road."),
    (1540, 1200, " Traffic's heavy: that's 6 minutes more than on a clear road."),
    (1510, 1200, " Traffic's heavy: that's 5 minutes more than on a clear road."),
    (1200, 1200, ""), (900, 1200, ""),
])
def test_heavy_traffic_is_said_only_over_both_thresholds(store, seconds, clear, said):
    home = FakeHome({"seconds": seconds, "clear_seconds": clear, "metres": 10300})
    expected = f"The drive to Work is {format_duration(-(-seconds // 60) * 60)}, 6.4 miles.{said}"
    assert ask(make(store, home), "work")["message"] == expected


def test_heavy_traffic_says_one_minute_in_the_singular(store):
    home = FakeHome({"seconds": 660, "clear_seconds": 600, "metres": 10300})
    settings = {"heavy_minutes": 1, "heavy_percent": 0}
    assert ask(make(store, home, settings=settings), "work")["message"] == \
        "The drive to Work is 11 minutes, 6.4 miles. Traffic's heavy: that's 1 minute more than on a clear road."


def test_the_traffic_thresholds_are_the_settings(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": 1200, "metres": 10300})
    settings = {"heavy_minutes": 4, "heavy_percent": 20}
    assert ask(make(store, home, settings=settings), "work")["message"].endswith(
        "Traffic's heavy: that's 4 minutes more than on a clear road.")


def test_heavy_traffic_isnt_said_without_a_clear_time_or_for_the_other_ways(store):
    unknown = FakeHome({"seconds": 3000, "clear_seconds": None, "metres": 10300})
    assert "heavy" not in ask(make(store, unknown), "work")["message"]
    walking = FakeHome({"seconds": 3000, "clear_seconds": 1200, "metres": 10300})
    assert "heavy" not in ask(make(store, walking), "work", "walking")["message"]


# --- The place and the origin.


@pytest.mark.parametrize("said", ["my gran's", "Gran's", "the gran's", "MY GRAN'S", "  my   gran's  "])
def test_a_zone_is_found_by_its_name_said_any_way_and_said_back_as_its_own(store, said):
    home = FakeHome()
    answer = ask(make(store, home), said)
    assert answer == {"success": True, "message": "The drive to Gran's is 24 minutes, 6.4 miles."}
    assert home.asked == [("zone.home", "zone.grans", "driving", None)]


@pytest.mark.parametrize("said", ["my grans", "grans", "my gran\u2019s", "My Gran\u2018s"])
def test_a_zone_is_found_whatever_the_apostrophe_did(store, said):
    # Speech to text drops it, and a phone's keyboard curls it.
    home = FakeHome()
    answer = ask(make(store, home), said)
    assert answer["message"].startswith("The drive to Gran's is 24 minutes")
    assert home.asked == [("zone.home", "zone.grans", "driving", None)]


def test_a_zone_named_with_a_curly_apostrophe_is_found_and_said_back_as_named(store):
    home = FakeHome(zones=[{"id": "zone.grans", "name": "Gran\u2019s"}])
    for said in ("my gran's", "my grans"):
        home.asked.clear()
        answer = ask(make(store, home), said)
        assert answer["message"].startswith("The drive to Gran\u2019s is 24 minutes")
        assert home.asked == [("zone.home", "zone.grans", "driving", None)]


def test_my_place_which_is_no_zone_is_never_sent_to_google(store):
    home = FakeHome(zones=[zone for zone in ZONES if zone["id"] != "zone.grans"])
    for said in ("my gran's", "My  Mum's", "my mums house"):
        answer = ask(make(store, home), said)
        assert answer == {"success": False, "message": f"I don't know where {' '.join(said.split())} is. "
                                                       "Add it as a zone in Home Assistant."}
    assert home.asked == [] and store.get("requests") == 0
    # Nor when the time to leave is asked.
    assert not ask(make(store, home), "my gran's", leave=True, arrive_at="09:00")["success"]
    assert home.asked == []


def test_other_words_which_arent_a_zone_still_go_to_google_as_said(store):
    home = FakeHome()
    answer = ask(make(store, home), "the Metrocentre")
    # Without Claude to put a name to it, he is asked whether it is the one.
    assert bare(answer["message"]) == "The nearest I found is the Metrocentre. Is that the one?"
    assert home.asked == [("zone.home", "the Metrocentre", "driving", None)]
    ask(make(store, home), "mystery cottage")
    assert home.asked[-1][1] == "mystery cottage"


@pytest.mark.parametrize("said", ["my shift", "shift", "the shift", "My  Shift"])
def test_the_calendars_word_for_an_activity_finds_the_zone_named_as_it(store, said):
    home = FakeHome()
    answer = ask(make(store, home, FakeCalendar()), said)
    assert answer == {"success": True, "message": "The drive to Work is 24 minutes, 6.4 miles."}
    assert home.asked == [("zone.home", "zone.work", "driving", None)]


def test_a_word_for_an_activity_takes_the_arrival_time_from_its_calendar(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = work_at(at(2026, 11, 18, 9))
    for said in ("my shift", "shift"):
        home.asked.clear()
        answer = ask(make(store, home, calendar), said, leave=True)
        assert answer["message"] == "Work starts at 9:00 AM. The drive is 24 minutes, " \
            "so leave by 8:26 AM. Want a reminder?"
        assert answer["ask_first"].params["destination"] == "zone.work"
        assert answer["ask_first"].params["place"] == "Work"
        assert home.asked == [("zone.home", "zone.work", "driving", None)]
    assert calendar.read[-1] == (EIGHT.date(), 2, ["work-id"])


def test_lectures_find_the_uni_zone_the_same_way(store):
    home = FakeHome()
    answer = ask(make(store, home, FakeCalendar(activities=("Uni",))), "my lectures")
    assert answer == {"success": True, "message": "The drive to Uni is 24 minutes, 6.4 miles."}
    assert home.asked == [("zone.home", "zone.uni", "driving", None)]


def test_a_word_for_an_activity_with_no_zone_named_as_it_is_refused_and_never_sent_to_google(store):
    # Sent to Google as words, "work" would be a confident time to leave for wherever Google guessed, said as
    # "Work starts at 9:00 AM..." without ever naming the place.
    home = FakeHome(zones=[zone for zone in ZONES if zone["id"] != "zone.work"])
    for said in ("my shift", "shift", "work", "  My   Work "):
        answer = ask(make(store, home, FakeCalendar()), said)
        assert answer == {"success": False, "message": f"I don't know where {' '.join(said.split())} is. "
                                                       "Add it as a zone in Home Assistant."}
    assert home.asked == [] and store.get("requests") == 0


def test_with_no_zone_for_an_activity_the_time_to_leave_for_it_asks_google_nothing(store):
    home = FakeHome(zones=[zone for zone in ZONES if zone["id"] != "zone.work"])
    calendar = work_at(at(2026, 11, 18, 9))
    for said in ("work", "shift"):
        answer = ask(make(store, home, calendar), said, leave=True)
        assert answer == {"success": False, "message": f"I don't know where {said} is. "
                                                       "Add it as a zone in Home Assistant."}
        assert "ask_first" not in answer
    assert home.asked == [] and store.get("requests") == 0


def test_a_word_for_an_activity_named_unlike_any_zone_is_refused(store):
    class Timetable(FakeCalendar):
        def activity_words(self):
            # As the calendar hears "Uni timetable": by its name, its first word, and the first word's own words.
            return {"uni timetable": "uni timetable", "uni": "uni timetable", "lectures": "uni timetable"}

    home = FakeHome()
    calendar = Timetable([event(at(2026, 11, 18, 9))], activities=("Uni timetable",))
    answer = ask(make(store, home, calendar), "lectures", leave=True)
    assert answer == {"success": False, "message": "I don't know where lectures is. Add it as a zone in Home Assistant."}
    assert home.asked == []
    # The zone's own name still finds it.
    assert ask(make(store, home, calendar), "uni")["message"] == "The drive to Uni is 24 minutes, 6.4 miles."


@pytest.mark.parametrize("failure", [None, SignInNeeded("no"), requests.ConnectionError("down"), KeyError("x")])
def test_with_no_calendar_or_an_unreadable_one_a_word_for_an_activity_is_as_before(store, failure):
    for calendar in ([None] if failure is None else [FakeCalendar(failure=failure)]):
        home = FakeHome()
        assert ask(make(store, home, calendar), "my shift") == \
            {"success": False, "message": "I don't know where my shift is. Add it as a zone in Home Assistant."}
        assert ask(make(store, home, calendar), "shift")["message"] == "The nearest I found is Shift, 6.4 miles, 24 minutes by car. Is that the one?"
        assert home.asked == [("zone.home", "shift", "driving", None)]


def test_a_zones_own_name_wins_over_the_calendars_word(store):
    home = FakeHome(zones=ZONES + [{"id": "zone.shift", "name": "Shift"}])
    answer = ask(make(store, home, FakeCalendar()), "my shift")
    assert answer == {"success": True, "message": "The drive to Shift is 24 minutes, 6.4 miles."}
    assert home.asked == [("zone.home", "zone.shift", "driving", None)]


def test_home_is_the_home_zone(store):
    home = FakeHome()
    journey = make(store, home)
    journey.set_travels("macbook", True)
    assert ask(journey, "home", satellite="macbook")["message"].startswith("The drive to Home is 24 minutes")
    assert home.asked[0][:2] == ("person.sam", "zone.home")


def test_a_journey_to_where_it_starts_is_already_there_and_asks_nothing(store):
    # "How long to get home?" from a satellite at home.
    home = FakeHome()
    calendar = work_at(at(2026, 11, 18, 9))
    for kwargs in ({}, {"leave": True}, {"leave": True, "arrive_at": "09:00"}, {"mode": "walking"},
                   {"mode": "transit", "leave": True}):
        assert ask(make(store, home, calendar), "home", **kwargs) == {"success": True, "message": "You're already there."}
    assert home.asked == [] and store.get("requests") == 0


@pytest.mark.parametrize("said", ["person.sam", "zone.work", "Zone.Work", "  light.lamp ", "PERSON.SAM"])
def test_an_entity_id_said_as_a_place_is_never_looked_up_or_sent(store, said):
    # A zone is only ever found by its name, and a person is only ever where the user is, never where to.
    home = FakeHome()
    answer = ask(make(store, home, FakeCalendar()), said, leave=True)
    assert answer == {"success": False, "message": "I didn't catch where to."}
    assert home.asked == [] and store.get("requests") == 0
    # Refused before Home Assistant's zones are read: it is the words, not a failure to read them.
    unread = FakeHome(zones=requests.ConnectionError("not to be read"))
    assert ask(make(store, unread), said) == {"success": False, "message": "I didn't catch where to."}


def test_words_which_arent_a_zone_go_to_google_as_said_and_are_said_back(store):
    home = FakeHome()
    answer = ask(make(store, home), "the Metrocentre")
    assert ask(make(store, home), **answer["ask_first"].params)["message"] == "The drive to the Metrocentre is 24 minutes, 6.4 miles."
    assert home.asked == [("zone.home", "the Metrocentre", "driving", None)]


def test_a_place_is_cut_down_to_what_may_go_to_google_and_said_back_as_sent(store):
    home = FakeHome()
    answer = ask(make(store, home), "  the   Metrocentre <b>!  ")
    assert home.asked[0][1] == "the Metrocentre b"
    assert bare(answer["message"]) == "The nearest I found is the Metrocentre b. Is that the one?"


@pytest.mark.parametrize("said", ["", "   ", "!!!", "<>"])
def test_no_place_asks_where_to_and_asks_nothing(store, said):
    home = FakeHome()
    assert ask(make(store, home), said) == {"success": False, "message": "Where to?"}
    assert home.asked == []


def test_the_origin_is_home_for_a_satellite_which_stays_and_the_person_for_one_which_travels(store):
    home = FakeHome(people=[{"id": "person.sam", "name": "Sam", "state": "not_home", "devices": []},
                            {"id": "person.kit", "name": "Kit", "state": "home", "devices": []}])
    journey = make(store, home)
    ask(journey, "work", satellite="kitchen")
    assert home.asked[-1][0] == "zone.home"
    journey.set_travels("macbook", True)
    ask(journey, "work", satellite="macbook")
    ask(journey, "work", satellite="kitchen")
    ask(journey, "work")
    assert [asked[0] for asked in home.asked] == ["zone.home", "person.sam", "zone.home", "zone.home"]


@pytest.mark.parametrize("people", [requests.ConnectionError("no"), ValueError("odd"), KeyError("entity_id"), []])
def test_a_travelling_satellite_whose_person_cant_be_read_gets_no_journey(store, people):
    home = FakeHome(people=people)
    journey = make(store, home)
    journey.set_travels("macbook", True)
    answer = ask(journey, "work", satellite="macbook")
    assert answer == {"success": False, "message": "I can't tell where you are right now."}
    assert home.asked == []


def test_an_answer_from_where_the_user_is_is_claudes_to_read_as_any_other(store):
    # He asks about what he was told, "how far was that one?", so Claude has it word for word (29 Dec).
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    journey = make(store, home, work_at(at(2026, 11, 18, 9)))
    journey.set_travels("macbook", True)
    for kwargs in ({}, {"leave": True}, {"leave": True, "arrive_at": "09:00"}, {"leave": True, "day": "2026-11-18"},
                   {"mode": "transit", "leave": True}, {"leave": True, "day": "soon"}):
        assert "private" not in ask(journey, "work", satellite="macbook", **kwargs)
    # Its failures too, once it is worked out from where they are.
    home.answer = None
    assert ask(journey, "the Metrocentre", satellite="macbook") == {
        "success": False, "message": "I couldn't find a way to the Metrocentre."}
    assert ask(journey, "the Metrocentre", satellite="kitchen") == {
        "success": False, "message": "I couldn't find a way to the Metrocentre."}


def test_which_satellites_travel_is_kept_across_a_restart(store, tmp_path):
    journey = make(store)
    assert not journey.travels("macbook") and not journey.travels(None)
    journey.set_travels("macbook", True)
    journey.set_travels("macbook", True)
    journey.set_travels("study", True)
    assert json.loads((tmp_path / "journeys.json").read_text())["travelling"] == ["macbook", "study"]
    again = make(ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS))
    assert again.travels("macbook") and again.travels("study") and not again.travels("kitchen")
    again.set_travels("macbook", False)
    assert not again.travels("macbook") and again.travels("study")


def test_zones_which_cant_be_read_give_no_journey(store):
    home = FakeHome(zones=requests.ConnectionError("down"))
    assert ask(make(store, home), "work") == {"success": False, "message": CANT_REACH}
    assert home.asked == []


# --- The arrival time and when to leave.


def test_the_time_to_leave_comes_from_the_works_next_event_less_the_drive_and_the_buffer(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = work_at(at(2026, 11, 18, 9))
    answer = ask(make(store, home, calendar), "work", leave=True)
    assert answer["success"]
    assert answer["message"] == "Work starts at 9:00 AM. The drive is 24 minutes, so leave by 8:26 AM. Want a reminder?"
    assert home.asked == [("zone.home", "zone.work", "driving", None)]
    # The calendar is read over today and tomorrow, for the Work calendar alone.
    assert calendar.read == [(EIGHT.date(), 2, ["work-id"])]


def test_the_reminder_offered_carries_everything_the_yes_needs(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "my work", leave=True, satellite="kitchen")
    assert answer["ask_first"] == Action("set_leave_reminder", {
        "place": "Work", "destination": "zone.work", "origin": "zone.home", "mode": "driving",
        "arrive": at(2026, 11, 18, 9).timestamp(), "leave_by": at(2026, 11, 18, 8, 26).timestamp(), "watch": True})


def test_a_caller_which_only_reads_gets_no_offer_of_a_reminder(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", leave=True, offer=False)
    assert answer["message"] == "Work starts at 9:00 AM. The drive is 24 minutes, so leave by 8:26 AM."
    assert "ask_first" not in answer


def test_an_activity_is_found_by_a_word_for_it(store):
    calendar = work_at(at(2026, 11, 18, 9))
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    # "shift" is Work's word, and no zone is named so: it is the Work zone, and the activity is found by its word.
    answer = ask(make(store, home, calendar), "shift", leave=True)
    assert answer["message"].startswith("Work starts at 9:00 AM. The drive is 24 minutes")


def test_the_event_is_the_next_timed_one_not_yet_begun_never_the_one_in_progress(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    now = at(2026, 11, 18, 9, 10)
    calendar = FakeCalendar([event(at(2026, 11, 18, 9)), event(at(2026, 11, 18, 17)),
                             event(at(2026, 11, 19, 9))])
    answer = ask(make(store, home, calendar), "work", now=now, leave=True)
    assert answer["message"] == "Work starts at 5:00 PM. The drive is about 24 minutes, so leave by 4:26 PM. " \
                                "Want a reminder?"
    assert home.asked[-1][3] == "16:26"


def test_an_event_tomorrow_says_tomorrow_for_the_start_and_the_time_to_leave(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    now = at(2026, 11, 18, 20)
    calendar = FakeCalendar([event(at(2026, 11, 19, 9))])
    answer = ask(make(store, home, calendar), "work", now=now, leave=True)
    assert answer["message"] == ("Work starts at 9:00 AM tomorrow. The drive is about 24 minutes, "
                                 "so leave by 8:26 AM tomorrow. Want a reminder?")


def test_an_event_a_day_off_to_the_minute_is_in_the_next_day_and_one_a_minute_later_isnt(store):
    home = FakeHome()
    now = at(2026, 11, 18, 9, 10)
    in_progress, all_day = event(at(2026, 11, 18, 9)), event(EIGHT.date(), all_day=True, summary="Training day")
    calendar = FakeCalendar([in_progress, all_day, event(at(2026, 11, 19, 9, 10))])
    answer = ask(make(store, home, calendar), "work", now=now, leave=True)
    assert answer["message"] == ("Work starts at 9:10 AM tomorrow. The drive is about 24 minutes, "
                                 "so leave by 8:36 AM tomorrow. Want a reminder?")
    calendar = FakeCalendar([in_progress, all_day, event(at(2026, 11, 19, 9, 11))])
    answer = ask(make(store, home, calendar), "work", now=now, leave=True)
    assert answer == {"success": True, "message": "You've no work in the next day. "
                                                  "The drive to Work is 24 minutes, 6.4 miles."}


def test_an_event_in_progress_or_all_day_alone_is_no_event(store):
    home = FakeHome()
    calendar = FakeCalendar([event(at(2026, 11, 18, 7, 50)), event(EIGHT.date(), all_day=True),
                             event(at(2026, 11, 18, 8))])
    answer = ask(make(store, home, calendar), "work", leave=True)
    assert answer["message"].startswith("You've no work in the next day. The drive to Work is")
    assert "ask_first" not in answer


def test_with_no_calendar_or_no_such_activity_the_time_is_asked_for(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    wanted = "The drive to Work is 24 minutes, 6.4 miles. When do you need to be there?"
    assert ask(make(store, home, None), "work", leave=True) == {"success": True, "message": wanted}
    # No Work calendar, though the place is a zone.
    assert ask(make(store, home, FakeCalendar(activities=("Uni",))), "work", leave=True) == \
        {"success": True, "message": wanted}
    assert "ask_first" not in ask(make(store, home, None), "work", leave=True)


def test_an_unreadable_calendar_is_said_and_the_journey_time_still_given(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    for failure in (requests.ConnectionError("down"), KeyError("start")):
        calendar = FakeCalendar([event(at(2026, 11, 18, 9))], failure=failure)
        answer = ask(make(store, home, calendar), "work", leave=True)
        assert answer == {"success": True, "message": "I can't read your calendar right now. "
                                                      "The drive to Work is 24 minutes, 6.4 miles."}
    # Events which aren't the shape of events are unreadable too.
    calendar = FakeCalendar([{"summary": "No times"}])
    answer = ask(make(store, home, calendar), "work", leave=True)
    assert answer["message"].startswith("I can't read your calendar right now. The drive to Work")


def test_a_sign_in_google_no_longer_takes_is_said_as_that_in_a_leave_by_answer(store):
    # "I can't read your calendar right now." promised it would pass, and never said the one thing to do.
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    drive = "The drive to Work is 24 minutes, 6.4 miles."
    calendar = FakeCalendar([event(at(2026, 11, 18, 9))], failure=SignInNeeded("no"))
    assert ask(make(store, home, calendar), "work", leave=True) == {"success": True, "message": (
        "Google needs signing in again. That's done on the settings page, under Calendars and lists. " + drive)}
    # One never made is the calendar not set up, as the calendar itself says it.
    calendar = FakeCalendar([event(at(2026, 11, 18, 9))], failure=NotSignedIn("never"))
    assert ask(make(store, home, calendar), "work", leave=True) == {"success": True, "message": (
        "The calendar needs a Google sign-in, which isn't set up. Sign in to Google on the settings page, under "
        "Calendars and lists. " + drive)}


def test_a_time_said_wins_over_the_calendar(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = work_at(at(2026, 11, 18, 9))
    now = at(2026, 11, 18, 17)
    answer = ask(make(store, home, calendar), "gran's", now=now, leave=True, arrive_at="18:00")
    assert answer["message"] == ("The drive to Gran's is 24 minutes, so leave by 5:26 PM to be there for 6:00 PM. "
                                 "Want a reminder?")
    assert calendar.read == []
    assert answer["ask_first"] == Action("set_leave_reminder", {
        "place": "Gran's", "destination": "zone.grans", "origin": "zone.home", "mode": "driving",
        "arrive": at(2026, 11, 18, 18).timestamp(), "leave_by": at(2026, 11, 18, 17, 26).timestamp(),
        "watch": True})


def test_a_time_of_day_already_gone_is_tomorrows(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home), "gran's", now=at(2026, 11, 18, 19), leave=True, arrive_at="18:00")
    assert answer["message"] == ("The drive to Gran's is about 24 minutes, so leave by 5:26 PM tomorrow to be there "
                                 "for 6:00 PM tomorrow. Want a reminder?")
    assert answer["ask_first"].params["arrive"] == at(2026, 11, 19, 18).timestamp()
    # Home Assistant is asked what the drive is like at that time of day.
    assert home.asked[-1] == ("zone.home", "zone.grans", "driving", "17:26")


def test_a_date_and_time_said_are_the_arrival_time(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home), "gran's", now=at(2026, 11, 18, 17), leave=True, arrive_at="2026-11-18 18:00")
    assert answer["message"].startswith("The drive to Gran's is 24 minutes, so leave by 5:26 PM to be there for 6:00 PM.")
    # Not at all near: a day further off is said by its name, not as tomorrow.
    answer = ask(make(store, home), "gran's", now=at(2026, 11, 18, 17), leave=True, arrive_at="2026-11-20 18:00")
    assert answer["message"].endswith("so leave by 5:26 PM on Friday to be there for 6:00 PM on Friday. "
                                      "Want a reminder?")


@pytest.mark.parametrize("said", ["six", "25:00", "2026-11-18", "tomorrow", "18:00:00", "2026-13-01 18:00"])
def test_an_arrival_time_which_isnt_one_asks_nothing(store, said):
    home = FakeHome()
    answer = ask(make(store, home), "gran's", leave=True, arrive_at=said)
    assert answer == {"success": False, "message": "I didn't catch what time you need to be there."}
    assert home.asked == []


def test_an_arrival_time_already_gone_gives_no_time_to_leave(store):
    home = FakeHome()
    answer = ask(make(store, home), "gran's", now=at(2026, 11, 18, 19), leave=True, arrive_at="2026-11-18 18:00")
    assert answer == {"success": False, "message": "That time's already gone."}
    assert home.asked == []


@pytest.mark.parametrize("arrive", [
    # 01:30 GMT, which is 02:30 BST, on the night the clocks go forward at one, and 01:30 GMT, the second half past one,
    # on the night they go back: in London the wall clock's hour is skipped or repeated between leaving and arriving.
    # In UTC nothing changes, and the time to leave is the same.
    datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc), datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)])
def test_the_time_to_leave_is_said_as_the_clock_will_show_it_across_a_clock_change(store, arrive):
    # An hour's drive and the 10 minutes' buffer: 70 minutes before arriving, whichever way the clocks change.
    arrive = arrive.astimezone()
    home = FakeHome({"seconds": 3600, "clear_seconds": None, "metres": 10300})
    now = (arrive - timedelta(hours=3)).astimezone()
    answer = ask(make(store, home, FakeCalendar([event(arrive)])), "work", now=now, leave=True)
    leave_by = datetime.fromtimestamp(arrive.timestamp() - 70 * 60).astimezone()
    said = spoken_clock_time(leave_by.hour, leave_by.minute)
    assert answer["message"].endswith(f"so leave by {said} tomorrow. Want a reminder?")
    assert answer["ask_first"].params["leave_by"] == leave_by.timestamp()
    # Google is asked for the drive at that time as the clock will show it.
    assert home.asked[-1][3] == f"{leave_by:%H:%M}"


# --- The day asked about.


def test_a_day_asked_about_is_that_days_first_event_not_the_next_one(store):
    # "What time do I leave for work tomorrow?" at seven, with a shift at nine today.
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = FakeCalendar([event(at(2026, 11, 18, 9)), event(at(2026, 11, 19, 10)), event(at(2026, 11, 19, 14))])
    answer = ask(make(store, home, calendar), "work", now=SEVEN, leave=True, day="2026-11-19")
    assert answer["message"] == ("Work starts at 10:00 AM tomorrow. The drive is about 24 minutes, "
                                 "so leave by 9:26 AM tomorrow. Want a reminder?")
    assert answer["ask_first"].params["arrive"] == at(2026, 11, 19, 10).timestamp()
    # That day alone is read, for the Work calendar alone.
    assert calendar.read == [(date(2026, 11, 19), 1, ["work-id"])]
    # With no day it is the next 24 hours' first, as it always was.
    calendar.read.clear()
    answer = ask(make(store, home, calendar), "work", now=SEVEN, leave=True)
    assert answer["message"].startswith("Work starts at 9:00 AM. ")
    assert calendar.read == [(SEVEN.date(), 2, ["work-id"])]


def test_a_day_however_far_off_is_said_by_its_name(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = FakeCalendar([event(at(2026, 11, 20, 9))])
    answer = ask(make(store, home, calendar), "shift", now=SEVEN, leave=True, day="2026-11-20")
    assert answer["message"] == ("Work starts at 9:00 AM on Friday. The drive is about 24 minutes, "
                                 "so leave by 8:26 AM on Friday. Want a reminder?")


def test_a_day_of_today_is_its_first_timed_event_not_yet_begun(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = FakeCalendar([event(at(2026, 11, 18, 9)), event(EIGHT.date(), all_day=True),
                             event(at(2026, 11, 18, 17))])
    answer = ask(make(store, home, calendar), "work", now=at(2026, 11, 18, 9, 10), leave=True, day="2026-11-18")
    assert answer["message"].startswith("Work starts at 5:00 PM. The drive is about 24 minutes, so leave by 4:26 PM.")


@pytest.mark.parametrize("day,said", [("2026-11-18", "today"), ("2026-11-19", "tomorrow"), ("2026-11-20", "on Friday")])
def test_a_day_with_no_event_says_so_and_gives_the_journey_time(store, day, said):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    # One begun today, one all day tomorrow, and one on Saturday.
    calendar = FakeCalendar([event(at(2026, 11, 18, 9)), event(date(2026, 11, 19), all_day=True),
                             event(at(2026, 11, 21, 9))])
    answer = ask(make(store, home, calendar), "work", now=at(2026, 11, 18, 10), leave=True, day=day)
    assert answer == {"success": True, "message": f"You've no work {said}. The drive to Work is 24 minutes, 6.4 miles."}


@pytest.mark.parametrize("said", ["tomorrow", "2026-11-17", "2026-13-01", "19/11/2026", "2026-11-19 09:00", "20261119",
                                  "2026-11-1"])
def test_a_day_which_isnt_one_or_has_gone_asks_nothing(store, said):
    home = FakeHome()
    calendar = work_at(at(2026, 11, 18, 9))
    answer = ask(make(store, home, calendar), "work", leave=True, day=said)
    assert answer == {"success": False, "message": "I didn't catch which day."}
    assert home.asked == [] and calendar.read == []


def test_a_day_is_only_for_when_to_leave_by_the_calendar(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    calendar = work_at(at(2026, 11, 18, 9))
    # A time said, with its date if it isn't the next one, already says the day.
    answer = ask(make(store, home, calendar), "gran's", now=at(2026, 11, 18, 17), leave=True, arrive_at="18:00",
                 day="2026-11-20")
    assert answer["message"].startswith("The drive to Gran's is 24 minutes, so leave by 5:26 PM to be there for 6:00 PM.")
    assert calendar.read == []
    # How long it takes has no day.
    assert ask(make(store, home, calendar), "work", day="whenever") == {
        "success": True, "message": "The drive to Work is 24 minutes, 6.4 miles."}


def test_the_walk_and_the_cycle_say_so_and_are_not_watched(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 2000})
    journey = make(store, home, work_at(at(2026, 11, 18, 9)))
    walk = ask(journey, "work", "walking", leave=True)
    assert walk["message"] == "Work starts at 9:00 AM. The walk is 24 minutes, so leave by 8:26 AM. Want a reminder?"
    assert walk["ask_first"].params["watch"] is False and walk["ask_first"].params["mode"] == "walking"
    cycle = ask(journey, "gran's", "cycling", leave=True, arrive_at="09:00")
    assert cycle["message"] == ("The cycle to Gran's is 24 minutes, so leave by 8:26 AM to be there for 9:00 AM. "
                                "Want a reminder?")
    assert cycle["ask_first"].params["mode"] == "cycling" and cycle["ask_first"].params["watch"] is False
    # Their times don't change with the hour, so they're never asked for later.
    far = ask(journey, "gran's", "walking", now=at(2026, 11, 18, 6), leave=True, arrive_at="09:00")
    assert "about" not in far["message"] and [asked[3] for asked in home.asked] == [None, None, None]


def test_a_drive_from_where_he_is_isnt_watched_and_one_with_no_clock_isnt_offered(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    journey = make(store, home)
    journey.set_travels("macbook", True)
    answer = ask(journey, "gran's", leave=True, arrive_at="09:00", satellite="macbook")
    assert answer["ask_first"].params["origin"] == "person.sam" and answer["ask_first"].params["watch"] is False
    answer = ask(make(store, home, clock=False), "gran's", leave=True, arrive_at="09:00")
    assert answer == {"success": True, "message": "The drive to Gran's is 24 minutes, so leave by 8:26 AM to be there "
                                                  "for 9:00 AM."}


@pytest.mark.parametrize("now,leaves", [(at(2026, 11, 18, 8, 24), True), (at(2026, 11, 18, 8, 24, 1), False),
                                        (at(2026, 11, 18, 8, 26), False), (at(2026, 11, 18, 8, 40), False)])
def test_under_two_minutes_to_go_or_past_says_to_leave_now_with_no_offer(store, now, leaves):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=now, leave=True)
    if leaves:
        assert answer["message"].endswith("so leave by 8:26 AM. Want a reminder?")
        assert "ask_first" in answer
    else:
        assert answer == {"success": True, "message": "Work starts at 9:00 AM. The drive is 24 minutes, "
                                                      "so you need to leave now."}


def test_leaving_now_for_a_time_said_has_the_same_first_sentence(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home), "gran's", now=at(2026, 11, 18, 17, 30), leave=True, arrive_at="18:00")
    assert answer == {"success": True, "message": "The drive to Gran's is 24 minutes, so you need to leave now."}


def test_heavy_traffic_is_said_between_the_time_to_leave_and_the_offer(store):
    home = FakeHome({"seconds": 1800, "clear_seconds": 1500, "metres": 10300})
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", leave=True)
    assert answer["message"] == ("Work starts at 9:00 AM. The drive is 30 minutes, so leave by 8:20 AM. "
                                 "Traffic's heavy: that's 5 minutes more than on a clear road. Want a reminder?")


def test_the_time_to_leave_uses_the_buffer_setting(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9)), settings={"buffer_minutes": 0}), "work", leave=True)
    assert "so leave by 8:36 AM." in answer["message"]


# --- Asking for the journey at the time of leaving.


def test_a_time_to_leave_far_off_asks_google_again_for_that_time_and_says_about(store):
    home = FakeHome([DRIVE, {"seconds": 1560, "clear_seconds": 1200, "metres": 10300}])
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=SEVEN, leave=True)
    # 9:00 less 24 minutes and the buffer is 8:26, which is 86 minutes away, so Google is asked at 8:26 - and what
    # it says then (26 minutes) gives the time to leave, with no word of heavy traffic, which is for now.
    assert home.asked == [("zone.home", "zone.work", "driving", None), ("zone.home", "zone.work", "driving", "08:26")]
    assert answer["message"] == ("Work starts at 9:00 AM. The drive is about 26 minutes, so leave by 8:24 AM. "
                                 "Want a reminder?")
    assert answer["ask_first"].params["leave_by"] == at(2026, 11, 18, 8, 24).timestamp()


def test_a_time_to_leave_within_the_watch_window_is_asked_for_once_as_now(store):
    home = FakeHome()
    # 8:26 is exactly 45 minutes from 7:41, which is far enough; from 7:42 it is 44.
    ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=at(2026, 11, 18, 7, 41), leave=True)
    assert len(home.asked) == 2
    home.asked.clear()
    ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=at(2026, 11, 18, 7, 42), leave=True)
    assert len(home.asked) == 1
    home.asked.clear()
    ask(make(store, home, work_at(at(2026, 11, 18, 9)), settings={"watch_minutes": 120}), "work", now=SEVEN, leave=True)
    assert len(home.asked) == 1


def test_a_forecast_which_finds_no_route_leaves_the_time_as_it_was(store):
    home = FakeHome([DRIVE, None])
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=SEVEN, leave=True)
    assert answer["message"] == "Work starts at 9:00 AM. The drive is 24 minutes, so leave by 8:26 AM. Want a reminder?"


def test_a_forecast_which_fails_gives_no_time(store):
    home = FakeHome([DRIVE, requests.ConnectionError("down")])
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", now=SEVEN, leave=True)
    assert answer == {"success": False, "message": CANT_REACH}


# --- The failures.


def test_no_route_is_said_and_gives_no_time(store):
    home = FakeHome(None)
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "the Metrocentre", leave=True, arrive_at="09:00")
    assert answer == {"success": False, "message": "I couldn't find a way to the Metrocentre."}


@pytest.mark.parametrize("error,said", [
    (NoJourneys("no entry"), "Journeys need Google Maps Travel Time, which isn't set up in Home Assistant."),
    (NotAllowed("refused"), "I couldn't get a journey time."),
    (ValueError("odd answer"), "I couldn't get a journey time."),
    (requests.ConnectionError("down"), CANT_REACH),
    (requests.HTTPError("bad", response=type("R", (), {"status_code": 401})()),
     "Home Assistant didn't accept my token. Check it on the settings page, under Keys."),
])
def test_a_failure_is_said_and_gives_no_time(store, error, said):
    home = FakeHome(error)
    answer = ask(make(store, home, work_at(at(2026, 11, 18, 9))), "work", leave=True)
    assert answer == {"success": False, "message": said}


def test_a_failure_is_logged_once_by_its_kind_and_never_with_the_place(store, caplog):
    home = FakeHome(requests.ConnectionError("http://ha.example/secret-place"))
    with caplog.at_level(logging.INFO):
        ask(make(store, home), "the Metrocentre")
    logged = [record for record in caplog.records if record.name == journeys.logger.name]
    assert len(logged) == 1 and "ConnectionError" in logged[0].getMessage()
    assert "Metrocentre" not in caplog.text and "secret-place" not in caplog.text


def test_at_the_cap_nothing_is_asked_and_it_is_said(store):
    home = FakeHome()
    answer = ask(make(store, home, settings={"monthly_requests": 0}), "work")
    assert answer == {"success": False, "message": "I've asked Google for all the journeys I'm allowed this month."}
    assert home.asked == []


# --- The count.


def test_each_ask_of_google_is_counted_before_it_is_made_by_month(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    seen = []

    class Counting(FakeHome):
        def journey(self, *args, **kwargs):
            seen.append(store.get("requests"))
            return super().journey(*args, **kwargs)

    journey = make(store, Counting())
    journey.look("zone.home", "zone.work", "driving")
    journey.look("zone.home", "zone.work", "cycling", "08:00")
    assert seen == [1, 2]
    assert store.get("requests") == 2 and store.get("month") == "2026-11"


def test_a_new_month_starts_the_count_again(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    journey = make(store, settings={"monthly_requests": 2})
    journey.look("a", "b", "driving")
    journey.look("a", "b", "driving")
    with pytest.raises(OverCap):
        journey.look("a", "b", "driving")
    monkeypatch.setattr(journeys, "_month", lambda: "2026-12")
    journey.look("a", "b", "driving")
    assert store.get("requests") == 1 and store.get("month") == "2026-12"


def test_the_months_asks_and_the_cap_are_given(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    journey = make(store)
    assert journey.used() == {"requests": 0, "cap": 3000}
    journey.look("a", "b", "driving")
    journey.look("a", "b", "driving")
    assert journey.used() == {"requests": 2, "cap": 3000}
    # Reading the count changes nothing, so it can be read as often as the page is.
    assert store.get("requests") == 2 and store.get("month") == "2026-11"

    # Last month's asks aren't this month's, and nothing is written to say so.
    store.change(lambda new: new.update(month="2026-10", requests=7))
    assert journey.used()["requests"] == 0
    assert store.get("requests") == 7 and store.get("month") == "2026-10"

    assert make(store, settings={"monthly_requests": 50}).used()["cap"] == 50


def test_a_count_which_cant_be_one_is_given_as_none_asked(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    store.change(lambda new: new.update(month="2026-11", requests=-50))
    assert make(store).used()["requests"] == 0


def test_the_cap_is_read_at_each_use_and_refuses_without_asking(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    home = FakeHome()
    settings = {"monthly_requests": 1}
    journey = Journeys(home, None, None, store, lambda: settings)
    journey.look("a", "b", "driving")
    with pytest.raises(OverCap):
        journey.look("a", "b", "driving")
    assert len(home.asked) == 1 and store.get("requests") == 1
    settings["monthly_requests"] = 2
    journey.look("a", "b", "driving")
    assert len(home.asked) == 2


@pytest.mark.parametrize("saved", [
    "not json at all", "[1, 2]", '{"requests": "many", "month": 5}', '{"requests": -50, "month": "2026-11"}',
    '{"requests": 2.5, "month": "2026-11"}', '{"requests": true, "month": "2026-11"}',
    '{"requests": null, "month": null}', '{"requests": 1e999, "month": "2026-11"}'])
def test_a_count_file_in_nonsense_reads_as_none_asked_never_as_unlimited(tmp_path, monkeypatch, saved):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    path = tmp_path / "journeys.json"
    path.write_text(saved)
    store = ChoiceStore(str(path), JOURNEY_DEFAULTS)
    home = FakeHome()
    journey = make(store, home, settings={"monthly_requests": 3})
    for _ in range(3):
        journey.look("a", "b", "driving")
    with pytest.raises(OverCap):
        journey.look("a", "b", "driving")
    assert len(home.asked) == 3


def test_a_huge_count_for_this_month_is_over_the_cap_not_unlimited(tmp_path, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    (tmp_path / "journeys.json").write_text('{"requests": 99999999999999999999, "month": "2026-11"}')
    journey = make(ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS))
    with pytest.raises(OverCap):
        journey.look("a", "b", "driving")


def test_the_count_is_kept_if_it_cant_be_saved_and_still_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    # A file in the place of the folder, so nothing can be saved.
    (tmp_path / "blocked").write_text("")
    store = ChoiceStore(str(tmp_path / "blocked" / "journeys.json"), JOURNEY_DEFAULTS)
    journey = make(store, settings={"monthly_requests": 1})
    journey.look("a", "b", "driving")
    with pytest.raises(OverCap):
        journey.look("a", "b", "driving")


def test_look_gives_homes_answer_in_homes_words(store):
    home = FakeHome()
    assert make(store, home).look("zone.home", "zone.work", "cycling") == DRIVE
    assert home.asked == [("zone.home", "zone.work", "bicycling", None)]
    home.answer = None
    assert make(store, home).look("zone.home", "zone.work", "driving", "08:00") is None


def test_the_count_counts_a_journey_which_fails_too(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    journey = make(store, FakeHome(requests.ConnectionError("down")))
    ask(journey, "work")
    assert store.get("requests") == 1


# --- The settings.


@pytest.mark.parametrize("bad", [None, "lots", -5, 61, True, 2.5, [], {}])
def test_a_buffer_which_is_unusable_is_the_default_of_ten_minutes(store, bad):
    settings = {"buffer_minutes": bad}
    journey = Journeys(FakeHome(), work_at(at(2026, 11, 18, 9)), NoReminders(), store, lambda: settings)
    assert "so leave by 8:26 AM." in ask(journey, "work", leave=True)["message"]


def test_a_missing_section_or_a_settings_which_fails_is_every_default(store):
    for settings in (lambda: {}, lambda: None, lambda: (_ for _ in ()).throw(KeyError("journeys"))):
        assert [journeys.setting(settings, name) for name in SETTINGS] == list(SETTINGS.values())


def test_the_unit_is_read_in_any_case_and_a_strange_one_is_miles(store):
    for said, unit in (("KM", "km"), ("Miles", "miles"), ("furlongs", "miles"), (5, "miles")):
        assert journeys.setting(lambda: {"distance_unit": said}, "distance_unit") == unit


def test_settings_are_read_at_each_use(store):
    settings = dict(SETTINGS)
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    journey = Journeys(home, None, None, store, lambda: settings)
    assert ask(journey, "work")["message"].endswith("6.4 miles.")
    settings["distance_unit"] = "km"
    assert ask(journey, "work")["message"].endswith("10 km.")


def test_the_defaults_are_those_in_config_yaml(tmp_path):
    assert dict(Config(path=str(tmp_path / "none.yaml")).section("journeys")) == journeys.SETTING_DEFAULTS
    assert journeys.SETTING_DEFAULTS == SETTINGS


def test_an_unknown_way_of_travelling_is_refused_without_asking(store):
    home = FakeHome()
    answer = ask(make(store, home), "work", "teleporting")
    assert not answer["success"] and home.asked == []


# A start which was named

HOME_WORK = [{"id": "zone.home", "name": "Home"}, {"id": "zone.work", "name": "Work"}]


@pytest.mark.parametrize("mode,words", [
    ("driving", "The drive from Gran's to Work is 24 minutes, 6.4 miles."),
    ("walking", "The walk from Gran's to Work is 24 minutes, 6.4 miles."),
    ("transit", "Public transport from Gran's to Work takes 24 minutes."),
])
def test_a_journey_starts_from_the_place_named_and_says_it_back(store, mode, words):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    answer = ask(make(store, home), "work", mode, start="my gran's", satellite="kitchen")
    assert answer == {"success": True, "message": words}
    assert [asked[:2] for asked in home.asked] == [("zone.grans", "zone.work")]


@pytest.mark.parametrize("zone,said", [
    ("Gran's", "my gran's house"), ("Gran's", "grans house"), ("Gran's house", "my gran's"),
    ("Gran\u2019s House", "my grans"),
])
def test_someones_house_is_their_place_said_either_way(store, zone, said):
    home = FakeHome(zones=HOME_WORK + [{"id": "zone.grans", "name": zone}])
    assert f"from {zone} to Work" in ask(make(store, home), "work", start=said)["message"]
    assert f"to {zone} is" in ask(make(store, home), said)["message"]
    assert [asked[:2] for asked in home.asked] == [("zone.grans", "zone.work"), ("zone.home", "zone.grans")]


def test_a_zones_exact_name_wins_over_the_one_with_house(store):
    home = FakeHome(zones=HOME_WORK + [{"id": "zone.house", "name": "Gran's house"},
                                       {"id": "zone.grans", "name": "Gran's"}])
    ask(make(store, home), "work", start="my gran's")
    ask(make(store, home), "work", start="my gran's house")
    assert [asked[0] for asked in home.asked] == ["zone.grans", "zone.house"]


def test_a_house_which_is_no_ones_is_part_of_the_name(store):
    home = FakeHome(zones=HOME_WORK + [{"id": "zone.opera", "name": "Opera"}])
    ask(make(store, home), "work", start="the opera house")
    assert home.asked[0][0] == "the opera house"


@pytest.mark.parametrize("said", ["my house", "My place", "our house", "my flat", "our home", "the house", "mine"])
def test_the_users_own_house_is_home(store, said):
    home = FakeHome()
    journey = make(store, home)
    journey.set_travels("laptop", True)
    # Home even on a satellite which travels, as it was named, and at either end.
    for satellite in ("kitchen", "laptop"):
        answer = ask(journey, "work", start=said, satellite=satellite)
        assert answer == {"success": True, "message": "The drive from Home to Work is 24 minutes, 6.4 miles."}
    assert ask(journey, said, start="my gran's")["message"].startswith("The drive from Gran's to Home is ")
    assert [asked[:2] for asked in home.asked] == [("zone.home", "zone.work")] * 2 + [("zone.grans", "zone.home")]


@pytest.mark.parametrize("said", ["home", "my home", "Home", "my house"])
def test_home_is_the_home_zone_whatever_it_is_called(store, said):
    # Home Assistant gives its Home zone the name the house has in its settings.
    home = FakeHome(zones=[{"id": "zone.home", "name": "The Burrow"}, {"id": "zone.work", "name": "Work"}])
    journey = make(store, home)
    assert ask(journey, "work", start=said)["message"].startswith("The drive from The Burrow to Work is ")
    assert ask(journey, said, start="work")["message"].startswith("The drive from Work to The Burrow is ")
    assert ask(journey, said)["message"] == "You're already there."
    assert [asked[:2] for asked in home.asked] == [("zone.home", "zone.work"), ("zone.work", "zone.home")]


def test_a_zone_named_as_the_users_house_wins_over_home(store):
    home = FakeHome(zones=HOME_WORK + [{"id": "zone.flat", "name": "My flat"}])
    ask(make(store, home), "work", start="my flat")
    assert home.asked[0][0] == "zone.flat"


def test_a_start_which_isnt_a_zone_goes_to_google_as_said(store):
    home = FakeHome()
    answer = ask(make(store, home), "work", start="1 High Street, Anytown")
    assert answer["message"].startswith("The drive from 1 High Street, Anytown to Work is ")
    assert home.asked[0][:2] == ("1 High Street, Anytown", "zone.work")


@pytest.mark.parametrize("said,words", [
    ("my aunt's", "I don't know where my aunt's is. Add it as a zone in Home Assistant."),
    ("person.sam", "I didn't catch where from."), ("Zone.Work", "I didn't catch where from."),
    # What is cut from around an id before it goes to Google mustn't let it through.
    ('"person.sam"', "I didn't catch where from."), ("(light.lamp)", "I didn't catch where from."),
    ("?!", "Where from?"),
])
def test_a_start_which_cant_be_told_is_refused_and_never_taken_as_home(store, said, words):
    home = FakeHome()
    assert ask(make(store, home), "work", start=said) == {"success": False, "message": words}
    assert home.asked == []


@pytest.mark.parametrize("said", ["here", "where I am", "my current location"])
def test_from_here_is_as_no_start_named(store, said):
    home = FakeHome()
    journey = make(store, home)
    journey.set_travels("laptop", True)
    assert ask(journey, "work", start=said, satellite="kitchen") == ask(journey, "work", satellite="kitchen")
    assert ask(journey, "work", start=said, satellite="laptop")["success"]
    assert [asked[0] for asked in home.asked] == ["zone.home", "zone.home", "person.sam"]


@pytest.mark.parametrize("start,place", [("my gran's house", "gran's"), ("the Metrocentre", "The metrocentre")])
def test_a_start_which_is_the_end_too_says_so_and_asks_nothing(store, start, place):
    home = FakeHome()
    answer = ask(make(store, home), place, start=start)
    assert answer == {"success": True, "message": "That starts and ends at the same place."} and home.asked == []


def test_a_start_named_on_a_satellite_which_travels_is_used_and_isnt_private(store):
    # The user's own place isn't asked for: no person could be read here.
    home = FakeHome(people=[])
    journey = make(store, home)
    journey.set_travels("laptop", True)
    for start in ("my gran's", "home"):
        answer = ask(journey, "work", start=start, satellite="laptop")
        assert answer["success"] and "private" not in answer
    assert [asked[0] for asked in home.asked] == ["zone.grans", "zone.home"]


def test_no_way_from_a_start_named_says_both_ends(store):
    assert ask(make(store, FakeHome([None])), "work", start="uni")["message"] == "I couldn't find a way from Uni to Work."


def test_when_to_leave_a_start_named_says_it_and_offers_an_unwatched_reminder(store):
    home = FakeHome({"seconds": 1440, "clear_seconds": None, "metres": 10300})
    journey = make(store, home, work_at(at(2026, 11, 18, 9)))
    answer = ask(journey, "work", leave=True, start="my gran's")
    assert answer["message"] == ("Work starts at 9:00 AM. The drive from Gran's is 24 minutes, so leave by 8:26 AM. "
                                 "Want a reminder?")
    params = answer["ask_first"].params
    assert (params["origin"], params["start"], params["watch"]) == ("zone.grans", "Gran's", False)
    # A time said, and the forecast asked for a time to leave far off, are from there too.
    answer = ask(journey, "work", leave=True, start="my gran's", arrive_at="12:00")
    assert answer["message"].startswith("The drive from Gran's to Work is about 24 minutes, so leave by 11:26 AM")
    assert {asked[0] for asked in home.asked} == {"zone.grans"}


def test_home_named_as_the_start_is_the_reminder_for_leaving_home(store):
    journey = make(store, calendar=work_at(at(2026, 11, 18, 9)))
    named = ask(journey, "work", leave=True, start="home")["ask_first"]
    assert named == ask(journey, "work", leave=True)["ask_first"] and named.params["watch"] is True


def test_a_reminder_to_leave_a_start_named_is_kept_apart_from_one_to_leave_home(store, real_clock, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    journey = Journeys(FakeHome(), work_at(at(2026, 11, 18, 9)), real_clock, store, lambda: SETTINGS)
    offered = ask(journey, "work", leave=True, start="my gran's")["ask_first"]
    assert journey.remind(**offered.params, satellite="kitchen", now=EIGHT)["success"]
    assert [timer["label"] for timer in real_clock._timers.values()] == ["Leave Gran's for Work"]
    assert store.get("watches") == {}
    # Leaving home for it is another reminder, still offered; this one is told and not offered again.
    assert "ask_first" in ask(journey, "work", leave=True)
    again = ask(journey, "work", leave=True, start="my gran's")
    assert "ask_first" not in again and "Your reminder's set for" in again["message"]


# Setting the reminder, on a yes

@pytest.fixture
def real_clock(tmp_path, monkeypatch, make_config):
    """A real Clock, as tests/test_clock.py makes one, saving into a temporary folder and ringing nothing."""
    monkeypatch.setattr(clock_module, "TIMERS_FILE", str(tmp_path / "timers.json"))
    monkeypatch.setattr(clock_module, "ALARMS_FILE", str(tmp_path / "alarms.json"))
    return Clock(on_timer_finished=lambda *args, **kwargs: None, config=make_config(timers={"announcements": 1}),
                 start=False)


def remind(store, clock, leave_in=1800, watch=True, satellite="kitchen", **kwargs):
    """The reminder for a drive to Work which must be left for in leave_in seconds, and the moment it was asked."""
    now = datetime.now().astimezone()
    leave_by = now.timestamp() + leave_in
    journey = Journeys(FakeHome(), None, clock, store, lambda: SETTINGS)
    params = {"place": "Work", "destination": "zone.work", "origin": "zone.home", "mode": "driving",
              "arrive": leave_by + 1800, "leave_by": leave_by, "watch": watch}
    return journey.remind(**{**params, **kwargs}, satellite=satellite, now=now), params, now


def test_a_yes_sets_the_reminder_and_keeps_the_watch(store, real_clock):
    answer, params, now = remind(store, real_clock)
    assert answer["success"]
    # Said as the moment it rings, which is the reminder's five minutes before the time to leave.
    rings = datetime.fromtimestamp(params["leave_by"] - 300)
    assert answer["message"].startswith(f"I'll remind you at {spoken_clock_time(rings.hour, rings.minute)}")
    [timer] = real_clock.overview()["timers"]
    assert real_clock._timers[timer["id"]]["label"] == "Leave for Work"
    assert real_clock._timers[timer["id"]]["satellite"] == "kitchen"
    assert abs(real_clock.timer_due(timer["id"]) - (params["leave_by"] - 300)) < 3
    # Its journey was looked at for the ask, so the time it was set is its last look.
    assert store.get("watches") == {str(timer["id"]): {
        "destination": "zone.work", "origin": "zone.home", "place": "Work", "arrive": params["arrive"],
        "leave_by": params["leave_by"], "satellite": "kitchen", "seen_home": False, "looked": now.timestamp()}}


def test_a_reminder_already_set_for_it_is_said_and_not_offered_again(store, real_clock, monkeypatch):
    # Asked twice about one shift, as the user did on 18 November: the second answer offered a second reminder.
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    journey = Journeys(FakeHome(), work_at(at(2026, 11, 18, 9)), real_clock, store, lambda: SETTINGS)
    first = ask(journey, "work", leave=True)
    assert first["message"].endswith("so leave by 8:26 AM. Want a reminder?")
    assert journey.remind(**first["ask_first"].params, satellite="kitchen", now=EIGHT)["success"]

    again = ask(journey, "my shift", leave=True)
    assert again == {"success": True, "message": "Work starts at 9:00 AM. The drive is 24 minutes, so leave by 8:26 AM. "
                                                 "Your reminder's set for 8:21 AM."}
    # However the time was given, and for a walk as for a drive.
    said = ask(journey, "work", leave=True, arrive_at="09:00")
    assert said["message"].endswith("to be there for 9:00 AM. Your reminder's set for 8:21 AM.") and "ask_first" not in said
    assert "ask_first" not in ask(journey, "work", "walking", leave=True)
    assert len(real_clock.overview()["timers"]) == 1

    # One for another place, or for a later arrival at the same one, is offered as ever.
    uni = Journeys(FakeHome(), FakeCalendar([event(at(2026, 11, 18, 9))], activities=("Uni",)), real_clock, store,
                   lambda: SETTINGS)
    assert ask(uni, "uni", leave=True)["message"].endswith("so leave by 8:26 AM. Want a reminder?")
    # Once it has rung or been cancelled, it's offered again.
    [timer] = real_clock.overview()["timers"]
    assert real_clock.drop_timer(timer["id"])
    assert ask(journey, "work", leave=True)["message"].endswith("Want a reminder?")


def test_a_reminder_for_an_earlier_arrival_doesnt_stand_in_for_a_later_one(store, real_clock, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    journey = Journeys(FakeHome(), None, real_clock, store, lambda: SETTINGS)
    # A reminder to leave for Work which rings at 6:00 PM, after the 9:00 AM arrival asked about now.
    real_clock.set_timer(36000, label="Leave for Work", is_reminder=True)
    answer = ask(journey, "work", leave=True, arrive_at="09:00")
    assert answer["message"].endswith("Want a reminder?") and "ask_first" in answer


def test_a_walk_is_reminded_but_not_watched(store, real_clock):
    answer, params, now = remind(store, real_clock, watch=False, mode="walking")
    assert answer["success"] and len(real_clock.overview()["timers"]) == 1
    assert store.get("watches") == {}


@pytest.mark.parametrize("leave_in", [200, 330, -30])
def test_a_reminder_almost_due_is_set_a_minute_on(store, real_clock, leave_in):
    # Five minutes before a time to leave which is under six minutes off has gone, or all but.
    answer, params, now = remind(store, real_clock, leave_in=leave_in)
    assert answer["success"]
    [timer] = real_clock.overview()["timers"]
    assert abs(real_clock.timer_due(timer["id"]) - (now.timestamp() + 60)) < 3


def test_the_reminder_minutes_are_read_at_each_use(store, real_clock):
    answer, params, now = remind(store, real_clock, leave_in=3600)
    [timer] = real_clock.overview()["timers"]
    assert abs(real_clock.timer_due(timer["id"]) - (params["leave_by"] - 300)) < 3
    journey = Journeys(FakeHome(), None, real_clock, store, lambda: dict(SETTINGS, reminder_minutes=0))
    journey.remind("Uni", "zone.uni", "zone.home", "walking", params["arrive"], params["leave_by"], False, now=now)
    due = real_clock.timer_due(timer["id"] + 1)
    assert abs(due - params["leave_by"]) < 3


def test_a_reminder_to_leave_from_where_the_user_is_is_private_and_its_time_kept_from_claude(store, real_clock):
    # When it rings, less the arrival Claude can read on the calendar, is the journey from where
    # the user is - so the reply is theirs alone, and the timers Claude is told of keep only its name.
    answer, params, now = remind(store, real_clock, watch=False, mode="walking", origin="person.sam")
    assert answer["success"] and answer["private"] is True
    from_home, params, now = remind(store, real_clock, leave_in=7200)
    assert from_home["success"] and "private" not in from_home
    private, public = real_clock.describe_all()
    assert private == "Leave for Work reminder"
    assert public.startswith("Leave for Work for ")


def test_the_clocks_refusal_is_passed_on(store):
    class RefusingClock:
        def set_timer(self, **asked):
            return {"success": False, "message": "That reminder's already set."}

    answer, params, now = remind(store, RefusingClock())
    assert answer == {"success": False, "message": "That reminder's already set."}
    assert store.get("watches") == {}


def test_a_satellite_which_has_gone_is_told_so_and_nothing_is_kept(store, real_clock):
    real_clock.let_in = lambda satellite: False
    answer, params, now = remind(store, real_clock, satellite="bedroom")
    assert answer["success"] is False and "gone" in answer["message"]
    assert real_clock.overview()["timers"] == [] and store.get("watches") == {}


def test_the_reminder_is_said_and_set_in_the_minute_asked_for_however_the_second_falls(store, real_clock, monkeypatch):
    # A time to leave is always on a whole minute, and now is not: 0.7 of a second past one made it ring a
    # moment before the minute, which was then said as the minute before. At noon today, so nothing crosses
    # midnight, which would make it said with "tomorrow" whenever the test is run late in the evening. Both
    # remind and the clock read now as this, through its argument and time.time.
    leave_by = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    now = leave_by - timedelta(minutes=30) + timedelta(seconds=0.7)
    monkeypatch.setattr(time, "time", lambda: now.timestamp())
    journey = Journeys(FakeHome(), None, real_clock, store, lambda: SETTINGS)
    answer = journey.remind("Work", "zone.work", "zone.home", "driving", leave_by.timestamp() + 1800,
                            leave_by.timestamp(), True, satellite="kitchen", now=now)
    # As the local clock reads it, as remind says it: on the day the clocks change, noon in the offset of the
    # moment the test runs may be another hour there.
    rings = (leave_by - timedelta(minutes=5)).astimezone()
    assert answer == {"success": True, "message": f"I'll remind you at {spoken_clock_time(rings.hour, rings.minute)}."}
    [timer] = real_clock.overview()["timers"]
    due = real_clock.timer_due(timer["id"])
    assert rings.timestamp() <= due < rings.timestamp() + 1


# Watching a reminder to leave

# Half past seven: the drive to Work must be left for at eight, to be there for half past, so the reminder rings at five to.
MORNING = at(2026, 11, 18, 7, 30).timestamp()
LEAVE_BY = MORNING + 1800
ARRIVE = LEAVE_BY + 1800


def drive_of(minutes):
    return {"seconds": minutes * 60, "clear_seconds": None, "metres": 10300}


class Time:
    """The time now, which is only what a test says it is."""

    def __init__(self, now=MORNING):
        self.now = now


@pytest.fixture
def clock_hands(monkeypatch):
    hands = Time()
    monkeypatch.setattr(time, "time", lambda: hands.now)
    return hands


class Watching:
    """A reminder to leave for Work, set on a real clock and watched, with what the watcher said and where."""

    def __init__(self, store, clock, hands, answer, at_home=True, settings=None, leave_in=1800, satellite="kitchen",
                 start=MORNING, journey_gap=1800, set_early=300):
        """
        The reminder is set set_early seconds before start - by default the five minutes of check_every_minutes,
        as the journey was looked at for the ask then, so the first check, at start, is due a look.
        """
        self.store, self.clock, self.hands, self.start = store, clock, hands, start
        hands.now = start - set_early
        self.settings = dict(SETTINGS, **(settings or {}))
        self.home = FakeHome(answer)
        self.where = at_home
        self.homes_asked = 0
        self.said = []
        self.journey = Journeys(self.home, None, clock, store, lambda: self.settings)
        leave_by = start + leave_in
        now = datetime.fromtimestamp(start - set_early).astimezone()
        self.journey.remind("Work", "zone.work", "zone.home", "driving", leave_by + journey_gap, leave_by, True,
                            satellite=satellite, now=now)
        hands.now = start
        [timer] = clock.overview()["timers"]
        self.id = timer["id"]
        self.watcher = self.make_watcher(self.journey)

    def home_now(self):
        self.homes_asked += 1
        return self.where

    def make_watcher(self, journey):
        return JourneyWatcher(journey, lambda satellite, message: self.said.append((satellite, message)),
                              self.home_now, lambda: self.settings)

    def check(self, later=0):
        self.hands.now = self.start + later
        self.watcher.check(self.hands.now)

    @property
    def watch(self):
        return self.store.get("watches").get(str(self.id))

    @property
    def rings(self):
        return self.clock.timer_due(self.id)


@pytest.fixture
def watching(store, real_clock, clock_hands):
    def make(answer=drive_of(20), **kwargs):
        return Watching(store, real_clock, clock_hands, answer, **kwargs)
    return make


def test_the_reminder_is_rung_at_five_to_eight_and_watched_from_the_start(watching):
    watched = watching()
    assert watched.rings == LEAVE_BY - 300
    assert watched.watch["leave_by"] == LEAVE_BY and watched.watch["arrive"] == ARRIVE


def test_a_reminder_which_has_rung_is_forgotten_and_nothing_is_said_or_asked(watching, real_clock):
    watched = watching()
    real_clock._tick(watched.rings + 1)
    watched.check(1500)
    assert watched.watch is None and watched.said == [] and watched.home.asked == []


def test_a_reminder_cancelled_by_voice_is_forgotten_and_nothing_is_said_or_asked(watching, real_clock):
    watched = watching()
    assert real_clock.cancel_timer(label="Leave for Work")["success"]
    watched.check()
    assert watched.watch is None and watched.said == [] and watched.home.asked == []


def test_a_reminder_which_was_removed_is_forgotten(watching, real_clock):
    watched = watching()
    real_clock.remove("timer", watched.id)
    watched.check()
    assert watched.watch is None and watched.said == [] and watched.home.asked == []


def test_a_reminder_due_but_not_yet_rung_is_left_alone_for_that_look(watching, real_clock):
    watched = watching(drive_of(30))
    due = watched.rings
    watched.check(1501)
    assert watched.home.asked == [] and watched.said == []
    assert watched.watch["leave_by"] == LEAVE_BY and real_clock.timer_due(watched.id) == due
    # The clock rings it, and the next look forgets it.
    real_clock._tick(due + 2)
    watched.check(1510)
    assert watched.watch is None


def test_being_home_in_the_window_is_noted_and_being_away_after_it_drops_the_reminder_and_the_watch(watching, caplog):
    # Half an hour before the time to leave, inside the 45 minutes' window.
    watched = watching()
    assert watched.watch["seen_home"] is False
    watched.check()
    assert watched.watch["seen_home"] is True
    assert len(watched.home.asked) == 1
    watched.where = False
    # The root logger at INFO, so what the clock logs of the removal is seen too.
    with caplog.at_level(logging.INFO):
        watched.check(600)
        # Away once could be a tracker's blip: it's away still a pass later that has him gone.
        assert watched.watch is not None and watched.rings is not None
        watched.check(660)
    assert watched.watch is None and watched.rings is None and watched.said == []
    assert "Dropped the reminder to leave, as Home Assistant says the user has left" in caplog.text
    assert f"Dropped timer {watched.id}" in caplog.text
    assert "Work" not in caplog.text and "settings page" not in caplog.text
    # Gone, so not looked at again.
    assert len(watched.home.asked) == 2


def test_one_away_reading_between_home_ones_keeps_the_reminder(watching):
    # A phone tracker which flaps for a minute - a router tracker while the phone sleeps -
    # dropped a reminder he'd asked for, without a word: he found out when it didn't ring.
    watched = watching()
    watched.check()
    for later, where in ((600, False), (660, True), (720, False)):
        watched.where = where
        watched.check(later)
        assert watched.watch is not None and watched.rings is not None
    # Not knowing where he is says nothing either way, and away a pass on still has him gone.
    watched.where = None
    watched.check(750)
    assert watched.watch is not None
    watched.where = False
    watched.check(780)
    assert watched.watch is None and watched.rings is None and watched.said == []


def test_away_hours_before_the_window_isnt_having_left_and_nothing_is_asked(watching):
    # Asked at nine about being somewhere for six, he pops out at eleven: the reminder is still wanted.
    watched = watching(leave_in=4 * 3600)
    watched.check()
    watched.where = False
    watched.check(3600)
    assert watched.watch["seen_home"] is False and watched.rings == MORNING + 4 * 3600 - 300
    assert watched.homes_asked == 0 and watched.home.asked == [] and watched.said == []


def test_away_from_the_start_of_the_window_isnt_having_left(watching):
    # At home hours before, which isn't noted, and away once the window opens: he may have left long ago and be
    # on his way back, so it isn't known that he has left for this.
    watched = watching(leave_in=3 * 3600)
    watched.check()
    watched.where = False
    watched.check(3 * 3600 - 44 * 60)
    assert watched.watch["seen_home"] is False and watched.rings is not None
    # It's looked at all the same, for the user is on the way, say, and the reminder is still of use.
    assert watched.homes_asked == 1 and len(watched.home.asked) == 1


def test_away_from_the_start_isnt_having_left(watching):
    watched = watching(at_home=False)
    watched.check()
    assert watched.watch["seen_home"] is False and watched.rings is not None
    # It's looked at all the same, for the user is on the way, say, and the reminder is still of use.
    assert len(watched.home.asked) == 1


@pytest.mark.parametrize("unsure", [None, "raises"])
def test_not_knowing_where_the_user_is_changes_nothing(watching, unsure):
    watched = watching()
    watched.check()
    if unsure:
        def cant():
            raise RuntimeError("no")
        watched.watcher._home_now = cant
    else:
        watched.where = None
    watched.check(600)
    assert watched.watch["seen_home"] is True and watched.rings is not None and watched.said == []


def test_home_is_asked_once_for_all_the_watches_in_a_pass(watching):
    watched = watching()
    watched.journey.remind("Uni", "zone.uni", "zone.home", "driving", LEAVE_BY + 1800, LEAVE_BY + 600, True,
                           satellite="kitchen", now=datetime.fromtimestamp(MORNING).astimezone())
    assert len(watched.store.get("watches")) == 2
    watched.check()
    assert watched.homes_asked == 1


def test_google_isnt_asked_before_the_watch_window(watching):
    # Three hours off, and the window is 45 minutes.
    watched = watching(leave_in=3 * 3600)
    watched.check()
    assert watched.home.asked == [] and watched.said == []
    # 44 minutes before the time to leave it is.
    watched.check(3 * 3600 - 44 * 60)
    assert len(watched.home.asked) == 1


def test_google_isnt_asked_again_within_check_every_minutes_of_the_last_look(watching):
    watched = watching()
    watched.check()
    assert watched.home.asked == [("zone.home", "zone.work", "driving", None)]
    assert watched.watch["looked"] == MORNING
    watched.check(60)
    watched.check(299)
    assert len(watched.home.asked) == 1
    watched.check(300)
    assert len(watched.home.asked) == 2


def test_a_reminder_set_in_the_window_isnt_looked_at_until_check_every_minutes_after_it_was_set(watching):
    # Its journey was looked at for the ask a moment before.
    watched = watching(set_early=0)
    assert watched.watch["looked"] == MORNING
    watched.check()
    watched.check(60)
    watched.check(299)
    assert watched.home.asked == []
    watched.check(300)
    assert len(watched.home.asked) == 1


def test_the_window_and_the_pace_are_read_at_each_use(watching):
    watched = watching(leave_in=3600)
    watched.check()
    assert watched.home.asked == []
    watched.settings["watch_minutes"] = 90
    watched.check()
    assert len(watched.home.asked) == 1
    watched.settings["check_every_minutes"] = 2
    watched.check(120)
    assert len(watched.home.asked) == 2


def test_a_change_of_four_minutes_says_nothing_and_moves_nothing(watching):
    # Twenty-four minutes for a drive of twenty: four minutes earlier, and five is the change which is said.
    watched = watching(drive_of(24))
    watched.check()
    assert watched.said == [] and watched.rings == LEAVE_BY - 300
    assert watched.watch["leave_by"] == LEAVE_BY


def test_a_change_of_the_whole_five_minutes_is_said(watching):
    watched = watching(drive_of(25))
    watched.check()
    assert watched.said == [("kitchen", "Traffic to Work is heavier now. Leave by 7:55 AM, not 8:00 AM.")]


def test_heavier_traffic_moves_the_reminder_and_is_said_on_the_satellite_that_asked(watching, caplog):
    watched = watching(drive_of(28))
    with caplog.at_level(logging.INFO):
        watched.check()
    assert f"Moved timer {watched.id} to" in caplog.text and "Work" not in caplog.text
    # Eight minutes earlier, and the reminder is five before that.
    assert watched.said == [("kitchen", "Traffic to Work is heavier now. Leave by 7:52 AM, not 8:00 AM.")]
    assert watched.rings == LEAVE_BY - 480 - 300
    assert watched.watch["leave_by"] == LEAVE_BY - 480
    # The drive's rounded up to a minute and nothing else is asked for.
    assert len(watched.home.asked) == 1


def test_eased_traffic_moves_the_reminder_later_and_is_said(watching):
    watched = watching(drive_of(12))
    watched.check()
    assert watched.said == [("kitchen", "Traffic to Work has eased. Leave by 8:08 AM, not 8:00 AM.")]
    assert watched.rings == LEAVE_BY + 480 - 300
    assert watched.watch["leave_by"] == LEAVE_BY + 480


def test_a_part_minute_of_drive_is_rounded_up(watching):
    watched = watching({"seconds": 28 * 60 - 59, "clear_seconds": None, "metres": 10300})
    watched.check()
    assert watched.said[0][1].endswith("Leave by 7:52 AM, not 8:00 AM.")


@pytest.mark.parametrize("arrive", [
    # 01:30 GMT on the day the clocks go back, and 01:30 GMT, which is 02:30 BST, on the day they go forward: in
    # London the wall clock's hour is repeated or skipped between the time to leave and the arrival. In UTC
    # nothing changes, and the time to leave is the same.
    datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).timestamp(),
    datetime(2026, 3, 29, 1, 30, tzinfo=timezone.utc).timestamp()])
def test_the_time_to_leave_is_the_arrival_less_the_journey_and_buffer_whatever_the_clocks_do(watching, arrive):
    # A drive of 30 minutes and the 10 of buffer is 40 minutes before arriving, which was 50 when it was set: it
    # has eased by 10 minutes, whichever way the clocks change in between.
    leave_by = arrive - 3000
    watched = watching(drive_of(30), start=leave_by - 1800, journey_gap=3000)
    assert watched.watch["leave_by"] == leave_by
    watched.check()
    assert [message.split(".")[0] for _, message in watched.said] == ["Traffic to Work has eased"]
    assert watched.watch["leave_by"] == arrive - 2400
    assert watched.rings == arrive - 2400 - 300


def test_a_watch_without_a_satellite_is_said_on_the_default_one(watching):
    watched = watching(drive_of(28), satellite=None)
    watched.check()
    assert [satellite for satellite, _ in watched.said] == [None]


def test_the_change_is_saved_before_it_is_said(watching):
    watched = watching(drive_of(28))
    seen = []
    watched.watcher._say = lambda satellite, message: seen.append((watched.watch["leave_by"], watched.rings))
    watched.check()
    assert seen == [(LEAVE_BY - 480, LEAVE_BY - 480 - 300)]


def test_the_reminder_minutes_and_buffer_are_read_at_each_use(watching):
    watched = watching(drive_of(28), settings={"reminder_minutes": 10, "buffer_minutes": 15})
    watched.check()
    # Thirteen minutes earlier than the eight o'clock, with a reminder ten before.
    assert watched.watch["leave_by"] == LEAVE_BY - 780
    assert watched.said[0][1].endswith("Leave by 7:47 AM, not 8:00 AM.")
    assert watched.rings == LEAVE_BY - 780 - 600


def test_a_reminder_is_never_moved_to_before_a_minute_from_now(watching):
    # Leave by 7:34, so the reminder would be for 7:29, which has gone.
    watched = watching(drive_of(46))
    watched.check()
    assert watched.said == [("kitchen", "Traffic to Work is heavier now. Leave by 7:34 AM, not 8:00 AM.")]
    assert watched.rings == MORNING + 60


@pytest.mark.parametrize("minutes", [49, 60, 90])
def test_a_time_to_leave_under_two_minutes_off_or_past_says_to_leave_now_and_ends_the_watch(
        watching, minutes, caplog):
    watched = watching(drive_of(minutes))
    with caplog.at_level(logging.INFO):
        watched.check()
    assert f"Dropped timer {watched.id}" in caplog.text
    assert "Work" not in caplog.text and "settings page" not in caplog.text
    assert watched.said == [("kitchen", "Traffic to Work is heavier now. You need to leave now.")]
    assert watched.rings is None and watched.watch is None


def test_a_reminder_which_cant_be_moved_is_forgotten_and_nothing_is_said(watching, monkeypatch):
    watched = watching(drive_of(28))
    # It rang, or was cancelled, between the clock being asked and the move.
    monkeypatch.setattr(watched.clock, "move_timer", lambda timer_id, due_at: False)
    watched.check()
    assert watched.said == [] and watched.watch is None


@pytest.mark.parametrize("answer", [
    None, requests.ConnectionError("down"), requests.Timeout("slow"), NoJourneys(), NotAllowed("no"), ValueError("odd")])
def test_a_look_which_fails_leaves_the_reminder_and_says_nothing(watching, answer, caplog):
    watched = watching(answer)
    with caplog.at_level(logging.WARNING, logger="voice_assistant.journeys"):
        watched.check()
        watched.check(300)
        watched.check(600)
    assert watched.said == [] and watched.rings == LEAVE_BY - 300
    assert watched.watch["leave_by"] == LEAVE_BY and len(watched.home.asked) == 3
    # Once for the watch, by the kind of failure, and never the place.
    failed = [record for record in caplog.records if "Couldn't look at the traffic" in record.message]
    assert len(failed) == 1 and "Work" not in failed[0].message and "zone" not in failed[0].message


def test_a_look_which_fails_is_not_tried_again_until_check_every_minutes_on(watching):
    watched = watching(requests.ConnectionError("down"))
    watched.check()
    watched.check(60)
    assert len(watched.home.asked) == 1


def test_a_look_which_works_after_one_which_failed_is_acted_on_and_a_new_failure_logged_again(watching, caplog):
    watched = watching([requests.ConnectionError("down"), drive_of(28), requests.ConnectionError("down")])
    with caplog.at_level(logging.WARNING, logger="voice_assistant.journeys"):
        watched.check()
        watched.check(300)
        assert len(watched.said) == 1
        watched.check(600)
    assert len([r for r in caplog.records if "Couldn't look at the traffic" in r.message]) == 2


def test_at_the_cap_nothing_is_asked_and_the_reminder_stays(watching):
    watched = watching(settings={"monthly_requests": 0})
    watched.check()
    assert watched.home.asked == [] and watched.said == [] and watched.rings == LEAVE_BY - 300


def test_each_look_is_counted_against_the_month(watching, store):
    watched = watching()
    watched.check()
    watched.check(300)
    assert store.get("requests") == 2


def test_a_restart_carries_on_and_doesnt_say_a_change_again(watching, store, tmp_path, make_config, clock_hands):
    watched = watching(drive_of(28))
    watched.check()
    assert len(watched.said) == 1
    # A new brain on the same files.
    clock = Clock(on_timer_finished=lambda *args, **kwargs: None, config=make_config(timers={"announcements": 1}),
                  start=False)
    again = ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS)
    journey = Journeys(watched.home, None, clock, again, lambda: watched.settings)
    restarted = watched.make_watcher(journey)
    assert again.get("watches")[str(watched.id)]["leave_by"] == LEAVE_BY - 480
    # Not looked at yet, as it was a moment ago...
    clock_hands.now = MORNING + 60
    restarted.check(clock_hands.now)
    assert len(watched.home.asked) == 1
    # ...and when it is, the same traffic is the time to leave already said.
    clock_hands.now = MORNING + 300
    restarted.check(clock_hands.now)
    assert len(watched.home.asked) == 2 and len(watched.said) == 1
    assert clock.timer_due(watched.id) == LEAVE_BY - 480 - 300


def test_a_watch_which_fails_doesnt_stop_the_others_or_the_pass(watching, caplog):
    watched = watching(drive_of(28))
    first = watched.id
    watched.journey.remind("Uni", "zone.uni", "zone.home", "driving", ARRIVE, LEAVE_BY, True, satellite="bedroom",
                           now=datetime.fromtimestamp(MORNING).astimezone())
    real_due = watched.clock.timer_due

    def due(timer_id):
        if timer_id == first:
            raise RuntimeError("broken")
        return real_due(timer_id)

    watched.clock.timer_due = due
    with caplog.at_level(logging.ERROR, logger="voice_assistant.journeys"):
        # Five minutes after the second was set, so it is due a look.
        watched.check(300)
    assert "Watching a reminder to leave failed" in caplog.text
    assert [satellite for satellite, _ in watched.said] == ["bedroom"]


def test_a_pass_which_fails_is_logged_and_never_raised(store, real_clock, caplog):
    watcher = JourneyWatcher(Journeys(FakeHome(), None, real_clock, store, lambda: SETTINGS),
                             lambda satellite, message: None, lambda: True, lambda: SETTINGS)

    def fails(now):
        raise RuntimeError("broken")

    watcher.check = fails
    with caplog.at_level(logging.ERROR, logger="voice_assistant.journeys"):
        watcher._pass()
    assert "Watching reminders to leave failed" in caplog.text


def test_nothing_is_watched_with_no_clock(store):
    watcher = JourneyWatcher(Journeys(FakeHome(), None, None, store, lambda: SETTINGS),
                             lambda satellite, message: None, lambda: True, lambda: SETTINGS)
    watcher.check(MORNING)


def test_the_thread_runs_the_passes_and_stops(store, real_clock, monkeypatch):
    monkeypatch.setattr(journeys, "PASS_EVERY", 0.01)
    watcher = JourneyWatcher(Journeys(FakeHome(), None, real_clock, store, lambda: SETTINGS),
                             lambda satellite, message: None, lambda: True, lambda: SETTINGS)
    passes = threading.Event()
    watcher.check = lambda now: passes.set()
    watcher.start()
    try:
        assert passes.wait(5)
        assert any(thread.name == "journeys" and thread.is_alive() for thread in threading.enumerate())
    finally:
        watcher.stop()
    assert not any(thread.name == "journeys" for thread in threading.enumerate())


# A journey asked for at the user's phone - see docs/decisions/0058. The phone is in the middle of the North Sea.

SEA = {"latitude": 55.5, "longitude": 3.25, "accuracy": 12.5, "age": 1.5}
AT_SEA = "55.50000,3.25000"
NO_DRIVE = {"seconds": 1440, "clear_seconds": None, "metres": 10300}


class PhoneHome(FakeHome):
    """Home Assistant with the zones' places, and how long ago the user's was heard of, in minutes."""

    def __init__(self, *args, seen=0, spot=(55.25, 3.5), **kwargs):
        super().__init__(*args, **kwargs)
        self.seen, self.spot, self.read = seen, spot, []

    # Where Home Assistant has the user, or None for a person with no place.
    where = None

    def person_spot(self, entity_id):
        self.read.append(entity_id)
        return self.where

    def person_seen(self, entity_id):
        self.read.append(entity_id)
        if isinstance(self.seen, Exception):
            raise self.seen
        return None if self.seen is None else time.time() - self.seen * 60

    def zone_spot(self, entity_id):
        self.read.append(entity_id)
        if isinstance(self.spot, Exception):
            raise self.spot
        return self.spot


class FakePhone:
    """The user's phone: where it says it is, and what comes of a journey opened on it."""

    def __init__(self, here=SEA, opened=None, said_home=False, drive=None):
        self.here = here
        self.said_home, self.drive = said_home, drive
        self.result = {"app": "waze", "shown": "open", "on_top": True} if opened is None else opened
        self.asked, self.opened = 0, []

    def ask_where(self, name=False):
        self.asked += 1
        return self.here

    def open_journey(self, app, name, mode, spot=None, metres=None):
        self.opened.append((app, name, mode, spot) if metres is None else (app, name, mode, spot, metres))
        return self.result or None


def at_phone(store, home=None, calendar=None, **kwargs):
    journey = make(store, home or PhoneHome(NO_DRIVE), calendar, **kwargs)
    journey.goes_out = lambda satellite: satellite in ("phone", "mac")
    return journey


def test_a_journey_asked_for_at_a_phone_starts_where_it_is(store):
    home, phone = PhoneHome(NO_DRIVE), FakePhone()
    answer = ask(at_phone(store, home), "work", satellite="phone", phone=phone)
    assert answer["message"] == "The drive to Work is 24 minutes, 6.4 miles."
    assert home.asked == [(AT_SEA, "zone.work", "driving", None)]
    # Nothing is read of Home Assistant's idea of where he is, and the ask is counted like any other.
    assert home.read == [] and store.get("requests") == 1


def test_a_phone_is_only_asked_where_it_is_when_that_is_where_the_journey_starts(store):
    phone, journey = FakePhone(), at_phone(store)
    # Nor before the place is known, nor of one which is no place.
    for place, start in (("work", "my gran's"), ("work", "home"), ("my aunt's", None), ("person.sam", None)):
        ask(journey, place, start=start, satellite="phone", phone=phone)
    journey.set_travels("phone", False)
    ask(journey, "work", satellite="phone", phone=phone)
    assert phone.asked == 0
    assert journey.home.asked[-1][0] == "zone.home"
    journey.set_travels("phone", True)
    ask(journey, "work", start="here", satellite="phone", phone=phone)
    assert phone.asked == 1


@pytest.mark.parametrize("here", [None, {"problem": "off"}, {"problem": "none"}])
@pytest.mark.parametrize("seen, note", [
    (None, ""), (3, ""), (14.5, ""), (16.5, " That's from where you were 16 minutes ago."),
    (125, " That's from where you were 2 hours and 5 minutes ago."), (requests.ConnectionError("no"), "")])
def test_with_no_answer_it_starts_where_home_assistant_has_the_user_and_says_if_that_is_old(store, here, seen, note):
    home = PhoneHome(NO_DRIVE, seen=seen)
    answer = ask(at_phone(store, home), "work", satellite="phone", phone=FakePhone(here))
    assert answer["message"] == "The drive to Work is 24 minutes, 6.4 miles." + note
    assert home.asked == [("person.sam", "zone.work", "driving", None)]


def test_that_location_could_be_allowed_is_said_once_a_day(store, monkeypatch, tmp_path):
    journey, refused = at_phone(store), FakePhone({"problem": "refused"})
    hint = " Allow location in the Nova app and I can work it out from where you are."
    assert ask(journey, "work", satellite="phone", phone=refused)["message"].endswith("6.4 miles." + hint)
    assert not ask(journey, "work", satellite="phone", phone=refused)["message"].endswith(hint)
    # Nor after a restart, and it is another phone's too.
    again = at_phone(ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS))
    again.goes_out = lambda satellite: True
    assert "Allow" not in ask(again, "work", satellite="phone", phone=refused)["message"]
    assert hint in ask(again, "work", satellite="phone-2", phone=refused)["message"]
    monkeypatch.setattr(journeys, "date", type("Tomorrow", (date,), {"today": classmethod(lambda cls: date(2030, 1, 1))}))
    assert hint in ask(again, "work", satellite="phone", phone=refused)["message"]


def test_a_note_comes_before_the_question_an_answer_ends_with(store):
    home = PhoneHome(NO_DRIVE, seen=20)
    journey = at_phone(store, home, work_at(at(2026, 11, 18, 9)))
    answer = ask(journey, "work", leave=True, satellite="phone", phone=FakePhone(None))
    assert answer["message"].endswith("so leave by 8:26 AM. That's from where you were 20 minutes ago. Want a reminder?")


def test_with_nobody_in_home_assistant_a_phone_which_cant_say_gets_no_journey(store):
    home = PhoneHome(NO_DRIVE, people=[])
    answer = ask(at_phone(store, home), "work", satellite="phone", phone=FakePhone({"problem": "refused"}))
    assert answer == {"success": False, "message": "I can't tell where you are right now. Allow location in the Nova app "
                                                   "and I can work it out from where you are."}
    assert home.asked == []


@pytest.mark.parametrize("mode, app, asked", [
    ("driving", "waze", "Shall I open it in Waze?"), ("walking", "maps", "Shall I open it in Maps?"),
    ("cycling", "maps", "Shall I open it in Maps?"), ("transit", "maps", "Shall I open it in Maps?")])
def test_at_a_phone_the_way_there_is_offered_after_the_time(store, mode, app, asked):
    phone = FakePhone()
    answer = ask(at_phone(store), "work", mode, satellite="phone", phone=phone)
    assert answer["question"] == asked
    assert answer["ask_first"] == Action("open_journey", {"place": "Work", "destination": "zone.work", "mode": mode,
                                                          "app": app})
    # Nothing is opened yet, and where he is isn't in what is kept for a yes.
    assert phone.opened == [] and "55.5" not in str(answer) and "opens" not in answer


def test_the_way_there_isnt_offered_where_it_makes_no_sense(store):
    journey, phone = at_phone(store, calendar=work_at(at(2026, 11, 18, 9))), FakePhone()
    # From a start he named, he isn't there; with a time to leave which is to come he isn't leaving.
    for kwargs in ({"start": "my gran's"}, {"leave": True}, {"leave": True, "arrive_at": "12:00"}):
        assert "question" not in ask(journey, "work", satellite="phone", phone=phone, **kwargs)
    # Not for a journey there is none of.
    journey.home.answer = None
    assert "question" not in ask(journey, "work", satellite="phone", phone=phone)
    # Nor at anything but a phone, a Mac among them.
    journey.home.answer = NO_DRIVE
    for satellite in ("mac", "kitchen", "phone"):
        assert not {"question", "ask_first", "opens"} & set(ask(journey, "work", satellite=satellite))


def test_a_way_he_has_had_opened_or_turned_down_isnt_offered_again(store):
    journey, phone = at_phone(store, calendar=work_at(at(2026, 11, 18, 8, 20)), places_meant=Claude({"the station": STATION})), FakePhone()
    for place, settled in (("work", {"zone.work"}), ("the station", {"leeds station"})):
        answer = ask(journey, place, satellite="phone", phone=phone, settled=settled)
        # Only the time, and nothing is listened for.
        assert "6.4 miles." in answer["message"] and not {"question", "ask_first"} & set(answer)
        # Another place is, and he is taken to this one if he asks for that.
        assert ask(journey, "uni", satellite="phone", phone=phone, settled=settled)["question"] == "Shall I open it in Waze?"
        assert "opens" in ask(journey, place, satellite="phone", phone=phone, settled=settled, open_in="best")
    answer = ask(journey, "work", leave=True, satellite="phone", phone=phone, settled={"zone.work"})
    assert answer["message"].endswith("so you need to leave now.") and "question" not in answer


@pytest.mark.parametrize("start", [None, "here"])
def test_when_to_leave_asked_at_a_phone_at_home_is_from_home_and_watched_for_the_traffic(store, real_clock, monkeypatch, start):
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    home, phone = PhoneHome(NO_DRIVE), FakePhone(said_home=True)
    journey = Journeys(home, work_at(at(2026, 11, 18, 9)), real_clock, store, lambda: SETTINGS, goes_out=lambda satellite: True)
    answer = ask(journey, "work", leave=True, start=start, satellite="phone", phone=phone)
    assert home.asked[-1][0] == "zone.home" and phone.asked == 0
    # How far it is says nothing of where he is, as at any satellite in the house.
    assert "private" not in answer
    offered = answer["ask_first"].params
    assert offered["origin"] == "zone.home" and offered["watch"] is True
    journey.remind(**offered, satellite="phone", now=EIGHT)
    assert [watch["origin"] for watch in store.get("watches").values()] == ["zone.home"]


def test_a_phone_which_hasnt_said_it_is_home_leaves_from_where_it_is(store):
    home, phone = PhoneHome(NO_DRIVE), FakePhone()
    journey = at_phone(store, home, work_at(at(2026, 11, 18, 9)))
    answer = ask(journey, "work", leave=True, satellite="phone", phone=phone)
    assert home.asked[-1][0] == AT_SEA and answer["ask_first"].params["watch"] is False
    # At home, only the time to leave is: how long it takes is from where the phone is, and a start he names is that.
    phone.said_home = True
    ask(journey, "work", satellite="phone", phone=phone)
    assert home.asked[-1][0] == AT_SEA
    ask(journey, "work", leave=True, start="my gran's", satellite="phone", phone=phone)
    assert home.asked[-1][0] not in (AT_SEA, "zone.home")


def test_time_to_go_from_home_to_a_place_by_name_gives_the_phone_its_length_to_measure_by(store):
    journey = at_phone(store, places_meant=Claude({"the station": STATION}))
    answer = ask(journey, "the station", leave=True, arrive_at="08:20", satellite="phone", phone=FakePhone(said_home=True))
    assert answer["ask_first"].params["metres"] == 10300


def test_the_way_there_is_offered_when_it_is_time_to_go(store):
    journey = at_phone(store, calendar=work_at(at(2026, 11, 18, 8, 20)))
    answer = ask(journey, "work", leave=True, satellite="phone", phone=FakePhone())
    assert answer["message"].endswith("so you need to leave now.") and answer["question"] == "Shall I open it in Waze?"


@pytest.mark.parametrize("mode, open_in, app, said", [
    ("driving", "best", "waze", "It's 24 minutes to Work."), ("driving", "maps", "maps", "It's 24 minutes to Work."),
    ("walking", "best", "maps", "It's 24 minutes to Work on foot."),
    ("walking", "waze", "waze", "It's 24 minutes to Work on foot."),
    ("cycling", "best", "maps", "It's 24 minutes to Work by bike."),
    ("transit", "best", "maps", "It's 24 minutes to Work by public transport."),
    ("driving", "bing", "waze", "It's 24 minutes to Work.")])
def test_asked_to_be_taken_there_it_says_the_time_and_opens_it_without_a_question(store, mode, open_in, app, said):
    home = PhoneHome({"seconds": 1440, "clear_seconds": 600, "metres": 10300})
    answer = ask(at_phone(store, home), "work", mode, satellite="phone", phone=FakePhone(), open_in=open_in)
    assert answer["success"] and answer["message"] == said
    assert answer["opens"] == Action("open_journey", {"place": "Work", "destination": "zone.work", "mode": mode, "app": app})
    assert not {"question", "ask_first"} & set(answer)


def test_a_time_which_cant_be_had_doesnt_keep_him_from_being_taken_there(store):
    claude = Claude({"the Harbour Market": Meant("Harbour Market", "Leeds", "", "place")})
    journey = at_phone(store, PhoneHome(requests.ConnectionError("down")), places_meant=claude)
    answer = ask(journey, "the Harbour Market", satellite="phone", phone=FakePhone(IN_LEEDS), open_in="best")
    # Nobody could look for it, nor say how far it is, so he is asked about it first.
    assert answer["message"] == "The nearest I found is Harbour Market. Is that the one?" and "opens" not in answer
    answer = ask(journey, satellite="phone", phone=FakePhone(IN_LEEDS), **answer["ask_first"].params)
    assert (answer["success"], answer["message"]) == (True, CANT_REACH)
    assert answer["opens"].params["destination"] == "Harbour Market, Leeds"
    # A place which Google knows no way to, or Nova no place of, is opened nowhere.
    journey.home.answer = None
    for place in ("the Harbour Market", "my aunt's"):
        answer = ask(journey, place, satellite="phone", phone=FakePhone(), open_in="best")
        assert not answer["success"] and "opens" not in answer


def test_taken_there_anywhere_but_at_a_phone_is_only_the_time(store):
    assert ask(at_phone(store), "work", satellite="kitchen", open_in="best") == {
        "success": True, "message": "The drive to Work is 24 minutes, 6.4 miles."}


@pytest.mark.parametrize("opened, said, as_asked", [
    ({"app": "waze", "shown": "open", "on_top": True}, "Opening Waze.", True),
    ({"app": "maps", "shown": "open", "on_top": True}, "I can't open Waze on your phone, so I'm opening Maps.", False),
    ({"app": "waze", "shown": "notification", "on_top": True}, "It's in your notifications.", False),
    ({"app": "waze", "shown": "notification", "on_top": False},
     "It's in your notifications. Allow Nova to appear on top and I can open it for you.", False),
    ({"app": "maps", "shown": "notification", "on_top": True},
     "I can't open Waze on your phone, so it's in your notifications to open in Maps.", False)])
def test_opening_the_way_says_what_came_of_it(store, opened, said, as_asked):
    phone = FakePhone(opened=opened)
    assert at_phone(store).open_way("Work", "zone.work", "driving", "waze", phone, "phone") == {
        "success": True, "message": said, "as_asked": as_asked}
    # A zone goes with where it is, as its name means nothing to a map app.
    assert phone.opened == [("waze", "Work", "driving", (55.25, 3.5))]


def test_that_nova_could_appear_on_top_is_said_once_a_day(store):
    phone = FakePhone(opened={"app": "maps", "shown": "notification", "on_top": False})
    journey = at_phone(store)
    said = [journey.open_way("the station", "the station", "walking", "maps", phone, "phone")["message"] for _ in range(2)]
    assert said == ["It's in your notifications. Allow Nova to appear on top and I can open it for you.",
                    "It's in your notifications."]
    # A place he said goes as he said it.
    assert phone.opened[0] == ("maps", "the station", "walking", None)


@pytest.mark.parametrize("spot", [None, requests.ConnectionError("no")])
def test_a_zone_whose_place_cant_be_read_is_never_looked_for_by_its_name(store, spot):
    # "Work" in Waze's search could be anything called that.
    phone = FakePhone()
    answer = at_phone(store, PhoneHome(spot=spot)).open_way("Work", "zone.work", "driving", "waze", phone, "phone")
    assert answer == {"success": False, "message": "I couldn't open it on your phone."} and phone.opened == []


@pytest.mark.parametrize("opened", [{"app": None, "shown": "none", "on_top": True}, {}])
def test_a_phone_which_couldnt_open_it_or_never_said_is_said_so(store, opened):
    answer = at_phone(store).open_way("Work", "zone.work", "driving", "waze", FakePhone(opened=opened), "phone")
    assert answer == {"success": False, "message": "I couldn't open it on your phone."}


def test_where_the_phone_is_is_kept_nowhere_and_logged_nowhere(store, tmp_path, caplog, real_clock, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    journey = Journeys(PhoneHome(NO_DRIVE), work_at(at(2026, 11, 18, 9)), real_clock, store, lambda: SETTINGS,
                       goes_out=lambda satellite: True)
    with caplog.at_level(logging.DEBUG):
        answers = [ask(journey, "work", satellite="phone", phone=FakePhone(), **kwargs)
                   for kwargs in ({}, {"open_in": "best"}, {"leave": True}, {"mode": "transit"})]
        journey.home.answer = requests.ConnectionError("down")
        answers.append(ask(journey, "work", satellite="phone", phone=FakePhone()))
        # The reminder to leave, too, which is set for from where he was.
        offered = answers[2]["ask_first"].params
        assert offered["origin"] == "here" and offered["watch"] is False
        reminded = journey.remind(**offered, satellite="phone", now=EIGHT)
    assert reminded["success"] and reminded["private"] is True
    assert [asked[0] for asked in journey.home.asked] == [AT_SEA] * len(answers)
    kept = "".join(file.read_text() for file in tmp_path.rglob("*") if file.is_file())
    for part in ("55.5", "3.25", "3.250", "10300"):
        assert part not in caplog.text and part not in kept and part not in str(answers) + str(vars(journey))


# "Travels with you", which a phone and a Mac do until it is switched off

def test_a_phone_and_a_mac_travel_until_they_are_switched_off(store, tmp_path):
    journey = at_phone(store)
    assert [journey.travels(name) for name in ("phone", "mac", "pc", "kitchen", None)] == [True, True, False, False, False]
    # Nothing is written for them: never touched is on neither list, and off is on its own.
    assert not (tmp_path / "journeys.json").exists()
    journey.set_travels("mac", False)
    kept = json.loads((tmp_path / "journeys.json").read_text())
    assert (kept["travelling"], kept["staying"]) == ([], ["mac"])
    again = at_phone(ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS))
    assert not again.travels("mac") and again.travels("phone")
    again.set_travels("mac", True)
    assert again.travels("mac") and again.store.get("staying") == []
    again.set_travels("pc", True)
    assert again.travels("pc")


def test_a_file_from_before_is_read_with_whoever_was_on_still_on(tmp_path):
    # An older version kept only those switched on, so off and never touched look the same: a phone and a Mac are on.
    path = tmp_path / "journeys.json"
    path.write_text(json.dumps({"month": "2026-11", "requests": 4, "watches": {}, "travelling": ["pc"]}))
    journey = at_phone(ChoiceStore(str(path), JOURNEY_DEFAULTS))
    assert [journey.travels(name) for name in ("pc", "mac", "phone", "kitchen")] == [True, True, True, False]
    assert journey.store.get("requests") == 4


def test_one_which_is_removed_is_as_if_never_touched(store):
    journey = at_phone(store)
    for on in (True, False):
        journey.set_travels("mac", on)
        journey.set_travels("pc", on)
        journey.forget_travels("mac")
        journey.forget_travels("pc")
        assert journey.travels("mac") and not journey.travels("pc")
        assert journey.store.get("travelling") == journey.store.get("staying") == []


def test_a_mac_nobody_switched_on_starts_from_the_user_when_they_are_out_and_is_home_with_them(store):
    out = [{"id": "person.sam", "name": "Sam", "state": "not_home", "devices": []}]
    home = PhoneHome(NO_DRIVE, people=out, seen=600)
    journey = at_phone(store, home, work_at(at(2026, 11, 18, 9)))
    answer = ask(journey, "work", satellite="mac")
    assert home.asked[-1][0] == "person.sam"
    # Only a phone's answer says how old the place is, as only a phone could have said better.
    assert answer["message"] == "The drive to Work is 24 minutes, 6.4 miles."
    # At home it is as it always was: a reminder to leave which is watched for the traffic, and nothing private.
    home.people_list = [{**out[0], "state": "home"}]
    answer = ask(journey, "work", leave=True, satellite="mac")
    assert home.asked[-1][0] == "zone.home" and "private" not in answer
    assert answer["ask_first"].params["watch"] is True
    # Nor does it need anybody in Home Assistant.
    home.people_list = []
    assert ask(journey, "work", satellite="mac")["success"] and home.asked[-1][0] == "zone.home"


def test_a_phone_which_doesnt_travel_is_taken_home_all_the_same_with_no_time(store):
    home, phone = PhoneHome(NO_DRIVE), FakePhone()
    journey = at_phone(store, home)
    journey.set_travels("phone", False)
    answer = ask(journey, "home", satellite="phone", phone=phone, open_in="best")
    # Asked only as if from home, "You're already there." would be said to him anywhere.
    assert answer["success"] and answer["message"] == "Okay, I'll open it."
    assert answer["opens"].params == {"place": "Home", "destination": "zone.home", "mode": "driving", "app": "waze"}
    assert home.asked == [] and phone.asked == 0
    # Asked how long it takes, it is as it was.
    assert ask(journey, "home", satellite="phone", phone=phone)["message"] == "You're already there."


@pytest.mark.parametrize("kwargs", [{}, {"open_in": "best"}, {"mode": "transit"}, {"leave": True, "arrive_at": "08:20"}])
def test_the_phone_is_told_how_long_the_journey_to_a_name_is_which_it_measures_places_by(store, kwargs):
    phone, journey = FakePhone(IN_LEEDS), at_phone(store, places_meant=Claude({"the station": STATION}))
    answer = ask(journey, "the station", satellite="phone", phone=phone, **kwargs)
    way = answer.get("opens") or answer["ask_first"]
    assert way.params["metres"] == 10300 and "metres" not in answer
    journey.open_way(**way.params, phone=phone, satellite="phone")
    assert phone.opened[0][1:] == ("Leeds Station", way.params["mode"], None, 10300)


def test_a_journey_from_anywhere_but_the_phone_gives_it_no_length_to_measure_by(store):
    journey = at_phone(store, places_meant=Claude({"the station": STATION}))
    # From where Home Assistant has him, or from home, or none was worked out.
    from_person = ask(journey, "the station", satellite="phone", phone=FakePhone(None))
    journey.home.answer = requests.ConnectionError("down")
    unknown = ask(journey, "the station", satellite="phone", phone=FakePhone(), open_in="best")
    # Asked first whether it is the one, as nothing says where it is.
    unknown = ask(journey, satellite="phone", phone=FakePhone(), **unknown["ask_first"].params)
    journey.home.answer = NO_DRIVE
    journey.set_travels("phone", False)
    from_home = ask(journey, "the station", satellite="phone", phone=FakePhone())
    for way in (from_person["ask_first"], unknown["opens"], from_home["ask_first"]):
        assert "metres" not in way.params
    # Nor a zone, which has a point of its own.
    journey.set_travels("phone", True)
    assert "metres" not in ask(journey, "work", satellite="phone", phone=FakePhone())["ask_first"].params


def test_one_let_go_of_at_the_phone_as_he_spoke_again_is_nothing_to_say(store):
    phone = FakePhone(opened={"app": "waze", "shown": "dropped", "on_top": True})
    assert at_phone(store).open_way("the station", "the station", "driving", "waze", phone, "phone") == {
        "success": True, "message": "Okay, I'll leave it.", "as_asked": True}


# A place said by name, which Claude puts right by the town the user is in and Google's place search finds. The
# points are in the North Sea.

IN_LEEDS = {**SEA, "town": "Leeds", "place": "Example Road, Leeds"}
ABBEY = Meant("Kirkstall Abbey", "Leeds", "West Yorkshire", "place")
STATION = Meant("Leeds Station", "Leeds", "West Yorkshire", "place")
ABBEY_FOUND = Found("Kirkstall Abbey", "Abbey Rd, Leeds LS1 1AA, UK", 55.6, 3.3)
AT_ABBEY = "55.60000,3.30000"
WHITBY = Meant("Whitby", "", "North Yorkshire", "town")
ASDA = Meant("Asda", "", "", "chain")


class Claude:
    """Claude's answers to which places were meant, by the words heard: as they are for others, or None as it fails."""

    def __init__(self, right):
        self.right, self.asked = right, []

    def __call__(self, heard, town, remember):
        self.asked.append((list(heard), town))
        if self.right is None:
            return None
        places = [self.right.get(name, Meant(name, "", "", "place")) for name in heard]
        remember(places)
        return places


class Search:
    """Google's place search, answering each text as it's given."""

    def __init__(self, answers):
        self.answers, self.asked, self.closest = answers, [], []

    def __call__(self, text, near, radius, count, closest):
        self.asked.append((text, near, radius, count))
        self.closest.append(closest)
        answer = self.answers
        if isinstance(answer, dict):
            # A name alone finds the place of that name too, as Google does.
            answer = answer.get(text) or next((found for key, found in answer.items() if key.split(",")[0] == text), [])
        if isinstance(answer, Exception):
            raise answer
        return answer


def bare(message):
    """A question whether a place is the one, without how far it is and how long that takes, which have tests of their own."""
    return re.sub(r", [\d.,]+ miles?, (?:\d+ (?:hours?|minutes?)(?: and )?)+(?: on foot| by \w+(?: \w+)?)(?=\. Is that the one\?$)", "", message)


def ask_out(journey, place, here=IN_LEEDS, **kwargs):
    answer = ask(journey, place, satellite="phone", phone=kwargs.pop("phone", None) or FakePhone(here), **kwargs)
    return {**answer, "message": bare(answer["message"])}


def test_a_name_is_put_right_by_the_town_the_phone_is_in_before_google_is_asked(store):
    home, claude = PhoneHome(NO_DRIVE), Claude({"kirk stall abby": ABBEY})
    answer = ask_out(at_phone(store, home, places_meant=claude), "kirk stall abby")
    # Google finds some place for nearly any name, so it never sees the one which was misheard.
    assert home.asked == [(AT_SEA, "Kirkstall Abbey, Leeds", "driving", None)]
    # In the town he is in, which goes without saying.
    assert answer["message"] == "The drive to Kirkstall Abbey is 24 minutes, 6.4 miles."
    # Claude has the words and the town, and neither the street nor the point.
    assert claude.asked == [(["kirk stall abby"], "Leeds")] and store.get("requests") == 1


@pytest.mark.parametrize("right, said, sent", [
    # The town is only Claude's word here, so it isn't said.
    (Meant("Clifford's Tower", "York", "North Yorkshire", "place"), "Clifford's Tower", "Clifford's Tower, York"),
    (WHITBY, "Whitby", "Whitby, North Yorkshire"),
    (Meant("Roundhay Park", "leeds", "", "place"), "Roundhay Park", "Roundhay Park, leeds"),
    (Meant("Roundhay\u2019s Park", "City of Leeds", "", "place"), "Roundhay's Park", "Roundhay's Park, City of Leeds")])
def test_a_place_is_said_with_its_town_only_where_that_isnt_his(store, right, said, sent):
    home = PhoneHome(NO_DRIVE)
    answer = ask_out(at_phone(store, home, places_meant=Claude({"misheard": right})), "misheard")
    assert answer["message"] == f"The drive to {said} is 24 minutes, 6.4 miles." and home.asked[0][1] == sent


def test_with_a_places_key_the_point_found_is_what_google_and_the_phone_are_given(store):
    home, phone = PhoneHome(NO_DRIVE), FakePhone(IN_LEEDS)
    search = Search({"Kirkstall Abbey, Leeds": [ABBEY_FOUND]})
    journey = at_phone(store, home, places_meant=Claude({"kirk stall abby": ABBEY}), find_places=search)
    for open_in in (None, "best"):
        answer = ask_out(journey, "kirk stall abby", phone=phone, open_in=open_in)
        way = answer.get("opens") or answer["ask_first"]
        assert way.params == {"place": "Kirkstall Abbey", "destination": "Kirkstall Abbey, Leeds", "mode": "driving",
                              "app": "waze", "latitude": 55.6, "longitude": 3.3}
        journey.open_way(**way.params, phone=phone)
        assert phone.opened[-1] == ("waze", "Kirkstall Abbey", "driving", (55.6, 3.3))
    assert home.asked == [(AT_SEA, AT_ABBEY, "driving", None)] * 2
    assert search.asked[0] == ("Kirkstall Abbey", (55.5, 3.25), 50000, 5) and search.closest[0] is False
    assert store.get("searches") == 2 and store.get("requests") == 2


@pytest.mark.parametrize("answers", [[], requests.ConnectionError("down"), ValueError("odd")])
def test_a_search_which_finds_nothing_or_fails_leaves_the_name_as_text(store, answers):
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude({"kirk stall abby": ABBEY}), find_places=Search(answers))
    # He is asked about one which was looked for and not found, near or not.
    assert ask_out(journey, "kirk stall abby")["message"] == (
        "The nearest I found is Kirkstall Abbey. Is that the one?" if answers == []
        else "The drive to Kirkstall Abbey is 24 minutes, 6.4 miles.")
    assert home.asked[0][1] == "Kirkstall Abbey, Leeds"


def test_searches_stop_at_novas_own_number_a_month(store, monkeypatch):
    monkeypatch.setattr(journeys, "_month", lambda: "2026-11")
    monkeypatch.setattr(journeys, "SEARCHES_A_MONTH", 1)
    home, search = PhoneHome(NO_DRIVE), Search([ABBEY_FOUND])
    journey = at_phone(store, home, places_meant=Claude({"kirk stall abby": ABBEY, "azda": ASDA}), find_places=search)
    for _ in range(2):
        ask_out(journey, "kirk stall abby")
    assert len(search.asked) == 1 and [asked[1] for asked in home.asked] == [AT_ABBEY, "Kirkstall Abbey, Leeds"]
    assert ask_out(journey, "azda")["message"] == "I've looked for all the places I'm allowed this month."
    # The journeys' own count goes on by itself, and a new month begins both again.
    assert (store.get("requests"), store.get("searches")) == (2, 1)
    monkeypatch.setattr(journeys, "_month", lambda: "2026-12")
    ask_out(journey, "kirk stall abby")
    assert (store.get("requests"), store.get("searches")) == (1, 1) and len(search.asked) == 2


SHOPS = [Found("Asda Far Superstore", "1 Far Rd, Leeds LS1 1AA, UK", 55.9, 3.25),
         Found("Tesco Express", "2 Next Rd, Leeds LS1 1AA, UK", 55.5, 3.25),
         Found("ASDA", "Unit 3, 14-16 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25)]


def test_the_closest_of_a_chain_is_the_one_with_the_shortest_line_to_it_and_its_street_is_said(store):
    home, search, claude = PhoneHome(NO_DRIVE), Search({"Asda": SHOPS}), Claude({"the closest az dar": ASDA})
    journey = at_phone(store, home, places_meant=claude, find_places=search)
    answer = ask_out(journey, "the closest az dar", open_in="best")
    assert answer["message"] == "It's 24 minutes to the ASDA on Example Road."
    assert home.asked == [(AT_SEA, "55.51000,3.25000", "driving", None)]
    assert answer["opens"].params == {"place": "the ASDA on Example Road", "destination": "ASDA, Example Road, Leeds",
                                      "mode": "driving", "app": "waze", "latitude": 55.51, "longitude": 3.25}
    (text, near, radius, count), again = search.asked
    assert again == search.asked[0]
    assert (text, near) == ("Asda", (55.5, 3.25)) and radius <= 50000 and count == 20
    # Google gives the 20 closest, and the 20 which fit the word best: the closest may all be cash machines.
    assert sorted(search.closest) == [False, True] and store.get("searches") == 2


def test_the_closest_of_a_kind_may_be_called_anything(store):
    kind = Meant("supermarket", "", "", "kind")
    shops = [each._replace(types=("supermarket",)) for each in SHOPS]
    journey = at_phone(store, places_meant=Claude({"the nearest supermarket": kind}), find_places=Search(shops))
    assert "to the Tesco Express on Next Road is" in ask_out(journey, "the nearest supermarket")["message"]


@pytest.mark.parametrize("address, where", [
    ("Example Rd, Leeds LS1 1AA, UK", " on Example Road"), ("5 Saint St, Leeds LS1 1AA, UK", " on Saint Street"),
    ("Example Retail Park, Leeds LS1 1AA, UK", " at Example Retail Park"), ("Leeds LS1 1AA, UK", " in Leeds"),
    ("12A Example Lane, Leeds, UK", " on Example Lane"), ("14\u201316 Example Lane, Leeds", " on Example Lane"),
    ("Unit 12, The Very Long Example Retail and Leisure Park, Another Part of It, 1 Example Rd, Leeds LS1 1AA, UK",
     " on Example Road"), ("UK", ""), ("", "")])
def test_which_one_it_is_is_said_by_its_street_or_its_part_of_town(store, address, where):
    search = Search([Found("Asda", address, 55.51, 3.25)])
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=search)
    assert ask_out(journey, "azda")["message"] == f"The drive to the Asda{where} is 24 minutes, 6.4 miles."


def test_the_closest_one_in_a_town_he_names_is_looked_for_there(store):
    there = Meant("Asda", "York", "", "chain")
    search = Search({"Asda, York": SHOPS})
    ask_out(at_phone(store, places_meant=Claude({"the nearest azda in york": there}), find_places=search),
            "the nearest azda in york")
    assert search.asked[0][0] == "Asda, York"


@pytest.mark.parametrize("answers, said", [
    (None, "To find the closest one I need a Google Places key. It goes under Keys, in the settings."),
    ([], "I couldn't find Asda near you."), ([Found("Asda", "1 Far Rd, York YO1 1AA, UK", 56.0, 3.25)], "I couldn't find Asda near you."),
    (requests.ConnectionError("down"), "I couldn't look for the closest one right now.")])
def test_the_closest_which_cant_be_found_says_why_and_google_is_asked_no_way(store, answers, said):
    home, search = PhoneHome(NO_DRIVE), None if answers is None else Search(answers)
    journey = at_phone(store, home, places_meant=Claude({"azda": ASDA}), find_places=search)
    for open_in in (None, "best"):
        answer = ask_out(journey, "azda", open_in=open_in)
        assert answer == {"success": False, "message": said}
    assert home.asked == []


def test_the_closest_to_a_start_he_names_is_the_closest_to_that(store):
    search = Search({"Asda": SHOPS})
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=search)
    ask_out(journey, "azda", start="my gran's")
    assert search.asked[0][1] == (55.25, 3.5)


def test_without_claudes_answer_google_is_asked_with_the_words_as_they_are(store):
    # It failed, or was too slow, or Nova has no key for it.
    home, search = PhoneHome(NO_DRIVE), Search(SHOPS)
    journey = at_phone(store, home, places_meant=Claude(None), find_places=search)
    assert ask_out(journey, "the abbey")["message"] == "The nearest I found is the abbey. Is that the one?"
    # Google is asked by them, where it is and how far.
    assert home.asked[0][1] == "the abbey" and search.asked[0][0] == "the abbey"
    search.answers = [found("The Abbey")]
    assert ask_out(journey, "the abbey")["message"] == "The drive to The Abbey is 24 minutes, 6.4 miles."


def test_a_town_he_names_and_a_postcode_need_no_putting_right(store):
    home, claude = PhoneHome(NO_DRIVE), Claude({})
    tower = Found("Clifford's Tower", "Tower St, York YO1 9SA, UK", 58.5, 3.3)
    journey = at_phone(store, home, places_meant=claude, find_places=Search({"Clifford's Tower, York": [tower]}))
    # Claude's journey tool puts a name right itself where he says which town it is in.
    assert "to Clifford's Tower, York is" in ask_out(journey, "Clifford's Tower, York")["message"]
    for said in ("LS1 1AA", "ls11aa", "55.6, 3.3", "10115"):
        ask_out(journey, said)
        assert home.asked[-1][1] == said
    assert claude.asked == []
    # The nearest one in a town is still Claude's to tell apart.
    ask_out(journey, "the nearest Asda, York")
    assert claude.asked == [(["the nearest Asda, York"], "Leeds")]


def test_zones_and_activities_are_never_asked_about(store):
    claude, phone = Claude({}), FakePhone(IN_LEEDS)
    search = Search(SHOPS)
    journey = at_phone(store, None, FakeCalendar(), places_meant=claude, find_places=search)
    for place, start in (("work", None), ("shift", "my gran's"), ("home", "uni"), ("my aunt's", None)):
        ask(journey, place, start=start, satellite="phone", phone=phone)
        ask(journey, place, start=start, satellite="kitchen")
    assert claude.asked == [] and search.asked == [] and store.get("searches") == 0


def test_what_a_name_came_to_is_remembered_for_that_town(store):
    claude = Claude({"kirk stall abby": ABBEY})
    journey = at_phone(store, places_meant=claude)
    first = ask_out(journey, "kirk stall abby")
    assert ask_out(journey, "Kirk Stall Abby") == first and len(claude.asked) == 1
    ask_out(journey, "kirk stall abby", {**IN_LEEDS, "town": "York"})
    assert [town for _, town in claude.asked] == ["Leeds", "York"]
    # No answer is no name, so it is asked again.
    claude.right = None
    ask_out(journey, "whit bee")
    claude.right = {"whit bee": WHITBY}
    assert "to Whitby is" in ask_out(journey, "whit bee")["message"]


def test_only_the_careful_answer_is_remembered_whenever_it_comes(store):
    later, asked = [], []

    def quick(heard, town, remember):
        asked.append(heard)
        later.append(remember)
        return [Meant("Whit Street", "Leeds", "", "place")]

    journey = at_phone(store, places_meant=quick)
    # It is asked again for as long as the careful one hasn't come.
    for _ in range(2):
        assert "to Whit Street is" in ask_out(journey, "whit bee")["message"]
    assert len(asked) == 2
    later[0]([WHITBY])
    assert "to Whitby is" in ask_out(journey, "whit bee")["message"] and len(asked) == 2


def test_a_yes_to_is_that_the_one_is_to_the_place_he_was_told_of(store):
    # Though the careful answer has come meanwhile and is another place.
    def quick(heard, town, remember):
        remember([WHITBY])
        return [ABBEY]

    home = PhoneHome({"seconds": 19140, "clear_seconds": None, "metres": 25000})
    journey = at_phone(store, home, places_meant=quick)
    params = ask_out(journey, "whit bee", mode="walking")["ask_first"].params
    assert "to Kirkstall Abbey is" in ask_out(journey, **params)["message"]


def test_both_ends_said_by_name_are_put_right_in_one_request(store):
    home, claude = PhoneHome(NO_DRIVE), Claude({"kirk stall abby": ABBEY, "whit bee": WHITBY})
    phone = FakePhone(IN_LEEDS)
    answer = ask_out(at_phone(store, home, places_meant=claude), "whit bee", start="kirk stall abby", phone=phone)
    assert answer["message"] == "The drive from Kirkstall Abbey to Whitby is 24 minutes, 6.4 miles."
    assert claude.asked == [(["kirk stall abby", "whit bee"], "Leeds")] and phone.asked == 1
    assert home.asked[0][:2] == ("Kirkstall Abbey, Leeds", "Whitby, North Yorkshire") and "private" not in answer
    claude.right["whitby"] = WHITBY
    same = ask_out(at_phone(store, home, places_meant=claude), "whitby", start="whit bee")
    assert same == {"success": True, "message": "That starts and ends at the same place."} and len(home.asked) == 1


def test_at_home_the_town_is_the_one_in_the_settings_and_the_search_is_round_the_home(store):
    home, claude, search = PhoneHome(NO_DRIVE), Claude({"azda": ASDA}), Search({"Asda": SHOPS})
    journey = at_phone(store, home, places_meant=claude, find_places=search, settings={"town": "Leeds"})
    answer = ask(journey, "azda", satellite="kitchen")
    assert claude.asked == [(["azda"], "Leeds")] and search.asked[0][1] == (55.25, 3.5)
    assert home.asked[0][:2] == ("zone.home", "55.51000,3.25000")
    assert "private" not in answer
    # Without the setting Claude is told no town.
    journey = at_phone(store, home, places_meant=claude, find_places=search)
    ask(journey, "azda", satellite="kitchen")
    assert claude.asked[-1] == (["azda"], "")


def test_out_with_no_word_from_the_phone_neither_the_homes_town_nor_its_place_is_used(store):
    out = [{"id": "person.sam", "name": "Sam", "state": "not_home", "devices": []}]
    home, claude, search = PhoneHome(NO_DRIVE, people=out), Claude({"azda": ASDA, "abby": ABBEY}), Search([ABBEY_FOUND])
    journey = at_phone(store, home, places_meant=claude, find_places=search, settings={"town": "York"})
    assert ask_out(journey, "azda", {"problem": "none"})["message"] == "I can't tell where you are right now."
    ask(journey, "abby", satellite="mac")
    assert [town for _, town in claude.asked] == ["", ""] and search.asked == [("Kirkstall Abbey, Leeds", None, 50000, 5)]
    # At home, they are.
    home.people_list = [{**out[0], "state": "home"}]
    ask(journey, "azda", satellite="mac")
    assert claude.asked[-1][1] == "York" and search.asked[-1][1] == (55.25, 3.5)


def test_leaving_home_for_a_place_by_name_goes_by_the_homes_town_or_else_the_phones(store):
    for settings, town, asked in (({"town": "York"}, "York", 0), ({}, "Leeds", 1)):
        home, claude, phone = PhoneHome(NO_DRIVE), Claude({"abby": ABBEY}), FakePhone(IN_LEEDS, said_home=True)
        answer = ask(at_phone(store, home, places_meant=claude, settings=settings), "abby", leave=True, arrive_at="09:00",
                     satellite="phone", phone=phone)
        assert home.asked[0][0] == "zone.home" and claude.asked == [(["abby"], town)] and phone.asked == asked
        assert answer["ask_first"].params["watch"] is True


def test_a_reminder_to_leave_keeps_the_places_name_and_not_its_point(store, tmp_path, caplog):
    search = Search({"Kirkstall Abbey, Leeds": [ABBEY_FOUND]})
    journey = at_phone(store, places_meant=Claude({"kirk stall abby": ABBEY}), find_places=search)
    with caplog.at_level(logging.DEBUG):
        params = ask_out(journey, "kirk stall abby", leave=True, arrive_at="09:00")["ask_first"].params
        search.answers = requests.HTTPError("AIza-the-key", response=type("R", (), {"status_code": 403})())
        ask_out(journey, "kirk stall abby")
    assert (params["place"], params["destination"]) == ("Kirkstall Abbey", "Kirkstall Abbey, Leeds")
    kept = "".join(file.read_text() for file in tmp_path.rglob("*") if file.is_file())
    for part in ("55.6", "3.3", "55.5", "Kirkstall", "kirk", "Leeds", "Abbey Rd", "AIza"):
        assert part not in caplog.text and part not in kept
    assert "403" in caplog.text


@pytest.mark.parametrize("mode, hours, asks", [("walking", 2, False), ("walking", 2.02, True), ("cycling", 4, False),
                                               ("cycling", 4.02, True), ("driving", 9, False), ("transit", 9, False)])
def test_a_place_a_very_long_walk_away_is_asked_about_before_its_time_is_given(store, mode, hours, asks):
    home = PhoneHome({"seconds": int(hours * 3600), "clear_seconds": None, "metres": 30000})
    journey = at_phone(store, home, places_meant=Claude({"abby": ABBEY}))
    for kwargs in ({}, {"open_in": "best"}, {"leave": True, "arrive_at": "2026-11-20 09:00"}):
        answer = ask_out(journey, "abby", mode=mode, **kwargs)
        assert answer["message"].endswith("Is that the one?") is asks
        assert (answer.get("ask_first") or Action("none")).tool != "journey_there" or asks
        # A zone is where he put it, however far.
        assert "Is that" not in ask_out(journey, "work", mode=mode, **kwargs)["message"]


def test_a_yes_to_is_that_the_one_gives_what_was_asked(store, monkeypatch):
    home = PhoneHome({"seconds": 19140, "clear_seconds": None, "metres": 25000})
    journey = at_phone(store, home, places_meant=Claude({"abby": ABBEY}))
    answer = ask_out(journey, "abby", mode="walking")
    asks = answer.pop("ask_first")
    assert answer == {"success": True, "message": "The nearest I found is Kirkstall Abbey. Is that the one?"}
    known = asks.params.pop("known")
    assert asks == Action("journey_there", {"place": "abby", "mode": "walking"})
    asks.params["known"] = known
    # Nothing is asked again: neither the phone, nor Claude, nor Google.
    phone, asked = FakePhone(IN_LEEDS), len(home.asked)
    yes = ask_out(journey, phone=phone, **asks.params)
    assert phone.asked == 0 and len(home.asked) == asked and len(journey.places_meant.asked) == 1
    assert yes["message"] == "The walk to Kirkstall Abbey is 5 hours and 19 minutes, 16 miles."
    assert yes["question"] == "Shall I open it in Maps?"
    # Asked to be taken there, the yes does it.
    journey = at_phone(store, home, places_meant=Claude({"abby": ABBEY}))
    answer = ask_out(journey, "abby", mode="walking", open_in="best")
    assert "opens" not in answer and answer["ask_first"].params["open_in"] == "best"
    assert "opens" in ask_out(journey, **answer["ask_first"].params)
    # A yes after two minutes has the time worked out again, to the same place.
    monkeypatch.setattr(journeys.clock_time, "monotonic", lambda later=time.monotonic() + 121: later)
    asked = len(home.asked)
    assert ask_out(journey, **answer["ask_first"].params)["success"] and len(home.asked) == asked + 1
    assert home.asked[-1] == home.asked[0]


def test_no_way_to_a_place_is_said_by_its_right_name(store):
    journey = at_phone(store, PhoneHome(None), places_meant=Claude({"abby": ABBEY}))
    assert ask_out(journey, "abby")["message"] == "I couldn't find a way to Kirkstall Abbey."


def test_nobody_else_waits_while_claude_and_google_are_asked_which_place_was_meant(store):
    others = []

    def asked_meanwhile():
        other = threading.Thread(target=lambda: others.append(ask(journey, "work")["success"]), daemon=True)
        other.start()
        other.join(timeout=5)
        others.append("answered")

    journey = at_phone(store, places_meant=lambda heard, town, remember: asked_meanwhile() or [ABBEY],
                       find_places=lambda *args: asked_meanwhile() or [ABBEY_FOUND])
    assert ask_out(journey, "abby")["success"] and others == [True, "answered"] * 2


def found(name, address="Example Rd, Leeds LS1 1AA, UK", latitude=55.6):
    return Found(name, address, latitude, 3.3)


@pytest.mark.parametrize("results, said, kept, asked", [
    # The first which has a word of the name that tells, and not "abbey", or the town's.
    ([found("Example Abbey"), found("Leeds Station"), found("Kirkstall Abbey", latitude=55.7)],
     "Kirkstall Abbey", "Kirkstall Abbey, Leeds", "55.70000,3.30000"),
    # One in its own town before another of the name elsewhere.
    ([found("Kirkstall Abbey", "Example Rd, York YO1 1AA, UK"), found("Kirkstall Abbey", latitude=55.7)],
     "Kirkstall Abbey", "Kirkstall Abbey, Leeds", "55.70000,3.30000"),
    # The town said is where it is, whatever Claude took it to be in.
    ([found("Kirkstall Abbey", "Example Rd, York YO1 1AA, UK")],
     "Kirkstall Abbey, York", "Kirkstall Abbey, York", "55.60000,3.30000"),
    # With none it goes by its name, as with nothing found.
    ([found("Example Abbey"), found("Leeds")], "Kirkstall Abbey", "Kirkstall Abbey, Leeds", "Kirkstall Abbey, Leeds")])
def test_only_a_place_found_which_is_the_one_meant_is_taken(store, results, said, kept, asked):
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude({"abby": ABBEY}), find_places=Search(results))
    answer = ask_out(journey, "abby")
    if asked == kept:
        assert answer["message"] == "The nearest I found is Kirkstall Abbey. Is that the one?"
        answer = ask_out(journey, **answer["ask_first"].params)
    assert answer["message"] == f"The drive to {said} is 24 minutes, 6.4 miles."
    assert home.asked[0][1] == asked and answer["ask_first"].params["destination"] == kept


@pytest.mark.parametrize("name, results, right", [
    ("Trinity Centre", ["Trinity Leeds"], False), ("Trinitycentre", ["Trinity Centre"], True),
    ("St James' Hospital", ["St. James's University Hospital"], True), ("St James' Hospital", ["St Example's Hospital"], False),
    ("Town Hall", ["Leeds Town Hall"], True), ("Leeds Town Hall", ["Leeds Library"], False),
    ("Caf\u00e9 Example", ["Cafe Example"], True), ("Example & Sons", ["Example and Sons"], True)])
def test_what_makes_a_place_found_the_one_meant(store, name, results, right):
    claude, home = Claude({"misheard": Meant(name, "Leeds", "", "place")}), PhoneHome(NO_DRIVE)
    search = Search([found(each) for each in results])
    ask_out(at_phone(store, home, places_meant=claude, find_places=search), "misheard")
    assert (home.asked[0][1] == "55.60000,3.30000") is right


def test_a_town_itself_is_said_alone_and_an_address_in_full(store):
    claude = Claude({"whit bee": WHITBY, "ten example road": Meant("10 Example Road", "Leeds", "", "place")})
    search = Search({"Whitby, North Yorkshire": [found("Whitby", "Whitby YO21, UK")],
                     "10 Example Road, Leeds": [found("10 Example Rd", "10 Example Rd, Leeds LS1 1AA, UK")]})
    journey = at_phone(store, places_meant=claude, find_places=search)
    assert "to Whitby is" in ask_out(journey, "whit bee")["message"]
    assert "to 10 Example Road is" in ask_out(journey, "ten example road")["message"]


@pytest.mark.parametrize("chain, names, chosen", [
    ("Marks & Spencer", ["Spencer Example", "M&S Foodhall"], 1), ("Marks and Spencer", ["Marks & Spencer"], 0),
    ("M&S", ["Example", "M & S"], 1), ("Marks & Spencer", ["Mick & Sons Cafe", "M&S Foodhall"], 1),
    ("Barclays", ["Barclays Bank"], 0), ("Caff\u00e8 Nero", ["Nero Example", "Caffe Nero"], 1),
    ("Aldi", ["Geraldine's Cafe", "Aldi"], 1), ("Boots", ["Boots Opticians", "Boots"], 1),
    ("Asda", ["Asda Pharmacy", "Asda Petrol", "Asda Example Superstore"], 2), ("Asda petrol", ["Asda", "Asda Petrol"], 1),
    ("Sainsburys", ["Sainsbury's Local"], 0), ("WH Smith", ["WHSmith"], 0),
    ("Co-op", ["Co-op Food"], 0), ("Tesco", ["Tesco Leeds Extra"], 0)])
def test_the_closest_of_a_chain_is_one_of_its_own_shops(store, chain, names, chosen):
    # The first is the closest, and each a little further.
    search = Search([found(name, latitude=55.5 + n / 100) for n, name in enumerate(names)])
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude({"misheard": Meant(chain, "", "", "chain")}), find_places=search)
    assert "Is that the one?" not in ask_out(journey, "misheard")["message"]
    assert home.asked[0][1] == f"{55.5 + chosen / 100:.5f},3.30000"


def test_with_none_of_the_chain_the_closest_google_gave_is_asked_about(store):
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=Search(SHOPS[1:2]))
    for kwargs in ({}, {"open_in": "best"}):
        answer = ask_out(journey, "azda", **kwargs)
        assert answer["message"] == "The nearest I found is the Tesco Express on Next Road, Leeds. Is that the one?"
        assert "question" not in answer and "opens" not in answer
    assert ask_out(journey, **answer["ask_first"].params)["message"] == "It's 24 minutes to the Tesco Express on Next Road."


def test_the_reminder_to_leave_for_the_closest_one_says_which_chain_and_not_which_shop(store, real_clock, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: EIGHT.timestamp())
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=Search(SHOPS), settings={"town": "Leeds"})
    journey.clock = real_clock
    offered = ask(journey, "azda", leave=True, arrive_at="10:00", satellite="kitchen")
    assert "The drive to the ASDA on Example Road is" in offered["message"]
    params = offered["ask_first"].params
    assert params["place"] == "Asda" and params["his_alone"] is True
    assert journey.remind(**params, satellite="kitchen", now=EIGHT)["private"] is True
    (timer,) = real_clock._timers.values()
    assert timer["label"] == "Leave for Asda" and timer["private"] is True
    # And the one already set is found by that.
    assert "Your reminder's set for" in ask(journey, "azda", leave=True, arrive_at="10:00", satellite="kitchen")["message"]


@pytest.mark.parametrize("one, other, same", [
    ("Newport", "Newport Pagnell", False), ("Stoke", "Stoke-on-Trent", True), ("Stoke-on-Trent", "Stoke", True),
    ("Newcastle upon Tyne", "Newcastle under Lyme", False), ("Newcastle", "Newcastle upon Tyne", True), ("leeds", "Leeds", True),
    ("City of Leeds", "Leeds", True), ("Bradford", "Bradford on Avon", True), ("", "Leeds", False), ("", "", False)])
def test_when_two_names_are_of_one_town(one, other, same):
    assert journeys._same_town(one, other) is same


@pytest.mark.parametrize("said, asked", [
    ("Flat 2, 10 Example Road", True), ("Example House, Example Road", True), ("Example House, Leeds LS1 1AA", True),
    ("Kirkstall Abbey, Leeds", False), ("Flat 2, 10 Example Road, Leeds", False)])
def test_only_a_town_after_a_comma_says_that_a_name_is_right(store, said, asked):
    claude = Claude({})
    ask_out(at_phone(store, places_meant=claude), said)
    assert bool(claude.asked) is asked


def test_the_closest_to_a_start_which_couldnt_be_found_is_refused_rather_than_looked_for_elsewhere(store):
    claude, search = Claude({"azda": ASDA, "abby": ABBEY}), Search({"Asda": SHOPS})
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=claude, find_places=search)
    assert ask_out(journey, "azda", start="abby")["message"] == "I couldn't find Kirkstall Abbey to look round."
    home.spot = None
    assert ask_out(journey, "azda", start="my gran's")["message"] == "I couldn't find Gran's to look round."
    assert home.asked == [] and [text for text, *_ in search.asked] == ["Kirkstall Abbey", "Kirkstall Abbey, Leeds"]


@pytest.mark.parametrize("said, rest", [
    ("the closest az dar", "az dar"), ("the nearest az dar", "az dar"), ("an az dar near me", "az dar"),
    ("az dar nearby", "az dar"), ("the az dar around here", "az dar"), ("closest az dar to me", "az dar"),
    ("a az dar close by", "az dar"), ("any az dar near here", "az dar"),
    ("my nearest az dar", "az dar")])
# Claude says nothing, or takes it for one place, as the quick answer once did, or for the chain it is.
@pytest.mark.parametrize("claude", [None, Meant("az dar", "", "", "place"), Meant("Asda", "Leeds", "", "place"), ASDA])
def test_the_closest_by_his_own_words_is_searched_for_whatever_claude_makes_of_it(store, said, rest, claude):
    home, search = PhoneHome(NO_DRIVE), Search(SHOPS)
    meant = Claude(None if claude is None else {said: claude})
    answer = ask_out(at_phone(store, home, places_meant=meant, find_places=search), said)
    assert search.asked == [("Asda" if claude and claude.name == "Asda" else rest.title(),
                             (55.5, 3.25), journeys.CLOSE, 20)] * 2
    if claude and claude.name == "Asda":
        assert answer["message"].startswith("The drive to the ASDA on Example Road is")
    else:
        # None is called that, so the closest Google gave is asked about.
        assert answer["message"] == "The nearest I found is the Tesco Express on Next Road, Leeds. Is that the one?"
    # Never as words to Google Maps, and without the key not at all.
    assert all("55." in to for _, to, *_ in home.asked)
    asked = len(home.asked)
    answer = ask_out(at_phone(store, home, places_meant=meant), said, mode="walking")
    assert answer["message"].startswith("To find the closest one I need a Google Places key.") and len(home.asked) == asked


def test_a_town_said_with_the_closest_is_kept_where_claude_takes_it_for_one_place(store):
    there = Meant("Asda", "York", "", "place")
    search = Search({"Asda, York": [Found("Asda", "1 Far Rd, York YO1 1AA, UK", 56.5, 3.25)]})
    journey = at_phone(store, places_meant=Claude({"the nearest az dar in york": there}), find_places=search)
    assert "to the Asda on Far Road, York is" in ask_out(journey, "the nearest az dar in york")["message"]


def test_closest_with_nothing_said_of_what_asks_where_to(store):
    journey = at_phone(store, places_meant=Claude(None), find_places=Search(SHOPS))
    assert ask_out(journey, "the nearest")["message"] == "Where to?"


def test_the_quick_answers_kind_is_used_as_its_name_is(store):
    search = Search(SHOPS)
    journey = at_phone(store, places_meant=lambda heard, town, remember: [ASDA._replace(quick=True)], find_places=search)
    assert "to the ASDA on Example Road is" in ask_out(journey, "asda")["message"]


MILE = 1609.344


@pytest.mark.parametrize("mode, miles, known", [("walking", 299, True), ("walking", 301, False), ("cycling", 301, False),
                                                ("driving", 1499, True), ("driving", 1501, False)])
@pytest.mark.parametrize("claude", [None, {}])
def test_words_which_are_no_place_and_come_out_absurdly_far_are_no_place(store, mode, miles, known, claude):
    # Claude gives a name back as it was where it knows no such place.
    home = PhoneHome({"seconds": 77220, "clear_seconds": None, "metres": round(miles * MILE)})
    journey = at_phone(store, home, places_meant=Claude(claude))
    for kwargs in ({}, {"open_in": "best"}):
        answer = ask_out(journey, "az dar", mode=mode, **kwargs)
        said = {"success": False, "message": "I don't know a place called Az Dar. Where to?"}
        assert (answer == said) is not known
    # A place which Claude knows is where it is, however far.
    journey = at_phone(store, home, places_meant=Claude({"whit bee": WHITBY}))
    assert "don't know" not in ask_out(journey, "whit bee", mode=mode)["message"]


@pytest.mark.parametrize("heard, said", [
    ("az dar", "Az Dar"), ("angel of the west", "Angel of the West"), ("stoke-on-trent", "Stoke-on-Trent"), ("the az dar", "the Az Dar"),
    ("king's lynn", "King's Lynn"), ("ls1 1aa", "LS1 1AA"), ("Az dar", "Az dar"), ("the station", "the station")])
def test_a_name_nobody_put_right_is_said_with_capitals(store, heard, said):
    home = PhoneHome(NO_DRIVE)
    for claude in (None, {}):
        answer = ask_out(at_phone(store, home, places_meant=Claude(claude)), heard)
        # A postcode is sure without it.
        assert answer["message"] == (f"The nearest I found is {said}. Is that the one?" if heard != "ls1 1aa"
                                     else "The drive to LS1 1AA is 24 minutes, 6.4 miles.")


# When Nova is sure of a place, which every answer goes by: only then is it said as if it were certain, or opened.

KM = 1000


def place(name="Example", **facts):
    """What a name came to: found by it or not, or None where nobody could look, how far off, and in which town."""
    facts = {"known": True, "town": "Exeter", **facts}
    return journeys._End(name, name, name, named=True, **{"parts": ("1 Example Rd", facts["town"]), **facts})


FAR, CLOSE_BY = 300 * KM, 3 * KM


@pytest.mark.parametrize("said, came_to, by_road, agreed, sure", [
    # 1. Without a guess: a postcode, a point, a whole address, or one he has said yes to today.
    ("ls1 1aa", place(known=False), FAR, False, True), ("55.6, 3.3", place(known=False), None, False, True),
    ("10 Example Road, Exeter", place(found=False), FAR, False, True), ("10a example st exeter", place(), None, False, True),
    ("the red lion", place(found=True, away=FAR), FAR, True, True), ("hitch park", place(found=False), None, True, True),
    # But not a number by itself, nor a number and a street, which every town may have.
    ("42", place(known=False), FAR, False, False), ("10115", place(known=False), FAR, False, False),
    ("10 example road", place(found=True, away=FAR), FAR, False, False), ("10 church hill road", place(), FAR, False, False),
    # 2. A town itself, however far.
    ("london", place(is_town=True, town="London", found=True, away=FAR), FAR, False, True), ("hull", place(is_town=True), None, False, True),
    # 3. Found by its name near where the journey starts, in whichever town.
    ("exampel", place(found=True, away=49 * KM), None, False, True), ("exampel", place(found=True, away=51 * KM), 52 * KM, False, False),
    ("exampel", place(found=True), 49 * KM, False, True), ("exampel", place(found=True), None, False, False),
    # Not where the search ran and there was nothing of the name, whatever the distance. Nor by its very own name, far off.
    ("exampel", place(found=False), CLOSE_BY, False, False), ("exampel", place(found=False, away=CLOSE_BY), CLOSE_BY, False, False),
    ("example", place(found=True, away=FAR), FAR, False, False), ("the red lion", place(found=True, away=FAR), FAR, False, False),
    ("victoria park", place(found=True, away=FAR), FAR, False, False),
    # 4. Found in the town he said, by the whole name of it or its short one.
    ("example in exeter", place(found=True, away=FAR), FAR, False, True), ("Example, Exeter", place(found=True, away=FAR), FAR, False, True),
    ("example in stoke", place(found=True, away=FAR, town="Stoke-on-Trent"), FAR, False, True),
    ("example in stoke-on-trent", place(found=True, away=FAR, town="Stoke-on-Trent"), FAR, False, True),
    ("the new inn", place(found=True, away=FAR, town="New Mills"), FAR, False, False),
    ("st jaymes park", place(found=True, away=FAR, town="St Ives"), FAR, False, False),
    ("example in newport", place(found=True, away=FAR, town="Newport Pagnell"), FAR, False, False),
    ("the nearest asda in york", place(found=True, away=FAR, town="Leeds"), FAR, False, False),
    ("example in exeter", place(found=False), FAR, False, False), ("example in exeter", place(), FAR, False, False),
    # However near it is, not one which is in another town than he said, by the town Claude has it in too.
    ("the red lion in york", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, False, False),
    ("the red lion in york", place(found=True, away=CLOSE_BY, town="York"), CLOSE_BY, False, True),
    ("The Red Lion, York", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, False, False),
    ("york library", place(found=True, away=CLOSE_BY, town="Bradford", meant_in="York"), CLOSE_BY, False, False),
    ("york library", place(found=True, away=FAR, town="York", meant_in="York"), FAR, False, True),
    ("exampel library", place(found=True, away=CLOSE_BY, town="Bradford", meant_in="York"), CLOSE_BY, False, True),
    ("10 example road exeter", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, False, False),
    ("10 example road exeter", place(found=True, away=FAR), FAR, False, True),
    ("10 example road, exeter", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, False, False),
    ("the red lion in york", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, True, True),
    # Any part of the address will do: a village by its own name or by its post town's.
    ("the red lion in haxby", place(found=True, away=FAR, town="York", parts=("1 Example Rd", "Haxby", "York")), FAR, False, True),
    ("the red lion in york", place(found=True, away=FAR, town="York", parts=("1 Example Rd", "Haxby", "York")), FAR, False, True),
    ("the red lion in haxby", place(found=True, away=CLOSE_BY, town="York", parts=("Haxby Rd", "York")), CLOSE_BY, False, False),
    ("the asda in leeds city centre", place(found=True, away=CLOSE_BY, town="Leeds"), CLOSE_BY, False, True),
    # A name the quick answer changed is a guess, for which none of the reasons will do but a yes.
    ("jarl hall", place(guessed=True, found=True, away=CLOSE_BY), CLOSE_BY, False, False),
    ("jarl hall in exeter", place(guessed=True, found=True, away=CLOSE_BY), CLOSE_BY, False, False),
    ("leads", place(guessed=True, is_town=True), CLOSE_BY, False, False), ("jarl hall", place(guessed=True), CLOSE_BY, False, False),
    ("jarl hall", place(guessed=True, found=True, away=CLOSE_BY), CLOSE_BY, True, True),
    # A street isn't a town, nor is a word of the name.
    ("the walk in centre", place(found=True, away=CLOSE_BY), CLOSE_BY, False, True),
    ("the asda in example road", place(found=True, away=CLOSE_BY), CLOSE_BY, False, True),
    # 5. Nobody could look, but Claude put a name to it and it is no long way.
    ("exampel", place(), 49 * KM, False, True), ("exampel", place(), 51 * KM, False, False), ("exampel", place(), None, False, False),
    ("exampel", place(known=False), CLOSE_BY, False, False)])
def test_when_nova_is_sure_of_a_place(said, came_to, by_road, agreed, sure):
    assert journeys._is_sure(said, came_to, by_road, agreed) is sure


EXETER = "Example Rd, Exeter EX1 1AA, UK"


def _every_way(journey, said, **kwargs):
    """What each way of asking for a journey answers: how long, being taken there, when to leave, on foot and by bus."""
    return [ask_out(journey, said, **ways, **kwargs) for ways in (
        {}, {"open_in": "best"}, {"leave": True, "arrive_at": "2026-11-20 09:00"}, {"mode": "walking"}, {"mode": "transit"})]


@pytest.mark.parametrize("claude", [None, Meant("hitch park", "", "", "place"), Meant("Hitch Park", "", "Devon", "place"),
                                    Meant("Hitch Park", "Leeds", "", "place"), Meant("Hitch Park", "Exeter", "Devon", "place")])
@pytest.mark.parametrize("google", [NO_DRIVE, requests.ConnectionError("down")])
def test_a_place_far_off_which_isnt_surely_the_one_is_asked_about_by_its_town_whichever_way(store, claude, google):
    search = Search([Found("Hitch Park", EXETER, 50.5, 3.25)])
    home = PhoneHome({**google, "metres": 450000} if isinstance(google, dict) else google)
    journey = at_phone(store, home, places_meant=Claude(claude and {"hitsch park": claude}), find_places=search)
    for answer in _every_way(journey, "hitsch park"):
        # Without Claude it was looked for by the words, and there is none of that name.
        at = "Hitch Park, Exeter" if claude else "Hitsch Park"
        assert answer["message"] == f"The nearest I found is {at}. Is that the one?"
        assert answer["ask_first"].tool == "journey_there" and not {"opens", "question"} & set(answer)
    # On his yes it goes on, and says the town.
    yes = ask_out(journey, **{**answer["ask_first"].params, "open_in": "best"})
    assert yes["opens"].params["app"] == "maps" and (claude is None or yes["opens"].params["place"] == "Hitch Park, Exeter")


def test_a_start_which_isnt_surely_the_one_is_asked_about_too(store):
    claude = Claude({"hitsch park": Meant("Hitch Park", "", "Devon", "place"), "whit abbey": Meant("Whitby Abbey", "Whitby", "", "place")})
    search = Search({"Hitch Park, Devon": [Found("Hitch Park", EXETER, 50.5, 3.25)],
                     "Whitby Abbey, Whitby": [Found("Whitby Abbey", "Abbey Ln, Whitby YO22 4JT, UK", 56.5, 3.25)]})
    journey = at_phone(store, places_meant=claude, find_places=search)
    assert ask_out(journey, "work", start="hitsch park")["message"] == "The nearest I found is Hitch Park, Exeter. Is that the one?"
    answer = ask_out(journey, "whit abbey", start="hitsch park")
    assert answer["message"] == "The nearest I found is Whitby Abbey, Whitby, from Hitch Park, Exeter. Is that the one?"
    assert ask_out(journey, **answer["ask_first"].params)["message"].startswith(
        "The drive from Hitch Park, Exeter to Whitby Abbey, Whitby is")


def test_an_exact_name_is_taken_before_one_which_only_has_a_word_of_it(store):
    home = PhoneHome(NO_DRIVE)
    search = Search([Found("Kirkstall Abbey Mills Cafe", "1 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25),
                     Found("Kirkstall Abbey", "2 Example Rd, Leeds LS1 1AA, UK", 55.52, 3.25)])
    journey = at_phone(store, home, places_meant=Claude({"abby": ABBEY}), find_places=search)
    ask_out(journey, "abby")
    assert home.asked[0][1] == "55.52000,3.25000"
    # One which has a word of it alone isn't it, so nothing was found.
    search.answers = [Found("Kirkstall Road Surgery", "1 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25)]
    assert ask_out(journey, "abby")["message"] == "The nearest I found is Kirkstall Abbey. Is that the one?"


def shop(name, km, address="1 Example Rd, Leeds LS1 1AA, UK", types=()):
    """A shop so many kilometres north of where he is."""
    return Found(name, address, 55.5 + km / 111.195, 3.25, types)


@pytest.mark.parametrize("chain, near, far", [
    ("Asda", "Asda Example Road Superstore", "Asda"), ("Premier Inn", "Premier Inn Leeds City Centre Hotel", "Premier Inn"),
    ("Barclays", "Barclays Bank", "Barclays"), ("Tesco", "Tesco Esso Express", "Tesco Extra"), ("Asda", "The Asda", "Asda")])
def test_the_near_shop_isnt_passed_over_for_words_in_its_name(store, chain, near, far):
    home, search = PhoneHome(NO_DRIVE), Search([shop(near, 0.5), shop(far, 45)])
    journey = at_phone(store, home, places_meant=Claude({"misheard": Meant(chain, "", "", "chain")}), find_places=search)
    answer = ask_out(journey, "misheard", open_in="best")
    assert "opens" in answer and home.asked[0][1] == f"{55.5 + 0.5 / 111.195:.5f},3.25000"


@pytest.mark.parametrize("other", ["Asda Pharmacy", "Asda Petrol Station", "Asda Opticians", "Asda Travel Money", "Example Road Asda"])
def test_another_business_of_the_chains_is_left_out_however_near_it_is(store, other):
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=Search([shop(other, 1), shop("Asda", 5)]))
    assert ask_out(journey, "azda")["message"].startswith("The drive to the Asda on Example Road is")
    # But with no shop of the chain's own, by its name.
    journey.find_places.answers = [shop(other, 1), shop("Tesco", 0.5)]
    assert ask_out(journey, "azda")["message"] == (
        f"The nearest I found is the {other} on Example Road, Leeds. Is that the one?")


def test_the_closest_one_is_no_further_than_fifty_kilometres(store):
    journey = at_phone(store, places_meant=Claude({"azda": ASDA}), find_places=Search([shop("Asda", 49, EXETER)]))
    assert ask_out(journey, "azda")["message"].startswith("The drive to the Asda on Example Road is")
    journey.find_places.answers = [shop("Asda", 51)]
    assert ask_out(journey, "azda")["message"] == "I couldn't find Asda near you."


def test_a_town_claude_gives_counts_for_the_closest_only_where_his_own_words_have_one(store):
    hazard = Meant("The Hazard", "Exeter", "Devon", "place")
    far = Found("The Hazard", EXETER, 50.5, 3.25)
    for claude in (hazard, hazard._replace(what="chain"), Meant("pub", "Exeter", "", "kind")):
        search = Search([far])
        journey = at_phone(store, places_meant=Claude({"the closest az dar": claude}), find_places=search)
        for answer in _every_way(journey, "the closest az dar"):
            assert answer["message"] in ("I couldn't find The Hazard near you.", "I couldn't find a pub near you.")
        assert all("Exeter" not in text for text, *_ in search.asked)


@pytest.mark.parametrize("said, claude", [
    ("the nearest asda in york", Meant("Asda", "York", "", "chain")), ("the nearest asda in york", ASDA), ("the nearest asda in york", None),
    ("the nearest asda, york", ASDA), ("the nearest asda in york", Meant("Asda", "Leeds", "", "chain"))])
def test_a_town_he_said_is_held_against_where_the_shop_is(store, said, claude):
    near, there = shop("Asda", 3), shop("Asda", 38, "5 Far Rd, York YO1 1AA, UK")
    search = Search([near, there])
    journey = at_phone(store, places_meant=Claude(claude and {said: claude}), find_places=search)
    assert "to the Asda on Far Road, York is" in ask_out(journey, said)["message"]
    assert search.asked[0][0] == "Asda, York"
    search.answers = [near]
    assert ask_out(journey, said)["message"] == "The nearest I found is the Asda on Example Road, Leeds. Is that the one?"


@pytest.mark.parametrize("said", ["the nearest asda to my gran's", "the asda nearest to my gran's", "the closest asda to grans house",
                                  "my gran's nearest asda", "the nearest asda near my gran's", "an asda by my gran's", "grans nearest asda",
                                  "asda closest to my gran's", "the asda near my gran's"])
def test_the_nearest_to_somewhere_is_looked_for_round_that_and_says_so(store, said):
    home = PhoneHome(NO_DRIVE)
    by_gran = Found("Asda", "1 Example Rd, Exeter EX1 1AA, UK", 55.26, 3.5)
    search = Search([shop("Asda", 0.5, "9 Mine Rd, Leeds LS1 1AA, UK"), by_gran])
    journey = at_phone(store, home, places_meant=lambda heard, town, remember: [ASDA for _ in heard], find_places=search)
    answer = ask_out(journey, said)
    # Gran's is his own word for where it is, so one beside it is surely the one, in whatever town.
    assert answer["message"] == "The drive to the Asda nearest to Gran's, on Example Road, Exeter is 24 minutes, 6.4 miles."
    assert search.asked[0][:2] == ("Asda", (55.25, 3.5)) and home.asked[0][:2] == (AT_SEA, "55.26000,3.50000")
    home.spot = None
    assert ask_out(journey, said)["message"] == "I couldn't find Gran's to look round."


def test_the_nearest_to_a_place_by_name_goes_by_that_place_if_it_is_surely_the_one(store):
    claude = Claude({"the closest asda": ASDA, "kirk stall abby": ABBEY, "hitsch park": Meant("Hitch Park", "", "Devon", "place")})
    search = Search({"Kirkstall Abbey, Leeds": [shop("Kirkstall Abbey", 5)], "Asda": [shop("Asda", 5.5), shop("Asda", 400, EXETER)],
                     "Hitch Park, Devon": [shop("Hitch Park", 400, EXETER)]})
    journey = at_phone(store, places_meant=claude, find_places=search)
    assert "to the Asda nearest to Kirkstall Abbey, on Example Road is" in ask_out(
        journey, "the nearest asda to kirk stall abby")["message"]
    assert claude.asked == [(["the closest asda", "kirk stall abby"], "Leeds")]
    assert ask_out(journey, "the nearest asda to hitsch park")["message"] == (
        "The nearest I found is the Asda nearest to Hitch Park, Exeter, on Example Road, Exeter. Is that the one?")
    search.answers["Kirkstall Abbey, Leeds"] = []
    assert ask_out(journey, "the nearest asda to kirk stall abby")["message"] == "I couldn't find Kirkstall Abbey to look round."


@pytest.mark.parametrize("said, wanted", [
    ("the nearest place to eat", "place to eat"), ("the nearest place to park", "place to park"),
    ("somewhere to eat near me", "somewhere to eat"), ("my nearest petrol station", "petrol station"),
    ("the closest m&s", "m&s"), ("the petrol station closest to me", "petrol station")])
def test_what_is_done_there_is_no_place_to_look_round(store, said, wanted):
    search = Search([shop("Example", 1)])
    ask_out(at_phone(store, places_meant=Claude(None), find_places=search), said)
    # A kind is asked for as he said it, and anything else as the chain it may be.
    kind = wanted in ("place to park", "petrol station")
    assert search.asked[0][:2] == (wanted if kind else journeys._capitals(wanted), (55.5, 3.25))


def test_a_place_of_his_own_which_is_no_zone_is_still_refused(store):
    search = Search(SHOPS)
    journey = at_phone(store, places_meant=Claude({}), find_places=search)
    for said, whose in (("my aunt's", "my aunt's"), ("my gym near me", "my gym near me"), ("the nearest asda to my aunt's", "my aunt's"),
                        ("my aunt's nearest asda", "my aunt's")):
        assert ask_out(journey, said)["message"] == f"I don't know where {whose} is. Add it as a zone in Home Assistant."
    assert search.asked == []


def test_a_place_of_the_name_near_him_is_taken_and_not_the_one_claude_thought_of(store):
    far, near = Found("The Red Lion", EXETER, 50.5, 3.25), Found("The Red Lion", "1 Example Rd, Bradford BD1 1AA, UK", 55.6, 3.25)
    for said, name in (("the red lion", "The Red Lion"), ("victoria park", "Victoria Park")):
        claude, home = Claude({said: Meant(name, "Exeter", "Devon", "place")}), PhoneHome(NO_DRIVE)
        search = Search([far._replace(name=name)])
        journey = at_phone(store, home, places_meant=claude, find_places=search)
        assert ask_out(journey, said, open_in="best")["message"] == f"The nearest I found is {name}, Exeter. Is that the one?"
        search.answers = [far._replace(name=name), near._replace(name=name)]
        assert ask_out(journey, said, open_in="best")["message"] == f"It's 24 minutes to {name}, Bradford."
        assert home.asked[-1][1] == "55.60000,3.25000"


@pytest.mark.parametrize("said, name, town", [("london", "London", "London"), ("hull", "Hull", "Hull"),
                                              ("stoke on trent", "Stoke-on-Trent", "Stoke-on-Trent"), ("saint albans", "St Albans", "St Albans")])
def test_a_town_itself_is_never_asked_about(store, said, name, town):
    place = Found(name, f"{town}, UK", 50.5, 3.25)
    # By Claude's word for it, or by Google's where Claude has it otherwise or can't say.
    for claude, results in ((Meant(name, "", "Example", "town"), None), (Meant(name, "", "Example", "town"), [place]),
                            (Meant(name, town, "", "place"), [place._replace(types=("locality", "political"))]),
                            (None, [place._replace(types=("postal_town",))])):
        home = PhoneHome({**NO_DRIVE, "metres": 400000})
        journey = at_phone(store, home, places_meant=Claude(claude and {said: claude}),
                           find_places=None if results is None else Search(results))
        assert ask_out(journey, said, open_in="best")["message"].endswith(f" to {name}.")


def test_a_yes_to_a_place_holds_for_the_day(store, monkeypatch):
    search = Search([Found("Hitch Park", EXETER, 50.5, 3.25)])
    claude = Claude({"hitch park": Meant("Hitch Park", "", "Devon", "place")})
    journey = at_phone(store, places_meant=claude, find_places=search)
    answer = ask_out(journey, "hitch park")
    ask_out(journey, **answer["ask_first"].params)
    assert ask_out(journey, "Hitch Park", open_in="best")["message"] == "It's 24 minutes to Hitch Park, Exeter."
    # That one alone, and not another which the same words come to later.
    search.answers = [Found("Hitch Park", "Example Rd, Hull HU1 1AA, UK", 50.6, 3.25)]
    assert ask_out(journey, "hitch park")["message"] == "The nearest I found is Hitch Park, Hull. Is that the one?"
    search.answers = [Found("Hitch Park", EXETER, 50.5, 3.25)]

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date.today() + timedelta(days=1)

    monkeypatch.setattr(journeys, "date", Tomorrow)
    assert ask_out(journey, "hitch park")["message"] == "The nearest I found is Hitch Park, Exeter. Is that the one?"


@pytest.mark.parametrize("claude", [None, STATION, STATION._replace(name="Station")])
def test_the_station_is_a_railway_one(store, claude):
    police = Found("Leeds Police Station", "1 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25, ("police",))
    railway = Found("Leeds Station", "New Station St, Leeds LS1 1AA, UK", 55.52, 3.25, ("train_station", "transit_station"))
    search, home = Search([police, railway]), PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude(claude and {"the station": claude}), find_places=search)
    assert "to Leeds Station is" in ask_out(journey, "the station")["message"] and home.asked[0][1] == "55.52000,3.25000"
    if claude:
        search.answers = [police, railway._replace(name="Leeds")]
        assert "to Leeds station is" in ask_out(journey, "the station")["message"] and home.asked[-1][1] == "55.52000,3.25000"
    search.answers = [police]
    assert "Is that the one?" in ask_out(journey, "the station")["message"] and "Police" not in ask_out(journey, "the station")["message"]
    # Nor is a railway station one for any other name.
    journey.places_meant, search.answers = Claude({"abby": ABBEY}), [railway._replace(name="Leeds")]
    assert ask_out(journey, "abby")["message"] == "The nearest I found is Kirkstall Abbey. Is that the one?"
    search.answers = [police]
    # One which is said to be another is that.
    journey.places_meant = Claude({"the police station": Meant("Leeds Police Station", "Leeds", "", "place")})
    assert "to Leeds Police Station is" in ask_out(journey, "the police station")["message"]


@pytest.mark.parametrize("claude", [None, ASDA, Meant("Asda Example Road", "Leeds", "", "place")])
def test_the_asda_by_a_zone_is_the_one_near_it_whatever_claude_calls_it(store, claude):
    search = Search([shop("Asda", 0.5), Found("Asda", "1 Example Rd, Bradford BD1 1AA, UK", 55.26, 3.5)])
    journey = at_phone(store, places_meant=lambda heard, town, remember: claude and [claude for _ in heard], find_places=search)
    for said in ("the asda by my gran's", "the asda near my gran's"):
        ask_out(journey, said)
        assert search.asked[-1][1] == (55.25, 3.5)
    # What isn't his own may be a part of the name.
    journey.places_meant = Claude({"the inn by the river": Meant("The Inn by the River", "Leeds", "", "place")})
    search.answers = [found("The Inn by the River")]
    assert "to The Inn by the River is" in ask_out(journey, "the inn by the river")["message"]


@pytest.mark.parametrize("him", ["to me", "to my location", "to where I am", "near me", "near my current location", "to here", "near here"])
def test_every_way_of_saying_near_me_is_near_him(store, him):
    search = Search([shop("Asda", 1)])
    journey = at_phone(store, places_meant=lambda heard, town, remember: [ASDA for _ in heard], find_places=search)
    assert "to the Asda on Example Road is" in ask_out(journey, f"the nearest asda {him}")["message"]
    assert search.asked == [("Asda", (55.5, 3.25), journeys.CLOSE, 20)] * 2


@pytest.mark.parametrize("said, claude, there", [
    ("the red lion in york", Meant("The Red Lion", "York", "", "place"), "York"), ("the red lion in york", None, "York"),
    ("york library", Meant("York Library", "York", "", "place"), "York"),
    ("10 example road exeter", Meant("10 Example Road", "Exeter", "", "place"), "Exeter")])
def test_one_near_him_isnt_opened_where_he_said_another_town(store, said, claude, there):
    name = claude.name if claude else said
    near = Found(name, "10 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25)
    far = near._replace(address=f"10 Example Rd, {there}, UK", latitude=57.5)
    journey = at_phone(store, places_meant=Claude(claude and {said: claude}), find_places=Search([near]))
    for open_in in (None, "best"):
        answer = ask_out(journey, said, open_in=open_in)
        assert answer["message"].endswith(", Leeds. Is that the one?") and not {"opens", "question"} & set(answer)
    journey.find_places.answers = [near, far]
    assert "opens" in ask_out(journey, said, open_in="best") and journey.home.asked[-1][1] == "57.50000,3.25000"


@pytest.mark.parametrize("name", ["Heathrow Airport", "Alton Towers"])
def test_the_very_name_is_taken_before_a_nearer_one_with_more_to_it(store, name):
    more = "Taxis" if "Airport" in name else "Coach Trips"
    near = Found(f"{name} {more}", "1 Example Rd, Leeds LS1 1AA, UK", 55.55, 3.25)
    far = Found(name, "Example, UK", 52.5, 3.25)
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude({name.lower(): Meant(name, "Example", "", "place")}), find_places=Search([near, far]))
    assert ask_out(journey, name.lower())["message"] == f"The nearest I found is {name}, Example. Is that the one?"
    # Of two with the very name it is the near one.
    journey.find_places.answers = [near, far, far._replace(latitude=55.6)]
    ask_out(journey, name.lower())
    assert home.asked[-1][1] == "55.60000,3.25000"


def test_for_a_town_only_a_town_is_taken(store):
    bar = Found("Whitby Fish Bar", "1 Example Rd, Leeds LS1 1AA, UK", 55.51, 3.25, ("restaurant",))
    street = Found("Whitby", "Whitby, Leeds LS1 1AA, UK", 55.52, 3.25, ("route",))
    town = Found("Whitby", "Whitby YO21, UK", 57.5, 3.25, ("locality", "political"))
    home = PhoneHome(NO_DRIVE)
    journey = at_phone(store, home, places_meant=Claude({"whit bee": WHITBY}), find_places=Search([bar, street]))
    # With none it goes to Google Maps by its name.
    for results, asked in (([bar, street], "Whitby, North Yorkshire"), ([bar, street, town], "57.50000,3.25000")):
        journey.find_places.answers = results
        assert ask_out(journey, "whit bee", open_in="best")["message"] == "It's 24 minutes to Whitby."
        assert home.asked[-1][1] == asked


HALL = Meant("Darl Hall", "Bradford", "", "place", quick=True)


def test_a_name_which_the_quick_answer_changed_is_asked_about_however_near_it_is(store):
    near = Found("Darl Hall", "1 Example Rd, Bradford BD1 1AA, UK", 55.51, 3.25)
    journey = at_phone(store, places_meant=lambda heard, town, remember: [HALL], find_places=Search([near]))
    for answer in _every_way(journey, "jarl hall"):
        assert answer["message"] == "The nearest I found is Darl Hall, Bradford. Is that the one?" and "opens" not in answer
    # His yes holds for the day, as any.
    ask_out(journey, **answer["ask_first"].params)
    assert "opens" in ask_out(journey, "jarl hall", open_in="best")
    # The careful answer's word is as good as ever, and is what the next one goes by.
    journey.places_meant = Claude({"jarl hall": HALL._replace(quick=False)})
    journey._agreed.clear()
    assert "opens" in ask_out(journey, "jarl hall", open_in="best")


@pytest.mark.parametrize("said, quick", [
    ("darl hall", HALL), ("The Darl Hall", HALL), ("darl hall in bradford", HALL), ("Saint Example's Hall", HALL._replace(name="St Example's Hall")),
    ("10 darl street bradford", HALL._replace(name="10 Darl Street"))])
def test_a_name_the_quick_answer_left_as_it_was_goes_by_the_five_reasons(store, said, quick):
    near = Found(quick.name, "1 Example Rd, Bradford BD1 1AA, UK", 55.51, 3.25)
    journey = at_phone(store, places_meant=lambda heard, town, remember: [quick], find_places=Search([near]))
    assert "opens" in ask_out(journey, said, open_in="best")


def test_the_quick_answers_guess_at_a_chain_is_asked_about_and_its_own_name_isnt(store):
    quick = ASDA._replace(quick=True)
    journey = at_phone(store, places_meant=lambda heard, town, remember: [quick for _ in heard], find_places=Search([shop("Asda", 1)]))
    for said, asks in (("the closest az dar", True), ("the closest asda", False), ("an asda near me", False), ("the nearest asda in leeds", False),
                       ("az dar", True), ("asda", False), ("the nearest asda to my gran's", False)):
        assert ("Is that the one?" in ask_out(journey, said)["message"]) is asks, said


def test_the_closest_to_a_place_which_is_a_guess_is_asked_about(store):
    search = Search({"Asda": [shop("Asda", 1)], "Darl Hall, Bradford": [found("Darl Hall")]})
    answers = {"the closest asda": ASDA, "jarl hall": HALL}
    journey = at_phone(store, places_meant=lambda heard, town, remember: [answers[each] for each in heard], find_places=search)
    assert "Is that the one?" in ask_out(journey, "the nearest asda to jarl hall")["message"]


# Big shops and small ones.

class ByRoad(PhoneHome):
    """Home Assistant with a Google whose journeys take three minutes for each kilometre north of where the phone is."""

    def journey(self, origin, destination, mode="driving", departure=None):
        super().journey(origin, destination, mode, departure)
        if isinstance(self.answer, Exception):
            raise self.answer
        km = (float(destination.split(",")[0]) - 55.5) * 111.195
        return {"seconds": round(km * 180), "clear_seconds": None, "metres": round(km * 1000)}


BIG = shop("Asda Example Superstore", 3, "1 Example Rd, Leeds LS1 1AA, UK", ("supermarket", "gas_station"))
SMALL = shop("Asda Express Mill Lane Petrol Station", 1, "2 Mill Ln, Leeds LS1 1AA, UK", ("convenience_store", "gas_station"))
WHICH = "The closest big Asda is on Example Road, 9 minutes. There's an Asda Express on Mill Lane, 3 minutes away. Which one?"


def asda(store, *shops, said=None, home=None, **settings):
    """Journeys with those shops of a chain's about."""
    return at_phone(store, home or ByRoad(NO_DRIVE), places_meant=lambda heard, town, remember: [said or ASDA for _ in heard],
                    find_places=Search(list(shops)), **settings)


def test_the_big_one_is_meant_and_a_small_one_a_lot_nearer_is_said_too(store):
    answer = ask_out(asda(store, SMALL, BIG), "the closest asda")
    assert answer["message"] == WHICH and isinstance(answer["ask_first"], Choice)
    assert answer["ask_first"].again == "Which one, the big one or the Express?"
    assert not {"question", "opens"} & set(answer)


@pytest.mark.parametrize("small, big, asks", [
    (1, 3, True), (1.4, 3, True), (1.6, 3, False), (0.7, 1.45, False), (0.7, 1.55, False), (0.8, 1.75, False), (0.8, 1.85, True), (0.1, 0.85, False), (6.9, 14.9, True), (3, 1, False)])
def test_both_are_said_only_where_the_small_one_is_a_lot_nearer(store, small, big, asks):
    journey = asda(store, SMALL._replace(latitude=55.5 + small / 111.195), BIG._replace(latitude=55.5 + big / 111.195))
    message = ask_out(journey, "the closest asda")["message"]
    assert message.endswith("Which one?") is asks
    assert asks or message.startswith("The drive to the Asda Example Superstore on Example Road is")


def test_with_no_big_one_near_or_none_at_all_it_is_the_nearest_of_what_there_is(store):
    for shops in ([SMALL], [SMALL, BIG._replace(latitude=55.5 + 16 / 111.195)]):
        assert "to the Asda Express Mill Lane Petrol Station on Mill Lane is" in ask_out(asda(store, *shops), "the closest asda")["message"]
    # Cash machines are none.
    atms = [shop("Tesco Bank ATM", 0.1 * n, types=("atm",)) for n in range(1, 6)]
    journey = asda(store, *atms, shop("Tesco Express", 2, "3 Mill Ln, Leeds LS1 1AA, UK"), said=ASDA._replace(name="Tesco"))
    assert "to the Tesco Express on Mill Lane is" in ask_out(journey, "the closest tesco")["message"]


@pytest.mark.parametrize("said, claude, name", [
    ("the closest asda express", "Asda Express", "Asda Express Mill Lane Petrol Station"), ("the closest big asda", "big Asda", BIG.name),
    ("the nearest small asda", "small Asda", "Asda Express Mill Lane Petrol Station"), ("the closest asda petrol station", "Asda petrol station", "Asda Petrol Station"),
    ("an asda cash machine near me", "Asda cash machine", "ATM (Asda)"), ("the closest asda pharmacy", "Asda Pharmacy", "Asda Pharmacy"),
    # Where Claude leaves the word out, his own has it.
    ("the closest az dar express", "Asda", "Asda Express Mill Lane Petrol Station"), ("the closest big az dar", "Asda", BIG.name)])
def test_a_kind_of_shop_he_asks_for_is_given_without_a_question(store, said, claude, name):
    others = [shop("Asda Petrol Station", 0.9, types=("gas_station",)), shop("ATM (Asda)", 0.5, types=("atm",)), shop("Asda Pharmacy", 0.6)]
    journey = asda(store, *others, SMALL, BIG, said=ASDA._replace(name=claude))
    message = ask_out(journey, said)["message"]
    assert message.startswith(f"The drive to the {journeys._clean(name)} on") and "Which one?" not in message


def test_a_chain_whose_name_begins_with_big_is_that_chain(store):
    journey = asda(store, shop("Big Yellow Self Storage Example", 2), said=ASDA._replace(name="Big Yellow Self Storage"))
    assert "to the Big Yellow Self Storage Example on Example Road is" in ask_out(journey, "the closest big yellow")["message"]


def test_a_kind_which_isnt_there_is_asked_about_by_the_nearest_shop(store):
    journey = asda(store, SMALL, BIG, said=ASDA._replace(name="Asda Opticians"))
    assert ask_out(journey, "the closest asda opticians")["message"].endswith("Is that the one?")


def test_either_search_will_do_and_with_both_failed_it_says_so(store):
    journey = asda(store)
    for failing in (True, False, None):
        def search(text, near, radius, count, closest):
            if failing in (closest, None):
                raise requests.ConnectionError("down")
            return [BIG]
        journey.find_places = search
        message = ask_out(journey, "the closest asda")["message"]
        assert ("Asda Example Superstore" in message) is (failing is not None)
    assert message == "I couldn't look for the closest one right now."


def test_a_shop_which_both_searches_give_is_one(store):
    journey = asda(store)
    journey.find_places = lambda text, near, radius, count, closest: [SMALL, BIG] if closest else [BIG, SMALL]
    assert ask_out(journey, "the closest asda")["message"] == WHICH


BIG_ONE = ["the big one", "The big one, please.", "big", "The bigger one.", "the first one", "First.", "the superstore", "The one on Example Road.",
           "Example Road", "the big asda", "Asda Example Superstore", "take me to the big one", "the further one", "Yeah, the big one.", "the asda"]
SMALL_ONE = ["the Express", "the small one", "The second one.", "second", "the closer one", "the nearest", "the closest one", "Mill Lane",
             "the one on Mill Lane", "Asda Express", "the asda express", "The nearer one, please.", "the little one", "the petrol station one",
             "Okay, the express.", "Asda Express Mill Lane Petrol Station"]


@pytest.mark.parametrize("words, name", [(words, "Example Road") for words in BIG_ONE] + [(words, "Mill Lane") for words in SMALL_ONE])
def test_each_way_of_saying_which_one_is_taken(store, words, name):
    from voice_assistant.conversation import _plain_answer
    choice = ask_out(asda(store, SMALL, BIG), "the closest asda")["ask_first"]
    chosen = choice.chosen(_plain_answer(words))
    assert chosen is not None and chosen.tool == "journey_there" and chosen.params["known"].to.said.endswith(name)


@pytest.mark.parametrize("words", ["yes", "that one", "neither", "never mind", "no", "what's the weather", "the one in York", "asda living"])
def test_what_says_neither_of_them_is_no_choice(store, words):
    choice = ask_out(asda(store, SMALL, BIG), "the closest asda")["ask_first"]
    assert choice.chosen(words) is None


def test_the_one_he_chose_is_opened_or_offered_with_nothing_said_or_asked_again(store):
    home = ByRoad(NO_DRIVE)
    journey = asda(store, SMALL, BIG, home=home)
    choice = ask_out(journey, "the closest asda", open_in="best")["ask_first"]
    asked = len(home.asked)
    answer = ask_out(journey, **choice.chosen("the express").params)
    assert answer["message"] == "Okay, I'll open it." and answer["opens"].params["latitude"] == SMALL.latitude
    # Only how long it takes was asked, and that has been said.
    choice = ask_out(journey, "the closest asda")["ask_first"]
    answer = ask_out(journey, **choice.chosen("the big one").params)
    assert (answer["message"], answer["question"]) == ("Okay.", "Shall I open it in Waze?")
    assert answer["ask_first"].params["latitude"] == BIG.latitude and len(home.asked) == asked + 2
    # When to leave is still to be said.
    choice = ask_out(journey, "the closest asda", leave=True, arrive_at="2026-11-18 09:00")["ask_first"]
    assert "so leave by" in ask_out(journey, **choice.chosen("the big one").params)["message"]
    # And at a satellite which opens nothing, so is how long it takes and where.
    home.spot = (55.5, 3.25)
    choice = ask(journey, "the closest asda", satellite="kitchen")["ask_first"]
    assert ask(journey, satellite="kitchen", **choice.chosen("the big one").params)["message"].startswith("The drive to the Asda")


def test_with_no_time_to_be_had_both_are_still_said(store):
    home = ByRoad(NO_DRIVE)
    home.answer = requests.ConnectionError("down")
    answer = ask_out(asda(store, SMALL, BIG, home=home), "the closest asda")
    assert answer["message"] == ("The closest big Asda is on Example Road. There's an Asda Express on Mill Lane, which is closer. Which one?")


@pytest.mark.parametrize("chain, big, small, said, again", [
    ("Marks & Spencer", "M&S Foodhall", "M&S Simply Food", "There's a Marks & Spencer Simply Food on", "the Simply Food"),
    ("Waitrose", "Waitrose & Partners", "Little Waitrose", "There's a Little Waitrose on", "the Little"),
    ("Asda", "Asda", "Asda Mill Lane Petrol Station", "There's a small Asda on", "the small one")])
def test_the_small_one_is_called_what_it_is(store, chain, big, small, said, again):
    journey = asda(store, SMALL._replace(name=small), BIG._replace(name=big), said=ASDA._replace(name=chain))
    answer = ask_out(journey, "the closest one of those shops")
    assert said in answer["message"] and answer["ask_first"].again == f"Which one, the big one or {again}?"
    assert answer["ask_first"].chosen(f"the big {chain.lower().replace('&', 'and')}").params["known"].to.said.endswith("Example Road")


def test_on_foot_the_time_says_so(store):
    message = ask_out(asda(store, SMALL, BIG), "the closest asda", mode="walking")["message"]
    assert message == WHICH.replace("9 minutes.", "9 minutes on foot.")


def test_which_one_isnt_asked_where_what_it_is_close_to_isnt_sure(store):
    answers = {"the closest asda": ASDA, "hitsch park": Meant("Hitch Park", "", "Devon", "place")}
    search = Search({"Hitch Park, Devon": [Found("Hitch Park", EXETER, 55.5, 3.3, ())._replace(latitude=58.5)],
                     "Asda": [SMALL._replace(latitude=58.51), BIG._replace(latitude=58.53)]})
    journey = at_phone(store, ByRoad(NO_DRIVE), places_meant=lambda heard, town, remember: [answers[each] for each in heard], find_places=search)
    assert ask_out(journey, "the nearest asda to hitsch park")["message"].endswith("Is that the one?")


# St James's Park, which there is one of in London and, near enough, one in Newcastle (29 Dec)

LONDON = Found("St James's Park", "London SW1A 2BJ, UK", 51.5, -0.13)
NEWCASTLE = Found("St James' Park", "Barrack Rd, Newcastle upon Tyne NE1 4ST, UK", 54.975, -1.62)
CLAUDES = Meant("St James's Park", "London", "Greater London", "place")


class ByName(Search):
    """Google's search as it is: with a town in the words it is that one's, and else the near one's first."""

    def __call__(self, text, near, radius, count, closest):
        super().__call__(text, near, radius, count, closest)
        if "London" in text:
            return [LONDON]
        return [each for each in self.answers if near is None or journeys._apart(near, each.spot) <= 100000]


def at_the_mac(store, where, claude=CLAUDES, search=True, **kwargs):
    """Journeys at a Mac which is out with him, where Home Assistant has him."""
    home = ByRoad(NO_DRIVE, people=[{"id": "person.sam", "name": "Sam", "state": "not_home", "devices": []}])
    home.where = where
    home.journey = lambda origin, destination, mode="driving", departure=None: home.asked.append((origin, destination)) or {
        "seconds": 19200, "clear_seconds": None, "metres": 25900}
    claude = Claude({"Saint James's Park": claude})
    return at_phone(store, home, places_meant=claude, find_places=ByName([LONDON, NEWCASTLE]) if search else None, **kwargs)


@pytest.mark.parametrize("where, said, point", [
    ((54.9, -1.5), "St James' Park, Newcastle upon Tyne", NEWCASTLE.spot), ((51.4, -0.2), "St James's Park, London", LONDON.spot),
    ((52.95, -1.15), "St James's Park, London", LONDON.spot)])
def test_the_one_near_him_is_meant_and_claudes_town_is_only_for_when_there_is_none(store, where, said, point):
    journey = at_the_mac(store, where)
    message = ask(journey, "Saint James's Park", "walking", satellite="mac")["message"]
    assert message == f"The nearest I found is {said}, 16 miles, 5 hours and 20 minutes on foot. Is that the one?"
    # He is where Home Assistant has him, which Claude isn't told, nor any town.
    assert journey.find_places.asked[0][:2] == ("St James's Park", where) and journey.places_meant.asked[0][1] == ""
    assert journey.home.asked[-1] == ("person.sam", f"{point[0]:.5f},{point[1]:.5f}")
    # The second search is only for where the first found none near.
    assert len(journey.find_places.asked) == (2 if where[0] == 52.95 else 1)


def test_a_town_he_says_is_searched_with_at_once(store):
    journey = at_the_mac(store, (54.9, -1.5))
    journey.places_meant.right["Saint James's Park in London"] = CLAUDES
    assert "St James's Park, London" in ask(journey, "Saint James's Park in London", satellite="mac")["message"]
    assert [text for text, *_ in journey.find_places.asked] == ["St James's Park, London"]


def test_with_nothing_to_look_with_no_town_is_said_but_his_own(store):
    # The town was Claude's guess, who wasn't told where he is, and the time was another park's.
    journey = at_the_mac(store, (54.9, -1.5), search=False)
    message = ask(journey, "Saint James's Park", "walking", satellite="mac")["message"]
    assert message == "The nearest I found is St James's Park, 16 miles, 5 hours and 20 minutes on foot. Is that the one?"
    # Nor is Google Maps asked for the one there.
    assert journey.home.asked == [("person.sam", "St James's Park")]
    journey.places_meant.right["Saint James's Park in London"] = CLAUDES
    ask(journey, "Saint James's Park in London", "walking", satellite="mac")
    assert journey.home.asked[-1] == ("person.sam", "St James's Park, London")
    # Told where he is, Claude's town is as good as any to go by, though not said.
    phone = at_phone(store, places_meant=Claude({"abby": ABBEY}))
    ask_out(phone, "abby", {**IN_LEEDS, "town": "York"})
    assert phone.home.asked[-1][1] == "Kirkstall Abbey, Leeds"


def test_without_his_place_in_home_assistant_a_search_is_round_nowhere(store):
    journey = at_the_mac(store, None)
    ask(journey, "Saint James's Park", satellite="mac")
    assert journey.find_places.asked == [("St James's Park, London", None, 50000, 5)]
    assert ask(journey, "the closest asda", satellite="mac")["message"] == "I can't tell where you are right now."


@pytest.mark.parametrize("mode, far", [("driving", "24 minutes by car"), ("walking", "24 minutes on foot"), ("cycling", "24 minutes by bike"),
                                       ("transit", "24 minutes by public transport")])
def test_whether_it_is_the_one_is_asked_with_how_far_it_is(store, mode, far):
    answer = ask(make(store, FakeHome()), "the Metrocentre", mode)
    assert answer["message"] == f"The nearest I found is the Metrocentre, 6.4 miles, {far}. Is that the one?"


def test_where_home_assistant_has_him_is_in_no_log_and_no_file(store, tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        journey = at_the_mac(store, (54.9, -1.5))
        for text in ("Saint James's Park", "work"):
            answer = ask(journey, text, satellite="mac")
            assert "54.9" not in str(answer["message"])
    kept = "".join(file.read_text() for file in tmp_path.rglob("*") if file.is_file())
    assert "54.9" not in caplog.text + kept and "-1.5" not in caplog.text + kept


# What grated in the live answers (29 Dec).

def about(store, words, claude, *found, **settings):
    """Journeys at the phone in Leeds, where those places are what Google finds and Claude takes his words for that."""
    return at_phone(store, places_meant=Claude(claude and {words: claude}), find_places=Search(list(found)), **settings)


PETROL = Meant("petrol station", "", "", "kind")


def test_only_what_is_of_its_type_is_the_closest_of_a_kind(store):
    cafe, petrol = shop("The Example Cafe", 1, types=("cafe",)), shop("Example Fuels", 4, "2 Far Rd, Leeds LS1 1AA, UK", ("gas_station",))
    journey = about(store, "the closest petrol station", PETROL, cafe, petrol)
    assert "to the Example Fuels on Far Road is" in ask_out(journey, "the closest petrol station")["message"]
    # With none, and none in the search by how well they fit either, she says so.
    journey.find_places.answers = [cafe]
    assert ask_out(journey, "the closest petrol station")["message"] == "I couldn't find a petrol station near you."
    assert journey.find_places.closest[-2:] == [True, False]
    # That search is made only where the first had none.
    journey.find_places = lambda text, near, radius, count, closest: [cafe] if closest else [petrol]
    assert "to the Example Fuels" in ask_out(journey, "the closest petrol station")["message"]


@pytest.mark.parametrize("nearer", ["Example University Health Centre", "Example Clinic", "Example Animal Hospital"])
def test_the_closest_hospital_is_one_which_is_called_so(store, nearer):
    # Google gives all of these the type of a hospital.
    other, right = shop(nearer, 1, types=("hospital",)), shop("Example Royal Infirmary", 4, "2 Far Rd, Leeds LS1 1AA, UK", ("hospital",))
    journey = about(store, "the closest hospital", Meant("hospital", "", "", "kind"), other, right)
    assert "to the Example Royal Infirmary on Far Road is" in ask_out(journey, "the closest hospital")["message"]
    journey.find_places.answers = [other]
    assert ask_out(journey, "the closest hospital")["message"] == "I couldn't find a hospital near you."


@pytest.mark.parametrize("words, claude, asked", [
    ("the closest petrol station", None, "petrol station"), ("the closest petrol station", Meant("Example Fuels", "", "", "chain"), "petrol station"),
    ("the closest chemist", Meant("pharmacy", "", "", "kind", quick=True), "pharmacy"),
    ("the nearest loo", Meant("public toilet", "", "", "kind", quick=True), "public toilet")])
def test_a_kind_is_one_by_his_own_word_whatever_claude_makes_of_it(store, words, claude, asked):
    types = ("gas_station", "pharmacy", "public_bathroom")
    journey = about(store, words, claude, shop("Example", 1, types=types))
    assert "to the Example on Example Road is" in ask_out(journey, words)["message"]
    assert journey.find_places.asked[0][0] == asked


def test_a_kind_google_has_no_type_for_is_the_nearest_of_what_it_finds(store):
    journey = about(store, "the nearest launderette", Meant("launderette", "", "", "kind"), shop("Example Wash", 1, types=("laundry",)))
    assert "to the Example Wash on" in ask_out(journey, "the nearest launderette")["message"]


RAILWAY = Found("Leeds", "New Station St, Leeds LS1 1AA, UK", 55.52, 3.25, ("train_station", "transit_station"))


@pytest.mark.parametrize("words", ["the station", "the train station", "the railway station", "the station in Leeds"])
@pytest.mark.parametrize("claude", [
    Meant("Leeds railway station", "Leeds", "", "place", quick=True), Meant("railway station", "", "", "kind", quick=True)])
def test_the_nearest_railway_station_is_sure_for_the_station_and_is_said_to_be_one(store, words, claude):
    answer = ask_out(about(store, words, claude, RAILWAY), words, mode="walking")
    assert "to Leeds station" in answer["message"] and "Is that the one?" not in answer["message"]


def test_the_station_is_looked_for_as_one_where_none_is_found_by_its_name(store):
    claude = Meant("Leeds railway station", "Leeds", "", "place")
    journey = about(store, "the station", claude)
    journey.find_places = lambda text, *args: [RAILWAY._replace(name="Example Halt")] if text == "railway station" else []
    assert "to Example Halt station is" in ask_out(journey, "the station")["message"]


def test_a_station_further_off_than_another_is_asked_about_where_its_name_is_a_guess(store):
    claude = Meant("Leeds railway station", "Leeds", "", "place", quick=True)
    nearer = RAILWAY._replace(name="Example Halt", latitude=55.51)
    assert ask_out(about(store, "the station", claude, nearer, RAILWAY), "the station")["message"].endswith("Is that the one?")


def test_the_bus_station_is_no_railway_one(store):
    bus = RAILWAY._replace(name="Leeds City Bus Station", latitude=55.53, types=("bus_station",))
    journey = about(store, "the bus station", Meant("Leeds Bus Station", "Leeds", "", "place"), RAILWAY, bus)
    assert "to Leeds City Bus Station is" in ask_out(journey, "the bus station")["message"]


def test_the_small_one_is_only_said_where_it_takes_a_lot_less_time(store):
    class Roundabout(ByRoad):
        """The small one is nearer by the line, and no nearer by road."""
        def journey(self, origin, destination, mode="driving", departure=None):
            found = super().journey(origin, destination, mode, departure)
            return {**found, "seconds": 780} if destination.startswith(f"{SMALL.latitude:.5f}") else found

    journey = asda(store, SMALL, BIG, home=Roundabout(NO_DRIVE))
    answer = ask_out(journey, "the closest asda")
    assert answer["message"] == "The drive to the Asda Example Superstore on Example Road is 9 minutes, 1.9 miles."
    assert "opens" in ask_out(journey, "the closest asda", open_in="best")


@pytest.mark.parametrize("name, part, said", [
    ("Example Local", "Leeds Monument Metro Station Local LOWER GROUND MONUMENT METRO STATION", " at Leeds Monument Metro Station"),
    ("Tesco Express", "TESCO METRO MARKET PLACE", " on Market Place"), ("Tesco", "Unit 3 North Road", " on North Road"),
    ("Tesco", "Units 3-4 & 5 North Rd", " on North Road"), ("Tesco", "Shop 2B, 14 North Rd", " on North Road"),
    ("Tesco", "Ground Floor, Example House", " at Example House"), ("Tesco", "First Floor", ""), ("Tesco", "North Rd, Unit 7", " on North Road"),
    ("Tesco", "TESCO", ""), ("Tesco", "14", ""), ("Tesco", "ST GILES CLOSE", " on St Giles Close"), ("Tesco", "NORTH RD", " on North Road"),
    ("Tesco", "BP Example Garage", " at BP Example Garage"), ("Asda Mill Lane", "Mill Lane", " on Mill Lane"),
    ("Tesco", "Store Street", " on Store Street"), ("Tesco", "Unity Way", " on Unity Way")])
def test_an_address_is_said_as_somebody_would_say_it(name, part, said):
    assert journeys._where(f"{part}, LEEDS LS1 1AA, UK", name) == (said, said[4:], "Leeds")


def test_with_no_address_worth_saying_none_is_said(store):
    journey = about(store, "azda", ASDA, shop("Asda", 1, "ASDA, Unit 3, Leeds LS1 1AA, UK"))
    assert ask_out(journey, "azda")["message"].startswith("The drive to the Asda is")


@pytest.mark.parametrize("metres, said", [(80, "1 minute."), (160, "1 minute."), (161, "1 minute, 0.1 miles.")])
def test_a_distance_of_next_to_nothing_isnt_said(store, metres, said):
    near = {"seconds": 60, "clear_seconds": None, "metres": metres}
    assert ask(make(store, FakeHome(near)), "work", "walking")["message"].endswith(f" is {said}")
    question = ask(make(store, FakeHome(near)), "the Metrocentre", "walking")["message"]
    assert question == f"The nearest I found is the Metrocentre, {said.split(', ')[-1][:-1] + ', 1 minute' if ',' in said else '1 minute'} on foot. Is that the one?"


@pytest.mark.parametrize("claude, name, said", [
    ("Darl Hall", "Darl Hall Anglo-Saxon Farm, Village, and Example Museum", "Darl Hall"),
    ("The Darl Hall", "Darl Hall Farm, Village and Museum", "The Darl Hall"), ("Darl Hall", "Darl Hall | Weddings", "Darl Hall"),
    # A short one is another place in it, which he is to hear.
    ("Darl Hall", "Darl Hall Visitor Centre", "Darl Hall Visitor Centre"),
    ("Darl Hall", "The Old and Very Long Name of Darl Hall", "The Old and Very Long Name of Darl Hall")])
def test_a_name_which_is_a_sentence_is_said_by_his_own_word_for_it(store, claude, name, said):
    journey = about(store, "jarl hall", Meant(claude, "Leeds", "", "place"), found(name, latitude=55.52))
    assert f"to {said} is" in ask_out(journey, "jarl hall")["message"]
