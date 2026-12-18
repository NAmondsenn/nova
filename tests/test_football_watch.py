"""Tests for what Nova says as a football match goes on, and for the switches and the record kept for each team and match."""

import json
import logging
import re
import threading
import time
from datetime import datetime, timezone

import pytest
import requests

from voice_assistant import football_watch, storage
from voice_assistant.football import CANT_GET, NOT_SET_UP, Football, FootballUnavailable, Match, Reading, Team
from voice_assistant.football_watch import (
    CHECK_EVERY, GAP, KINDS, NOT_SET_UP_EVERY, RULED_OUT_AFTER, FootballChoices, FootballWatcher, events, user_home)
from voice_assistant.home_assistant import FOOTBALL_TEAMS

# An instant well away from any change of clock, so that a test passes in whichever time zone it runs.
NOW = 1_800_000_000.0

# When Home Assistant wrote the sensor for four readings running, a minute apart as it does: what tells a reading
# from the same one seen again, as Nova looks more often than Home Assistant writes it. The first and the third
# are two minutes apart, which is how long a lower score has to hold to be a goal ruled out.
READING_1, READING_2, READING_3, READING_4 = NOW - 180, NOW - 120, NOW - 60, NOW


@pytest.fixture
def london(monkeypatch):
    """Runs a test on UK time, whatever the machine's own time zone: NOW is eight in the morning of 15 January 2027 there."""
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _match(state="pre", phase=None, home_score=None, away_score=None, minutes=None, **more):
    """Notts County (340) at home to Stevenage (285), kicking off minutes from NOW - two hours ago if not given."""
    kickoff = NOW + (minutes if minutes is not None else -120) * 60
    found = dict(
        id="401", kickoff=datetime.fromtimestamp(kickoff, timezone.utc), state=state, phase=phase, clock="",
        home="Notts County", away="Stevenage", home_id="340", away_id="285",
        home_score=home_score, away_score=away_score, league="EFL League One",
        winner=None, shootout=None, extra_time=False, venue=None, odds=None)
    found.update(more)
    return Match(**found)


# What is said of Stevenage's match with Notts County (kicking off at eight in the morning, with NOW at about that
# time, so "today") when it is called off: its clock the source's word for it.
POSTPONED = "Stevenage's match against Notts County today is postponed."
ABANDONED = "Stevenage's match against Notts County today was abandoned."


def _events(before, match, lead=15, followed=("285",), reported=None):
    """What events says as (kind, message) pairs, with the record to keep. The lead is in minutes, as it is said."""
    said, record = events(before, match, NOW, lead * 60, set(followed), reported)
    return [(event.kind, event.message) for event in said], record


def test_starting_is_said_once_with_the_minutes_left():
    said, record = _events(None, _match(minutes=15))
    assert said == [("starting", "Stevenage play Notts County in 15 minutes.")]
    assert _events(record, _match(minutes=14))[0] == []


def test_starting_first_seen_late_says_what_is_left():
    assert _events(None, _match(minutes=4.5))[0] == [("starting", "Stevenage play Notts County in 5 minutes.")]
    assert _events(None, _match(minutes=0.5))[0] == [("starting", "Stevenage play Notts County in 1 minute.")]


def test_nothing_is_said_too_early_or_for_a_match_which_is_delayed():
    assert _events(None, _match(minutes=16))[0] == []
    assert _events(None, _match(minutes=10, clock="Delayed"))[0] == []


def test_starting_isnt_said_for_a_match_whose_kickoff_has_passed():
    assert _events(None, _match(minutes=-1))[0] == []
    assert _events(None, _match(minutes=0))[0] == []


def test_starting_is_said_even_after_a_gap_in_looking():
    _, seen = _events(None, _match(minutes=40))
    assert _events({**seen, "at": NOW - 3600}, _match(minutes=10))[0] == [
        ("starting", "Stevenage play Notts County in 10 minutes.")]


def test_the_followed_team_is_named_first():
    assert _events(None, _match(minutes=15), followed=("340",))[0] == [("starting", "Notts County play Stevenage in 15 minutes.")]
    assert _events(None, _match(minutes=15), followed=("340", "285"))[0] == [("starting", "Notts County play Stevenage in 15 minutes.")]


def test_goals():
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    said, seen = _events(seen, _match("in", "first_half", 0, 1))
    assert said == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]
    said, seen = _events(seen, _match("in", "first_half", 1, 1))
    assert said == [("goals", "Goal for Notts County. Notts County 1, Stevenage 1.")]
    said, seen = _events(seen, _match("in", "first_half", 2, 2))
    assert said == [("goals", "Goals for both sides. Notts County 2, Stevenage 2.")]
    # A score which goes down may be an old copy, so it is said only when a reading two minutes later still shows it.
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    assert said == []
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_2)
    assert said == []
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_3)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]


def test_a_goal_in_a_bbc_match_is_announced():
    # A match from BBC Sport, as Nova reads it: its own ids and league, with the followed team by its ESPN id.
    bbc = dict(id="bbc:abc", league="National League North", home="Worksop Town", home_id="bbc:worksop",
               away="South Shields", away_id="18312")
    _, seen = _events(None, _match("in", "first_half", 0, 0, **bbc), followed=("18312",))
    said, seen = _events(seen, _match("in", "first_half", 0, 1, **bbc), followed=("18312",))
    assert said == [("goals", "Goal for South Shields. Worksop Town 0, South Shields 1.")]
    # A BBC label nobody has seen leaves the phase out: goals are still said, with or without one before it.
    said, _ = _events(seen, _match("in", None, 1, 1, **bbc), followed=("18312",))
    assert said == [("goals", "Goal for Worksop Town. Worksop Town 1, South Shields 1.")]
    _, seen = _events(None, _match("in", None, 0, 0, **bbc), followed=("18312",))
    said, _ = _events(seen, _match("in", None, 0, 1, **bbc), followed=("18312",))
    assert said == [("goals", "Goal for South Shields. Worksop Town 0, South Shields 1.")]


def test_a_goal_in_the_same_look_as_one_ruled_out_is_said_as_the_goal():
    _, seen = _events(None, _match("in", "second_half", 1, 0))
    assert _events(seen, _match("in", "second_half", 0, 1))[0] == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]


def test_half_time_and_the_second_half():
    _, seen = _events(None, _match("in", "first_half", 0, 1))
    said, seen = _events(seen, _match("in", "half_time", 0, 1))
    assert said == [("half_time", "Half time. Notts County 0, Stevenage 1.")]
    said, seen = _events(seen, _match("in", "second_half", 0, 1))
    assert said == [("second_half", "The second half has started. Notts County 0, Stevenage 1.")]
    assert _events(seen, _match("in", "second_half", 0, 1))[0] == []


def test_a_missed_half_time_still_gets_the_second_half():
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    assert _events(seen, _match("in", "second_half", 0, 0))[0] == [
        ("second_half", "The second half has started. Notts County 0, Stevenage 0.")]


def test_full_time():
    _, seen = _events(None, _match("in", "second_half", 1, 2))
    assert _events(seen, _match("post", "full_time", 1, 2, winner="away"))[0] == [("full_time", "Full time. Notts County 1, Stevenage 2.")]
    assert _events(seen, _match("post", "full_time", 1, 2, winner="away", extra_time=True))[0] == [
        ("full_time", "Full time, after extra time. Notts County 1, Stevenage 2.")]
    assert _events(seen, _match("post", "full_time", 2, 2, winner="away", shootout=(3, 4)))[0] == [
        ("goals", "Goal for Notts County. Notts County 2, Stevenage 2."),
        ("full_time", "Full time. Notts County 2, Stevenage 2. Stevenage won on penalties, 4 to 3.")]


def test_a_shootout_is_won_by_the_side_home_assistant_names_with_its_own_score_first():
    _, seen = _events(None, _match("in", "penalties", 1, 1))
    assert _events(seen, _match("post", "full_time", 1, 1, winner="home", shootout=(5, 4), extra_time=True))[0] == [
        ("full_time", "Full time, after extra time. Notts County 1, Stevenage 1. Notts County won on penalties, 5 to 4.")]
    assert _events(seen, _match("post", "full_time", 1, 1, shootout=(5, 4)))[0] == [
        ("full_time", "Full time. Notts County 1, Stevenage 1. The penalty shootout finished Notts County 5, Stevenage 4.")]


def test_no_announcement_has_a_score_as_digits_joined_by_a_dash():
    # It is read out as "dash", so a shoot-out is said in words, whichever side won it and whether or not it followed extra time.
    _, seen = _events(None, _match("in", "penalties", 2, 2))
    said = []
    for winner, shootout in (("home", (5, 4)), ("away", (4, 5)), (None, (5, 4))):
        for extra_time in (False, True):
            full_time = _match("post", "full_time", 2, 2, winner=winner, shootout=shootout, extra_time=extra_time)
            said += [message for _, message in _events(seen, full_time)[0]]
    assert len(said) == 6 and said[0] == "Full time. Notts County 2, Stevenage 2. Notts County won on penalties, 5 to 4."
    # The rest are said too: starting, a goal for either side and for both, half time and the second half.
    for kind, before, after in (
            ("starting", None, _match(minutes=10)),
            ("goals", _match("in", "first_half", 1, 1), _match("in", "first_half", 2, 1)),
            ("goals", _match("in", "first_half", 1, 1), _match("in", "first_half", 1, 2)),
            ("goals", _match("in", "first_half", 1, 1), _match("in", "first_half", 2, 2)),
            ("half_time", _match("in", "first_half", 2, 1), _match("in", "half_time", 2, 1)),
            ("second_half", _match("in", "half_time", 2, 1), _match("in", "second_half", 2, 1))):
        _, record = _events(None, before) if before else (None, None)
        sentences = _events(record, after)[0]
        assert [sentence[0] for sentence in sentences] == [kind]
        said += [message for _, message in sentences]
    assert len(said) == 12
    assert not [words for words in said if re.search(r"\d\s*[-\u2010-\u2015\u2212]\s*\d", words)]


def test_full_time_is_said_once():
    _, seen = _events(None, _match("in", "second_half", 1, 2))
    _, seen = _events(seen, _match("post", "full_time", 1, 2, winner="away"))
    assert _events(seen, _match("post", "full_time", 1, 2, winner="away"))[0] == []
    # Even if the score is corrected afterwards: it is over, and the next look is of a match which was.
    assert _events(seen, _match("post", "full_time", 1, 3, winner="away"))[0] == []


def test_a_match_first_seen_in_play_is_taken_as_it_stands():
    said, seen = _events(None, _match("in", "second_half", 2, 1))
    assert said == []
    assert _events(seen, _match("in", "second_half", 2, 2))[0] == [("goals", "Goal for Stevenage. Notts County 2, Stevenage 2.")]


def test_nothing_is_made_up_for_after_a_gap():
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    said, seen = _events({**seen, "at": NOW - 301}, _match("post", "full_time", 0, 2, winner="away"))
    assert said == [] and seen["state"] == "post" and seen["away"] == 2


def test_a_look_exactly_the_gap_after_the_last_still_compares():
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    said, _ = _events({**seen, "at": NOW - GAP}, _match("in", "first_half", 0, 1))
    assert said == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]


def test_a_goal_straight_after_the_warning():
    _, seen = _events(None, _match(minutes=1))
    assert _events(seen, _match("in", "first_half", 0, 1))[0] == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]
    assert _events(seen, _match("in", "first_half", 0, 0))[0] == []


def test_a_match_called_off_is_never_full_time(london):
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    # An off phase in play is held, as a lower score is, until a reading two minutes on still shows it.
    said, seen = _events(seen, _match("post", "off", 0, 0, clock="Abandoned"), reported=READING_1)
    assert said == []
    said, seen = _events(seen, _match("post", "off", 0, 0, clock="Abandoned"), reported=READING_3)
    assert said == [("starting", ABANDONED)]
    assert _events(seen, _match("post", "off", 0, 0, clock="Abandoned"), reported=READING_4)[0] == []


