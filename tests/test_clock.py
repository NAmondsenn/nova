"""
Clock Test
Tests timers, reminders and alarms without the background thread or any audio.

The Clock is created with start=False and stepped along by calling _tick() with a
chosen time, and its saved files are redirected into a temporary folder, so nothing
here touches the real data/ folder or waits on a real clock.
"""

import importlib
import json
import logging
import os
import pkgutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

import voice_assistant
from voice_assistant import clock as clock_module
from voice_assistant.clock import (Clock, format_duration, parse_repeat, seconds_until, spoken_clock_time,
                                   _time_of_day_candidates)


@pytest.fixture
def make_clock(tmp_path, monkeypatch, make_config):
    """
    Builds Clocks that save into a temporary folder and record their announcements
    instead of speaking them. Calling it again builds a fresh Clock over the same
    files, which is how a restart is simulated.
    """
    monkeypatch.setattr(clock_module, "TIMERS_FILE", str(tmp_path / "timers.json"))
    monkeypatch.setattr(clock_module, "ALARMS_FILE", str(tmp_path / "alarms.json"))

    def factory(on_announce=None, on_unanswered=None, on_change=None, can_hear=None, **timers_config):
        # One announcement per round and no pauses, so ringing never sleeps in a test.
        settings = {"announcements": 1, "repeat_gap": 0, **timers_config}
        announced = []

        def announce(message, sound, boost, **kwargs):
            announced.append({"message": message, "sound": sound, "boost": boost, **kwargs})
            if on_announce:
                on_announce(made, announced[-1])

        made = Clock(on_timer_finished=announce, config=make_config(timers=settings), start=False,
                     on_unanswered=on_unanswered, on_change=on_change, can_hear=can_hear)
        made.announced = announced
        return made

    return factory


def _at(hour, minute, days_ahead=0):
    """Epoch time for a local clock time, today or a number of days ahead."""
    moment = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (moment + timedelta(days=days_ahead)).timestamp()


# Formatting

@pytest.mark.parametrize("seconds, spoken", [
    (0, "no time"), (1, "1 second"), (90, "1 minute and 30 seconds"),
    (3600, "1 hour"), (3725, "1 hour and 2 minutes"), (90000, "1 day and 1 hour"),
])
def test_format_duration(seconds, spoken):
    assert format_duration(seconds) == spoken


@pytest.mark.parametrize("hour, minute, spoken", [
    (0, 5, "12:05 AM"), (7, 0, "7:00 AM"), (12, 30, "12:30 PM"), (23, 59, "11:59 PM"),
    (0, 0, "midnight"), (12, 0, "noon"),
])
def test_spoken_clock_time(hour, minute, spoken):
    assert spoken_clock_time(hour, minute) == spoken


def test_time_of_day_candidates():
    assert _time_of_day_candidates("the 5:40 pm one") == {(17, 40)}
    # Without am / pm both readings are possible.
    assert _time_of_day_candidates("the 5:40 one") == {(5, 40), (17, 40)}
    assert _time_of_day_candidates("cancel the 7am alarm") == {(7, 0)}
    # A bare number is a duration, not a time.
    assert _time_of_day_candidates("the 10 minute timer") == set()
    # As Nova says them itself.
    assert _time_of_day_candidates("cancel the midnight one") == {(0, 0)}
    assert _time_of_day_candidates("the noon reminder") == _time_of_day_candidates("midday") == {(12, 0)}


def test_midnight_is_named_by_the_night_it_ends(make_clock):
    # "Midnight on Wednesday", for the moment Wednesday begins, is as often taken
    # to mean the end of it.
    clock = make_clock()
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    tonight, tomorrow_night = today + timedelta(days=1), today + timedelta(days=2)
    assert clock._spoken_due(tonight.timestamp()) == "midnight tonight"
    assert clock._spoken_due(tomorrow_night.timestamp()) == \
        f"midnight on {(today + timedelta(days=1)).strftime('%A')} night"


# Counting down to a clock time

@pytest.fixture
def london(monkeypatch):
    """Runs a test on UK time, whatever the machine's own time zone."""
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("at, now, seconds", [
    ("16:00", datetime(2026, 10, 19, 14, 30), 5400),
    # Already gone today, so it's tomorrow's.
    ("09:00", datetime(2026, 10, 19, 14, 30), 66600),
    ("2026-11-04 09:00", datetime(2026, 11, 3, 9, 0), 86400),
    # The clocks go back an hour overnight, so it's 25 hours away, not 24.
    ("2026-10-25 12:00", datetime(2026, 10, 24, 12, 0), 90000),
    ("2026-10-18 09:00", datetime(2026, 10, 19, 9, 0), -86400),
])
def test_seconds_until_a_clock_time(london, at, now, seconds):
    # The model used to do this arithmetic itself, from a time given only to the
    # minute and with no idea when the clocks change.
    assert seconds_until(at, now=now) == seconds


def test_a_reminder_can_be_set_for_a_clock_time(make_clock):
    clock = make_clock()
    target = (datetime.now() + timedelta(hours=2)).replace(second=0, microsecond=0)
    result = clock.set_timer(label="call mum", at=target.strftime("%H:%M"))

    assert result["success"]
    assert abs(next(iter(clock._timers.values()))["due_at"] - target.timestamp()) < 1


@pytest.mark.parametrize("at, message", [
    ("teatime", "I didn't catch what time for."),
    ("2020-01-01 09:00", "That time has already passed."),
])
def test_a_time_which_cant_be_used_is_refused(make_clock, at, message):
    assert make_clock().set_timer(label="call mum", at=at)["message"] == message


# Timers and reminders

def test_set_and_list_timer(make_clock):
    clock = make_clock()
    result = clock.set_timer(600)
    assert result["success"] and result["message"] == "Timer set for 10 minutes."
    assert clock.list_timers()["message"].startswith("One timer: 10 minute timer for ")


def test_setting_a_reminder_gives_its_id(make_clock):
    clock = make_clock()
    first = clock.set_timer(600, label="pizza")
    second = clock.set_timer(1200, label="washing")

    assert first["id"] != second["id"]
    assert sorted([first["id"], second["id"]]) == sorted(t["id"] for t in clock.overview()["timers"])


def test_a_reminder_is_moved_and_stays_moved_after_a_restart(make_clock):
    told = []
    clock = make_clock(on_change=lambda: told.append(True))
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    told.clear()
    now = time.time()

    assert clock.move_timer(timer_id, now + 1200) is True
    assert abs(clock.timer_due(timer_id) - (now + 1200)) < 2
    assert abs(clock._timers[timer_id]["duration"] - 1200) < 2
    assert told

    restarted = make_clock()
    assert restarted.timer_due(timer_id) == clock.timer_due(timer_id)


def test_a_waiting_reminder_is_found_by_its_label(make_clock):
    clock = make_clock()
    assert clock.reminder_due("Leave for Work") is None
    later = clock.set_timer(1200, label="Leave for Work")["id"]
    sooner = clock.set_timer(600, label="Leave for Work")["id"]
    clock.set_timer(300, label="Leave for Uni")
    clock.set_timer(60)

    # The soonest of that name - its whole name, as it was set.
    assert clock.reminder_due("Leave for Work") == clock.timer_due(sooner)
    assert clock.reminder_due("Leave for") is None and clock.reminder_due("leave for work") is None
    # Not one which has rung or gone.
    assert clock.drop_timer(sooner) and clock.reminder_due("Leave for Work") == clock.timer_due(later)
    clock._tick(clock.timer_due(later) + 1)
    assert clock.reminder_due("Leave for Work") is None


def test_a_reminder_that_is_gone_or_a_time_gone_by_is_not_moved(make_clock):
    told = []
    clock = make_clock(on_change=lambda: told.append(True))
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    due = clock.timer_due(timer_id)
    told.clear()
    now = time.time()

    assert clock.move_timer(999, now + 60) is False
    assert clock.move_timer(timer_id, now - 1) is False
    assert clock.timer_due(timer_id) == due
    assert not told

    clock.cancel_timer(label="Leave for Work")
    assert clock.timer_due(timer_id) is None
    assert clock.move_timer(timer_id, now + 60) is False


def test_a_reminder_which_has_rung_is_not_moved(make_clock):
    clock = make_clock()
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    due = clock.timer_due(timer_id)
    clock._tick(due + 1)
    assert clock.is_ringing()
    assert clock.timer_due(timer_id) is None
    assert clock.move_timer(timer_id, time.time() + 600) is False


def test_a_timer_or_an_alarm_is_moved_to_another_satellite_with_its_time_kept(make_clock):
    told = []
    clock = make_clock(on_change=lambda: told.append(True))
    timer_id = clock.set_timer(600, satellite="phone")["id"]
    alarm_id = clock.set_alarm(7, 0, satellite="phone")["id"]
    due = clock.timer_due(timer_id)
    told.clear()

    assert clock.ring_on("timer", timer_id, "bedroom") == "10 minute timer"
    assert clock.ring_on("alarm", alarm_id, "bedroom") == "7:00 AM alarm"
    # Both satellites' copies are sent again: gone from one, and there on the other.
    assert len(told) == 2 and clock.copy_for("phone") == []
    assert {entry["id"] for entry in clock.copy_for("bedroom")} and clock.timer_due(timer_id) == due

    restarted = make_clock()
    here = restarted.overview(satellite="bedroom")
    assert [len(here["timers"]), len(here["alarms"])] == [1, 1]
    assert restarted.overview(satellite="phone") == {"timers": [], "alarms": []}


def test_what_has_rung_or_a_satellite_which_is_gone_moves_nothing(make_clock):
    clock = make_clock()
    timer_id = clock.set_timer(600, satellite="phone")["id"]
    clock.let_in = lambda name: name != "attic"
    assert clock.ring_on("timer", timer_id, "attic") is None
    assert len(clock.overview(satellite="phone")["timers"]) == 1
    clock._tick(clock.timer_due(timer_id) + 1)
    assert clock.ring_on("timer", timer_id, "bedroom") is None


def test_moving_a_reminder_is_logged_by_its_id_and_time_never_its_label(make_clock, caplog):
    clock = make_clock()
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    due = time.time() + 1200
    with caplog.at_level(logging.INFO, logger="voice_assistant.clock"):
        assert clock.move_timer(timer_id, due) is True
        assert clock.move_timer(999, due) is False
    assert f"Moved timer {timer_id} to {time.strftime('%H:%M', time.localtime(due))}" in caplog.text
    assert "Work" not in caplog.text and "999" not in caplog.text


def test_a_reminder_is_dropped_and_logged_by_its_id_never_its_label(make_clock, caplog):
    told = []
    clock = make_clock(on_change=lambda: told.append(True))
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    other = clock.set_timer(900, label="pizza")["id"]
    told.clear()
    with caplog.at_level(logging.INFO):
        assert clock.drop_timer(timer_id) is True
        assert clock.drop_timer(timer_id) is False
        assert clock.drop_timer(999) is False
    assert f"Dropped timer {timer_id}" in caplog.text
    assert "Work" not in caplog.text and "settings page" not in caplog.text and "999" not in caplog.text
    assert clock.timer_due(timer_id) is None and clock.timer_due(other) is not None
    assert told
    # Kept dropped across a restart.
    assert make_clock().timer_due(timer_id) is None


def test_a_reminder_which_has_rung_is_not_dropped(make_clock):
    clock = make_clock()
    timer_id = clock.set_timer(600, label="Leave for Work")["id"]
    clock._tick(clock.timer_due(timer_id) + 1)
    assert clock.drop_timer(timer_id) is False


def test_reminder_without_a_name_is_asked_for(make_clock):
    clock = make_clock()
    result = clock.set_timer(1200, is_reminder=True)
    assert not result["success"]
    assert result["message"] == "What would you like to name this reminder?"
    assert clock.name_pending_reminder("walk the dogs")["success"]
    assert clock.describe_all()[0].startswith("walk the dogs for ")


def test_cancel_by_label_and_by_length(make_clock):
    clock = make_clock()
    clock.set_timer(600)
    clock.set_timer(5400, label="pizza")
    assert clock.cancel_timer("the pizza reminder")["success"]
    assert clock.cancel_timer("the 10 minute timer")["success"]
    assert clock.list_timers()["message"] == "You don't have any timers running."


def test_cancel_by_length_doesnt_match_a_longer_timer(make_clock):
    clock = make_clock()
    clock.set_timer(1800)
    clock.set_timer(5400 + 60)
    clock.cancel_timer("the 30 minute timer")
    remaining = clock.describe_all()
    assert len(remaining) == 1 and remaining[0].startswith("1 hour and 31 minute timer")


def test_listing_or_cancelling_a_private_reminder_keeps_its_time_from_claude(make_clock):
    # A reminder to leave from where the user is: when it rings, less the arrival on the
    # calendar, says how far away they are. The user hears it in full; Claude is given only
    # its name, so "cancel the leave reminder" still matches.
    clock = make_clock()
    clock.set_timer(3600, label="Leave for Work", is_reminder=True, private=True)
    clock.set_timer(7200, label="pizza")
    leave_at, pizza_at = (clock._spoken_due(timer["due_at"]) for timer in clock._timers.values())

    listed = clock.list_timers()
    assert listed["message"] == f"2 timers: Leave for Work for {leave_at}, pizza for {pizza_at}."
    assert listed["private"] is True
    assert listed["told_claude"] == f"2 timers: Leave for Work reminder, pizza for {pizza_at}."

    assert clock.cancel_timer("pizza") == {"success": True, "message": f"Reminder for {pizza_at} cancelled."}
    asked = clock.cancel_timer("the bins reminder")
    assert asked["message"] == f"You only have the Leave for Work reminder for {leave_at}. Want me to cancel that?"
    assert asked["told_claude"] == "You only have the Leave for Work reminder. Want me to cancel that?"

    clock.set_timer(5400, label="Leave for Work", is_reminder=True, private=True)
    both = clock.cancel_timer("leave for work")
    assert both["private"] is True and leave_at not in both["told_claude"] and "2 Leave for Work" in both["told_claude"]
    clock._timers.pop(max(clock._timers))
    gone = clock.cancel_timer("the leave for work reminder")
    assert gone["message"] == f"Reminder for {leave_at} cancelled."
    assert gone["private"] is True and gone["told_claude"] == "Leave for Work reminder cancelled."


def test_what_was_missed_and_a_clash_keep_a_private_reminders_time_from_claude(make_clock, monkeypatch):
    # "5 minutes ago" from now is when it rang; "for 8:10 AM" is when it rings. Either, less
    # the arrival on the calendar, says how far away the user is.
    now = time.time() // 60 * 60
    monkeypatch.setattr(clock_module.time, "time", lambda: now)
    clock = make_clock()
    clock.set_timer(3600, label="Leave for Work", is_reminder=True, private=True)
    [leave] = clock._timers.values()
    clash = clock.set_timer(3600, label="Leave for Work", is_reminder=True)
    assert clash["message"] == f"You already have a Leave for Work reminder for {clock._spoken_due(leave['due_at'])}."
    assert clash["private"] is True
    assert clash["told_claude"] == "You already have a Leave for Work reminder at that time."

    clock.set_timer(60, label="pizza")
    clock._tick(now + 3601)
    for entry in clock._ringing:
        entry["give_up_at"] = 0
    monkeypatch.setattr(time, "time", lambda: now + 3700)
    clock._tick(now + 3700)
    monkeypatch.setattr(time, "time", lambda: now + 4000)
    missed = clock.missed()
    assert "Leave for Work reminder, 5 minutes ago" in missed["message"]
    assert missed["private"] is True
    assert missed["told_claude"] == "You missed Leave for Work reminder; pizza reminder, 5 minutes ago."


