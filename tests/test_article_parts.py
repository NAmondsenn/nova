"""
Article Parts Test
Checks the article's parts are gathered in order, that a slow, failing or missing source never stops
the rest, and what each part says - with stand-ins for every module and a fixed time.
"""

import threading
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from voice_assistant import article_parts
from voice_assistant.article_parts import PART_ORDER, Part, Parts
from voice_assistant.football import Match, Reading, Team
from voice_assistant.google_calendar import SignInNeeded
from voice_assistant.news import Headline
from voice_assistant.ntfy import Alert

NOW = datetime(2026, 12, 24, 8, 0)
TODAY = NOW.date()
SINCE = NOW.timestamp() - 86400


def alert(title, message="", at=None):
    return Alert(topic="lab", title=title, message=message, at=at or SINCE + 3600)


class Helper:
    def __init__(self, answer=None, set_up=True):
        self.answer = answer
        self.set_up = set_up
        self.calls = []

    def ask_quietly(self, job, about, quoted, wait):
        self.calls.append((job, about, quoted, wait))
        return self.answer


def done(items, say="", id="job1"):
    return {"id": id, "status": "done", "say": say, "full": say, "items": items}


def match(id, home, away, kickoff, state="pre", scores=(None, None), league="Premier League", phase=None, clock=""):
    return Match(id=id, kickoff=kickoff.astimezone(timezone.utc), state=state, phase=phase, clock=clock,
                 home=home, away=away, home_id="1", away_id="2", home_score=scores[0], away_score=scores[1],
                 league=league, winner=None, shootout=None, extra_time=False, venue=None, odds=None)


def team(name="Liverpool", stale=False, now=None, next=(), last=()):
    return Team(id="1", name=name, asked=None, stale=stale, now=now, next=tuple(next), last=tuple(last))


def make(**given):
    calendar = SimpleNamespace(
        events=lambda first, days, calendar_ids=None, leave_out=frozenset(): [],
        left_out=lambda: set(), activity_calendars=lambda: {}, calendars=lambda: [])
    base = dict(
        helper=Helper(), ntfy=SimpleNamespace(since=lambda when: []), calendar=calendar,
        clock=SimpleNamespace(due_by=lambda until: []), journeys=SimpleNamespace(ask=lambda *a, **k: {}),
        weather=SimpleNamespace(forecast=lambda day: {"success": True, "message": "Sunny."}),
        football=SimpleNamespace(read=lambda: Reading((), (), False)),
        news=SimpleNamespace(headlines=lambda: []),
        usage=SimpleNamespace(summary=lambda: {"daily_limit_pounds": 1.0}, spent_on=lambda day: 0.0),
        version=lambda: "0.9.22", unclean_since=lambda since: [], pis_away=lambda: [], now=lambda: NOW)
    base.update(given)
    return Parts(**base)


def test_gather_keeps_order_and_skips_off_parts():
    parts = make().gather(["news", "weather", "lab", "nova"], SINCE, "0.9.22")
    assert [part.key for part in parts] == ["lab", "nova", "weather", "news"]
    assert all(key in PART_ORDER for key in (part.key for part in parts))


def _stories():
    return [Headline("BBC News", "Big thing happens.", "", None)]


def _slow_parts(slow, key):
    """Parts whose source for `key` calls `slow` (and the helper too for the lab), with one news story."""
    sources = {
        "lab": dict(helper=SimpleNamespace(set_up=True, ask_quietly=lambda *args: slow())),
        "nova": dict(pis_away=slow),
        "coming_up": dict(calendar=SimpleNamespace(events=lambda *a, **k: slow(), left_out=lambda: set())),
        "leaving": dict(calendar=SimpleNamespace(
            calendars=lambda: slow(), activity_calendars=lambda: {}, events=lambda *a, **k: [])),
        "weather": dict(weather=SimpleNamespace(forecast=lambda day: slow())),
        "football": dict(football=SimpleNamespace(read=lambda: slow())),
        "news": dict(news=SimpleNamespace(headlines=lambda: slow())),
    }
    return make(ntfy=None, **sources[key])


def _other_news(key):
    """The news part which must still come out when `key` is the one that was slow or failed."""
    return key != "news"