def test_no_phase_from_an_older_home_assistant():
    _, seen = _events(None, _match("in", None, 0, 0))
    said, seen = _events(seen, _match("in", None, 0, 1))
    assert said == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]
    assert _events(seen, _match("post", None, 0, 1))[0] == []


def test_a_phase_home_assistant_has_added_since_counts_as_none():
    said, seen = _events(None, _match("in", "stoppage_time", 0, 0))
    assert said == [] and seen["phase"] is None
    assert _events(seen, _match("in", "stoppage_time", 0, 1))[0] == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]
    # Counted as none, a match about to start with one is still about to start.
    assert _events(None, _match(minutes=10, phase="stoppage_time"))[0] == [("starting", "Stevenage play Notts County in 10 minutes.")]


def test_the_record_is_the_match_as_it_is_now():
    _, record = _events(None, _match("in", "second_half", 1, 2, minutes=-60))
    assert record == {"home": 1, "away": 2, "waiting": None, "phase": "second_half", "state": "in", "starting": False,
                      "called_off_for": None, "off_since": None, "at": NOW, "kickoff": NOW - 3600}
    assert _events(None, _match(minutes=10))[1] == {
        "home": None, "away": None, "waiting": None, "phase": None, "state": "pre", "starting": True,
        "called_off_for": None, "off_since": None, "at": NOW, "kickoff": NOW + 600}
    # Said to be off, once, is kept, and the starting warning isn't: it was never said.
    assert _events(None, _match(minutes=10, phase="off", clock="Postponed"))[1] == {
        "home": None, "away": None, "waiting": None, "phase": "off", "state": "pre", "starting": False,
        "called_off_for": NOW + 600, "off_since": None, "at": NOW, "kickoff": NOW + 600}


def test_a_goal_which_flickers_away_and_back_is_said_once():
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    said, seen = _events(seen, _match("in", "first_half", 0, 1))
    assert said == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 1.")]
    # One look at the score as it was is an old copy: not a goal ruled out, and not the goal again when it is back.
    said, seen = _events(seen, _match("in", "first_half", 0, 0), reported=READING_1)
    assert said == []
    assert _events(seen, _match("in", "first_half", 0, 1), reported=READING_2)[0] == []


def test_a_goal_ruled_out_is_said_once_the_lower_score_has_held_for_two_minutes():
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    assert said == []
    # The higher score is kept meanwhile, and the lower one is noted as waiting, with the reading it was first on.
    assert (seen["home"], seen["away"], seen["waiting"]) == (2, 2, {"home": 2, "away": 1, "reported": READING_1})
    # A reading a minute on shows it again and changes nothing: the two minutes are counted from the first reading.
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_2)
    assert said == [] and (seen["home"], seen["away"], seen["waiting"]) == (2, 2, {"home": 2, "away": 1, "reported": READING_1})
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_3)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]
    assert (seen["home"], seen["away"], seen["waiting"]) == (2, 1, None)
    assert _events(seen, _match("in", "first_half", 2, 1), reported=READING_4)[0] == []


def test_a_goal_is_ruled_out_at_two_minutes_after_the_first_reading_which_showed_it_and_not_before():
    # Review of round five: a lower score seen at 0 s, again at 60 s, again at 125 s is a goal ruled out at 125 s only.
    first = NOW - 1000
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first)
    assert said == []
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 60)
    assert said == [] and seen["waiting"] == {"home": 2, "away": 1, "reported": first}
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 125)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]
    assert RULED_OUT_AFTER == 110


# Home Assistant's last_reported drifts a few seconds round each minute, so the second reading is about 60 s after the
# first and never near 110, while the third is about 120 s after it and always past it: a reading 62 s on is not enough
# and one 118 s on is, though neither is exactly two minutes.
@pytest.mark.parametrize("later, said", [
    (62, False), (RULED_OUT_AFTER - 1, False), (RULED_OUT_AFTER - 0.001, False), (RULED_OUT_AFTER, True), (118, True),
    (RULED_OUT_AFTER + 1, True), (RULED_OUT_AFTER * 5, True),
])
def test_about_two_minutes_is_what_confirms_a_lower_score(later, said):
    first = NOW - 2000
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first)
    goals, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + later)
    assert goals == ([("goals", "Goal ruled out. Notts County 2, Stevenage 1.")] if said else [])
    assert (seen["waiting"] is None) == said


def test_a_third_reading_a_little_under_two_minutes_on_says_it_and_a_second_a_little_over_a_minute_does_not():
    # Readings which drifted: the second 62 s after the first and the third 118 s after it, as Home Assistant writes them.
    first = NOW - 1000
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first)
    assert said == []
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 62)
    assert said == [] and seen["waiting"] == {"home": 2, "away": 1, "reported": first}
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 118)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]


def test_the_higher_score_back_in_between_drops_a_lower_one_waiting_and_the_two_minutes_start_again():
    first = NOW - 1000
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first)
    said, seen = _events(seen, _match("in", "first_half", 2, 2), reported=first + 60)
    assert said == [] and seen["waiting"] is None
    # Not a goal ruled out at 125 s, which is after the first reading but is not two minutes of it holding.
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 125)
    assert said == [] and seen["waiting"] == {"home": 2, "away": 1, "reported": first + 125}
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 180)
    assert said == []
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first + 250)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]


def test_a_reading_of_unknown_time_confirms_nothing_whatever_has_passed():
    first = NOW - 1000
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=first)
    said, seen = _events(seen, _match("in", "first_half", 2, 1), reported=None)
    assert said == [] and seen["waiting"] == {"home": 2, "away": 1, "reported": first}
    # The note is still there for a dated reading to confirm, and still about two minutes from the first.
    assert _events(seen, _match("in", "first_half", 2, 1), reported=first + 109)[0] == []
    assert _events(seen, _match("in", "first_half", 2, 1), reported=first + 125)[0] == [
        ("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]


def test_a_lower_score_seen_again_on_the_same_reading_is_not_a_goal_ruled_out():
    # Home Assistant writes the sensor once a minute and Nova looks twice, so the second look is often the same
    # reading - which may be the old copy of the match ESPN gave, and is no confirmation of itself.
    down = _match("in", "first_half", 2, 1)
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    said, seen = _events(seen, down, reported=READING_1)
    assert said == []
    said, record = events(seen, down, NOW + 30, 900, {"285"}, READING_1)
    assert said == [] and record == {**seen, "at": NOW + 30}
    # Only a reading two minutes later, still showing it, says it - and says it once.
    said, record = _events(record, down, reported=READING_2)
    assert said == []
    said, seen = _events(record, down, reported=READING_3)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]
    assert _events(seen, down, reported=READING_3)[0] == []
    assert _events(seen, down, reported=READING_4)[0] == []


def test_a_lower_score_which_is_the_old_score_again_on_a_later_reading_says_nothing_at_all():
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    down = _match("in", "first_half", 2, 1)
    _, seen = _events(seen, down, reported=READING_1)
    said, seen = _events(seen, down, reported=READING_1)
    assert said == []
    # The reading which comes next has the score as it was: neither "ruled out" nor "Goal for Stevenage" again.
    said, seen = _events(seen, _match("in", "first_half", 2, 2), reported=READING_2)
    assert said == [] and seen["waiting"] is None and (seen["home"], seen["away"]) == (2, 2)
    assert _events(seen, _match("in", "first_half", 2, 2), reported=READING_3)[0] == []


def test_a_lower_score_is_never_confirmed_without_a_report_time_to_tell_the_readings_apart():
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    for _ in range(3):
        said, seen = _events(seen, _match("in", "first_half", 2, 1))
        assert said == [] and seen["waiting"] is None and (seen["home"], seen["away"]) == (2, 2)
    # Nor one first seen on a dated reading and then on one which has no date.
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    assert _events(seen, _match("in", "first_half", 2, 1))[0] == []
    # Nor on an earlier reading than the one it was first seen on.
    assert _events(seen, _match("in", "first_half", 2, 1), reported=READING_1 - 30)[0] == []


def test_one_lower_look_and_then_the_old_score_again_says_nothing():
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    said, seen = _events(seen, _match("in", "first_half", 2, 2), reported=READING_2)
    assert said == [] and seen["waiting"] is None
    assert _events(seen, _match("in", "first_half", 2, 2), reported=READING_3)[0] == []


def test_a_lower_score_waiting_is_dropped_when_the_next_look_is_something_else():
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    # Another lower score waits in its turn, and is said only when a reading about two minutes later shows it again.
    said, seen = _events(seen, _match("in", "first_half", 1, 1), reported=READING_2)
    assert said == [] and seen["waiting"] == {"home": 1, "away": 1, "reported": READING_2}
    # A goal is compared with the score kept, not with the one which waited.
    said, seen = _events(seen, _match("in", "first_half", 3, 2), reported=READING_3)
    assert said == [("goals", "Goal for Notts County. Notts County 3, Stevenage 2.")]
    assert seen["waiting"] is None


def _ruled_out_just_before_full_time():
    """A lower score noted at 89 minutes, on the first reading which showed it: the record before the full-time reading."""
    _, seen = _events(None, _match("in", "second_half", 2, 2))
    said, seen = _events(seen, _match("in", "second_half", 2, 1), reported=READING_1)
    assert said == [] and seen["waiting"] == {"home": 2, "away": 1, "reported": READING_1}
    return seen


def test_the_full_time_reading_confirms_a_lower_score_waiting_and_says_it_once_before_full_time():
    # Decision 4 of 0021: the lower score was noted at 89 minutes, and the next reading, a minute on, is the full-time
    # one, which is never an old copy of the match in play - it confirms the score, as nothing is looked at after it.
    seen = _ruled_out_just_before_full_time()
    full_time = _match("post", "full_time", 2, 1, winner="home")
    said, seen = _events(seen, full_time, reported=READING_2)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1."),
                    ("full_time", "Full time. Notts County 2, Stevenage 1.")]
    assert (seen["home"], seen["away"], seen["waiting"], seen["state"]) == (2, 1, None, "post")
    # Said once: the looks after it are of a match which was over, and the same reading seen again is nothing new.
    assert _events(seen, full_time, reported=READING_2)[0] == []
    assert _events(seen, full_time, reported=READING_3)[0] == []


def test_the_full_time_reading_confirms_a_lower_score_waiting_after_extra_time_as_well():
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("post", "full_time", 2, 1, winner="home", extra_time=True), reported=READING_2)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1."),
                    ("full_time", "Full time, after extra time. Notts County 2, Stevenage 1.")]


def test_a_full_time_reading_two_minutes_on_says_goal_ruled_out_once_not_twice():
    # The usual confirmation (110 seconds or more) and the full-time one are the same reading here: one line, before full time.
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("post", "full_time", 2, 1, winner="home"), reported=READING_1 + RULED_OUT_AFTER)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1."),
                    ("full_time", "Full time. Notts County 2, Stevenage 1.")]


def test_the_full_time_reading_showing_the_higher_score_again_says_no_goal_ruled_out():
    # The lower score was an old copy: full time is said with the score it was, and the note is dropped.
    seen = _ruled_out_just_before_full_time()
    said, seen = _events(seen, _match("post", "full_time", 2, 2, winner=None), reported=READING_2)
    assert said == [("full_time", "Full time. Notts County 2, Stevenage 2.")]
    assert (seen["home"], seen["away"], seen["waiting"]) == (2, 2, None)


def test_a_full_time_reading_showing_another_lower_score_is_not_the_one_waiting():
    seen = _ruled_out_just_before_full_time()
    said, seen = _events(seen, _match("post", "full_time", 1, 1, winner=None), reported=READING_2)
    assert said == [("full_time", "Full time. Notts County 1, Stevenage 1.")]