def test_a_clash_or_whats_missed_with_nothing_private_is_as_it_was(make_clock, monkeypatch):
    start_of_minute = time.time() // 60 * 60
    monkeypatch.setattr(clock_module.time, "time", lambda: start_of_minute)
    clock = make_clock()
    clock.set_timer(600, label="pizza")
    clash = clock.set_timer(600, label="pizza")
    assert set(clash) == {"success", "message"}
    assert set(clock.missed()) == {"success", "message"}


def test_a_reminder_whose_name_holds_next_or_first_is_cancelled_by_its_name(make_clock):
    # "First" in "first aid" was taken for "the next one", so the soonest reminder
    # went instead - as it did for "next door's parcel".
    clock = make_clock()
    clock.set_timer(3600, label="ring the dentist")
    clock.set_timer(7200, label="first aid course")
    clock.set_timer(9000, label="take next door's parcel round")

    assert clock.cancel_timer("the first aid course reminder")["success"]
    assert [timer["label"] for timer in clock._timers.values()] == ["ring the dentist", "take next door's parcel round"]
    assert clock.cancel_timer("next door's parcel")["success"]
    assert [timer["label"] for timer in clock._timers.values()] == ["ring the dentist"]


def test_the_next_reminder_is_still_the_soonest_when_none_is_named_so(make_clock):
    clock = make_clock()
    clock.set_timer(7200, label="first aid course")
    clock.set_timer(3600, label="ring the dentist")

    assert clock.cancel_timer("the next reminder")["success"]
    assert [timer["label"] for timer in clock._timers.values()] == ["first aid course"]


def test_cancelling_something_that_doesnt_exist_asks_about_the_only_timer(make_clock):
    # "Cancel the pizza reminder" with only a 10 minute timer running used to
    # delete the timer without asking.
    clock = make_clock()
    clock.set_timer(600)
    result = clock.cancel_timer(label="pizza")

    assert result["message"].startswith("You only have the 10 minute timer")
    assert result["message"].endswith("Want me to cancel that?")
    assert len(clock._timers) == 1


def test_cancelling_an_alarm_that_doesnt_exist_asks_about_the_only_one(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0)
    result = clock.cancel_alarm(label="9pm")

    assert result["message"] == "You only have the 7:00 AM alarm. Want me to cancel that?"
    assert len(clock._alarms) == 1


def test_two_plain_timers_due_in_the_same_minute_are_refused(make_clock, monkeypatch):
    # Set at the start of a minute, since at 59 seconds past, 600 and 601 seconds
    # from now fall in different minutes - which failed this one time in sixty.
    start_of_minute = time.time() // 60 * 60
    monkeypatch.setattr(clock_module.time, "time", lambda: start_of_minute)
    clock = make_clock()
    assert clock.set_timer(600)["success"]
    assert not clock.set_timer(601)["success"]


def test_a_reminder_isnt_refused_because_of_a_timer_due_the_same_minute(make_clock):
    # A reminder is told apart by its name, so "remind me to take the pizza out in
    # 10 minutes" shouldn't be refused because of a 10 minute timer.
    clock = make_clock()
    assert clock.set_timer(600)["success"]
    assert clock.set_timer(600, label="take the pizza out")["success"]
    assert clock.set_timer(600, label="feed the cat")["success"]
    assert not clock.set_timer(600, label="Feed the cat")["success"]


@pytest.mark.parametrize("first, second, clash", [
    ("weekdays", "weekends", False),
    ("weekdays", "daily", True),
    (["monday"], ["tuesday"], False),
])
def test_alarms_at_the_same_time_only_clash_on_the_same_day(make_clock, first, second, clash):
    clock = make_clock()
    assert clock.set_alarm(7, 0, repeat=first)["success"]
    assert clock.set_alarm(7, 0, repeat=second)["success"] is not clash


def test_a_one_off_alarm_only_clashes_with_a_repeating_one_on_its_days(make_clock):
    # A one-off 7am on a Saturday is fine alongside a weekday 7am.
    clock = make_clock()
    clock.set_alarm(7, 0, repeat="weekdays")
    weekday = datetime.fromtimestamp(clock._next_occurrence(7, 0, None)).weekday()
    assert clock.set_alarm(7, 0)["success"] is (weekday >= 5)


def test_ambiguous_cancel_asks_which(make_clock):
    clock = make_clock()
    clock.set_timer(600)
    clock.set_timer(1200)
    result = clock.cancel_timer()
    assert not result["success"] and result["message"].endswith("Which one?")
    assert len(clock.describe_all()) == 2


def test_timers_survive_a_restart(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="pizza")
    restarted = make_clock()
    assert restarted.describe_all()[0].startswith("pizza for ")


@pytest.mark.parametrize("name, said", [
    ("alarms.json", "I couldn't read your saved alarms, so none are set"),
    ("timers.json", "I couldn't read your saved timers and reminders, so none are set"),
])
def test_a_saved_file_which_cant_be_read_is_kept_aside_and_said_once(make_clock, tmp_path, name, said):
    # It was written over at the first change, every alarm in it gone for good, with
    # nothing said: a daily wake-up alarm simply never rang again.
    (tmp_path / name).write_text('{"alarms": [{"hour": 7, "minute"')
    clock = make_clock(can_hear=lambda satellite: satellite == "bedroom")
    clock.set_alarm(7, 0, "daily")
    clock.set_timer(600)

    [aside] = tmp_path.glob(f"{name}.unreadable*")
    assert aside.read_text() == '{"alarms": [{"hour": 7, "minute"'
    assert json.loads((tmp_path / name).read_text())

    # Said once, where it can be heard: the default satellite, which what rings on none
    # is given as the brain starts.
    clock._tick(time.time())
    assert clock.announced == []
    clock.move_satellite(None, "bedroom")
    clock._tick(time.time())
    clock._tick(time.time())
    [told] = [announced for announced in clock.announced if said in announced["message"]]
    assert told["satellite"] == "bedroom"


def test_a_timer_rings_when_due_and_dismisses(make_clock):
    clock = make_clock()
    clock.set_timer(60)
    clock._tick(time.time() + 61)
    assert clock.is_ringing()
    assert clock.announced[0]["message"] == "Timer for 1 minute."
    assert clock.dismiss()["success"]
    assert not clock.is_ringing()


def test_whats_ringing_is_heard_and_dismissed_only_where_it_rings(make_clock):
    # With a second satellite, the kitchen saying "stop" dismissed the bedroom's alarm,
    # and talking to it at all silenced the bedroom's timer - neither of which could
    # be heard there.
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    clock.set_timer(120, label="pizza", satellite="kitchen")
    clock._tick(time.time() + 121)
    assert clock.is_ringing() and clock.is_ringing("bedroom") and clock.is_ringing("kitchen")
    assert not clock.is_ringing("hall")

    kitchen = clock.ringing_state("kitchen")
    assert kitchen["insistent_entries"] == [] and kitchen["reminder"] == "pizza"
    assert [entry["timer"]["satellite"] for entry in clock.ringing_state("bedroom")["insistent_entries"]] == ["bedroom"]

    assert clock.dismiss(satellite="kitchen")["success"]
    assert not clock.is_ringing("kitchen") and clock.is_ringing("bedroom")
    # Anywhere, when nothing says where.
    clock.dismiss()
    assert not clock.is_ringing()


def test_dismissing_a_room_stops_ringing_on_any_of_it(make_clock):
    # A timer set at the PC rings on the Pi, in the same room, so "stop" said at the
    # PC has to reach it.
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    clock.set_timer(120, satellite="kitchen")
    clock._tick(time.time() + 121)
    assert not clock.is_ringing(satellite=["pc"])
    assert clock.is_ringing(satellite=["pc", "bedroom"])
    assert [entry["timer"]["satellite"] for entry in
            clock.ringing_state(["pc", "bedroom"])["insistent_entries"]] == ["bedroom"]

    assert clock.dismiss(satellite=["pc", "bedroom"])["success"]
    assert not clock.is_ringing("bedroom")
    # Another room's is left ringing.
    assert clock.is_ringing("kitchen")


def test_what_rings_on_no_satellite_can_be_counted_as_the_defaults(make_clock):
    # It is heard on the default, but isn't "on" any satellite by name.
    clock = make_clock()
    clock.set_timer(60)
    clock.set_timer(120, satellite="kitchen")
    clock._tick(time.time() + 121)
    assert not clock.is_ringing("bedroom")
    assert clock.is_ringing("bedroom", unowned=True)
    assert clock.is_ringing("kitchen", unowned=True)

    assert clock.dismiss(satellite="bedroom")["success"] is False
    assert clock.dismiss(satellite="bedroom", unowned=True)["success"]
    # The kitchen's own is left.
    assert not clock.is_ringing("bedroom", unowned=True) and clock.is_ringing("kitchen")


def test_dismissing_only_clears_what_was_missed_where_it_was_dismissed(make_clock):
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    clock.set_timer(120, satellite="kitchen")
    now = time.time()
    clock._tick(now + 121)
    # As if both had rung out, with nobody there.
    for entry in clock._ringing:
        entry["give_up_at"] = 0
    clock._tick(now + 1000)

    assert clock.dismiss(satellite="kitchen")["success"]
    assert [timer["satellite"] for timer in clock._unacknowledged] == ["bedroom"]


@pytest.mark.parametrize("kind", ["timer", "alarm"])
def test_cancelling_what_rings_leaves_every_satellites_missed_list(make_clock, kind):
    # "Cancel the timer" about one ringing still stops it wherever it rings, but it
    # also emptied "what did I miss" for every satellite, which nobody had heard.
    clock = make_clock()
    clock.set_timer(60, label="bins", satellite="bedroom")
    now = time.time()
    clock._tick(now + 61)
    # As if it had rung out, with nobody there.
    for entry in clock._ringing:
        entry["give_up_at"] = 0
    clock._tick(now + 1000)
    assert [timer["satellite"] for timer in clock._unacknowledged] == ["bedroom"]

    if kind == "timer":
        _ring_a_timer(clock)
        assert clock.cancel_timer()["message"] == "Okay."
    else:
        _ring_an_alarm(clock)
        assert clock.cancel_alarm()["message"] == "Okay."
    assert not clock.is_ringing()
    assert [timer["satellite"] for timer in clock._unacknowledged] == ["bedroom"]


def test_talking_only_silences_what_was_ringing_at_the_wake_word(make_clock):
    # A timer which comes due while the assistant is replying hasn't been heard yet,
    # since announcements wait for the conversation to end - so it mustn't be
    # silenced along with the one the user was answering.
    clock = make_clock()
    clock.set_timer(60)
    clock.set_timer(180)
    now = time.time()
    clock._tick(now + 61)
    heard = clock.ringing_state()["insistent_entries"]
    clock._tick(now + 181)

    assert clock.silence_insistent(heard)
    assert [entry["timer"]["duration"] for entry in clock._ringing] == [180]


def test_a_missed_timer_is_only_announced_once_however_often_it_restarts(make_clock, tmp_path):
    # The file kept missed timers until something else changed, so a crash loop
    # announced the same "while I was off" on every start. Then they were forgotten as
    # soon as they'd been read, so a crash loop lost them before they were said at all.
    due = time.time() - 60
    (tmp_path / "timers.json").write_text(json.dumps(
        {"next_id": 2, "timers": [{"id": 1, "due_at": due, "duration": 600, "label": None}]}))

    # Kept through restarts until it's said...
    assert len(make_clock()._missed) == 1
    clock = make_clock()
    assert len(clock._missed) == 1
    clock._tick(time.time())
    assert len(clock.announced) == 1

    # ...and never said again.
    again = make_clock()
    again._tick(time.time())
    assert again._missed == [] and again.announced == []


def test_a_brain_lost_while_saying_what_it_missed_doesnt_say_it_again(make_clock, tmp_path):
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": time.time() - 60, "duration": 600, "label": None}]}))
    restarted = []
    # Restarted the moment it's said - so it must have been let go of before.
    clock = make_clock(on_announce=lambda clock, announcement: restarted.append(make_clock()))

    clock._tick(time.time())

    assert len(clock.announced) == 1
    assert restarted[0]._missed == []


def test_whats_missed_and_then_settled_by_its_satellite_doesnt_come_back(make_clock, tmp_path):
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 60, "duration": 600, "label": None, "satellite": "bedroom"},
        {"id": 2, "due_at": now - 90, "duration": 900, "label": None, "satellite": "bedroom"}]}))
    clock = make_clock()

    clock.apply_away("bedroom", rang=[f"timer-1@{int(now - 60)}"], dismissed=[f"timer-2@{int(now - 90)}"])

    restarted = make_clock()
    restarted._tick(time.time())
    assert restarted._missed == [] and restarted.announced == []


def test_three_restarts_in_a_row_note_whatever_was_missed_once(make_clock, tmp_path):
    # A timer and two alarms came due while the brain was off, and another timer was
    # ringing as it went - and it restarts three times before any satellite is back.
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 60, "duration": 600, "label": None, "satellite": "bedroom"}], "ringing": [
        {"id": 2, "due_at": now - 30, "duration": 300, "label": None, "satellite": "bedroom"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 3, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": now - 120, "satellite": "bedroom"},
        {"id": 2, "hour": 8, "minute": 0, "repeat": None, "due_at": now - 180, "satellite": "bedroom"}]}))

    for _ in range(3):
        clock = make_clock()

    assert sorted(clock._occurrence(item) for item in clock._missed) == sorted([
        f"timer-1@{int(now - 60)}", f"timer-2@{int(now - 30)}", f"alarm-1@{int(now - 120)}",
        f"alarm-2@{int(now - 180)}"])
    # The repeating alarm is set for its next occurrence, the once, and the one-off is gone.
    assert list(clock._alarms) == [1] and now < clock._alarms[1]["due_at"] <= now + 25 * 3600
    assert clock._timers == {}
    clock._tick(time.time())
    assert len(clock.announced) == 4


def test_a_repeating_alarm_missed_by_a_brain_lost_as_it_started_is_noted_and_moved_on_once(make_clock,
                                                                                         tmp_path):
    # Lost having noted the alarm as missed in the timers file, but before it moved it
    # on in the alarms file - so the next brain finds it in both.
    now = time.time()
    alarms = json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": now - 120, "satellite": "bedroom"}]})
    (tmp_path / "alarms.json").write_text(alarms)
    make_clock()
    (tmp_path / "alarms.json").write_text(alarms)

    for _ in range(2):
        clock = make_clock()

    assert [clock._occurrence(item) for item in clock._missed] == [f"alarm-1@{int(now - 120)}"]
    assert now < clock._alarms[1]["due_at"] <= now + 25 * 3600
    clock._tick(time.time())
    assert len(clock.announced) == 1
    # Said, and moved on in the alarms file too, so it's never noted again.
    again = make_clock()
    again._tick(time.time())
    assert again._missed == [] and again.announced == []