@pytest.mark.parametrize("key", PART_ORDER)
def test_slow_part_left_out_with_line(monkeypatch, key):
    monkeypatch.setattr(article_parts, "PART_WAIT", 0.3)
    monkeypatch.setattr(article_parts, "NOVA_WAIT", 0.3)
    monkeypatch.setattr(article_parts, "LAB_WAIT", 0.3)
    stop = threading.Event()

    def slow():
        stop.wait(30)
        return {"success": True, "message": "Sunny."}
    try:
        began = time.monotonic()
        made = _slow_parts(slow, key)
        made._news = made._news if key == "news" else SimpleNamespace(headlines=_stories)
        parts = made.gather([key, "news"] if key != "news" else ["news"], SINCE, "")
        took = time.monotonic() - began
    finally:
        stop.set()
    assert took < article_parts.LAB_WAIT + article_parts.PART_WAIT + 1
    by_key = {part.key: part for part in parts}
    assert by_key[key].failed and by_key[key].facts == []
    if key == "lab":
        # With no ntfy there are no alerts to fall back on, so it is the bare failed line.
        assert by_key[key] == Part("lab", [], failed=article_parts.FAILED["lab"])
    else:
        assert by_key[key] == Part(key, [], failed=article_parts.FAILED[key])
    if _other_news(key):
        assert by_key["news"].facts == ["BBC News: Big thing happens."]


@pytest.mark.parametrize("key", PART_ORDER)
def test_failing_part_never_stops_the_rest(key):
    def boom():
        raise ValueError("secret words")
    made = _slow_parts(boom, key)
    made._news = made._news if key == "news" else SimpleNamespace(headlines=_stories)
    parts = made.gather([key, "news"] if key != "news" else ["news"], SINCE, "")
    by_key = {part.key: part for part in parts}
    assert by_key[key].failed == article_parts.FAILED[key] and by_key[key].facts == []
    if _other_news(key):
        assert by_key["news"].facts == ["BBC News: Big thing happens."]


def test_a_lab_which_overruns_falls_back_to_the_alerts(monkeypatch):
    monkeypatch.setattr(article_parts, "LAB_WAIT", 0.3)
    monkeypatch.setattr(article_parts, "PART_WAIT", 0.2)
    stop = threading.Event()

    class Slow(Helper):
        def ask_quietly(self, job, about, quoted, wait):
            stop.wait(30)

    sentence = "My helper didn't answer in time, so these are the alerts alone."
    try:
        alerts = [alert("Backup late")]
        parts = make(helper=Slow(), ntfy=SimpleNamespace(since=lambda when: alerts)).gather(["lab"], SINCE, "")
        assert parts == [Part("lab", ["Backup late"], failed=sentence, quoted=True, needs_look=True)]
        parts = make(helper=Slow()).gather(["lab"], SINCE, "")
        assert parts == [Part("lab", ["No alerts came in."], failed=sentence)]
    finally:
        stop.set()


def test_the_helper_is_given_less_than_the_labs_whole_time():
    helper = Helper(done({"items": [], "ideas": []}))
    make(helper=helper).lab(SINCE)
    assert helper.calls[0][3] == article_parts.LAB_WAIT - 30


def test_lab_sends_alerts_quoted():
    helper = Helper(done({"items": [{"what": "Backup sync failed", "state": "still_wrong", "sure": "high"},
                                    {"what": "Disk full", "state": "put_right", "sure": "medium"}],
                          "ideas": ["Move the logs", "  "]}))
    alerts = [alert("Backup", "sync failed"), alert("Disk", "full")]
    part = make(helper=helper, ntfy=SimpleNamespace(since=lambda when: alerts)).lab(SINCE)
    assert helper.calls[0][2] == "Backup. sync failed.\nDisk. full."
    assert "Wednesday" in helper.calls[0][0]
    assert part.facts == ["Backup sync failed: still wrong (high).", "Disk full: put right (medium).",
                          "Idea: Move the logs"]
    assert part.needs_look and part.quoted and part.jobs == ["job1"] and not part.failed


def test_lab_with_everything_put_right_needs_no_look():
    helper = Helper(done({"items": [{"what": "Disk full", "state": "put_right", "sure": "low"}], "ideas": []}))
    part = make(helper=helper, ntfy=SimpleNamespace(since=lambda when: [alert("Disk")])).lab(SINCE)
    assert not part.needs_look