def test_a_lower_score_waiting_is_not_confirmed_by_a_full_time_reading_of_unknown_time():
    # Without when it was written it can't be told from the reading which first showed the lower score.
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("post", "full_time", 2, 1, winner="home"), reported=None)
    assert said == [("full_time", "Full time. Notts County 2, Stevenage 1.")]


@pytest.mark.parametrize("later", [0, -30])
def test_a_full_time_reading_no_later_than_the_one_which_showed_the_lower_score_confirms_nothing(later):
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("post", "full_time", 2, 1, winner="home"), reported=READING_1 + later)
    assert said == [("full_time", "Full time. Notts County 2, Stevenage 1.")]


def test_a_lower_score_first_seen_on_the_full_time_reading_is_not_said_as_ruled_out():
    # Nothing was waiting, so nothing is confirmed: the comparison stops at full time, as it always did.
    _, seen = _events(None, _match("in", "second_half", 2, 2))
    said, _ = _events(seen, _match("post", "full_time", 2, 1, winner="home"), reported=READING_2)
    assert said == [("full_time", "Full time. Notts County 2, Stevenage 1.")]


def test_a_lower_score_waiting_is_not_confirmed_by_a_reading_which_is_not_the_end_of_the_match():
    # Half time is no full time: only the two minutes confirm a score before it, as ever.
    _, seen = _events(None, _match("in", "first_half", 2, 2))
    _, seen = _events(seen, _match("in", "first_half", 2, 1), reported=READING_1)
    said, seen = _events(seen, _match("in", "half_time", 2, 1), reported=READING_2)
    assert said == [("half_time", "Half time. Notts County 2, Stevenage 1.")]
    assert seen["waiting"] == {"home": 2, "away": 1, "reported": READING_1}


def test_an_over_match_with_no_known_phase_confirms_a_lower_score_waiting_too():
    # It is the match being over, not its phase, which makes a reading no old copy of the match in play.
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("post", None, 2, 1, winner="home"), reported=READING_2)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1.")]


def test_a_reading_at_full_time_confirms_a_lower_score_waiting_whatever_state_it_says():
    # "Full time." is said by the phase alone, so a goal ruled out has to be said before it whichever state came with it.
    seen = _ruled_out_just_before_full_time()
    said, _ = _events(seen, _match("in", "full_time", 2, 1), reported=READING_2)
    assert said == [("goals", "Goal ruled out. Notts County 2, Stevenage 1."),
                    ("full_time", "Full time. Notts County 2, Stevenage 1.")]


def test_an_older_pre_look_in_the_middle_of_a_match_is_an_old_copy():
    _, seen = _events(None, _match("in", "first_half", 1, 0))
    # Scores not given and, once, a kick-off in ten minutes: neither "Goal ruled out" nor "starting".
    for old_copy in (_match(), _match(minutes=10)):
        said, seen = _events(seen, old_copy)
        assert said == [] and seen["state"] == "in" and (seen["home"], seen["away"]) == (1, 0)
    assert _events(seen, _match("in", "first_half", 1, 0))[0] == []
    assert _events(seen, _match("in", "first_half", 2, 0))[0] == [("goals", "Goal for Notts County. Notts County 2, Stevenage 0.")]


def test_a_look_without_the_scores_the_record_has_is_an_old_copy():
    _, seen = _events(None, _match("in", "second_half", 1, 2))
    assert _events(seen, _match("in", "second_half"))[0] == []
    assert _events(seen, _match("in", "second_half", 1, None))[0] == []


def test_an_old_copy_changes_nothing_in_the_record_but_when_it_was_made():
    _, seen = _events(None, _match("in", "second_half", 1, 2, minutes=-60))
    old_copy = _match("in", "first_half", 0, 0, minutes=-60)
    said, record = events(seen, old_copy, NOW + 30, 900, {"285"})
    assert said == [] and record == {**seen, "at": NOW + 30}


def test_after_a_gap_an_older_look_is_the_match_as_it_is_not_an_old_copy():
    _, seen = _events(None, _match("in", "second_half", 1, 2))
    said, seen = _events({**seen, "at": NOW - 301}, _match())
    assert said == [] and seen["state"] == "pre" and seen["home"] is None


def test_a_phase_which_flickers_is_said_once():
    _, seen = _events(None, _match("in", "second_half", 0, 1))
    said, seen = _events(seen, _match("in", "half_time", 0, 1))
    assert said == [] and seen["phase"] == "second_half"
    assert _events(seen, _match("in", "second_half", 0, 1))[0] == []

    _, seen = _events(None, _match("in", "first_half", 0, 1))
    said, seen = _events(seen, _match("in", "half_time", 0, 1))
    assert said == [("half_time", "Half time. Notts County 0, Stevenage 1.")]
    said, seen = _events(seen, _match("in", "first_half", 0, 1))
    assert said == []
    assert _events(seen, _match("in", "half_time", 0, 1))[0] == []


def test_a_look_with_no_phase_known_never_takes_the_phase_away():
    _, seen = _events(None, _match("in", "second_half", 0, 1))
    # The state and the scores move on as usual; the phase stays.
    said, seen = _events(seen, _match("in", "stoppage_time", 0, 2))
    assert said == [("goals", "Goal for Stevenage. Notts County 0, Stevenage 2.")]
    assert seen["phase"] == "second_half" and seen["away"] == 2
    assert _events(seen, _match("in", "second_half", 0, 2))[0] == []
    said, seen = _events(seen, _match("in", None, 0, 2))
    assert said == [] and seen["phase"] == "second_half"
    assert _events(seen, _match("in", "second_half", 0, 2))[0] == []


def test_a_full_time_which_flickers_is_said_once():
    _, seen = _events(None, _match("in", "second_half", 1, 2))
    said, seen = _events(seen, _match("post", "full_time", 1, 2, winner="away"))
    assert said == [("full_time", "Full time. Notts County 1, Stevenage 2.")]
    said, seen = _events(seen, _match("in", "second_half", 1, 2))
    assert said == [] and seen["state"] == "post" and seen["phase"] == "full_time"
    assert _events(seen, _match("post", "full_time", 1, 2, winner="away"))[0] == []


def test_a_match_which_is_off_says_nothing_of_goals_whatever_its_score_does(london):
    _, seen = _events(None, _match("in", "first_half", 1, 0))
    _, seen = _events(seen, _match("post", "off", 0, 0), reported=READING_1)
    said, off = _events(seen, _match("post", "off", 0, 0), reported=READING_3)
    # Only that it is off: no goal ruled out, no full time.
    assert said == [("starting", "Stevenage's match against Notts County today is off.")]
    assert (off["state"], off["phase"], off["home"], off["away"]) == ("post", "off", 0, 0)
    assert _events(off, _match("post", "off", 2, 0))[0] == []
    # Scores Home Assistant can no longer read arrive as none, which isn't 0-0.
    assert _events(off, _match("post", "off"))[0] == []


def test_a_match_which_comes_back_from_being_off_is_taken_as_it_stands():
    _, seen = _events(None, _match("in", "first_half", 1, 0))
    _, seen = _events(seen, _match("post", "off", 1, 0), reported=READING_1)
    _, seen = _events(seen, _match("post", "off", 1, 0), reported=READING_3)
    said, seen = _events(seen, _match("in", "first_half", 1, 0), reported=READING_4)
    assert said == [] and seen["state"] == "in"
    assert _events(seen, _match("in", "first_half", 1, 1))[0] == [("goals", "Goal for Stevenage. Notts County 1, Stevenage 1.")]


def test_a_match_which_is_off_in_play_and_then_back_is_taken_as_it_stands(london):
    # Off and still "in", with no scores: the goal is not 0-0 to 1-0 when the match is back, whatever its state was.
    _, seen = _events(None, _match("in", "first_half", 1, 0))
    said, seen = _events(seen, _match("in", "off"), reported=READING_1)
    assert said == []
    said, seen = _events(seen, _match("in", "off"), reported=READING_3)
    assert said == [("starting", "Stevenage's match against Notts County today is off.")] and seen["phase"] == "off"
    said, seen = _events(seen, _match("in", "first_half", 1, 0), reported=READING_4)
    assert said == [] and (seen["home"], seen["away"], seen["phase"]) == (1, 0, "first_half")
    assert _events(seen, _match("in", "first_half", 1, 1))[0] == [("goals", "Goal for Stevenage. Notts County 1, Stevenage 1.")]


def _off(minutes, clock="Postponed", state="pre", **more):
    """Notts County v Stevenage, called off, kicking off minutes from NOW (two hours ago if not given)."""
    return _match(state, "off", minutes=minutes, clock=clock, **more)


def test_a_match_which_is_off_is_said_once_at_the_warning_time(london):
    # Not before the time the warning would have come, however long it has been off.
    said, seen = _events(None, _off(16))
    assert said == [] and seen["called_off_for"] is None
    said, seen = _events(seen, _off(15))
    assert said == [("starting", POSTPONED)] and seen["called_off_for"] is not None
    # Nor again at any look after, however near or far past kick-off.
    for minutes in (14, 1, 0, -1, -60):
        said, seen = _events(seen, _off(minutes))
        assert said == [], minutes


def test_a_match_which_is_off_is_said_at_the_warning_time_of_the_setting(london):
    assert _events(None, _off(30), lead=30)[0] == [("starting", POSTPONED)]
    assert _events(None, _off(31), lead=30)[0] == []


def test_a_match_which_is_off_is_said_when_first_seen_after_the_warning_time(london):
    # Like the warning, said whether first seen 15 minutes away or 4.
    assert _events(None, _off(4.5))[0] == [("starting", POSTPONED)]
    # And after a gap in looking, with a record from long before.
    _, seen = _events(None, _off(40))
    assert _events({**seen, "at": NOW - 3600}, _off(10))[0] == [("starting", POSTPONED)]


def test_a_match_which_is_off_is_said_as_tonight_in_the_evening(london):
    # 19:00 on the day of NOW, for a kick-off at 19:15.
    said, _ = events(None, _off(11 * 60 + 15), NOW + 11 * 3600, 900, {"285"})
    assert [(event.kind, event.message) for event in said] == [
        ("starting", "Stevenage's match against Notts County tonight is postponed.")]


def test_a_match_which_is_off_names_the_followed_team_first(london):
    away = _off(10, home="Worksop Town", home_id="bbc:worksop", away="South Shields", away_id="18312")
    # A name ending in s takes the apostrophe alone.
    assert _events(None, away, followed=("18312",))[0] == [
        ("starting", "South Shields' match against Worksop Town today is postponed.")]
    assert _events(None, _off(10), followed=("340",))[0] == [("starting", "Notts County's match against Stevenage today is postponed.")]
    assert _events(None, _off(10), followed=("340", "285"))[0] == [
        ("starting", "Notts County's match against Stevenage today is postponed.")]


@pytest.mark.parametrize("clock, said", [
    ("Postponed", "is postponed"), ("Cancelled", "is cancelled"), ("Canceled", "is cancelled"), ("Abandoned", "was abandoned"),
    ("Suspended", "is off"), ("", "is off")])
def test_each_word_for_a_match_which_is_off_is_said_in_plain_words(clock, said, london):
    message = _events(None, _off(10, clock=clock))[0][0][1]
    assert message == f"Stevenage's match against Notts County today {said}."
    assert not re.search(r"\d\s*[-\u2010-\u2015\u2212]\s*\d", message)


@pytest.mark.parametrize("state", ["pre", "post"])
def test_a_match_found_off_after_kickoff_is_said_once_when_first_seen_if_it_is_still_today(london, state):
    said, seen = _events(None, _off(-30, state=state))
    assert said == [("starting", POSTPONED)]
    assert _events(seen, _off(-29, state=state))[0] == []
    # One whose kick-off was yesterday (10 hours before NOW is 22:00 the evening before) is no news today.
    said, seen = _events(None, _off(-600, state=state))
    assert said == [] and seen["called_off_for"] is None


