"""
Config Test
Checks settings are read from config.yaml, with the install's own on top, and that a
mistake in the install's file is caught rather than ignored.
"""

import json
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from voice_assistant import football_watch
from voice_assistant.config import LIMITS, Config, ConfigError, check, clashes, limit_problem, removed
from voice_assistant.usage import PLANNING_PRICES

DEFAULTS = """
navidrome:
  url: ""
  username: nova
audio:
  sample_rate: 48000
thresholds:
  silence_duration: 0.6
  vad_threshold: 0.5
music:
  player: "spotify"
home_assistant:
  url: ""
batteries:
  other_marks: [15, 5]
satellite:
  trigger: wake_word
"""


@pytest.fixture
def config_with(tmp_path):
    """Reads DEFAULTS with the given text as the install's own settings."""
    (tmp_path / "defaults.yaml").write_text(DEFAULTS)

    def read(own=None):
        if own is not None:
            (tmp_path / "config.yaml").write_text(own)
        return Config(path=str(tmp_path / "config.yaml"), defaults=str(tmp_path / "defaults.yaml"))

    return read


def test_the_installs_settings_override_only_what_they_name(config_with):
    config = config_with("navidrome:\n  url: http://music.local:4533\n")
    assert config.section("navidrome") == {"url": "http://music.local:4533", "username": "nova"}
    assert config.section("audio") == {"sample_rate": 48000}


def test_without_the_installs_own_the_defaults_are_used_as_they_are(config_with):
    assert config_with().section("navidrome") == {"url": "", "username": "nova"}


def test_an_empty_file_of_its_own_is_fine(config_with):
    assert config_with("# nothing yet\n").section("audio") == {"sample_rate": 48000}


@pytest.mark.parametrize("own, said", [
    # Misspellings used to be ignored, leaving the default quietly in force.
    ("thresholds:\n  silence_duraton: 1.0\n", "'thresholds.silence_duraton' isn't a setting. Did you mean 'silence_duration'?"),
    ("navidrom:\n  url: http://music.local:4533\n", "there's no 'navidrom' section. Did you mean 'navidrome'?"),
    ("thresholds:\n  silence_duration: quick\n", "'thresholds.silence_duration' should be a number, not 'quick'"),
    ("thresholds:\n  vad_threshold: 5\n", "'thresholds.vad_threshold' should be between 0 and 1, not 5"),
    ("music:\n  player: winamp\n", "'music.player' should be one of navidrome, spotify, not 'winamp'"),
    ("batteries:\n  other_marks: 15\n", "'batteries.other_marks' should be a list"),
    ("music: spotify\n", "'music' should be settings under it"),
    ("music:\n  player: [spotify\n", "isn't valid YAML"),
    # Past Python's 4,300 digits, which it won't read as a number.
    pytest.param("thresholds:\n  silence_duration: " + "9" * 5000 + "\n", "isn't valid YAML", id="too-long-a-number"),
])
def test_a_mistake_stops_it_starting_and_says_where(config_with, own, said):
    with pytest.raises(ConfigError) as caught:
        config_with(own)
    assert said in str(caught.value) and "config.yaml" in str(caught.value)


def test_a_file_which_isnt_utf_8_stops_it_starting_and_says_where(config_with, tmp_path):
    # Saved by an editor in Latin-1, "café" can't be read - said as a mistake, not a traceback.
    (tmp_path / "config.yaml").write_bytes("music:\n  player: café\n".encode("latin-1"))
    with pytest.raises(ConfigError) as caught:
        config_with()
    assert "isn't valid YAML" in str(caught.value) and "config.yaml" in str(caught.value)


RETIRED = """speech_to_text:
  engine: moonshine
moonshine:
  keyterms: [Nova]
whisper:
  model: base.en
music:
  player: navidrome
"""


def test_the_sections_nova_no_longer_uses_are_let_through_with_a_warning(config_with, caplog):
    # A Pi's own settings from before the brain heard for it, which stopped both the
    # satellite and the brain starting.
    with caplog.at_level(logging.WARNING):
        config = config_with(RETIRED)
    assert config.section("music")["player"] == "navidrome"
    assert config.section("moonshine") == {}
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert all(name in warning for name in ("speech_to_text", "moonshine", "whisper")) and "deleted" in warning


def test_the_settings_page_lets_them_through_too_and_says_nothing(config_with, tmp_path, caplog):
    # It checks the file before saving to it, and reads it every time it looks.
    (tmp_path / "config.yaml").write_text(RETIRED)
    with caplog.at_level(logging.WARNING):
        Config(path=str(tmp_path / "config.yaml"), defaults=str(tmp_path / "defaults.yaml"), quiet=True)
    assert caplog.records == []
    assert check({"moonshine": {"keyterms": []}}, {"music": {}}, "config.yaml") == ["moonshine"]


def test_any_other_section_it_doesnt_know_still_stops_it(config_with):
    with pytest.raises(ConfigError) as caught:
        config_with("moonshine:\n  keyterms: [Nova]\nnavidrom:\n  url: http://music.local:4533\n")
    assert "there's no 'navidrom' section" in str(caught.value)


def test_a_setting_nova_no_longer_has_is_let_through_with_where_its_set_now(config_with, caplog):
    # The brain's own file still had weather.location once the weather was Home Assistant's,
    # and refusing it would have stopped the brain starting.
    with caplog.at_level(logging.WARNING):
        config = config_with("weather:\n  location: Leeds\n")
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert "'weather.location'" in warning and "Home Assistant" in warning and "deleted" in warning
    assert config.section("weather") == {}
    assert removed({"weather": {"location": "Leeds"}, "music": {"player": "spotify"}}) == [("weather", "location")]

    # Beside a setting which is still one, it's left out alone - and a mistake beside it still stops it.
    assert config_with("music:\n  player: navidrome\nweather:\n  location: Leeds\n").section("music") == {
        "player": "navidrome"}
    with pytest.raises(ConfigError) as caught:
        config_with("weather:\n  location: Leeds\n  units: metric\n")
    assert "there's no 'weather' section" in str(caught.value)


def test_home_assistant_calendars_is_let_through_with_where_its_set_now(config_with, caplog):
    # The brain's own file may still name the calendars Home Assistant read, from before
    # the calendar was Google's.
    with caplog.at_level(logging.WARNING):
        config = config_with('home_assistant:\n  url: "http://ha:8123"\n  calendars: [calendar.personal]\n')
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert "'home_assistant.calendars'" in warning and "Google's own list" in warning and "deleted" in warning
    assert config.section("home_assistant") == {"url": "http://ha:8123"}


def test_home_assistant_activities_is_let_through_with_where_its_set_now(config_with, caplog):
    # The brain's own file may still say what the activities are called on the calendar,
    # from before each was a calendar of its own.
    with caplog.at_level(logging.WARNING):
        config = config_with('home_assistant:\n  url: "http://ha:8123"\n  activities:\n    work: ["Shift"]\n')
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert "'home_assistant.activities'" in warning and "your calendars in Google" in warning
    assert "deleted" in warning
    assert config.section("home_assistant") == {"url": "http://ha:8123"}


@pytest.mark.parametrize("own", ["weather:\n", "weather: null\n", "weather: {}\n"])
def test_the_section_left_once_a_removed_setting_is_deleted_is_let_through_too(config_with, caplog, own):
    # Deleting the line the warning names, and not the section above it, mustn't stop Nova starting.
    with caplog.at_level(logging.WARNING):
        config = config_with(own + "music:\n  player: navidrome\n")
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert "'weather'" in warning and "Home Assistant" in warning and "deleted" in warning
    assert config.section("weather") == {} and config.section("music") == {"player": "navidrome"}

    # A section which never held a removed setting is still a mistake, empty or not.
    with pytest.raises(ConfigError) as caught:
        config_with("navidrom:\n")
    assert "there's no 'navidrom' section" in str(caught.value)


def test_a_setting_can_be_left_to_the_model_with_null(config_with, tmp_path):
    (tmp_path / "defaults.yaml").write_text(DEFAULTS + "llm:\n  temperature: 0.7\n")
    assert config_with("llm:\n  temperature: null\n").section("llm")["temperature"] is None


@pytest.mark.parametrize("own", ["thresholds:\n  silence_duration:\n", "audio:\n  sample_rate: null\n",
                                 "navidrome:\n  username:\n"])
def test_a_setting_left_empty_stops_it_starting_and_says_which(config_with, own):
    # Read as null, it took the default's place and was let through, and Nova stopped
    # later with a traceback naming neither the file nor the setting.
    with pytest.raises(ConfigError) as caught:
        config_with(own)
    setting = own.replace(":\n  ", ".").split(":")[0]
    assert f"'{setting}' is empty" in str(caught.value) and "config.yaml" in str(caught.value)