def test_a_timer_ringing_when_the_assistant_stops_is_reported_as_missed(make_clock, tmp_path):
    # It had already been taken out of the saved file when it started ringing, so a
    # restart mid-ring lost it without a word.
    clock = make_clock()
    clock.set_timer(60)
    clock._tick(time.time() + 61)
    saved = json.loads((tmp_path / "timers.json").read_text())
    assert [timer["duration"] for timer in saved["ringing"]] == [60]

    # Restarting a minute after it went off.
    saved["ringing"][0]["due_at"] = time.time() - 60
    (tmp_path / "timers.json").write_text(json.dumps(saved))
    assert [timer["duration"] for timer in make_clock()._missed] == [60]


def test_one_ringing_item_doesnt_hold_up_another(make_clock):
    # The clock used to play each round itself, so while one item was ringing -
    # an alarm cycle lasts two and a half minutes - nothing else was even checked.
    first_finished = threading.Event()
    seen = {}

    def on_announce(clock, announcement):
        if "first" in announcement["message"]:
            time.sleep(0.5)
            first_finished.set()
        else:
            seen["first_still_ringing"] = not first_finished.is_set()

    clock = make_clock(on_announce=on_announce)
    clock._rounds_on_threads = True
    clock.set_timer(60, label="first")
    clock.set_timer(120, label="second")
    now = time.time()
    clock._tick(now + 61)
    clock._tick(now + 121)

    first_finished.wait(2)
    assert seen == {"first_still_ringing": True}


def test_timers_are_held_until_the_system_clock_is_set(make_clock):
    clock = make_clock()
    clock.set_timer(60)
    clock._tick(clock_module.PLAUSIBLE_TIME_AFTER - 1)
    assert not clock.is_ringing() and clock.announced == []


def test_timer_announcement_can_tell_once_its_been_dismissed(make_clock):
    clock = make_clock()
    clock.set_timer(60)
    clock._tick(time.time() + 61)
    still_wanted = clock.announced[0]["still_wanted"]
    assert still_wanted()
    clock.dismiss()
    # What the assistant checks after waiting for a conversation to finish.
    assert not still_wanted()


def test_alarm_announcement_can_tell_once_its_been_dismissed(make_clock):
    checks = []

    def dismiss_after_first_sound(clock, announcement):
        checks.append(announcement["still_wanted"]())
        clock.dismiss()
        checks.append(announcement["still_wanted"]())

    clock = make_clock(on_announce=dismiss_after_first_sound)
    clock.set_alarm(7, 0)
    for alarm in clock._alarms.values():
        alarm["due_at"] = time.time() - 5
    clock._tick(time.time())
    assert checks == [True, False]
    # Nothing more was played after the dismissal.
    assert len(clock.announced) == 1


def test_an_alarm_rings_in_bursts_which_carry_on_through_its_sound(make_clock):
    # It used to play without a break, at full volume from the first second, which
    # right by the microphone could drown out "Hey Nova, stop".
    def dismiss_after_four(clock, announcement):
        if len(clock.announced) == 4:
            clock.dismiss()

    clock = make_clock(on_announce=dismiss_after_four, alarm_burst=3, alarm_burst_gap=0)
    clock.set_alarm(7, 0)
    for alarm in clock._alarms.values():
        alarm["due_at"] = time.time() - 5
    clock._tick(time.time())

    bursts = clock.announced
    assert bursts[0]["message"].endswith("Time to get up.")
    assert [b["message"] for b in bursts[1:]] == [None, None, None]
    assert [(b["start"], b["length"]) for b in bursts] == [(0.0, 3.0), (3.0, 3.0), (6.0, 3.0), (9.0, 3.0)]
    assert all(b["boost"] for b in bursts)
    assert bursts[0]["level"] == pytest.approx(clock_module.ALARM_START_LEVEL)


@pytest.mark.parametrize("elapsed, level", [(0, 0.3), (15, 0.65), (30, 1.0), (90, 1.0)])
def test_an_alarm_builds_up_to_full_volume(make_clock, elapsed, level):
    assert make_clock(alarm_ramp=30)._alarm_level(elapsed) == pytest.approx(level)


def _ring_a_timer(clock, seconds=60, label=None):
    """Sets a timer and steps the clock past it, leaving it ringing."""
    clock.set_timer(seconds, label=label)
    clock._tick(time.time() + seconds + 1)
    assert clock.is_ringing()


def _ring_an_alarm(clock, repeat=None):
    """Sets a 7am alarm and makes it go off now, leaving it ringing."""
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, repeat)
    for alarm in clock._alarms.values():
        alarm["due_at"] = time.time() - 5
    clock._tick(time.time())
    assert clock.is_ringing()


def test_cancelling_an_alarm_while_a_timer_rings_cancels_the_alarm(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0)
    _ring_a_timer(clock)
    result = clock.cancel_alarm("7am")
    assert result["success"] and result["message"] == "7:00 AM alarm cancelled."
    assert clock.list_alarms()["message"] == "You don't have any alarms set."
    # The timer it had nothing to do with is still going.
    assert clock.is_ringing()


def test_cancelling_a_named_reminder_while_another_timer_rings(make_clock):
    clock = make_clock()
    clock.set_timer(3600, label="pizza")
    _ring_a_timer(clock)
    assert clock.cancel_timer("the pizza reminder")["message"].startswith("Reminder for ")
    assert clock.list_timers()["message"] == "You don't have any timers running."
    assert clock.is_ringing()


def test_cancel_with_no_name_still_dismisses_whats_ringing(make_clock):
    clock = make_clock()
    clock.set_timer(3600, label="pizza")
    _ring_a_timer(clock)
    assert clock.cancel_timer()["message"] == "Okay."
    assert not clock.is_ringing()
    assert len(clock.describe_all()) == 1


def test_cancelling_the_ringing_timer_by_name_dismisses_it(make_clock):
    clock = make_clock()
    _ring_a_timer(clock, label="pasta")
    assert clock.cancel_timer("pasta")["message"] == "Okay."
    assert not clock.is_ringing()


def test_cancelling_them_all_with_one_reminder_running_calls_it_a_reminder(make_clock):
    clock = make_clock()
    clock.set_timer(3600, label="pizza")
    assert clock.cancel_timer(cancel_all=True) == {"success": True, "message": "Reminder cancelled."}
    clock.set_timer(600)
    assert clock.cancel_timer(cancel_all=True) == {"success": True, "message": "Timer cancelled."}
    # Several are cancelled, as one is: never "deleted".
    clock.set_timer(600)
    clock.set_timer(3600, label="pizza")
    assert clock.cancel_timer(cancel_all=True) == {
        "success": True, "message": "All 2 timers and reminders cancelled."}


def test_cancel_all_timers_while_one_rings_stops_everything(make_clock):
    clock = make_clock()
    clock.set_timer(3600, label="pizza")
    _ring_a_timer(clock)
    assert clock.cancel_timer(cancel_all=True)["success"]
    assert not clock.is_ringing()
    assert clock.describe_all() == []


def test_skipping_a_repeating_alarm_the_evening_before_names_the_day_skipped(make_clock, monkeypatch):
    # The usual time to skip one: on a Monday evening, the weekday 7am skipped is
    # Tuesday's, which was called today's - so nobody could tell what had been skipped.
    monday_evening = datetime(2026, 6, 15, 22, 0).timestamp()
    monkeypatch.setattr(clock_module.time, "time", lambda: monday_evening)
    clock = make_clock()
    clock.set_alarm(7, 0, "weekdays")

    asked = clock.cancel_alarm("7am")["message"]
    assert "skip just tomorrow's" in asked and "today" not in asked
    assert clock.cancel_alarm("7am", scope="today")["message"] == \
        "Skipped tomorrow's 7:00 AM alarm. It rings next on Wednesday."
    [alarm] = clock._alarms.values()
    assert alarm["due_at"] == datetime(2026, 6, 17, 7, 0).timestamp()


def test_dismissing_a_ringing_repeating_alarm_keeps_tomorrows(make_clock):
    clock = make_clock()
    _ring_an_alarm(clock, "daily")
    assert clock.cancel_alarm()["message"] == "Okay."
    assert not clock.is_ringing()
    assert clock.list_alarms()["message"] == "One alarm: 7:00 AM alarm, every day."


def test_stopping_a_ringing_alarm_repeating_removes_the_schedule(make_clock):
    clock = make_clock()
    _ring_an_alarm(clock, "daily")
    assert clock.cancel_alarm(scope="all")["message"] == "7:00 AM alarm, every day cancelled."
    assert not clock.is_ringing()
    assert clock.list_alarms()["message"] == "You don't have any alarms set."


# Saying "stop" and friends

@pytest.mark.parametrize("text, dismissal", [
    ("stop", True), ("okay thanks", True), ("Alright, alright.", True), ("yes I heard it", True),
    ("turn off the lights", False), ("no music please", False), ("play Spotify", False),
    ("um", False), ("", False),
    # "Stop" over a ringing timer, as Whisper heard it on the Pi.
    ("It's a little bus stop.", True), ("Okay, that's enough.", True),
    ("Don't stop.", False), ("Stop the music and play something else instead", False),
    # How Moonshine heard "stop" said on its own.
    ("Soap.", True), ("So.", True), ("So what's the weather?", False),
    # Asked after Nova over a patchy reply on 25 Dec, and taken for "stop", so nothing was said.
    ("Um, are you okay", False), ("Are you alright?", False), ("Okay, is that right?", False),
    # But not everything with such words in it is a question.
    ("Okay, that is fine", True), ("Thanks, that is it", True),
    ("Can you be quiet", True), ("Is it done, okay, stop", True),
])
def test_looks_like_dismissal(text, dismissal):
    assert Clock.looks_like_dismissal(text) is dismissal


# Answers to "shall I turn that reminder off?" - True to turn it off, False to leave
# it, None for anything which isn't a clear answer.
@pytest.mark.parametrize("text, answer", [
    ("Yes.", True), ("yes please", True), ("Yeah, go on.", True), ("Yep.", True), ("Sure.", True),
    ("Okay.", True), ("Turn it off.", True), ("Alright, thanks.", True), ("Go on then.", True),
    # A plain "yes" wins over a "don't" or "not" elsewhere in the answer.
    ("Yes, I don't need it any more.", True), ("Yeah, I'm not going to forget now.", True),
    ("Why not?", True), ("Yes, don't bother keeping it going.", True),
    ("No.", False), ("Nope.", False), ("Nah, keep it.", False), ("No thanks.", False),
    ("Leave it.", False), ("Not now.", False), ("Later.", False), ("Don't turn it off.", False),
    ("Okay, leave it.", False), ("No, turn it off later.", False), ("Keep it going.", False),
    ("Never mind.", False), ("No, I'm still doing it.", False),
    # Both at once, or neither, isn't an answer - it's handled as a fresh request.
    ("Yeah, no.", None), ("What's the weather?", None), ("Play some music.", None), ("", None),
])
def test_answer_to_offer(text, answer):
    assert Clock.answer_to_offer(text) is answer


# Alarms

def test_alarm_next_occurrence_respects_weekdays(make_clock):
    saturday = datetime(2026, 10, 17, 12, 0).timestamp()
    due = datetime.fromtimestamp(make_clock()._next_occurrence(7, 0, "weekdays", after=saturday))
    assert (due.weekday(), due.hour, due.minute) == (0, 7, 0)


def test_a_one_off_alarm_says_which_day_it_rings(make_clock, monkeypatch):
    # "7:00 AM alarm." alone left a wrong first ring unheard until it happened.
    monday_evening = datetime(2026, 6, 15, 22, 0).timestamp()
    monkeypatch.setattr(clock_module.time, "time", lambda: monday_evening)
    clock = make_clock()
    assert clock.set_alarm(7, 0)["message"] == "7:00 AM alarm, tomorrow."
    assert clock.set_alarm(23, 30)["message"] == "11:30 PM alarm, today."
    # Named by the night it ends, as everywhere else.
    assert clock.set_alarm(0, 0)["message"] == "midnight alarm, tonight."


def test_set_alarm_and_describe(make_clock):
    clock = make_clock()
    assert clock.set_alarm(7, 0, "weekdays")["message"] == "7:00 AM alarm, every weekday."
    assert clock.list_alarms()["message"] == "One alarm: 7:00 AM alarm, every weekday."


def test_alarms_are_saved(make_clock, tmp_path):
    clock = make_clock()
    clock.set_alarm(6, 30, "daily")
    saved = json.loads((tmp_path / "alarms.json").read_text())
    assert saved["alarms"][0]["hour"] == 6 and saved["alarms"][0]["repeat"] == "daily"


@pytest.mark.parametrize("given, stored", [
    (None, None), ("", None),
    ("daily", "daily"), ("every day", "daily"), ("everyday", "daily"),
    ("weekdays", "weekdays"), ("weekends", "weekends"),
    ("mon, wed", ["monday", "wednesday"]),
    ("mondays and wednesdays", ["monday", "wednesday"]),
    ("Tues & Thurs", ["tuesday", "thursday"]),
    (["friday", "monday"], ["monday", "friday"]),
    (["monday", "tuesday", "wednesday", "thursday", "friday"], "weekdays"),
    (["saturday", "sunday"], "weekends"),
    ("every saturday", ["saturday"]),
])
def test_parse_repeat(given, stored):
    assert parse_repeat(given) == stored


@pytest.mark.parametrize("given", ["funday", "custom", "mon, someday", 7])
def test_parse_repeat_rejects_what_it_cant_read(given):
    with pytest.raises(ValueError):
        parse_repeat(given)


def test_set_alarm_reads_spoken_repeat_patterns(make_clock):
    clock = make_clock()
    assert clock.set_alarm(7, 0, "every day")["message"] == "7:00 AM alarm, every day."
    assert clock.set_alarm(6, 30, "mon, wed")["message"] == "6:30 AM alarm, every Monday and Wednesday."
    assert clock._alarms[2]["repeat"] == ["monday", "wednesday"]


def test_set_alarm_asks_when_it_cant_read_the_days(make_clock):
    clock = make_clock()
    result = clock.set_alarm(7, 0, "custom")
    assert not result["success"] and result["message"].endswith("?")
    assert clock.list_alarms()["message"] == "You don't have any alarms set."


def test_custom_days_alarm_skips_other_days(make_clock):
    tuesday = datetime(2026, 10, 20, 12, 0).timestamp()
    due = datetime.fromtimestamp(make_clock()._next_occurrence(7, 0, ["monday", "wednesday"], after=tuesday))
    assert due.strftime("%A") == "Wednesday"