def test_a_match_called_off_is_never_a_warning_a_kickoff_or_anything_else(london):
    said, seen, everything = [], None, []
    # Looks from an hour before kick-off to an hour after, as a match found off is looked at all the while.
    for minutes in (60, 30, 16, 15, 14, 10, 1, 0, -1, -30, -60):
        said, seen = _events(seen, _off(minutes))
        everything += said
    assert everything == [("starting", POSTPONED)]
    assert not any(" in " in message or "play" in message for _, message in everything)


def test_a_match_which_is_off_in_play_is_said_once_as_abandoned_and_never_as_full_time(london):
    _, seen = _events(None, _match("in", "second_half", 1, 0))
    said, seen = _events(seen, _match("in", "off", 1, 0, clock="Abandoned"), reported=READING_1)
    assert said == []
    said, seen = _events(seen, _match("in", "off", 1, 0, clock="Abandoned"), reported=READING_3)
    assert said == [("starting", ABANDONED)]
    # Whatever the match goes on to say: over, with or without a phase, its score going down or up.
    for after in (_match("post", "off", 1, 0, clock="Abandoned"), _match("post", "full_time", 1, 0, winner="home"),
                  _match("post", "off", 0, 0, clock="Abandoned"), _match("in", "off", 2, 0, clock="Abandoned")):
        said, seen = _events(seen, after, reported=READING_4)
        assert said == [], after


def test_a_match_first_seen_abandoned_in_play_is_said_once(london):
    said, seen = _events(None, _match("in", "off", 1, 0, clock="Abandoned"), reported=READING_1)
    assert said == [] and seen["off_since"] == READING_1
    said, seen = _events(seen, _match("in", "off", 1, 0, clock="Abandoned"), reported=READING_3)
    assert said == [("starting", ABANDONED)]
    assert _events(seen, _match("post", "off", 1, 0, clock="Abandoned"), reported=READING_4)[0] == []


def test_a_match_which_goes_off_comes_back_and_goes_off_again_is_said_once(london):
    _, seen = _events(None, _match("in", "first_half", 0, 0))
    _, seen = _events(seen, _off(-120, state="in"), reported=READING_1)
    said, seen = _events(seen, _off(-120, state="in"), reported=READING_3)
    assert said == [("starting", POSTPONED)]
    assert _events(seen, _match("in", "first_half", 0, 0), reported=READING_4)[0] == []
    # Off again, however long it holds: not said twice.
    assert _events(seen, _off(-120, state="in"), reported=READING_1 + 240)[0] == []
    assert _events(seen, _off(-120, state="in"), reported=READING_1 + 480)[0] == []


def test_a_match_which_is_back_after_being_off_still_gets_its_warning():
    # Off a long way before kick-off, which says nothing yet; back on within the lead, it is about to start.
    _, seen = _events(None, _off(60))
    said, seen = _events(seen, _match(minutes=10))
    assert said == [("starting", "Stevenage play Notts County in 10 minutes.")]


def test_a_match_said_off_which_is_seen_to_come_inside_the_lead_again_is_given_no_warning(london):
    # An old copy of the match from ESPN, or a BBC page missing for a run, shows it still to be played.
    said, seen = _events(None, _off(15))
    assert said == [("starting", POSTPONED)]
    assert _events(seen, _match(minutes=14))[0] == []
    assert _events(seen, _match(minutes=14, phase=None, clock=""))[0] == []
    # A match never said to be off, which comes back, still gets its warning (see below).


def test_a_late_postponement_after_the_warning_is_said_once(london):
    said, seen = _events(None, _match(minutes=15))
    assert said == [("starting", "Stevenage play Notts County in 15 minutes.")]
    said, seen = _events(seen, _off(10))
    assert said == [("starting", POSTPONED)]
    for minutes in (9, 5, 0, -30):
        assert _events(seen, _off(minutes))[0] == [], minutes


def test_a_match_moved_to_another_day_and_called_off_again_is_said_again(london):
    said, seen = _events(None, _off(10))
    assert said == [("starting", POSTPONED)]
    today = seen["called_off_for"]
    # The same match, its kick-off now tomorrow, is still off: nothing until its time comes. What it was said off for stays.
    said, seen = _events(seen, _off(24 * 60 + 10))
    assert said == [] and seen["called_off_for"] == today
    said, seen = events(seen, _off(24 * 60 + 10), NOW + 86400, 900, {"285"})
    assert [(event.kind, event.message) for event in said] == [("starting", POSTPONED)]
    assert seen["called_off_for"] == NOW + 86400 + 600
    # Moved to a later hour of the same day, it is the same call: not said again.
    _, seen = _events(None, _off(10))
    assert _events(seen, _off(10 * 60))[0] == []
    assert _events(seen, _off(10 * 60))[1]["called_off_for"] == today


def test_a_flicker_of_the_old_day_after_a_move_is_neither_said_again_nor_warned_of(london):
    _, seen = _events(None, _off(10))
    today = seen["called_off_for"]
    _, moved = _events(seen, _off(24 * 60 + 10))
    assert moved["kickoff"] == NOW + 86400 + 600 and moved["called_off_for"] == today
    # An old copy of the match, with its old kick-off and still off, is the call already said.
    said, after = _events(moved, _off(10))
    assert said == [] and after["called_off_for"] == today
    # One which shows it still to be played, inside the lead, is no warning of a match which was called off.
    assert _events(moved, _match(minutes=10))[0] == []
    # And the day it was moved to has its call said once, whichever look came last.
    said, seen = events(after, _off(24 * 60 + 10), NOW + 86400, 900, {"285"})
    assert [(event.kind, event.message) for event in said] == [("starting", POSTPONED)]
    assert events(seen, _off(24 * 60 + 10), NOW + 86400 + 30, 900, {"285"})[0] == []


def test_a_hold_which_starts_on_a_record_older_than_the_gap_lasts_two_minutes_not_one_look(london):
    _, seen = _events(None, _match("in", "second_half", 1, 0))
    off = _match("post", "off", 1, 0, clock="Abandoned")
    # The record is too old to compare with, so the look is taken as it stands, with the note of the first reading.
    said, seen = _events({**seen, "at": NOW - GAP - 1}, off, reported=READING_1)
    assert said == [] and seen["off_since"] == READING_1
    # The next looks are on a record which is "post" and off, and still don't say it: one reading, then the next.
    for reading in (READING_1, READING_2):
        said, seen = _events(seen, off, reported=reading)
        assert said == [] and seen["off_since"] == READING_1
    said, seen = _events(seen, off, reported=READING_3)
    assert said == [("starting", ABANDONED)] and seen["off_since"] is None
    assert _events(seen, off, reported=READING_4)[0] == []


def test_an_off_phase_in_play_on_one_reading_is_not_said_and_changes_nothing(london):
    _, seen = _events(None, _match("in", "second_half", 1, 0), reported=READING_1 - 60)
    said, seen = _events(seen, _match("in", "off", 1, 0, clock="Abandoned"), reported=READING_1)
    assert said == [] and seen["called_off_for"] is None and seen["off_since"] == READING_1
    # The record is the match as it was, so that what it shows next is compared with that: a goal is still a goal.
    assert (seen["phase"], seen["state"], seen["home"], seen["away"]) == ("second_half", "in", 1, 0)
    said, seen = _events(seen, _match("in", "second_half", 1, 1), reported=READING_2)
    assert said == [("goals", "Goal for Stevenage. Notts County 1, Stevenage 1.")] and seen["off_since"] is None
    # And a later off is held from its own first reading, not the flicker's.
    said, seen = _events(seen, _match("in", "off", 1, 1, clock="Abandoned"), reported=READING_4)
    assert said == [] and seen["off_since"] == READING_4


def test_an_off_phase_in_play_is_said_once_a_reading_two_minutes_on_still_shows_it(london):
    _, seen = _events(None, _match("in", "second_half", 1, 0))
    off = _match("in", "off", 1, 0, clock="Abandoned")
    for reading in (READING_1, READING_2, READING_1):
        said, seen = _events(seen, off, reported=reading)
        assert said == [] and seen["off_since"] == READING_1
    said, seen = _events(seen, off, reported=READING_3)
    assert said == [("starting", ABANDONED)] and seen["called_off_for"] is not None and seen["off_since"] is None
    assert _events(seen, off, reported=READING_4)[0] == []


def test_an_off_phase_in_play_with_no_reading_time_is_never_said_as_a_lower_score_isnt(london):
    _, seen = _events(None, _match("in", "second_half", 1, 0))
    for _ in range(3):
        said, seen = _events(seen, _match("in", "off", 1, 0, clock="Abandoned"), reported=None)
        assert said == [] and seen["off_since"] is None


def test_a_match_off_before_it_starts_is_not_held_as_one_in_play_is(london):
    # Postponed for hours: said at the warning time, on the first reading which shows it so.
    assert _events(None, _off(10), reported=READING_1)[0] == [("starting", POSTPONED)]
    _, seen = _events(None, _off(60), reported=READING_1)
    assert _events(seen, _off(10), reported=READING_2)[0] == [("starting", POSTPONED)]
    assert _events(None, _off(-30, state="post"), reported=READING_1)[0] == [("starting", POSTPONED)]


def test_a_match_of_the_evening_before_isnt_said_just_after_midnight_in_summer(london):
    # 19:45 on Saturday 13 June, British Summer Time, found off at ten past midnight, which is 23:10 UTC the same day.
    kickoff = datetime(2026, 6, 13, 18, 45, tzinfo=timezone.utc)
    after_midnight = datetime(2026, 6, 13, 23, 10, tzinfo=timezone.utc).timestamp()
    before_midnight = datetime(2026, 6, 13, 22, 50, tzinfo=timezone.utc).timestamp()
    match = _match("pre", "off", clock="Postponed", kickoff=kickoff)
    said, seen = events(None, match, after_midnight, 900, {"285"})
    assert said == [] and seen["called_off_for"] is None
    # At ten to midnight it is still the evening of the match: said, as tonight's.
    said, _ = events(None, match, before_midnight, 900, {"285"})
    assert [(event.kind, event.message) for event in said] == [
        ("starting", "Stevenage's match against Notts County tonight is postponed.")]


def test_a_record_from_before_called_off_was_kept_has_none_said(london):
    _, seen = _events(None, _match(minutes=40))
    old = {key: value for key, value in seen.items() if key not in ("called_off_for", "off_since")}
    said, seen = _events(old, _off(10))
    assert said == [("starting", POSTPONED)] and seen["called_off_for"] is not None


def test_a_look_with_no_phase_known_keeps_the_phase_of_a_record_however_old():
    _, seen = _events(None, _match("in", "second_half", 0, 1))
    said, seen = _events({**seen, "at": NOW - GAP - 1}, _match("in", "stoppage_time", 0, 1))
    assert said == [] and seen["phase"] == "second_half"
    # So the second half isn't said to have started when Home Assistant knows the phase again.
    assert _events(seen, _match("in", "second_half", 0, 1))[0] == []


def test_events_works_from_the_time_it_is_given():
    said, _ = events(None, _match(minutes=15), NOW, 900, {"285"})
    assert [event.kind for event in said] == ["starting"]
    # A day earlier by the time given, the same match is a day and 15 minutes away.
    assert events(None, _match(minutes=15), NOW - 86400, 900, {"285"})[0] == []


def test_switches_start_on_and_are_kept(tmp_path):
    choices = FootballChoices(str(tmp_path / "football.json"))
    assert choices.switches("364") == dict.fromkeys(KINDS, True)
    choices.set("364", "Liverpool", "goals", False)
    again = FootballChoices(str(tmp_path / "football.json"))
    assert again.switches("364") == {**dict.fromkeys(KINDS, True), "goals": False}
    assert again.enabled("285", "goals") and not again.enabled("364", "goals")
    with pytest.raises(ValueError):
        again.set("364", "Liverpool", "corners", True)