def test_lab_with_plain_text_answer_uses_say_and_headlines():
    helper = Helper(done(None, say="One backup failed overnight."))
    part = make(helper=helper, ntfy=SimpleNamespace(since=lambda when: [alert("Backup late", "x")])).lab(SINCE)
    assert part.facts == ["One backup failed overnight.", "Backup late"]
    assert part.needs_look and part.quoted and part.jobs == ["job1"] and not part.failed


def test_lab_with_plain_text_answer_and_no_alerts_needs_no_look():
    part = make(helper=Helper(done(None, say="All quiet."))).lab(SINCE)
    assert part.facts == ["All quiet."] and not part.needs_look


@pytest.mark.parametrize("answer", [None, {"id": "j", "status": "failed", "say": "", "full": "", "items": None}])
def test_lab_falls_back_to_alerts(answer):
    sentence = "My helper couldn't be asked, so these are the alerts alone."
    part = make(helper=Helper(answer), ntfy=SimpleNamespace(since=lambda when: [alert("Backup late")])).lab(SINCE)
    assert part.facts == ["Backup late"] and part.failed == sentence and part.jobs == []
    part = make(helper=Helper(answer)).lab(SINCE)
    assert part.facts == ["No alerts came in."] and part.failed == sentence


def test_alerts_since_gives_the_headlines_and_none_without_ntfy():
    asked = []

    def since(when):
        asked.append(when)
        return [alert("Disk"), alert("Backup late")]
    assert make(ntfy=SimpleNamespace(since=since)).alerts_since(SINCE) == ["Disk", "Backup late"]
    assert asked == [SINCE]
    assert make(ntfy=None).alerts_since(SINCE) == []


def test_the_lab_without_ntfy_still_asks_the_helper():
    helper = Helper(done({"items": [{"what": "Backup sync failed", "state": "still_wrong", "sure": "high"}],
                          "ideas": []}))
    part = make(helper=helper, ntfy=None).lab(SINCE)
    assert helper.calls[0][2] == ""
    assert part.facts == ["Backup sync failed: still wrong (high)."] and part.needs_look and not part.failed


@pytest.mark.parametrize("helper", [None, Helper(done({"items": [], "ideas": []}), set_up=False)])
def test_the_lab_with_neither_helper_nor_ntfy_is_left_out_silently(helper):
    assert make(helper=helper, ntfy=None).gather(["lab"], SINCE, "") == [Part("lab", [])]
    assert helper is None or helper.calls == []


@pytest.mark.parametrize("answer", [None, {"id": "j", "status": "failed", "say": "", "full": "", "items": None}])
def test_the_lab_with_the_helper_unreachable_and_no_ntfy_says_so_alone(answer):
    assert make(helper=Helper(answer), ntfy=None).lab(SINCE) == Part("lab", [], failed="My helper couldn't be asked.")


def test_lab_sends_the_newest_alerts_within_the_helpers_room():
    alerts = [alert(f"Alert {number:02d}", "x" * 390, at=SINCE + number) for number in range(30)]
    helper = Helper(done({"items": [], "ideas": []}))
    make(helper=helper, ntfy=SimpleNamespace(since=lambda when: alerts)).lab(SINCE)
    quoted = helper.calls[0][2]
    lines = quoted.split("\n")
    assert lines[0].startswith("Alert 29.") and len(quoted) <= article_parts.helper_module.MOST_QUOTED
    assert all(len(line) <= 500 for line in lines)
    left = 30 - (len(lines) - 1)
    assert 0 < left < 30 and lines[-1] == f"{left} earlier alerts were left out."
    assert lines[-2].startswith(f"Alert {left:02d}.")


def test_lab_cuts_each_alerts_details_and_names_one_left_out():
    helper = Helper(done({"items": [], "ideas": []}))
    alerts = [alert(f"Alert {number:02d}", "z" * 7600, at=SINCE + number) for number in range(16)]
    make(helper=helper, ntfy=SimpleNamespace(since=lambda when: alerts)).lab(SINCE)
    lines = helper.calls[0][2].split("\n")
    assert len(lines) == 16 and all(len(line) == 500 for line in lines[:15])
    assert lines[0].startswith("Alert 15.") and lines[-1] == "1 earlier alert was left out."