def test_alarm_saved_with_an_old_style_repeat_still_repeats(make_clock, tmp_path):
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": ["every day"], "due_at": time.time() + 3600}]}))
    assert make_clock().list_alarms()["message"] == "One alarm: 7:00 AM alarm, every day."


def _stop_on_first_sound(clock, announcement):
    """An announcer which acts like the user saying "stop" as soon as anything sounds."""
    clock.dismiss()


def _make_due(clock, seconds_ago=5):
    """Moves every alarm's due time into the recent past, as if it had just come round."""
    for alarm in clock._alarms.values():
        alarm["due_at"] = time.time() - seconds_ago
    with clock._lock:
        clock._save_alarms()


def test_repeating_alarm_survives_a_restart_while_ringing(make_clock, tmp_path):
    saved_while_ringing = []

    def restart_mid_ring(clock, announcement):
        # Reads the file while it's ringing - exactly what a restart at this moment would load.
        saved_while_ringing.append(json.loads((tmp_path / "alarms.json").read_text())["alarms"])
        clock.dismiss()

    clock = make_clock(on_announce=restart_mid_ring)
    clock.set_alarm(7, 0, "daily")
    _make_due(clock)
    clock._tick(time.time())

    # Already moved on to tomorrow in the file, before anything was dismissed or rang out.
    saved = saved_while_ringing[0]
    assert len(saved) == 1 and saved[0]["due_at"] > time.time()

    restarted = make_clock()
    assert restarted.list_alarms()["message"] == "One alarm: 7:00 AM alarm, every day."


def test_one_off_alarm_is_removed_once_it_goes_off(make_clock):
    clock = make_clock(on_announce=_stop_on_first_sound)
    clock.set_alarm(7, 0)
    _make_due(clock)
    clock._tick(time.time())
    assert clock.list_alarms()["message"] == "You don't have any alarms set."


def test_one_off_alarm_missed_while_off_is_reported_not_moved_to_tomorrow(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0)
    _make_due(clock, seconds_ago=600)

    restarted = make_clock()
    assert restarted.list_alarms()["message"] == "You don't have any alarms set."
    restarted._tick(time.time())
    assert restarted.announced[0]["message"] == "While I was off: your 7:00 AM alarm. That was 10 minutes ago."

    # Only mentioned the once, even after another restart.
    again = make_clock()
    again._tick(time.time())
    assert again.announced == []


def test_repeating_alarm_missed_while_off_carries_on(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, "daily")
    _make_due(clock, seconds_ago=600)

    restarted = make_clock()
    assert next(iter(restarted._alarms.values()))["due_at"] > time.time()
    restarted._tick(time.time())
    assert restarted.announced[0]["message"].startswith("While I was off: your 7:00 AM alarm, every day.")


def test_unanswered_alarm_shows_up_as_missed(make_clock):
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock.alarm_max_cycles = 1
    clock.set_alarm(7, 0)
    _make_due(clock)
    clock._tick(time.time())
    assert not clock.is_ringing()
    assert clock.missed()["message"].startswith("You missed 7:00 AM alarm, ")


def test_a_reminder_nobody_answers_is_passed_on_once_it_stops_ringing(make_clock):
    # So it can be sent to the user's phone - see the brain's _unanswered.
    unanswered = []
    clock = make_clock(on_unanswered=lambda timer, kind, satellite: unanswered.append((timer["label"], kind)))
    clock.set_timer(60, label="take the bins out")
    now = time.time()
    clock._tick(now + 61)
    assert clock.is_ringing() and unanswered == []

    # As if it had rung for the five minutes a reminder's allowed.
    clock._ringing[0]["give_up_at"] = 0
    clock._tick(now + 1000)

    assert not clock.is_ringing()
    assert unanswered == [("take the bins out", "clock")]


def test_a_dismissed_reminder_isnt_passed_on(make_clock):
    unanswered = []
    clock = make_clock(on_unanswered=lambda timer, kind, satellite: unanswered.append(timer))
    clock.set_timer(60, label="take the bins out")
    clock._tick(time.time() + 61)
    clock.dismiss()
    assert unanswered == []


def test_a_reminder_which_rings_out_is_taken_out_of_its_satellites_copy(make_clock):
    # It used to stop ringing without on_change hearing, so the satellite's copy kept
    # it - and a satellite which lost the brain in the next few minutes rang it again.
    copies = []
    clock = make_clock(on_change=lambda: copies.append(clock.copy_for("bedroom")))
    clock.set_timer(60, label="take the bins out", satellite="bedroom")
    now = time.time()
    clock._tick(now + 61)
    assert [entry["kind"] for entry in copies[-1]] == ["timer"]

    # As if it had rung for the five minutes a reminder's allowed.
    clock._ringing[0]["give_up_at"] = 0
    clock._tick(now + 1000)
    assert not clock.is_ringing()
    assert copies[-1] == []


# The settings page

def test_whats_set_is_listed_soonest_first_by_the_names_nova_uses(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="take the bins out")
    clock.set_timer(60)
    clock.set_alarm(7, 0, repeat="weekdays")
    overview = clock.overview()

    assert [timer["name"] for timer in overview["timers"]] == ["1 minute timer", "take the bins out reminder"]
    assert overview["alarms"][0]["name"] == "7:00 AM alarm, every weekday"


def test_one_can_be_removed_by_its_id(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="take the bins out")
    clock.set_alarm(7, 0)
    overview = clock.overview()

    assert clock.remove("timer", overview["timers"][0]["id"])["message"] == "Removed the take the bins out reminder."
    assert clock.remove("alarm", overview["alarms"][0]["id"])["success"]
    assert clock.overview() == {"timers": [], "alarms": []}
    # Twice is once too many.
    assert clock.remove("alarm", overview["alarms"][0]["id"])["success"] is False


def test_undo_puts_back_the_same_alarm(make_clock):
    told = []
    clock = make_clock(on_change=lambda: told.append(len(clock.copy_for("bedroom"))))
    clock.set_alarm(7, 0, repeat="weekdays", satellite="bedroom")
    alarm_id = clock.overview()["alarms"][0]["id"]
    before = dict(clock._alarms[alarm_id])

    removed = clock.remove("alarm", alarm_id)["removed"]
    assert removed == before and clock.overview()["alarms"] == []
    # A copy, which nothing the clock does afterwards can change.
    assert removed is not before

    told.clear()
    result = clock.put_back("alarm", removed)
    assert result == {"success": True, "message": "Put back the 7:00 AM alarm, every weekday."}
    assert clock._alarms[alarm_id] == before
    # The satellite is sent its copy again, with the alarm in it.
    assert len(told) == 1 and told[0] > 0
    # Saved, so it's there after a restart too.
    assert make_clock()._alarms[alarm_id] == before


def test_undo_puts_back_the_same_timer_or_reminder(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="take the pizza out", satellite="kitchen")
    clock.set_timer(300, satellite="bedroom")
    for timer in clock.overview()["timers"]:
        before = dict(clock._timers[timer["id"]])
        removed = clock.remove("timer", timer["id"])["removed"]
        assert clock.put_back("timer", removed)["success"]
        assert clock._timers[timer["id"]] == before
    # Put back a second time, the reminder would be two of the same name due in the
    # same minute - so it clashes with itself, rather than being there twice.
    result = clock.put_back("timer", removed)
    assert not result["success"] and result["message"].startswith("You already have a take the pizza out reminder for ")
    assert len(clock._timers) == 2


def test_a_timer_whose_time_has_passed_isnt_put_back(make_clock):
    passed = {"success": False, "message": "Its time has passed, so it isn't put back."}
    clock = make_clock()
    clock.set_timer(60, label="take the pizza out")
    removed = clock.remove("timer", clock.overview()["timers"][0]["id"])["removed"]
    assert clock.put_back("timer", removed, now=removed["due_at"] + 1) == passed

    # A one-off alarm likewise, which would otherwise ring straight away.
    clock.set_alarm(7, 0)
    removed = clock.remove("alarm", clock.overview()["alarms"][0]["id"])["removed"]
    assert clock.put_back("alarm", removed, now=removed["due_at"]) == passed
    assert clock.overview() == {"timers": [], "alarms": []}
    clock._tick(removed["due_at"] + 1)
    assert clock.announced == []


def test_a_repeating_alarm_comes_back_at_its_next_time(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, repeat="daily", satellite="bedroom")
    removed = clock.remove("alarm", clock.overview()["alarms"][0]["id"])["removed"]
    # Undone half a minute after it would have rung.
    now = removed["due_at"] + 30
    assert clock.put_back("alarm", removed, now=now)["success"]

    due = datetime.fromtimestamp(clock._alarms[removed["id"]]["due_at"])
    was = datetime.fromtimestamp(removed["due_at"])
    assert (due.date(), due.hour, due.minute) == (was.date() + timedelta(days=1), 7, 0)
    # So it doesn't ring now.
    clock._tick(now)
    assert clock.announced == []


def test_an_alarm_clashing_with_one_set_since_isnt_put_back(make_clock, monkeypatch):
    clock = make_clock()
    clock.set_alarm(7, 0, repeat="weekdays")
    removed = clock.remove("alarm", clock.overview()["alarms"][0]["id"])["removed"]
    clock.set_alarm(7, 0, repeat="daily")
    assert clock.put_back("alarm", removed) == {"success": False,
                                                "message": "You already have a 7:00 AM alarm, every day."}
    assert len(clock._alarms) == 1

    # A timer likewise - set at the start of a minute, as in the test for two set at once.
    start_of_minute = time.time() // 60 * 60
    monkeypatch.setattr(clock_module.time, "time", lambda: start_of_minute)
    clock.set_timer(600)
    removed = clock.remove("timer", clock.overview()["timers"][0]["id"])["removed"]
    clock.set_timer(601)
    result = clock.put_back("timer", removed)
    assert not result["success"] and result["message"].startswith("You already have a 10 minute and 1 second timer for ")
    assert len(clock._timers) == 1


def test_one_put_back_under_an_id_taken_since_gets_a_new_one(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="feed the cat")
    removed = clock.remove("timer", 1)["removed"]
    # As it never is but by hand, as ids are never given twice.
    clock._timers[1] = {**removed, "label": "something else"}
    assert clock.put_back("timer", removed)["success"]
    assert clock._timers[2] == {**removed, "id": 2} and clock._next_id == 3


# Satellites

def test_a_timer_rings_on_the_satellite_it_was_set_from(make_clock):
    unanswered = []
    clock = make_clock(on_unanswered=lambda timer, kind, satellite: unanswered.append(satellite))
    clock.set_timer(60, satellite="bedroom")
    now = time.time()
    clock._tick(now + 61)
    assert clock.announced[0]["satellite"] == "bedroom"

    # As if it had rung for the ten minutes a timer's allowed, with nobody there.
    clock._ringing[0]["give_up_at"] = 0
    clock._tick(now + 1000)
    assert unanswered == ["bedroom"]


def test_an_alarm_rings_on_the_satellite_it_was_set_from(make_clock):
    clock = make_clock(on_announce=_stop_on_first_sound)
    clock.set_alarm(7, 0, satellite="bedroom")
    _make_due(clock)
    clock._tick(time.time())
    assert [announcement["satellite"] for announcement in clock.announced] == ["bedroom"]


def test_a_reminder_named_afterwards_rings_where_it_was_asked_for(make_clock):
    clock = make_clock()
    clock.set_timer(1200, is_reminder=True, satellite="bedroom")
    clock.name_pending_reminder("walk the dogs")
    assert [timer["satellite"] for timer in clock._timers.values()] == ["bedroom"]


def test_the_copy_holds_each_occurrence_within_a_week(make_clock, monkeypatch):
    # A Wednesday noon in June, well away from the clocks changing, so the week
    # ahead is seven whole days.
    wednesday = datetime(2026, 6, 10, 12, 0).timestamp()
    monkeypatch.setattr(clock_module.time, "time", lambda: wednesday)
    clock = make_clock()
    clock.set_alarm(7, 0, "weekdays", satellite="bedroom")
    clock.set_timer(600, satellite="bedroom")
    clock.set_timer(1200, label="pizza", satellite="bedroom")
    # One rings somewhere else, and the other after the week's out.
    clock.set_timer(900, satellite="kitchen")
    clock.set_timer(8 * 86400, satellite="bedroom")

    copy = clock.copy_for("bedroom")
    alarms = [entry for entry in copy if entry["kind"] == "alarm"]
    assert [(datetime.fromtimestamp(alarm["due"]).weekday(), datetime.fromtimestamp(alarm["due"]).hour)
            for alarm in alarms] == [(3, 7), (4, 7), (0, 7), (1, 7), (2, 7)]
    assert all(alarm["id"] == f"alarm-1@{int(alarm['due'])}" and alarm["sound"] == "alarm_sound.wav"
               for alarm in alarms)
    # Timer 1 isn't alarm 1, though they're numbered the same.
    assert [entry for entry in copy if entry["kind"] == "timer"] == [
        {"id": f"timer-1@{int(wednesday) + 600}", "due": wednesday + 600, "kind": "timer", "sound": "timer_beep.wav"},
        {"id": f"timer-2@{int(wednesday) + 1200}", "due": wednesday + 1200, "kind": "timer",
         "sound": "announcement_sound.wav"}]
    assert [entry["due"] for entry in copy] == sorted(entry["due"] for entry in copy)
    assert [entry["due"] for entry in clock.copy_for("kitchen")] == [wednesday + 900]


def test_what_was_dismissed_while_away_doesnt_ring_again(make_clock):
    clock = make_clock()
    clock.set_timer(60, label="pizza", satellite="bedroom")
    clock.set_timer(120, label="bins", satellite="bedroom")
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    copy = clock.copy_for("bedroom")
    pizza, bins = [entry["id"] for entry in copy if entry["kind"] == "timer"]
    first, second = [entry for entry in copy if entry["kind"] == "alarm"][:2]

    # Another satellite's report has nothing to do with these.
    clock.apply_away("kitchen", rang=[pizza], dismissed=[pizza])
    assert len(clock._timers) == 2

    # The pizza timer and the alarm were dismissed there. The bins reminder only
    # rang, with nobody there to answer it, so it's left to ring here.
    clock.apply_away("bedroom", rang=[pizza, bins, first["id"]], dismissed=[pizza, first["id"]])

    assert [timer["label"] for timer in clock._timers.values()] == ["bins"]
    assert clock._alarms[1]["due_at"] == second["due"]
    clock._tick(time.time() + 121)
    assert {announcement["message"] for announcement in clock.announced} == {"This is a reminder: bins"}


def test_what_was_dismissed_while_away_stops_ringing_here_too(make_clock):
    # The brain rings them as well while the satellite can't be reached, so they're
    # still going when it comes back and says they were dismissed.
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock.set_timer(60, satellite="bedroom")
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    _make_due(clock)
    rang = [entry["id"] for entry in clock.copy_for("bedroom")][:2]
    clock._tick(time.time() + 61)
    assert len(clock._ringing) == 2

    clock.apply_away("bedroom", rang=rang, dismissed=rang)
    assert not clock.is_ringing()