def test_a_switch_can_be_put_back_on_and_the_team_is_named_in_the_file(tmp_path):
    path = tmp_path / "football.json"
    choices = FootballChoices(str(path))
    choices.set("364", "Liverpool", "goals", False)
    choices.set("364", "Liverpool", "goals", True)
    assert choices.switches("364") == dict.fromkeys(KINDS, True)
    assert json.loads(path.read_text())["teams"]["364"]["name"] == "Liverpool"


def test_an_unknown_kind_is_refused_when_asked_about_too(tmp_path):
    choices = FootballChoices(str(tmp_path / "football.json"))
    with pytest.raises(ValueError):
        choices.enabled("364", "corners")


def test_a_failed_save_of_a_switch_changes_nothing(tmp_path, monkeypatch):
    choices = FootballChoices(str(tmp_path / "football.json"))

    def fail(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(storage, "save_json", fail)
    with pytest.raises(OSError):
        choices.set("364", "Liverpool", "goals", False)
    assert choices.enabled("364", "goals")


def test_a_switch_which_isnt_on_or_off_in_the_file_counts_as_on(tmp_path):
    path = tmp_path / "football.json"
    path.write_text(json.dumps({"teams": {"364": {"name": "Liverpool", "switches": {"goals": "no", "full_time": 0}},
                                          "285": {"switches": "off"}, "340": 7}}))
    choices = FootballChoices(str(path))
    assert all(choices.switches(team) == dict.fromkeys(KINDS, True) for team in ("364", "285", "340"))


def test_what_was_seen_is_kept_and_old_matches_are_dropped(tmp_path, monkeypatch):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    assert choices.seen("1") is None
    _, record = _events(None, _match("in", "first_half", 0, 1))
    choices.remember("1", record)
    assert FootballChoices(path).seen("1") == record
    # The one who looks is handed a copy, so changing it changes nothing kept.
    choices.seen("1")["home"] = 9
    assert choices.seen("1") == record

    choices.forget_before(record["kickoff"])
    assert choices.seen("1") == record
    choices.forget_before(record["kickoff"] + 1)
    assert choices.seen("1") is None
    assert FootballChoices(path).seen("1") is None

    def fail(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(storage, "save_json", fail)
    choices.remember("2", record)
    assert choices.seen("2") == record


def test_a_caller_changing_a_record_it_gave_or_was_given_changes_nothing_kept(tmp_path):
    choices = FootballChoices(str(tmp_path / "football.json"))
    _, record = _events(None, _match("in", "first_half", 2, 2))
    _, record = _events(record, _match("in", "first_half", 2, 1), reported=READING_1)
    waiting = {"home": 2, "away": 1, "reported": READING_1}
    assert record["waiting"] == waiting
    choices.remember("1", record)
    record["waiting"]["home"] = 9
    assert choices.seen("1")["waiting"] == waiting
    choices.seen("1")["waiting"]["away"] = 9
    assert choices.seen("1")["waiting"] == waiting


def _counting_saves(monkeypatch, fail_first=0):
    """Counts the saves of football.json, failing the first fail_first of them; returns the list of paths saved."""
    saved = []
    real = storage.save_json

    def save(path, data, indent=None):
        if len(saved) < fail_first:
            saved.append(None)
            raise OSError("disk full")
        saved.append(path)
        real(path, data, indent)

    monkeypatch.setattr(storage, "save_json", save)
    return saved


def test_a_record_which_differs_only_in_when_it_was_made_isnt_saved(tmp_path, monkeypatch):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    _, first = _events(None, _match("in", "first_half", 0, 1))
    second = {**first, "at": first["at"] + 30}
    saved = _counting_saves(monkeypatch)
    choices.remember("1", first)
    choices.remember("1", second)
    assert len(saved) == 1
    # What is asked for is the newest, and what a restart finds is what was saved.
    assert choices.seen("1") == second
    assert FootballChoices(path).seen("1") == first
    # Nor is one which differs only so from what the file held at the start.
    again = FootballChoices(path)
    again.remember("1", {**first, "at": first["at"] + 60})
    assert len(saved) == 1 and again.seen("1")["at"] == first["at"] + 60


def test_a_record_which_differs_in_anything_else_is_saved(tmp_path, monkeypatch):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    _, first = _events(None, _match("in", "first_half", 0, 0))
    _, goal = _events(first, _match("in", "first_half", 0, 1))
    saved = _counting_saves(monkeypatch)
    choices.remember("1", first)
    choices.remember("1", goal)
    assert len(saved) == 2
    assert FootballChoices(path).seen("1") == goal


def test_a_save_which_failed_is_tried_again_at_the_next_look(tmp_path, monkeypatch):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    _, first = _events(None, _match("in", "first_half", 0, 1))
    second = {**first, "at": first["at"] + 30}
    saved = _counting_saves(monkeypatch, fail_first=1)
    choices.remember("1", first)
    assert choices.seen("1") == first
    choices.remember("1", second)
    assert len(saved) == 2
    assert FootballChoices(path).seen("1") == second


def test_forgetting_a_match_forgets_the_newest_record_of_it_too(tmp_path):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    _, first = _events(None, _match("in", "first_half", 0, 1))
    choices.remember("1", first)
    choices.remember("1", {**first, "at": first["at"] + 30})
    choices.forget_before(first["kickoff"] + 1)
    assert choices.seen("1") is None


def test_forgetting_old_matches_leaves_the_switches(tmp_path):
    path = str(tmp_path / "football.json")
    choices = FootballChoices(path)
    choices.set("364", "Liverpool", "goals", False)
    _, record = _events(None, _match("in", "first_half", 0, 1))
    choices.remember("1", record)
    choices.forget_before(record["kickoff"] + 1)
    assert not FootballChoices(path).enabled("364", "goals")


def test_a_match_record_the_file_holds_wrongly_is_taken_as_never_seen_and_forgotten(tmp_path):
    path = tmp_path / "football.json"
    good = _events(None, _match("in", "first_half", 0, 1))[1]
    path.write_text(json.dumps({"seen": {
        "1": {"state": "in"}, "2": "in", "3": {**good, "home": "0"}, "4": {**good, "state": "live"},
        "6": {**good, "waiting": {"home": "1", "away": 0}}, "5": good}}))
    choices = FootballChoices(str(path))
    assert [choices.seen(match_id) for match_id in "12346"] == [None] * 5
    assert choices.seen("5") == good
    choices.forget_before(good["kickoff"])
    assert list(json.loads(path.read_text())["seen"]) == ["5"]


def test_a_record_with_a_lower_score_waiting_is_kept_and_read_back(tmp_path):
    path = str(tmp_path / "football.json")
    _, record = _events(None, _match("in", "first_half", 2, 2))
    _, record = _events(record, _match("in", "first_half", 2, 1), reported=READING_1)
    assert record["waiting"] == {"home": 2, "away": 1, "reported": READING_1}
    FootballChoices(path).remember("1", record)
    assert FootballChoices(path).seen("1") == record


@pytest.mark.parametrize("waiting", [
    {"home": 2, "away": 1},
    {"home": 2, "away": 1, "reported": "soon"},
    {"home": 2, "away": 1, "reported": None},
    {"home": 2, "away": 1, "reported": True},
    {"home": "2", "away": 1, "reported": READING_1},
    {"home": 2, "reported": READING_1},
], ids=["the old shape, with no reading", "a reading which is text", "no reading", "a reading which is a bool",
        "a score which is text", "no away score"])
def test_a_lower_score_waiting_of_the_wrong_shape_is_taken_as_no_record_and_forgotten(tmp_path, waiting):
    path = tmp_path / "football.json"
    good = _events(None, _match("in", "first_half", 2, 2))[1]
    path.write_text(json.dumps({"seen": {"1": {**good, "waiting": waiting}}}))
    choices = FootballChoices(str(path))
    assert choices.seen("1") is None
    choices.forget_before(good["kickoff"])
    assert json.loads(path.read_text())["seen"] == {}


def _team(team_id, name, now=None, next=(), stale=False):
    """A followed team as Football.read() gives it: asked nothing, and no results."""
    return Team(id=team_id, name=name, asked=None, stale=stale, now=now, next=tuple(next), last=())


def _liverpool(goals=0):
    """Liverpool (364) at home to Arsenal (359), in play: a match of another team than Stevenage's."""
    return _match("in", "first_half", goals, 0, id="402", home="Liverpool", away="Arsenal", home_id="364", away_id="359")


def _unavailable(sentence=CANT_GET, why=None):
    """What Football.read() raises when it can't be got: the sentence to say, and why where there is a reason."""
    error = FootballUnavailable(sentence)
    error.__cause__ = why
    return error


class FakeFootball:
    """Gives read() what a test sets - a reading, or an error to raise - and counts the reads."""

    def __init__(self):
        self.reading = Reading(teams=(), unknown=(), trimmed=False)
        self.reads = 0

    def read(self):
        self.reads += 1
        if isinstance(self.reading, Exception):
            raise self.reading
        return self.reading


class Rig:
    """A watcher with a fake football, and recording fakes for saying, quiet hours and whether the user is out."""

    def __init__(self, tmp_path, quiet=False, at_home=True, can_say=True):
        self.said = []
        self.quiet, self.at_home, self.can_say = quiet, at_home, can_say
        # Called after each announcement is tried, to change things as they change while one is being said.
        self.on_say = None
        self.asked_home = 0
        self.settings = {}
        self.football = FakeFootball()
        self.choices = FootballChoices(str(tmp_path / "football.json"))
        self.watcher = FootballWatcher(
            self.football, self.choices, self._say, lambda: self.quiet, self._home_now, lambda: self.settings)

    def _say(self, message):
        if self.can_say:
            self.said.append(message)
        if self.on_say is not None:
            self.on_say()
        return self.can_say

    def _home_now(self):
        self.asked_home += 1
        return self.at_home

    def look(self, *teams, at=NOW, reported=None):
        """One look at the teams as Home Assistant has them, in a reading written at reported (None: not given)."""
        self.football.reading = Reading(teams=teams, unknown=(), trimmed=False, reported=reported)
        self.watcher.check(at)


GOAL = "Goal for Stevenage. Notts County 0, Stevenage 1."


def _scored(tmp_path, **rig):
    rig = Rig(tmp_path, **rig)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 30)
    return rig


def test_a_goal_is_said(tmp_path):
    assert _scored(tmp_path).said == [GOAL]


def _shields_at_worksop(away_score, phase="first_half"):
    """
    South Shields' match as Home Assistant gives it when it comes from BBC Sport, read as Nova reads it: BBC's id,
    slug and id for the other side, and South Shields' own side with their ESPN id (18312). In play, 0 to away_score.
    """
    return Match.from_home({
        "id": "bbc:abc", "slug": "bbc:national-league-north", "kickoff": datetime.fromtimestamp(NOW - 1800, timezone.utc).isoformat(),
        "state": "in", "phase": phase, "clock": "30'", "home": "Worksop Town", "home_id": "bbc:worksop", "home_score": 0,
        "away": "South Shields", "away_id": "18312", "away_score": away_score, "league": "National League N / S"})


BBC_GOAL = "Goal for South Shields. Worksop Town 0, South Shields 1."


def test_a_goal_in_a_bbc_match_is_said_once(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(0)))
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(1)), at=NOW + 30)
    assert rig.said == [BBC_GOAL]
    # The same score on the next looks is no new goal, and the record is of the match by BBC's id.
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(1)), at=NOW + 60)
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(1)), at=NOW + 90)
    assert rig.said == [BBC_GOAL]
    assert rig.choices.seen("bbc:abc")["away"] == 1


def test_a_goal_in_a_bbc_match_is_not_said_with_goals_off_for_the_team(tmp_path):
    rig = Rig(tmp_path)
    rig.choices.set("18312", "South Shields", "goals", False)
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(0)))
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(1)), at=NOW + 30)
    assert rig.said == []
    # The team's other switches still count: half time is said.
    rig.look(_team("18312", "South Shields", now=_shields_at_worksop(1, "half_time")), at=NOW + 60)
    assert rig.said == ["Half time. Worksop Town 0, South Shields 1."]