@pytest.mark.parametrize("alerts, facts, looks", [([alert("Backup late"), alert("Disk full")],
                                                  ["Backup late", "Disk full"], True),
                                                 ([], ["No alerts came in."], False)])
def test_lab_with_no_helper_set_up_says_the_alerts_without_a_failed_line(alerts, facts, looks):
    helper = Helper(done({"items": [], "ideas": []}), set_up=False)
    part = make(helper=helper, ntfy=SimpleNamespace(since=lambda when: alerts)).lab(SINCE)
    assert part == Part("lab", facts, quoted=looks, needs_look=looks) and helper.calls == []


def test_lab_says_since_with_the_date_when_it_is_over_six_days_back():
    helper = Helper(done({"items": [], "ideas": []}))
    now = datetime(2026, 12, 24, 8, 0)
    make(helper=helper, now=lambda: now).lab(datetime(2026, 12, 23, 7, 50).timestamp())
    assert "since Wednesday 07:50," in helper.calls[0][0]
    make(helper=helper, now=lambda: now).lab(datetime(2026, 12, 16, 7, 50).timestamp())
    assert "since Wednesday 16 December 07:50," in helper.calls[1][0]


@pytest.mark.parametrize("ntfy, line, facts", [
    (SimpleNamespace(since=lambda when: [alert("Backup late")]),
     "My helper stopped at one of its limits, so these are the alerts alone.", ["Backup late"]),
    (None, "My helper stopped at one of its limits.", [])])
def test_lab_says_when_the_helper_had_reached_its_limit(ntfy, line, facts):
    limit = {"id": "j", "status": "limit", "say": "", "full": "", "items": None}
    part = make(helper=Helper(limit), ntfy=ntfy).lab(SINCE)
    assert part.failed == line and part.facts == facts and part.jobs == []


def test_lab_reused_when_under_an_hour():
    helper = Helper(done({"items": [], "ideas": []}))
    kept = Part("lab", ["Kept."], jobs=["old"])
    parts = make(helper=helper).gather(["lab"], SINCE, "", reuse_lab=kept)
    assert parts == [kept] and helper.calls == []


def test_nova_part_only_when_something_happened():
    assert make().nova(SINCE, "0.9.22", False).facts == []
    assert make().nova(SINCE, "0.9.21", False).facts == ["Nova updated to 0.9.22."]
    assert make(unclean_since=lambda since: ["Nova restarted after a problem."]).nova(
        SINCE, "0.9.22", False).facts == ["Nova restarted after a problem."]
    assert make(pis_away=lambda: ["bedroom"]).nova(SINCE, "0.9.22", False).facts == [
        "The Pi called bedroom isn't connected."]
    assert make().nova(SINCE, "0.9.22", True).facts == ["Google needs you to sign in again on the settings page."]
    usage = SimpleNamespace(summary=lambda: {"daily_limit_pounds": 1.0},
                            spent_on=lambda day: 1.2 if day == TODAY - timedelta(days=1) else 0.0)
    assert make(usage=usage).nova(SINCE, "0.9.22", False).facts == [
        "Yesterday Claude cost £1.20, over your £1.00 limit."]


def test_nova_part_without_usage_leaves_the_spending_out():
    assert make(usage=None).nova(SINCE, "0.9.22", False) == Part("nova", [])
    assert make(usage=None).nova(SINCE, "0.9.21", False).facts == ["Nova updated to 0.9.22."]


def test_coming_up_without_a_calendar_or_a_clock_has_what_there_is():
    clock = SimpleNamespace(due_by=lambda until: ["7:00 AM alarm"])
    assert make(calendar=None, clock=clock).coming_up() == (Part("coming_up", ["Due today: 7:00 AM alarm."]), False)
    assert make(calendar=None, clock=None).coming_up() == (Part("coming_up", []), False)


@pytest.mark.parametrize("missing, key", [("calendar", "leaving"), ("journeys", "leaving"), ("weather", "weather"),
                                          ("football", "football"), ("news", "news")])