def test_changes_are_told_to_on_change(make_clock, tmp_path):
    told = []

    def on_change():
        # Only once the change is saved, and with the lock let go - the brain asks
        # straight back for each satellite's copy.
        saved = json.loads((tmp_path / "timers.json").read_text())
        told.append((len(saved["timers"]), clock._lock.locked()))

    clock = make_clock(on_change=on_change)
    clock.set_timer(60, satellite="bedroom")
    assert told == [(1, False)]

    clock.set_timer(600, satellite="bedroom")
    clock.set_alarm(7, 0, satellite="bedroom")
    clock.remove("timer", 2)
    clock.cancel_alarm("7am")
    clock._tick(time.time() + 61)
    clock.dismiss()
    clock.set_timer(600)
    clock.move_satellite(None, "bedroom")
    clock.apply_away("bedroom", rang=[], dismissed=[clock.copy_for("bedroom")[0]["id"]])
    assert len(told) == 10

    # Nothing changed, so there's nothing to tell.
    clock.set_alarm(25, 0)
    clock.cancel_timer()
    clock.dismiss()
    clock.move_satellite(None, "bedroom")
    clock.apply_away("bedroom", rang=[], dismissed=["timer-1@0"])
    assert len(told) == 10
    assert not any(locked for _, locked in told)


def test_entries_from_before_satellites_are_given_to_the_default(make_clock, tmp_path):
    # Saved before there were satellites, one of them without an id at all.
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 2, "due_at": time.time() + 600, "duration": 600, "label": None},
        {"due_at": time.time() + 1200, "duration": 1200, "label": "pizza"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": _at(7, 0, days_ahead=1)}]}))
    clock = make_clock()
    # The id it was given is saved, so its copy's ids still mean it after a restart.
    assert [timer.get("id") for timer in json.loads((tmp_path / "timers.json").read_text())["timers"]] == [2, 3]

    clock.set_timer(1800, satellite="kitchen")
    assert clock.move_satellite(None, "pi") == 3
    assert clock.move_satellite(None, "pi") == 0

    restarted = make_clock()
    assert [timer["name"] for timer in restarted.overview("pi")["timers"]] == ["10 minute timer", "pizza reminder"]
    assert [timer["name"] for timer in restarted.overview("kitchen")["timers"]] == ["30 minute timer"]
    assert len(restarted.overview("pi")["alarms"]) == 1 and restarted.overview("kitchen")["alarms"] == []
    assert sorted(timer["id"] for timer in restarted.overview()["timers"]) == [2, 3, 4]


def test_an_occurrence_id_survives_the_alarm_moving_on(make_clock, monkeypatch):
    # A minute before a daily 7am alarm, on a June morning well away from the clocks changing.
    before = datetime(2026, 6, 10, 6, 59).timestamp()
    monkeypatch.setattr(clock_module.time, "time", lambda: before)
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    first, second, third = [entry["id"] for entry in clock.copy_for("bedroom")][:3]

    # It rings, and is moved on to tomorrow straight away, but the copy still
    # names both by the same ids.
    clock._tick(before + 60)
    assert [entry["id"] for entry in clock.copy_for("bedroom")][:2] == [first, second]

    # So the satellite dismissing today's stops what's ringing, and dismissing
    # tomorrow's moves the alarm on to the day after.
    clock.apply_away("bedroom", rang=[first], dismissed=[first])
    assert not clock.is_ringing()
    clock.apply_away("bedroom", rang=[second], dismissed=[second])
    assert clock.copy_for("bedroom")[0]["id"] == third


def test_what_rings_now_stays_in_the_copy(make_clock):
    # The brain sends a fresh copy the moment something starts ringing. If the
    # link drops part way through, the satellite carries on from that copy.
    copies = []
    clock = make_clock(on_change=lambda: copies.append(clock.copy_for("bedroom")))
    clock.set_timer(60, label="pizza", satellite="bedroom")
    occurrence = copies[-1][0]["id"]
    now = time.time()
    clock._tick(now + 61)
    assert copies[-1] == [{"id": occurrence, "due": now + 61, "kind": "timer", "sound": "announcement_sound.wav"}]

    clock.dismiss()
    assert copies[-1] == []


def test_a_dismissal_reported_late_stops_the_ringing_and_the_reminder(make_clock):
    # Both rang on the satellite and were dismissed there, while the brain, unable
    # to reach it, rang them too - and one has rung out here, unanswered, by the
    # time the satellite reports back.
    unanswered = []
    clock = make_clock(on_unanswered=lambda timer, kind, satellite: unanswered.append(timer["label"]))
    clock.set_timer(60, label="take the bins out", satellite="bedroom")
    clock.set_timer(120, label="feed the cat", satellite="bedroom")
    bins, cat = [entry["id"] for entry in clock.copy_for("bedroom")]
    now = time.time()
    clock._tick(now + 121)
    next(entry for entry in clock._ringing if entry["timer"]["label"] == "feed the cat")["give_up_at"] = 0
    clock._tick(now + 200)
    assert unanswered == ["feed the cat"]

    clock.apply_away("bedroom", rang=[bins, cat], dismissed=[bins, cat])

    assert not clock.is_ringing()
    clock._tick(now + 10000)
    # The bins reminder never rang out, so it never went to the phone.
    assert unanswered == ["feed the cat"]
    assert clock.missed()["message"] == "You haven't missed anything."


def test_what_rang_while_away_isnt_announced_as_missed(make_clock, tmp_path):
    # The brain was off while all three came due. The satellite rang two of them
    # from its copy - which had stopped by the time it was back, unanswered - so only
    # the third is worth a "While I was off".
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 60, "duration": 600, "label": None, "satellite": "bedroom"},
        {"id": 2, "due_at": now - 90, "duration": 900, "label": None, "satellite": "bedroom"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": now - 120, "satellite": "bedroom"}]}))
    clock = make_clock()
    assert len(clock._missed) == 3

    clock.apply_away("bedroom", rang=[f"timer-1@{int(now - 60)}", f"alarm-1@{int(now - 120)}"], dismissed=[],
                     ringing=[])
    clock._tick(time.time())
    assert len(clock.announced) == 1
    assert clock.announced[0]["message"].startswith("While I was off: your 15 minutes timer.")
    assert not clock.is_ringing()


def test_what_was_still_ringing_while_away_rings_on_here(make_clock, tmp_path):
    # The brain restarted as they came due, so missed them, while the satellite rang
    # them from its copy - and they were still ringing as it reached the brain again.
    # It stops ringing them then, for the brain to take over, which only rang what it
    # was ringing itself: nothing, so the alarm went quiet half a minute in.
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 30, "duration": 600, "label": None, "satellite": "bedroom"},
        {"id": 2, "due_at": now - 40, "duration": 900, "label": None, "satellite": "bedroom"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": None, "due_at": now - 30, "satellite": "bedroom"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    timer, dismissed, alarm = f"timer-1@{int(now - 30)}", f"timer-2@{int(now - 40)}", f"alarm-1@{int(now - 30)}"

    # Another satellite's report has nothing to do with them.
    clock.apply_away("kitchen", rang=[timer], dismissed=[], ringing=[timer])
    assert not clock.is_ringing()
    # One dismissed there isn't rung here, whatever else is said of it.
    clock.apply_away("bedroom", rang=[timer, dismissed, alarm], dismissed=[dismissed],
                     ringing=[timer, dismissed, alarm])

    assert clock._missed == []
    assert sorted(entry["timer"]["id"] for entry in clock._ringing) == [1, 1]
    messages = [announcement["message"] for announcement in clock.announced]
    assert messages[0] == "Timer for 10 minutes." and messages[1].endswith("Time to get up.")
    assert len(messages) == 2 and {announcement["satellite"] for announcement in clock.announced} == {"bedroom"}
    # Nor is either said to have been missed.
    clock._tick(time.time())
    assert len(clock.announced) == 2
    # Both are in the satellite's copy, for if it loses the brain again.
    assert {timer, alarm} <= {entry["id"] for entry in clock.copy_for("bedroom")}


def test_whats_missed_waits_until_its_satellite_can_hear_it(make_clock, tmp_path):
    # The brain was off as both came due, and neither satellite is back to say what it
    # rang from its copy meanwhile - so neither can be told yet what it missed.
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 60, "duration": 600, "label": None, "satellite": "bedroom"},
        {"id": 2, "due_at": now - 90, "duration": 900, "label": None, "satellite": "kitchen"}]}))
    back = set()
    clock = make_clock(can_hear=lambda satellite: satellite in back)
    clock._tick(time.time())
    assert clock.announced == []

    back.add("bedroom")
    clock._tick(time.time())
    clock._tick(time.time())
    assert [entry["satellite"] for entry in clock.announced] == ["bedroom"]
    # The kitchen's is still kept for it.
    clock.apply_away("kitchen", rang=[f"timer-2@{int(now - 90)}"], dismissed=[])
    back.add("kitchen")
    clock._tick(time.time())
    assert len(clock.announced) == 1


def test_whats_held_past_the_grace_is_kept_as_missed_rather_than_said(make_clock, tmp_path, monkeypatch):
    # The brain was off as both came due, and the kitchen was away for hours after - so
    # once it was back, a long-running brain said "That was 5 hours ago". Past the grace
    # by then, they're what the user can ask they missed instead.
    due = time.time() - 60
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": due, "duration": 600, "label": "pasta", "satellite": "kitchen"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": None, "due_at": due, "satellite": "kitchen"}]}))
    back = set()
    clock = make_clock(can_hear=lambda satellite: satellite in back)
    later = due + 5 * 3600

    # Still kept while the kitchen's away, as it may yet say it rang them itself.
    clock._tick(later)
    assert len(clock._missed) == 2 and clock.announced == []

    back.add("kitchen")
    clock._tick(later)
    assert clock.announced == [] and clock._missed == []
    # Let go of in the file as well, so a restart doesn't say them either.
    assert make_clock()._missed == []
    monkeypatch.setattr(time, "time", lambda: later)
    assert clock.missed()["message"] == "You missed pasta reminder, 5 hours ago; 7:00 AM alarm, 5 hours ago."


def test_whats_held_past_the_grace_is_passed_on_as_unanswered_and_logged(make_clock, tmp_path, caplog):
    # Kept only in memory, it was lost with a restart of the brain, or cleared unheard by
    # any dismiss there - so it's passed on as one that rang out unanswered is.
    due = time.time() - 60
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": due, "duration": 600, "label": "pasta", "satellite": "kitchen"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": None, "due_at": due, "satellite": "kitchen"}]}))
    unanswered = []
    clock = make_clock(can_hear=lambda satellite: True,
                       on_unanswered=lambda item, kind, satellite: unanswered.append((item.get("label"), kind,
                                                                                      satellite)))
    with caplog.at_level(logging.INFO, logger="voice_assistant.clock"):
        clock._tick(due + 5 * 3600)

    assert sorted(unanswered, key=str) == sorted([("pasta", "clock", "kitchen"), (None, "alarm", "kitchen")], key=str)
    assert "Kept 2 missed while their satellite was away" in caplog.text
    assert clock.announced == [] and "pasta reminder" in clock.missed()["message"]
    # Passing it on going wrong never stops the clock.
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": due, "duration": 600, "label": "pasta", "satellite": "kitchen"}]}))
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 1, "alarms": []}))

    def broken(item, kind, satellite):
        raise RuntimeError("ntfy's gone")

    clock = make_clock(can_hear=lambda satellite: True, on_unanswered=broken)
    clock._tick(due + 5 * 3600)
    assert "pasta reminder" in clock.missed()["message"]


def test_whats_held_past_the_grace_goes_to_the_phone_with_its_satellite_still_away(make_clock, tmp_path):
    # Missed while the brain was off, a reminder for a satellite which stayed away (a Mac
    # asleep all day) reached the phone only when it next connected, however late - and
    # never, if it didn't.
    due = time.time() - 60
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": due, "duration": 600, "label": "pasta", "satellite": "kitchen"}]}))
    unanswered = []
    back = set()

    def made():
        return make_clock(can_hear=lambda satellite: satellite in back,
                          on_unanswered=lambda item, kind, satellite: unanswered.append((item["label"], satellite)))

    clock = made()
    clock._tick(due + 1800)
    assert unanswered == []
    clock._tick(due + 3700)
    clock._tick(due + 3800)
    assert unanswered == [("pasta", "kitchen")]
    # Still kept for the kitchen, to say it rang it or to be missed there - but passed on
    # once, through a restart and the kitchen's coming back alike.
    assert len(clock._missed) == 1
    made()._tick(due + 4000)
    back.add("kitchen")
    clock._tick(due + 4000)
    assert unanswered == [("pasta", "kitchen")]
    assert "pasta reminder" in clock.missed()["message"]


# A satellite's report, applied twice - as one is when the brain has saved it, but the
# connection drops before the satellite hears so, and it says it all again.

def test_a_timer_dismissed_while_away_and_told_twice_is_just_gone(make_clock):
    clock = make_clock()
    clock.set_timer(60, label="pizza", satellite="bedroom")
    clock.set_timer(120, label="bins", satellite="bedroom")
    pizza = clock.copy_for("bedroom")[0]["id"]

    for _ in range(2):
        clock.apply_away("bedroom", rang=[pizza], dismissed=[pizza])

    assert [timer["label"] for timer in clock._timers.values()] == ["bins"]


def test_a_one_off_alarm_dismissed_while_away_and_told_twice_is_just_gone(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, satellite="bedroom")
    clock.set_alarm(8, 0, satellite="bedroom")
    seven = next(entry["id"] for entry in clock.copy_for("bedroom") if entry["id"].startswith("alarm-1@"))

    for _ in range(2):
        clock.apply_away("bedroom", rang=[seven], dismissed=[seven])

    assert [alarm["hour"] for alarm in clock._alarms.values()] == [8]


def test_a_repeating_alarm_dismissed_while_away_and_told_twice_moves_on_once(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    first, second = [entry["id"] for entry in clock.copy_for("bedroom")][:2]

    for _ in range(2):
        clock.apply_away("bedroom", rang=[first], dismissed=[first])

    assert clock.copy_for("bedroom")[0]["id"] == second


def test_what_rang_while_away_and_is_told_twice_still_isnt_announced_as_missed(make_clock, tmp_path):
    now = time.time()
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": now - 60, "duration": 600, "label": None, "satellite": "bedroom"},
        {"id": 2, "due_at": now - 90, "duration": 900, "label": None, "satellite": "bedroom"}]}))
    clock = make_clock()

    for _ in range(2):
        clock.apply_away("bedroom", rang=[f"timer-1@{int(now - 60)}"], dismissed=[], ringing=[])
    clock._tick(time.time())

    assert len(clock.announced) == 1
    assert clock.announced[0]["message"].startswith("While I was off: your 15 minutes timer.")