def test_not_at_night_and_not_said_in_the_morning(tmp_path):
    rig = _scored(tmp_path, quiet=True)
    rig.quiet = False
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 60)
    assert rig.said == []


def test_not_when_the_user_is_out_but_said_when_home_assistant_cant_say(tmp_path):
    assert _scored(tmp_path, at_home=False).said == []
    assert _scored(tmp_path / "b", at_home=None).said == [GOAL]


def test_a_switch_turned_off(tmp_path):
    rig = Rig(tmp_path)
    rig.choices.set("285", "Stevenage", "goals", False)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 30)
    assert rig.said == []
    rig.look(_team("285", "Stevenage", now=_match("in", "half_time", 0, 1)), at=NOW + 60)
    assert rig.said == ["Half time. Notts County 0, Stevenage 1."]


def test_one_that_cant_be_said_is_dropped(tmp_path):
    rig = _scored(tmp_path, can_say=False)
    assert rig.said == []
    rig.can_say = True
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 60)
    assert rig.said == []
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 2)), at=NOW + 90)
    assert rig.said == ["Goal for Stevenage. Notts County 0, Stevenage 2."]


def _score_of_the_match_at(rig, away_score, at, reported):
    """One look, in which Stevenage (away) have away_score and Notts County one, at NOW + at in a reading written at reported."""
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 1, away_score)), at=NOW + at, reported=reported)


def test_a_goal_ruled_out_is_said_on_a_later_reading_never_on_the_same_one_seen_again(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    saved = _counting_saves(monkeypatch)
    _score_of_the_match_at(rig, 1, 0, READING_1)
    _score_of_the_match_at(rig, 0, 30, READING_2)
    saves = len(saved)
    # Nova looks twice for each time Home Assistant writes the sensor: the second look is the same reading, which
    # may be ESPN's old copy of the match, and it says nothing and is not written.
    _score_of_the_match_at(rig, 0, 60, READING_2)
    assert rig.said == [] and len(saved) == saves
    # A reading a minute later is not enough either, and it is the first reading's two minutes which are counted.
    _score_of_the_match_at(rig, 0, 90, READING_3)
    _score_of_the_match_at(rig, 0, 120, READING_3)
    assert rig.said == []
    _score_of_the_match_at(rig, 0, 150, READING_4)
    assert rig.said == ["Goal ruled out. Notts County 1, Stevenage 0."]
    _score_of_the_match_at(rig, 0, 180, READING_4)
    assert len(rig.said) == 1


def test_a_lower_score_which_is_back_up_before_a_later_reading_confirms_it_says_nothing_at_all(tmp_path):
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, 0, READING_1)
    _score_of_the_match_at(rig, 0, 30, READING_2)
    _score_of_the_match_at(rig, 0, 60, READING_2)
    _score_of_the_match_at(rig, 0, 90, READING_3)
    # The old copy was passed over: when the score is back there is no goal ruled out and no second goal for Stevenage.
    _score_of_the_match_at(rig, 1, 120, READING_4)
    _score_of_the_match_at(rig, 1, 150, NOW + 60)
    assert rig.said == []


def test_a_goal_ruled_out_is_said_at_125_seconds_only(tmp_path):
    # A lower score on readings at 0 s, 60 s, 105 s and 125 s, each seen on one or two looks 30 s apart: said on the
    # fourth reading, which is the sixth look at the lower score, and on no look before it.
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, -30, NOW - 300)
    for step, (at, reading) in enumerate(((0, NOW - 200), (30, NOW - 200), (60, NOW - 140), (90, NOW - 140), (120, NOW - 95))):
        _score_of_the_match_at(rig, 0, at, reading)
        assert rig.said == [], step
    _score_of_the_match_at(rig, 0, 150, NOW - 75)
    assert rig.said == ["Goal ruled out. Notts County 1, Stevenage 0."]


def test_a_restart_in_the_middle_of_the_wait_keeps_counting_from_the_first_reading(tmp_path):
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, 0, READING_1 - 30)
    _score_of_the_match_at(rig, 0, 30, READING_1)
    assert rig.said == []
    # A new watcher on the same file, as after a restart: the lower score is held from READING_1, not from here.
    restarted = Rig(tmp_path)
    _score_of_the_match_at(restarted, 0, 60, READING_2)
    assert restarted.said == []
    _score_of_the_match_at(restarted, 0, 90, READING_3)
    assert restarted.said == ["Goal ruled out. Notts County 1, Stevenage 0."]
    _score_of_the_match_at(restarted, 0, 120, READING_3)
    _score_of_the_match_at(restarted, 0, 150, READING_4)
    assert restarted.said == ["Goal ruled out. Notts County 1, Stevenage 0."] and rig.said == []


def test_a_goal_is_not_ruled_out_on_a_reading_with_no_report_time(tmp_path):
    rig = Rig(tmp_path)
    for step, away_score in enumerate((1, 0, 0, 0)):
        _score_of_the_match_at(rig, away_score, 30 * step, None)
    assert rig.said == []


def test_a_goal_ruled_out_just_before_full_time_is_said_once_and_before_full_time(tmp_path):
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, 0, READING_1)
    # The lower score at 89 minutes waits; the same reading seen again on the next look says nothing.
    _score_of_the_match_at(rig, 0, 30, READING_2)
    _score_of_the_match_at(rig, 0, 60, READING_2)
    assert rig.said == []
    # The reading a minute on is full time, which confirms it where the two minutes have not yet passed.
    full_time = _team("285", "Stevenage", now=_match("post", "full_time", 1, 0, winner="home"))
    rig.look(full_time, at=NOW + 90, reported=READING_3)
    assert rig.said == ["Goal ruled out. Notts County 1, Stevenage 0.", "Full time. Notts County 1, Stevenage 0."]
    rig.look(full_time, at=NOW + 120, reported=READING_3)
    rig.look(full_time, at=NOW + 150, reported=READING_4)
    assert len(rig.said) == 2
    assert (rig.choices.seen("401")["home"], rig.choices.seen("401")["away"], rig.choices.seen("401")["waiting"]) == (1, 0, None)


def test_full_time_with_the_goal_back_says_no_goal_ruled_out(tmp_path):
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, 0, READING_1)
    _score_of_the_match_at(rig, 0, 30, READING_2)
    rig.look(_team("285", "Stevenage", now=_match("post", "full_time", 1, 1)), at=NOW + 60, reported=READING_3)
    assert rig.said == ["Full time. Notts County 1, Stevenage 1."]


def test_full_time_after_a_lower_score_on_a_reading_with_no_report_time_says_nothing_of_it(tmp_path):
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 1, 0, None)
    _score_of_the_match_at(rig, 0, 30, None)
    rig.look(_team("285", "Stevenage", now=_match("post", "full_time", 1, 0, winner="home")), at=NOW + 60, reported=None)
    assert rig.said == ["Full time. Notts County 1, Stevenage 0."]


def test_a_record_of_the_old_shape_in_the_file_is_taken_as_a_match_never_seen(tmp_path):
    # Before the readings were told apart, a lower score waiting was only the two scores.
    old = {"home": 1, "away": 1, "waiting": {"home": 1, "away": 0}, "phase": "first_half", "state": "in",
           "starting": False, "at": NOW - 30, "kickoff": NOW - 7200}
    (tmp_path / "football.json").write_text(json.dumps({"seen": {"401": old}}))
    rig = Rig(tmp_path)
    _score_of_the_match_at(rig, 0, 0, READING_1)
    # Taken as it stands, with nothing said for it, and its lower score only now noted as waiting.
    assert rig.said == []
    assert rig.choices.seen("401")["waiting"] is None and rig.choices.seen("401")["away"] == 0


def _both_follow(tmp_path, off=()):
    """Stevenage and Notts County, who play each other, both followed; the goal is Stevenage's, with goals off for the teams in off."""
    rig = Rig(tmp_path)
    for team_id, name in off:
        rig.choices.set(team_id, name, "goals", False)

    def teams(away_score):
        match = _match("in", "first_half", 0, away_score)
        return _team("285", "Stevenage", now=match), _team("340", "Notts County", now=match)

    rig.look(*teams(0))
    rig.look(*teams(1), at=NOW + 30)
    return rig


def test_two_followed_teams_in_one_match(tmp_path):
    assert _both_follow(tmp_path / "both").said == [GOAL]
    # Said once if either has it on: the first team's switch being off doesn't lose it for the second.
    assert _both_follow(tmp_path / "stevenage", off=[("285", "Stevenage")]).said == [GOAL]
    assert _both_follow(tmp_path / "notts", off=[("340", "Notts County")]).said == [GOAL]
    assert _both_follow(tmp_path / "neither", off=[("285", "Stevenage"), ("340", "Notts County")]).said == []


def test_a_stale_teams_switches_still_count_for_a_match_it_shares(tmp_path):
    rig = Rig(tmp_path)
    rig.choices.set("340", "Notts County", "goals", False)
    nil = _match("in", "first_half", 0, 0)
    rig.look(_team("285", "Stevenage", now=nil), _team("340", "Notts County", now=nil))
    # Stevenage's data is old at the look which shows its goal, and Notts County's isn't: the goal is from Notts
    # County's copy, and is said because Stevenage, who has goals on, is one of the teams in the match.
    rig.look(_team("285", "Stevenage", now=nil, stale=True), _team("340", "Notts County", now=_match("in", "first_half", 0, 1)),
             at=NOW + 30)
    assert rig.said == [GOAL]
    # With goals off for both it is not said, stale or not.
    off = Rig(tmp_path / "off")
    off.choices.set("285", "Stevenage", "goals", False)
    off.choices.set("340", "Notts County", "goals", False)
    off.look(_team("285", "Stevenage", now=nil), _team("340", "Notts County", now=nil))
    off.look(_team("285", "Stevenage", now=nil, stale=True), _team("340", "Notts County", now=_match("in", "first_half", 0, 1)),
             at=NOW + 30)
    assert off.said == []


def test_a_match_is_looked_at_once_however_many_followed_teams_it_is_in(tmp_path, monkeypatch):
    calls = []
    real = football_watch.events

    def counting(before, match, now, lead, followed, reported):
        calls.append((match.id, followed))
        return real(before, match, now, lead, followed, reported)

    monkeypatch.setattr(football_watch, "events", counting)
    rig = Rig(tmp_path)
    match = _match("in", "first_half", 0, 0)
    # Each one's "now"; then one's "now" and the other's "next"; neither is looked at twice.
    rig.look(_team("285", "Stevenage", now=match), _team("340", "Notts County", now=match))
    rig.look(_team("285", "Stevenage", now=match), _team("340", "Notts County", next=(match,)), at=NOW + 30)
    assert calls == [("401", {"285", "340"}), ("401", {"285", "340"})]
    # Said once: the match is the "next" of the one and the "now" of the other.
    goal = _match("in", "first_half", 0, 1)
    rig.look(_team("285", "Stevenage", now=goal), _team("340", "Notts County", next=(goal,)), at=NOW + 60)
    assert rig.said == [GOAL]


def test_every_match_of_every_team_is_looked_at_in_the_same_look(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)), _team("364", "Liverpool", now=_liverpool(0)))
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), _team("364", "Liverpool", now=_liverpool(1)), at=NOW + 30)
    assert rig.said == [GOAL, "Goal for Liverpool. Liverpool 1, Arsenal 0."]


def test_a_team_with_a_match_in_play_and_another_to_come_is_watched_for_both(tmp_path):
    rig = Rig(tmp_path)
    later = _match(minutes=10, id="403")
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0), next=(later, _match(minutes=5, id="404"))))
    # Only the next one, not the one after it.
    assert rig.said == ["Stevenage play Notts County in 10 minutes."]