def test_a_part_whose_source_isnt_set_up_is_left_out_silently(missing, key):
    # A Work shift today, so the leaving time would be asked if it could be.
    parts = leaving_parts([timed(11)])
    setattr(parts, f"_{missing}", None)
    assert parts.gather([key], SINCE, "") == [Part(key, [])]


def test_coming_up_today_and_tomorrow():
    events = [{"summary": "Dentist", "start": datetime(2026, 12, 24, 9, 30), "all_day": False},
              {"summary": "Christmas Eve", "start": date(2026, 12, 24), "all_day": True},
              {"summary": "Gym", "start": datetime(2026, 12, 25, 7, 0), "all_day": False}]
    calendar = SimpleNamespace(events=lambda first, days, leave_out=frozenset(): events, left_out=lambda: set())
    clock = SimpleNamespace(due_by=lambda until: ["7:00 AM alarm"])
    part, sign_in = make(calendar=calendar, clock=clock).coming_up()
    assert part.facts == ["Today at 09:30: Dentist.", "Today: Christmas Eve.", "Tomorrow at 07:00: Gym.",
                          "Due today: 7:00 AM alarm."]
    assert part.quoted and not sign_in


def test_a_slow_calendar_doesnt_starve_nova(monkeypatch):
    monkeypatch.setattr(article_parts, "PART_WAIT", 0.3)
    stop = threading.Event()

    def slow(*args, **kwargs):
        stop.wait(30)
        return []
    calendar = SimpleNamespace(events=slow, left_out=lambda: set())

    def pis_away():
        time.sleep(0.1)
        return ["bedroom"]
    try:
        parts = make(calendar=calendar, pis_away=pis_away).gather(["nova", "coming_up"], SINCE, "0.9.22")
    finally:
        stop.set()
    assert parts[0].facts == ["The Pi called bedroom isn't connected."] and not parts[0].failed
    assert parts[1].failed


def test_coming_up_says_when_google_needs_a_sign_in():
    def refuse(*args, **kwargs):
        raise SignInNeeded("no")
    calendar = SimpleNamespace(events=refuse, left_out=lambda: set())
    part, sign_in = make(calendar=calendar).coming_up()
    assert sign_in and part.failed and part.facts == []
    parts = make(calendar=calendar).gather(["coming_up", "nova"], SINCE, "0.9.22")
    assert parts[0].facts == ["Google needs you to sign in again on the settings page."]


def leaving_parts(events, answer=None, asked=None):
    def ask(place, mode, leave, day, offer):
        if asked is not None:
            asked.append((place, mode, leave, day, offer))
        return answer or {"success": True, "message": "Leave by 08:15."}
    calendar = SimpleNamespace(activity_calendars=lambda: {"work": {"id": "w"}}, calendars=lambda: [],
                               events=lambda first, days, calendar_ids=None: events)
    return make(calendar=calendar, journeys=SimpleNamespace(ask=ask), now=lambda: datetime(2026, 12, 26, 9, 50))


def timed(hour, minute=0, day=26):
    return {"summary": "Shift", "start": datetime(2026, 12, day, hour, minute), "all_day": False}


def test_leaving_only_for_activity_today():
    asked = []
    part = leaving_parts([timed(11)], asked=asked).leaving()
    assert part.facts == ["Leave by 08:15."]
    assert asked == [("Work", "driving", True, "2026-12-26", False)]
    asked.clear()
    assert leaving_parts([], asked=asked).leaving().facts == [] and asked == []


def test_leaving_is_silent_when_google_needs_a_sign_in():
    def sign_in():
        raise SignInNeeded("no")
    calendar = SimpleNamespace(calendars=sign_in, activity_calendars=lambda: {}, events=lambda *a, **k: [])
    part = make(calendar=calendar, journeys=SimpleNamespace(ask=lambda *a, **k: {}),
                now=lambda: datetime(2026, 12, 26, 9, 50)).leaving()
    assert part.facts == [] and not part.failed


def test_leaving_ignores_events_all_day_started_or_over():
    asked = []
    started, all_day = timed(9), {"summary": "Away", "start": date(2026, 12, 26), "all_day": True}
    part = leaving_parts([started, all_day], asked=asked).leaving()
    assert part.facts == [] and not part.failed and asked == []