def test_a_report_which_cant_be_saved_isnt_taken_as_settled(make_clock, tmp_path, monkeypatch):
    # The brain's disk full, say. It went on as if it had saved it, so the satellite was
    # told it was settled and forgot it - and the brain, restarted, had lost it.
    now = time.time()
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": None, "due_at": now - 30, "satellite": "bedroom"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    alarm = f"alarm-1@{int(now - 30)}"
    save_json = clock_module.storage.save_json

    def full(path, data):
        if path == clock_module.TIMERS_FILE:
            raise OSError("No space left on device")
        save_json(path, data)

    monkeypatch.setattr(clock_module.storage, "save_json", full)
    with pytest.raises(OSError):
        clock.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])
    # Rung here all the same, while the satellite, never told it's settled, rings on.
    assert clock.is_ringing("bedroom")
    # Told again, with nothing more to change, it still hasn't been saved.
    with pytest.raises(OSError):
        clock.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])

    # Once it can be, it is, and it's taken as settled.
    monkeypatch.setattr(clock_module.storage, "save_json", save_json)
    clock.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])
    saved = json.loads((tmp_path / "timers.json").read_text())
    assert [clock._occurrence(item) for item in saved["ringing"]] == [alarm] and saved["missed"] == []
    assert len(clock._ringing) == 1


def test_a_report_of_nothing_is_settled_though_an_earlier_save_failed(make_clock, monkeypatch):
    # A kitchen timer and alarm set while the brain's disk was full, say. Every satellite
    # reaching the brain after that was hung up on, though one which reported nothing
    # has nothing to forget once it's settled - so Nova was unusable until the disk was
    # freed.
    clock = make_clock()

    def full(path, data):
        raise OSError("No space left on device")

    monkeypatch.setattr(clock_module.storage, "save_json", full)
    clock.set_timer(600, satellite="kitchen")
    clock.set_alarm(7, 0, satellite="kitchen")
    assert clock._timers_unsaved and clock._alarms_unsaved

    clock.apply_away("bedroom", rang=[], dismissed=[], ringing=[])


def _still_ringing_as_the_brain_came_back(make_clock, tmp_path):
    """
    A clock restarted as an alarm came due, which its satellite was still ringing as it
    reached the brain again.

    Returns:
        The clock, and the id the satellite knows the alarm by.
    """
    now = time.time()
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": None, "due_at": now - 30, "satellite": "bedroom"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    return clock, f"alarm-1@{int(now - 30)}"


def test_what_was_still_ringing_while_away_and_is_told_twice_rings_once(make_clock, tmp_path):
    clock, alarm = _still_ringing_as_the_brain_came_back(make_clock, tmp_path)

    for _ in range(2):
        clock.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])

    assert len(clock._ringing) == 1
    assert len(clock.announced) == 1 and clock.announced[0]["message"].endswith("Time to get up.")


def test_what_was_still_ringing_while_away_rings_once_on_a_brain_restarted_before_saying_it_has_it(
        make_clock, tmp_path):
    # Saved as ringing by the first, so the restarted brain rings it - once.
    clock, alarm = _still_ringing_as_the_brain_came_back(make_clock, tmp_path)
    clock.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])

    restarted = make_clock()
    restarted.alarm_ring_duration = 0
    restarted.apply_away("bedroom", rang=[alarm], dismissed=[], ringing=[alarm])
    restarted._tick(time.time())

    assert len(restarted._ringing) == 1
    assert len(restarted.announced) == 1 and restarted.announced[0]["message"].endswith("Time to get up.")


def test_a_clock_made_without_its_thread_can_be_started_later(make_clock):
    # The brain makes its clock without, so it can give what rings on no satellite to
    # the default before anything rings.
    clock = make_clock()
    clock.check_interval = 0.01
    clock.set_timer(60)
    for timer in clock._timers.values():
        timer["due_at"] = time.time() - 1
    clock.start()
    try:
        deadline = time.monotonic() + 5
        while not clock.announced and time.monotonic() < deadline:
            time.sleep(0.01)
        assert clock.announced[0]["message"] == "Timer for 1 minute."
    finally:
        clock.stop()


def test_a_tick_which_fails_is_logged_and_the_clock_carries_on(make_clock, monkeypatch, caplog):
    # Anything unexpected in a tick used to end the clock's thread, and every timer and
    # alarm with it, with the traceback only on stderr - never in backend.log.
    clock = make_clock()
    clock.check_interval = 0.01
    clock.set_timer(60)
    for timer in clock._timers.values():
        timer["due_at"] = time.time() + 0.2
    ticked, failed = clock._tick, []

    def tick(now):
        if not failed:
            failed.append(now)
            raise KeyError("due_at")
        ticked(now)

    monkeypatch.setattr(clock, "_tick", tick)
    with caplog.at_level(logging.ERROR, logger="voice_assistant.clock"):
        clock.start()
        try:
            deadline = time.monotonic() + 5
            while not clock.announced and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            clock.stop()

    assert failed and clock.announced[0]["message"] == "Timer for 1 minute."
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1 and errors[0].exc_info[0] is KeyError


def test_a_tick_which_keeps_failing_is_logged_once_a_minute_at_most(make_clock, monkeypatch, caplog):
    # It ticks every half a second, so one bad entry would otherwise be 120 tracebacks a minute.
    clock = make_clock()
    error = KeyError("due_at")

    def tick(now):
        raise error

    monkeypatch.setattr(clock, "_tick", tick)
    with caplog.at_level(logging.ERROR, logger="voice_assistant.clock"):
        for moment in (0, 0.5, 30, 59.9):
            clock._tick_safely(time.time(), moment)
        assert len(caplog.records) == 1
        clock._tick_safely(time.time(), 60)
        assert len(caplog.records) == 2
        # A different error is said straight away.
        error = ValueError("not a time")
        clock._tick_safely(time.time(), 61)
        assert len(caplog.records) == 3


def test_an_alarm_saved_without_an_id_gets_one(make_clock, tmp_path):
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 4, "alarms": [
        {"id": 3, "hour": 7, "minute": 0, "repeat": "daily", "due_at": _at(7, 0, days_ahead=1)},
        {"hour": 8, "minute": 30, "repeat": None, "due_at": _at(8, 30, days_ahead=1)}]}))
    make_clock()

    # Saved with it straight away, so it keeps it.
    saved = json.loads((tmp_path / "alarms.json").read_text())
    assert [alarm["id"] for alarm in saved["alarms"]] == [3, 4] and saved["next_id"] == 5
    assert sorted(make_clock()._alarms) == [3, 4]


def test_silencing_while_ringing_saves_and_tells_on_change(make_clock, tmp_path):
    # Cancelling every timer while the only one rang left it in the file as
    # ringing, so a restart said it had been missed - and nothing was told.
    told = []
    clock = make_clock(on_change=lambda: told.append(True))
    _ring_a_timer(clock)
    told.clear()
    assert clock.cancel_timer(cancel_all=True)["message"] == "Okay."
    assert told == [True]
    assert json.loads((tmp_path / "timers.json").read_text())["ringing"] == []

    _ring_an_alarm(clock)
    told.clear()
    assert clock.cancel_alarm(cancel_all=True)["message"] == "Okay."
    assert told == [True]


def test_whats_ringing_or_missed_is_given_to_the_default_too(make_clock, tmp_path):
    clock = make_clock()
    _ring_a_timer(clock)
    assert clock.move_satellite(None, "pi") == 1
    assert [entry["kind"] for entry in clock.copy_for("pi")] == ["timer"]

    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 2, "timers": [
        {"id": 1, "due_at": time.time() - 60, "duration": 600, "label": None}]}))
    restarted = make_clock()
    assert restarted.move_satellite(None, "pi") == 1
    # Still given, through a restart before it's said.
    again = make_clock()
    again._tick(time.time())
    assert again.announced[0]["satellite"] == "pi"


def test_moving_an_alarm_the_satellite_already_has_doesnt_double_it(make_clock, tmp_path, monkeypatch):
    # The same 7am weekday alarm on both, and both ringing: moved, the bedroom would
    # ring it twice over. On a Monday, so the 7am rings on Tuesday and next on
    # Wednesday, before the one-off 6:30 on Thursday - from a Thursday, it would next
    # ring on Monday, after it.
    monday = datetime(2026, 10, 19, 12, 0).timestamp()
    monkeypatch.setattr(clock_module.time, "time", lambda: monday)
    clock = make_clock()
    due = clock._next_occurrence(7, 0, "weekdays")
    one_off = clock._next_occurrence(6, 30, None, after=due + 86400)
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 4, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "weekdays", "due_at": due, "satellite": "bedroom"},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "weekdays", "due_at": due, "satellite": "kitchen"},
        {"id": 3, "hour": 6, "minute": 30, "repeat": None, "due_at": one_off, "satellite": "kitchen"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock._tick(due + 1)
    assert len(clock._ringing) == 2

    # The doubled alarm and its ringing are let go, and the 6:30 moves.
    assert clock.move_satellite("kitchen", "bedroom") == 3
    assert [alarm["name"] for alarm in clock.overview("bedroom")["alarms"]] == [
        "7:00 AM alarm, every weekday", "6:30 AM alarm"]
    assert len(clock._ringing) == 1 and clock._ringing[0]["timer"]["id"] == 1
    assert len(make_clock().overview()["alarms"]) == 2


def test_a_doubled_repeating_alarm_keeps_the_later_skip(make_clock, tmp_path):
    # The same daily 7am on both, skipped just today on the kitchen's copy only - so
    # its next occurrence is tomorrow's. Moved, it's still one alarm, and still skipped.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    tomorrow = clock._next_occurrence(7, 0, "daily", after=today + 60)
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 5, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today, "satellite": "bedroom"},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "due_at": tomorrow, "satellite": "kitchen"},
        # Two one-offs at 7am, today's and tomorrow's, are two alarms.
        {"id": 3, "hour": 7, "minute": 0, "repeat": None, "due_at": today, "satellite": "bedroom"},
        {"id": 4, "hour": 7, "minute": 0, "repeat": None, "due_at": tomorrow, "satellite": "kitchen"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0

    assert clock.move_satellite("kitchen", "bedroom") == 2
    alarms = make_clock()._alarms
    assert sorted(alarms) == [1, 3, 4]
    assert alarms[1]["due_at"] == tomorrow and alarms[1]["satellite"] == "bedroom"

    # Today only the one-off rings, and tomorrow the daily one and the other one-off.
    clock._tick(today + 1)
    assert [entry["timer"]["id"] for entry in clock._ringing] == [3]
    clock.dismiss()
    clock._tick(tomorrow + 1)
    assert sorted(entry["timer"]["id"] for entry in clock._ringing) == [1, 4]
    assert {entry["timer"]["satellite"] for entry in clock._ringing} == {"bedroom"}


def test_a_moved_ringing_alarm_the_default_has_answered_doesnt_ring_again(make_clock, tmp_path):
    # The same daily 7am on both, ringing on both. The bedroom's is answered, then the
    # kitchen is removed while its copy still rings.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 3, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today, "satellite": "bedroom"},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today, "satellite": "kitchen"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    # Timers are numbered apart from alarms, so one ringing can share the alarm's id.
    clock.set_timer(60, satellite="kitchen")
    clock.set_timer(120, satellite="kitchen")
    clock._tick(today + 1)
    assert len(clock._ringing) == 4
    clock.dismiss(satellite="bedroom")

    clock.move_satellite("kitchen", "bedroom")

    assert sorted(entry["timer"]["id"] for entry in clock._ringing) == [1, 2]
    assert not any(entry["kind"] == "alarm" for entry in clock._ringing)
    assert {entry["timer"]["satellite"] for entry in clock._ringing} == {"bedroom"}
    assert sorted(clock._alarms) == [1]


def test_a_moved_ringing_alarm_rings_on_when_the_defaults_was_set_after_it_came_due(make_clock, tmp_path):
    # The kitchen's daily 7am rings, and the same alarm was set on the bedroom just
    # after it came due - so the bedroom's is due tomorrow, but never rang today.
    # Removing the kitchen mid-ring mustn't silence the only alarm that rang.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 3, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily",
         "due_at": clock._next_occurrence(7, 0, "daily", after=today + 60), "satellite": "bedroom"},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today, "satellite": "kitchen"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock._tick(today + 1)

    clock.move_satellite("kitchen", "bedroom")

    alarms = [entry for entry in clock._ringing if entry["kind"] == "alarm"]
    assert len(alarms) == 1 and alarms[0]["timer"]["satellite"] == "bedroom"
    assert sorted(clock._alarms) == [1]


def test_a_moved_ringing_alarm_the_default_skipped_today_doesnt_ring_again(make_clock, tmp_path):
    # Today's 7am was skipped on the bedroom, so the kitchen's, moved there mid-ring,
    # would bring back what was skipped.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    alarms = [{"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today, "satellite": "bedroom"}]
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 2, "alarms": alarms}))
    clock = make_clock()
    assert clock.cancel_alarm("7am", scope="today")["success"]
    data = json.loads((tmp_path / "alarms.json").read_text())
    data["alarms"].append({"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "due_at": today,
                           "satellite": "kitchen"})
    data["next_id"] = 3
    (tmp_path / "alarms.json").write_text(json.dumps(data))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock._tick(today + 1)

    clock.move_satellite("kitchen", "bedroom")

    assert not any(entry["kind"] == "alarm" for entry in clock._ringing)


def test_a_moved_alarm_the_default_rang_while_the_brain_was_off_doesnt_ring_again(make_clock, tmp_path):
    # The brain was off as both came due. The bedroom rang its own from its copy and
    # it was dismissed there; the kitchen's was still ringing as it came back, so
    # rings on here. Removing the kitchen mustn't ring the bedroom a second time.
    now = time.time()
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 3, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": now - 30, "satellite": "bedroom"},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "due_at": now - 30, "satellite": "kitchen"}]}))
    clock = make_clock()
    clock.alarm_ring_duration = 0
    bedroom, kitchen = f"alarm-1@{int(now - 30)}", f"alarm-2@{int(now - 30)}"
    clock.apply_away("bedroom", rang=[bedroom], dismissed=[bedroom])
    clock.apply_away("kitchen", rang=[kitchen], dismissed=[], ringing=[kitchen])
    assert [entry["timer"]["id"] for entry in clock._ringing if entry["kind"] == "alarm"] == [2]

    clock.move_satellite("kitchen", "bedroom")

    assert not any(entry["kind"] == "alarm" for entry in clock._ringing)


def _two_copies_merged(make_clock, tmp_path, kitchen, bedroom):
    """
    The same daily 7am on the kitchen and the bedroom, given as each copy's own fields,
    merged as the kitchen is removed - and the bedroom's copy, which is kept, read back
    after a restart.
    """
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 3, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "satellite": "bedroom", **bedroom},
        {"id": 2, "hour": 7, "minute": 0, "repeat": "daily", "satellite": "kitchen", **kitchen}]}))
    make_clock().move_satellite("kitchen", "bedroom")
    alarms = make_clock()._alarms
    assert sorted(alarms) == [1]
    return alarms[1]