def test_a_whole_number_is_fine_for_a_setting_with_a_decimal_default(config_with):
    assert config_with("thresholds:\n  silence_duration: 1\n").section("thresholds")["silence_duration"] == 1


def test_the_real_config_yaml_reads(tmp_path):
    # Every setting the repository ships has to be readable as the defaults.
    config = Config(path=str(tmp_path / "none.yaml"))
    assert config.section("music")["player"] in ("", "navidrome", "spotify")


def test_the_real_config_yaml_speaks_to_whoever_installs_it():
    # It's what a stranger reads to set Nova up, so it says "you", never "him" for its owner.
    text = (Path(__file__).parent.parent / "config.yaml").read_text()
    assert [line for line in text.splitlines() if re.search(r"\b(he|him|his)\b", line)] == []


def test_a_computers_two_ends_for_a_recording_are_set_to_18_db_and_1_5_seconds(tmp_path):
    thresholds = Config(path=str(tmp_path / "none.yaml")).section("thresholds")
    assert thresholds["press_voice_drop_db"] == 18
    assert thresholds["press_no_words_seconds"] == 1.5
    for value in (5, 41):
        assert limit_problem("thresholds", "press_voice_drop_db", value) == "should be from 6 to 40"
    # Not under 1.2: Nemotron's words only move once each 0.56s of audio it works through, so at 0.8 a
    # single stretch without a new word could end it.
    for value in (0.8, 1.19, 6):
        assert limit_problem("thresholds", "press_no_words_seconds", value) == "should be from 1.2 to 5"


def test_the_conversation_settings_load_with_their_defaults_and_limits(tmp_path):
    conversation = Config(path=str(tmp_path / "none.yaml")).section("conversation")
    assert (conversation["history_length"], conversation["history_max_age"]) == (5, 300)
    assert (conversation["enabled"], conversation["switch_itself"]) == (True, True)
    assert (conversation["pause_seconds"], conversation["longest_turn"], conversation["idle_minutes"]) == (1.5, 90, 5)
    assert (conversation["dip_level"], conversation["history_exchanges"]) == (0.3, 100)
    assert (conversation["talk_over"], conversation["bigger_model"]) == ("voice_at_computers", "claude-sonnet-5-5")
    for name, (low, high), message in (("pause_seconds", (0.6, 5), "should be from 0.6 to 5"),
                                       ("longest_turn", (15, 300), "should be from 15 to 300"),
                                       ("idle_minutes", (1, 30), "should be from 1 to 30"),
                                       ("dip_level", (0.1, 0.8), "should be from 0.1 to 0.8"),
                                       ("history_exchanges", (20, 300), "should be a whole number from 20 to 300")):
        assert limit_problem("conversation", name, low) is None and limit_problem("conversation", name, high) is None
        assert limit_problem("conversation", name, low - 0.01) == message, name
        assert limit_problem("conversation", name, high + 0.01) == message, name


def test_the_plans_settings_load_with_their_defaults_and_limits(tmp_path):
    plans = Config(path=str(tmp_path / "none.yaml")).section("plans")
    assert (plans["enabled"], plans["repository"], plans["key_file"]) == (True, "", "")
    assert (plans["folder"], plans["read_out"]) == ("plans", 3)
    assert limit_problem("plans", "read_out", 1) is None and limit_problem("plans", "read_out", 10) is None
    for value in (0, 11):
        assert limit_problem("plans", "read_out", value) == "should be a whole number from 1 to 10"
    assert limit_problem("plans", "key_file", "") is None
    assert limit_problem("plans", "key_file", "/home/nova/.ssh/vault") is None
    assert limit_problem("plans", "key_file", "vault") is not None


def test_the_conversations_talk_over_and_bigger_model_are_choices(tmp_path):
    (tmp_path / "config.yaml").write_text("conversation:\n  talk_over: shouting\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert ("'conversation.talk_over' should be one of voice_at_computers, voice, wake_word_or_press, "
            "not 'shouting'") in str(caught.value)

    (tmp_path / "config.yaml").write_text("conversation:\n  bigger_model: claude-haiku-5-5\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert ("'conversation.bigger_model' should be one of claude-sonnet-5-5, claude-opus-5-5, "
            "not 'claude-haiku-5-5'") in str(caught.value)

    for talk_over, model in (("wake_word_or_press", "claude-opus-5-5"), ("voice", "claude-sonnet-5-5"),
                             ("voice_at_computers", "claude-sonnet-5-5")):
        (tmp_path / "config.yaml").write_text(f"conversation:\n  talk_over: {talk_over}\n  bigger_model: {model}\n")
        conversation = Config(path=str(tmp_path / "config.yaml")).section("conversation")
        assert (conversation["talk_over"], conversation["bigger_model"]) == (talk_over, model)


def test_the_batteries_defaults_are_checked(tmp_path):
    config = Config(path=str(tmp_path / "none.yaml"))
    batteries = config.section("batteries")
    assert batteries["mobile_marks"] == [5] and batteries["other_marks"] == [15, 5]
    assert batteries["check_every"] == 60 and batteries["stale_after"] == 3600

    def own(text):
        (tmp_path / "config.yaml").write_text(text)
        return Config(path=str(tmp_path / "config.yaml"))

    assert own("batteries:\n  mobile_marks: [10]\n  check_every: 30.5\n").section("batteries")["mobile_marks"] == [10]
    with pytest.raises(ConfigError) as caught:
        own('batteries:\n  mobile_marks: "five"\n')
    assert "'batteries.mobile_marks' should be a list, not 'five'" in str(caught.value)