def test_a_stale_team_is_passed_over_and_the_others_carry_on(tmp_path):
    rig = Rig(tmp_path)

    def stevenage(goals, stale=False):
        return _team("285", "Stevenage", now=_match("in", "first_half", 0, goals), stale=stale)

    rig.look(stevenage(0), _team("364", "Liverpool", now=_liverpool(0)))
    rig.look(stevenage(1, stale=True), _team("364", "Liverpool", now=_liverpool(1)), at=NOW + 30)
    assert rig.said == ["Goal for Liverpool. Liverpool 1, Arsenal 0."]
    # Passed over entirely: its record is as it was, so the goal shown within five minutes of the last good look is said.
    assert rig.choices.seen("401")["at"] == NOW
    rig.look(stevenage(1), _team("364", "Liverpool", now=_liverpool(1)), at=NOW + 60)
    assert rig.said == ["Goal for Liverpool. Liverpool 1, Arsenal 0.", GOAL]


def test_a_team_stale_for_longer_than_the_gap_says_nothing_of_what_it_missed(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
    for later in (30, 150, 270):
        rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1), stale=True), at=NOW + later)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + GAP + 60)
    assert rig.said == []
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 2)), at=NOW + GAP + 90)
    assert rig.said == ["Goal for Stevenage. Notts County 0, Stevenage 2."]


class FakeHome:
    """Gives the football sensor a test sets, for a real Football to read."""

    def __init__(self, sensor):
        self.sensor = sensor

    def state(self, entity_id, timeout=None):
        assert entity_id == FOOTBALL_TEAMS
        return self.sensor


def _sensor(age=10, state="1", **attributes):
    """The sensor as /api/states/<id> has it, last written by Home Assistant age seconds before NOW, with no teams."""
    reported = datetime.fromtimestamp(NOW - age, timezone.utc).isoformat()
    return {"entity_id": FOOTBALL_TEAMS, "state": state, "attributes": {"teams": [], **attributes},
            "last_changed": reported, "last_updated": reported, "last_reported": reported}


@pytest.mark.parametrize("sensor, why", [
    (_sensor(error="OSError: ESPN down"), "the sensor has an error: 'OSError: ESPN down'"),
    (_sensor(state="unavailable"), "the sensor is unavailable"),
    (_sensor(age=600), "the sensor was last written 600 seconds ago"),
    ({**_sensor(), "attributes": {}}, "the sensor isn't shaped as expected"),
], ids=["an error", "unavailable", "too old", "wrong shape"])
def test_why_football_cant_be_read_is_in_the_one_warning(tmp_path, caplog, sensor, why):
    football = Football(FakeHome(sensor), lambda: {}, now=lambda: NOW)
    watcher = FootballWatcher(football, FootballChoices(str(tmp_path / "football.json")), lambda message: True,
                              lambda: False, lambda: True, lambda: {})
    with caplog.at_level(logging.INFO):
        watcher.check(NOW)
        watcher.check(NOW + 30)
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1 and CANT_GET in warnings[0] and why in warnings[0]


def test_football_down_is_logged_once(tmp_path, caplog):
    rig = Rig(tmp_path)
    rig.football.reading = _unavailable(CANT_GET, KeyError("teams"))
    with caplog.at_level(logging.INFO):
        rig.watcher.check(NOW)
        rig.watcher.check(NOW + 30)
        warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
        assert rig.said == [] and len(warnings) == 1
        assert CANT_GET in warnings[0] and "KeyError('teams')" in warnings[0]
        rig.look(_team("285", "Stevenage"), at=NOW + 60)
        rig.look(_team("285", "Stevenage"), at=NOW + 90)
        assert len([record for record in caplog.records if "back" in record.getMessage()]) == 1
        # Down again is down afresh, and where there is no cause the sentence stands alone.
        rig.football.reading = _unavailable(CANT_GET)
        rig.watcher.check(NOW + 120)
        warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 2 and CANT_GET in warnings[1] and "None" not in warnings[1]


def test_home_assistant_without_football_is_logged_once_as_off_and_asked_less_often(tmp_path, caplog):
    # Every install with Home Assistant but without football had a warning at each start, with
    # Home Assistant's address in it, and was asked for the sensor every 30 seconds for ever.
    rig = Rig(tmp_path)
    missing = requests.HTTPError("404 Client Error: Not Found for url: http://home.example:8123/api/states/x")
    rig.football.reading = _unavailable(NOT_SET_UP, missing)
    with caplog.at_level(logging.INFO):
        rig.watcher.check(NOW)
        assert rig.watcher._pause() == NOT_SET_UP_EVERY == 600
        rig.watcher.check(NOW + 600)
        off = [record for record in caplog.records if "Football is off" in record.getMessage()]
        assert len(off) == 1 and off[0].levelno == logging.INFO and FOOTBALL_TEAMS in off[0].getMessage()
        assert off[0].getMessage().endswith("See the football guide.")
        assert not any(record.levelno >= logging.WARNING for record in caplog.records)
        assert "home.example" not in caplog.text
        # Set up later, it's watched as often as ever from the first good read.
        rig.look(_team("285", "Stevenage"), at=NOW + 1200)
    assert rig.watcher._pause() == CHECK_EVERY


def test_nothing_is_looked_at_while_football_is_down(tmp_path):
    rig = _scored(tmp_path)
    rig.football.reading = _unavailable()
    rig.watcher.check(NOW + 2 * 86400)
    # Not even forgetting: that is for a look at the matches.
    assert rig.choices.seen("401") is not None


def test_a_restart_says_nothing_twice(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match(minutes=10)))
    assert rig.said == ["Stevenage play Notts County in 10 minutes."]
    again = Rig(tmp_path)
    again.look(_team("285", "Stevenage", now=_match(minutes=10)), at=NOW + 60)
    assert again.said == []
    again.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 90)
    assert again.said == [GOAL]


def test_a_match_tomorrow_night_is_warned_of_from_next(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", next=(_match(minutes=10),)))
    assert rig.said == ["Stevenage play Notts County in 10 minutes."]


def test_the_lead_is_read_each_time(tmp_path):
    rig = Rig(tmp_path)
    rig.settings["kickoff_minutes"] = 30
    rig.look(_team("285", "Stevenage", next=(_match(minutes=25),)))
    assert rig.said == ["Stevenage play Notts County in 25 minutes."]
    rig.settings["kickoff_minutes"] = 15
    # The new match is 24 and a half minutes off at this look.
    rig.look(_team("285", "Stevenage", next=(_match(minutes=25, id="402"),)), at=NOW + 30)
    assert len(rig.said) == 1


@pytest.mark.parametrize("bad", ["soon", None, True, float("nan"), float("inf"), 0, -15, [15]])
def test_a_lead_which_isnt_a_number_falls_back_on_the_default(tmp_path, caplog, bad):
    rig = Rig(tmp_path)
    rig.settings["kickoff_minutes"] = bad
    with caplog.at_level(logging.WARNING):
        rig.look(_team("285", "Stevenage", next=(_match(minutes=10),)))
        rig.look(_team("285", "Stevenage", next=(_match(minutes=10),)), at=NOW + 30)
    assert rig.said == ["Stevenage play Notts County in 10 minutes."]
    # Once, not at every look.
    assert len([record for record in caplog.records if "kickoff_minutes" in record.getMessage()]) == 1


@pytest.mark.parametrize("bad", ["soon", None, True, float("nan"), float("inf"), 0, -30, [30]])
def test_a_check_every_which_isnt_a_number_neither_ends_the_thread_nor_busies_it(tmp_path, caplog, bad):
    rig = Rig(tmp_path)
    rig.settings["check_every"] = bad
    with caplog.at_level(logging.WARNING):
        rig.watcher.start()
        deadline = time.time() + 5
        while "check_every" not in caplog.text and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)
        thread = rig.watcher._thread
        alive, reads = thread.is_alive(), rig.football.reads
        rig.watcher.stop()
    assert "check_every" in caplog.text
    # The default of 30 seconds is waited, so it looked once and is waiting.
    assert alive and reads == 1
    assert not thread.is_alive()


def test_old_matches_are_forgotten(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0, minutes=0)))
    assert rig.choices.seen("401") is not None
    # A match is kept for a day after it kicks off.
    rig.look(at=NOW + 86400)
    assert rig.choices.seen("401") is not None
    rig.look(at=NOW + 86401)
    assert rig.choices.seen("401") is None


def test_what_isnt_said_is_logged_with_why(tmp_path, caplog):
    cases = {
        "quiet": ({"quiet": True}, "quiet hours"),
        "out": ({"at_home": False}, "the user is out"),
        "away": ({"can_say": False}, "couldn't be said"),
    }
    for name, (rig_args, why) in cases.items():
        caplog.clear()
        with caplog.at_level(logging.INFO):
            _scored(tmp_path / name, **rig_args)
        dropped = [record.getMessage() for record in caplog.records if GOAL in record.getMessage()]
        assert len(dropped) == 1 and why in dropped[0], name
    caplog.clear()
    rig = Rig(tmp_path / "off")
    rig.choices.set("285", "Stevenage", "goals", False)
    with caplog.at_level(logging.INFO):
        rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
        rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), at=NOW + 30)
    dropped = [record.getMessage() for record in caplog.records if GOAL in record.getMessage()]
    assert len(dropped) == 1 and "switched off" in dropped[0]


def test_home_assistant_is_asked_where_the_user_is_only_when_something_is_to_be_said_and_once_a_look(tmp_path):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)), at=NOW + 30)
    assert rig.asked_home == 0
    # A goal and half time in one look.
    rig.look(_team("285", "Stevenage", now=_match("in", "half_time", 0, 1)), at=NOW + 60)
    assert len(rig.said) == 2 and rig.asked_home == 1
    # Nor when it is night: nothing to ask.
    rig.quiet = True
    rig.look(_team("285", "Stevenage", now=_match("in", "second_half", 0, 1)), at=NOW + 90)
    assert len(rig.said) == 2 and rig.asked_home == 1


def test_quiet_hours_are_asked_before_each_announcement_not_once_a_look(tmp_path, caplog):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)))
    # Night falls while the goal is being said, and half time is the next thing to say in the same look.
    rig.on_say = lambda: setattr(rig, "quiet", True)
    with caplog.at_level(logging.INFO):
        rig.look(_team("285", "Stevenage", now=_match("in", "half_time", 0, 1)), at=NOW + 30)
    assert rig.said == [GOAL]
    dropped = [record.getMessage() for record in caplog.records if "Half time" in record.getMessage()]
    assert len(dropped) == 1 and "quiet hours" in dropped[0]


def test_a_match_which_kicked_off_over_a_day_ago_is_left_alone(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    saved = _counting_saves(monkeypatch)
    # Home Assistant going on listing it, look after look, must not have it remembered and forgotten each time.
    old = _match("post", "full_time", 1, 0, minutes=-2 * 24 * 60)
    rig.look(_team("285", "Stevenage", next=(old,)))
    rig.look(_team("285", "Stevenage", next=(old,)), at=NOW + 30)
    assert rig.choices.seen("401") is None and saved == []
    # One which kicked off exactly a day ago is still looked at, as it is still kept.
    day = Rig(tmp_path / "day")
    day.look(_team("285", "Stevenage", next=(_match("in", "first_half", 0, 0, minutes=-24 * 60),)))
    assert day.choices.seen("401") is not None


def test_a_bug_with_one_match_doesnt_lose_the_others(tmp_path, caplog):
    rig = Rig(tmp_path)
    real = rig.choices.remember

    def flaky(match_id, record):
        if match_id == "401":
            raise TypeError("boom")
        real(match_id, record)

    rig.choices.remember = flaky
    rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 0)), _team("364", "Liverpool", now=_liverpool(0)))
    with caplog.at_level(logging.WARNING):
        rig.look(_team("285", "Stevenage", now=_match("in", "first_half", 0, 1)), _team("364", "Liverpool", now=_liverpool(1)), at=NOW + 30)
    assert rig.said == ["Goal for Liverpool. Liverpool 1, Arsenal 0."]
    assert "boom" in caplog.text