def test_leaving_says_nothing_of_a_place_nova_isnt_sure_of():
    # Nobody is there to say whether it is the one.
    asks = {"success": True, "message": "The nearest I found is Work, York. Is that the one?", "ask_first": "a yes"}
    part = leaving_parts([timed(14)], answer=asks).leaving()
    assert part.facts == [] and not part.failed


def test_leaving_says_when_the_time_couldnt_be_worked_out():
    refused = {"success": False, "message": "I couldn't get a journey time."}
    part = leaving_parts([timed(11)], answer=refused).leaving()
    assert part.facts == [] and part.failed == "The time to leave couldn't be worked out."


def test_football_today_and_results_since():
    local = NOW.astimezone()
    today_game = match("1", "Liverpool", "Arsenal", local.replace(hour=17, minute=30))
    result = match("2", "Liverpool", "Arsenal", local - timedelta(hours=10), "post", (2, 1))
    old = match("3", "Liverpool", "Chelsea", local - timedelta(days=5), "post", (0, 0))
    football = SimpleNamespace(read=lambda: Reading((
        team(next=[today_game], last=[result, old]),
        team("Stale FC", stale=True, next=[match("4", "Stale FC", "Other", local.replace(hour=12))])),
        (), False))
    part = make(football=football).football(SINCE)
    assert part.facts == ["Liverpool play Arsenal at 17:30 (Premier League).",
                          "Liverpool 2, Arsenal 1, full time yesterday (Premier League)."]


@pytest.mark.parametrize("hours_back, when", [
    (2, "today"), (10, "yesterday"), (24 * 3 - 1, "on Monday"), (24 * 6, "on Friday"),
    (24 * 9, "on Tuesday 15 December")])
def test_football_results_say_their_day(hours_back, when):
    # NOW is Thursday 24 December, 08:00.
    local = NOW.astimezone()
    result = match("2", "Liverpool", "Tottenham Hotspur", local - timedelta(hours=hours_back), "post", (2, 1))
    football = SimpleNamespace(read=lambda: Reading((team(last=[result]),), (), False))
    part = make(football=football).football(SINCE - 86400 * 10)
    assert part.facts == [f"Liverpool 2, Tottenham Hotspur 1, full time {when} (Premier League)."]


def test_football_off_match_not_today_says_its_day():
    local = NOW.astimezone()
    off = match("1", "Liverpool", "Arsenal", local - timedelta(days=3), "post", phase="off", clock="Postponed")
    football = SimpleNamespace(read=lambda: Reading((team(last=[off]),), (), False))
    part = make(football=football).football(SINCE - 86400 * 10)
    assert part.facts == ["Liverpool v Arsenal, due on Monday, is postponed (Premier League)."]


def test_football_all_stale_says_it_couldnt_be_reached():
    football = SimpleNamespace(read=lambda: Reading((team(stale=True),), (), False))
    assert make(football=football).football(SINCE).failed == "The football couldn't be reached."


def test_news_headlines_quoted():
    stories = [Headline("BBC News", "Big thing happens.", "More about it.", None),
               Headline("BBC News", "Second", "", None)]
    part = make(news=SimpleNamespace(headlines=lambda: stories)).news()
    assert part.facts == ["BBC News: Big thing happens. More about it.", "BBC News: Second."]
    assert part.quoted


def test_news_with_no_stories_says_so():
    part = make().news()
    assert part.facts == [] and part.failed == "The news couldn't be had."


def test_coming_up_counts_what_began_before_today_as_today():
    events = [{"summary": "Night shift", "start": datetime(2026, 12, 23, 22, 0),
               "end": datetime(2026, 12, 24, 10, 0), "all_day": False},
              {"summary": "Early shift", "start": datetime(2026, 12, 23, 22, 0),
               "end": datetime(2026, 12, 24, 6, 0), "all_day": False},
              {"summary": "Christmas break", "start": date(2026, 12, 20), "end": None, "all_day": True}]
    calendar = SimpleNamespace(events=lambda first, days, leave_out=frozenset(): events, left_out=lambda: set())
    part, _ = make(calendar=calendar).coming_up()
    assert part.facts == ["Today: Night shift, until 10:00.", "Still on: Christmas break."]