def test_a_merged_alarm_keeps_the_occurrence_the_later_copy_moved_on_from(make_clock, tmp_path):
    # Today's 7am was dismissed on the kitchen, so its copy is due tomorrow. The bedroom's,
    # kept, takes that on with the occurrence it moved on from - so today's, ringing on
    # the bedroom when it's moved there, is known to have been had.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    tomorrow = clock._next_occurrence(7, 0, "daily", after=today + 60)

    kept = _two_copies_merged(make_clock, tmp_path, kitchen={"due_at": tomorrow, "moved_on_from": today},
                              bedroom={"due_at": today})

    assert kept["due_at"] == tomorrow and kept["moved_on_from"] == today


def test_a_merged_alarm_due_when_the_kept_one_is_keeps_its_own_occurrence(make_clock, tmp_path):
    # Both due tomorrow: the kept copy is as far on, so what it moved on from stands -
    # and one the removed copy had, with no later skip behind it, isn't taken on.
    clock = make_clock()
    today = clock._next_occurrence(7, 0, "daily")
    tomorrow = clock._next_occurrence(7, 0, "daily", after=today + 60)

    kept = _two_copies_merged(make_clock, tmp_path, kitchen={"due_at": tomorrow, "moved_on_from": today - 86400},
                              bedroom={"due_at": tomorrow, "moved_on_from": today})
    assert kept["due_at"] == tomorrow and kept["moved_on_from"] == today

    kept = _two_copies_merged(make_clock, tmp_path, kitchen={"due_at": tomorrow, "moved_on_from": today},
                              bedroom={"due_at": tomorrow})
    assert kept["due_at"] == tomorrow and "moved_on_from" not in kept


def test_an_alarm_dismissed_while_away_notes_the_occurrence_it_moved_on_from(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, repeat="daily", satellite="bedroom")
    alarm = next(iter(clock._alarms.values()))
    due = alarm["due_at"]
    occurrence = f"alarm-{alarm['id']}@{int(due)}"

    clock.apply_away("bedroom", rang=[occurrence], dismissed=[occurrence])

    assert alarm["due_at"] > due and alarm["moved_on_from"] == due


def test_the_occurrence_an_alarm_moved_on_from_survives_a_restart(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, repeat="daily", satellite="bedroom")
    alarm = next(iter(clock._alarms.values()))
    due = alarm["due_at"]
    occurrence = f"alarm-{alarm['id']}@{int(due)}"
    clock.apply_away("bedroom", rang=[occurrence], dismissed=[occurrence])

    assert make_clock()._alarms[alarm["id"]]["moved_on_from"] == due


def test_an_unreadable_occurrence_an_alarm_moved_on_from_is_left_out(make_clock, tmp_path):
    # Hand-edited or from a bad write: left out, so the alarm itself still loads.
    clock = make_clock()
    due = clock._next_occurrence(7, 0, "daily")
    (tmp_path / "alarms.json").write_text(json.dumps({"next_id": 5, "alarms": [
        {"id": 1, "hour": 7, "minute": 0, "repeat": "daily", "due_at": due, "moved_on_from": "soon"},
        {"id": 2, "hour": 8, "minute": 0, "repeat": "daily", "due_at": due + 3600, "moved_on_from": True},
        {"id": 3, "hour": 9, "minute": 0, "repeat": "daily", "due_at": due + 7200, "moved_on_from": float("nan")},
        {"id": 4, "hour": 10, "minute": 0, "repeat": "daily", "due_at": due + 10800}]}))

    alarms = make_clock()._alarms

    assert sorted(alarms) == [1, 2, 3, 4]
    assert not any("moved_on_from" in alarm for alarm in alarms.values())


def test_nothing_is_set_for_a_satellite_no_longer_let_in(make_clock):
    # Removed as it was being set - from a turn still in flight, or the page.
    clock = make_clock()
    clock.let_in = lambda satellite: satellite != "kitchen"
    gone = {"success": False, "message": "That satellite's gone, so it can't ring there."}

    assert clock.set_alarm(7, 0, satellite="kitchen") == gone
    assert clock.set_timer(600, satellite="kitchen") == gone
    assert clock.set_timer(600, label="pizza", is_reminder=True, satellite="kitchen") == gone
    assert clock.set_alarm(8, 0, satellite="bedroom")["success"]
    item = clock.remove("alarm", next(iter(clock._alarms)))["removed"]
    assert clock.put_back("alarm", dict(item, satellite="kitchen")) == gone
    assert clock.overview() == {"timers": [], "alarms": []}
    assert clock.set_alarm(7, 0)["success"] and clock.set_timer(600, satellite="bedroom")["success"]


def test_move_satellite_moves_everything_of_one_satellite(make_clock, tmp_path):
    # As a satellite is removed: what it was ringing, and what's waiting to be said as
    # missed, go too, so nothing is left ringing nowhere.
    (tmp_path / "timers.json").write_text(json.dumps({"next_id": 3, "timers": [
        {"id": 1, "due_at": time.time() - 60, "duration": 600, "label": None, "satellite": "kitchen"},
        {"id": 2, "due_at": time.time() + 600, "duration": 900, "label": None, "satellite": "bedroom"}]}))
    # Away, so the missed one waits to be said.
    clock = make_clock(can_hear=lambda satellite: False)
    clock.set_timer(1200, satellite="kitchen")
    clock.set_alarm(7, 0, repeat="weekdays", satellite="kitchen")
    clock.set_timer(60, satellite="kitchen")
    clock._tick(time.time() + 61)
    assert clock.is_ringing(satellite="kitchen")

    # The ringing timer, the missed one, the 20 minute timer and the alarm.
    assert clock.move_satellite("kitchen", "bedroom") == 4
    assert clock.move_satellite("kitchen", "bedroom") == 0
    assert clock.satellites() == {"bedroom"}
    assert not clock.is_ringing(satellite="kitchen") and clock.is_ringing(satellite="bedroom")
    assert clock.copy_for("kitchen") == []
    assert {entry["kind"] for entry in clock.copy_for("bedroom")} == {"timer", "alarm"}

    restarted = make_clock()
    assert restarted.overview("kitchen") == {"timers": [], "alarms": []}
    assert len(restarted.overview("bedroom")["timers"]) == 3 and len(restarted.overview("bedroom")["alarms"]) == 1
    restarted._tick(time.time())
    assert restarted.announced and {said["satellite"] for said in restarted.announced} == {"bedroom"}

    # With no satellite left, they wait on none for the next one added.
    moved = restarted.move_satellite("bedroom", None)
    assert moved >= 3 and restarted.satellites() == {None}
    assert restarted.move_satellite(None, "hall") == moved


def _ring_alarm_then_restart(make_clock, repeat):
    """
    An alarm for the bedroom satellite, ringing on the brain's clock as it restarts.

    Returns:
        The restarted clock, and the id the satellite knows the ringing occurrence by.
    """
    clock = make_clock()
    # One round only, so it's still ringing when the tick returns.
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, repeat, satellite="bedroom")
    _make_due(clock)
    occurrence = clock.copy_for("bedroom")[0]["id"]
    clock._tick(time.time())
    assert clock.is_ringing("bedroom")
    return make_clock(), occurrence


@pytest.mark.parametrize("repeat", [None, "daily"])
def test_an_alarm_ringing_when_the_brain_restarts_rings_again_if_still_ringing_there(make_clock, repeat):
    restarted, occurrence = _ring_alarm_then_restart(make_clock, repeat)
    restarted.alarm_ring_duration = 0

    restarted.apply_away("bedroom", rang=[occurrence], dismissed=[], ringing=[occurrence])

    assert restarted._missed == []
    assert restarted.is_ringing("bedroom")
    assert restarted.announced[0]["satellite"] == "bedroom"
    assert restarted.announced[0]["message"].endswith("Time to get up.")
    # Nothing said of it as missed afterwards.
    restarted._tick(time.time())
    assert len(restarted.announced) == 1


@pytest.mark.parametrize("repeat", [None, "daily"])
def test_an_alarm_ringing_when_the_brain_restarts_stays_quiet_if_dismissed_there(make_clock, repeat):
    restarted, occurrence = _ring_alarm_then_restart(make_clock, repeat)

    restarted.apply_away("bedroom", rang=[occurrence], dismissed=[occurrence], ringing=[])
    restarted._tick(time.time())

    assert restarted._missed == []
    assert not restarted.is_ringing()
    assert restarted.announced == []


@pytest.mark.parametrize("repeat", [None, "daily"])
def test_an_alarm_ringing_when_the_brain_restarts_is_mentioned_if_the_satellite_says_nothing(make_clock, repeat):
    # As a timer is, when the satellite restarted too.
    restarted, occurrence = _ring_alarm_then_restart(make_clock, repeat)

    restarted._tick(time.time())

    assert len(restarted.announced) == 1
    assert restarted.announced[0]["message"].startswith("While I was off: your 7:00 AM alarm")
    assert restarted.announced[0]["satellite"] == "bedroom"


def test_a_repeating_alarm_ringing_when_the_brain_restarts_is_still_set_once(make_clock):
    restarted, occurrence = _ring_alarm_then_restart(make_clock, "daily")
    restarted.alarm_ring_duration = 0
    restarted.apply_away("bedroom", rang=[occurrence], dismissed=[], ringing=[occurrence])

    assert restarted.list_alarms()["message"] == "One alarm: 7:00 AM alarm, every day."
    tomorrow = [entry["id"] for entry in restarted.copy_for("bedroom") if entry["due"] > time.time()]
    assert len(tomorrow) == len(set(tomorrow)) and len(tomorrow) >= 1
    assert occurrence not in tomorrow


def test_a_one_off_alarm_ringing_when_the_brain_restarts_isnt_set_again(make_clock):
    restarted, occurrence = _ring_alarm_then_restart(make_clock, None)
    restarted.alarm_ring_duration = 0
    restarted.apply_away("bedroom", rang=[occurrence], dismissed=[], ringing=[occurrence])

    assert restarted.list_alarms()["message"] == "You don't have any alarms set."


def test_dismissing_a_ringing_alarm_means_a_restart_doesnt_report_it(make_clock):
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, None)
    _make_due(clock)
    clock._tick(time.time())
    assert clock.is_ringing()
    clock.dismiss()

    assert make_clock()._missed == []


def _clock_parts():
    """The names of the modules the clock is split into, each a voice_assistant.clock_* file."""
    parts = [module.name for module in pkgutil.iter_modules(voice_assistant.__path__)
             if module.name.startswith("clock_")]
    # With none found, the pins which go through each part would pass having checked nothing.
    assert parts, "no voice_assistant.clock_* modules found"
    return parts


def test_the_clock_keeps_every_name_it_is_imported_by():
    for name in ("Clock", "format_duration", "spoken_clock_time", "parse_repeat", "seconds_until",
                 "_time_of_day_candidates", "TIMERS_FILE", "ALARMS_FILE", "PLAUSIBLE_TIME_AFTER",
                 "ALARM_START_LEVEL", "ALARM_SOUND", "storage", "time"):
        assert hasattr(clock_module, name), name


def test_the_clock_still_saves_where_the_tests_point_it():
    # The tests patch the files on voice_assistant.clock, so whatever reads them has to live
    # there - elsewhere it would read its own module's copy and write into the real data folder.
    for name in ("_save", "_load", "_save_alarms", "_load_alarms"):
        assert getattr(Clock, name).__module__ == "voice_assistant.clock", name


def test_every_part_of_the_clock_logs_as_the_clock():
    # So every line keeps the logger name it had before the clock was split up.
    for name in _clock_parts():
        module = importlib.import_module(f"voice_assistant.{name}")
        if hasattr(module, "logger"):
            assert module.logger.name == "voice_assistant.clock", name


def test_each_part_of_the_clock_imports_on_its_own():
    # A part which only works because clock.py imported something first would break the
    # moment it was imported alone.
    for name in _clock_parts():
        # From the repo's root, wherever pytest was started, so the package is found.
        result = subprocess.run([sys.executable, "-c", f"import voice_assistant.{name}"],
                                capture_output=True, text=True,
                                cwd=os.path.dirname(os.path.dirname(voice_assistant.__file__)))
        assert result.returncode == 0, f"{name}: {result.stderr}"


def test_due_by(make_clock):
    clock = make_clock()
    clock.set_timer(600, label="pizza")
    clock.set_alarm(7, 0)
    for alarm in clock._alarms.values():
        alarm["due_at"] = time.time() + 86400 + 3600
    assert clock.due_by(time.time() + 3600) == [line for line in clock.describe_all() if line.startswith("pizza")]
    assert len(clock.due_by(time.time() + 3 * 86400)) == 2


# Snoozing - see clock_snooze.py and docs/decisions/0056.

def _ring(clock, now=None):
    """Has whatever is set on a clock come due and start ringing."""
    _make_due(clock)
    for timer in clock._timers.values():
        timer["due_at"] = time.time() - 1
    clock.alarm_ring_duration = 0
    clock._tick(time.time())
    assert clock.is_ringing()


def test_a_snoozed_alarm_stops_and_rings_again_in_ten_minutes_where_it_rang(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, None, satellite="bedroom")
    _ring(clock)

    before = time.time()
    assert clock.snooze(satellite="bedroom") == {"success": True, "message": "Snoozed for 10 minutes."}

    assert not clock.is_ringing()
    [alarm] = clock._alarms.values()
    assert 600 <= alarm["due_at"] - before < 602 and alarm["repeat"] is None and alarm["satellite"] == "bedroom"
    clock._tick(alarm["due_at"] - 1)
    assert not clock.is_ringing()
    clock._tick(alarm["due_at"] + 1)
    assert clock.is_ringing(satellite="bedroom") and clock._ringing[0]["kind"] == "alarm" and not clock._alarms


def test_a_snooze_lasts_as_long_as_the_setting_says_when_its_asked(make_clock):
    clock = make_clock()
    clock.set_timer(60)
    _ring(clock)
    # As the settings page changes it, with the clock already running.
    clock._config.data["timers"] = {**clock._config.data["timers"], "snooze_minutes": 5}
    assert clock.snooze()["message"] == "Snoozed for 5 minutes."
    [timer] = clock._timers.values()
    assert 299 < timer["due_at"] - time.time() <= 300


def test_a_snooze_can_be_given_its_own_length_and_snoozed_again(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, None)
    for minutes, said in ((1, "1 minute"), (90, "1 hour and 30 minutes")):
        _ring(clock)
        assert clock.snooze(minutes)["message"] == f"Snoozed for {said}."
    assert len(clock._alarms) == 1 and not clock._ringing


@pytest.mark.parametrize("minutes", [0, -5, 1441, "a while", float("nan"), float("inf")])
def test_a_snooze_which_makes_no_sense_leaves_it_ringing(make_clock, minutes):
    clock = make_clock()
    clock.set_timer(60)
    _ring(clock)
    reply = clock.snooze(minutes)
    assert reply["success"] is False and reply["message"]
    assert clock.is_ringing() and not clock._timers