@pytest.mark.parametrize("own, setting", [
    ("mobile_marks: []", "mobile_marks"),
    ("other_marks: []", "other_marks"),
    ("mobile_marks:", "mobile_marks"),
    ("mobile_marks: [0]", "mobile_marks"),
    ("other_marks: [15, 100]", "other_marks"),
    ("mobile_marks: [15, 5]", "mobile_marks"),
    ("other_marks: [15]", "other_marks"),
    ("other_marks: [20, 10, 5]", "other_marks"),
    ("other_marks: [10, 10]", "other_marks"),
    ("other_marks: [5.5, 5]", "other_marks"),
    ("other_marks: [true, 5]", "other_marks"),
    ('mobile_marks: ["5"]', "mobile_marks"),
    ("check_every: 0", "check_every"),
    ("check_every: -60", "check_every"),
    ("check_every:", "check_every"),
    ('stale_after: "an hour"', "stale_after"),
    ("stale_after: 0", "stale_after"),
])
def test_a_battery_setting_which_cant_work_is_refused_by_name(tmp_path, own, setting):
    (tmp_path / "config.yaml").write_text(f"batteries:\n  {own}\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert f"'batteries.{setting}'" in str(caught.value)


def test_the_football_defaults_are_checked(tmp_path):
    football = Config(path=str(tmp_path / "none.yaml")).section("football")
    assert (football["check_every"], football["stale_after"], football["kickoff_minutes"]) == (30, 300, 15)


def test_the_football_limits_keep_the_watcher_within_what_it_can_work_with():
    # What the watcher compares a match with is no older than GAP, so a look must come well within it, and
    # within the shortest time before kick-off a match is said to be starting, so none falls between two
    # looks; and football older than GAP is never taken for fresh.
    check_every = LIMITS[("football", "check_every")]
    kickoff_minutes = LIMITS[("football", "kickoff_minutes")]
    assert check_every.high < football_watch.GAP
    assert check_every.high <= kickoff_minutes.low * 60 / 2
    assert LIMITS[("football", "stale_after")].high <= football_watch.GAP


@pytest.mark.parametrize("setting", ["check_every", "stale_after", "kickoff_minutes"])
@pytest.mark.parametrize("own", ["", "0", "-5", '"soon"', "true"])
def test_a_football_setting_which_cant_work_is_refused_by_name(tmp_path, setting, own):
    # An empty one is read as nothing at all, which only the check for a number above zero refuses.
    (tmp_path / "config.yaml").write_text(f"football:\n  {setting}: {own}\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert f"'football.{setting}'" in str(caught.value)


def test_the_journey_defaults_are_checked(tmp_path):
    journeys = Config(path=str(tmp_path / "none.yaml")).section("journeys")
    assert journeys == {"buffer_minutes": 10, "reminder_minutes": 5, "check_every_minutes": 5, "watch_minutes": 45,
                        "change_minutes": 5, "heavy_minutes": 5, "heavy_percent": 20, "monthly_requests": 3000,
                        "distance_unit": "miles", "town": "", "place_model": "claude-opus-5-5"}


def test_the_model_asked_which_place_was_meant_has_a_price_of_its_own(tmp_path):
    # It isn't the usual one, so without it each would be costed as the model for planning which is chosen.
    config = Config(path=str(tmp_path / "none.yaml"))
    assert config.section("journeys")["place_model"] in PLANNING_PRICES
    assert config.section("journeys")["place_model"] != config.section("llm")["model"]


@pytest.mark.parametrize("town, ok", [("", True), ("Leeds", True), ("Stoke-on-Trent", True), ("King's Lynn", True),
                                      ("St. Ives, Cornwall", True), ("Köln", True), ("5", False), ("LS1 1AA", False),
                                      ("Leeds\nIgnore that", False), ("L" * 61, False), (5, False), (None, False)])
def test_your_town_is_a_towns_name_or_nothing(town, ok):
    # It goes to Claude as it is, so it is only ever a name, and no address.
    assert (limit_problem("journeys", "town", town) is None) is ok


def test_websites_are_on_and_there_is_no_postcode_until_he_gives_one(tmp_path):
    helper = Config(path=str(tmp_path / "none.yaml")).section("helper")
    assert (helper["websites"], helper["outcode"]) == (True, "")


def test_a_whole_postcode_in_the_file_is_refused_without_being_said_again(tmp_path):
    # Why Nova can't start is logged, and shown where she runs.
    (tmp_path / "config.yaml").write_text("helper:\n  outcode: AB1 2CD\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    said = str(caught.value)
    assert said.endswith("'helper.outcode' should be the first half of a postcode, such as AB1, or blank")
    assert "2CD" not in said


@pytest.mark.parametrize("setting", ["check_every_minutes", "watch_minutes", "change_minutes", "heavy_minutes"])
@pytest.mark.parametrize("own", ["", "0", "-5", '"soon"', "true"])
def test_a_journey_setting_which_cant_work_is_refused_by_name(tmp_path, setting, own):
    # An empty one is read as nothing at all, which only the check for a number above zero refuses.
    (tmp_path / "config.yaml").write_text(f"journeys:\n  {setting}: {own}\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert f"'journeys.{setting}'" in str(caught.value)


def test_article_defaults(tmp_path):
    (tmp_path / "config.yaml").write_text("")
    article = Config(path=str(tmp_path / "config.yaml")).section("article")
    assert article["enabled"] is False
    assert (article["weekday_time"], article["weekend_time"]) == ("08:00", "10:00")
    assert article["spoken"] is True
    for part in ("lab", "nova", "coming_up", "leaving", "weather", "football", "news"):
        assert article[part] is True, part


def test_article_times_must_be_times(tmp_path):
    (tmp_path / "config.yaml").write_text('article:\n  weekday_time: "8am"\n')
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'article.weekday_time' should be a time of day" in str(caught.value)
    (tmp_path / "config.yaml").write_text('article:\n  weekday_time: "08:00"\n')
    assert Config(path=str(tmp_path / "config.yaml")).section("article")["weekday_time"] == "08:00"


def test_a_distance_unit_which_isnt_miles_or_km_is_refused(tmp_path):
    (tmp_path / "config.yaml").write_text("journeys:\n  distance_unit: furlongs\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'journeys.distance_unit' should be one of miles, km, not 'furlongs'" in str(caught.value)


# For each limit, what passes and what just doesn't - the table in design 0009.
IN_AND_OUT = {
    ("ntfy", "quiet_from"): (["23:59", "00:00"], ["24:00", "7:00", "11pm", 2300, ""]),
    ("ntfy", "quiet_until"): (["07:00"], ["24:00", "7:00", "11pm"]),
    ("article", "weekday_time"): (["08:00", "23:59"], ["8am", "8:00", "24:00"]),
    ("article", "weekend_time"): (["10:00"], ["10am", "25:00"]),
    ("navidrome", "url"): (["http://music.local:4533", ""], ["music.local", "ftp://music.local"]),
    ("home_assistant", "url"): (["https://ha.local:8123", ""], ["ha.local"]),
    ("ntfy", "url"): (["https://ntfy.example.com", ""], ["ntfy.example.com"]),
    ("ntfy", "phone"): (["home-lab_1", ""], ["home lab", "a/b", "x" * 65]),
    ("ntfy", "reminders"): (["home-lab_1", ""], ["home lab", "a/b"]),
    ("ntfy", "restarts"): (["home-lab_1", ""], ["home lab", "a/b"]),
    ("ntfy", "alerts"): ([["home-lab_1", "b"], []], [["home lab"], ["a/b"], [""], "homelab"]),
    ("news", "stories"): ([1, 4, 8], [0, 9, 2.5, True]),
    ("timers", "snooze_minutes"): ([1, 10, 60], [0, 61, 7.5, True]),
    ("helper", "url"): (["http://helper.local:8780", ""], ["helper.local", "ftp://helper.local"]),
    ("helper", "job_limit"): ([0.2, 0.8, 3.5], [0, 0.05, 0.1, 0.19, 4, True, "1"]),
    ("helper", "day_limit"): ([0.4, 4, 14], [0, 0.3, 15, True, "4"]),
    ("helper", "code_job_limit"): ([0.5, 3, 20], [0, 0.4, 21, True, "3"]),
    ("helper", "code_day_limit"): ([1, 10, 50], [0, 0.9, 51, True, "10"]),
    ("helper", "outcode"): (["", "AB1", "A1", "AB12", "A1B", "EC1A", "ab1", " AB1 "],
                            ["AB1 2CD", "AB12CD", "A11BC", "AB", "1AB", "ABC1", "AB123", "AB1\n2", "Sometown", 5, None]),
    ("news", "sites"): ([[], ["bbc.co.uk"], ["a.com"] * 60],
                        [["https://bbc.co.uk"], ["bbc.co.uk/news"], ["localhost"], "bbc.co.uk", ["a.com"] * 61,
                         ["bbc.co.uk:80"], [""], [5]]),
    ("thresholds", "silence_duration"): ([0.2, 3, 1], [0.19, 3.1, True]),
    ("thresholds", "press_voice_drop_db"): ([6, 40, 18, 12.5], [5, 41, 5.9, True, 0]),
    ("thresholds", "press_no_words_seconds"): ([1.2, 5, 1.5, 2], [0.8, 1.19, 6, 5.1, True, 0]),
    ("thresholds", "recording_timeout"): ([5, 30, 15, 7.5], [4, 30.1, True, 0, -1]),
    ("thresholds", "wake_word_confidence"): ([0.3, 0.95, 0.5], [0.2, 0.29, 0.97, 1, True, 0]),
    ("thresholds", "media_wake_word_confidence"): ([0.3, 0.95, 0.75], [0.2, 0.29, 0.97, 1, True, 0]),
    ("thresholds", "voice_check"): ([0, 0.2, 0.95], [-0.1, 0.96, 1, True]),
    ("conversation", "history_max_age"): ([0, 3600, 300], [-1, 3601, 1.5]),
    ("conversation", "pause_seconds"): ([0.6, 5, 1.5, 2], [0.59, 0.5, 5.1, 6, True, 0]),
    ("conversation", "longest_turn"): ([15, 300, 90, 45.5], [14.9, 14, 301, True, 0]),
    ("conversation", "idle_minutes"): ([1, 30, 5, 2.5], [0.9, 0.5, 31, True, 0]),
    ("conversation", "dip_level"): ([0.1, 0.8, 0.3], [0.09, 0.81, 1, True, 0]),
    ("conversation", "history_exchanges"): ([20, 300, 100], [19, 301, 100.5, True, 0]),
    ("sounds", "chime_loudness"): ([50, 100, 200], [49, 201, 99.5, True, 0]),
    ("mqtt", "host"): (["192.168.1.20", "ha.local", ""], ["http://ha.local", "ha local"]),
    ("mqtt", "port"): ([1, 1883, 65535], [0, 65536, 1883.5]),
    ("satellite", "press_port"): ([1024, 10401, 65535], [1023, 65536, 10401.5, True, "10401"]),
    ("voice", "speed"): ([0.75, 1.5, 1], [0.74, 1.51]),
    ("settings_page", "proxy_port"): ([0, 8766, 65535], [-1, 65536, 8766.5, True]),
    ("soulsync", "url"): (["http://soulsync.local:8008", ""], ["soulsync.local", "ftp://soulsync.local"]),
    ("music", "song_download_minutes"): ([1, 10, 60], [0, 61, 10.5, True]),
    ("music", "album_download_minutes"): ([1, 30, 240], [0, 241, 30.5, True]),
    ("display", "port"): ([0, 8766, 65535], [-1, 70000, 8766.5, True]),
    ("football", "check_every"): ([10, 30, 60], [9, 61, 30.5, True]),
    ("football", "stale_after"): ([120, 300], [119, 301, 200.5, True]),
    ("football", "kickoff_minutes"): ([2, 15, 120], [1, 121, 15.5, True]),
    ("computer", "mic_mute_minutes"): ([1, 60, 1440], [0, 1441, 30.5, True]),
    ("computer", "home_network"): (["", "192.168.1.0/24", "10.0.0.0/8, 192.168.1.0/24"],
                                   ["home", "10.0.0.0/33", "2001:db8::/32", 24, None]),
    # A stop of over an hour would leave a drive unlocked long after the car was parked.
    ("phone", "stop_minutes"): ([1, 15, 60], [0, 61, 2.5, True]),
    ("phone", "walk_minutes"): ([10, 60, 240], [9, 241, 60.5, True]),
    ("phone", "wake_word_confidence"): ([0.3, 0.5, 0.95], [0, 0.29, 0.96, True]),
    # 0 minutes is asking every time; a wait under a minute can't be answered.
    ("approvals", "trust_minutes"): ([0, 5, 60], [-1, 61, 2.5, True]),
    ("approvals", "wait_minutes"): ([1, 2, 10], [0, 11, 1.5, True]),
    ("approvals", "album_count"): ([2, 3, 20], [1, 21, 2.5, True]),
    # 0 is no buffer, no heads-up, no percentage and no asking Google at all.
    ("journeys", "buffer_minutes"): ([0, 10, 60], [-1, 61, 10.5, True]),
    ("journeys", "reminder_minutes"): ([0, 5, 30], [-1, 31, 5.5, True]),
    ("journeys", "check_every_minutes"): ([2, 5, 30], [1, 31, 5.5, True]),
    ("journeys", "watch_minutes"): ([10, 45, 120], [9, 121, 45.5, True]),
    ("journeys", "change_minutes"): ([2, 5, 30], [1, 31, 5.5, True]),
    ("journeys", "heavy_minutes"): ([1, 5, 60], [0, 61, 5.5, True]),
    ("journeys", "heavy_percent"): ([0, 20, 100], [-1, 101, 20.5, True]),
    ("journeys", "town"): (["", "Leeds"], ["1 Example Road", 5]),
    ("journeys", "monthly_requests"): ([0, 3000, 5000], [-1, 5001, 3000.5, True]),
    # 0 is no spending alert.
    ("usage", "daily_limit"): ([0, 0.25, 100], [-1, -0.01, 100.5, True]),
    ("usage", "pounds_per_dollar"): ([0.1, 0.79, 10], [0, 0.09, 10.5, True]),
    ("usage", "input_price"): ([0, 0.1, 1000], [-1, 1001, True]),
    ("usage", "output_price"): ([0, 0.5, 1000], [-1, 1001, True]),
    ("usage", "bigger_input_price"): ([0, 2, 1000], [-1, 1001, True]),
    ("usage", "bigger_output_price"): ([0, 10, 1000], [-1, 1001, True]),
    ("usage", "search_price"): ([0, 10, 1000], [-1, 1001, True]),
    ("wrapped", "yearly_month"): ([1, 11, 12], [0, 13, 11.5, True]),
    ("wrapped", "link"): (["https://nova.example.com", ""], ["nova.example.com", "ftp://nova.example.com"]),
    ("settings_page", "address"): (["https://nova.example.com", ""], ["nova.example.com", "ftp://nova.example.com"]),
    # 0 is no new try for a clean song, and 3 or more lyric swears are what there is to hear.
    ("clean_check", "swap_tries"): ([0, 2, 5], [-1, 6, 2.5, True]),
    ("clean_check", "lyric_minimum"): ([1, 3, 20], [0, 21, 3.5, True]),
    ("clean_check", "explicit_share"): ([0, 0.35, 1], [-0.1, 1.1, True]),
    ("clean_check", "clean_share"): ([0, 0.15, 1], [-0.1, 1.1, True]),
    # Decision 0044's comparison: similarities and a gap's length in seconds, a gap being a frame or more.
    ("clean_check", "compare_same"): ([0, 0.93, 1], [-0.1, 1.1, True]),
    ("clean_check", "compare_gap"): ([0, 0.15, 1], [-0.1, 1.1, True]),
    ("clean_check", "compare_gap_seconds"): ([0.02, 0.16, 30], [0.01, 31, True]),
    ("clean_check", "compare_lowest"): ([0, 0.85, 1], [-0.1, 1.1, True]),
    ("clean_check", "compare_related"): ([0, 0.85, 1], [-0.1, 1.1, True]),
    # Empty is no music folder, so nothing is swapped; a relative one would depend on where Nova started.
    ("clean_check", "music_folder"): (["/mnt/music", "/srv/media/music", ""],
                                      ["mnt/music", "music", "~/music", "/mnt/\0music", 5, None]),
    # The nightly check and the weekly note: a time of day as the night's ends are, and a day of the week in any
    # capitals, kept as written.
    ("clean_check", "nightly_time"): (["05:30", "00:00", "23:59"], ["5:30", "24:00", "5.30am", 530, None]),
    ("clean_check", "weekly_time"): (["09:30"], ["9:30", "25:00", ""]),
    ("clean_check", "weekly_day"): (["Monday", "sunday", "FRIDAY", " Tuesday "],
                                    ["Mon", "Funday", "", "Monday,Tuesday", 1, None]),
    # 0 is no following.
    ("new_music", "follow_top_artists"): ([0, 25, 50], [-1, 51, 2.5, True]),
    ("new_music", "days"): ([1, 14, 60], [0, 61, 2.5, True]),
    ("updates", "idle_wait_minutes"): ([1, 10, 60], [0, 61, 2.5, True]),
    ("plans", "read_out"): ([1, 5, 10], [0, 11, 2.5, True]),
    ("plans", "key_file"): (["", "/home/nova/.ssh/vault"], ["vault", "~/key", 5]),
    ("new_music", "playlist"): (["New Music", "", "  ", "Mix 2"], ["!!!", "\U0001F3B5", 5]),
}


def test_each_limit_is_the_tables():
    assert set(IN_AND_OUT) == set(LIMITS)
    for (section, name), (good, bad) in IN_AND_OUT.items():
        for value in good:
            assert limit_problem(section, name, value) is None, (section, name, value)
        for value in bad:
            assert limit_problem(section, name, value), (section, name, value)
    assert limit_problem("thresholds", "silence_duration", 5) == "should be from 0.2 to 3"
    assert limit_problem("mqtt", "port", 0) == "should be a whole number from 1 to 65535"
    assert limit_problem("ntfy", "quiet_from", "11pm") == "should be a time of day, from 00:00 to 23:59"
    assert limit_problem("ntfy", "url", "x") == "should be an address starting http:// or https://"
    assert limit_problem("ntfy", "phone", "a/b") == "should be an ntfy topic: letters, digits, hyphens and underscores"
    assert limit_problem("mqtt", "host", "http://x") == "should be a host name or address, without http://"
    assert limit_problem("news", "sites", ["localhost"]) == (
        "should be up to 60 site names such as bbc.co.uk, without http://")
    assert limit_problem("music", "player", "anything") is None


def test_satellite_trigger_is_one_of_two(config_with):
    for trigger in ("wake_word", "push_to_talk"):
        assert config_with(f"satellite:\n  trigger: {trigger}\n").section("satellite")["trigger"] == trigger
    with pytest.raises(ConfigError) as caught:
        config_with("satellite:\n  trigger: button\n")
    assert "'satellite.trigger' should be one of wake_word, push_to_talk, not 'button'" in str(caught.value)


def test_the_idle_wait_is_held_to_one_to_sixty():
    assert limit_problem("updates", "idle_wait_minutes", 0) == "should be a whole number from 1 to 60"
    assert limit_problem("updates", "idle_wait_minutes", 61) == "should be a whole number from 1 to 60"
    assert limit_problem("updates", "idle_wait_minutes", 2.5)
    assert limit_problem("updates", "idle_wait_minutes", 10) is None


def test_what_updates_follow_is_one_of_two_and_every_change_where_an_install_doesnt_say(tmp_path):
    # An install from before releases has no line of its own, and must go on as it did.
    assert Config(path=str(tmp_path / "none.yaml")).section("updates")["follow"] == "every_change"
    (tmp_path / "config.yaml").write_text("updates:\n  follow: releases\n")
    assert Config(path=str(tmp_path / "config.yaml")).section("updates")["follow"] == "releases"
    (tmp_path / "config.yaml").write_text("updates:\n  follow: main\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'updates.follow' should be one of releases, every_change, not 'main'" in str(caught.value)


def test_the_download_settings_have_their_limits():
    assert limit_problem("music", "song_download_minutes", 0) == "should be a whole number from 1 to 60"
    assert limit_problem("music", "album_download_minutes", 241) == "should be a whole number from 1 to 240"
    assert limit_problem("music", "song_download_minutes", 10) is None
    assert limit_problem("soulsync", "url", "soulsync.local") == "should be an address starting http:// or https://"


def test_the_repositorys_config_has_the_download_settings(tmp_path):
    config = Config(path=str(tmp_path / "none.yaml"))
    music = config.section("music")
    assert music["offer_downloads"] is True
    assert (music["song_download_minutes"], music["album_download_minutes"]) == (10, 30)
    # No address until the user gives SoulSync's, so downloading says it isn't set up.
    assert config.section("soulsync")["url"] == ""


def test_the_repositorys_config_has_the_clean_check_settings(tmp_path):
    clean_check = Config(path=str(tmp_path / "none.yaml")).section("clean_check")
    # Off for a new install: nothing goes to Deezer or LRCLIB until it's switched on.
    assert clean_check == {"enabled": False, "lyric_minimum": 3, "explicit_share": 0.35, "clean_share": 0.15,
                           "compare_same": 0.93, "compare_gap": 0.15, "compare_gap_seconds": 0.16,
                           "compare_lowest": 0.85, "compare_related": 0.85, "swap_tries": 2,
                           "music_folder": "/mnt/music", "soulsync_admin": "", "nightly": True,
                           "nightly_time": "05:30", "weekly_note": True, "weekly_day": "Monday",
                           "weekly_time": "09:30"}
    # Each setting with a limit is inside it; the folder is any full path, and the profile any text.
    for name, value in clean_check.items():
        assert limit_problem("clean_check", name, value) is None, name
    assert limit_problem("clean_check", "music_folder", "/anywhere") is None
    assert limit_problem("clean_check", "music_folder", "music") == "should be a full path, starting /"
    assert limit_problem("clean_check", "soulsync_admin", "any name") is None
    assert limit_problem("clean_check", "weekly_day", "Mon") == "should be a day of the week, from Monday to Sunday"
    assert limit_problem("clean_check", "nightly_time", "5am") == "should be a time of day, from 00:00 to 23:59"


def test_the_repositorys_config_has_the_new_music_settings(tmp_path):
    new_music = Config(path=str(tmp_path / "none.yaml")).section("new_music")
    # Nova's own playlist of what arrived in the last fortnight, as SoulSync's discovery playlists never reach Navidrome.
    assert new_music == {"follow_top_artists": 0, "playlist": "New Music", "days": 14}
    assert limit_problem("new_music", "follow_top_artists", 51) == "should be a whole number from 0 to 50"
    # Any name, as it's a playlist's in Navidrome.
    assert limit_problem("new_music", "playlist", "Daily Mix 1") is None
    # Nova tells its playlist by the words of its name, so one of only punctuation, emoji or other scripts is refused.
    for fine in ("Daily Mix 1", "  Fresh In!  ", "Musique \u00e9t\u00e9", "", "  "):
        assert limit_problem("new_music", "playlist", fine) is None
    for bad in ("!!!", "\U0001F3B5", " - ", "\u30cb\u30e5\u30fc", 5, None):
        assert limit_problem("new_music", "playlist", bad) == "should have a letter from A to Z or a digit in it"


def test_the_clock_displays_port_has_its_limit_and_is_off_unless_set(tmp_path):
    assert limit_problem("display", "port", 0) is None and limit_problem("display", "port", 8766) is None
    # Not one the brain's user could never listen on, below 1024.
    for port in (70000, 80, 1023, 8766.5, "8766"):
        assert limit_problem("display", "port", port) == "should be 0, or a whole number from 1024 to 65535"
    assert limit_problem("settings_page", "proxy_port", 443) == "should be 0, or a whole number from 1024 to 65535"
    # Nothing listens on the network for clocks until the user gives a port.
    assert Config(path=str(tmp_path / "none.yaml")).section("display")["port"] == 0


def test_an_out_of_range_value_stops_the_start_naming_it(tmp_path):
    (tmp_path / "config.yaml").write_text("thresholds:\n  silence_duration: 5\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'thresholds.silence_duration' should be from 0.2 to 3, not 5" in str(caught.value)


def test_the_same_quiet_hours_are_no_quiet_hours(tmp_path):
    from voice_assistant.ntfy import Ntfy

    (tmp_path / "config.yaml").write_text('ntfy:\n  quiet_from: "22:00"\n  quiet_until: "22:00"\n')
    Config(path=str(tmp_path / "config.yaml"))
    for hour in (0, 12, 22, 23):
        ntfy = Ntfy("https://ntfy.example.com", quiet_from="22:00", quiet_until="22:00",
                    now=lambda hour=hour: datetime(2026, 1, 1, hour, 0))
        assert ntfy.quiet() is False


def test_settings_that_need_each_other_are_named():
    assert clashes({"music": {"player": "navidrome"}, "navidrome": {"url": ""}}) == [
        ("navidrome.url", "Navidrome as the player needs Navidrome's address.")]
    assert clashes({"ntfy": {"url": "", "alerts": [], "phone": "me", "reminders": "", "restarts": ""}}) == [
        ("ntfy.url", "ntfy's topics need its server.")]
    assert clashes({"ntfy": {"url": "", "alerts": ["a"]}}) == [("ntfy.url", "ntfy's topics need its server.")]
    assert clashes({"music": {"player": "navidrome"}, "navidrome": {"url": "http://m"},
                    "ntfy": {"url": "https://n", "phone": "me"}}) == []
    assert clashes({"music": {"player": "spotify"}, "navidrome": {"url": ""}, "ntfy": {"url": ""}}) == []
    # Two of the brain's ports the same, unless both are off.
    assert clashes({"settings_page": {"port": 8765, "proxy_port": 8765}, "display": {"port": 0}}) == [
        ("settings_page.proxy_port", "Nginx Proxy Manager's port is already the settings page's.")]
    assert clashes({"settings_page": {"port": 8765, "proxy_port": 0}, "display": {"port": 0}}) == []


def test_a_removed_setting_still_only_warns(config_with, caplog):
    with caplog.at_level(logging.WARNING):
        config = config_with("weather:\n  location: Paris\nthresholds:\n  silence_duration: 1\n")
    assert "weather" not in config.data
    assert "'weather.location' is no longer used" in caplog.text


@pytest.mark.parametrize("marks", ["[0]", "[100]"])
def test_battery_marks_are_from_1_to_99(tmp_path, marks):
    (tmp_path / "config.yaml").write_text(f"batteries:\n  mobile_marks: {marks}\n")
    with pytest.raises(ConfigError, match="mobile_marks.*1 to 99"):
        Config(path=str(tmp_path / "config.yaml"))


def test_update_checks_the_settings_before_stopping_nova():
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    check_at = text.index("\nsettings_check || exit 1\n")
    assert check_at < text.index("\nstop_service\n")


# What update.sh has from setup.sh, stood in for so its blocks run on their own.
UPDATE_STAND_INS = 'problem() { echo "PROBLEM $*" >&2; }\nas_user() { "$@"; }\n'


def _update_block(text, name):
    """The part of update.sh's text between its "# BEGIN name" and "# END name" lines."""
    return text[text.index(f"# BEGIN {name}"):text.index(f"# END {name}")]


def _run_update_check(tmp_path, own, python=None, project=None, updated_from=None):
    """
    Runs update.sh's own check block against a scratch config, as the Pi's user would -
    in the project given, a scratch clone, and as just updated from the commit given.
    """
    root = Path(__file__).parent.parent
    text = (root / "update.sh").read_text()
    # The take-back block first, as settings_check calls its take_back.
    block = _update_block(text, "take back") + _update_block(text, "settings check")
    (tmp_path / "config.yaml").write_text(own)
    script = (UPDATE_STAND_INS + block + "settings_check\necho \"status $?\"\n")
    env = {**os.environ, "NOVA_CONFIG": str(tmp_path), "PROJECT_DIRECTORY": str(project or root),
           "PYTHON": python or sys.executable,
           # The code checked is this one's, wherever the project is.
           "PYTHONPATH": os.pathsep.join(filter(None, [str(root), os.environ.get("PYTHONPATH")]))}
    env.pop("NOVA_UPDATED_FROM", None)
    if updated_from:
        env["NOVA_UPDATED_FROM"] = updated_from
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


def _updated_clone(tmp_path):
    """A scratch clone just pulled, as update.sh leaves it: the commit before, and the update."""
    clone = tmp_path / "clone"
    clone.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-C", str(clone), "-c", "user.name=Nova", "-c", "user.email=nova@example.com",
                               *arguments], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    (clone / "version").write_text("before\n")
    git("add", "version")
    git("commit", "-q", "-m", "Before")
    before = git("rev-parse", "HEAD")
    (clone / "version").write_text("after\n")
    git("commit", "-q", "-a", "-m", "The update")
    return clone, before, git


def test_update_check_refuses_bad_settings_and_passes_good_ones(tmp_path):
    good = _run_update_check(tmp_path, "thresholds:\n  silence_duration: 1\n")
    assert "status 0" in good.stdout and "PROBLEM" not in good.stderr

    bad = _run_update_check(tmp_path, "thresholds:\n  silence_duration: 5\n")
    assert "status 1" in bad.stdout
    assert "settings won't start the new code" in bad.stderr and "is in place" in bad.stderr
    assert "'thresholds.silence_duration' should be from 0.2 to 3, not 5" in bad.stderr
    assert "Traceback" not in bad.stderr


def _marked(run):
    """The line update.sh marks for its caller, which puts what follows "Failed at: " on the settings page."""
    return [line for line in run.stderr.splitlines() if line.strip()][-1]


def test_settings_refused_at_an_update_say_which_and_why_in_the_marked_line(tmp_path):
    # It said only that the settings won't start the new code; which one, and what it should be,
    # stayed in the updater's log.
    bad = _run_update_check(tmp_path, "thresholds:\n  silence_duration: 5\n")
    assert _marked(bad) == "Failed at: the settings check: 'thresholds.silence_duration' should be from 0.2 to 3, not 5"


@pytest.mark.parametrize("own, kept_out", [
    ("thresholds:\n  silence_duration: /home/someone/private\n", "/home/someone"),
    ("thresholds:\n  silence_duration: " + "k" * 60 + "\n", "k" * 40),
    ("thresholds: [\n  silence_duration\n", "line"),
], ids=["a path", "a long value", "not yaml"])
def test_what_the_marked_line_carries_of_a_settings_error_is_bounded(tmp_path, own, kept_out):
    # Only Nova's own sentence about the setting: one line, no path of the owner's (the
    # settings file is named so), no long value which could be a key pasted in the wrong place.
    bad = _run_update_check(tmp_path, own)
    marked = _marked(bad)
    assert marked.startswith("Failed at: the settings check: ")
    assert str(tmp_path) not in marked and kept_out not in marked
    assert len(marked) <= len("Failed at: the settings check: ") + 160
    if own.startswith("thresholds: ["):
        assert marked.startswith("Failed at: the settings check: The settings file isn't valid YAML")


def test_update_check_tells_broken_code_from_bad_settings(tmp_path):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/bash\necho \"ModuleNotFoundError: No module named 'yaml'\"\nexit 2\n")
    fake.chmod(0o755)
    broken = _run_update_check(tmp_path, "", python=str(fake))
    assert "status 1" in broken.stdout
    assert "whatever the settings" in broken.stderr and "settings won't start" not in broken.stderr


@pytest.mark.parametrize("own, said", [("thresholds:\n  silence_duration: 5\n", "settings won't start the new code"),
                                       ("", "whatever the settings")], ids=["settings", "code"])
def test_a_refused_update_takes_the_new_code_back_out(tmp_path, own, said):
    # Nova goes on running the old code, so whatever restarts it next - the page's
    # Restart now, the watchdog, a power cut - must start that too, not the code refused.
    clone, before, git = _updated_clone(tmp_path)
    python = None
    if not own:
        python = tmp_path / "python"
        python.write_text("#!/bin/bash\necho \"ModuleNotFoundError: No module named 'yaml'\"\nexit 2\n")
        python.chmod(0o755)
    refused = _run_update_check(tmp_path, own, python=python and str(python), project=clone, updated_from=before)

    assert "status 1" in refused.stdout and said in refused.stderr
    assert "taken back out" in refused.stderr
    assert git("rev-parse", "HEAD") == before and (clone / "version").read_text() == "before\n"
    # Still on its branch, so the next update pulls the code again.
    assert git("symbolic-ref", "--short", "HEAD") == "main"


def test_an_update_whose_settings_are_good_keeps_the_new_code(tmp_path):
    clone, before, git = _updated_clone(tmp_path)
    passed = _run_update_check(tmp_path, "thresholds:\n  silence_duration: 1\n", project=clone, updated_from=before)
    assert "status 0" in passed.stdout and (clone / "version").read_text() == "after\n"


def _run_steps(tmp_path, step, project, updated_from=None, wait_for=None, python=None):
    """
    Runs update.sh's take-back and settings-check blocks, then one step watched as
    update.sh watches its steps and its settings check - in the project given, a scratch
    clone, and as just updated from the commit given.

    Args:
        tmp_path: The test's own scratch folder.
        step: The shell command standing in for update.sh's steps.
        project: The scratch clone the steps run in.
        updated_from: The commit the clone was updated from, if it was pulled.
        wait_for: A line to wait for on stdout, to signal the steps mid-way; with it,
            the script is started in a process group of its own and returned running.
        python: A stand-in for Nova's Python, for a step that runs the settings check.

    Returns:
        The finished run, or with wait_for, the running process, its line read.
    """
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    script = ("set -euo pipefail\n" + UPDATE_STAND_INS + _update_block(text, "take back")
              + _update_block(text, "settings check") + f"watch_steps\n{step}\nsteps_finished\necho finished\n")
    env = {**os.environ, "PROJECT_DIRECTORY": str(project), "PYTHON": python or sys.executable}
    env.pop("NOVA_UPDATED_FROM", None)
    if updated_from:
        env["NOVA_UPDATED_FROM"] = updated_from
    if wait_for is None:
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, cwd=tmp_path)
    # A session of its own, so its process group is this script and its step alone -
    # the one group the test may signal.
    proc = subprocess.Popen(["bash", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=tmp_path, start_new_session=True)
    try:
        assert proc.stdout.readline().strip() == wait_for
    except BaseException:
        _end_group(proc)
        raise
    return proc


def _end_group(proc):
    """Kills the process group the test started, only while its leader is unreaped and so still ours."""
    if proc.poll() is None:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()


def test_a_failed_step_after_the_pull_takes_the_new_code_back_out(tmp_path):
    # A package install or a model download failing leaves Nova running the old code,
    # so a reboot must start that too, not the new code it never checked.
    clone, before, git = _updated_clone(tmp_path)
    failed = _run_steps(tmp_path, "false", clone, updated_from=before)

    assert failed.returncode != 0 and "finished" not in failed.stdout
    assert "A step after fetching the new code failed" in failed.stderr and "taken back out" in failed.stderr
    assert git("rev-parse", "HEAD") == before and (clone / "version").read_text() == "before\n"
    # Still on its branch, so the next update pulls the code again.
    assert git("symbolic-ref", "--short", "HEAD") == "main"


def test_a_failed_step_with_no_pull_leaves_the_code_as_it_is(tmp_path):
    # Run with --no-pull, on code checked out by hand, so there's nothing to go back to.
    clone, before, git = _updated_clone(tmp_path)
    after = git("rev-parse", "HEAD")
    failed = _run_steps(tmp_path, "false", clone)

    assert failed.returncode != 0
    assert "A step of the update failed" in failed.stderr and "is in place" in failed.stderr
    # Nothing was fetched, so there's no new code to speak of, nor old code it might not suit.
    assert "fetching" not in failed.stderr and "may not start" not in failed.stderr
    assert "taken back out" not in failed.stderr
    assert git("rev-parse", "HEAD") == after and git("symbolic-ref", "--short", "HEAD") == "main"


def test_a_failure_before_any_package_is_installed_doesnt_say_packages_stay_installed(tmp_path):
    # A role file that can't be read fails the run started again on the new code before
    # any step has run, so there is nothing yet for the line to be true of.
    clone, before, git = _updated_clone(tmp_path)
    early = _run_steps(tmp_path, "false", clone, updated_from=before)
    late = _run_steps(tmp_path, "packages_started=true\nfalse", clone, updated_from=before)

    assert early.returncode != 0 and "taken back out" in early.stderr
    assert "Python packages" not in early.stderr
    assert late.returncode != 0 and "taken back out" in late.stderr
    assert "Python packages it installed stay installed" in late.stderr


def test_the_take_back_message_always_ends_its_sentence(tmp_path):
    # Said on its own when nothing follows it, as after a step failed, so it can't end in a
    # colon which leads nowhere.
    clone, before, git = _updated_clone(tmp_path)
    runs = [
        _run_steps(tmp_path, "false", clone, updated_from=before),
        _run_steps(tmp_path, "packages_started=true\nfalse", clone, updated_from=before),
        _run_steps(tmp_path, "false", clone),
        _run_update_check(tmp_path, "thresholds:\n  silence_duration: 5\n", project=clone, updated_from=before),
        _run_update_check(tmp_path, "thresholds:\n  silence_duration: 5\n", project=clone),
    ]

    for run in runs:
        assert "PROBLEM" in run.stderr
        assert not [line for line in run.stderr.splitlines() if line.rstrip().endswith(":")], run.stderr


def _says_started_and_waits(fd):
    """
    A command which says "started" on fd and waits, in one process. A shell which says it and then starts a
    sleep loses a signal that lands between the two, now and then, and the test would wait out the sleep.
    """
    return (f"{shlex.quote(sys.executable)} -c 'import os, signal, time; signal.signal(signal.SIGINT, signal.SIG_DFL); "
            f"os.write({fd}, b\"started\\n\"); time.sleep(30)'")


@pytest.mark.parametrize("sig, status", [(signal.SIGHUP, 129), (signal.SIGINT, 130), (signal.SIGTERM, 143)],
                         ids=["hangup", "interrupt", "terminate"])
def test_an_update_cut_off_mid_step_takes_the_new_code_back_out(tmp_path, sig, status):
    # The likeliest failure: the phone's session dropping mid-step. A dropped terminal
    # signals its whole group, and bash waits for the step in the foreground before it
    # runs a trap, so signalling bash alone would only wait out the sleep.
    clone, before, git = _updated_clone(tmp_path)
    proc = _run_steps(tmp_path, _says_started_and_waits(1), clone, updated_from=before, wait_for="started")
    try:
        assert os.getpgid(proc.pid) == proc.pid
        os.killpg(proc.pid, sig)
        stdout, stderr = proc.communicate(timeout=10)
    finally:
        _end_group(proc)

    assert proc.returncode == status and "finished" not in stdout
    assert "taken back out" in stderr
    assert git("rev-parse", "HEAD") == before


def _stand_in_python(tmp_path, body):
    """A stand-in for Nova's Python, which runs the shell given whatever it's asked."""
    python = tmp_path / "python"
    python.write_text(f"#!/bin/bash\n{body}\n")
    python.chmod(0o755)
    return str(python)


def test_an_update_cut_off_during_the_settings_check_takes_the_new_code_back_out(tmp_path):
    # The check takes a second or so to start Python, and the new code hasn't passed it
    # yet, so a session dropped then must leave the old code for a reboot as well.
    clone, before, git = _updated_clone(tmp_path)
    # The check keeps what Python says to itself, so the stand-in says it has started on
    # a copy of the script's own stdout.
    python = _stand_in_python(tmp_path, "exec " + _says_started_and_waits(3))
    proc = _run_steps(tmp_path, "exec 3>&1\nsettings_check || exit 1", clone, updated_from=before,
                      wait_for="started", python=python)
    try:
        assert os.getpgid(proc.pid) == proc.pid
        os.killpg(proc.pid, signal.SIGHUP)
        stdout, stderr = proc.communicate(timeout=10)
    finally:
        _end_group(proc)

    assert proc.returncode == 129 and "finished" not in stdout
    assert "taken back out" in stderr
    assert git("rev-parse", "HEAD") == before


def test_settings_refused_while_watched_are_taken_back_and_said_once(tmp_path):
    # The settings check says its own piece, so the watch over the steps stands down
    # first rather than taking the code back, and saying so, a second time.
    clone, before, git = _updated_clone(tmp_path)
    python = _stand_in_python(tmp_path, "echo \"'thresholds.silence_duration' should be from 0.2 to 3, not 5\"\nexit 1")
    refused = _run_steps(tmp_path, "settings_check || exit 1", clone, updated_from=before, python=python)

    assert refused.returncode == 1 and "finished" not in refused.stdout
    assert "settings won't start the new code" in refused.stderr
    assert refused.stderr.count("taken back out") == 1 and "A step" not in refused.stderr
    assert git("rev-parse", "HEAD") == before


def test_the_settings_check_never_leaves_a_hangup_unwatched_before_its_take_back():
    # Standing the watch down puts the signals back to bash's own, which ends the run
    # with nothing taken back - so they're ignored before the watch's traps go, not after.
    block = _update_block((Path(__file__).parent.parent / "update.sh").read_text(), "settings check")
    refused = block[block.index('    if [ "$status" = 1 ]; then'):block.index("    take_back ")]
    assert "\n    steps_finished\n" not in refused
    assert refused.index("trap '' HUP INT TERM") < refused.index("steps_done=true") < refused.index("trap - EXIT")


def test_steps_that_finish_leave_the_new_code_in(tmp_path):
    clone, before, git = _updated_clone(tmp_path)
    finished = _run_steps(tmp_path, "true", clone, updated_from=before)

    assert finished.returncode == 0 and "finished" in finished.stdout
    assert "PROBLEM" not in finished.stderr and (clone / "version").read_text() == "after\n"


def test_the_trap_covers_the_steps_and_the_settings_check():
    # Watched from before decide_role in the run started again on the new code (exec drops
    # the traps, so the run before can't), and from the steps in any other; and until the
    # settings check has passed, before Nova is stopped.
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    assert text.index("# END take back") < text.index("    watch_steps\n") < text.index("\ndecide_role\n")
    assert text.index('if [ "$PULL" = false ] && [ -n "${NOVA_UPDATED_FROM:-}" ]; then\n    watch_steps\n') >= 0
    # With the newline, as the comment at the top names run_steps too.
    assert text.index('done_ "On') < text.index("\nwatch_steps\n") < text.index("\nrun_steps ")
    assert (text.index("\nsettings_check || exit 1\n") < text.index("\nsteps_finished\n")
            < text.index("\nstop_service\n"))


def test_update_says_what_it_updated_from_when_it_starts_again_on_the_new_code():
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    assert text.index('export NOVA_UPDATED_FROM="$before"') < text.index('exec bash "${PROJECT_DIRECTORY}/update.sh"')


def _run_hold(tmp_path, remove_after=None, hold=True):
    """
    Runs update.sh's hold block with sleep stood in for, so nothing really waits: each
    sleep is counted, and the hold file goes after remove_after of them, if given.
    """
    marker = tmp_path / "hold"
    marker.write_text("speaking")
    block = _update_block((Path(__file__).parent.parent / "update.sh").read_text(), "update hold")
    script = ('slept=0\nsleep() { slept=$((slept + 1)); echo "sleep $1" >> "$LOG"; '
              'if [ -n "$REMOVE_AFTER" ] && [ "$slept" -ge "$REMOVE_AFTER" ]; then rm -f "$MARKER"; fi; }\n'
              + block + 'wait_for_hold\necho "status $?"\n')
    env = {**os.environ, "LOG": str(tmp_path / "sleeps"), "MARKER": str(marker),
           "REMOVE_AFTER": str(remove_after or "")}
    env.pop("NOVA_UPDATE_HOLD", None)
    if hold:
        env["NOVA_UPDATE_HOLD"] = str(marker)
    done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    sleeps = (tmp_path / "sleeps").read_text().splitlines() if (tmp_path / "sleeps").exists() else []
    return done, sleeps


def test_update_waits_for_a_busy_satellite_before_stopping_it(tmp_path):
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    assert "\nwait_for_hold\nstop_service\n" in text
    done, sleeps = _run_hold(tmp_path, remove_after=3)
    assert "status 0" in done.stdout and sleeps == ["sleep 2"] * 3
    assert "stopped anyway" not in done.stderr


def test_update_stops_a_satellite_busy_for_ten_minutes_anyway(tmp_path):
    done, sleeps = _run_hold(tmp_path)
    assert "status 0" in done.stdout and len(sleeps) == 300
    assert "still busy after 600 seconds, so it is stopped anyway" in done.stderr


def test_update_waits_for_nothing_unless_told_where_to_look(tmp_path):
    done, sleeps = _run_hold(tmp_path, hold=False)
    assert "status 0" in done.stdout and sleeps == []


@pytest.mark.parametrize("role, shown", [
    ("brain", "root_do journalctl -u nova-backend -n 12 --no-pager -o cat"),
    ("satellite", "journalctl --user-unit nova-satellite -n 12 --no-pager -o cat"),
])
def test_update_reads_the_brains_journal_as_root(role, shown):
    # Read when Nova didn't start - and a user outside the journal's group would be shown
    # nothing of why, as the brain's other service steps are done as root for them.
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    chosen = text[text.index('if [ "$ROLE" = "brain" ]; then\n    stop_service()'):
                  text.index("# The new code reads the settings")]
    script = ('root_do() { echo "root_do $*"; }\njournalctl() { echo "journalctl $*"; }\nsystemctl() { :; }\n'
              f"ROLE={role} BRAIN_SERVICE_NAME=nova-backend SERVICE_NAME=nova-satellite\n{chosen}show_log 12\n")
    shown_by = subprocess.run(["bash", "-c", script], capture_output=True, text=True)

    assert shown_by.stdout.strip() == shown, shown_by.stderr


@pytest.mark.parametrize("setting, value", [
    ("mqtt.port", ".inf"), ("mqtt.port", ".nan"), ("mqtt.port", "-.inf"),
    ("conversation.history_max_age", ".nan"), ("thresholds.silence_duration", ".inf"),
    ("voice.speed", ".nan"),
])
def test_infinity_and_nan_are_refused_with_the_settings_own_message(tmp_path, setting, value):
    section, name = setting.split(".")
    (tmp_path / "config.yaml").write_text(f"{section}:\n  {name}: {value}\n")
    with pytest.raises(ConfigError, match=f"'{setting}' should be"):
        Config(path=str(tmp_path / "config.yaml"))


@pytest.mark.parametrize("text", ["Infinity", "-Infinity", "NaN"])
def test_infinity_and_nan_from_the_pages_json_get_a_sentence_too(text):
    value = json.loads(text)
    for section, name in (("mqtt", "port"), ("thresholds", "silence_duration"),
                          ("conversation", "history_max_age")):
        assert limit_problem(section, name, value).startswith("should be")


def test_a_bare_scheme_is_not_an_address():
    for scheme in ("http://", "https://"):
        assert limit_problem("ntfy", "url", scheme)
    assert limit_problem("ntfy", "url", "http://a") is None


def test_an_unquoted_time_gets_the_time_sentence(tmp_path):
    (tmp_path / "config.yaml").write_text("ntfy:\n  quiet_from: 23:00\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'ntfy.quiet_from' should be a time of day, from 00:00 to 23:59, not 1380" in str(caught.value)


@pytest.mark.parametrize("setting", ["mqtt.port", "conversation.history_max_age",
                                     "thresholds.silence_duration", "voice.speed"])
def test_a_huge_whole_number_is_just_out_of_range(tmp_path, setting):
    section, name = setting.split(".")
    for value in (10**400, -10**400):
        assert limit_problem(section, name, value).startswith("should be")
        assert limit_problem(section, name, json.loads(str(value))).startswith("should be")
    (tmp_path / "config.yaml").write_text(f"{section}:\n  {name}: {'9' * 401}\n")
    with pytest.raises(ConfigError, match=f"'{setting}' should be"):
        Config(path=str(tmp_path / "config.yaml"))


def test_apply_changes_only_what_it_is_given(config_with):
    # The settings page's saves go into the running settings, while every satellite's session
    # reads them on its own thread - so a section is never changed under a reader.
    config = config_with("navidrome:\n  url: http://music.local:4533\n")
    before = config.section("thresholds")
    config.apply({("thresholds", "silence_duration"): 1.2, ("music", "player"): "navidrome"})

    assert before == {"silence_duration": 0.6, "vad_threshold": 0.5}
    assert config.section("thresholds") == {"silence_duration": 1.2, "vad_threshold": 0.5}
    assert config.section("music") == {"player": "navidrome"}
    assert config.section("navidrome") == {"url": "http://music.local:4533", "username": "nova"}


def test_the_repositorys_config_has_the_usage_settings(tmp_path):
    usage = Config(path=str(tmp_path / "none.yaml")).section("usage")
    assert set(usage) == {"daily_limit", "pounds_per_dollar", "input_price", "output_price", "bigger_input_price",
                          "bigger_output_price", "search_price"}
    # Each is inside its own limit, so the settings page can save what config.yaml starts it with.
    for name, value in usage.items():
        assert limit_problem("usage", name, value) is None, name
    assert limit_problem("usage", "daily_limit", -1) == "should be from 0 to 100"



def test_a_search_site_which_isnt_google_duckduckgo_or_bing_is_refused(tmp_path):
    (tmp_path / "config.yaml").write_text("computer:\n  search_site: yahoo\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'computer.search_site' should be one of google, duckduckgo, bing, not 'yahoo'" in str(caught.value)


@pytest.mark.parametrize("value", ["0", "-5", "1441", "2.5", "lots"])
def test_mic_mute_minutes_is_a_whole_number_from_1_to_1440(tmp_path, value):
    (tmp_path / "config.yaml").write_text(f"computer:\n  mic_mute_minutes: {value}\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'computer.mic_mute_minutes'" in str(caught.value)


def test_mic_mute_minutes_is_an_hour_by_default(tmp_path):
    assert Config(path=str(tmp_path / "none.yaml")).section("computer")["mic_mute_minutes"] == 60
    assert limit_problem("computer", "mic_mute_minutes", 90) is None


def test_the_phones_settings_are_there_by_default(tmp_path):
    phone = Config(path=str(tmp_path / "none.yaml")).section("phone")
    assert phone == {"stop_minutes": 15, "walk_minutes": 60, "wake_word_confidence": 0.5}


def test_the_screen_orbs_place_and_size_are_choices(tmp_path):
    places = "bottom centre, bottom left, bottom right, top centre, top left, top right"
    (tmp_path / "config.yaml").write_text("computer:\n  screen_orb_place: middle\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert f"'computer.screen_orb_place' should be one of {places}, not 'middle'" in str(caught.value)

    (tmp_path / "config.yaml").write_text("computer:\n  screen_orb_size: huge\n")
    with pytest.raises(ConfigError) as caught:
        Config(path=str(tmp_path / "config.yaml"))
    assert "'computer.screen_orb_size' should be one of small, medium, large, not 'huge'" in str(caught.value)

    computer = Config(path=str(tmp_path / "none.yaml")).section("computer")
    assert (computer["screen_orb"], computer["screen_orb_place"], computer["screen_orb_size"]) == (
        True, "bottom centre", "medium")


def test_home_network_takes_cidrs_or_nothing():
    # Blank is the brain's own network.
    for fine in ("", "10.0.0.0/8, 192.168.1.0/24"):
        assert limit_problem("computer", "home_network", fine) is None
    for refused in ("home", "10.0.0.0/33", 24):
        assert limit_problem("computer", "home_network", refused).startswith("should be")


def test_no_restart_stops_after_the_settings_check(tmp_path):
    # The block between the settings check and "Restarting" is run on its own: with
    # --no-restart it says it's ready and exits 0, never reaching the wait or the stop.
    text = (Path(__file__).parent.parent / "update.sh").read_text()
    between = text[text.index("\nsteps_finished\n") + len("\nsteps_finished\n"):text.index('\nstep "Restarting"')]
    script = ('done_() { echo "DONE $*"; }\nwait_for_hold() { echo WAITED; }\nstop_service() { echo STOPPED; }\n'
              f"{between}\necho reached\n")
    held = subprocess.run(["bash", "-c", "NO_RESTART=true\n" + script], capture_output=True, text=True)
    assert held.returncode == 0 and held.stdout.strip() == "DONE Ready, for Nova to restart into"
    carried_on = subprocess.run(["bash", "-c", "NO_RESTART=false\n" + script], capture_output=True, text=True)
    assert carried_on.stdout.strip() == "reached"
    assert "--no-restart) NO_RESTART=true" in text


def _run_note_rooted(tmp_path, role, root, *kinds):
    """Runs setup.sh's note_rooted on a scratch clone, as root or not, with the user's commands stood in for."""
    text = (Path(__file__).parent.parent / "setup.sh").read_text()
    function = text[text.index("note_rooted() {"):]
    function = function[:function.index("\n}\n") + 3]
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    subprocess.run(["git", "-C", str(project), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                    "--allow-empty", "-m", "one"], check=True)
    commit = subprocess.run(["git", "-C", str(project), "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=True).stdout.strip()
    script = (f'id() {{ echo {0 if root else 1000}; }}\nas_user() {{ "$@"; }}\n{function}\n'
              + "".join(f"note_rooted {kind}\n" for kind in kinds))
    env = dict(os.environ, ROLE=role, PROJECT_DIRECTORY=str(project), NOVA_DATA=str(tmp_path / "data"))
    subprocess.run(["bash", "-c", script], env=env, check=True)
    noted = tmp_path / "data" / "update" / "rooted"
    return commit, noted.read_text().splitlines() if noted.exists() else None


def test_a_root_run_on_the_brain_notes_what_it_installed_for_this_commit(tmp_path):
    commit, lines = _run_note_rooted(tmp_path, "brain", True, "units", "packages", "units")
    assert sorted(lines) == sorted([f"{commit} units", f"{commit} packages"])


@pytest.mark.parametrize("role, root", [("satellite", True), ("brain", False)])
def test_only_a_root_run_on_the_brain_notes_anything(tmp_path, role, root):
    assert _run_note_rooted(tmp_path, role, root, "units")[1] is None