def test_coming_up_leaves_out_what_has_ended_today_and_says_what_is_on_now():
    # An article written again later in the day still gave a shift that had passed as coming.
    events = [{"summary": "Early shift", "start": datetime(2026, 12, 24, 5, 0), "end": datetime(2026, 12, 24, 7, 30),
               "all_day": False},
              {"summary": "Breakfast", "start": datetime(2026, 12, 24, 7, 0), "end": datetime(2026, 12, 24, 8, 0),
               "all_day": False},
              {"summary": "Uni", "start": datetime(2026, 12, 24, 7, 0), "end": datetime(2026, 12, 24, 9, 0),
               "all_day": False},
              {"summary": "Overnight", "start": datetime(2026, 12, 24, 6, 0), "end": datetime(2026, 12, 25, 6, 0),
               "all_day": False},
              {"summary": "Dentist", "start": datetime(2026, 12, 24, 9, 30), "end": datetime(2026, 12, 24, 10, 0),
               "all_day": False},
              {"summary": "Christmas Eve", "start": date(2026, 12, 24), "end": date(2026, 12, 25), "all_day": True}]
    calendar = SimpleNamespace(events=lambda first, days, leave_out=frozenset(): events, left_out=lambda: set())
    part, _ = make(calendar=calendar).coming_up()
    assert part.facts == ["Today: Uni, on now until 09:00.", "Today: Overnight, on now until Friday 06:00.",
                          "Today at 09:30: Dentist.", "Today: Christmas Eve."]


def test_coming_up_names_the_day_a_timed_event_ends_on_when_it_isnt_today():
    events = [{"summary": "Trip", "start": datetime(2026, 12, 23, 22, 0),
               "end": datetime(2026, 12, 26, 10, 0), "all_day": False}]
    calendar = SimpleNamespace(events=lambda first, days, leave_out=frozenset(): events, left_out=lambda: set())
    part, _ = make(calendar=calendar).coming_up()
    assert part.facts == ["Today: Trip, until Saturday 10:00."]


def test_leaving_reads_the_calendars_again_first():
    order = []
    calendar = SimpleNamespace(
        calendars=lambda: order.append("calendars"),
        activity_calendars=lambda: order.append("activities") or {"work": {"id": "w"}},
        events=lambda first, days, calendar_ids=None: [timed(11)])
    parts = make(calendar=calendar, journeys=SimpleNamespace(ask=lambda *a, **k: {"success": True, "message": "Go."}),
                 now=lambda: datetime(2026, 12, 26, 9, 50))
    assert parts.leaving().facts == ["Go."] and order == ["calendars", "activities"]


def test_football_and_weather_text_is_marked_quoted():
    local = NOW.astimezone()
    football = SimpleNamespace(read=lambda: Reading(
        (team(next=[match("1", "Liverpool", "Arsenal", local.replace(hour=17, minute=30))]),), (), False))
    assert make(football=football).football(SINCE).quoted
    assert not make().football(SINCE).quoted
    assert make().weather().quoted


@pytest.mark.parametrize("clock, words", [("Postponed", "is postponed"), ("Abandoned", "was abandoned"),
                                          ("Canceled", "is cancelled"), ("", "is off")])
def test_football_off_matches_are_said_as_off_in_any_state(clock, words):
    local = NOW.astimezone()
    for state in ("pre", "in", "post"):
        off = match("1", "Liverpool", "Arsenal", local.replace(hour=15), state, (0, 0), phase="off", clock=clock)
        football = SimpleNamespace(read=lambda off=off: Reading((team(next=[off]),), (), False))
        part = make(football=football).football(SINCE)
        assert part.facts == [f"Liverpool v Arsenal {words} (Premier League)."]
        assert not any("full time" in fact or "in play" in fact for fact in part.facts)


def test_football_off_since_the_last_article_is_said_and_an_older_one_isnt():
    local = NOW.astimezone()
    recent = match("1", "Liverpool", "Arsenal", local - timedelta(hours=10), "post", phase="off", clock="Postponed")
    old = match("2", "Liverpool", "Chelsea", local - timedelta(days=5), "post", phase="off", clock="Postponed")
    football = SimpleNamespace(read=lambda: Reading((team(last=[recent, old]),), (), False))
    assert make(football=football).football(SINCE).facts == ["Liverpool v Arsenal, due yesterday, is postponed (Premier League)."]