def test_the_thread_starts_and_stops(tmp_path):
    rig = Rig(tmp_path)
    assert rig.watcher._thread is None
    rig.settings["check_every"] = 0.01
    rig.watcher.start()
    deadline = time.time() + 5
    while rig.football.reads < 3 and time.time() < deadline:
        time.sleep(0.01)
    thread = rig.watcher._thread
    assert rig.football.reads >= 3
    assert thread.name == "football" and thread.daemon and thread.is_alive()
    started = time.time()
    rig.watcher.stop()
    assert time.time() - started < 5
    assert not thread.is_alive() and rig.watcher._thread is None
    assert not [t for t in threading.enumerate() if t.name == "football"]


def test_a_look_which_fails_doesnt_end_the_thread(tmp_path, caplog):
    rig = Rig(tmp_path)
    rig.settings["check_every"] = 0.01
    rig.football.reading = RuntimeError("boom")
    with caplog.at_level(logging.WARNING):
        rig.watcher.start()
        deadline = time.time() + 5
        while rig.football.reads < 3 and time.time() < deadline:
            time.sleep(0.01)
        rig.watcher.stop()
    assert rig.football.reads >= 3 and "boom" in caplog.text


class FakePeople:
    """Answers people() as Home Assistant does, with what a test sets, or raises it."""

    def __init__(self, found):
        self.found = found

    def people(self, timeout=None):
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


def _person(state, person_id="person.n"):
    return {"id": person_id, "name": "N", "state": state, "devices": []}


@pytest.mark.parametrize("found, expected", [
    ([_person("home")], True),
    ([_person("not_home")], False),
    ([_person("Work")], False),
    ([_person("unknown")], None),
    ([_person("unavailable")], None),
    ([], None),
    ([_person("home"), _person("not_home", "person.m")], True),
    ([_person("not_home"), _person("home", "person.m")], False),
    ([{"id": "person.n"}], None),
    (requests.ConnectionError("down"), None),
    (ValueError("not json"), None),
    (KeyError("entity_id"), None),
], ids=["home", "not home", "a zone", "unknown", "unavailable", "nobody", "the first is home", "the first is out",
        "no state", "unreachable", "not json", "wrong shape"])
def test_user_home(found, expected):
    assert user_home(FakePeople(found)) is expected


def test_a_match_which_is_off_is_said_once_across_restarts(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_off(10)))
    assert rig.said == [POSTPONED]
    rig.look(_team("285", "Stevenage", now=_off(10)), at=NOW + 30)
    assert rig.said == [POSTPONED] and rig.choices.seen("401")["called_off_for"] is not None
    # A new watcher on the same file, as after a restart, before, at and after kick-off.
    for at in (NOW + 60, NOW + 600, NOW + 3600):
        again = Rig(tmp_path)
        again.look(_team("285", "Stevenage", now=_off(10)), at=at)
        assert again.said == []


def test_a_match_which_is_off_is_said_when_it_comes_to_the_warning_time_not_when_it_is_first_seen(tmp_path, london):
    rig = Rig(tmp_path)
    # Off since the day before, as the head of next, a day away: nothing yet, and nothing at each look until then.
    off = _off(24 * 60)
    for at in (NOW, NOW + 6 * 3600, NOW + 86400 - 1200):
        rig.look(_team("285", "Stevenage", next=(off,)), at=at)
        assert rig.said == []
    # And it is the same match as it moves from next to now at midnight.
    rig.look(_team("285", "Stevenage", now=off), at=NOW + 86400 - 900)
    assert rig.said == ["Stevenage's match against Notts County today is postponed."]
    rig.look(_team("285", "Stevenage", now=off), at=NOW + 86400 - 870)
    assert len(rig.said) == 1


def test_a_match_which_is_off_is_said_from_the_head_of_next_too(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", next=(_off(10),)))
    assert rig.said == [POSTPONED]


def test_a_match_off_in_both_followed_teams_is_said_once(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_off(10)), _team("340", "Notts County", now=_off(10)))
    assert rig.said == ["Notts County's match against Stevenage today is postponed."]


def test_a_match_which_is_off_is_under_the_starting_switch(tmp_path, london):
    rig = Rig(tmp_path)
    rig.choices.set("285", "Stevenage", "starting", False)
    rig.look(_team("285", "Stevenage", now=_off(10)))
    assert rig.said == []
    # The switch is read each time: back on, it is still not said for this match, as it was dropped, not held.
    rig.choices.set("285", "Stevenage", "starting", True)
    rig.look(_team("285", "Stevenage", now=_off(10)), at=NOW + 30)
    assert rig.said == []
    # Another switch, off, makes no difference, and the other team's being on is enough for a match they share.
    other = Rig(tmp_path / "goals")
    other.choices.set("285", "Stevenage", "goals", False)
    other.look(_team("285", "Stevenage", now=_off(10)))
    assert other.said == [POSTPONED]
    shared = Rig(tmp_path / "shared")
    shared.choices.set("285", "Stevenage", "starting", False)
    shared.look(_team("285", "Stevenage", now=_off(10)), _team("340", "Notts County", now=_off(10)))
    assert shared.said == ["Notts County's match against Stevenage today is postponed."]


def test_a_match_which_is_off_is_not_said_in_quiet_hours_or_to_a_user_who_is_out_and_never_later(tmp_path, london):
    for place, rig in enumerate((Rig(tmp_path / "quiet", quiet=True), Rig(tmp_path / "out", at_home=False),
                                 Rig(tmp_path / "unsaid", can_say=False))):
        rig.look(_team("285", "Stevenage", now=_off(10)))
        assert rig.said == [], place
        # Quiet hours over, the user back, a satellite connected: it is dropped, not held for later.
        rig.quiet, rig.at_home, rig.can_say = False, True, True
        rig.look(_team("285", "Stevenage", now=_off(10)), at=NOW + 60)
        rig.look(_team("285", "Stevenage", now=_off(-20, state="post")), at=NOW + 1800)
        assert rig.said == [], place
    # Home Assistant not able to say where the user is doesn't stop it, as for any other.
    unsure = Rig(tmp_path / "unsure", at_home=None)
    unsure.look(_team("285", "Stevenage", now=_off(10)))
    assert unsure.said == [POSTPONED]


def test_a_match_abandoned_in_play_is_said_once_and_not_as_full_time(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "second_half", 1, 0)), reported=READING_1 - 60)
    rig.look(_team("285", "Stevenage", now=_match("in", "off", 1, 0, clock="Abandoned")), at=NOW + 30, reported=READING_1)
    rig.look(_team("285", "Stevenage", now=_match("post", "off", 1, 0, clock="Abandoned")), at=NOW + 60, reported=READING_2)
    assert rig.said == []
    rig.look(_team("285", "Stevenage", now=_match("post", "off", 1, 0, clock="Abandoned")), at=NOW + 90, reported=READING_3)
    rig.look(_team("285", "Stevenage", now=_match("post", "off", 1, 0, clock="Abandoned")), at=NOW + 120, reported=READING_4)
    assert rig.said == [ABANDONED]


def test_an_off_phase_in_play_which_is_one_reading_says_nothing_even_after_a_restart(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match("in", "second_half", 1, 0)), reported=READING_1 - 60)
    rig.look(_team("285", "Stevenage", now=_match("in", "off", 1, 0, clock="Abandoned")), at=NOW + 30, reported=READING_1)
    assert rig.choices.seen("401")["off_since"] == READING_1
    # A new watcher on the same file keeps counting from the first reading which showed it off.
    restarted = Rig(tmp_path)
    restarted.look(_team("285", "Stevenage", now=_match("in", "off", 1, 0, clock="Abandoned")), at=NOW + 60, reported=READING_2)
    assert restarted.said == []
    restarted.look(_team("285", "Stevenage", now=_match("in", "off", 1, 0, clock="Abandoned")), at=NOW + 90, reported=READING_3)
    assert restarted.said == [ABANDONED]
    # The one which was a flicker: back in play on the next reading, nothing was said and nothing is lost.
    flicker = Rig(tmp_path / "flicker")
    flicker.look(_team("285", "Stevenage", now=_match("in", "second_half", 1, 0)), reported=READING_1 - 60)
    flicker.look(_team("285", "Stevenage", now=_match("in", "off", 1, 0, clock="Abandoned")), at=NOW + 30, reported=READING_1)
    flicker.look(_team("285", "Stevenage", now=_match("in", "second_half", 1, 1)), at=NOW + 60, reported=READING_2)
    assert flicker.said == ["Goal for Stevenage. Notts County 1, Stevenage 1."]


def test_a_match_said_off_which_looks_to_be_on_again_inside_the_lead_is_given_no_warning(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_off(15)))
    rig.look(_team("285", "Stevenage", now=_match(minutes=14)), at=NOW + 30)
    assert rig.said == [POSTPONED]


def test_a_late_postponement_after_the_warning_is_said_once_by_the_watcher(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match(minutes=15)))
    rig.look(_team("285", "Stevenage", now=_off(14.5)), at=NOW + 30)
    rig.look(_team("285", "Stevenage", now=_off(14)), at=NOW + 60)
    assert rig.said == ["Stevenage play Notts County in 15 minutes.", POSTPONED]


def test_a_match_first_found_off_after_kickoff_is_said_once_and_never_after_the_day(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_off(-45)))
    rig.look(_team("285", "Stevenage", now=_off(-45)), at=NOW + 30)
    assert rig.said == [POSTPONED]
    # One whose kick-off was the day before is left alone: nothing said, and no record that it was.
    late = Rig(tmp_path / "late")
    late.look(_team("285", "Stevenage", now=_off(-600)))
    assert late.said == [] and late.choices.seen("401")["called_off_for"] is None


def test_a_called_off_match_leaves_a_record_a_restart_reads_back(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_off(10)))
    on_disk = json.loads((tmp_path / "football.json").read_text())["seen"]["401"]
    assert on_disk["called_off_for"] == NOW + 600 and on_disk["phase"] == "off"
    assert FootballChoices(str(tmp_path / "football.json")).seen("401")["called_off_for"] is not None
    # A hand-edited record whose kick-off said for isn't a number is no record, as with the others.
    for bad in ("yes", True, [NOW]):
        (tmp_path / "football.json").write_text(json.dumps({"seen": {"401": {**on_disk, "called_off_for": bad}}}))
        assert FootballChoices(str(tmp_path / "football.json")).seen("401") is None, bad


def test_a_record_without_the_keys_of_a_called_off_match_is_one_as_before(tmp_path, london):
    rig = Rig(tmp_path)
    rig.look(_team("285", "Stevenage", now=_match(minutes=10)))
    on_disk = json.loads((tmp_path / "football.json").read_text())["seen"]["401"]
    old = {key: value for key, value in on_disk.items() if key not in ("called_off_for", "off_since")}
    (tmp_path / "football.json").write_text(json.dumps({"seen": {"401": old}}))
    seen = FootballChoices(str(tmp_path / "football.json")).seen("401")
    assert seen is not None and "called_off_for" not in seen
    # None of it said, and nothing waiting: a match off at the next look is said at its time as any other is.
    again = Rig(tmp_path)
    again.look(_team("285", "Stevenage", now=_off(10)), at=NOW + 30)
    assert again.said == [POSTPONED]
    # A hand-edited note of the first reading which showed a match in play off which isn't a number is no record either.
    for bad in ("yes", True, [READING_1]):
        (tmp_path / "football.json").write_text(json.dumps({"seen": {"401": {**on_disk, "off_since": bad}}}))
        assert FootballChoices(str(tmp_path / "football.json")).seen("401") is None, bad
    # Absent, or null, is a note of none.
    (tmp_path / "football.json").write_text(json.dumps({"seen": {"401": {**on_disk, "off_since": None}}}))
    assert FootballChoices(str(tmp_path / "football.json")).seen("401") is not None