def test_snoozing_a_repeating_alarm_leaves_its_next_day_alone(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, "daily")
    _ring(clock)
    [daily] = [dict(alarm) for alarm in clock._alarms.values()]

    clock.snooze()

    assert clock._alarms[daily["id"]] == daily
    [snoozed] = [alarm for alarm in clock._alarms.values() if alarm["id"] != daily["id"]]
    assert snoozed["repeat"] is None and snoozed["snoozed"] is True
    assert clock.cancel_snooze() == {"success": True, "message": "Snooze cancelled."}
    assert list(clock._alarms.values()) == [daily]


def test_a_snoozed_reminder_and_timer_say_what_they_said_before(make_clock):
    clock = make_clock()
    clock.set_timer(480)
    clock.set_timer(60, label="pizza", private=True)
    _ring(clock)
    first = [announced["message"] for announced in clock.announced]
    clock.snooze()
    assert [timer.get("private") for timer in clock._timers.values()] == [None, True]
    clock.announced.clear()
    _ring(clock)
    assert [announced["message"] for announced in clock.announced] == first == [
        "Timer for 8 minutes.", "This is a reminder: pizza"]


def test_only_what_rings_where_the_user_is_is_snoozed(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, None, satellite="bedroom")
    clock.set_alarm(7, 1, None, satellite="kitchen")
    _ring(clock)
    assert clock.snooze(satellite=["pc", "kitchen"])["success"]
    assert clock.is_ringing(satellite="bedroom") and not clock.is_ringing(satellite="kitchen")
    assert [alarm["satellite"] for alarm in clock._alarms.values()] == ["kitchen"]


def test_what_was_just_stopped_can_still_be_snoozed(make_clock, monkeypatch):
    # "Snooze" heard as something else is answered as that, which silences the alarm: said again, it has to work.
    clock = make_clock()
    for stop in (clock.dismiss, clock.silence_insistent,
                 lambda: clock.apply_away("bedroom", [], [clock._occurrence(clock._ringing[0]["timer"])])):
        clock.set_alarm(7, 0, None, satellite="bedroom")
        _ring(clock)
        stop()
        assert not clock.is_ringing()
        assert clock.can_snooze("bedroom") and not clock.can_snooze("kitchen")
        assert clock.snooze(satellite="bedroom")["success"] and len(clock._alarms) == 1
        # Said again - "fifteen" heard as "fifty" - it's the same one put off again, not a second.
        assert clock.snooze(15, satellite="bedroom")["message"] == "Snoozed for 15 minutes."
        [alarm] = clock._alarms.values()
        assert 899 < alarm["due_at"] - time.time() <= 900
        clock.cancel_snooze()

    clock.set_alarm(7, 0, None, satellite="bedroom")
    _ring(clock)
    clock.dismiss()
    later = time.time() + 121
    monkeypatch.setattr(time, "time", lambda: later)
    assert not clock.can_snooze("bedroom") and not clock.snooze(satellite="bedroom")["success"]


def test_what_was_stopped_earlier_isnt_snoozed_with_what_rings_now(make_clock):
    clock = make_clock()
    clock.set_timer(60, label="pizza")
    _ring(clock)
    clock.dismiss()
    clock.set_timer(60, label="washing")
    _ring(clock)
    clock.snooze()
    assert [timer["label"] for timer in clock._timers.values()] == ["washing"]


def test_only_what_was_stopped_last_is_snoozed(make_clock):
    clock = make_clock()
    for stopped_together in (["pasta"], ["rice", "sauce"]):
        for label in stopped_together:
            clock.set_timer(60, label=label)
        _ring(clock)
        clock.dismiss()
    clock.snooze()
    assert [timer["label"] for timer in clock._timers.values()] == ["rice", "sauce"]


@pytest.mark.parametrize("snoozes, restarted", [(1, False), (2, False), (2, True)])
def test_a_repeating_alarm_can_be_cancelled_for_good_as_its_snooze_rings(make_clock, snoozes, restarted):
    # "Stop it for good", said ten minutes after "snooze", is about the alarm and not its snooze.
    clock = make_clock()
    clock.set_alarm(7, 0, "daily")
    _ring(clock)
    [daily] = clock._alarms.values()
    daily["due_at"] = time.time() + 86400
    clock.set_alarm(9, 0, "daily")
    other = max(clock._alarms)
    for _ in range(snoozes):
        clock.snooze(1)
        if restarted:
            clock = make_clock()
            clock.alarm_ring_duration = 0
        clock._tick(max(clock._alarms.values(), key=lambda alarm: alarm["id"])["due_at"] + 1)
        assert clock.is_ringing()
    assert clock.cancel_alarm(scope="all")["message"] == "7:00 AM alarm, every day cancelled."
    assert list(clock._alarms) == [other] and not clock.is_ringing()


@pytest.mark.parametrize("alarm", [True, False])
def test_a_snooze_survives_a_restart_and_rings_once(make_clock, alarm):
    clock = make_clock()
    clock.set_alarm(7, 0, None, satellite="bedroom") if alarm else clock.set_timer(60, satellite="bedroom")
    _ring(clock)
    clock.snooze()

    again = make_clock()
    assert again._missed == [] and not again.is_ringing()
    # And its satellite has it, to ring with the brain away.
    [copied] = again.copy_for("bedroom")
    assert 598 < copied["due"] - time.time() <= 600 and copied["kind"] == ("alarm" if alarm else "timer")
    again.alarm_ring_duration = 0
    again._tick(time.time() + 601)
    assert len(again._ringing) == 1
    assert again.cancel_snooze()["success"] and not again.is_ringing(), "ringing again, it can still be let go of"


def test_a_brain_lost_between_its_two_files_still_rings_a_snoozed_alarm(make_clock, monkeypatch):
    clock = make_clock()
    clock.set_alarm(7, 0, None)
    _ring(clock)
    monkeypatch.setattr(clock, "_save", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        clock.snooze()
    assert [alarm["snoozed"] for alarm in make_clock()._alarms.values()] == [True]


def test_a_snoozed_one_is_told_apart_in_the_lists(make_clock):
    clock = make_clock()
    assert clock.cancel_snooze() == {"success": False, "message": "Nothing's snoozed."}
    clock.set_alarm(7, 0, None)
    clock.set_timer(480)
    clock.set_timer(60, label="pizza")
    _ring(clock)
    clock.snooze()
    due = datetime.fromtimestamp(next(iter(clock._alarms.values()))["due_at"])
    at = spoken_clock_time(due.hour, due.minute)
    assert clock.list_alarms()["message"] == f"One alarm: snoozed {at} alarm."
    assert " snoozed to " in clock.list_timers()["message"].split(", ")[0]
    assert sorted(line.split(" snoozed to ")[0] for line in clock.describe_all()[:2]) == ["8 minute timer", "pizza"]
    assert clock.cancel_snooze()["message"] == "All 3 snoozes cancelled."
    assert not clock._timers and not clock._alarms


def test_snoozing_tells_the_satellites_once_its_saved(make_clock):
    told = []
    clock = make_clock(on_change=lambda: told.append(len(clock._timers)))
    clock.set_timer(60)
    _ring(clock)
    told.clear()
    clock.snooze()
    assert told == [1]


# Snoozed with the button on its own satellite, which says until when - see apply_away.

def _snoozed_there(clock, minutes=10):
    """Has the bedroom say that the one thing it has was snoozed there just now. Gives the report's part of it."""
    [copied] = clock.copy_for("bedroom")
    snoozed = {copied["id"]: time.time() + minutes * 60}
    clock.apply_away("bedroom", rang=[], dismissed=[], snoozed=snoozed)
    return snoozed


@pytest.mark.parametrize("alarm", [True, False])
def test_one_snoozed_on_its_satellite_stops_and_rings_again_when_that_says(make_clock, alarm):
    clock = make_clock()
    clock.set_alarm(7, 0, None, satellite="bedroom") if alarm else clock.set_timer(60, "pizza", satellite="bedroom")
    _ring(clock)
    [(was, until)] = _snoozed_there(clock, 3).items()

    assert not clock.is_ringing()
    # The satellite is told which this is, so it lets go of its own.
    [copied] = clock.copy_for("bedroom")
    assert copied["id"] != was and copied["snoozed_from"] == was
    assert copied["due"] == until and copied["kind"] == ("alarm" if alarm else "timer")
    # Through a restart, and as it rings, too.
    clock = make_clock()
    assert clock.copy_for("bedroom") == [copied]
    clock.alarm_ring_duration = 0
    clock._tick(until + 1)
    assert clock.is_ringing("bedroom") and clock.copy_for("bedroom")[0]["snoozed_from"] == was
    assert alarm or clock.announced[0]["message"] == "This is a reminder: pizza"


def test_one_snoozed_on_its_satellite_is_put_off_again_by_voice(make_clock):
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    clock.set_timer(60, label="pizza", satellite="kitchen")
    _ring(clock)
    _snoozed_there(clock)
    assert clock.snooze(15, satellite="bedroom")["message"] == "Snoozed for 15 minutes."
    [copied] = clock.copy_for("bedroom")
    assert 899 < copied["due"] - time.time() <= 900
    # An id of its own again, which the satellite has nothing of.
    assert "snoozed_from" not in copied
    assert clock.is_ringing("kitchen")


def test_a_repeating_alarm_snoozed_on_its_satellite_keeps_its_next_day(make_clock):
    clock = make_clock()
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    _ring(clock)
    [daily] = [dict(alarm) for alarm in clock._alarms.values()]
    clock.apply_away("bedroom", [], [], snoozed={clock._occurrence(clock._ringing[0]["timer"]): time.time() + 600})
    assert clock._alarms[daily["id"]] == daily
    assert [alarm.get("snooze_of") for alarm in clock._alarms.values()] == [None, daily["id"]]


def test_one_snoozed_while_away_rings_again_whatever_the_brain_made_of_it(make_clock):
    def rung_out(clock):
        clock._tick(time.time())
        clock._end_ringing(clock._ringing[0])
        assert clock._unacknowledged

    def off_as_it_came_due(clock):
        clock._save(), clock._save_alarms()
        restarted = make_clock()
        assert len(restarted._missed) == 1
        return restarted

    for alarm in (True, False):
        # Not due here yet, by a clock behind the satellite's, then rung out with nobody to hear, then missed.
        for happened in (lambda clock: None, rung_out, off_as_it_came_due):
            clock = make_clock()
            clock.alarm_ring_duration = 0
            clock.set_alarm(7, 0, None, satellite="bedroom") if alarm else clock.set_timer(60, satellite="bedroom")
            [item] = [*clock._alarms.values(), *clock._timers.values()]
            item["due_at"] = time.time() - 30
            clock = happened(clock) or clock
            was = clock._occurrence(item)
            clock.apply_away("bedroom", rang=[was], dismissed=[], ringing=[was], snoozed={was: time.time() + 300})
            assert [entry.get("snoozed_from") for entry in clock.copy_for("bedroom")] == [was]
            assert not clock.is_ringing() and not clock._missed and not clock._unacknowledged
            clock.cancel_snooze()


def test_a_snooze_told_again_is_the_same_one_and_what_became_of_it_is_too(make_clock):
    # The link died as the satellite told of it, so it never heard that the brain had it, or by which id.
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    _ring(clock)
    snoozed = _snoozed_there(clock)
    [was] = snoozed
    clock.apply_away("bedroom", rang=[], dismissed=[], snoozed=snoozed)
    [copied] = clock.copy_for("bedroom")
    assert copied["snoozed_from"] == was and copied["due"] == snoozed[was]
    # It rang there again and was snoozed again.
    later = snoozed[was] + 600
    clock.apply_away("bedroom", rang=[], dismissed=[], snoozed={was: later})
    [copied] = clock.copy_for("bedroom")
    assert copied["snoozed_from"] == was and copied["due"] == later
    # And stopped there in the end, as the brain rings it.
    clock._tick(later + 1)
    assert clock.is_ringing("bedroom")
    clock.apply_away("bedroom", rang=[was], dismissed=[was])
    assert not clock.is_ringing() and clock.copy_for("bedroom") == []


def test_a_snooze_which_ran_out_while_away_rings_now_or_was_missed(make_clock):
    # Still ringing there, or due as the satellite came back: the brain rings it from now on.
    clock = make_clock()
    clock.set_timer(60, satellite="bedroom")
    _ring(clock)
    _snoozed_there(clock, -1)
    clock._tick(time.time())
    assert clock.is_ringing("bedroom")
    # A phone turned off for the night, with a snooze to come, doesn't ring it in the morning.
    _snoozed_there(clock, -120)
    clock._tick(time.time())
    assert not clock.is_ringing() and clock.copy_for("bedroom") == []
    assert clock.missed()["message"] == "You missed 1 minute timer, 2 hours ago."


@pytest.mark.parametrize("alarm", [True, False])
@pytest.mark.parametrize("restarted", [True, False])
def test_a_snooze_of_one_the_brain_has_forgotten_still_rings(make_clock, alarm, restarted):
    # Snoozed with no signal. The brain gave its own ring up meanwhile, which it only remembers until it is
    # restarted or asked what was missed. It said that it had the snooze all the same, so the phone let go of it.
    clock = make_clock()
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, None, satellite="bedroom") if alarm else clock.set_timer(60, "pizza", satellite="bedroom")
    [item] = [*clock._alarms.values(), *clock._timers.values()]
    item["due_at"] = time.time() - 400
    was = clock._occurrence(item)
    clock._tick(time.time())
    clock._end_ringing(clock._ringing[0])
    if restarted:
        clock = make_clock()
        clock.alarm_ring_duration = 0
    else:
        clock.missed()
    until = time.time() + 200
    clock.apply_away("bedroom", rang=[was], dismissed=[], snoozed={was: until})
    [copied] = clock.copy_for("bedroom")
    assert copied["snoozed_from"] == was and copied["due"] == until and copied["kind"] == ("alarm" if alarm else "timer")
    # Its name went with it, so it says what it can.
    clock.announced.clear()
    clock._tick(until + 1)
    assert clock.is_ringing("bedroom")
    assert alarm or clock.announced[0]["message"] == "This is a reminder: what you snoozed on this phone"


def test_a_snooze_of_something_the_brain_knows_is_elsewhere_or_over_sets_nothing(make_clock):
    clock = make_clock()
    clock.set_timer(600, satellite="kitchen")
    soon = time.time() + 600
    clock.apply_away("bedroom", [], [], snoozed={
        # Another satellite's by now, one which ran out long ago, and none of the clock's.
        clock.copy_for("kitchen")[0]["id"]: soon, "timer-9@1700000000": time.time() - 3600, "nonsense": soon})
    assert clock.copy_for("bedroom") == [] and not any("snoozed" in timer for timer in clock._timers.values())
    assert clock.missed()["message"] == "You haven't missed anything."


def test_a_brain_lost_between_its_two_files_still_rings_an_alarm_snoozed_on_its_satellite(make_clock, monkeypatch):
    clock = make_clock()
    clock.set_alarm(7, 0, None, satellite="bedroom")
    _ring(clock)
    monkeypatch.setattr(clock, "_save", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        _snoozed_there(clock)
    assert [alarm["snoozed"] for alarm in make_clock()._alarms.values()] == [True]
