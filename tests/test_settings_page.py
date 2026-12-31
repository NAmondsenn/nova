"""
Settings Page Test
Checks the settings page shows what it should - and never a key - saves only what
Nova would accept when it starts, and only lets the user in, and only changes made
from the page itself: over a real server on this machine, with stand-ins for the
rest of Nova, and its files in a folder of the test's own.
"""

import base64
import hashlib
import http.client
import json
import logging
import os
import queue
import re
import shutil
import socket
import stat
import struct
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, quote, urlsplit

import pytest
import requests
import yaml

from test_helper import Answer as HelperAnswer
from test_helper_changes import Changer
from tests.fake_authenticator import ORIGIN as AUTH_ORIGIN, FakeAuthenticator
from voice_assistant import approvals as approvals_module
from voice_assistant import logging_setup, page_address, paths, sounds, storage
from voice_assistant.actions import Action, ActionExecutor
from voice_assistant.approvals import Approvals
from voice_assistant.batteries import BatteryChoices, BatteryWatcher
from voice_assistant import clock as clock_module
from voice_assistant import memory as memory_module
from voice_assistant import music as music_module
from voice_assistant import satellite_rooms as satellite_rooms_module
from voice_assistant import settings_page as page_module
from voice_assistant import google_calendar, spotify_controller
from voice_assistant.brain import Brain
from voice_assistant.choices import ChoiceStore
from voice_assistant.clock import Clock
from voice_assistant.computers import Computers
from voice_assistant.config import Config, ConfigError
from voice_assistant.displays import Displays
from voice_assistant.downloads import Downloads
from voice_assistant.football import CANT_GET, NOT_SET_UP, FootballUnavailable, Reading, Team
from voice_assistant.football_watch import FootballChoices
from voice_assistant.helper import Helper
from voice_assistant.ha_registry import Entry, Snapshot
from voice_assistant import journeys as journeys_module
from voice_assistant.journeys import JOURNEY_DEFAULTS, Journeys
from voice_assistant.lists import Lists
from voice_assistant.music_search import Found, Row
from voice_assistant.navidrome import CLIP_BITRATE, NavidromeError
from voice_assistant.ntfy import Ntfy
from voice_assistant.page_address import SeenAt
from voice_assistant.page_password import Logins, PagePassword
from voice_assistant.passkeys import Passkey, PasskeyStore
from voice_assistant.pc import PCPower
from voice_assistant.routines import Routines
from voice_assistant.satellite_rooms import SatelliteRooms
from voice_assistant.settings_page import LATER, NOW, SettingsPage
from voice_assistant.weather import Weather
from voice_assistant.webauthn import b64url, from_b64url
from voice_assistant.wrapped import WrappedStore

LOGIN = "you@example.com"
# What every change which couldn't be written is answered with: one sentence, with where the page shows why.
COULDNT_SAVE = "Couldn't save that. Recent problems, under Status, says why."

# What the page says of a satellite nothing is known of: not what machine it is, what else it's called, whether it
# saves notes or opens things, or which PC it is - nor its room, as these pages have no Home Assistant set up.
UNKNOWN = {"away": False, "machine": None, "phone": False, "called": [], "saves_notes": False, "opens": False, "opens_on": True, "ready_sound": True, "apps_found": 0,
           "music_in": "nova", "music_in_offered": False, "music_in_missing": False, "app_names": {}, "pc_device": None, "shortcut": "ctrl+alt+n", "shortcut_taken": False,
           "wake_word": None, "wake_stand_in": False, "microphone": None}


class FakeVolume:
    CATEGORIES = ("general", "alarm", "music")

    def __init__(self):
        self.levels = {"general": 60, "alarm": 80, "music": 40}

    def percent(self, category):
        return self.levels[category]

    def get(self, category):
        return self.levels[category] / 100

    def set(self, category, percent):
        self.levels[category] = percent
        return {"success": True, "message": f"Volume {percent}%."}


class FakeClock:
    def __init__(self):
        self.removed = []
        self.alarms = []
        # The satellites something is ringing on.
        self.ringing = set()

    def is_ringing(self, satellite=None, unowned=False):
        return bool(self.ringing) if satellite is None else satellite in self.ringing

    def overview(self, satellite=None):
        self.overviewed = satellite
        return {"timers": [{"id": 1, "name": "pizza reminder", "due_at": 1_800_000_000}], "alarms": []}

    def remove(self, kind, item_id):
        self.removed.append((kind, item_id))
        return {"success": True, "message": "Removed."}

    def set_alarm(self, hour, minute, repeat=None, satellite=None):
        self.alarms.append((hour, minute, repeat, satellite))
        return {"success": True, "message": "Alarm set."}


class FakeMemory:
    def __init__(self):
        self.known = ["Your sister is called Amy."]

    def facts(self):
        return list(self.known)

    def forget(self, what):
        at = self.known.index(what)
        self.known.remove(what)
        return {"success": True, "message": "Forgotten.", "forgotten": what, "at": at}

    def put_back(self, fact, at):
        self.known.insert(at, fact)
        return {"success": True, "message": "Put it back."}


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Nova's settings, keys and logs, in a folder of the test's own."""
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.yaml"))
    monkeypatch.setattr(paths, "SECRETS_FILE", str(tmp_path / ".env"))
    monkeypatch.setattr(paths, "LOGS_DIR", str(tmp_path / "logs"))
    return tmp_path


class FakePlayer:
    """Stands in for Navidrome, which keeps the music's volume itself."""

    needs_internet = False
    name = "Navidrome"

    def __init__(self):
        self.level = 40
        self.asked_for_playlists = 0

    def get_volume(self):
        return self.level

    def set_volume(self, percent):
        self.level = int(percent)
        return {"success": True, "message": f"Music volume {self.level} percent."}

    def now_playing(self):
        return {"track": "Gooba", "artist": "6ix9ine", "album": "Gooba", "playing": True, "position": 12.0,
                "duration": 125, "cover": "al-1"}

    def playlists(self):
        self.asked_for_playlists += 1
        return ["Chill", "Workout"]

    def cover(self):
        return b"a cover", "image/jpeg"


class FakeActions:
    """Stands in for the actions asking out loud goes through, noting what was asked."""

    def __init__(self):
        self.asked = []

    def play_without_offer(self, query=None):
        self.asked.append(("play", query))
        return {"success": True, "message": f"Playing {query}" if query else "Resumed playback", "silent": True}

    def play_playlist(self, name=""):
        self.asked.append(("playlist", name))
        return {"success": True, "message": f"Playing {name}"}

    def control_playback(self, action=None):
        self.asked.append((action, None))
        return {"success": True, "message": "Done."}


class FakeHome:
    """Stands in for Home Assistant."""

    def __init__(self):
        self.changed = []
        self.area = "Bedroom"

    def overview(self):
        return {"success": True, "lights": [{"id": "light.kitchen", "name": "Kitchen", "on": True}],
                "routines": [{"id": "scene.relax", "name": "Relax", "kind": "scene"}]}

    def set_light(self, entity_id, on=None, brightness=None, hue=None, saturation=None, kelvin=None):
        self.changed.append((entity_id, on, brightness) if hue is saturation is kelvin is None
                            else (entity_id, hue, saturation, kelvin))
        return {"success": True, "message": "Done."}

    def run(self, entity_id):
        self.changed.append((entity_id, "run", None))
        return {"success": True, "message": "Set Relax."}


class FakeSession:
    """Stands in for one connected satellite's session: its volumes, music, lights and mute."""

    def __init__(self, music=None, actions=None, home=None, activity="idle", speaker=None, wake_word=None,
                 stand_in=False, checks_voice=None, push_to_talk=False, drive=None):
        self.volume = FakeVolume()
        # The Spotify speaker its satellite said as it connected - None for one which didn't -
        # and what it said it listens for, None for one which didn't either.
        self.satellite = SimpleNamespace(speaker_name=speaker, feishin=False, wake_word=wake_word,
                                         wake_stand_in=stand_in, checks_voice=checks_voice,
                                         push_to_talk=push_to_talk, mic_problem=None, drive=drive)
        # As Session has it: what the satellite said, else the brain's own.
        self.wake_word = wake_word or "Hey Nova"
        self.music_player, self.actions, self.home = music, actions, home
        self.activity = activity
        self.muted = False
        self.booped = []
        # The speeds "Hear it" was said at, and whether it's in a conversation, so can't be.
        self.heard = []
        self.sounds_heard = []
        self.busy = False
        # How many times Stop was pressed for it.
        self.stopped = 0
        # The routines it was told to run.
        self.routines_run = []
        # How many times its satellite was sent its state.
        self.states_sent = 0
        # Whether the computer said another program has its shortcut.
        self.shortcut_taken = False

    def run_routine(self, routine):
        self.routines_run.append(routine["name"])

    def send_state(self):
        self.states_sent += 1
        return True

    def set_muted(self, muted):
        self.muted = muted

    def hear_voice(self, speed):
        if self.busy:
            return False
        self.heard.append(speed)
        return True

    def hear_sound(self, name, option):
        if self.busy:
            return False
        self.sounds_heard.append((name, option))
        return True

    def boop(self, level):
        self.booped.append(level)

    def stop_what_rings_and_speaks(self):
        self.stopped += 1


class NoDisplays:
    """Stands in for the clock displays, for a test which has none."""

    def listed(self):
        return []


class FakeRooms:
    """Stands in for what the brain keeps of each satellite's kind: the names of those which record on a press."""

    def __init__(self, *push_to_talk):
        self.pressed = set(push_to_talk)

    def push_to_talk(self, name):
        return name in self.pressed

    # Nothing is known of what any satellite is, or what it's called, unless a test uses a real SatelliteRooms.
    def machine(self, name):
        return None

    def saves_notes(self, name):
        return False

    def area(self, name):
        return None

    def called(self, name):
        return []

    def opens_things(self, name):
        return True

    def ready_sound(self, name):
        return True

    def music_in(self, name):
        return "nova"

    def bluetooth(self, name):
        return []

    def car(self, name):
        return ""

    def forget_bluetooth(self, name):
        pass

    def app_names(self, name):
        return {}

    def pc_device(self, name):
        return None

    def shortcut(self, name):
        return "ctrl+alt+n"


class FakeDrivingKeys:
    """Stands in for the brain's driving keys: the names of the phones it has one of."""

    def __init__(self, *names):
        self.names = set(names)

    def is_kept(self, name):
        return name in self.names


class FakePlans:
    """Stands in for the brain's Plans: how saving is going, and the folders its plans are in."""

    def __init__(self, folders=(), set_up=False, enabled=True, last_error=""):
        self._folders = list(folders)
        self._set_up, self._enabled, self._last_error = set_up, enabled, last_error

    def folders(self):
        return list(self._folders)

    def status(self):
        return {"set_up": self._set_up, "enabled": self._enabled, "fetch_failed": bool(self._last_error),
                "last_ok": None, "last_error": self._last_error, "waiting": []}


class FakeBrain:
    """Stands in for the brain: what every satellite shares, and the sessions of those connected."""

    def __init__(self, sessions, known=None, **parts):
        self.sessions = sessions
        self.known = list(sessions) if known is None else known
        self.clock, self.memory = FakeClock(), FakeMemory()
        self.ntfy = self.stt = self.routines = self.batteries = self.config = self.calendar = None
        self.updates = self.update = None
        self.home = self.lists = self.weather = self.pc = None
        self.football = self.football_watcher = self.wrapped_store = self.journeys = self.downloads = None
        self.displays, self.display_server = NoDisplays(), None
        self.use_places_key = lambda key: None
        self.rooms = FakeRooms()
        self.computers = Computers()
        self.driving = FakeDrivingKeys()
        # Where the page was last opened at over Tailscale, for a test which gives one - see page_address.py.
        self.page_seen = None
        self._night = Ntfy("")
        self.plans = FakePlans()
        self.ran = []
        for name, part in parts.items():
            setattr(self, name, part)

    def satellites(self):
        return list(self.known)

    def page_address(self):
        # The brain's own order, from where the page was opened alone for a test with no settings.
        if self.config is None:
            return self.page_seen.address() if self.page_seen is not None else ""
        return page_address.address(self.config, getattr(self, "passkeys", None), self.page_seen)

    def default_satellite(self):
        return self.known[0] if self.known else None

    def session_for(self, satellite):
        return self.sessions.get(satellite or self.default_satellite())

    def spoken_name(self, name):
        return Brain.spoken_name(self, name)

    def away(self, name):
        return Brain.away(self, name)

    def run_routine(self, routine):
        self.ran.append(routine)
        # The brain's own, so it finds the routine's satellite as it does on the brain.
        return Brain.run_routine(self, routine)

    def remove_satellite(self, name):
        if name not in self.known:
            return None
        self.known.remove(name)
        # Whether its copy was emptied - it was connected.
        return name in self.sessions

    def make_default(self, name):
        if name not in self.known:
            raise ValueError(f"There is no satellite called {name}")
        self.known.remove(name)
        self.known.insert(0, name)

    # The brain's own, so Stop finds what to stop as it does on the brain.
    def _stoppable_sessions(self):
        return Brain._stoppable_sessions(self)

    def stoppable(self):
        return Brain.stoppable(self)

    def stop_everywhere(self):
        return Brain.stop_everywhere(self)

    def apply_settings(self, changes):
        # The brain's own, so a change reaches ntfy, the logs and the satellites as it does on the brain.
        return Brain.apply_settings(self, changes)

    def connected_sessions(self):
        return list(self.sessions.values())

    def _send_states(self, but=None):
        return Brain._send_states(self, but)


def _page(running=None, sessions=None, known=None, **parts):
    """A page over a brain with one satellite connected, the bedroom - or the sessions given."""
    if sessions is None:
        sessions = {"bedroom": FakeSession()}
    brain = FakeBrain(sessions, known, **parts)
    # The login as Tailscale might capitalise it, which mustn't matter.
    page = SettingsPage([LOGIN.upper()], port=0, running=running, brain=brain,
                        restart=lambda: "Restarting.", started=1_800_000_000)
    return page


def _bedroom(page):
    return page.brain.sessions["bedroom"]


# What it shows

def test_the_page_shows_whats_set_and_never_a_key(files):
    (files / ".env").write_text('HA_TOKEN="the-secret-token"\nClaude_API_Key=sk-ant-secret\nNTFY_TOKEN=\n')
    state = _page().state()

    keys = {key["name"]: key["set"] for key in state["keys"]}
    # Claude's key counts under its older name too.
    assert keys["HA_TOKEN"] and keys["ANTHROPIC_API_KEY"] and not keys["NTFY_TOKEN"] and not keys["NAVIDROME_PASSWORD"]
    shown = json.dumps(state)
    assert "the-secret-token" not in shown and "sk-ant-secret" not in shown

    assert state["volumes"] == {"general": 60, "alarm": 80, "music": 40}
    assert state["memories"] == ["Your sister is called Amy."]
    assert state["clock"]["timers"][0]["name"] == "pizza reminder"
    assert {"navidrome.url", "ntfy.alerts"} <= {setting["key"] for setting in state["settings"]}
    # What belongs to a satellite - the brain's address, and the satellite's own password - isn't on the brain's page.
    assert "backend.address" not in {setting["key"] for setting in state["settings"]}
    assert "NOVA_BACKEND_TOKEN" not in keys
    # What can only be one of a few words comes with them, to pick from.
    player = next(setting for setting in state["settings"] if setting["key"] == "music.player")
    assert player["choices"] == ["navidrome", "spotify"]


def _price_notes(page):
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    return shown["usage.bigger_input_price"].get("note"), shown["usage.bigger_output_price"].get("note")


def test_the_planning_models_price_boxes_say_the_price_in_use_for_the_model_chosen(files):
    # Nova costs Sonnet and Opus at their own list prices, so with either chosen the boxes did nothing, unsaid.
    page, _ = _running(files)
    assert _price_notes(page) == (
        "Nova uses $2.00, Anthropic's list price for the chosen planning model on 21 Nov 2026. "
        "This box is used only for a model Nova has no price for.",
        "Nova uses $10.00, Anthropic's list price for the chosen planning model on 21 Nov 2026. "
        "This box is used only for a model Nova has no price for.")
    assert page.save_settings({"conversation.bigger_model": "claude-opus-5-5"}, LOGIN)["success"]
    assert [note.split(",")[0] for note in _price_notes(page)] == ["Nova uses $4.00", "Nova uses $20.00"]


def test_the_page_is_told_the_most_nova_remembers_to_count_against(files):
    # At the limit Nova stops remembering, with nothing on the page saying why.
    assert _page().state()["memory_limit"] == memory_module.MOST_FACTS == 100


def test_the_download_settings_are_under_music_and_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert shown["music.offer_downloads"]["label"] == "Offer to download what Navidrome doesn't have"
    assert shown["music.offer_downloads"]["kind"] == "yes/no" and shown["music.offer_downloads"]["value"] is True
    assert shown["music.song_download_minutes"]["label"] == "Minutes to wait for a song to download"
    assert shown["music.album_download_minutes"]["label"] == "Minutes to wait for an album to download"
    assert shown["soulsync.url"]["label"] == "SoulSync's address"
    assert all(shown[key]["used"] == NOW for key in ("music.offer_downloads", "music.song_download_minutes",
                                                     "music.album_download_minutes", "soulsync.url"))
    # The page checks the minutes as they're typed, with the limits saving uses.
    assert (shown["music.song_download_minutes"]["min"], shown["music.song_download_minutes"]["max"]) == (1, 60)
    assert (shown["music.album_download_minutes"]["min"], shown["music.album_download_minutes"]["max"]) == (1, 240)
    assert shown["soulsync.url"]["form"] == "address"

    result = page.save_settings({"music.song_download_minutes": 5, "soulsync.url": "http://soulsync.local:8008"}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("music")["song_download_minutes"] == 5
    assert running.section("soulsync")["url"] == "http://soulsync.local:8008"
    assert not page.save_settings({"music.album_download_minutes": 241}, LOGIN)["success"]


def test_the_minutes_before_kick_off_are_on_the_page_and_used_straight_away(files):
    page, running = _running(files)
    setting = next(s for s in page.state()["settings"] if s["key"] == "football.kickoff_minutes")
    assert setting["label"] == "Minutes before kick-off that Nova says a match is starting"
    assert (setting["value"], setting["min"], setting["max"], setting["whole"], setting["used"]) == (
        15, 2, 120, True, NOW)
    # How often Nova looks, and how old football may be, are for config.yaml and not the page.
    assert not {"football.check_every", "football.stale_after"} & {s["key"] for s in page.state()["settings"]}
    assert page.save_settings({"football.kickoff_minutes": "30"}, LOGIN)["success"]
    assert running.section("football")["kickoff_minutes"] == 30
    # Under 2, a look every minute could miss the time before kick-off.
    assert not page.save_settings({"football.kickoff_minutes": "0"}, LOGIN)["success"]
    assert not page.save_settings({"football.kickoff_minutes": "1"}, LOGIN)["success"]
    assert running.section("football")["kickoff_minutes"] == 30


def test_the_news_settings_are_on_the_page_in_a_section_of_their_own_and_used_straight_away(files):
    page, running = _running(files)
    settings = {s["key"]: s for s in page.state()["settings"]}
    assert {key for key in settings if key.startswith("news.")} == {
        "news.bbc", "news.sky", "news.guardian", "news.stories", "news.sites"}
    assert settings["news.sites"]["help"] == "Blank for any site; some, such as the BBC, don't allow it"
    assert settings["web_search.enabled"]["help"] == "About a penny a search"
    assert (settings["news.stories"]["min"], settings["news.stories"]["max"]) == (1, 8)
    with open(os.path.join(page_module.WEB_FOLDER, "settings_list.js")) as file:
        script = file.read()
    assert re.search(r'id: "news", name: "News", group: "daily", icon: "i-news", starts: \["news\."\]', script)
    assert script.index('id: "football"') < script.index('id: "news"') < script.index('id: "calendars"')
    assert page.save_settings({"news.sky": False, "news.stories": "6"}, LOGIN)["success"]
    assert (running.section("news")["sky"], running.section("news")["stories"]) == (False, 6)


def test_article_rows_on_page(files):
    page, running = _running(files)
    settings = {s["key"]: s for s in page.state()["settings"]}
    labels = {"article.enabled": "Write a daily article", "article.weekday_time": "Weekdays from",
              "article.weekend_time": "Weekends from",
              "article.spoken": "Nova asks if you want to hear it when you first talk to her",
              "article.lab": "Lab problems", "article.nova": "Nova herself", "article.coming_up": "Coming up",
              "article.leaving": "Leaving time", "article.weather": "Weather", "article.football": "Football",
              "article.news": "The news"}
    assert {key for key in settings if key.startswith("article.")} == set(labels)
    for key, label in labels.items():
        assert settings[key]["label"] == label, key
        assert settings[key]["used"] == page_module.NOW, key
    assert not page.save_settings({"article.weekday_time": "8am"}, LOGIN)["success"]
    assert page.save_settings({"article.weekday_time": "07:30"}, LOGIN)["success"]
    assert running.section("article")["weekday_time"] == "07:30"
    with open(os.path.join(page_module.WEB_FOLDER, "settings_list.js")) as file:
        script = file.read()
    assert script.index('id: "news"') < script.index('id: "article"') < script.index('id: "calendars"')


def test_how_long_a_snooze_lasts_is_under_timers_and_alarms_and_used_at_the_next_snooze(files):
    page, running = _running(files)
    [setting] = [s for s in page.state()["settings"] if s["key"].startswith("timers.")]
    assert (setting["key"], setting["label"], setting["value"]) == ("timers.snooze_minutes", "Minutes a snooze lasts", 10)
    assert (setting["min"], setting["max"], setting["whole"], setting["used"]) == (1, 60, True, page_module.NOW)
    assert not page.save_settings({"timers.snooze_minutes": "61"}, LOGIN)["success"]
    clock = Clock(on_timer_finished=lambda *args, **kwargs: None, config=running, start=False)
    assert page.save_settings({"timers.snooze_minutes": "15"}, LOGIN)["success"]
    assert clock.snooze_minutes == 15
    # In the section with the timers and alarms themselves, which has a place for it.
    with open(os.path.join(page_module.WEB_FOLDER, "settings.html")) as file:
        section = file.read().split('id="section-clock"')[1].split("</section>")[0]
    assert 'class="settings-of" data-settings="clock"' in section


def test_the_sites_for_a_topics_news_are_saved_as_a_list_whatever_the_spacing(files):
    page, running = _running(files)
    assert page.save_settings({"news.sites": " npr.org ,  pbs.org,, cnn.com, "}, LOGIN)["success"]
    assert running.section("news")["sites"] == ["npr.org", "pbs.org", "cnn.com"]
    # Blank means any site, and is a list with nothing in it, not a blank name.
    assert page.save_settings({"news.sites": ""}, LOGIN)["success"]
    assert running.section("news")["sites"] == []
    assert page.save_settings({"news.sites": " , "}, LOGIN)["success"]
    assert running.section("news")["sites"] == []


def test_a_site_with_http_in_front_is_refused_with_the_reason(files):
    page, running = _running(files)
    assert page.save_settings({"news.sites": "npr.org"}, LOGIN)["success"]
    refused = page.save_settings({"news.sites": "https://bbc.co.uk"}, LOGIN)
    assert not refused["success"]
    assert "should be up to 60 site names such as bbc.co.uk, without http://" in refused["message"]
    assert running.section("news")["sites"] == ["npr.org"]


def test_soulsyncs_key_is_saved_and_never_shown(files):
    page = _page()
    assert "SOULSYNC_API_KEY" in {key["name"] for key in page.state()["keys"]}
    assert page.set_key("SOULSYNC_API_KEY", "the-soulsync-key", LOGIN)["success"]
    assert 'SOULSYNC_API_KEY="the-soulsync-key"' in (files / ".env").read_text()
    state = page.state()
    assert {key["name"]: key["set"] for key in state["keys"]}["SOULSYNC_API_KEY"]
    assert "the-soulsync-key" not in json.dumps(state)


def test_ntfy_with_no_alert_topics_is_said_to_be_sending_not_unreached(files):
    # Nothing is listened to without alert topics, so "listening" never came true, and the tile said
    # "Not connected" though the phone's notifications went.
    assert _page(ntfy=Ntfy("http://ntfy.test", phone="phone")).state()["status"]["ntfy"] == "sending"
    listening = Ntfy("http://ntfy.test", alerts=["homelab"], phone="phone")
    assert _page(ntfy=listening).state()["status"]["ntfy"] == "not connected"
    listening.listening = True
    assert _page(ntfy=listening).state()["status"]["ntfy"] == "listening"


@pytest.mark.parametrize("loaded, said", [(True, "ready"), (False, "missing")])
def test_speech_to_text_is_nemotron_on_the_brain(files, loaded, said):
    # It asked for a backend's reachable, which Nemotron hasn't got - so the tile said
    # "This Pi - No backend set up" since the brain took over.
    status = _page(stt=SimpleNamespace(loaded=loaded)).state()["status"]
    assert status["speech_to_text"] == said and "backend" not in status


def test_the_latest_problems_in_the_log_are_shown_newest_first(files):
    (files / "logs").mkdir()
    (files / "logs" / "backend.log").write_text(
        "2026-10-20 16:50:01,100 - main - INFO - Transcription complete: 'what's on today'\n"
        "2026-10-20 16:51:58,131 - voice_assistant.dropouts - WARNING - The speaker ran dry\n"
        "2026-10-20 17:02:00,001 - voice_assistant.ntfy - ERROR - Couldn't say the alert\n")
    problems = _page().state()["status"]["problems"]

    assert [(problem["time"], problem["level"]) for problem in problems] == [("2026-10-20 17:02", "error"),
                                                                              ("2026-10-20 16:51", "warning")]
    # What's said is only ever logged as information, so it's never shown here.
    assert "what's on today" not in json.dumps(problems)


def test_how_quickly_nova_replies_is_from_the_last_replies_alone(files, monkeypatch):
    # Read from the end of latency.jsonl, rather than the whole of it every 20 seconds.
    (files / "logs").mkdir()
    lines = [{"marks_ms": {"speech_ended": 0, "tts_done": 9000}}] * 50 + [
        {"marks_ms": {"speech_ended": 0, "tts_done": 1000}}] * page_module.REPLIES_COUNTED
    (files / "logs" / "latency.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    asked = []
    loaded = page_module.timeline.load
    monkeypatch.setattr(page_module.timeline, "load", lambda path, most=None: asked.append(most) or loaded(path, most))

    status = _page().state()["status"]
    assert (status["reply_ms"], status["replies"]) == (1000, page_module.REPLIES_COUNTED)
    assert asked == [page_module.REPLIES_COUNTED]


def test_a_restart_is_asked_for_once_whats_saved_differs_from_whats_running(files):
    running = Config()
    page = _page(running=running)
    assert not page.state()["restart_needed"]
    page.save_settings({"navidrome.url": "http://music.local:4533"}, LOGIN)
    assert page.state()["restart_needed"]


def test_looking_at_the_settings_isnt_logged(files, caplog):
    # The page asks every 20 seconds while it's open, which was a "Settings loaded"
    # line each time - thousands a day, burying what the log is for.
    (files / "config.yaml").write_text("navidrome:\n  url: http://music.local:4533\n")
    page = _page(running=Config())
    with caplog.at_level(logging.INFO):
        caplog.clear()
        page.state()
    assert "Settings loaded" not in caplog.text


# What it changes

def test_a_volume_change_is_heard_at_its_new_level(files):
    # So the user hears how loud it now is, on Nova's own speaker, as they drag.
    page = _page()
    page.set_volume("alarm", 30, LOGIN)
    assert _bedroom(page).volume.levels["alarm"] == 30 and _bedroom(page).booped == [0.3]


def test_the_music_volume_is_the_players_own_so_a_playing_song_changes_too(files):
    player = FakePlayer()
    page = _page(sessions={"bedroom": FakeSession(music=player)})
    page.set_volume("music", 25, LOGIN)
    assert player.level == 25 and _bedroom(page).booped == [0.25]
    assert page.state()["volumes"]["music"] == 25


def test_volume_by_voice_page_and_ha_reaches_feishin(files, monkeypatch, tmp_path):
    # On a satellite set to Feishin, Nova's music volume is Feishin's own, set and read back (0046 point 8).
    from test_feishin import LIBRARY, Clock, FakeNavidrome, FakeSatellite, state
    from voice_assistant import network, volume as volume_module
    from voice_assistant.feishin import FeishinPlayer
    from voice_assistant.volume import VolumeControl

    monkeypatch.setattr(network, "online", lambda: True)
    monkeypatch.setattr(volume_module, "VOLUMES_FILE", str(tmp_path / "volumes.json"))
    satellite = FakeSatellite(state(volume=30))
    player = FeishinPlayer("http://navidrome.local:4533/", "nova", "secret", satellite, clock=Clock())
    player._session = FakeNavidrome(LIBRARY)
    session = FakeSession(music=player)
    # Nova's own note of the music's level - its own player's - which none of this may touch.
    session.volume.levels["music"] = 15
    page = _page(sessions={"bedroom": session})

    # The page's slider.
    assert page.set_volume("music", 25, LOGIN)["success"]
    assert satellite.asked == [("volume", {"percent": 25})] and session.booped == [0.25]
    assert page.state()["volumes"]["music"] == 25 and session.volume.levels["music"] == 15
    # Home Assistant's music volume, which goes through the same two as the page (Session._device_controls).
    assert page_module.change_volume(session.volume, player, "music", 40)["success"]
    assert satellite.asked[-1] == ("volume", {"percent": 40}) and session.volume.levels["music"] == 15
    # By voice (at a computer whose own volume Nova can reach, see test_actions' Feishin PC test).
    executor = ActionExecutor(music=player, volume=VolumeControl())
    own = executor.volume.percent("music")
    assert executor.execute(Action("set_volume", {"category": "music", "level": 35})).ok
    assert satellite.asked[-1] == ("volume", {"percent": 35})
    assert executor.volume.percent("music") == own and own != 35

    # A change made in Feishin itself shows everywhere.
    satellite.push(state(volume=70))
    assert page.state()["volumes"]["music"] == 70
    assert page_module.volume_levels(session.volume, player)["music"] == 70
    assert executor.execute(Action("set_volume", {"category": "music", "direction": "down"})).ok
    assert satellite.asked[-1] == ("volume", {"percent": 60})


def test_feishins_volume_not_yet_known_is_said_as_none(files, monkeypatch):
    # Feishin says its volume only once it changes: until then the page is told it isn't known, not a level.
    from test_feishin import LIBRARY, Clock, FakeNavidrome, FakeSatellite, state
    from voice_assistant import network
    from voice_assistant.feishin import FeishinPlayer

    monkeypatch.setattr(network, "online", lambda: True)
    satellite = FakeSatellite(state(volume=None))
    player = FeishinPlayer("http://navidrome.local:4533/", "nova", "secret", satellite, clock=Clock())
    player._session = FakeNavidrome(LIBRARY)
    page = _page(sessions={"bedroom": FakeSession(music=player)})
    assert page.state()["volumes"]["music"] is None


def test_spotifys_volume_is_shown_as_last_set_without_asking_spotify(files):
    # Asking Spotify's servers every time the page - or Home Assistant - looks would be
    # slow, so Nova keeps its own note of the level, which follows each change.
    class Spotify(FakePlayer):
        needs_internet = True

        def get_volume(self):
            raise AssertionError("Spotify was asked for its volume")

    player = Spotify()
    page = _page(sessions={"bedroom": FakeSession(music=player)})
    page.set_volume("music", 25, LOGIN)
    assert player.level == 25 and page.state()["volumes"]["music"] == 25


def test_the_page_can_tell_what_nova_is_doing(files):
    assert _page(sessions={"bedroom": FakeSession(activity="listening")}).live() == {"activity": "listening", "stoppable": False}
    assert _page().live() == {"activity": "idle", "stoppable": False}
    # A satellite which isn't connected isn't doing anything.
    assert _page(sessions={}, known=["bedroom"]).live() == {"activity": "idle", "stoppable": False}


def test_the_page_is_told_whats_playing_and_the_playlists_are_kept_a_while(files):
    player = FakePlayer()
    page = _page(sessions={"bedroom": FakeSession(music=player)})
    state = page.music_state()
    assert state["player"] == "Navidrome" and state["now"]["track"] == "Gooba" and state["playlists"] == ["Chill", "Workout"]
    page.music_state()
    assert player.asked_for_playlists == 1


def test_a_removed_satellites_playlists_are_not_kept(files):
    sessions = {"bedroom": FakeSession(music=FakePlayer()), "kitchen": FakeSession(music=FakePlayer())}
    page = _page(sessions=sessions)
    page.music_state("bedroom")
    page.music_state("kitchen")
    assert set(page._playlists) == {"bedroom", "kitchen"}

    assert page.remove_satellite("kitchen", LOGIN)["success"]
    assert set(page._playlists) == {"bedroom"}
    # Nor when it wasn't asked about, or isn't a satellite.
    assert page.remove_satellite("ghost", LOGIN)["success"] is False and set(page._playlists) == {"bedroom"}

    # Let go of under the playlists' lock, as every other use of them is.
    held = []

    class Watched(dict):
        def pop(self, *args):
            held.append(page._playlists_lock.locked())
            return super().pop(*args)

    page._playlists = Watched(page._playlists)
    assert page.remove_satellite("bedroom", LOGIN)["success"]
    assert held == [True] and page._playlists == {}


class FakeSpotifyOAuth:
    """Stands in for spotipy's SpotifyOAuth through a sign-in, writing the cache as it does."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.cache_handler = SimpleNamespace(cache_path=kwargs["cache_handler"].cache_path,
                                             get_cached_token=self._cached)

    def _cached(self):
        try:
            with open(self.cache_handler.cache_path) as file:
                return json.load(file)
        except FileNotFoundError:
            return None

    def get_authorize_url(self, state=None):
        return f"https://accounts.spotify.com/authorize?client_id=client-id&state={state}"

    @staticmethod
    def parse_auth_response_url(url):
        form = dict(parse_qsl(urlsplit(url).query))
        if "error" in form:
            raise spotify_controller.SpotifyOauthError("Received error from auth server", error=form["error"])
        return form.get("state"), form.get("code")

    def get_access_token(self, code=None, as_dict=True, check_cache=True):
        with open(self.cache_handler.cache_path, "w") as file:
            json.dump({"access_token": "the-access-token", "refresh_token": "the-refresh-token"}, file)
        return "the-access-token"


@pytest.fixture
def spotify(files, monkeypatch, make_config):
    """Spotify as the player, with its keys set as Nova starts - and a fake sign-in to it."""
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    monkeypatch.setattr(spotify_controller.paths, "SPOTIFY_TOKEN_FILE", str(files / "spotify_token.json"))
    monkeypatch.setattr(spotify_controller, "SpotifyOAuth", FakeSpotifyOAuth)
    return make_config(music={"player": "spotify"})


def test_the_page_says_why_theres_no_music(spotify, make_config, monkeypatch):
    keys = "Music needs Spotify, which isn't set up. Add its client ID and secret under Keys."
    monkeypatch.delenv("SPOTIFY_CLIENT_SECRET")
    page = _page(running=spotify)
    assert page.music_state()["why"] == keys
    # Playing says the same, in place of there being no player.
    assert page.play("pause", LOGIN) == {"success": False, "message": keys}

    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "client-secret")
    couldnt = "Spotify couldn't be set up. Recent problems, under Status, says why."
    assert page.music_state()["why"] == couldnt
    assert page.play("pause", LOGIN)["message"] == couldnt
    navidrome = make_config(music={"player": "navidrome"}, navidrome={"url": "", "username": "nova"})
    assert _page(running=navidrome).music_state() == {
        "available": False, "why": "Music needs Navidrome, which isn't set up. Add its address under Music."}

    # Not being signed in to Spotify isn't the player missing: the sign-in is shown, and
    # the player is, as it is whether or not it's signed in.
    shown = _page(running=spotify, sessions={"bedroom": FakeSession(music=FakePlayer())}).music_state()
    assert shown["available"] and "why" not in shown and shown["spotify"] == {"signed_in": False}


NO_SATELLITES = "This needs a satellite, and none has been added. Add one under Satellites."


def test_a_brain_with_nothing_set_up_answers_every_read_plainly(files):
    page = _page(sessions={}, known=[])
    page.start()
    try:
        answers = {}
        for path in ("/api/state", "/api/live", "/api/music", "/api/home", "/api/batteries", "/api/football",
                     "/api/calendars", "/api/home-choices", "/api/approvals", "/api/plans", "/api/cover"):
            status, _, body = _ask(page, path)
            answers[path] = (status, json.loads(body))
    finally:
        page.stop()
    assert {path: status for path, (status, _) in answers.items()} == {
        **{path: 200 for path in answers}, "/api/cover": 404}
    # Each part with nothing to show says why, in a sentence.
    for path, (_, body) in answers.items():
        if body.get("available") is False:
            assert body.get("message") or body.get("why"), path
    assert answers["/api/music"][1]["why"] == NO_SATELLITES
    assert answers["/api/home"][1] == {"available": False, "message": page_module.NO_HOME}


def test_the_devices_section_says_why_it_has_nothing(files):
    home = FakeHome()
    assert _page(sessions={}, known=[], home=home).home_state() == {"available": False, "message": NO_SATELLITES}
    # Added, but away - not that Home Assistant is missing.
    assert _page(sessions={}, known=["bedroom"], home=home).home_state() == {
        "available": False, "message": "No satellite is connected right now."}
    assert _page(sessions={}, known=["bedroom"], home=home).home_state("kitchen") == {
        "available": False, "message": "There's no satellite called kitchen."}
    assert _page().home_state() == {"available": False, "message": page_module.NO_HOME}


def test_without_novas_config_the_page_says_theres_no_player_the_same_way_everywhere():
    # Nothing's known of what should have played, so neither player is blamed - and the
    # page's own words, the music section's and a button's, are the same sentence.
    page = _page()
    said = "Music needs a music player, which isn't set up. Choose Navidrome or Spotify below."
    assert page.music_state() == {"available": False, "why": said}
    assert page.play("pause", LOGIN) == {"success": False, "message": said}


def test_with_no_player_chosen_the_music_section_says_to_choose_one_below_not_under_music(files):
    # A new install's: it sent the reader under Music while they were in Music, where the choice is just below.
    page, _ = _running(files, 'music:\n  player: ""\n')
    said = "Music needs a music player, which isn't set up. Choose Navidrome or Spotify below."
    assert page.music_state()["why"] == said
    assert page.play("pause", LOGIN) == {"success": False, "message": said}
    # Spoken, Nova still names the page and where on it.
    assert music_module.why_no_music(page.running) == (
        "Music needs a music player, which isn't set up. Choose Navidrome or Spotify on the settings page, under Music.")


def test_a_phone_with_no_player_is_not_told_to_set_up_music(spotify):
    # Nobody could fix it by choosing Navidrome: a phone plays no music from Nova yet.
    page = _page(running=spotify, sessions={"phone": FakeSession(push_to_talk=True)}, known=["phone"])
    page.brain.rooms.machine = lambda name: "phone"
    assert page.music_state("phone")["why"] == music_module.PHONE_MUSIC
    assert page.play("pause", LOGIN) == {"success": False, "message": music_module.PHONE_MUSIC}


def test_a_phone_with_the_new_app_says_why_there_is_no_music_as_any_other(files, spotify):
    session = FakeSession(push_to_talk=True)
    session.satellite.knows_player = True
    page, _ = _running(files, 'music:\n  player: ""\n')
    plain = page.music_state()["why"]
    page.brain.sessions["phone"], page.brain.rooms.machine = session, lambda name: "phone"
    assert page.music_state("phone")["why"] == plain
    page.running = spotify
    assert page.music_state("phone")["why"] == "Music on your phone only works with Navidrome."


def test_the_page_tells_a_satellite_which_is_away_from_one_which_doesnt_exist(spotify):
    page = _page(running=spotify, sessions={"bedroom": FakeSession()}, known=["bedroom", "garage"])
    # Away, with no sign of a player to blame.
    away = {"available": False, "why": "No satellite is connected right now.", "spotify": {"signed_in": False}}
    assert page.music_state("garage") == away
    assert page.music_state("ghost") == {"available": False, "why": "There's no satellite called ghost.",
                                         "spotify": {"signed_in": False}}


def test_the_spotify_sign_in_is_offered_with_no_satellite_connected(spotify, make_config):
    page = _page(running=spotify, sessions={}, known=["bedroom"])
    assert page.music_state() == {"available": False, "why": "No satellite is connected right now.",
                                  "spotify": {"signed_in": False}}
    # Connected, with Spotify not signed in to.
    assert _page(running=spotify).music_state()["spotify"] == {"signed_in": False}
    # Navidrome has no sign-in.
    assert "spotify" not in _page(running=make_config(music={"player": "navidrome"}), sessions={}).music_state()


def _finish_spotify(page, address="http://127.0.0.1:8888/callback?code=the-code"):
    state = parse_qs(urlsplit(page.start_spotify_sign_in(LOGIN)["url"]).query)["state"][0]
    return page.finish_spotify_sign_in(f"{address}&state={state}", LOGIN)


def test_a_spotify_sign_in_spotify_has_withdrawn_is_offered_again(spotify, monkeypatch):
    monkeypatch.setattr(spotify_controller, "_refused", None)
    page = _page(running=spotify, sessions={})
    assert _finish_spotify(page)["success"]
    # Refused at a satellite's refresh, which the voice says needs signing in again: the page offers it.
    monkeypatch.setattr(spotify_controller, "_refused", spotify_controller._sign_ins)
    assert page.music_state()["spotify"] == {"signed_in": False}
    assert _finish_spotify(page)["success"]
    assert page.music_state()["spotify"] == {"signed_in": True}


def test_a_spotify_sign_in_without_spotify_set_up_says_where_to_set_it_up(make_config):
    # Only a race reaches it, as the page offers no sign-in then.
    page = _page(running=make_config(music={"player": "navidrome"}), sessions={})
    said = "Signing in needs Spotify, which isn't set up. Choose it under Music, and add its client ID and secret under Keys."
    assert page.start_spotify_sign_in(LOGIN) == {"success": False, "message": said}
    assert page.finish_spotify_sign_in("http://127.0.0.1:8888/callback?code=the-code", LOGIN) == {
        "success": False, "message": said}


def _raises(error):
    def get_access_token(self, code=None, as_dict=True, check_cache=True):
        raise error
    return get_access_token


@pytest.mark.parametrize("error, said", [
    (requests.ConnectionError("api.spotify.com unreachable"), "Couldn't reach Spotify - try again."),
    (requests.Timeout("too slow"), "Couldn't reach Spotify - try again."),
    # Anything else's own words never reach the page.
    (ValueError("Invalid IPv6 URL"), "Spotify didn't accept that sign-in - start again."),
])
def test_a_spotify_sign_in_that_goes_wrong_is_answered_plainly(spotify, monkeypatch, error, said):
    monkeypatch.setattr(FakeSpotifyOAuth, "get_access_token", _raises(error))
    page = _page(running=spotify, sessions={})
    assert _finish_spotify(page) == {"success": False, "message": said}


def test_a_spotify_sign_in_that_couldnt_be_saved_says_so(spotify, monkeypatch):
    # spotipy only warns when it can't write the cache.
    monkeypatch.setattr(FakeSpotifyOAuth, "get_access_token", lambda self, code=None, **kwargs: "the-access-token")
    page = _page(running=spotify, sessions={})
    assert _finish_spotify(page) == {"success": False,
                                     "message": "Couldn't save the sign-in - check Nova's data folder."}
    assert page.music_state()["spotify"] == {"signed_in": False}


def test_the_page_lets_another_spotify_account_be_chosen_and_forgets_the_old_ones_playlists(spotify):
    page = _page(running=spotify, sessions={"bedroom": FakeSession(music=FakePlayer())})
    assert page._spotify.oauth.kwargs["show_dialog"] is True
    page.music_state()
    assert page._playlists
    assert _finish_spotify(page)["success"]
    assert page._playlists == {}


def test_playlists_asked_for_as_another_spotify_account_signs_in_arent_kept(spotify):
    # Asked for with the account before's sign-in, they'd be offered until PLAYLISTS_KEPT ran out.
    class SignedInMeanwhile(FakePlayer):
        def playlists(self):
            if not self.asked_for_playlists:
                assert _finish_spotify(page)["success"]
            return super().playlists()

    player = SignedInMeanwhile()
    page = _page(running=spotify, sessions={"bedroom": FakeSession(music=player)})
    page.music_state()
    page.music_state()
    assert player.asked_for_playlists == 2
    # The new account's are kept as ever.
    page.music_state()
    assert player.asked_for_playlists == 2


def test_the_page_signs_in_to_spotify(spotify, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(running=spotify, sessions={})
    page.start()
    try:
        def change(path, body):
            return json.loads(_ask(page, path, body, X_Nova="page")[2])

        caplog.set_level(logging.DEBUG)
        # Only from the page itself, like every change.
        assert _ask(page, "/api/spotify/start", {})[0] == 403
        started = change("/api/spotify/start", {})
        assert started["success"] and started["url"].startswith("https://accounts.spotify.com/authorize?")
        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        address = f"http://127.0.0.1:8888/callback?code=the-code&state={state}"
        assert change("/api/spotify/finish", {"address": address}) == {"success": True,
                                                                       "message": "Signed in to Spotify."}
        assert page.music_state()["spotify"] == {"signed_in": True}

        # Used once, and a cancelled one answered.
        assert change("/api/spotify/finish", {"address": address}) == {
            "success": False, "message": "That address isn't from the sign-in this page started - start again."}
        state = parse_qs(urlsplit(change("/api/spotify/start", {})["url"]).query)["state"][0]
        assert change("/api/spotify/finish", {"address": f"http://127.0.0.1:8888/callback?error=access_denied"
                                                         f"&state={state}"}) == {
            "success": False, "message": "Spotify didn't accept that sign-in - start again."}

        shown = json.dumps(page.music_state())
        for secret in ("the-code", "the-access-token", "the-refresh-token", "client-secret"):
            assert secret not in caplog.text and secret not in shown
        assert "signed in to Spotify" in caplog.text
    finally:
        page.stop()


class FakeTokenAnswer:
    """An answer from Google's token address, as its OAuth reference gives it."""

    def __init__(self, status, body):
        self.status_code = status
        self.body = body

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error", response=self)


class FakeGoogle:
    """
    Stands in for Google's token address, and the list of calendars a sign-in reads at
    once, so nothing reaches Google.
    """

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []
        # Google's list of calendars, as the new sign-in reads it.
        self.listed = {"items": [{"id": "calendar-gym", "summary": "Gym", "accessRole": "owner"}]}

    def get(self, url, params=None, headers=None, timeout=None, **kwargs):
        assert url == google_calendar.CALENDAR_LIST
        if isinstance(self.listed, Exception):
            raise self.listed
        return FakeTokenAnswer(200, self.listed)

    def post(self, url, data=None, timeout=None, **kwargs):
        assert url == google_calendar.TOKEN
        self.asked.append(dict(data or {}))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


GOOGLE_TOKENS = {"access_token": "the-google-access-token", "refresh_token": "the-google-refresh-token",
                 "expires_in": 3600, "token_type": "Bearer", "scope": " ".join(google_calendar.SCOPES)}


@pytest.fixture
def calendar(files, monkeypatch):
    """Nova's calendar, its keys set as Nova started - with Google a fake, and always online."""
    monkeypatch.setattr(google_calendar.network, "online", lambda: True)
    google = FakeGoogle(FakeTokenAnswer(200, GOOGLE_TOKENS))
    sign_in = google_calendar.GoogleSignIn("the-google-client-id", "the-google-client-secret",
                                           str(files / "google_token.json"), session=google)
    return google_calendar.GoogleCalendar(
        sign_in, ChoiceStore(str(files / "calendars.json"), google_calendar.CALENDAR_CHOICES), session=google)


# Google names the user's own calendar by their address, and a person's own shared with
# them by theirs - both made up.
OWN_ADDRESS = "me@example.com"
THEIR_ADDRESS = "someone@example.com"


@pytest.fixture
def signed_in(calendar, files):
    """
    The calendar signed in, with Google listing the user's own, Work, Uni - shared with
    them, so Nova can't add to it - and a person's own, named by their address.
    """
    storage.save_json(str(files / "google_token.json"), {"refresh_token": "the-google-refresh-token",
                                                         "scope": " ".join(google_calendar.SCOPES)})
    calendar.sign_in._session.listed = {"items": [
        {"id": "calendar-personal", "summary": OWN_ADDRESS, "accessRole": "owner", "primary": True},
        {"id": "calendar-work", "summary": "Work", "accessRole": "owner"},
        {"id": "calendar-uni", "summary": "Uni", "accessRole": "reader"},
        {"id": "calendar-theirs", "summary": THEIR_ADDRESS, "accessRole": "reader"}]}
    return calendar


def _google_address(started, code="the-google-code"):
    """The address Google sends the browser to, for the sign-in the page started."""
    state = parse_qs(urlsplit(started["url"]).query)["state"][0]
    return f"{google_calendar.REDIRECT}?state={state}&code={code}&scope=" + "+".join(google_calendar.SCOPES)


def test_the_calendars_section_says_what_google_needs_first(files):
    page = _page()
    needs = "The calendar needs Google, which isn't set up. Add its client ID and secret under Keys."
    assert page.calendars_state() == {"available": False, "message": needs}
    assert page.start_google_sign_in(LOGIN) == {"success": False, "message": needs}
    assert page.finish_google_sign_in("http://127.0.0.1:8085/?code=the-google-code", LOGIN) == {
        "success": False, "message": needs}


def test_the_page_signs_in_to_google(calendar, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(sessions={}, calendar=calendar)
    page.start()
    try:
        def change(path, body):
            return json.loads(_ask(page, path, body, X_Nova="page")[2])

        def shown():
            return json.loads(_ask(page, "/api/calendars")[2])

        caplog.set_level(logging.DEBUG)
        assert shown() == {"available": True, "signed_in": False}
        # Only from the page itself, like every change.
        assert _ask(page, "/api/google/start", {})[0] == 403
        started = change("/api/google/start", {})
        assert started["success"] and started["url"].startswith(google_calendar.AUTHORISE + "?")
        address = _google_address(started)
        finished = change("/api/google/finish", {"address": address})
        assert finished == {"success": True, "message": "Signed in to Google."}
        assert shown() == {"available": True, "signed_in": True, "new_events": None, "calendars": [
            {"id": "calendar-gym", "name": "Gym", "primary": False, "writable": True, "whats_on": True,
             "activity": True}]}
        # Google's list of calendars - another account's, maybe - is read again at once.
        waited = time.monotonic() + 5
        while not calendar.known() and time.monotonic() < waited:
            time.sleep(0.01)
        assert [each["id"] for each in calendar.known()] == ["calendar-gym"]
        [asked] = calendar.sign_in._session.asked
        assert asked["code"] == "the-google-code"

        # Used once.
        assert change("/api/google/finish", {"address": address}) == {
            "success": False, "message": "That address isn't from this sign-in - start again."}

        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        said = json.dumps([finished, shown()])
        for secret in (address, state, "the-google-code", asked["code_verifier"], "the-google-access-token",
                       "the-google-refresh-token", "the-google-client-secret"):
            assert secret not in caplog.text and secret not in said
        assert "signed in to Google" in caplog.text
    finally:
        page.stop()


@pytest.mark.parametrize("started", [True, False])
def test_a_google_address_from_another_sign_in_is_refused(calendar, started):
    page = _page(calendar=calendar)
    if started:
        page.start_google_sign_in(LOGIN)
    address = f"{google_calendar.REDIRECT}?state=another-sign-ins-state&code=the-google-code"
    assert page.finish_google_sign_in(address, LOGIN) == {
        "success": False, "message": "That address isn't from this sign-in - start again."}
    assert calendar.sign_in._session.asked == []
    assert page.calendars_state() == {"available": True, "signed_in": False}


def test_a_second_google_start_refuses_the_first_starts_address(calendar):
    # The button tapped twice: only the newest sign-in's address is taken.
    page = _page(calendar=calendar)
    first = page.start_google_sign_in(LOGIN)
    page.start_google_sign_in(LOGIN)
    assert page.finish_google_sign_in(_google_address(first), LOGIN) == {
        "success": False, "message": "That address isn't from this sign-in - start again."}
    assert calendar.sign_in._session.asked == []


@pytest.mark.parametrize("answer, said", [
    (FakeTokenAnswer(401, {"error": "invalid_client", "error_description": "Unauthorized"}),
     "Google didn't accept the client ID or secret - check both under Keys."),
    (FakeTokenAnswer(400, {"error": "invalid_grant", "error_description": "Bad Request"}),
     "Google didn't accept that sign-in - start again."),
    (requests.ConnectionError("oauth2.googleapis.com unreachable"), "Couldn't reach Google - try again."),
    # Set up wrongly in Google Cloud - only its error code is said.
    (FakeTokenAnswer(400, {"error": "redirect_uri_mismatch", "error_description": "unreachable"}),
     "Google refused the sign-in (redirect_uri_mismatch) - check the client in Google Cloud."),
])
def test_each_google_failure_is_said_plainly(calendar, caplog, answer, said):
    calendar.sign_in._session.answers = [answer]
    page = _page(calendar=calendar)
    started = page.start_google_sign_in(LOGIN)
    caplog.set_level(logging.DEBUG)
    assert page.finish_google_sign_in(_google_address(started), LOGIN) == {"success": False, "message": said}
    assert page.calendars_state() == {"available": True, "signed_in": False}
    assert "the-google-code" not in caplog.text and "unreachable" not in caplog.text


def test_a_google_sign_in_that_goes_wrong_otherwise_is_answered_plainly(calendar, caplog):
    # A pasted "http://[x" gives urllib's "Invalid IPv6 URL" - not words for the page.
    page = _page(calendar=calendar)
    page.start_google_sign_in(LOGIN)
    assert page.finish_google_sign_in("http://[x?code=the-google-code", LOGIN) == {
        "success": False, "message": "Google didn't accept that sign-in - start again."}
    assert "the-google-code" not in caplog.text and calendar.sign_in._session.asked == []


def test_a_google_sign_in_that_couldnt_be_saved_says_so(calendar, monkeypatch):
    def full(path, data, indent=None):
        raise OSError(28, "No space left on device", path)

    monkeypatch.setattr(google_calendar.storage, "save_json", full)
    page = _page(calendar=calendar)
    assert page.finish_google_sign_in(_google_address(page.start_google_sign_in(LOGIN)), LOGIN) == {
        "success": False, "message": "Couldn't save the sign-in - check Nova's data folder."}
    assert page.calendars_state() == {"available": True, "signed_in": False}


def _calendar_row(calendar_id, name, primary=False, writable=False, whats_on=True, activity=False):
    return {"id": calendar_id, "name": name, "primary": primary, "writable": writable, "whats_on": whats_on,
            "activity": activity}


def test_the_page_shows_each_calendar_with_its_choices(signed_in, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(sessions={}, calendar=signed_in)
    page.start()
    try:
        def change(path, body):
            return json.loads(_ask(page, path, body, X_Nova="page")[2])

        def shown():
            status, headers, body = _ask(page, "/api/calendars")
            assert status == 200 and headers["Cache-Control"] == "no-store"
            return json.loads(body)

        caplog.set_level(logging.DEBUG)
        # By Google's own names, an address too - it's the user's own page, and they need
        # to tell them apart. New events go to the primary until another is chosen.
        assert shown() == {"available": True, "signed_in": True, "new_events": "calendar-personal", "calendars": [
            _calendar_row("calendar-personal", OWN_ADDRESS, primary=True, writable=True),
            _calendar_row("calendar-work", "Work", writable=True, activity=True),
            _calendar_row("calendar-uni", "Uni", activity=True),
            _calendar_row("calendar-theirs", THEIR_ADDRESS)]}

        saved = {"success": True, "message": "Saved. It's used straight away."}
        assert change("/api/calendars", {"id": "calendar-uni", "whats_on": False}) == saved
        assert change("/api/calendars", {"id": "calendar-theirs", "activity": True}) == saved
        assert change("/api/calendars", {"id": "calendar-work", "whats_on": False, "activity": False}) == saved
        assert change("/api/calendars/new-events", {"id": "calendar-work"}) == saved
        assert shown()["new_events"] == "calendar-work"
        assert shown()["calendars"] == [
            _calendar_row("calendar-personal", OWN_ADDRESS, primary=True, writable=True),
            _calendar_row("calendar-work", "Work", writable=True, whats_on=False),
            _calendar_row("calendar-uni", "Uni", whats_on=False, activity=True),
            _calendar_row("calendar-theirs", THEIR_ADDRESS, activity=True)]
        # Only as a change from the page itself.
        assert _ask(page, "/api/calendars", {"id": "calendar-uni", "whats_on": True})[0] == 403

        nonsense = {"success": False, "message": "That didn't make sense."}
        # One with neither switch would be "Saved." for nothing.
        for body in ({"id": "calendar-uni", "whats_on": "true"}, {"id": "calendar-uni", "activity": 1},
                     {"id": ["calendar-uni"], "whats_on": True}, {"whats_on": True}, {"id": "calendar-uni"}):
            assert change("/api/calendars", body) == nonsense, body
        for body in ({"id": 7}, {}):
            assert change("/api/calendars/new-events", body) == nonsense, body
        assert change("/api/calendars", {"id": "calendar-made-up", "activity": True}) == {
            "success": False, "message": "Google isn't showing that calendar right now."}
        assert change("/api/calendars/new-events", {"id": "calendar-uni"}) == {
            "success": False, "message": "Nova can only add to your own calendars."}
        assert signed_in.left_out() == {"calendar-uni", "calendar-work"}

        # Google out of reach, once the list is five minutes old.
        signed_in._known_at -= 301
        signed_in.sign_in._session.listed = requests.ConnectionError("www.googleapis.com/calendar-personal")
        assert shown() == {"available": True, "signed_in": True, "message": "Nova can't reach Google right now."}

        # A calendar's name or id - the primary's is the user's address - is never logged
        # where the journal keeps it.
        kept = " ".join(record.getMessage() for record in caplog.records if record.levelno >= logging.INFO)
        assert "changed" in kept
        for private in (OWN_ADDRESS, THEIR_ADDRESS, "calendar-", "Work", "Uni"):
            assert private not in kept, private
    finally:
        page.stop()


def test_a_calendar_google_no_longer_lists_keeps_its_choice(signed_in):
    page = _page(calendar=signed_in)
    page.calendars_state()
    page.choose_calendar("calendar-work", LOGIN, whats_on=False)
    page.set_new_events("calendar-work", LOGIN)
    listed = signed_in.sign_in._session.listed["items"]

    # Unshared, say - it drops off the page, and new events go to the primary.
    signed_in.sign_in._session.listed = {"items": [each for each in listed if each["id"] != "calendar-work"]}
    signed_in._known_at -= 301
    state = page.calendars_state()
    assert [each["id"] for each in state["calendars"]] == ["calendar-personal", "calendar-uni", "calendar-theirs"]
    assert state["new_events"] == "calendar-personal"

    # Back, it's as it was chosen.
    signed_in.sign_in._session.listed = {"items": listed}
    signed_in._known_at -= 301
    state = page.calendars_state()
    assert state["calendars"][1] == _calendar_row("calendar-work", "Work", writable=True, whats_on=False,
                                                  activity=True)
    assert state["new_events"] == "calendar-work"


def test_the_first_choice_after_a_restart_reads_googles_list_first(signed_in):
    # Nothing's known of Google's list until it's read - the page open across a restart
    # said "Google isn't showing that calendar right now." at the first tap.
    page = _page(calendar=signed_in)
    read = signed_in.calendars
    held = []

    def calendars(*args, **kwargs):
        # Never while every other save waits on it.
        held.append(page._saving.locked())
        return read(*args, **kwargs)

    signed_in.calendars = calendars
    saved = {"success": True, "message": "Saved. It's used straight away."}
    assert signed_in.known() == []
    assert page.choose_calendar("calendar-work", LOGIN, whats_on=False) == saved
    signed_in._known, signed_in._known_at = [], None
    assert page.set_new_events("calendar-work", LOGIN) == saved
    assert held and not any(held)
    assert signed_in.left_out() == {"calendar-work"} and signed_in.choices.get("new_events") == "calendar-work"
    # Only one Google really hasn't got is turned away.
    assert page.choose_calendar("calendar-made-up", LOGIN, activity=True) == {
        "success": False, "message": "Google isn't showing that calendar right now."}


@pytest.mark.parametrize("answer, said", [
    # Removed in the Google account, or a week on while the client's in Testing.
    (FakeTokenAnswer(400, {"error": "invalid_grant", "error_description": "Bad Request"}),
     "Google needs signing in again."),
    (FakeTokenAnswer(401, {"error": "invalid_client", "error_description": "Unauthorized"}),
     "Google didn't accept the client ID or secret - check both under Keys."),
])
def test_a_sign_in_google_no_longer_takes_is_never_shown_as_signed_in(signed_in, answer, said):
    # Shown as signed in, beside "Nova can't reach Google right now.", it sent the user to the network.
    signed_in.sign_in._session.answers = [answer, answer, answer]
    page = _page(calendar=signed_in)
    assert page.calendars_state() == {"available": True, "signed_in": False, "message": said}
    assert page.choose_calendar("calendar-work", LOGIN, whats_on=False) == {"success": False, "message": said}
    assert page.set_new_events("calendar-work", LOGIN) == {"success": False, "message": said}
    assert signed_in.left_out() == set()


def test_the_music_buttons_go_through_the_same_actions_as_asking_out_loud(files):
    actions = FakeActions()
    page = _page(sessions={"bedroom": FakeSession(music=FakePlayer(), actions=actions)})
    page.play("play", LOGIN, query=" Gooba by 6ix9ine ")
    page.play("play", LOGIN)
    page.play("playlist", LOGIN, playlist="Workout")
    page.play("pause", LOGIN)
    assert actions.asked == [("play", "Gooba by 6ix9ine"), ("play", None), ("playlist", "Workout"), ("pause", None)]
    assert page.play("eject", LOGIN) == {"success": False, "message": "That isn't something the music does."}
    assert not _page().play("pause", LOGIN)["success"]


def test_play_on_the_page_says_what_it_cant_find_and_offers_no_download(files, make_config, monkeypatch):
    # Nobody's listening for a yes to "Want me to download it?" on the page.
    class NotInNavidrome(FakePlayer):
        def play(self, query=None, search_type=None):
            return {"success": False, "message": f"I couldn't find {query} on Navidrome.", "missing": True}

    monkeypatch.setenv("SOULSYNC_API_KEY", "made-up-key")
    monkeypatch.setenv("NAVIDROME_PASSWORD", "made-up-password")
    downloads = Downloads(make_config(soulsync={"url": "http://soulsync.local:8008"},
                                      navidrome={"url": "http://navidrome.local:4533", "username": "nova"}),
                          lambda satellite, message: None)
    actions = ActionExecutor(music=NotInNavidrome(), downloads=downloads)
    # Asked out loud, it's offered.
    assert actions.execute(Action("play_music", {"query": "Gooba"})).ask_first is not None

    page = _page(sessions={"bedroom": FakeSession(music=actions.music, actions=actions)})

    assert page.play("play", LOGIN, query="Gooba") == {"success": False,
                                                       "message": "I couldn't find Gooba on Navidrome."}


def test_the_lights_and_scenes_come_from_home_assistant_and_go_back_to_it(files):
    home = FakeHome()
    page = _page(sessions={"bedroom": FakeSession(home=home)})
    assert page.home_state()["lights"][0]["id"] == "light.kitchen"
    page.set_light("light.kitchen", LOGIN, on=False)
    page.set_light("light.kitchen", LOGIN, brightness="40")
    page.run("scene.relax", LOGIN)
    assert home.changed == [("light.kitchen", False, None), ("light.kitchen", None, 40), ("scene.relax", "run", None)]
    # Only a yes or no switches a light.
    assert not page.set_light("light.kitchen", LOGIN, on="off")["success"]
    assert page.home_state()["area"] == "Bedroom"
    assert _page().home_state() == {"available": False, "message": page_module.NO_HOME}
    assert not _page().run("scene.relax", LOGIN)["success"]


def test_a_routine_is_made_run_and_deleted_from_the_page(files):
    page = _page(routines=Routines(path=str(files / "routines.json")))
    ran = page.brain.ran
    made = page.save_routine({"name": "Good morning", "phrases": "good morning", "steps": "what's the weather"}, LOGIN)
    assert made == {"success": True, "message": "Saved Good morning."}
    routine = page.state()["routines"][0]

    assert page.start_routine(routine["id"], LOGIN) == {"success": True, "message": "Running Good morning."}
    deadline = time.monotonic() + 2
    while not ran and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [running["name"] for running in ran] == ["Good morning"]

    assert page.remove_routine(routine["id"], LOGIN)["success"] and page.state()["routines"] == []
    assert not page.start_routine(routine["id"], LOGIN)["success"]
    assert not page.save_routine("Good morning", LOGIN)["success"]


def test_the_page_says_what_the_satellite_looked_after_is_waiting_to_hear(files):
    # It said the brain's own wake word whatever a satellite listened for: "Hey Nova" for
    # one on openWakeWord's stand-in, the words which do nothing there.
    sessions = {"bedroom": FakeSession(wake_word="Hey Nova"), "kitchen": FakeSession(wake_word="Hey Jarvis", stand_in=True),
                "study": FakeSession(wake_word="Alexa"), "old": FakeSession()}
    page = _page(sessions=sessions, known=["bedroom", "kitchen", "study", "old", "garage"])
    assert page.state()["wake_word"] == "Hey Nova"
    assert page.state("kitchen")["wake_word"] == "Hey Jarvis"
    assert page.state("study")["wake_word"] == "Alexa"
    # Each row says its own, and whether it's a stand-in - nothing for one which doesn't
    # say, an older one, nor for one which isn't connected.
    assert [(each["name"], each["wake_word"], each["wake_stand_in"]) for each in page.state()["satellites"]] == [
        ("bedroom", "Hey Nova", False), ("kitchen", "Hey Jarvis", True), ("study", "Alexa", False),
        ("old", None, False), ("garage", None, False)]
    # Muting says the words which then go unheard there.
    assert page.set_muted(True, LOGIN, "kitchen")["message"] == (
        "Muted. Nova won't hear \"Hey Jarvis\" until it's unmuted.")
    assert page.set_muted(True, LOGIN, "study")["message"] == "Muted. Nova won't hear \"Alexa\" until it's unmuted."


def test_a_push_to_talk_computer_muted_is_told_so_with_no_wake_word_named(files):
    # It has none to stop hearing: a press of its shortcut is heard whatever the mute.
    sessions = {"pc": FakeSession(push_to_talk=True)}
    page = _page(sessions=sessions, known=["pc"])
    said = page.set_muted(True, LOGIN, "pc")
    assert said["success"] and said["message"] == "Muted, but it still listens when its shortcut is pressed."
    assert page.set_muted(False, LOGIN, "pc")["message"] == "Unmuted."


def test_the_page_is_told_which_satellite_is_a_phone_from_when_it_is_added(files):
    state = _page(sessions={}, known=["phone", "garage"]).state()
    # The page goes by whether there is a machine for whether it was ever heard from.
    assert [(one["name"], one["machine"], one["phone"]) for one in state["satellites"]] == [
        ("phone", None, True), ("garage", None, False)]


CAR = {"id": "00112233445566aa", "name": "Example Car"}
BUDS = {"id": "00112233445566bb", "name": "Example Buds"}


def _a_phone(tmp_path, *keys):
    """A page over a phone which has said what it is paired with, and a Pi."""
    rooms = _rooms(tmp_path, ("phone", "phone", False), ("pi", "pi", False))
    rooms.set_bluetooth("phone", [CAR, BUDS])
    page = _page(sessions={"phone": FakeSession(push_to_talk=True), "pi": FakeSession()}, rooms=rooms,
                 driving=FakeDrivingKeys(*keys))
    page.brain.forget_driving_key = lambda name: page.brain.driving.names.discard(name)
    return page


def test_a_removed_phones_paired_devices_are_forgotten(files, tmp_path):
    page = _a_phone(tmp_path)
    assert page.remove_satellite("phone", LOGIN)["success"]
    assert "Example" not in (tmp_path / "satellite_rooms.json").read_text()


def test_a_phones_row_has_its_paired_devices_its_car_and_whether_its_fingerprint_is_kept(files, tmp_path):
    page = _a_phone(tmp_path, "phone")
    phone, pi = page.state()["satellites"]
    assert (phone["bluetooth"], phone["car"], phone["fingerprint"]) == ([CAR, BUDS], "", True)
    # No other satellite has any of it.
    assert not {"bluetooth", "car", "fingerprint"} & set(pi)
    page.brain.driving.names.clear()
    assert page.state()["satellites"][0]["fingerprint"] is False


def test_choosing_the_car_is_saved_and_sent_to_the_phone_and_its_name_is_never_logged(files, tmp_path, caplog):
    page = _a_phone(tmp_path)
    with caplog.at_level(logging.DEBUG):
        assert page.set_car("phone", CAR["id"], LOGIN) == {"success": True, "message": "Saved. Your car is Example Car."}
        assert page.brain.rooms.car("phone") == CAR["id"] and page.state()["satellites"][0]["car"] == CAR["id"]
        assert (page.brain.sessions["phone"].states_sent, page.brain.sessions["pi"].states_sent) == (1, 0)
        assert page.set_car("phone", "", LOGIN) == {"success": True, "message": "Saved. No car is chosen."}
    assert page.brain.rooms.car("phone") == "" and page.brain.sessions["phone"].states_sent == 2
    assert LOGIN in caplog.text and "Example" not in caplog.text and CAR["id"] not in caplog.text
    # One which isn't connected is sent it as it connects.
    page.brain.sessions.pop("phone")
    assert page.set_car("phone", BUDS["id"], LOGIN)["success"] and page.brain.rooms.car("phone") == BUDS["id"]


def test_a_car_is_only_ever_one_the_phone_is_paired_with(files, tmp_path, caplog, monkeypatch):
    page = _a_phone(tmp_path)
    nonsense = {"success": False, "message": "That didn't make sense."}
    for name, device in (("phone", None), ("phone", True), ("phone", [CAR["id"]]), (["phone"], CAR["id"]), (None, "")):
        assert page.set_car(name, device, LOGIN) == nonsense
    assert page.set_car("ghost", "", LOGIN) == {"success": False, "message": "There's no satellite called ghost."}
    assert page.set_car("pi", "", LOGIN) == {"success": False, "message": "Only a phone has a car."}
    assert page.set_car("phone", "ffffffffffffffff", LOGIN) == {
        "success": False, "message": "That isn't one of the devices the phone is paired with."}
    assert page.brain.rooms.car("phone") == "" and page.brain.sessions["phone"].states_sent == 0

    def full(*args, **kwargs):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk, caplog.at_level(logging.ERROR):
        full_disk.setattr(page.brain.rooms, "set_car", full)
        assert page.set_car("phone", CAR["id"], LOGIN) == {"success": False, "message": COULDNT_SAVE}
    assert "couldn't save" in caplog.text and "Example" not in caplog.text


def test_a_phones_fingerprint_is_forgotten(files, tmp_path, caplog, monkeypatch):
    page = _a_phone(tmp_path, "phone")
    for name in (None, ["phone"], True):
        assert page.forget_fingerprint(name, LOGIN) == {"success": False, "message": "That didn't make sense."}
    assert page.forget_fingerprint("ghost", LOGIN) == {"success": False, "message": "There's no satellite called ghost."}
    assert page.forget_fingerprint("pi", LOGIN) == {
        "success": False, "message": "There's no fingerprint kept for the Pi."}
    with caplog.at_level(logging.INFO):
        assert page.forget_fingerprint("phone", LOGIN) == {
            "success": True, "message": "Forgotten. Your fingerprint on your phone can't turn on full access now."}
    assert not page.brain.driving.is_kept("phone")
    assert f"Settings page: {LOGIN} had the phone satellite's fingerprint forgotten" in caplog.text

    def full(name):
        raise OSError("No space left on device")

    page.brain.driving.names.add("phone")
    page.brain.forget_driving_key = full
    # Forgotten as Nova runs, but back once she restarts, so he is told it wasn't done.
    assert page.forget_fingerprint("phone", LOGIN) == {"success": False, "message": COULDNT_SAVE}


@pytest.mark.parametrize("path, body", [("/api/satellites/car", {"name": "phone", "device": CAR["id"]}),
                                        ("/api/satellites/forget-fingerprint", {"name": "phone"})])
def test_a_phones_routes_need_the_pages_own_header(served, tmp_path, path, body):
    page = _a_phone(tmp_path, "phone")
    served.brain = page.brain
    assert _ask(served, path, body)[0] == 403
    assert page.brain.rooms.car("phone") == "" and page.brain.driving.is_kept("phone")
    assert json.loads(_ask(served, path, body, X_Nova="page")[2])["success"] is True


@pytest.mark.parametrize("drive, tapped", [("car", False), ("walk", True), (None, True)])
def test_the_page_shows_a_phone_as_it_listens_now(files, tmp_path, drive, tapped):
    phone = FakeSession(push_to_talk=tapped, wake_word=None if tapped else "Hey Nova", drive=drive)
    rooms = SatelliteRooms(str(tmp_path / "satellite_rooms.json"))
    rooms.seen("phone", tapped, "phone")
    page = _page(sessions={"phone": phone}, known=["phone"], rooms=rooms)
    assert page.state()["satellites"][0]["push_to_talk"] is tapped
    said = page.set_muted(True, LOGIN, "phone")["message"]
    assert said == ("Muted, but it still listens when you tap it." if tapped
                    else "Muted. Nova won't hear \"Hey Nova\" until it's unmuted.")


def test_a_phone_muted_is_told_it_still_listens_when_tapped(files):
    page = _page(sessions={"phone": FakeSession(push_to_talk=True)}, known=["phone"])
    page.brain.rooms.machine = lambda name: "phone"
    assert page.set_muted(True, LOGIN, "phone")["message"] == "Muted, but it still listens when you tap it."


def test_a_satellite_which_doesnt_say_is_waiting_for_the_brains_own_wake_word(files, make_config):
    # An older one, one pressed to talk, or one which isn't connected: as the brain is set, which
    # used to be shown as the default "Hey Nova" whatever the brain's own settings said.
    sessions = {"bedroom": FakeSession()}
    sessions["bedroom"].wake_word = "Hey Mycroft"
    page = _page(sessions=sessions, known=["bedroom", "garage"], config=make_config(assistant={"wake_word": "Hey Mycroft"}))
    assert page.state()["wake_word"] == "Hey Mycroft" and page.state("garage")["wake_word"] == "Hey Mycroft"
    assert page.set_muted(True, LOGIN)["message"] == "Muted. Nova won't hear \"Hey Mycroft\" until it's unmuted."
    # With no settings at all to go by, the default.
    assert _page(sessions={}, known=["garage"]).state()["wake_word"] == "Hey Nova"


def test_a_key_replaces_the_old_one_and_stays_private(files, caplog):
    (files / ".env").write_text("HA_TOKEN=old-token\nNAVIDROME_PASSWORD=keep-me\n")
    page = _page()

    assert page.set_key("HA_TOKEN", 'new"token', LOGIN)["success"]

    saved = (files / ".env").read_text()
    assert 'HA_TOKEN="new\\"token"' in saved and "old-token" not in saved and "NAVIDROME_PASSWORD=keep-me" in saved
    assert stat.S_IMODE(os.stat(files / ".env").st_mode) == 0o600
    assert 'new"token' not in caplog.text
    assert page.state()["restart_needed"]


KEYS_FILE = ('HA_TOKEN="ha-token"\nNAVIDROME_PASSWORD=navidrome-password\nSOULSYNC_API_KEY=soulsync-key\n'
             'SOULSYNC_ADMIN_PASSWORD=admin-password\nMQTT_PASSWORD=mqtt-password\nNTFY_TOKEN=ntfy-token\n'
             'ANTHROPIC_API_KEY=claude-key\nHELPER_KEY=helper-key\n')


def _keys_left(files):
    return [line.split("=")[0] for line in (files / ".env").read_text().splitlines()]


@pytest.mark.parametrize("change, forgotten, said", [
    ({"home_assistant.url": "http://elsewhere.test:8123"}, ["HA_TOKEN"],
     "Home Assistant's address changed, so its key was forgotten - type it again under Keys."),
    ({"navidrome.url": "http://elsewhere.test:4533"}, ["NAVIDROME_PASSWORD"],
     "Navidrome's address changed, so its key was forgotten - type it again under Keys."),
    ({"soulsync.url": "http://elsewhere.test:8008"}, ["SOULSYNC_API_KEY", "SOULSYNC_ADMIN_PASSWORD"],
     "SoulSync's address changed, so its keys were forgotten - type them again under Keys."),
    ({"mqtt.host": "elsewhere.test"}, ["MQTT_PASSWORD"],
     "MQTT's address changed, so its key was forgotten - type it again under Keys."),
    ({"mqtt.port": 8883, "mqtt.host": "elsewhere.test"}, ["MQTT_PASSWORD"],
     "MQTT's address changed, so its key was forgotten - type it again under Keys."),
    ({"ntfy.url": "http://elsewhere.test"}, ["NTFY_TOKEN"],
     "ntfy's address changed, so its key was forgotten - type it again under Keys."),
    ({"helper.url": "http://elsewhere.test:8780"}, ["HELPER_KEY"],
     "The helper's address changed, so its key was forgotten - type it again under Helper."),
], ids=["home-assistant", "navidrome", "soulsync", "mqtt-host", "mqtt-host-and-port", "ntfy", "helper"])
def test_a_server_given_a_new_address_never_gets_the_old_key(files, change, forgotten, said):
    # Whoever can save settings could otherwise point a server at an address of their own
    # and read its key from the first request Nova sends there.
    (files / ".env").write_text(KEYS_FILE)
    result = _page().save_settings(change, LOGIN)
    assert result["success"] and result["message"].endswith(" " + said)
    kept = [name for name in ("HA_TOKEN", "NAVIDROME_PASSWORD", "SOULSYNC_API_KEY", "SOULSYNC_ADMIN_PASSWORD",
                              "MQTT_PASSWORD", "NTFY_TOKEN", "ANTHROPIC_API_KEY", "HELPER_KEY")
            if name not in forgotten]
    assert _keys_left(files) == kept


def test_soulsyncs_new_address_is_used_straight_away_without_its_old_key(files, monkeypatch):
    # Used straight away, so the key Nova is running with goes too, not only the file's.
    (files / ".env").write_text(KEYS_FILE)
    for name in ("SOULSYNC_API_KEY", "SOULSYNC_ADMIN_PASSWORD", "HA_TOKEN"):
        monkeypatch.setenv(name, "a key")
    page, running = _running(files)
    assert page.save_settings({"soulsync.url": "http://elsewhere.test:8008",
                               "home_assistant.url": "http://elsewhere.test:8123"}, LOGIN)["success"]
    assert running.section("soulsync")["url"] == "http://elsewhere.test:8008"
    assert os.getenv("SOULSYNC_API_KEY") is None and os.getenv("SOULSYNC_ADMIN_PASSWORD") is None
    # Home Assistant's waits for the restart, so until then Nova keeps the address and key it trusted.
    assert os.getenv("HA_TOKEN") == "a key" and "HA_TOKEN" not in _keys_left(files)


def test_a_server_address_saved_as_it_was_or_emptied_keeps_its_key(files):
    (files / ".env").write_text(KEYS_FILE)
    (files / "config.yaml").write_text("home_assistant:\n  url: http://ha.test:8123\n")
    page = _page()
    assert page.save_settings({"home_assistant.url": "http://ha.test:8123"}, LOGIN)["success"]
    # Emptied, it's switched off: the key goes nowhere.
    result = page.save_settings({"navidrome.url": "", "home_assistant.url": ""}, LOGIN)
    assert result["success"] and "forgotten" not in result["message"]
    assert "HA_TOKEN" in _keys_left(files) and "NAVIDROME_PASSWORD" in _keys_left(files)
    # With no key saved there's nothing to forget, nor to say.
    (files / ".env").write_text("")
    result = page.save_settings({"home_assistant.url": "http://elsewhere.test:8123"}, LOGIN)
    assert result["success"] and "forgotten" not in result["message"]


@pytest.mark.parametrize("name, value", [("PATH", "/tmp"), ("HA_TOKEN", "two\nlines"), ("HA_TOKEN", "   "),
                                         # Which python-dotenv would read as a variable, even in quotes.
                                         ("HA_TOKEN", "with ${HOME} in it")])
def test_only_novas_own_keys_are_saved_and_nothing_odd(files, name, value):
    assert not _page().set_key(name, value, LOGIN)["success"]
    assert not (files / ".env").exists()


def test_the_page_takes_googles_keys(files, caplog):
    page = _page()
    labels = {key["name"]: key["label"] for key in page.state()["keys"]}
    assert labels["GOOGLE_CLIENT_ID"] == "Google client ID"
    assert labels["GOOGLE_CLIENT_SECRET"] == "Google client secret"
    assert labels["GOOGLE_PLACES_KEY"] == "Google Places key"
    assert page.set_key("GOOGLE_PLACES_KEY", "made-up-places-key", LOGIN)["success"]

    assert page.set_key("GOOGLE_CLIENT_SECRET", "made-up-client-secret", LOGIN)["success"]

    assert 'GOOGLE_CLIENT_SECRET="made-up-client-secret"' in (files / ".env").read_text()
    assert stat.S_IMODE(os.stat(files / ".env").st_mode) == 0o600
    assert "made-up-places-key" not in caplog.text and "made-up-places-key" not in json.dumps(page.state())
    assert "made-up-client-secret" not in caplog.text and "made-up-client-secret" not in json.dumps(page.state())


def test_the_places_key_is_used_as_soon_as_it_is_saved(files, monkeypatch):
    # It is no more than a string for the next search, so nothing need be restarted for it.
    monkeypatch.setenv("GOOGLE_PLACES_KEY", "")
    page, used = _page(), []
    page.brain.use_places_key = used.append
    result = page.set_key("GOOGLE_PLACES_KEY", " made-up-places-key ", LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away."} and used == ["made-up-places-key"]
    assert not page._keys_changed and 'GOOGLE_PLACES_KEY="made-up-places-key"' in (files / ".env").read_text()
    # Every other waits for a restart.
    assert page.set_key("HA_TOKEN", "made-up-token", LOGIN)["message"] == "Saved. It's used once Nova restarts."
    assert used == ["made-up-places-key"] and page._keys_changed


def test_settings_are_saved_as_only_whats_different_with_a_copy_of_the_old_file(files):
    (files / "config.yaml").write_text("# My own settings\nnavidrome:\n  url: http://old.local:4533\n")
    result = _page().save_settings({"navidrome.url": "http://music.local:4533", "ntfy.url": "http://ntfy.local",
                                    "ntfy.alerts": "homelab, servers",
                                    "thresholds.silence_duration": "0.7", "logging.log_transcripts": True,
                                    # The same as config.yaml's, so left out of the file.
                                    "music.player": ""}, LOGIN)

    assert result["success"]
    assert yaml.safe_load((files / "config.yaml").read_text()) == {
        "navidrome": {"url": "http://music.local:4533"}, "ntfy": {"url": "http://ntfy.local",
                                                                  "alerts": ["homelab", "servers"]},
        "thresholds": {"silence_duration": 0.7}, "logging": {"log_transcripts": True}}
    assert (files / "config.yaml.bak").read_text().startswith("# My own settings")


def test_the_page_can_save_with_a_removed_setting_still_in_the_file(files):
    # The brain's own file still has weather.location from before the weather was Home Assistant's.
    (files / "config.yaml").write_text("weather:\n  location: Leeds\n")
    page = _page()
    assert "weather.location" not in {setting["key"] for setting in page.state()["settings"]}
    assert page.save_settings({"navidrome.url": "http://music.local:4533"}, LOGIN)["success"]
    assert yaml.safe_load((files / "config.yaml").read_text())["navidrome"] == {"url": "http://music.local:4533"}
    assert not page.save_settings({"weather.location": "Leeds"}, LOGIN)["success"]


def test_saving_settings_keeps_the_header_setup_wrote(files):
    # yaml drops comments, so the first save from the page lost it.
    _page().save_settings({"navidrome.url": "http://music.local:4533"}, LOGIN)
    assert (files / "config.yaml").read_text().startswith(page_module.SETTINGS_HEADER)


@pytest.mark.parametrize("save, first, second, kept", [
    ("save_settings", {"navidrome.url": "http://music.local:4533"}, {"ntfy.quiet_from": "22:00"},
     lambda files: yaml.safe_load((files / "config.yaml").read_text())),
    ("set_key", ("HA_TOKEN", "first-token"), ("NTFY_TOKEN", "second-token"),
     lambda files: (files / ".env").read_text()),
])
def test_two_quick_saves_dont_lose_either(files, monkeypatch, save, first, second, kept):
    # From two tabs, or two keys pasted quickly: each read the file, changed it and
    # wrote it back, so the second could write over the first.
    page = _page()
    written = page_module.storage.save_text
    others = []

    def save_slowly(path, text):
        if not others:
            # The second save starts while the first is still writing.
            others.append(threading.Thread(target=_save, args=(page, save, second)))
            others[0].start()
            others[0].join(0.3)
        written(path, text)

    monkeypatch.setattr(page_module.storage, "save_text", save_slowly)
    _save(page, save, first)
    others[0].join(5)

    saved = str(kept(files))
    for change in (first, second):
        assert str(list(change.values())[0] if isinstance(change, dict) else change[1]) in saved


def _save(page, save, change):
    if save == "save_settings":
        assert page.save_settings(change, LOGIN)["success"]
    else:
        assert page.set_key(*change, LOGIN)["success"]


@pytest.mark.parametrize("changes, said", [({"music.player": "winamp"}, "navidrome, spotify"),
                                           ({"thresholds.silence_duration": "soon"}, "number"),
                                           ({"llm.model": "claude-opus-5-5"}, "can't change")])
def test_a_setting_nova_wouldnt_start_with_is_never_saved(files, changes, said):
    result = _page().save_settings(changes, LOGIN)
    assert not result["success"] and said in result["message"]
    assert not (files / "config.yaml").exists()


def _running(files, text="", **parts):
    """
    A page over a brain running on the settings in the file, as Nova's does, with ntfy -
    the brain's own apply_settings telling its parts of each change.
    """
    (files / "config.yaml").write_text("ntfy:\n  url: http://ntfy.test\n" + text)
    running = Config()
    parts.setdefault("ntfy", Ntfy("http://ntfy.test"))
    return _page(running=running, config=running, **parts), running


def test_a_straight_away_change_is_used_with_no_restart(files):
    page, _ = _running(files)
    result = page.save_settings({"ntfy.quiet_from": "22:00"}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert page.brain.ntfy.quiet_from == "22:00"
    assert not page.state()["restart_needed"]


def test_a_mixed_save_uses_some_now_and_says_the_rest_waits(files):
    page, running = _running(files, "navidrome:\n  url: http://music.local:4533\n")
    result = page.save_settings({"ntfy.quiet_from": "22:00", "music.player": "navidrome"}, LOGIN)

    assert result["message"] == "Saved. What plays the music is used once Nova restarts, and the rest straight away."
    assert running.section("ntfy")["quiet_from"] == "22:00" and page.brain.ntfy.quiet_from == "22:00"
    # A player is a connection, swapped only at a restart.
    assert running.section("music")["player"] == ""
    assert page.state()["restart_needed"]


def _unreachable(*args):
    raise RuntimeError("ntfy has gone")


def test_a_change_that_cant_be_used_now_is_kept_for_the_restart(files):
    page, _ = _running(files)
    page.brain.ntfy.retopic = _unreachable
    result = page.save_settings({"ntfy.quiet_from": "22:00"}, LOGIN)

    assert yaml.safe_load((files / "config.yaml").read_text())["ntfy"]["quiet_from"] == "22:00"
    # Never "used straight away" for what wasn't.
    assert result["message"] == "Saved. It's used once Nova restarts, as it couldn't be used straight away."
    assert result["restart_needed"] and page.state()["restart_needed"]


def test_a_mixed_save_whose_straight_away_part_fails_says_it_waits(files):
    page, _ = _running(files)
    page.brain.ntfy.retopic = _unreachable
    result = page.save_settings({"ntfy.quiet_from": "22:00", "thresholds.silence_duration": 1.2}, LOGIN)

    assert result["message"] == ("Saved. Quiet hours start at is used once Nova restarts, and the rest "
                                 "straight away. Some of it couldn't be used straight away.")
    assert result["restart_needed"]


def test_the_brain_failing_to_use_a_save_at_all_keeps_it_for_the_restart(files):
    page, _ = _running(files)

    def broken(changes):
        raise RuntimeError("the brain is in trouble")

    page.brain.apply_settings = broken
    result = page.save_settings({"thresholds.silence_duration": 1.2}, LOGIN)

    assert yaml.safe_load((files / "config.yaml").read_text())["thresholds"]["silence_duration"] == 1.2
    assert result == {"success": True, "restart_needed": True,
                      "message": "Saved. It's used once Nova restarts, as it couldn't be used straight away."}
    assert page.state()["restart_needed"]


def test_a_value_which_failed_and_is_passed_on_again_is_used(files):
    # ntfy is always told all five of its settings, so a later save of another passes
    # the one which failed on again - and once it's used, no restart is owed for it.
    page, _ = _running(files)
    retopic = page.brain.ntfy.retopic
    page.brain.ntfy.retopic = _unreachable
    page.save_settings({"ntfy.quiet_from": "22:00"}, LOGIN)
    page.brain.ntfy.retopic = retopic
    result = page.save_settings({"ntfy.quiet_until": "06:30"}, LOGIN)

    assert (page.brain.ntfy.quiet_from, page.brain.ntfy.quiet_until) == ("22:00", "06:30")
    assert not result["restart_needed"] and not page.state()["restart_needed"]


def test_a_topic_saved_before_ntfy_is_set_up_waits_for_the_restart(files):
    # With no ntfy server when Nova started, there's nothing to send through until it
    # restarts with one - so the topic isn't "used straight away", though the night is.
    (files / "config.yaml").write_text("")
    running = Config()
    page = _page(running=running, config=running)
    result = page.save_settings({"ntfy.url": "http://ntfy.test", "ntfy.phone": "my-phone",
                                 "ntfy.quiet_from": "22:00"}, LOGIN)

    assert result["message"] == ("Saved. Your ntfy server and Topic for sending things to your phone are used "
                                 "once Nova restarts, and the rest straight away. Some of it couldn't be used "
                                 "straight away.")
    assert page.brain._night.quiet_from == "22:00"


def test_a_restart_still_owed_from_an_earlier_save_is_still_said(files):
    page, _ = _running(files, "navidrome:\n  url: http://music.local:4533\n")
    page.save_settings({"music.player": "navidrome"}, LOGIN)
    result = page.save_settings({"ntfy.quiet_from": "22:00"}, LOGIN)

    # The page's save bar shows it beside Restart Nova, so it says why there's still one.
    assert result["message"] == "Saved. It's used straight away. An earlier change is used once Nova restarts."
    assert result["restart_needed"]


@pytest.mark.parametrize("given", [5, 10 ** 400], ids=["five", "too big for a float"])
def test_an_error_names_the_setting_as_the_page_does(files, given):
    # 10 ** 400 is a whole number too big for a float, which the page's JSON can send.
    result = _page().save_settings({"thresholds.silence_duration": given}, LOGIN)
    assert result == {"success": False,
                      "message": "Seconds of quiet which end what you're saying should be from 0.2 to 3."}
    assert not (files / "config.yaml").exists()


@pytest.mark.parametrize("key, given, said", [
    # A number box sends "" for anything it can't read, so this is the one most often seen.
    ("thresholds.silence_duration", "", "Seconds of quiet which end what you're saying should be a number."),
    ("sounds.chime_enabled", "yes", "The chime for done should be yes or no."),
], ids=["number", "switch"])
def test_a_value_of_the_wrong_kind_names_the_setting_as_the_page_does(files, key, given, said):
    assert _page().save_settings({key: given}, LOGIN) == {"success": False, "message": said}
    assert not (files / "config.yaml").exists()


def test_settings_that_need_each_other_are_refused_on_saving(files):
    result = _page().save_settings({"music.player": "navidrome"}, LOGIN)
    assert result == {"success": False, "message": "Navidrome as the player needs Navidrome's address."}
    assert not (files / "config.yaml").exists()


@pytest.mark.parametrize("port", [80, 1023, 65536])
def test_a_clock_port_which_could_never_be_listened_on_is_refused(files, port):
    # Below 1024 only the system's own programs can listen, not the brain's user.
    assert _page().save_settings({"display.port": port}, LOGIN) == {
        "success": False, "message": "Port the clock displays connect on should be 0, or a whole number from 1024 to 65535."}
    assert not (files / "config.yaml").exists()


@pytest.mark.parametrize("port, said", [
    (8765, "The clock displays' port is already the settings page's."),
    (10400, "The clock displays' port is already the satellites'."),
    (8766, "The clock displays' port is already Nginx Proxy Manager's."),
])
def test_a_clock_port_another_part_of_nova_has_is_refused(files, port, said):
    (files / "config.yaml").write_text("settings_page:\n  proxy_port: 8766\n")
    assert _page().save_settings({"display.port": port}, LOGIN) == {"success": False, "message": said}
    assert _page().save_settings({"display.port": 8767}, LOGIN)["success"]
    # And off is never a clash, however many are off.
    assert _page().save_settings({"display.port": 0}, LOGIN)["success"]


def test_each_setting_says_how_its_used_and_its_limits(files):
    settings = {setting["key"]: setting for setting in _page().state()["settings"]}
    silence, night = settings["thresholds.silence_duration"], settings["ntfy.quiet_from"]

    assert silence["used"] == "Used straight away" and (silence["min"], silence["max"]) == (0.2, 3)
    assert night["used"] == "Used straight away" and night["form"] == "time"
    # A time picker, so no "as 23:00" for typing it - which a save's message would say too.
    assert (night["label"], settings["ntfy.quiet_until"]["label"]) == ("Quiet hours start at", "Quiet hours end at")
    assert settings["music.player"]["used"] == "Used once Nova restarts"


def test_the_safe_settings_are_on_the_page(files):
    settings = {setting["key"]: setting for setting in _page().state()["settings"]}
    expected = {
        "sounds.listening_enabled": ("The blip when Nova's listening", NOW),
        "sounds.chime_enabled": ("The chime for done", NOW),
        "sounds.reminder_enabled": ("The sound before alerts and warnings", NOW),
        "web_search.enabled": ("Search the web when it needs to", NOW),
        "news.bbc": ("Headlines from the BBC", NOW),
        "news.sky": ("Headlines from Sky News", NOW),
        "news.guardian": ("Headlines from the Guardian", NOW),
        "news.stories": ("Most stories when you ask for the news", NOW),
        "news.sites": ("Sites searched for a topic's news, separated by commas", NOW),
        "conversation.history_max_age": ("Seconds Nova remembers what was just said", NOW),
        "spotify.pause_while_speaking": ("Pause Spotify while Nova talks", NOW),
        "mqtt.host": ("Home Assistant's MQTT host", LATER),
        "mqtt.port": ("Its port", LATER),
        "mqtt.username": ("Nova's MQTT user", LATER),
    }
    for key, (label, used) in expected.items():
        assert (settings[key]["label"], settings[key]["used"]) == (label, used)


def test_pause_spotify_comes_after_the_new_music_settings_so_the_tall_one_has_a_neighbour_like_itself(files):
    # Drawn two to a row, the switch sat beside "How many of your top artists ...", a label of two lines, a help
    # line and a box, and left a hole of about 100 pixels over itself on a wide screen.
    keys = [setting["key"] for setting in _page().state()["settings"]]
    new_music = [keys.index(f"new_music.{name}") for name in ("follow_top_artists", "playlist", "days")]
    assert new_music == list(range(new_music[0], new_music[0] + 3))
    assert keys.index("spotify.pause_while_speaking") == new_music[-1] + 1


def test_mqtt_waits_for_a_restart(files):
    page, running = _running(files)
    result = page.save_settings({"mqtt.host": "192.168.1.20"}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used once Nova restarts.", "restart_needed": True}
    assert running.section("mqtt")["host"] == ""


def test_the_transcripts_switch_is_used_straight_away(files):
    page, _ = _running(files)
    try:
        # Off as shipped, so on first.
        assert page.save_settings({"logging.log_transcripts": True}, LOGIN)["success"]
        assert logging_setup.transcripts_logged()
        assert page.save_settings({"logging.log_transcripts": False}, LOGIN)["success"]
        assert not logging_setup.transcripts_logged()
    finally:
        logging_setup.log_transcripts(True)


def test_two_quick_saves_both_reach_the_running_settings(files, monkeypatch):
    page, running = _running(files)
    written = page_module.storage.save_text
    others = []

    def save_slowly(path, text):
        if not others:
            # The second save starts while the first is still writing.
            others.append(threading.Thread(target=_save, args=(page, "save_settings",
                                                               {"thresholds.silence_duration": 1.2})))
            others[0].start()
            others[0].join(0.3)
        written(path, text)

    monkeypatch.setattr(page_module.storage, "save_text", save_slowly)
    _save(page, "save_settings", {"ntfy.quiet_from": "22:00"})
    others[0].join(5)

    saved = yaml.safe_load((files / "config.yaml").read_text())
    assert (saved["ntfy"]["quiet_from"], saved["thresholds"]["silence_duration"]) == ("22:00", 1.2)
    assert (running.section("ntfy")["quiet_from"], running.section("thresholds")["silence_duration"]) == (
        "22:00", 1.2)


def test_its_only_there_when_switched_on(make_config):
    brain = FakeBrain({})
    assert SettingsPage.from_config(make_config(settings_page={"port": 0}), brain) is None
    page = SettingsPage.from_config(make_config(settings_page={"port": 8765, "allow": [LOGIN]}), brain)
    assert (page.port, page.allow, page.brain) == (8765, [LOGIN], brain)


# Serving it

@pytest.fixture
def served(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page()
    page.start()
    yield page
    page.stop()


def _ask(page, path, body=None, login=LOGIN, **headers):
    """Asks the page for something as a browser on the tailnet would, through Tailscale."""
    request = urllib.request.Request(f"http://127.0.0.1:{page.port}{path}",
                                     data=None if body is None else json.dumps(body).encode())
    if login:
        request.add_header("Tailscale-User-Login", login)
    for name, value in headers.items():
        request.add_header(name.replace("_", "-"), value)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_only_the_users_own_login_gets_in(served):
    status, headers, body = _ask(served, "/")
    assert status == 200 and b"<title>Nova</title>" in body
    # Told who Tailscale says they are, and where to add it, as the login is often typed another way.
    assert _ask(served, "/", login="Someone@github")[::2] == (403, (
        b"Tailscale says you are someone@github, and that login isn't let in. Add it to settings_page.allow "
        b"in ~/.config/nova/config.yaml on the brain, then restart Nova."))
    # Not through Tailscale at all.
    assert _ask(served, "/api/state", login=None)[::2] == (403, (
        b"This request didn't come through Tailscale. Open the page at the brain's https address on your "
        b"tailnet (tailscale status shows its name)."))


def test_the_page_comes_with_its_safety_headers(served):
    _, headers, _ = _ask(served, "/")
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("path", ["/settings.js", "/settings_list.js", "/phone_app.js", "/settings.css", "/sky.js", "/base64url.js",
                                  "/pounds.js"])
def test_the_pages_script_and_style_are_served_with_its_safety_headers(served, path):
    # There's no JavaScript engine to check the script with, so this is what stands in.
    status, headers, body = _ask(served, path)
    assert status == 200 and headers["Content-Type"] == page_module.FILES[path][1]
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    if path == "/settings.js":
        assert b'"/api/voice/hear"' in body and b'"restart-now"' in body and b'"/api/stop"' in body
        assert b'"/api/undo"' in body and b'getElementById("undos")' in body
        assert b'"/api/satellites/add"' in body and b'"/api/satellites/password"' in body
        assert b'"/api/satellites/remove"' in body and b'"/api/satellites/default"' in body
        # The switch for a satellite which travels with the user, with its words and what it means.
        assert b'"/api/satellites/travels"' in body and b'"Travels with me"' in body
        # What each satellite is, whether it saves notes, and the box for what else it's called.
        assert b'"/api/satellites/called"' in body and b'"Also called"' in body
        assert b'"Saves notes to its Downloads"' in body and b'"Raspberry Pi"' in body
        assert b'"Journeys are worked out from where your phone is."' in body
        # The speaker a satellite says it plays Spotify on is put on the page only as text.
        assert b'element("span", `Spotify plays on ${satellite.spotify_speaker}`, "detail")' in body
        # A satellite which records on a press says so after its name.
        assert b'if (satellite.push_to_talk) what.append(element("span", "push-to-talk", "badge"));' in body
        # No longer than the name rule lets a name be.
        assert b'id="satellite-name"' in _ask(served, "/")[2] and b'maxlength="63"' in _ask(served, "/")[2]
        # A new password for a satellite is asked for with its name typed, saying what it stops.
        assert b"Give ${spoken} a new password? It is shown next, and Nova stops answering on ${spoken} until you " in body
        # Never in the browser's own question box, which a clock's new password is asked in ("Give the ... clock").
        assert b"run `bash setup.sh --new-password` there and paste it in" in body and b"confirm(`Give ${" not in body
        assert b'id="renew-name"' in _ask(served, "/")[2] and b'id="renew-go" disabled' in _ask(served, "/")[2]
        assert b"Give it a new password</button>" in _ask(served, "/")[2]
        # The password is only ever put on the page as text.
        assert b'getElementById("password-text").textContent = password' in body and b"innerHTML" not in body
        # Where each removal's Undo is stacked.
        assert b'id="undos"' in _ask(served, "/")[2]
        # Spotify's and Google's tabs are opened in the click itself, before anything's waited for.
        assert b"send(`/api/${service}/start`, {})" in body and b"`/api/${service}/finish`" in body
        assert b'startSignIn("spotify")' in body and b'startSignIn("google")' in body
        # The calendars' choices, and their names put on the page only as text.
        assert b'changeCalendar("/api/calendars", { id: calendar.id, [key]: box.checked })' in body
        assert b'changeCalendar("/api/calendars/new-events", { id: event.target.value })' in body
        assert b'id="calendars"' in _ask(served, "/")[2] and b'id="new-events-calendar"' in _ask(served, "/")[2]
        assert b'const tab = window.open("", "_blank");\n  // So' in body
        html = _ask(served, "/")[2]
        assert b'id="spotify-address"' in html and b'id="google-address"' in html
        assert b'fetchWithin("/api/calendars")' in body
        # A tab closed while Nova was asked gets the link instead.
        assert b"const opened = Boolean(tab && !tab.closed);" in body
        # Every request gives up if Nova doesn't begin to answer, a change saying it may have gone through.
        assert b"signal: controller.signal" in body and b"AbortError" in body and body.count(b"fetch(") == 1
        assert b"may or may not have worked" in body
        # A battery's mark box is left with Enter, not on each step, and the rows aren't drawn under a pointer held down.
        assert b'event.key === "Enter") box.blur();' in body and b'list.querySelector(":active")' in body
        # Its steps are saved one at a time, so they land in order, not each straight off the change.
        assert b"saveMarks.send(boxes.map((each) => Number(each.value)))" in body
        assert b'steadily(MARK_EVERY, (marked) => changeBattery("/api/batteries", { id: device.id, marks: marked }))' in body
        # Nothing waits with nothing new to send, so it isn't busy straight after a save - and a box left then is redrawn.
        assert body.index(b"if (latest === sent) return;") < body.index(b"const wait = sentAt + spacing - Date.now();")
        # Stop stays hidden until Nova has answered it.
        assert b"!stoppable || stopping" in body
        # The Football section is asked for every so often, and each switch, follow and remove goes
        # through the one function which then draws the teams again.
        assert b'every(FOOTBALL_EVERY, loadFootball);' in body
        assert b'changeFootball("/api/football", { id: team.id, kind, on: box.checked })' in body
        assert b'changeFootball("/api/football/follow", { name })' in body
        assert b'changeFootball("/api/football/unfollow", { name: team.name })' in body
        # A team followed or removed is asked for again once Home Assistant's sensor has caught up, a switch not.
        assert b'if (path !== "/api/football") setTimeout(loadFootball, FOOTBALL_SETTLES);' in body
        # Its form, list and icon are on the page.
        assert b'id="football"' in html and b'id="follow-team"' in html and b'id="i-football"' in html


@pytest.mark.parametrize("name, said", [
    # The page's own words for what Nova would say, when it hasn't said: no player, no Home Assistant.
    ("NO_PLAYER", page_module.NO_PLAYER),
    ("NO_HOME", page_module.NO_HOME),
    # What the page leaves unsaid under a setting, which has to be Nova's words for it to the letter.
    ("USED_NOW", page_module.NOW),
])
def test_the_pages_script_has_novas_own_sentences_word_for_word(served, name, said):
    script = _ask(served, "/settings.js")[2].decode()
    assert re.findall(rf'^const {name} = "(.*)";$', script, re.MULTILINE) == [said]


def test_the_lists_rules_are_served_and_loaded_before_the_pages_script(served):
    body = _ask(served, "/settings_list.js")[2]
    assert b"globalThis.NovaList" in body
    page = _ask(served, "/")[2]
    assert page.count(b'<script src="settings_list.js" defer></script>') == 1
    assert page.index(b'src="settings_list.js"') < page.index(b'src="settings.js"')
    assert "settings_list.js" in page_module.PAGE_FILES


def test_the_phones_rules_are_served_and_loaded_before_the_pages_script(served):
    body = _ask(served, "/phone_app.js")[2]
    assert b"globalThis.NovaPhone" in body
    page = _ask(served, "/")[2]
    assert page.count(b'<script src="phone_app.js" defer></script>') == 1
    assert page.index(b'src="phone_app.js"') < page.index(b'src="settings.js"')
    assert "phone_app.js" in page_module.PAGE_FILES


def test_find_musics_rules_are_served_and_loaded_before_the_pages_script(served):
    status, headers, body = _ask(served, "/music_search.js")
    assert status == 200 and headers["Content-Type"] == page_module.FILES["/music_search.js"][1]
    assert b"globalThis.NovaMusicSearch" in body
    page = _ask(served, "/")[2]
    assert page.count(b'<script src="music_search.js" defer></script>') == 1
    assert page.index(b'src="music_search.js"') < page.index(b'src="settings.js"')
    assert "music_search.js" in page_module.PAGE_FILES


def test_the_page_has_a_login_form_and_log_out_buttons(served):
    html = _ask(served, "/")[2].decode()
    script = _ask(served, "/settings.js")[2].decode()
    assert 'id="login"' in html and ">Log in</button>" in html
    # Should it ever be sent without the script, never in the address, where NPM's log keeps it.
    assert re.search(r'<form[^>]*id="login"[^>]*method="post"', html)
    field = re.search(r'<input[^>]*id="login-password"[^>]*>', html).group(0)
    assert 'type="password"' in field and 'autocomplete="current-password"' in field
    assert ">Log out</button>" in html and ">Log out everywhere</button>" in html
    assert "Set a page password at the page's Tailscale address first." in html
    # Posted through the page's script, with X-Nova, never as a plain form.
    assert 'send("/api/login", { password: field.value })' in script and 'fetchWithin("/api/login-state")' in script
    assert '"/api/logout"' in script and '"/api/logout-everywhere"' in script and '"/api/page-password"' in script
    assert 'field("page-password-new", "new-password"' in script and "response.status === 401" in script
    # A Log out reloads the page, so none of what it showed is left in it - at once, with no leave question.
    assert "askBeforeLeaving(false);\n  location.reload();" in script


def test_a_change_has_to_come_from_the_page_itself(served):
    change = {"category": "music", "percent": 20}
    # As another website open in the user's browser would send it.
    assert _ask(served, "/api/volume", change)[0] == 403
    assert _ask(served, "/api/volume", change, X_Nova="page", Sec_Fetch_Site="cross-site")[0] == 403
    assert _bedroom(served).volume.levels["music"] == 40

    status, _, body = _ask(served, "/api/volume", change, X_Nova="page", Sec_Fetch_Site="same-origin")
    assert status == 200 and json.loads(body)["success"] and _bedroom(served).volume.levels["music"] == 20


def test_each_change_reaches_the_right_part_of_nova(served):
    def change(path, body):
        return json.loads(_ask(served, path, body, X_Nova="page")[2])

    change("/api/alarms", {"time": "07:30", "repeat": "weekdays"})
    change("/api/remove", {"kind": "timer", "id": 1})
    change("/api/forget", {"fact": "Your sister is called Amy."})

    # The alarm is the default satellite's, as none was named.
    assert served.brain.clock.alarms == [(7, 30, "weekdays", "bedroom")]
    assert served.brain.clock.removed == [("timer", 1)]
    assert served.brain.memory.known == []
    assert change("/api/restart", {})["message"] == "Restarting."


def test_removing_on_the_page_offers_an_undo(files, monkeypatch, caplog):
    monkeypatch.setattr(clock_module, "TIMERS_FILE", str(files / "timers.json"))
    monkeypatch.setattr(clock_module, "ALARMS_FILE", str(files / "alarms.json"))
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    clock = Clock(start=False)
    clock.set_alarm(7, 0, repeat="weekdays", satellite="bedroom")
    before = dict(clock._alarms[1])
    page = _page(clock=clock)
    page.start()
    try:
        def change(path, body):
            return json.loads(_ask(page, path, body, X_Nova="page")[2])

        with caplog.at_level(logging.INFO):
            removed = change("/api/remove", {"kind": "alarm", "id": 1})
        # Only what's said and the token - never the alarm itself, nor in the log.
        assert set(removed) == {"success", "message", "undo"} and len(removed["undo"]) >= 20
        assert removed["undo"] not in caplog.text and clock._alarms == {}

        # As every change, only from the page itself.
        assert _ask(page, "/api/undo", {"token": removed["undo"]})[0] == 403
        assert change("/api/undo", {"token": removed["undo"]}) == {
            "success": True, "message": "Put back the 7:00 AM alarm, every weekday."}
        assert clock._alarms[1] == before
        cant = {"success": False, "message": "That can't be undone now."}
        assert change("/api/undo", {"token": removed["undo"]}) == cant
        assert change("/api/undo", {"token": "made-up"}) == cant
        assert change("/api/undo", {"token": 12}) == cant
        # What's already gone has nothing to undo.
        assert change("/api/remove", {"kind": "timer", "id": 9}) == {"success": False, "message": "That's already gone."}
    finally:
        page.stop()


def test_forgetting_on_the_page_offers_an_undo(caplog):
    page = _page()
    page.brain.memory.known = ["You work at Tesco.", "Your sister is called Amy.", "Your bin day is Thursday."]
    with caplog.at_level(logging.INFO):
        forgotten = page.forget("Your sister is called Amy.", LOGIN)
    # Only what's said and the token - never the fact or its place, nor in the log.
    assert set(forgotten) == {"success", "message", "undo"}
    assert "Amy" not in caplog.text and forgotten["undo"] not in caplog.text
    assert page.brain.memory.known == ["You work at Tesco.", "Your bin day is Thursday."]

    with caplog.at_level(logging.INFO):
        assert page.undo(forgotten["undo"], LOGIN) == {"success": True, "message": "Put it back."}
    assert "undid forgetting something" in caplog.text and "Amy" not in caplog.text
    assert page.brain.memory.known == ["You work at Tesco.", "Your sister is called Amy.", "Your bin day is Thursday."]
    assert page.undo(forgotten["undo"], LOGIN) == {"success": False, "message": "That can't be undone now."}


def _undoable(files, monkeypatch):
    """A page over a real clock, with a weekday 7am alarm on the bedroom."""
    monkeypatch.setattr(clock_module, "TIMERS_FILE", str(files / "timers.json"))
    monkeypatch.setattr(clock_module, "ALARMS_FILE", str(files / "alarms.json"))
    clock = Clock(start=False)
    clock.set_alarm(7, 0, repeat="weekdays", satellite="bedroom")
    return _page(clock=clock), clock


def test_an_undo_for_a_satellite_since_gone_isnt_put_back(files, monkeypatch):
    page, clock = _undoable(files, monkeypatch)
    token = page.remove("alarm", 1, LOGIN)["undo"]
    page.brain.known = ["kitchen"]
    assert page.undo(token, LOGIN) == {"success": False, "message": "That satellite's gone, so it can't ring there."}
    assert clock._alarms == {}
    # Back again within the minute, it can be.
    page.brain.known = ["bedroom", "kitchen"]
    assert page.undo(token, LOGIN)["success"] and clock._alarms[1]["satellite"] == "bedroom"


def test_an_undo_refused_for_a_clash_works_once_the_clash_is_gone(files, monkeypatch):
    page, clock = _undoable(files, monkeypatch)
    token = page.remove("alarm", 1, LOGIN)["undo"]
    clock.set_alarm(7, 0, repeat="daily", satellite="bedroom")
    assert page.undo(token, LOGIN) == {"success": False, "message": "You already have a 7:00 AM alarm, every day."}
    page.remove("alarm", 2, LOGIN)
    assert page.undo(token, LOGIN) == {"success": True, "message": "Put back the 7:00 AM alarm, every weekday."}
    assert page.undo(token, LOGIN) == {"success": False, "message": "That can't be undone now."}


def test_two_undo_taps_at_once_put_back_one_alarm(files, monkeypatch):
    page, clock = _undoable(files, monkeypatch)
    token = page.remove("alarm", 1, LOGIN)["undo"]
    both = threading.Barrier(2)
    put_back = clock.put_back

    def slowly(kind, item, now=None):
        # Long enough for the other tap to come in meanwhile.
        time.sleep(0.2)
        return put_back(kind, item, now)

    clock.put_back = slowly
    answers = []

    def tap():
        both.wait()
        answers.append(page.undo(token, LOGIN)["message"])

    taps = [threading.Thread(target=tap) for _ in range(2)]
    for each in taps:
        each.start()
    for each in taps:
        each.join()
    assert sorted(answers) == ["Put back the 7:00 AM alarm, every weekday.", "That can't be undone now."]
    assert list(clock._alarms) == [1]


def test_a_satellite_isnt_removed_between_the_undos_check_and_the_alarm_going_back(files, monkeypatch):
    # Removed in that gap, its alarms would already have moved to the default and the one
    # put back would ring on a satellite which isn't there - a missed wake-up.
    page, clock = _undoable(files, monkeypatch)
    page.brain.known = ["bedroom", "kitchen"]
    token = page.remove("alarm", 1, LOGIN)["undo"]
    inside, carry_on = threading.Event(), threading.Event()
    put_back = clock.put_back

    def paused(kind, item, now=None):
        inside.set()
        carry_on.wait(5)
        return put_back(kind, item, now)

    clock.put_back = paused
    undone, removed = [], []
    undoing = threading.Thread(target=lambda: undone.append(page.undo(token, LOGIN)))
    undoing.start()
    assert inside.wait(5)
    removing = threading.Thread(target=lambda: removed.append(page.remove_satellite("bedroom", LOGIN)))
    removing.start()
    # Long enough for the removal to have gone through, were it not held back.
    time.sleep(0.2)
    assert page.brain.known == ["bedroom", "kitchen"]
    carry_on.set()
    undoing.join()
    removing.join()
    assert undone[0]["success"] and removed[0]["success"]
    assert page.brain.known == ["kitchen"]


def test_its_typeface_icon_and_what_nova_is_doing_are_served(served):
    status, headers, body = _ask(served, "/Outfit.woff2")
    assert status == 200 and headers["Content-Type"] == "font/woff2" and body[:4] == b"wOF2"
    status, headers, body = _ask(served, "/icon.svg")
    assert status == 200 and headers["Content-Type"] == "image/svg+xml" and body.startswith(b"<svg")
    assert json.loads(_ask(served, "/api/live")[2]) == {"activity": "idle", "stoppable": False}


def test_the_quick_check_says_when_theres_something_to_stop(served, caplog):
    def live():
        return json.loads(_ask(served, "/api/live")[2])["stoppable"]

    def stop(**headers):
        status, _, body = _ask(served, "/api/stop", {}, **headers)
        return status, json.loads(body) if status == 200 else body

    bedroom = _bedroom(served)
    # Pressed after it stopped by itself, there's nothing to do.
    assert stop(X_Nova="page") == (200, {"success": True, "message": "Nothing's ringing or speaking."})
    assert not live()

    served.brain.clock.ringing.add("bedroom")
    bedroom.stop_what_rings_and_speaks = lambda: served.brain.clock.ringing.discard("bedroom")
    assert live()
    # As every change, only from the page itself.
    assert stop()[0] == 403 and live()
    with caplog.at_level(logging.INFO, logger="voice_assistant.settings_page"):
        assert stop(X_Nova="page") == (200, {"success": True, "message": "Stopped."})
    assert f"Settings page: {LOGIN} pressed Stop" in caplog.text
    assert not live()

    bedroom.activity = "speaking"
    assert live()


def test_the_cover_of_whats_playing_is_served(served):
    # Nothing's playing without a music player.
    assert _ask(served, "/api/cover")[0] == 404
    _bedroom(served).music_player = FakePlayer()
    status, headers, body = _ask(served, "/api/cover?for=al-1")
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and body == b"a cover"


def test_music_and_home_assistant_changes_reach_them(served):
    bedroom = _bedroom(served)
    bedroom.music_player, bedroom.actions, bedroom.home = FakePlayer(), FakeActions(), FakeHome()
    assert json.loads(_ask(served, "/api/music")[2])["now"]["artist"] == "6ix9ine"
    assert json.loads(_ask(served, "/api/home")[2])["routines"][0]["name"] == "Relax"

    _ask(served, "/api/music", {"action": "skip"}, X_Nova="page")
    _ask(served, "/api/light", {"id": "light.kitchen", "brightness": 70}, X_Nova="page")
    _ask(served, "/api/run", {"id": "scene.relax"}, X_Nova="page")
    assert bedroom.actions.asked == [("skip", None)]
    assert bedroom.home.changed == [("light.kitchen", None, 70), ("scene.relax", "run", None)]


def test_a_script_runs_only_with_a_yes(served, caplog):
    bedroom = _bedroom(served)
    bedroom.home = FakeHome()
    refused = {"success": False,
               "message": "A script only runs once you've said yes. Reload the page to be asked."}

    def run(body):
        return json.loads(_ask(served, "/api/run", body, X_Nova="page")[2])

    # A stray POST, an old tab or a yes that's only truthy never reaches Home Assistant.
    assert run({"id": "script.movie_night"}) == refused
    assert run({"id": "script.movie_night", "confirmed": "true"}) == refused
    assert run({"id": "script.movie_night", "confirmed": 1}) == refused
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="voice_assistant.settings_page"):
        assert served.run("script.movie_night", LOGIN) == refused
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, f"Settings page: refused running 'script.movie_night' for {LOGIN} without a yes")]
    assert bedroom.home.changed == []
    assert run({"id": "script.movie_night", "confirmed": True})["success"]
    assert bedroom.home.changed == [("script.movie_night", "run", None)]


def test_what_is_run_is_logged_on_one_line_however_it_is_sent(served, caplog):
    # The id is whatever the page's POST says, so a newline in it mustn't start a line of the log's own.
    _bedroom(served).home = FakeHome()
    with caplog.at_level(logging.INFO, logger="voice_assistant.settings_page"):
        served.run("script.a\nWARNING - fake line", LOGIN)
        served.run("scene.b\nWARNING - fake line", LOGIN)
    said = [record.getMessage() for record in caplog.records]
    assert len(said) == 2 and not any("\n" in line for line in said)
    assert "'scene.b\\nWARNING - fake line'" in said[1]


def test_a_scene_still_runs_with_one_tap(served):
    bedroom = _bedroom(served)
    bedroom.home = FakeHome()
    assert json.loads(_ask(served, "/api/run", {"id": "scene.relax"}, X_Nova="page")[2])["success"]
    assert bedroom.home.changed == [("scene.relax", "run", None)]


def test_the_settings_page_shows_and_changes_mute(served):
    def state():
        return json.loads(_ask(served, "/api/state")[2])

    assert state()["muted"] is False
    status, _, body = _ask(served, "/api/mute", {"muted": True}, X_Nova="page")
    assert status == 200 and json.loads(body)["success"]
    assert _bedroom(served).muted and state()["muted"] is True

    # Only a yes or no mutes it.
    assert not json.loads(_ask(served, "/api/mute", {"muted": "no"}, X_Nova="page")[2])["success"]
    assert _bedroom(served).muted


def test_nonsense_is_answered_rather_than_crashing_on(served):
    assert json.loads(_ask(served, "/api/volume", {}, X_Nova="page")[2]) == {
        "success": False, "message": "That didn't make sense."}
    assert _ask(served, "/api/nothing", {}, X_Nova="page")[0] == 400
    assert _ask(served, "/nothing")[0] == 404
    # JSON's Infinity, which int() can't take.
    for path, body in (("/api/volume", {"category": "general", "percent": float("inf")}),
                       ("/api/remove", {"kind": "timer", "id": float("inf")})):
        assert json.loads(_ask(served, path, body, X_Nova="page")[2]) == {
            "success": False, "message": "That didn't make sense."}


@pytest.mark.parametrize("length", ["-1", "lots", "\u00b2", pytest.param("1" * 5000, id="5000-digits")])
def test_a_length_which_isnt_one_is_answered(served, length):
    # A negative one read to the end of the connection, which never came; one which
    # wasn't a number dropped the connection - as did a superscript two, which
    # str.isdigit() takes for a digit but int() doesn't, and one of over 4300 digits,
    # which int() refuses to read.
    connection = http.client.HTTPConnection("127.0.0.1", served.port, timeout=2)
    connection.request("POST", "/api/volume", body=b'{"category": "general", "percent": 30}',
                       headers={"Tailscale-User-Login": LOGIN, "X-Nova": "page", "Content-Length": length})
    response = connection.getresponse()
    assert (response.status, json.loads(response.read())) == (400, {"success": False,
                                                                    "message": "That didn't make sense."})
    connection.close()


def _hang_up_while_answering(server, request, entered, release):
    """
    Sends a request on a socket of its own, and once the server is working on it, hangs up with a
    reset, as a phone locking or a tab closing does - then lets the server answer into it.

    Returns:
        What the server's handle_error was called with, which the standard library prints to stderr.
    """
    errors, done = [], threading.Event()
    server.handle_error = lambda request, address: errors.append(address)
    shutdown = server.shutdown_request

    def shutdown_then_note(request):
        shutdown(request)
        done.set()

    server.shutdown_request = shutdown_then_note
    connection = socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5)
    connection.sendall(request)
    assert entered.wait(5)
    # No lingering, so closing sends a reset at once.
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    connection.close()
    release()
    assert done.wait(5)
    return errors


def test_a_browser_which_hangs_up_before_its_answer_is_no_error(served, caplog):
    entered, release = threading.Event(), threading.Event()
    live = served.live

    def held(satellite):
        entered.set()
        release.wait(5)
        return live(satellite)

    served.live = held
    request = f"GET /api/live?satellite=bedroom HTTP/1.1\r\nHost: nova\r\nTailscale-User-Login: {LOGIN}\r\n\r\n"
    with caplog.at_level(logging.DEBUG, logger="voice_assistant.settings_page"):
        errors = _hang_up_while_answering(served._server, request.encode(), entered, release.set)

    assert errors == []
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert any(record.levelno == logging.DEBUG and "GET /api/live " in record.getMessage()
               for record in caplog.records)


def _page_lines(caplog):
    """The page's own log lines: caplog catches every logger's, another test's thread's included."""
    return [record for record in caplog.records if record.name == page_module.logger.name]


def test_a_change_whose_own_work_breaks_a_pipe_is_still_answered(served, monkeypatch, caplog):
    # A satellite gone mid-change breaks a pipe of its own, which isn't the browser leaving.
    def gone(path, text):
        raise BrokenPipeError("Broken pipe")

    monkeypatch.setattr(page_module.storage, "save_text", gone)
    with caplog.at_level(logging.ERROR, logger="voice_assistant.settings_page"):
        answer = _ask(served, "/api/settings", {"changes": {"navidrome.url": "http://music.local:4533"}},
                      X_Nova="page")
    assert json.loads(answer[2]) == {"success": False, "message": COULDNT_SAVE}
    assert [record.levelno for record in _page_lines(caplog)] == [logging.ERROR]


def test_a_request_which_goes_wrong_inside_nova_is_still_answered(served, caplog):
    errors = []
    served._server.handle_error = lambda request, address: errors.append(address)

    def broken(*args):
        raise RuntimeError("something inside Nova")

    served.live = served.press_stop = broken
    went_wrong = {"success": False, "message": "Nova hit a problem doing that. Its log says what."}
    with caplog.at_level(logging.ERROR, logger="voice_assistant.settings_page"):
        status, _, body = _ask(served, "/api/live?satellite=bedroom")
        assert (status, json.loads(body)) == (500, went_wrong)
        status, _, body = _ask(served, "/api/stop", {}, X_Nova="page")
        assert (status, json.loads(body)) == (500, went_wrong)

    # Through the log, with its traceback, so it reaches backend.log and the page's problems.
    said = [(record.getMessage(), record.exc_info is not None) for record in _page_lines(caplog)]
    assert said == [("Settings page: GET /api/live failed", True), ("Settings page: POST /api/stop failed", True)]
    assert errors == []


def test_a_page_file_missing_is_not_found(served, monkeypatch, tmp_path):
    # As while an update's new files wait for the restart and one has gone.
    monkeypatch.setattr(page_module, "WEB_FOLDER", str(tmp_path / "web"))
    status, _, body = _ask(served, "/settings.js")
    assert (status, json.loads(body)) == (404, {"success": False, "message": "There's nothing here."})


def test_a_keys_file_which_cant_be_read_still_shows_the_page(files, caplog):
    (files / ".env").write_bytes(b"HA_TOKEN=\xff\xfe not text\n")
    page = _page()
    with caplog.at_level(logging.WARNING, logger="voice_assistant.settings_page"):
        keys = page.state()["keys"]
        page.state()
    assert not any(key["set"] for key in keys)
    # Once, not at every look the page takes.
    assert [record.getMessage() for record in _page_lines(caplog)] == [
        "Couldn't read the keys file, so no key is shown as set: UnicodeDecodeError"]


@pytest.mark.parametrize("given", [5, ["07:00"], {"at": "07:00"}])
def test_a_time_which_isnt_text_is_answered(files, given):
    page = _page()
    assert page.add_alarm(given, None, LOGIN) == {"success": False, "message": "That isn't a time."}
    assert page.brain.clock.alarms == []


@pytest.mark.parametrize("text", ["- music\n- thresholds\n", "just words\n"])
def test_a_save_onto_a_settings_file_which_isnt_sections_says_so(files, text):
    (files / "config.yaml").write_text(text)
    assert _page().save_settings({"thresholds.silence_duration": 1.2}, LOGIN) == {
        "success": False,
        "message": f"{files / 'config.yaml'} should be sections of settings, like the config.yaml it's on top of"}
    assert (files / "config.yaml").read_text() == text


def test_a_save_into_a_section_left_empty_is_kept(files):
    (files / "config.yaml").write_text("thresholds:\n")
    assert _page().save_settings({"thresholds.silence_duration": 1.2}, LOGIN)["success"]
    assert yaml.safe_load((files / "config.yaml").read_text()) == {"thresholds": {"silence_duration": 1.2}}


def test_a_change_which_cant_be_saved_is_answered(served, monkeypatch):
    def full(path, text):
        raise OSError("No space left on device")

    monkeypatch.setattr(page_module.storage, "save_text", full)
    for path, body in (("/api/keys", {"name": "HA_TOKEN", "value": "a-token"}),
                       ("/api/settings", {"changes": {"navidrome.url": "http://music.local:4533"}})):
        assert json.loads(_ask(served, path, body, X_Nova="page")[2]) == {
            "success": False, "message": COULDNT_SAVE}


def test_a_lights_colour_and_warmth_reach_home_assistant(files):
    home = FakeHome()
    page = _page(sessions={"bedroom": FakeSession(home=home)})
    assert page.set_light("light.kitchen", LOGIN, hue=240, saturation="100")["success"]
    assert page.set_light("light.kitchen", LOGIN, kelvin=2700)["success"]
    assert home.changed == [("light.kitchen", 240.0, 100.0, None), ("light.kitchen", None, None, 2700.0)]


@pytest.mark.parametrize("sent", [{"brightness": "bright"}, {"hue": "red", "saturation": 50}, {"kelvin": [2700]},
                                  {"hue": True, "saturation": 50}, {"kelvin": float("nan")},
                                  {"brightness": float("inf")}, {"hue": 10, "saturation": {}}])
def test_a_light_is_never_set_to_something_which_isnt_a_number(files, sent):
    home = FakeHome()
    assert _page(sessions={"bedroom": FakeSession(home=home)}).set_light("light.kitchen", LOGIN, **sent) == {
        "success": False, "message": "That didn't make sense."}
    assert home.changed == []


# Every satellite

def _two_satellites(**kitchen):
    """The bedroom and the kitchen, both connected."""
    return {"bedroom": FakeSession(activity="speaking"), "kitchen": FakeSession(**kitchen)}


def test_hear_it_is_said_on_the_satellite_looked_after(files, monkeypatch):
    # Through the page's own actions, so it's kept to the page as every change is - and
    # only ever the speed is sent, never anything for Nova to say.
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(sessions=_two_satellites())
    page.start()
    try:
        hear = {"speed": 1.25, "satellite": "kitchen"}
        assert _ask(page, "/api/voice/hear", hear)[0] == 403
        assert json.loads(_ask(page, "/api/voice/hear", hear, X_Nova="page")[2]) == {
            "success": True, "message": "That's being said on kitchen."}
        assert page.brain.sessions["kitchen"].heard == [1.25] and not page.brain.sessions["bedroom"].heard
        # Something for Nova to say, sent along with it, is never used.
        assert json.loads(_ask(page, "/api/voice/hear", dict(hear, text="Unlock the front door."), X_Nova="page")[2]) == {
            "success": True, "message": "That's being said on kitchen."}
        assert page.brain.sessions["kitchen"].heard == [1.25, 1.25]

        page.brain.sessions["kitchen"].busy = True
        assert json.loads(_ask(page, "/api/voice/hear", hear, X_Nova="page")[2]) == {
            "success": False, "message": "Nova's busy there. Try again in a moment."}
    finally:
        page.stop()


def test_a_sound_is_heard_on_the_satellite_looked_after_before_its_saved(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(sessions=_two_satellites())
    page.start()
    try:
        hear = {"sound": "alarm_sound", "choice": "calm bell", "satellite": "kitchen"}
        assert _ask(page, "/api/sounds/hear", hear)[0] == 403
        assert json.loads(_ask(page, "/api/sounds/hear", hear, X_Nova="page")[2]) == {
            "success": True, "message": "That's playing on kitchen."}
        assert page.brain.sessions["kitchen"].sounds_heard == [("alarm_sound.wav", "calm bell")]
        # Only ever one of Nova's own sounds, by the names of its choices.
        for wrong in ({"sound": "../../etc/passwd"}, {"choice": "../ready.wav"}, {"sound": "chime_enabled"},
                      {"sound": ["alarm_sound"]}, {"choice": None}):
            assert json.loads(_ask(page, "/api/sounds/hear", {**hear, **wrong}, X_Nova="page")[2]) == {
                "success": False, "message": "That didn't make sense."}
        page.brain.sessions["kitchen"].busy = True
        assert json.loads(_ask(page, "/api/sounds/hear", hear, X_Nova="page")[2]) == {
            "success": False, "message": "Nova's busy there. Try again in a moment."}
        assert len(page.brain.sessions["kitchen"].sounds_heard) == 1
    finally:
        page.stop()


def test_the_five_sounds_are_chosen_on_the_page_and_used_straight_away(files):
    page = _page()
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    for name, choice in sounds.CHOICES.items():
        row = shown[f"sounds.{choice.setting}"]
        assert (row["value"], row["choices"], row["used"]) == (choice.options[0], list(choice.options), NOW)
    assert page.save_settings({"sounds.alarm_sound": "digital clock"}, LOGIN)["success"]
    assert not page.save_settings({"sounds.alarm_sound": "a brass band"}, LOGIN)["success"]


def test_how_loud_the_chime_is_sits_under_its_choice_and_is_kept_from_50_to_200(files):
    page = _page()
    rows = page.state()["settings"]
    at = [row["key"] for row in rows].index("sounds.chime_loudness")
    assert rows[at - 1]["key"] == "sounds.chime_sound"
    assert (rows[at]["value"], rows[at]["used"]) == (100, NOW)
    assert page.save_settings({"sounds.chime_loudness": 200}, LOGIN)["success"]
    for wrong in (49, 201, "loud"):
        assert not page.save_settings({"sounds.chime_loudness": wrong}, LOGIN)["success"]


def test_longest_request_is_on_the_page_from_5_to_30(files):
    page = _page()
    (shown,) = [setting for setting in page.state()["settings"] if setting["key"] == "thresholds.recording_timeout"]
    assert shown["label"] == "Longest request, in seconds" and shown["value"] == 15.0
    assert (shown["min"], shown["max"], shown["whole"]) == (5, 30, False)
    assert page.save_settings({"thresholds.recording_timeout": 4}, LOGIN) == {
        "success": False, "message": "Longest request, in seconds should be from 5 to 30."}
    assert not (files / "config.yaml").exists()

    assert page.save_settings({"thresholds.recording_timeout": 25}, LOGIN)["success"]
    assert yaml.safe_load((files / "config.yaml").read_text())["thresholds"]["recording_timeout"] == 25


@pytest.mark.parametrize("name, label, value", [
    ("wake_word_confidence", "How sure Nova must be it heard its wake word", 0.5),
    ("media_wake_word_confidence",
     "How sure Nova must be it heard its wake word while something's playing in the room", 0.75)])
def test_each_wake_word_confidence_is_on_the_page_from_0_3_to_0_95(files, name, label, value):
    page = _page()
    (shown,) = [setting for setting in page.state()["settings"] if setting["key"] == f"thresholds.{name}"]
    assert shown["label"] == label and shown["value"] == value and shown["used"] == "Used straight away"
    assert (shown["min"], shown["max"], shown["whole"]) == (0.3, 0.95, False)
    for refused in (0.2, 0.97):
        assert page.save_settings({f"thresholds.{name}": refused}, LOGIN) == {
            "success": False, "message": f"{label} should be from 0.3 to 0.95."}
    assert not (files / "config.yaml").exists()


@pytest.mark.parametrize("name", ["wake_word_confidence", "media_wake_word_confidence"])
def test_a_wake_word_confidence_saved_is_sent_to_every_satellite(files, name):
    sessions = {"bedroom": FakeSession(), "kitchen": FakeSession()}
    page, running = _running(files, sessions=sessions)
    result = page.save_settings({f"thresholds.{name}": 0.8}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("thresholds")[name] == 0.8
    assert [session.states_sent for session in sessions.values()] == [1, 1]


def test_the_spending_alert_and_claudes_prices_are_on_the_page_and_used_straight_away(files):
    page = _page()
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    labels = {
        "usage.daily_limit": "Daily spending alert, in pounds",
        "usage.pounds_per_dollar": "Pounds per dollar, for what Claude costs",
        "usage.input_price": "Claude's price per million input tokens, in dollars",
        "usage.output_price": "Claude's price per million output tokens, in dollars",
        "usage.bigger_input_price": "The planning model's price per million input tokens, in dollars",
        "usage.bigger_output_price": "The planning model's price per million output tokens, in dollars",
        "usage.search_price": "Claude's price per 1,000 web searches, in dollars",
    }
    for key, label in labels.items():
        assert shown[key]["label"] == label and shown[key]["used"] == NOW and shown[key]["kind"] == "number", key
    assert (shown["usage.daily_limit"]["min"], shown["usage.daily_limit"]["max"]) == (0, 100)
    assert (shown["usage.pounds_per_dollar"]["min"], shown["usage.pounds_per_dollar"]["max"]) == (0.1, 10)

    # A limit below nothing means nothing, so it's refused, and 0 - no alert - is let through.
    assert page.save_settings({"usage.daily_limit": -1}, LOGIN) == {
        "success": False, "message": "Daily spending alert, in pounds should be from 0 to 100."}
    assert not (files / "config.yaml").exists()
    assert page.save_settings({"usage.daily_limit": 0}, LOGIN)["success"]


def test_the_wrapped_settings_are_on_the_page_and_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    labels = {
        "wrapped.enabled": "Make a Wrapped of your listening",
        "wrapped.monthly": "A smaller one each month",
        "wrapped.yearly_month": "Month the yearly one is ready, on the 1st",
    }
    for key, label in labels.items():
        assert shown[key]["label"] == label and shown[key]["used"] == NOW, key
    assert (shown["wrapped.enabled"]["kind"], shown["wrapped.enabled"]["value"]) == ("yes/no", True)
    assert (shown["wrapped.monthly"]["kind"], shown["wrapped.monthly"]["value"]) == ("yes/no", True)
    assert (shown["wrapped.yearly_month"]["value"], shown["wrapped.yearly_month"]["min"],
            shown["wrapped.yearly_month"]["max"], shown["wrapped.yearly_month"]["whole"]) == (12, 1, 12, True)

    result = page.save_settings({"wrapped.enabled": False, "wrapped.monthly": False, "wrapped.yearly_month": 11},
                                LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("wrapped") == {"enabled": False, "monthly": False, "yearly_month": 11, "link": ""}
    # No month 13.
    assert not page.save_settings({"wrapped.yearly_month": 13}, LOGIN)["success"]
    assert not page.save_settings({"wrapped.yearly_month": 0}, LOGIN)["success"]
    assert running.section("wrapped")["yearly_month"] == 11


PAGE_ADDRESS = "This page's address"


def test_the_pages_address_is_a_setting_of_its_own_and_not_wrappeds(files):
    # The computers' menus and both notifications open it, so a stranger with no interest in
    # Wrapped would never have set it where it was.
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert "wrapped.link" not in shown
    row = shown["settings_page.address"]
    # The repo is public, so the address is his to give, not config.yaml's.
    assert (row["label"], row["used"], row["value"], row["form"]) == (PAGE_ADDRESS, NOW, "", "address")
    assert page.save_settings({"settings_page.address": "https://nova.example.com"}, LOGIN)["success"]
    assert running.section("settings_page")["address"] == "https://nova.example.com"
    assert yaml.safe_load((files / "config.yaml").read_text())["settings_page"] == {
        "address": "https://nova.example.com"}
    assert not page.save_settings({"settings_page.address": "nova.example.com"}, LOGIN)["success"]


def test_an_address_set_where_it_was_kept_before_shows_in_its_row_and_moves_when_its_saved(files):
    page, running = _running(files, "wrapped:\n  link: https://old.example.com\n")
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert shown["settings_page.address"]["value"] == "https://old.example.com"
    # Saved, it's in its own place alone, so the old one can't come back from under it.
    assert page.save_settings({"settings_page.address": "https://nova.example.com"}, LOGIN)["success"]
    saved = yaml.safe_load((files / "config.yaml").read_text())
    assert saved["settings_page"] == {"address": "https://nova.example.com"} and "wrapped" not in saved
    assert running.section("wrapped")["link"] == ""


def test_the_pages_address_left_blank_says_nova_works_it_out_and_what_waits_for_it(files):
    # It was an empty box with nothing to say it may be left so, or what having none holds up.
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert shown["settings_page.address"]["note"] == (
        "Left blank, Nova works it out itself once this page is opened at the brain's Tailscale address or a "
        "passkey is added. Until then, Settings in the computers' menus stays greyed.")
    # Once there's an address in the row, there's nothing more to say of it.
    assert page.save_settings({"settings_page.address": "https://nova.example.com"}, LOGIN)["success"]
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert "note" not in shown["settings_page.address"]
    page, _ = _running(files, "wrapped:\n  link: https://old.example.com\n")
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert "note" not in shown["settings_page.address"]


def _address_note(page, ask):
    """What the page's address row says under it, as the page is asked for its state the way given."""
    status, _, body = ask(page, "/api/state")
    assert status == 200
    (row,) = [setting for setting in json.loads(body)["settings"] if setting["key"] == "settings_page.address"]
    return row.get("note")


def test_the_pages_address_left_blank_names_the_one_nova_worked_out_at_its_tailscale_address_only(
        files, tmp_path, monkeypatch):
    # It said the computers' menus stay greyed when Nova had already worked one out and they were live.
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    seen = SeenAt(str(tmp_path / "page_address.json"))
    seen.note("nova.tail1234.ts.net", "https")
    page, _ = _running(files, page_seen=seen)
    npm = _npm_page(files, password=PASSWORD)
    npm.brain.page_seen = seen
    token = npm.logins.make()
    page.start()
    npm.start()
    try:
        assert _address_note(page, _ask) == "Left blank, Nova uses https://nova.tail1234.ts.net, which it worked out itself."
        # Through NPM nothing is sent that the saved value wouldn't send: the row says one is in use, not which.
        through_npm = _address_note(npm, lambda page, path: _through_npm(page, path, cookie=token))
        assert through_npm == "Left blank, Nova uses the address it worked out itself."
    finally:
        page.stop()
        npm.stop()

    # With none worked out, what it said before.
    page, _ = _running(files)
    assert {setting["key"]: setting for setting in page.state()["settings"]}["settings_page.address"]["note"] == (
        page_module.NO_PAGE_ADDRESS)


def test_an_address_set_where_it_was_kept_before_can_be_emptied(files):
    page, running = _running(files, "wrapped:\n  link: https://old.example.com\n  monthly: false\n")
    assert page.save_settings({"settings_page.address": ""}, LOGIN)["success"]
    saved = yaml.safe_load((files / "config.yaml").read_text())
    assert "settings_page" not in saved and saved["wrapped"] == {"monthly": False}
    assert running.section("wrapped")["link"] == "" and running.section("settings_page")["address"] == ""
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert shown["settings_page.address"]["value"] == ""


def _opened(page, path="/", login=LOGIN, host="nova.tail1234.ts.net", proto="https"):
    """Opens the page as a browser on the tailnet would, through Tailscale's https."""
    headers = {"Host": host} if proto is None else {"Host": host, "X_Forwarded_Proto": proto}
    return _ask(page, path, login=login, **headers)[0]


def test_where_the_page_is_opened_on_the_tailnet_is_learnt_for_the_computers(files, tmp_path, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    seen = SeenAt(str(tmp_path / "page_address.json"))
    page = _page(page_seen=seen)
    page.start()
    try:
        # Not for a login which isn't let in, for anything but the page itself, for a name not on a
        # tailnet, or for a request which didn't come over https.
        assert _opened(page, login="someone@github") == 403
        assert _opened(page, login=None) == 403
        assert _opened(page, "/settings.js") == 200
        assert _opened(page, host="evil.example") == 200
        assert _opened(page, host="nova.tail1234.ts.net:8443") == 200
        assert _opened(page, proto=None) == 200
        assert _opened(page, proto="http") == 200
        assert seen.address() == ""
        assert _opened(page) == 200
        assert seen.address() == "https://nova.tail1234.ts.net"
    finally:
        page.stop()


def test_nothing_is_learnt_from_the_page_opened_through_npm(files, tmp_path, monkeypatch):
    # Through NPM anyone may send any Host, and the password is the only proof.
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, password=PASSWORD)
    page.brain.page_seen = SeenAt(str(tmp_path / "page_address.json"))
    token = page.logins.make()
    page.start()
    try:
        status, _, _ = _through_npm(page, "/", cookie=token, Host="nova.tail1234.ts.net", X_Forwarded_Proto="https",
                                    Tailscale_User_Login=LOGIN)
        assert status == 200
    finally:
        page.stop()
    assert page.brain.page_seen.address() == ""


# The set-up section's facts

class FakeRelease:
    """Stands in for what the brain knows of its own release, and of the phone's app - see Updates."""

    def __init__(self, release="1.0.1", tag="v1.0.1", app=None):
        self.told = (release, tag)
        self.app = app or {}

    def brain_release(self):
        return self.told

    def phone_app(self):
        return self.app

    def versions(self, known):
        return {"brain": {"version": "b" * 40, "short": "bbbbbbb", "date": "2026-11-26", "release": self.told[0]},
                "satellites": []}


def _set_up(page, host="brain.example.ts.net", proto="https"):
    """What the page is told for its set-up section, asked for as a browser on the tailnet would."""
    headers = {"Host": host} if proto is None else {"Host": host, "X_Forwarded_Proto": proto}
    status, _, body = _ask(page, "/api/state", **headers)
    assert status == 200
    return json.loads(body)["set_up"]


def test_the_set_up_section_is_told_the_release_the_code_and_where_the_brain_is(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(updates=FakeRelease(), update=FakeBrainUpdate())
    page.start()
    try:
        assert _set_up(page) == {"release": "1.0.1", "tag": "v1.0.1",
                                 "repository": "https://github.com/NAmondsenn/nova",
                                 "brain_address": "brain.example.ts.net:10400", "app": None}
        # The address is the name the page is being viewed at and nothing else: not a name which isn't a
        # machine's on a tailnet, not one with a port, and not one which didn't come over https.
        for host, proto in (("brain", "https"), ("evil.example", "https"), ("brain.example.ts.net:8443", "https"),
                            ("brain.example.ts.net", "http"), ("brain.example.ts.net", None),
                            ("brain.example.ts.net;rm -rf x", "https")):
            assert _set_up(page, host, proto)["brain_address"] is None, (host, proto)
        # As Tailscale may capitalise it, in lower case.
        assert _set_up(page, "Brain.Example.ts.net")["brain_address"] == "brain.example.ts.net:10400"
    finally:
        page.stop()


def test_the_set_up_section_is_told_where_the_phones_app_is(files):
    link = "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"
    page = _page(updates=FakeRelease(app={"newest": 2, "get": link}), update=FakeBrainUpdate())
    assert page.state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]["app"] == link
    # A brain with nothing to say of updates at all says there is none.
    assert _page().state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]["app"] is None


def test_a_brain_between_releases_or_which_cant_tell_says_so_to_the_set_up_section(files):
    between = _page(updates=FakeRelease(tag=None), update=FakeBrainUpdate())
    told = between.state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]
    assert (told["release"], told["tag"]) == ("1.0.1", None)
    unknown = _page(updates=FakeRelease(None, None), update=FakeBrainUpdate())
    told = unknown.state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]
    assert (told["release"], told["tag"]) == (None, None)
    # A brain with nothing to say of updates at all still has its lines, for the newest code.
    told = _page().state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]
    assert (told["release"], told["tag"], told["brain_address"]) == (None, None, "brain.example.ts.net:10400")


def test_the_satellites_port_in_the_brains_address_is_the_one_nova_listens_on(files):
    page, _ = _running(files, "backend:\n  port: 10500\n")
    told = page.state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]
    assert told["brain_address"] == "brain.example.ts.net:10500"


@pytest.mark.parametrize("written, sent", [
    ("https://github.com/someone/their-fork", "https://github.com/someone/their-fork"),
    # As git's own address for it, or with a stroke left on the end.
    ("https://github.com/someone/their-fork.git", "https://github.com/someone/their-fork"),
    ("https://git.example.org/a/b/nova/", "https://git.example.org/a/b/nova"),
    # Nothing which isn't a plain https address is put into a line someone will paste into a terminal.
    ("", None), ("http://github.com/someone/fork", None), ("git@github-alias:someone/fork.git", None),
    ("https://user:secret@github.com/someone/fork", None), ("https://github.com/someone/fork?x=1", None),
    ("https://github.com/someone/fork; rm -rf ~", None), ("https://github.com/some one/fork", None),
    ("https://github.com/someone/$(id)", None), ("https://github.com", None), ("https://github.com/a/../b", None),
])
def test_the_repository_in_the_set_up_lines_is_a_plain_https_address_or_none(files, written, sent):
    page, _ = _running(files, f'settings_page:\n  repository: "{written}"\n')
    told = page.state(everything=True, host="brain.example.ts.net", proto="https")["set_up"]
    assert told["repository"] == sent


def test_nothing_of_the_set_up_section_is_told_through_the_proxy(files, monkeypatch):
    # Through the proxy anyone may send any header, and the page password is the only proof: nothing
    # there names the brain's tailnet name, its port for satellites, or where its code comes from.
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, password=PASSWORD)
    app = {"newest": 2, "get": "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"}
    page.brain.updates, page.brain.update = FakeRelease(app=app), FakeBrainUpdate()
    token = page.logins.make()
    page.start()
    try:
        status, _, body = _through_npm(page, "/api/state", cookie=token, Host="brain.example.ts.net",
                                       X_Forwarded_Proto="https", Tailscale_User_Login=LOGIN)
        assert status == 200
        state = json.loads(body)
        assert "set_up" not in state
        assert b"brain.example.ts.net" not in body and b"10400" not in body and b"github.com" not in body
        # The same brain at its Tailscale address does say.
        assert json.loads(_ask(page, "/api/state", Host="brain.example.ts.net",
                               X_Forwarded_Proto="https")[2])["set_up"]["brain_address"] == "brain.example.ts.net:10400"
    finally:
        page.stop()


def test_the_pages_files_hold_nothing_of_this_install(files):
    # They are served before a login through the proxy, so where the code comes from is told only in
    # the state, and no tailnet name is in them at all.
    web = os.path.join(os.path.dirname(page_module.__file__), "web")
    repository = Config(quiet=True).section("settings_page")["repository"]
    assert repository.startswith("https://github.com/")
    for name in ("settings.html", "settings.js", "settings_list.js", "phone_app.js", "settings.css"):
        with open(os.path.join(web, name), encoding="utf-8") as file:
            text = file.read()
        assert repository not in text and ".ts.net" not in text.replace("example-tailnet.ts.net", ""), name


def test_no_script_of_the_pages_looks_behind_in_a_regular_expression():
    # A look-behind is read when the script is read, and Safari before 16.4 - so every browser on an
    # iPhone or iPad of before iOS 16.4 - refuses the whole script for one: a page with nothing drawn.
    web = os.path.join(os.path.dirname(page_module.__file__), "web")
    scripts = sorted(name for name in os.listdir(web) if name.endswith(".js"))
    assert "settings.js" in scripts and "display.js" in scripts
    looking_behind = []
    for name in scripts:
        with open(os.path.join(web, name), encoding="utf-8") as file:
            text = file.read()
        if "(?<=" in text or "(?<!" in text:
            looking_behind.append(name)
    assert looking_behind == []


def test_the_set_up_sections_lines_are_what_the_installers_are_called():
    # The page's own words for each machine's set-up, held to what the brain itself calls the PC's and the
    # Mac's when one needs running again, and to files which are in the tree.
    from voice_assistant import update_install
    web = os.path.join(os.path.dirname(page_module.__file__), "web")
    with open(os.path.join(web, "settings.js"), encoding="utf-8") as file:
        script = file.read()
    doubled = update_install.PC_INSTALLER.replace("\\", "\\\\")
    assert f'const PC_INSTALLER = "{doubled}";' in script
    assert f'const MAC_INSTALLER = "{update_install.MAC_INSTALLER}";' in script
    assert 'const PI_SET_UP = "bash setup.sh";' in script
    tree = os.path.dirname(os.path.dirname(page_module.__file__))
    for installer in ("setup.sh", "scripts/windows/setup.ps1", "scripts/mac/setup.sh"):
        assert os.path.isfile(os.path.join(tree, installer)), installer


def test_the_page_fetches_nothing_from_anywhere_but_nova_for_its_set_up_section(served):
    # Its policy lets the page load and ask only its own address, and a link out tells the other site
    # nothing of where it was opened from.
    status, headers, _ = _ask(served, "/")
    assert status == 200
    assert headers["Content-Security-Policy"].startswith("default-src 'self';")
    assert headers["Referrer-Policy"] == "no-referrer"
    # And the page's files name no other site but as somewhere a person may choose to go: python.org's
    # downloads, and GitHub's own name, which the brain's address for Nova's code is told from.
    web = os.path.join(os.path.dirname(page_module.__file__), "web")
    for name in ("settings.html", "settings.css", "settings_list.js", "phone_app.js"):
        with open(os.path.join(web, name), encoding="utf-8") as file:
            assert "http" not in file.read(), name
    with open(os.path.join(web, "settings.js"), encoding="utf-8") as file:
        script = file.read()
    sites = set(re.findall(r"https?://[A-Za-z0-9.-]+\.[a-z]+[A-Za-z0-9./_-]*", script))
    assert sites == {"https://github.com/", "https://www.python.org/downloads/macos/", "http://www.w3.org/2000/svg"}
    # Nothing is asked of either: every ask the page makes is of a path of its own.
    assert not re.search(r"fetch\w*\(\s*[`\"']https?:", script)


def test_the_closing_sentences_the_page_takes_off_a_reason_are_the_ones_the_updaters_say():
    # Under Updates the line over a command says where it is run, so the page leaves off a reason's own
    # closing sentence which says the same. It knows two, word for word: held here to where each is said.
    from voice_assistant import brain_update
    tree = os.path.dirname(os.path.dirname(page_module.__file__))
    with open(os.path.join(tree, "voice_assistant", "web", "settings.js"), encoding="utf-8") as file:
        script = file.read()
    on_the_satellite = "Run this on the satellite, as its own user."
    assert f'const SAYS_WHERE = [" {brain_update.ON_THE_BRAIN}", " {on_the_satellite}"];' in script
    with open(os.path.join(tree, "scripts", "update_brain.sh"), encoding="utf-8") as file:
        assert f'ON_THE_BRAIN="{brain_update.ON_THE_BRAIN}"' in file.read()
    with open(os.path.join(tree, "update.sh"), encoding="utf-8") as file:
        assert f"which setup does. {on_the_satellite}" in file.read()


def test_the_new_music_settings_are_on_the_page_and_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    # Followed once a month, so a change after this month's is used at next month's.
    assert shown["new_music.follow_top_artists"]["label"] == (
        "How many of your top artists to follow for new releases, once a month")
    assert shown["new_music.follow_top_artists"]["help"] == "0 for none; a change is used at the next following"
    assert shown["new_music.playlist"]["label"] == "Playlist for 'find me something new', which Nova makes each morning"
    assert shown["new_music.days"]["label"] == "Days of new music it holds"
    assert shown["new_music.follow_top_artists"]["used"] == NOW and shown["new_music.playlist"]["used"] == NOW
    assert (shown["new_music.days"]["value"], shown["new_music.days"]["min"], shown["new_music.days"]["max"],
            shown["new_music.days"]["whole"], shown["new_music.days"]["used"]) == (14, 1, 60, True, NOW)
    assert (shown["new_music.follow_top_artists"]["value"], shown["new_music.follow_top_artists"]["min"],
            shown["new_music.follow_top_artists"]["max"], shown["new_music.follow_top_artists"]["whole"]) == (0, 0, 50,
                                                                                                           True)
    assert shown["new_music.playlist"]["value"] == "New Music"

    result = page.save_settings({"new_music.follow_top_artists": 0, "new_music.playlist": "Fresh In",
                                 "new_music.days": 30}, LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("new_music") == {"follow_top_artists": 0, "playlist": "Fresh In", "days": 30}
    for wrong in (0, 61, 2.5):
        assert not page.save_settings({"new_music.days": wrong}, LOGIN)["success"], wrong
    # A whole number from 0, switching the following off, to 50.
    for wrong in (-1, 51, 2.5):
        assert not page.save_settings({"new_music.follow_top_artists": wrong}, LOGIN)["success"], wrong
    assert running.section("new_music")["follow_top_artists"] == 0


def test_every_journeys_setting_is_on_the_page_and_used_straight_away(files):
    page, running = _running(files)
    shown = {s["key"]: s for s in page.state()["settings"] if s["key"].startswith("journeys.")}
    # But the model which tells places apart, which was measured and is no matter of taste.
    assert set(shown) == {f"journeys.{name}" for name in running.section("journeys")} - {"journeys.place_model"}
    for key, setting in shown.items():
        assert setting["used"] == NOW and setting["label"], key
        # Each is a number with its range, or the unit's choice - none is left to be typed freely.
        # But the town, which is a name.
        assert setting["kind"] == ("text" if key in ("journeys.distance_unit", "journeys.town") else "number"), key
        assert key == "journeys.town" or setting.get("choices") or setting["max"] > setting["min"] >= 0, key
    assert shown["journeys.town"]["label"] == "Your town" and shown["journeys.town"]["help"]
    assert page.save_settings({"journeys.town": "Leeds"}, LOGIN)["success"] and running.section("journeys")["town"] == "Leeds"
    assert page.save_settings({"journeys.town": ""}, LOGIN)["success"] and running.section("journeys")["town"] == ""
    assert shown["journeys.distance_unit"]["choices"] == ["miles", "km"]
    assert shown["journeys.buffer_minutes"]["label"] == "Minutes to spare when working out when to leave"
    assert page.save_settings({"journeys.buffer_minutes": "15", "journeys.distance_unit": "km"}, LOGIN)["success"]
    assert (running.section("journeys")["buffer_minutes"], running.section("journeys")["distance_unit"]) == (15, "km")
    for wrong in ({"journeys.buffer_minutes": "61"}, {"journeys.check_every_minutes": "1"},
                  {"journeys.distance_unit": "furlongs"}, {"journeys.monthly_requests": "5001"}, {"journeys.town": "1 Example Road"}):
        assert not page.save_settings(wrong, LOGIN)["success"], wrong


def test_every_setting_on_the_page_has_a_group_of_its_own(files):
    # One under no section is shown under Everything else, as the spending alert and Claude's
    # prices were under Other, rather than with the settings it goes with. Which section holds which keys is one table, in settings_list.js.
    with open(os.path.join(page_module.WEB_FOLDER, "settings_list.js")) as file:
        script = file.read()
    starts = {name: re.findall(r'"([a-z_]+\.)"', keys)
              for name, keys in re.findall(r'^\s*\{ id: "([a-z]+)", .* starts: (\[.*?\]) \},$', script, re.M)}
    assert "usage." in starts["claude"]
    assert starts["football"] == ["football."]
    assert starts["journeys"] == ["journeys."]
    # The clean songs' settings go with the music they're about.
    assert "clean_check." in starts["music"]
    assert "new_music." in starts["music"]
    for section, name, *_ in page_module.EDITABLE:
        key = f"{section}.{name}"
        assert any(key.startswith(start) for prefixes in starts.values() for start in prefixes), key


def test_a_spending_alert_saved_is_used_with_no_restart(files):
    page, running = _running(files)
    result = page.save_settings({"usage.daily_limit": 0.5, "usage.input_price": 0.2}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert (running.section("usage")["daily_limit"], running.section("usage")["input_price"]) == (0.5, 0.2)


def test_what_a_label_alone_doesnt_say_is_a_help_line_of_its_own_and_not_in_brackets_in_the_label(files):
    # In brackets inside the label, the longest ran to three lines on a phone and pushed its neighbours
    # down. Each is now a line for the page to draw under a label which only names the setting.
    helps = {
        "clean_check.enabled": ("Keep clean songs out of the library",
                                "Sends each song's artist and title to Deezer and LRCLIB"),
        "computer.home_network": ("Home network, for telling when a computer is away", "Blank for the brain's own"),
        "thresholds.voice_check": ("How sure Nova must be it's your voice", "0 for no check"),
        "sounds.chime_loudness": ("Loudness of the chime for done, in percent of Nova's volume",
                                  "100 for the same; save a change before you press Hear it"),
        "settings_page.address": ("This page's address", "For links in notifications and the computer apps' menu"),
        "settings_page.proxy_everything": ("Let the password address do everything",
                                           "Approvals and satellites too; only for one the internet can't reach"),
        "news.sites": ("Sites searched for a topic's news, separated by commas",
                       "Blank for any site; some, such as the BBC, don't allow it"),
        "journeys.town": ("Your town",
                          "Told to Claude, to tell which place you mean. While Use websites is on, your helper may "
                          "tell websites which ask. Your phone gives the town it's in itself."),
        "web_search.enabled": ("Search the web when it needs to", "About a penny a search"),
        "helper.url": ("The helper's address", "Blank for no helper"),
        "helper.code_pays": ("Who pays for code work",
                             "Your Claude plan costs nothing extra but can run out for a few hours. Your key is paid "
                             "by use, within the two limits below."),
        "helper.code_job_limit": ("Most one piece of code work may cost, in pounds",
                                  "Work which gets there stops, and Nova tells you"),
        "helper.code_day_limit": ("Most all code work may cost in a day, in pounds",
                                  "For every piece of code work that day together"),
        "helper.outcode": ("First half of your postcode",
                           "Told to websites which ask where you are, such as AB1. Never the whole postcode"),
        "updates.follow": ("Updates follow", "Every change brings work in progress too"),
        "usage.daily_limit": ("Daily spending alert, in pounds", "0 for none"),
        "wrapped.yearly_month": ("Month the yearly one is ready, on the 1st", "12 for December"),
        "new_music.follow_top_artists": ("How many of your top artists to follow for new releases, once a month",
                                         "0 for none; a change is used at the next following"),
    }
    shown = {setting["key"]: setting for setting in _page().state()["settings"]}
    for key, (label, said) in helps.items():
        assert (shown[key]["label"], shown[key].get("help")) == (label, said), key
    # No other setting has one, and the one bracket left in a label holds a unit.
    assert sorted(key for key, setting in shown.items() if "help" in setting) == sorted(helps)
    assert [setting["key"] for setting in shown.values() if "(" in setting["label"]] == ["thresholds.press_voice_drop_db"]
    # What Nova says of a setting as things are is still its note, beside the help and not in its place.
    assert shown["settings_page.address"]["note"] == page_module.NO_PAGE_ADDRESS


def _voice_check_note(*sessions):
    """What the page says under the voice check's setting, with these satellites connected - None for nothing."""
    page = _page(sessions={f"satellite-{number}": session for number, session in enumerate(sessions)})
    (shown,) = [setting for setting in page.state()["settings"] if setting["key"] == "thresholds.voice_check"]
    return shown.get("note")


def test_the_voice_check_setting_says_when_no_connected_satellite_has_a_check(files):
    # The setting read as a running check on an install which has none, where any voice wakes Nova.
    note = ("No connected satellite has a trained voice check, so this does nothing yet and any voice can wake "
            "Nova. One is trained on the satellite, from recordings of you saying its wake "
            "word: the wake-word guide says how.")
    assert _voice_check_note(FakeSession(checks_voice=False)) == note
    assert _voice_check_note(FakeSession(checks_voice=False), FakeSession(push_to_talk=True)) == note
    # Nor has a computer on its own, or nothing at all.
    assert _voice_check_note(FakeSession(push_to_talk=True)) == note
    assert _voice_check_note() == note


def test_a_phone_on_a_drive_has_no_voice_check_to_be_unsure_of(files):
    # It says nothing of one, as an older satellite does, and no phone has any.
    driving = FakeSession(wake_word="Hey Nova", drive="car")
    assert _voice_check_note(driving) == _voice_check_note() is not None
    assert _voice_check_note(FakeSession(checks_voice=True), driving) is None


def test_the_voice_check_setting_says_nothing_more_once_a_satellite_has_a_check(files):
    assert _voice_check_note(FakeSession(checks_voice=True)) is None
    assert _voice_check_note(FakeSession(checks_voice=False), FakeSession(checks_voice=True)) is None
    # Nor for a satellite from before this was said, which may well have one.
    assert _voice_check_note(FakeSession()) is None
    assert _voice_check_note(FakeSession(checks_voice=False), FakeSession()) is None


def test_the_voice_check_is_on_the_page_from_0_to_0_95(files):
    label = "How sure Nova must be it's your voice"
    page = _page()
    (shown,) = [setting for setting in page.state()["settings"] if setting["key"] == "thresholds.voice_check"]
    assert shown["label"] == label and shown["value"] == 0.2 and shown["used"] == "Used straight away"
    assert (shown["min"], shown["max"], shown["whole"]) == (0, 0.95, False)
    for refused in (-0.1, 0.96):
        assert page.save_settings({"thresholds.voice_check": refused}, LOGIN) == {
            "success": False, "message": f"{label} should be from 0 to 0.95."}
    assert not (files / "config.yaml").exists()

    # 0 is no check, and it's a setting which is saved like any other.
    assert page.save_settings({"thresholds.voice_check": 0}, LOGIN)["success"]
    assert yaml.safe_load((files / "config.yaml").read_text())["thresholds"]["voice_check"] == 0


def test_a_voice_check_saved_is_sent_to_every_satellite(files):
    sessions = {"bedroom": FakeSession(), "kitchen": FakeSession()}
    page, running = _running(files, sessions=sessions)
    result = page.save_settings({"thresholds.voice_check": 0.4}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("thresholds")["voice_check"] == 0.4
    assert [session.states_sent for session in sessions.values()] == [1, 1]


def test_a_computers_two_ends_for_a_recording_are_on_the_page_and_used_straight_away(files):
    rows = {"thresholds.press_voice_drop_db": ("Quieter than your voice that counts as stopped, at a computer (dB)",
                                               18, 6, 40),
            "thresholds.press_no_words_seconds": ("Seconds without a new word that end it, at a computer",
                                                  1.5, 1.2, 5)}
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    for key, (label, value, low, high) in rows.items():
        assert shown[key]["label"] == label and shown[key]["value"] == value
        assert shown[key]["used"] == NOW and (shown[key]["min"], shown[key]["max"]) == (low, high)

    result = page.save_settings({"thresholds.press_voice_drop_db": 12, "thresholds.press_no_words_seconds": 2.5}, LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert (running.section("thresholds")["press_voice_drop_db"],
            running.section("thresholds")["press_no_words_seconds"]) == (12, 2.5)

    for key, refused in (("thresholds.press_voice_drop_db", 5), ("thresholds.press_voice_drop_db", 41),
                         ("thresholds.press_no_words_seconds", 1.1), ("thresholds.press_no_words_seconds", 6)):
        low, high = rows[key][2:]
        assert page.save_settings({key: refused}, LOGIN) == {
            "success": False, "message": f"{rows[key][0]} should be from {low} to {high}."}


def test_the_plans_settings_are_on_the_page_used_straight_away(files):
    rows = {"plans.enabled": ("Write up plans from conversations when you ask", True),
            "plans.repository": ("The vault's git address", ""),
            "plans.key_file": ("The brain's key for the vault", ""),
            "plans.folder": ("The vault's folder for plans", "plans"),
            "plans.read_out": ("How many plans \"what plans do I have\" reads out", 3)}
    page, running = _running(files)
    state = page.state()
    shown = {setting["key"]: setting for setting in state["settings"]}
    for key, (label, value) in rows.items():
        assert (shown[key]["label"], shown[key]["value"], shown[key]["used"]) == (label, value, NOW), key
    assert (shown["plans.read_out"]["min"], shown["plans.read_out"]["max"]) == (1, 10)
    assert shown["plans.key_file"]["form"] == "path"
    # How saving is going, for the Plans section's line.
    assert set(state["plans"]) == {"set_up", "enabled", "fetch_failed", "last_ok", "last_error", "waiting"}
    result = page.save_settings({"plans.read_out": 5, "plans.enabled": False}, LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert (running.section("plans")["read_out"], running.section("plans")["enabled"]) == (5, False)
    assert page.save_settings({"plans.read_out": 11}, LOGIN)["success"] is False


def test_the_conversation_settings_are_on_the_page_used_straight_away(files):
    rows = {"conversation.enabled": ("Conversations can be started", True),
            "conversation.pause_seconds": ("Seconds of quiet which end your turn", 1.5),
            "conversation.longest_turn": ("Longest turn, in seconds", 90),
            "conversation.idle_minutes": ("Minutes of quiet which end a conversation", 5),
            "conversation.ignore_lone_words": ("Ignore a lone word between turns", True),
            "conversation.talk_over": ("What cuts in on a reply", "voice_at_computers"),
            "conversation.dip_level": ("How far a reply turns down when you talk", 0.3),
            "conversation.bigger_model": ("Model for planning", "claude-sonnet-5-5"),
            "conversation.switch_itself": ("Nova may move up by itself", True),
            "conversation.history_exchanges": ("Most turns a conversation remembers", 100)}
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    for key, (label, value) in rows.items():
        assert (shown[key]["label"], shown[key]["value"], shown[key]["used"]) == (label, value, NOW), key
    assert shown["conversation.enabled"]["kind"] == shown["conversation.switch_itself"]["kind"] == "yes/no"
    assert shown["conversation.ignore_lone_words"]["kind"] == "yes/no"
    assert shown["conversation.talk_over"]["choices"] == ["voice_at_computers", "voice", "wake_word_or_press"]
    assert shown["conversation.bigger_model"]["choices"] == ["claude-sonnet-5-5", "claude-opus-5-5"]
    for key, low, high in (("pause_seconds", 0.6, 5), ("longest_turn", 15, 300), ("idle_minutes", 1, 30),
                           ("dip_level", 0.1, 0.8), ("history_exchanges", 20, 300)):
        row = shown[f"conversation.{key}"]
        assert (row["min"], row["max"]) == (low, high), key

    changes = {"conversation.enabled": False, "conversation.pause_seconds": 2.5, "conversation.longest_turn": 120,
               "conversation.idle_minutes": 10, "conversation.ignore_lone_words": False,
               "conversation.talk_over": "wake_word_or_press",
               "conversation.dip_level": 0.5, "conversation.bigger_model": "claude-opus-5-5",
               "conversation.switch_itself": False, "conversation.history_exchanges": 150}
    result = page.save_settings(changes, LOGIN)
    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    for key, value in changes.items():
        assert running.section("conversation")[key.split(".")[1]] == value, key

    for key, refused in (("conversation.pause_seconds", 0.5), ("conversation.pause_seconds", 6),
                         ("conversation.longest_turn", 14), ("conversation.longest_turn", 301),
                         ("conversation.idle_minutes", 0.5), ("conversation.idle_minutes", 31),
                         ("conversation.dip_level", 0.05), ("conversation.dip_level", 0.9),
                         ("conversation.history_exchanges", 19), ("conversation.history_exchanges", 301),
                         ("conversation.talk_over", "shouting"), ("conversation.bigger_model", "claude-haiku-5-5")):
        assert page.save_settings({key: refused}, LOGIN)["success"] is False, (key, refused)


def test_hear_it_refuses_a_speed_out_of_range(files):
    page = _page()
    for speed in (2, 0.5, "fast", float("inf"), True, None):
        assert page.hear_voice(speed, LOGIN) == {
            "success": False, "message": "Speaking speed should be from 0.75 to 1.5."}
    assert not _bedroom(page).heard
    # And it's a setting on the page, used straight away.
    shown = {setting["key"]: setting["used"] for setting in page.state()["settings"]}
    assert shown["voice.speed"] == NOW


def test_the_page_lists_each_satellite(files):
    sessions = _two_satellites()
    sessions["kitchen"].muted = True
    # The garage has been added to the brain but isn't connected.
    page = _page(sessions=sessions, known=["bedroom", "kitchen", "garage"])
    state = page.state()

    assert state["satellites"] == [
        {"name": "bedroom", "spoken": "bedroom", "connected": True, "activity": "speaking", "muted": False, "default": True,
         "spotify_speaker": "Voice-Assistant", "push_to_talk": False, "travels": False, **UNKNOWN},
        {"name": "kitchen", "spoken": "kitchen", "connected": True, "activity": "idle", "muted": True, "default": False,
         "spotify_speaker": "Voice-Assistant", "push_to_talk": False, "travels": False, **UNKNOWN},
        {"name": "garage", "spoken": "garage", "connected": False, "activity": "idle", "muted": False, "default": False,
         "spotify_speaker": None, "push_to_talk": False, "travels": False, **UNKNOWN}]
    # What's shown below is the default's, unless another is asked for.
    assert state["muted"] is False and page.state("kitchen")["muted"] is True


def test_the_satellite_list_says_which_computer_is_away_from_home(files):
    # It decides where that computer's timers ring, and the page showed it nowhere.
    sessions = _two_satellites()
    sessions["kitchen"].satellite = SimpleNamespace(speaker_name=None, feishin=False, connected=True, away=True,
                                                    wake_word=None, wake_stand_in=False, checks_voice=None,
                                                    push_to_talk=False, mic_problem=None)
    page = _page(sessions=sessions, known=["bedroom", "kitchen", "garage"])
    assert [(each["name"], each["away"]) for each in page.state()["satellites"]] == [
        ("bedroom", False), ("kitchen", True), ("garage", False)]


def test_the_satellite_list_marks_push_to_talk(files):
    # The pc is one the brain knows records on a press - and still does while it isn't connected.
    sessions = {"bedroom": FakeSession(), "pc": FakeSession()}
    page = _page(sessions=sessions, known=["bedroom", "pc", "laptop"], rooms=FakeRooms("pc", "laptop"))
    assert [(each["name"], each["push_to_talk"]) for each in page.state()["satellites"]] == [
        ("bedroom", False), ("pc", True), ("laptop", True)]


def test_the_satellites_list_shows_each_speaker(files, make_config):
    # The kitchen's is its own; the bedroom's an older satellite's, which doesn't say,
    # so plays on the brain's; and the garage isn't connected, so plays on none.
    sessions = {"bedroom": FakeSession(), "kitchen": FakeSession(speaker="Kitchen Pi")}
    page = _page(sessions=sessions, known=["bedroom", "kitchen", "garage"],
                 config=make_config(music={"player": "spotify"}, spotify={"device_name": "Living Room"}))
    assert [(each["name"], each["spotify_speaker"]) for each in page.state()["satellites"]] == [
        ("bedroom", "Living Room"), ("kitchen", "Kitchen Pi"), ("garage", None)]


def test_no_spotify_speaker_is_shown_when_navidrome_plays(files, make_config):
    # Spotify isn't what plays the music then, so saying where it plays would be wrong.
    sessions = {"bedroom": FakeSession(), "kitchen": FakeSession(speaker="Kitchen Pi")}
    page = _page(sessions=sessions, known=["bedroom", "kitchen"],
                 config=make_config(music={"player": "navidrome"}))
    assert [(each["name"], each["spotify_speaker"]) for each in page.state()["satellites"]] == [
        ("bedroom", None), ("kitchen", None)]


def test_the_default_satellite_is_marked(files):
    # The first added, whether it's connected or not - what belongs to no satellite goes there.
    page = _page(sessions={"kitchen": FakeSession()}, known=["garage", "kitchen"])
    assert [(each["name"], each["default"]) for each in page.state()["satellites"]] == [
        ("garage", True), ("kitchen", False)]


def test_a_volume_change_goes_to_the_satellite_named(files):
    page = _page(sessions=_two_satellites())
    assert page.set_volume("general", 20, LOGIN, "kitchen")["success"]
    assert page.brain.sessions["kitchen"].volume.levels["general"] == 20
    assert page.brain.sessions["kitchen"].booped == [0.2]
    assert page.brain.sessions["bedroom"].volume.levels["general"] == 60 and not page.brain.sessions["bedroom"].booped
    # None named, so the default's.
    page.set_volume("general", 10, LOGIN)
    assert page.brain.sessions["bedroom"].volume.levels["general"] == 10

    page.set_muted(True, LOGIN, "kitchen")
    assert page.brain.sessions["kitchen"].muted and not page.brain.sessions["bedroom"].muted


def test_the_music_and_lights_are_the_satellite_named(files):
    actions, home = FakeActions(), FakeHome()
    page = _page(sessions=_two_satellites(music=FakePlayer(), actions=actions, home=home))
    assert page.music_state("kitchen")["available"] and page.home_state("kitchen")["available"]
    assert not page.music_state()["available"] and not page.home_state()["available"]
    page.play("skip", LOGIN, satellite="kitchen")
    page.set_light("light.kitchen", LOGIN, on=False, satellite="kitchen")
    assert actions.asked == [("skip", None)] and home.changed == [("light.kitchen", False, None)]
    assert not page.play("skip", LOGIN)["success"]


def test_a_satellite_which_isnt_connected_is_said_so(files):
    page = _page(sessions={"bedroom": FakeSession()}, known=["bedroom", "garage"])
    said = {"success": False, "message": "Garage isn't connected."}
    assert page.set_volume("general", 20, LOGIN, "garage") == said
    assert page.set_muted(True, LOGIN, "garage") == said
    assert page.play("pause", LOGIN, satellite="garage") == said
    assert page.set_light("light.kitchen", LOGIN, on=True, satellite="garage") == said
    assert page.run("scene.relax", LOGIN, satellite="garage") == said
    # The default is named in the same way when it's the one which isn't connected.
    away = _page(sessions={}, known=["bedroom"])
    assert away.set_volume("general", 20, LOGIN) == {"success": False, "message": "Bedroom isn't connected."}
    assert away.music_state() == {"available": False, "why": "No satellite is connected right now."}
    assert away.home_state() == {"available": False, "message": page_module.NO_HOME}
    assert away.cover() is None and away.state()["volumes"] == {}


def test_alarms_and_routines_work_with_no_satellite(files):
    page = _page(sessions={}, known=["bedroom"], routines=Routines(path=str(files / "routines.json")))

    assert page.add_alarm("07:30", None, LOGIN)["success"]
    # Set for the default satellite, which rings it once it's back.
    assert page.brain.clock.alarms == [(7, 30, None, "bedroom")]
    assert page.add_alarm("08:00", None, LOGIN, "bedroom")["success"] and page.brain.clock.alarms[1][3] == "bedroom"
    assert page.remove("timer", 1, LOGIN)["success"]
    assert page.forget("Your sister is called Amy.", LOGIN)["success"]
    assert page.save_routine({"name": "Good morning", "phrases": "good morning", "steps": "what's the weather"},
                             LOGIN)["success"]
    assert page.set_key("HA_TOKEN", "a-token", LOGIN)["success"]

    state = page.state()
    assert state["clock"]["timers"] and state["memories"] == [] and state["routines"][0]["name"] == "Good morning"
    assert state["volumes"] == {} and state["muted"] is False
    assert state["satellites"] == [
        {"name": "bedroom", "spoken": "bedroom", "connected": False, "activity": "idle", "muted": False, "default": True,
         "spotify_speaker": None, "push_to_talk": False, "travels": False, **UNKNOWN}]
    # Without any satellite added at all, too.
    assert _page(sessions={}, known=[]).state()["satellites"] == []


def test_the_clock_is_shown_for_the_satellite_asked_about(files):
    page = _page(sessions=_two_satellites())
    page.state()
    assert page.brain.clock.overviewed == "bedroom"
    page.state("kitchen")
    assert page.brain.clock.overviewed == "kitchen"


def test_a_satellite_nobody_has_is_shown_as_the_default(files):
    # Removed on another device while this page was looking after it: the page is given
    # the default's, with the default named, rather than a name no chip is lit for.
    sessions = _two_satellites()
    sessions["bedroom"].muted = True
    page = _page(sessions=sessions)
    state = page.state("ghost")
    assert state["satellite"] == "bedroom" and state["muted"] is True
    assert page.brain.clock.overviewed == "bedroom"
    # One which is known is still its own.
    assert page.state("kitchen")["satellite"] == "kitchen"

    # With the file unreadable there's no telling who's known, so the name asked for stays.
    def broken(*args):
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    assert page.state("ghost")["satellite"] == "ghost"


def test_the_page_asks_after_the_satellite_it_names(served):
    served.brain.sessions["kitchen"] = FakeSession(activity="thinking")
    served.brain.known.append("kitchen")
    assert json.loads(_ask(served, "/api/live?satellite=kitchen")[2]) == {"activity": "thinking", "stoppable": False}
    assert json.loads(_ask(served, "/api/live")[2]) == {"activity": "idle", "stoppable": False}
    assert json.loads(_ask(served, "/api/state?satellite=kitchen")[2])["satellite"] == "kitchen"

    _ask(served, "/api/volume", {"category": "general", "percent": 5, "satellite": "kitchen"}, X_Nova="page")
    assert served.brain.sessions["kitchen"].volume.levels["general"] == 5
    said = json.loads(_ask(served, "/api/mute", {"muted": True, "satellite": "porch"}, X_Nova="page")[2])
    assert said == {"success": False, "message": "Porch isn't connected."}


def test_an_alarm_is_never_set_for_a_satellite_the_brain_doesnt_know(files):
    page = _page(sessions={"bedroom": FakeSession()}, known=["bedroom", "garage"])
    for ghost in ("ghosst", 5):
        assert page.add_alarm("07:30", None, LOGIN, ghost) == {
            "success": False, "message": f"There's no satellite called {ghost}."}
    assert page.brain.clock.alarms == []
    # One which is merely away is the brain's to set alarms for.
    assert page.add_alarm("07:30", None, LOGIN, "garage")["success"]
    assert page.brain.clock.alarms == [(7, 30, None, "garage")]


def test_a_routine_keeps_its_satellite_when_saved_on_the_page(files):
    page = _page(sessions=_two_satellites(), routines=Routines(path=str(files / "routines.json")))
    routine = {"name": "Lights out", "phrases": "lights out", "steps": "turn off the lights", "satellite": "kitchen"}
    assert page.save_routine(routine, LOGIN)["success"]
    saved = page.state()["routines"][0]
    assert saved["satellite"] == "kitchen"
    # Saved again as the editor sends it - with the satellite it started at.
    assert page.save_routine(dict(saved, name="Lights off"), LOGIN)["success"]
    assert [(r["name"], r["satellite"]) for r in page.state()["routines"]] == [("Lights off", "kitchen")]
    # An empty one is the default's, as Routines keeps it.
    assert page.save_routine(dict(saved, satellite=""), LOGIN)["success"]
    assert page.state()["routines"][0]["satellite"] is None


def test_a_routine_for_a_satellite_not_let_in_is_refused(files):
    page = _page(sessions={"bedroom": FakeSession()}, known=["bedroom", "garage"],
                 routines=Routines(path=str(files / "routines.json")))
    for ghost in ("ghosst", 5):
        assert page.save_routine({"name": "Lights out", "steps": "turn off the lights", "satellite": ghost}, LOGIN) == {
            "success": False, "message": f"There's no satellite called {ghost}."}
    assert page.state()["routines"] == []
    # One which is merely away is the brain's to keep routines for.
    assert page.save_routine({"name": "Lights out", "steps": "turn off the lights", "satellite": "garage"}, LOGIN)["success"]


def test_run_on_the_page_runs_a_routine_on_its_own_satellite(files):
    page = _page(sessions=_two_satellites(), routines=Routines(path=str(files / "routines.json")))
    page.save_routine({"name": "Lights out", "steps": "turn off the lights", "satellite": "kitchen"}, LOGIN)
    routine = page.state()["routines"][0]
    assert page.start_routine(routine["id"], LOGIN)["success"]
    sessions = page.brain.sessions
    deadline = time.monotonic() + 2
    while not sessions["kitchen"].routines_run and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sessions["kitchen"].routines_run == ["Lights out"] and sessions["bedroom"].routines_run == []


def test_a_satellite_which_doesnt_exist_is_handled_everywhere(served):
    ghost = "ghost"
    said = {"success": False, "message": "Ghost isn't connected."}

    def post(path, body):
        return json.loads(_ask(served, path, {**body, "satellite": ghost}, X_Nova="page")[2])

    assert post("/api/volume", {"category": "general", "percent": 5}) == said
    assert post("/api/mute", {"muted": True}) == said
    assert post("/api/music", {"action": "pause"}) == said
    assert post("/api/light", {"id": "light.kitchen", "on": True}) == said
    assert post("/api/run", {"id": "scene.relax"}) == said
    assert post("/api/alarms", {"time": "07:30"}) == {"success": False, "message": "There's no satellite called ghost."}
    assert _ask(served, "/api/state?satellite=ghost")[0] == 200
    # The page is shown the default's, and told so, rather than nothing for a name no chip is lit for.
    state = json.loads(_ask(served, "/api/state?satellite=ghost")[2])
    assert state["satellite"] == "bedroom" and state["volumes"] == json.loads(_ask(served, "/api/state")[2])["volumes"]
    assert _ask(served, "/api/cover?satellite=ghost")[0] == 404
    assert json.loads(_ask(served, "/api/music?satellite=ghost")[2]) == {"available": False,
                                                                       "why": "There's no satellite called ghost."}
    assert json.loads(_ask(served, "/api/home?satellite=ghost")[2]) == {"available": False,
                                                                      "message": page_module.NO_HOME}
    assert json.loads(_ask(served, "/api/live?satellite=ghost")[2]) == {"activity": "idle", "stoppable": False}
    assert served.brain.clock.alarms == []


def test_a_satellite_is_removed_or_made_the_default_on_the_page(served):
    served.brain.known = ["bedroom", "kitchen", "hall"]

    def post(path, name, **headers):
        return _ask(served, path, {"name": name}, **headers)

    # Only from the page itself, as every change.
    assert post("/api/satellites/remove", "kitchen")[0] == 403
    assert post("/api/satellites/default", "hall")[0] == 403
    assert served.brain.known == ["bedroom", "kitchen", "hall"]

    said = [json.loads(post(path, name, X_Nova="page")[2])
            for path, name in [("/api/satellites/remove", "kitchen"), ("/api/satellites/default", "hall"),
                               ("/api/satellites/remove", "ghost"), ("/api/satellites/default", "ghost")]]
    # The kitchen wasn't connected, so nothing could empty its copy.
    assert said == [{"success": True, "message": "Removed kitchen. It wasn't connected, so it still has a copy of its "
                                                 "alarms for the next week - wipe it or connect it before switching it on."},
                    {"success": True, "message": "Saved. Hall is the default now."},
                    {"success": False, "message": "There's no satellite called ghost."},
                    {"success": False, "message": "There's no satellite called ghost."}]
    assert served.brain.known == ["hall", "bedroom"]


def _journeys(tmp_path):
    """The real Journeys over a store of its own - the page only ever asks it who travels."""
    return Journeys(None, None, None, ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS), lambda: {})


def test_the_state_has_how_many_journeys_were_asked(files, tmp_path, monkeypatch):
    monkeypatch.setattr(journeys_module, "_month", lambda: "2026-11")
    journeys = _journeys(tmp_path)
    page = _page(journeys=journeys)
    assert page.state()["journeys"] == {"requests": 0, "cap": 3000}
    journeys.store.change(lambda new: new.update(month="2026-11", requests=4))
    assert page.state()["journeys"] == {"requests": 4, "cap": 3000}
    # Without journeys the brain has nothing to count.
    assert _page().state()["journeys"] is None


def test_a_satellite_is_marked_as_travelling_with_the_user_and_logged(files, tmp_path, caplog):
    journeys = _journeys(tmp_path)
    page = _page(sessions={"bedroom": FakeSession(), "car": FakeSession()}, journeys=journeys)
    assert [s["travels"] for s in page.state()["satellites"]] == [False, False]

    with caplog.at_level(logging.INFO):
        assert page.set_travels("car", True, LOGIN) == {"success": True, "message": "Saved. Car travels with you now."}
    assert f"Settings page: {LOGIN} made the car satellite travel with the user" in caplog.text
    assert journeys.travels("car") and not journeys.travels("bedroom")
    assert {s["name"]: s["travels"] for s in page.state()["satellites"]} == {"bedroom": False, "car": True}

    assert page.set_travels("car", False, LOGIN) == {"success": True, "message": "Saved. Car stays at home now."}
    assert not journeys.travels("car")
    assert [s["travels"] for s in page.state()["satellites"]] == [False, False]


def test_a_phone_and_a_mac_show_as_travelling_until_they_are_switched_off(files, tmp_path):
    journeys = _journeys(tmp_path)
    journeys.goes_out = lambda name: name in ("phone", "mac")
    page = _page(sessions={name: FakeSession() for name in ("bedroom", "phone", "mac")}, journeys=journeys)

    def shown():
        return {s["name"]: s["travels"] for s in page.state()["satellites"]}

    assert shown() == {"bedroom": False, "phone": True, "mac": True}
    assert page.set_travels("mac", False, LOGIN)["message"].endswith("stays at home now.")
    assert shown() == {"bedroom": False, "phone": True, "mac": False}
    # Removed and added again it is a new one, and travels.
    assert page.remove_satellite("mac", LOGIN)["success"]
    page.brain.known.append("mac")
    assert shown()["mac"] is True


def test_a_removed_satellite_doesnt_come_back_travelling(files, tmp_path, monkeypatch, caplog):
    journeys = _journeys(tmp_path)
    page = _page(sessions={"bedroom": FakeSession(), "car": FakeSession()}, journeys=journeys)
    assert page.set_travels("car", True, LOGIN)["success"]
    assert page.remove_satellite("car", LOGIN)["success"]
    assert not journeys.travels("car")
    # Added again under the same name, it is a satellite which stays at home.
    page.brain.known.append("car")
    assert {s["name"]: s["travels"] for s in page.state()["satellites"]} == {"bedroom": False, "car": False}

    # A save which fails is logged and leaves the removal made.
    assert page.set_travels("car", True, LOGIN)["success"]

    def full(change):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk, caplog.at_level(logging.ERROR):
        full_disk.setattr(journeys.store, "change", full)
        assert page.remove_satellite("car", LOGIN)["success"]
    assert "couldn't save that the removed car satellite" in caplog.text
    assert "car" not in page.brain.known
    # Without journeys there is nothing to clear.
    assert _page(sessions={"bedroom": FakeSession(), "car": FakeSession()}).remove_satellite("car", LOGIN)["success"]


def test_a_travels_change_which_cant_be_made_is_refused(files, tmp_path, monkeypatch, caplog):
    journeys = _journeys(tmp_path)
    page = _page(journeys=journeys)
    nonsense = {"success": False, "message": "That didn't make sense."}
    # In Python bool("false") is True, so nothing is coerced.
    assert page.set_travels("bedroom", "false", LOGIN) == nonsense
    assert page.set_travels("bedroom", 1, LOGIN) == nonsense
    assert page.set_travels("bedroom", None, LOGIN) == nonsense
    assert page.set_travels(["bedroom"], True, LOGIN) == nonsense
    assert page.set_travels(None, True, LOGIN) == nonsense
    assert page.set_travels("ghost", True, LOGIN) == {"success": False, "message": "There's no satellite called ghost."}
    assert journeys.store.get("travelling") == []

    def broken():
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    assert page.set_travels("bedroom", True, LOGIN) == {"success": False, "message": page_module.SATELLITES_UNREADABLE}
    del page.brain.satellites

    def full(change):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk, caplog.at_level(logging.ERROR):
        full_disk.setattr(journeys.store, "change", full)
        assert page.set_travels("bedroom", True, LOGIN) == {"success": False, "message": COULDNT_SAVE}
    assert "couldn't save" in caplog.text
    assert not journeys.travels("bedroom")


def test_without_journeys_no_satellite_travels_and_none_can_be_made_to(files):
    page = _page()
    assert [s["travels"] for s in page.state()["satellites"]] == [False]
    said = "Journeys need Home Assistant, which isn't set up. Add its address under Everything else, and its token under Keys."
    assert page.set_travels("bedroom", True, LOGIN) == {"success": False, "message": said}


def test_the_travels_route_needs_the_pages_own_header(served, tmp_path):
    served.brain.journeys = _journeys(tmp_path)
    assert _ask(served, "/api/satellites/travels", {"name": "bedroom", "on": True})[0] == 403
    assert not served.brain.journeys.travels("bedroom")
    said = json.loads(_ask(served, "/api/satellites/travels", {"name": "bedroom", "on": True}, X_Nova="page")[2])
    assert said == {"success": True, "message": "Saved. Bedroom travels with you now."}
    assert served.brain.journeys.travels("bedroom")


def _rooms(tmp_path, *seen):
    """The real SatelliteRooms, over a file of its own, with each satellite as its hello would have said it."""
    rooms = SatelliteRooms(str(tmp_path / "satellite_rooms.json"))
    for name, machine, saves_notes in seen:
        rooms.seen(name, False, machine, saves_notes)
    return rooms


def _three(tmp_path):
    """A page over a Pi, a PC called Desk and a Mac - and the rooms it keeps what they are in."""
    rooms = _rooms(tmp_path, ("home-assistant", "pi", False), ("pc", "pc", True), ("mac", "mac", True))
    rooms.set_called("pc", ["Desk"])
    sessions = {"home-assistant": FakeSession(), "pc": FakeSession(), "mac": FakeSession()}
    return _page(sessions=sessions, rooms=rooms)


def test_an_answer_names_a_satellite_as_its_row_on_the_page_is_headed(files, tmp_path):
    # A toast said "pc is the default now." under a row headed "Desk", and "home-assistant" of one headed "The Pi".
    page = _three(tmp_path)
    assert page.make_default("pc", LOGIN) == {"success": True, "message": "Saved. Desk is the default now."}
    assert page.make_default("mac", LOGIN)["message"] == "Saved. The Mac is the default now."
    assert page.hear_voice(1.0, LOGIN, "home-assistant")["message"] == "That's being said on the Pi."
    page.brain.sessions.pop("mac")
    assert page.set_muted(True, LOGIN, "mac") == {"success": False, "message": "The Mac isn't connected."}
    # Removed, it is said as it was until then.
    assert page.remove_satellite("home-assistant", LOGIN)["message"] == "Removed the Pi."
    # A name which is only a machine's, for one the brain has no other word for yet, is written as the page writes it.
    bare = _page(sessions={"bedroom": FakeSession(), "pc": FakeSession()})
    assert bare.make_default("pc", LOGIN)["message"] == "Saved. PC is the default now."
    assert bare.make_default("bedroom", LOGIN)["message"] == "Saved. Bedroom is the default now."
    # A name nothing is known by is said as it was sent.
    assert bare.make_default("ghost", LOGIN)["message"] == "There's no satellite called ghost."


def test_a_setting_saved_on_a_satellites_row_says_saved_first_and_an_act_does_not(files, tmp_path):
    # Every other save on the page answered "Saved. ...", and a satellite's row only what is now true.
    page = _three(tmp_path)
    assert page.make_default("mac", LOGIN)["message"] == "Saved. The Mac is the default now."
    assert page.set_ready_sound("mac", True, LOGIN)["message"] == "Saved. The Mac plays a sound when it's ready."
    assert page.set_opens("pc", False, LOGIN)["message"] == "Saved. Desk won't open things now."
    # Something done, not a setting kept, says what was done.
    assert page.hear_voice(1.0, LOGIN, "home-assistant")["message"] == "That's being said on the Pi."
    assert page.remove_satellite("home-assistant", LOGIN)["message"] == "Removed the Pi."


def test_other_names_just_given_are_said_of_the_name_a_satellite_had_until_then(files, tmp_path):
    # Said by the new one it would be "Desk is also called Desk and Study."
    rooms = _rooms(tmp_path, ("pc", "pc", True))
    page = _page(sessions={"pc": FakeSession()}, rooms=rooms)
    assert page.set_called("pc", "Desk, Study", LOGIN)["message"] == "Saved. The PC is also called Desk and Study."
    assert page.set_called("pc", "", LOGIN)["message"] == "Saved. Desk has no other names now."


def test_satellites_say_machine_called_and_notes(files, tmp_path):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False), ("pc", "pc", True), ("lab", "linux", False))
    rooms.set_called("pc", ["Desk", "computer"])
    page = _page(sessions={"bedroom": FakeSession(), "pc": FakeSession()}, known=["bedroom", "pc", "lab", "garage"],
                 rooms=rooms)
    assert {each["name"]: (each["machine"], each["called"], each["saves_notes"])
            for each in page.state()["satellites"]} == {
        "bedroom": ("pi", [], False), "pc": ("pc", ["Desk", "computer"], True), "lab": ("linux", [], False),
        # One the brain has never seen says nothing of itself.
        "garage": (None, [], False)}


def test_satellites_say_the_room_home_assistant_has_them_in_or_none(files, tmp_path):
    # Without it a satellite is a room of its own, and the page says why it might not know one.
    rooms = _rooms(tmp_path, ("bedroom", "pi", False), ("pc", "pc", True))
    rooms.set_area("bedroom", "Bedroom")
    page, _ = _running(files, "home_assistant:\n  url: http://homeassistant.local:8123\n", rooms=rooms,
                       sessions={"bedroom": FakeSession(), "pc": FakeSession()})
    assert {each["name"]: each["area"] for each in page.state()["satellites"]} == {"bedroom": "Bedroom", "pc": None}


def test_with_home_assistant_never_set_up_no_satellite_is_said_to_have_no_room(files, tmp_path):
    # Every row said what a room needs from Home Assistant, which read as a fault where there is none to ask.
    rooms = _rooms(tmp_path, ("bedroom", "pi", False), ("pc", "pc", True))
    page, _ = _running(files, rooms=rooms, sessions={"bedroom": FakeSession(), "pc": FakeSession()})
    assert [each["name"] for each in page.state()["satellites"] if "area" in each] == []


def test_satellites_say_what_the_brain_calls_them(files, tmp_path):
    # The Updates section names a satellite as the brain does: its machine's word, or the name he gave it, not its hostname.
    rooms = _rooms(tmp_path, ("home-assistant", "pi", False), ("pc", "pc", True))
    rooms.set_called("pc", ["Desk"])
    page = _page(sessions={"home-assistant": FakeSession(), "pc": FakeSession()}, rooms=rooms)
    assert {each["name"]: each["spoken"] for each in page.state()["satellites"]} == {
        "home-assistant": "the Pi", "pc": "Desk"}


APPS = [{"id": "a1", "name": "Grand Theft Auto V Enhanced", "kind": "game"},
        {"id": "a2", "name": "EA SPORTS FC™ 25", "kind": "game"},
        {"id": "a3", "name": "Overwatch", "kind": "game"}, {"id": "a4", "name": "Overwatch 2", "kind": "game"}]


class FakePCs:
    """Stands in for PCPower, listing the PCs the registry has."""

    def __init__(self, *devices):
        self.devices = devices

    def overview(self):
        return {"pcs": [{"device": each, "name": each.title(), "wake": None} for each in self.devices], "buttons": []}


def _opening(tmp_path, *pcs):
    """A page over a real rooms with a PC which has said it opens things, and a Mac which hasn't."""
    rooms = _rooms(tmp_path, ("pc", "pc", True), ("mac", "mac", True))
    page = _page(sessions={"pc": FakeSession(), "mac": FakeSession()}, rooms=rooms, pc=FakePCs(*pcs),
                 home=SimpleNamespace(app_devices=lambda: []))
    page.brain.computers.set_apps("pc", APPS)
    return page


def test_satellites_say_whether_they_open_things_and_what_they_found(files, tmp_path):
    page = _opening(tmp_path)
    page.brain.rooms.set_app_names("pc", {"gta": "Grand Theft Auto V Enhanced"})
    shown = {each["name"]: each for each in page.state()["satellites"]}
    # Whether it has ever said it opens things is the page's "opens"; whether he's left it on is "opens_on".
    assert (shown["pc"]["opens"], shown["pc"]["opens_on"], shown["pc"]["apps_found"]) == (True, True, 4)
    assert shown["pc"]["app_names"] == {"gta": "Grand Theft Auto V Enhanced"}
    # A Mac is a computer which opens things, as a PC is, before its list has come.
    assert (shown["mac"]["opens"], shown["mac"]["apps_found"]) == (True, 0)


def test_a_pc_keeps_its_switch_after_the_brain_restarts(files, tmp_path):
    # Not heard from since the brain started, asleep: still a PC or a Mac, so its switch and names stay.
    rooms = _rooms(tmp_path, ("pc", "pc", True), ("mac", "mac", True), ("pi", "pi", False))
    page = _page(sessions={}, known=["pc", "mac", "pi"], rooms=rooms, pc=FakePCs(),
                 home=SimpleNamespace(app_devices=lambda: []))
    shown = {each["name"]: each for each in page.state()["satellites"]}
    assert (shown["pc"]["opens"], shown["pc"]["apps_found"]) == (True, 0)
    assert shown["mac"]["opens"] is True and shown["pi"]["opens"] is False


def test_the_page_shows_and_saves_the_sound_when_a_satellite_is_ready(files, tmp_path, caplog):
    page = _opening(tmp_path)
    # On until he says otherwise, for every satellite whatever it can do.
    assert page.state()["satellites"][0]["ready_sound"] is True
    with caplog.at_level(logging.INFO):
        assert page.set_ready_sound("pc", False, LOGIN) == {"success": True, "message": "Saved. The PC won't play a sound when it's ready."}
    assert page.brain.rooms.ready_sound("pc") is False
    assert page.state()["satellites"][0]["ready_sound"] is False
    assert f"Settings page: {LOGIN} switched off the sound when the pc satellite is ready" in caplog.text
    assert page.set_ready_sound("pc", True, LOGIN)["message"] == "Saved. The PC plays a sound when it's ready."
    assert page.brain.rooms.ready_sound("pc") is True
    assert page.set_ready_sound("ghost", True, LOGIN)["success"] is False
    assert page.set_ready_sound("pc", "false", LOGIN) == {"success": False, "message": "That didn't make sense."}


def _computers(tmp_path, make_config):
    """
    A page over a Pi, a PC and a Mac, which all say they are connected, with Navidrome (or another) playing. The
    PC and the Mac record on a press, as the app which drives Feishin does.
    """
    rooms = _rooms(tmp_path, ("pi", "pi", False), ("pc", "pc", True), ("mac", "mac", True))
    for name, machine in (("pc", "pc"), ("mac", "mac")):
        rooms.seen(name, True, machine, True)
    sessions = {"pi": FakeSession(), "pc": FakeSession(), "mac": FakeSession()}
    return _page(sessions=sessions, rooms=rooms, config=make_config(music={"player": "navidrome"}))


def test_page_offers_it_only_for_a_computer_that_can(files, tmp_path, make_config):
    page = _computers(tmp_path, make_config)
    page.brain.sessions["pc"].satellite.feishin = True
    page.brain.sessions["pi"].satellite.feishin = True

    def offered():
        return {each["name"]: (each["music_in"], each["music_in_offered"]) for each in page.state()["satellites"]}

    # A PC which says it drives Feishin; a Mac which doesn't (its remote is off or no password); a Pi, which never does
    # whatever it says.
    assert offered() == {"pi": ("nova", False), "pc": ("nova", True), "mac": ("nova", False)}
    page.brain.rooms.set_music_in("pc", "feishin")
    assert offered()["pc"] == ("feishin", True)
    # Feishin is a Navidrome client: with Spotify as the player nothing is offered.
    page.brain.config = make_config(music={"player": "spotify"})
    assert offered()["pc"] == ("feishin", False)
    # A computer which isn't connected can't say, so it is offered as the machine it was last known as, and the app
    # checks when it connects.
    page.brain.config = make_config(music={"player": "navidrome"})
    page.brain.sessions.pop("mac")
    assert offered()["mac"] == ("nova", True)
    page.brain.sessions.pop("pi")
    assert offered()["pi"] == ("nova", False)


def test_a_computer_set_to_feishin_whose_app_cant_still_has_the_choice(files, tmp_path, make_config):
    # Set to Feishin, it has Feishin's player whatever its hello says, so the choice must stay on the page to
    # go back to Nova - with the line saying what Feishin needs beside it.
    page = _computers(tmp_path, make_config)
    page.brain.rooms.set_music_in("mac", "feishin")
    mac = next(each for each in page.state()["satellites"] if each["name"] == "mac")
    assert (mac["music_in"], mac["music_in_offered"], mac["music_in_missing"]) == ("feishin", True, True)


def test_a_wake_word_computer_is_never_offered_feishin(files, tmp_path, make_config):
    # Only the app on a push-to-talk computer drives Feishin: a computer which listens for a wake word has none.
    page = _computers(tmp_path, make_config)
    page.brain.rooms.seen("pc", False, "pc", True)
    page.brain.sessions["pc"].satellite.feishin = True
    page.brain.rooms.set_music_in("pc", "feishin")
    pc = next(each for each in page.state()["satellites"] if each["name"] == "pc")
    assert (pc["music_in_offered"], pc["music_in_missing"]) == (False, False)
    assert page.set_music_in("pc", "feishin", LOGIN) == {
        "success": False, "message": "Feishin is only for the Nova app on a PC or a Mac."}
    assert page.set_music_in("pc", "nova", LOGIN)["success"] is True


def test_route_saves_and_tells_the_satellite(files, tmp_path, make_config, caplog):
    page = _computers(tmp_path, make_config)
    pc = page.brain.sessions["pc"]
    page.brain.sessions["pc"].satellite.feishin = True
    heard = []
    page.brain.rooms.on_music_in_change(lambda name, value: heard.append((name, value)))
    with caplog.at_level(logging.INFO):
        assert page.set_music_in("pc", "feishin", LOGIN) == {"success": True, "message": "Saved. The PC plays its music in Feishin now."}
    assert page.brain.rooms.music_in("pc") == "feishin" and heard == [("pc", "feishin")]
    assert f"Settings page: {LOGIN} set the pc satellite to play its music in feishin" in caplog.text
    # The satellite is sent its state at once, with no restart, and only that one.
    assert (pc.states_sent, page.brain.sessions["mac"].states_sent) == (1, 0)
    assert page.set_music_in("pc", "nova", LOGIN)["message"] == "Saved. The PC plays its music in Nova now."
    assert page.brain.rooms.music_in("pc") == "nova" and pc.states_sent == 2
    # One which isn't connected is sent it as it connects.
    page.brain.sessions.pop("pc")
    assert page.set_music_in("pc", "feishin", LOGIN)["success"] is True


def test_the_route_refuses_what_makes_no_sense_or_cant_be(files, tmp_path, make_config, caplog, monkeypatch):
    page = _computers(tmp_path, make_config)
    nonsense = {"success": False, "message": "That didn't make sense."}
    for name, value in [("pc", "spotify"), ("pc", None), ("pc", True), (["pc"], "feishin"), (None, "nova"), ("pc", "Feishin")]:
        assert page.set_music_in(name, value, LOGIN) == nonsense
    assert page.set_music_in("ghost", "feishin", LOGIN) == {"success": False, "message": "There's no satellite called ghost."}
    # A Pi has no Feishin, and Feishin plays only Navidrome's music; going back to Nova is always allowed.
    assert page.set_music_in("pi", "feishin", LOGIN) == {
        "success": False, "message": "Feishin is only for a PC or a Mac."}
    assert page.set_music_in("pi", "nova", LOGIN)["success"] is True
    page.brain.config = make_config(music={"player": "spotify"})
    assert page.set_music_in("pc", "feishin", LOGIN) == {
        "success": False, "message": "Feishin plays Navidrome's music, and Spotify is the player."}
    assert page.set_music_in("pc", "nova", LOGIN)["success"] is True
    assert page.brain.rooms.music_in("pc") == "nova" and page.brain.sessions["pc"].states_sent == 1
    page.brain.config = make_config(music={"player": "navidrome"})

    def full(*args, **kwargs):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk, caplog.at_level(logging.ERROR):
        full_disk.setattr(page.brain.rooms, "set_music_in", full)
        assert page.set_music_in("pc", "feishin", LOGIN) == {"success": False, "message": COULDNT_SAVE}
    assert "couldn't save" in caplog.text


def test_the_music_in_route_needs_the_pages_own_header(served, tmp_path, make_config):
    served.brain.rooms = _rooms(tmp_path, ("pc", "pc", True))
    # Its app, which records on a press.
    served.brain.rooms.seen("pc", True, "pc", True)
    served.brain.known = ["pc"]
    served.brain.config = make_config(music={"player": "navidrome"})
    body = {"name": "pc", "value": "feishin"}
    assert _ask(served, "/api/satellites/music-in", body)[0] == 403
    assert served.brain.rooms.music_in("pc") == "nova"
    said = json.loads(_ask(served, "/api/satellites/music-in", body, X_Nova="page")[2])
    assert said == {"success": True, "message": "Saved. The PC plays its music in Feishin now."}
    assert served.brain.rooms.music_in("pc") == "feishin"


def test_set_opens_saves_the_switch(files, tmp_path, caplog):
    page = _opening(tmp_path)
    with caplog.at_level(logging.INFO):
        assert page.set_opens("pc", False, LOGIN) == {"success": True, "message": "Saved. The PC won't open things now."}
    assert page.brain.rooms.opens_things("pc") is False
    assert f"Settings page: {LOGIN} stopped the pc satellite opening things" in caplog.text
    assert page.set_opens("pc", True, LOGIN)["message"] == "Saved. The PC opens things now."
    assert page.brain.rooms.opens_things("pc") is True
    assert page.set_opens("ghost", True, LOGIN)["success"] is False
    assert page.set_opens("pc", "false", LOGIN) == {"success": False, "message": "That didn't make sense."}


def test_a_shortcut_is_saved_as_written_and_sent_at_once(files, tmp_path, caplog):
    page = _opening(tmp_path)
    with caplog.at_level(logging.INFO):
        assert page.set_shortcut("pc", "Alt+CTRL+N", LOGIN) == {"success": True,
                                                              "message": "Saved. The PC listens on Ctrl+Alt+N now."}
    # In the one form the app reads, whatever order and case it was typed in.
    assert page.brain.rooms.shortcut("pc") == "ctrl+alt+n"
    assert page.brain.sessions["pc"].states_sent == 1 and page.brain.sessions["mac"].states_sent == 0
    assert f"Settings page: {LOGIN} set the shortcut of the pc satellite to ctrl+alt+n" in caplog.text
    assert page.set_shortcut("pc", " shift + F5 ", LOGIN)["message"] == "Saved. The PC listens on Shift+F5 now."
    assert page.brain.rooms.shortcut("pc") == "shift+f5" and page.brain.sessions["pc"].states_sent == 2


def test_a_shortcut_for_a_satellite_which_is_away_is_saved_for_when_it_is_back(files, tmp_path):
    rooms = _rooms(tmp_path, ("pc", "pc", True))
    page = _page(sessions={}, known=["pc"], rooms=rooms)
    assert page.set_shortcut("pc", "ctrl+alt+m", LOGIN) == {"success": True, "message": "Saved. The PC listens on Ctrl+Alt+M now."}
    assert rooms.shortcut("pc") == "ctrl+alt+m"


def test_an_empty_shortcut_is_none(files, tmp_path, caplog):
    page = _opening(tmp_path)
    with caplog.at_level(logging.INFO):
        assert page.set_shortcut("pc", "  ", LOGIN) == {"success": True, "message": "Saved. The PC has no shortcut now."}
    # Kept as none, which isn't the default it started as.
    assert page.brain.rooms.shortcut("pc") == "" and page.brain.sessions["pc"].states_sent == 1
    assert f"Settings page: {LOGIN} took away the shortcut of the pc satellite" in caplog.text


def test_a_bad_shortcut_says_why_and_saves_nothing(files, tmp_path):
    page = _opening(tmp_path)
    for text, why in (("ctrl+alt", "A shortcut needs a key as well as Ctrl, Alt, Shift or Win."),
                      ("ctrl+alt+banana", "Nova doesn't know the key 'banana'."),
                      ("n", "A shortcut needs Ctrl, Alt, Shift or Win with the key, unless it's a function key.")):
        assert page.set_shortcut("pc", text, LOGIN) == {"success": False, "message": why}
    assert page.set_shortcut("pc", 5, LOGIN) == {"success": False, "message": "That didn't make sense."}
    assert page.set_shortcut(["pc"], "ctrl+alt+m", LOGIN) == {"success": False, "message": "That didn't make sense."}
    assert page.brain.rooms.shortcut("pc") == "ctrl+alt+n" and page.brain.sessions["pc"].states_sent == 0


def test_a_shortcut_which_cant_be_saved_says_so(files, tmp_path, monkeypatch):
    page = _opening(tmp_path)

    def refuse(name, text):
        raise OSError("disk full")

    monkeypatch.setattr(page.brain.rooms, "set_shortcut", refuse)
    assert page.set_shortcut("pc", "ctrl+alt+m", LOGIN) == {"success": False, "message": COULDNT_SAVE}
    assert page.brain.sessions["pc"].states_sent == 0


def test_a_shortcut_for_no_such_satellite_is_refused(files, tmp_path):
    page = _opening(tmp_path)
    assert page.set_shortcut("ghost", "ctrl+alt+m", LOGIN) == {"success": False,
                                                              "message": "There's no satellite called ghost."}
    assert page.brain.rooms.shortcut("ghost") == "ctrl+alt+n"


def test_satellites_say_their_shortcut_and_whether_its_taken(files, tmp_path):
    page = _opening(tmp_path)
    page.brain.rooms.set_shortcut("mac", "")
    page.brain.sessions["pc"].shortcut_taken = True
    shown = {each["name"]: each for each in page.state()["satellites"]}
    assert (shown["pc"]["shortcut"], shown["pc"]["shortcut_taken"]) == ("ctrl+alt+n", True)
    assert (shown["mac"]["shortcut"], shown["mac"]["shortcut_taken"]) == ("", False)
    # Away, nothing is holding it.
    away = _page(sessions={}, known=["pc"], rooms=_rooms(tmp_path, ("pc", "pc", True)))
    assert away.state()["satellites"][0]["shortcut_taken"] is False


def test_satellites_say_what_is_wrong_with_their_microphone(files, tmp_path):
    # A Mac which macOS isn't letting use the microphone looked connected and ready on the page.
    page = _opening(tmp_path)
    page.brain.sessions["mac"].satellite.mic_problem = "mic_refused"
    shown = {each["name"]: each for each in page.state()["satellites"]}
    assert (shown["mac"]["microphone"], shown["pc"]["microphone"]) == ("mic_refused", None)
    # One which isn't connected can't say.
    away = _page(sessions={}, known=["mac"], rooms=_rooms(tmp_path, ("mac", "mac", True)))
    assert away.state()["satellites"][0]["microphone"] is None


def test_a_macs_shortcut_is_shown_in_the_macs_own_key_names(files, tmp_path):
    page = _opening(tmp_path)
    shown = {each["name"]: each["shortcut"] for each in page.state()["satellites"]}
    assert shown == {"pc": "ctrl+alt+n", "mac": "ctrl+option+n"}
    # Typed back as shown, it is the same shortcut, kept in the one stored form.
    assert page.set_shortcut("mac", "ctrl+option+n", LOGIN)["success"] is True
    assert page.brain.rooms.shortcut("mac") == "ctrl+alt+n"


def test_app_names_saved_and_checked(files, tmp_path, caplog):
    page = _opening(tmp_path)
    rooms = page.brain.rooms
    with caplog.at_level(logging.INFO):
        said = page.set_app_names("pc", " GTA = Grand Theft Auto V Enhanced, FC = ea sports fc 25 ,", LOGIN)
    assert said == {"success": True, "message": "Saved. The PC has 2 other names for apps."}
    # Kept as said by the alias's plain form, with the app's name as it's listed.
    assert rooms.app_names("pc") == {"gta": "Grand Theft Auto V Enhanced", "fc": "EA SPORTS FC™ 25"}
    assert page.state()["satellites"][0]["app_names"] == rooms.app_names("pc")
    # An app it doesn't have, one which fits several, or a pair with no right side is refused: nothing is saved.
    kept = dict(rooms.app_names("pc"))
    assert page.set_app_names("pc", "GTA = Grand Theft Auto V Enhanced, X = Doom", LOGIN) == {
        "success": False, "message": "I can't find Doom on the PC."}
    page.brain.rooms.set_called("pc", ["Nathaniel's PC"])
    assert page.set_app_names("pc", "X = Doom", LOGIN)["message"] == "I can't find Doom on Nathaniel's PC."
    assert page.set_app_names("pc", "OW = overwatch", LOGIN)["success"] is True
    assert page.set_app_names("pc", "kept = Overwatch 2, X = Overwatc", LOGIN)["success"] is False
    assert page.set_app_names("pc", "GTA", LOGIN)["success"] is False
    assert page.set_app_names("pc", "= Overwatch", LOGIN)["success"] is False
    assert rooms.app_names("pc") == {"ow": "Overwatch"}
    assert kept != rooms.app_names("pc")
    # Empty clears them.
    assert page.set_app_names("pc", "", LOGIN) == {
        "success": True, "message": "Saved. Nathaniel's PC has no other names for apps now."}
    assert rooms.app_names("pc") == {}
    assert page.set_app_names("ghost", "GTA = Overwatch", LOGIN)["success"] is False
    assert page.set_app_names("pc", 3, LOGIN) == {"success": False, "message": "That didn't make sense."}


def test_app_names_are_limited_in_number_and_length(files, tmp_path):
    page = _opening(tmp_path)
    many = ", ".join(f"n{index} = Overwatch" for index in range(31))
    assert page.set_app_names("pc", many, LOGIN) == {"success": False, "message": "That's more than 30 names."}
    assert page.set_app_names("pc", f"{'x' * 41} = Overwatch", LOGIN) == {
        "success": False, "message": "A name can't be more than 40 characters."}
    assert page.set_app_names("pc", ", ".join(f"n{index} = Overwatch" for index in range(30)), LOGIN)["success"] is True
    assert page.set_app_names("pc", f"{'x' * 40} = Overwatch", LOGIN)["success"] is True
    assert page.brain.rooms.app_names("pc") == {"x" * 40: "Overwatch"}


def test_the_pc_choice_is_shown_only_with_more_than_one_pc(files, tmp_path, caplog):
    one = _opening(tmp_path, "desk")
    # With one PC there is nothing to choose from, and the state asks Home Assistant for nothing.
    assert one.home_choices_state()["satellite_pcs"] == []
    two = _opening(tmp_path, "desk", "laptop")
    assert two.home_choices_state()["satellite_pcs"] == [
        {"device": "desk", "name": "Desk"}, {"device": "laptop", "name": "Laptop"}]
    assert two.state()["satellites"][0]["pc_device"] is None
    with caplog.at_level(logging.INFO):
        assert two.set_pc("pc", "laptop", LOGIN) == {"success": True, "message": "Saved. The PC is the Laptop PC now."}
    assert two.state()["satellites"][0]["pc_device"] == "laptop"
    assert two.set_pc("pc", "nowhere", LOGIN)["success"] is False
    assert two.brain.rooms.pc_device("pc") == "laptop"
    assert two.set_pc("pc", None, LOGIN)["success"] is False


def test_the_satellites_state_never_asks_home_assistant_for_the_pcs(files, tmp_path):
    page = _opening(tmp_path, "desk", "laptop")

    def refuse():
        raise AssertionError("state asked Home Assistant")

    page.brain.pc.overview = refuse
    assert page.state()["satellites"][0]["opens"] is True


def test_the_search_site_is_on_the_page_as_a_choice_used_straight_away(files):
    page, _ = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    site = shown["computer.search_site"]
    assert site["label"] == "Search site for 'search for' on a computer" and site["choices"] == [
        "google", "duckduckgo", "bing"]
    assert site["value"] == "google"
    assert page.save_settings({"computer.search_site": "bing"}, LOGIN)["message"] == "Saved. It's used straight away."
    assert page.save_settings({"computer.search_site": "yahoo"}, LOGIN)["success"] is False


def test_a_computers_microphone_minutes_are_on_the_page_used_straight_away(files):
    page, _ = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    minutes = shown["computer.mic_mute_minutes"]
    # Said of any computer, as the Mac's mute lasts as long as the PC's, by the same setting.
    assert minutes["label"] == "Minutes a computer's microphone stays muted" and minutes["value"] == 60
    assert page.save_settings({"computer.mic_mute_minutes": 30}, LOGIN)["message"] == "Saved. It's used straight away."
    for refused in (0, -1, 2.5, 5000):
        assert page.save_settings({"computer.mic_mute_minutes": refused}, LOGIN)["success"] is False


def test_the_screen_orb_settings_are_on_the_page_used_straight_away(files):
    page, _ = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    orb = shown["computer.screen_orb"]
    assert orb["label"] == "Show Nova on the computer's screen while it listens and speaks"
    assert (orb["kind"], orb["value"]) == ("yes/no", True)
    place = shown["computer.screen_orb_place"]
    assert place["label"] == "Where on the screen" and place["value"] == "bottom centre"
    assert place["choices"] == ["bottom centre", "bottom left", "bottom right", "top centre", "top left", "top right"]
    size = shown["computer.screen_orb_size"]
    assert size["label"] == "Size on the screen" and size["value"] == "medium"
    assert size["choices"] == ["small", "medium", "large"]

    for key, value in (("computer.screen_orb", False), ("computer.screen_orb_place", "top left"),
                       ("computer.screen_orb_size", "large")):
        assert page.save_settings({key: value}, LOGIN)["message"] == "Saved. It's used straight away.", key
    assert page.save_settings({"computer.screen_orb_place": "middle"}, LOGIN)["success"] is False


def test_set_called_saves_trimmed_names(files, tmp_path, caplog):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    page = _page(rooms=rooms)
    with caplog.at_level(logging.INFO):
        assert page.set_called("bedroom", "Desk, , computer ", LOGIN) == {
            "success": True, "message": "Saved. The Pi is also called Desk and computer."}
    assert rooms.called("bedroom") == ["Desk", "computer"]
    assert page.state()["satellites"][0]["called"] == ["Desk", "computer"]
    assert f"Settings page: {LOGIN} gave the bedroom satellite the other names ['Desk', 'computer']" in caplog.text
    # Kept in the file, for the next time the brain starts.
    assert SatelliteRooms(rooms.path).called("bedroom") == ["Desk", "computer"]
    # What it said about itself is left alone.
    assert rooms.machine("bedroom") == "pi"
    # One name is said as one.
    assert page.set_called("bedroom", "Study", LOGIN)["message"] == "Saved. Desk is also called Study."


def test_set_called_refuses_too_many_or_too_long(files, tmp_path):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    rooms.set_called("bedroom", ["Kept"])
    page = _page(rooms=rooms)
    assert page.set_called("bedroom", "a, b, c, d, e, f", LOGIN) == {
        "success": False, "message": "That's more than 5 names."}
    assert page.set_called("bedroom", "x" * 31, LOGIN) == {
        "success": False, "message": "A name can't be more than 30 characters."}
    # Counted once trimmed.
    assert page.set_called("bedroom", f" {'x' * 31} ", LOGIN)["success"] is False
    assert rooms.called("bedroom") == ["Kept"]
    # Five names and thirty characters are as many as there can be, with what's empty left out.
    assert page.set_called("bedroom", f"a, b, c, d, {'x' * 30}, ,", LOGIN)["success"] is True
    assert rooms.called("bedroom") == ["a", "b", "c", "d", "x" * 30]


def test_set_called_refuses_a_name_with_no_words_in_it(files, tmp_path):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    page = _page(rooms=rooms)
    # Marks alone are no name anyone can say, so they'd be kept and never found.
    assert page.set_called("bedroom", "Desk, ?!", LOGIN) == {"success": False, "message": "?! has no words in it."}
    assert page.set_called("bedroom", "...", LOGIN)["success"] is False
    assert rooms.called("bedroom") == []
    # Marks among words are fine.
    assert page.set_called("bedroom", "Dad's room", LOGIN)["success"] is True


def test_set_called_refuses_a_name_another_has(files, tmp_path, caplog):
    page = _three(tmp_path)
    rooms = page.brain.rooms
    with caplog.at_level(logging.INFO):
        # Another satellite's page name, however it's capitalised or put - compared as it's said.
        for said in ("Desk", "desk", "The Desk", "my DESK", "Desk satellite"):
            assert page.set_called("mac", said, LOGIN) == {
                "success": False, "message": f"{said} is already what you call pc."}
        # Another satellite's own name, as a transcript would spell it.
        assert page.set_called("mac", "Home Assistant", LOGIN) == {
            "success": False, "message": "Home Assistant is already what you call home-assistant."}
        # One bad name of several spoils them all: nothing is saved.
        assert page.set_called("mac", "Laptop, Desk", LOGIN)["success"] is False
    assert rooms.called("mac") == []
    assert "gave the mac satellite" not in caplog.text
    # Its own name, and the names it already has, are its to keep.
    assert page.set_called("pc", "pc, Desk, Study", LOGIN)["success"] is True
    assert page.set_called("mac", "mac", LOGIN)["success"] is True
    # Another's is free once it's let go of.
    assert page.set_called("pc", "", LOGIN)["success"] is True
    assert page.set_called("mac", "Desk", LOGIN)["success"] is True


def test_set_called_refuses_another_satellites_machine_words_unless_its_own(files, tmp_path):
    page = _three(tmp_path)
    rooms = page.brain.rooms
    # "pc" on the Mac would take the PC's word from it, and so for each of the others.
    for name, said, other in [("mac", "pc", "pc"), ("mac", "My PC", "pc"), ("mac", "desktop", "pc"),
                              ("pc", "laptop", "mac"), ("pc", "MacBook", "mac"),
                              ("mac", "Raspberry Pi", "home-assistant"), ("pc", "pie", "home-assistant"),
                              ("home-assistant", "computer", "pc")]:
        assert page.set_called(name, said, LOGIN) == {
            "success": False, "message": f"{said} is already what you call {other}."}, (name, said)
    # "computer" is both the PC's and the Mac's, so either may be called it...
    assert page.set_called("pc", "computer", LOGIN)["success"] is True
    # ...but not both: once one is, it's a name another has, and "the computer" means that one.
    assert page.set_called("mac", "Computer", LOGIN) == {
        "success": False, "message": "Computer is already what you call pc."}
    assert page.set_called("mac", "laptop", LOGIN)["success"] is True
    assert rooms.called("pc") == ["computer"] and rooms.called("mac") == ["laptop"]
    assert page.set_called("pc", "", LOGIN)["success"] is True
    assert page.set_called("mac", "Computer", LOGIN)["success"] is True
    assert page.set_called("pc", "computer", LOGIN)["message"] == "computer is already what you call mac."
    # One whose machine isn't known has no words of its own, so it can't be called another's.
    page.brain.known.append("lab")
    assert page.set_called("lab", "Workshop", LOGIN)["success"] is True
    assert page.set_called("lab", "pc", LOGIN)["success"] is False


def test_set_called_refuses_unknown_satellite_and_odd_types(files, tmp_path, monkeypatch, caplog):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    page = _page(rooms=rooms)
    nonsense = {"success": False, "message": "That didn't make sense."}
    # The page sends the text box's text, so a list or a number is not what it sends.
    assert page.set_called("bedroom", ["Desk"], LOGIN) == nonsense
    assert page.set_called("bedroom", None, LOGIN) == nonsense
    assert page.set_called("bedroom", 5, LOGIN) == nonsense
    assert page.set_called(["bedroom"], "Desk", LOGIN) == nonsense
    assert page.set_called(None, "Desk", LOGIN) == nonsense
    assert page.set_called("ghost", "Desk", LOGIN) == {"success": False, "message": "There's no satellite called ghost."}
    # Nothing is made for a satellite which isn't there.
    assert "ghost" not in storage.load_json(rooms.path, {})
    assert rooms.called("bedroom") == []

    def broken():
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    assert page.set_called("bedroom", "Desk", LOGIN) == {"success": False, "message": page_module.SATELLITES_UNREADABLE}
    del page.brain.satellites

    def full(path, data, **how):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk, caplog.at_level(logging.ERROR):
        full_disk.setattr(satellite_rooms_module, "save_json", full)
        assert page.set_called("bedroom", "Desk", LOGIN) == {"success": False, "message": COULDNT_SAVE}
    assert "couldn't save" in caplog.text
    assert rooms.called("bedroom") == []


def test_set_called_empty_clears(files, tmp_path, caplog):
    rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    rooms.set_called("bedroom", ["Desk", "Study"])
    page = _page(rooms=rooms)
    with caplog.at_level(logging.INFO):
        assert page.set_called("bedroom", "", LOGIN) == {"success": True, "message": "Saved. Desk has no other names now."}
    assert rooms.called("bedroom") == []
    assert f"Settings page: {LOGIN} cleared the other names of the bedroom satellite" in caplog.text
    # Only commas and spaces left is the same as nothing.
    rooms.set_called("bedroom", ["Desk"])
    assert page.set_called("bedroom", " , ,", LOGIN)["success"] is True
    assert rooms.called("bedroom") == []


def test_the_called_route_needs_the_pages_own_header(served, tmp_path):
    served.brain.rooms = _rooms(tmp_path, ("bedroom", "pi", False))
    assert _ask(served, "/api/satellites/called", {"name": "bedroom", "called": "Desk"})[0] == 403
    assert served.brain.rooms.called("bedroom") == []
    said = json.loads(_ask(served, "/api/satellites/called", {"name": "bedroom", "called": "Desk, Study"},
                           X_Nova="page")[2])
    assert said == {"success": True, "message": "Saved. The Pi is also called Desk and Study."}
    assert served.brain.rooms.called("bedroom") == ["Desk", "Study"]


def test_a_broken_satellites_file_is_said_so_not_taken_for_no_satellite(files, caplog):
    page = _page()

    def broken():
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    page.brain.routines = Routines(path=str(files / "routines.json"))
    said = {"success": False, "message": "The satellites' file can't be read, so nothing was changed."}
    assert page.save_routine({"name": "Lights out", "steps": "turn off the lights", "satellite": "bedroom"},
                             LOGIN) == said
    assert page.brain.routines.all() == []
    # The default's needs no satellites file.
    assert page.save_routine({"name": "Lights out", "steps": "turn off the lights"}, LOGIN)["success"]
    assert page.add_satellite("study", LOGIN) == said
    assert page.new_password("bedroom", LOGIN) == said
    assert page.remove_satellite("bedroom", LOGIN) == said
    assert page.make_default("bedroom", LOGIN) == said
    assert "Settings page: couldn't read the satellites' file" in caplog.text


def test_the_page_loads_with_a_broken_satellites_file(served, caplog):
    def broken(*args):
        raise json.JSONDecodeError("Expecting value", "", 0)

    served.brain.satellites = served.brain.default_satellite = broken
    status, _, body = _ask(served, "/api/state")
    state = json.loads(body)
    # Said as broken, not as there being none - and everything else still shown.
    assert status == 200 and state["satellites"] == [] and state["satellites_unreadable"] is True
    assert state["memories"] == ["Your sister is called Amy."]
    assert json.loads(_ask(served, "/api/live")[2]) == {"activity": "idle", "stoppable": False}
    assert _page().state()["satellites_unreadable"] is False


def test_a_broken_satellites_file_is_logged_once_until_its_read_again(files, caplog):
    # The page asks for its state every twenty seconds.
    page = _page()
    known = page.brain.satellites

    def broken():
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    for _ in range(3):
        page.state()
    assert caplog.text.count("couldn't read the satellites' file") == 1

    # Readable again, then broken again, it's said again.
    page.brain.satellites = known
    page.state()
    page.brain.satellites = broken
    page.state()
    assert caplog.text.count("couldn't read the satellites' file") == 2


def test_the_page_works_with_no_satellite_added_at_all(files):
    page = _page(sessions={}, known=[])
    state = page.state()
    assert state["satellites"] == [] and state["satellite"] is None and state["volumes"] == {}
    assert page.add_alarm("07:30", None, LOGIN)["success"]
    assert page.brain.clock.alarms == [(7, 30, None, None)]
    assert page.set_volume("general", 5, LOGIN) == {"success": False, "message": "There's no satellite to do that on."}


def test_restarting_asks_the_brain_to_stop_for_a_restart(files):
    asked = []
    page = _page()
    page.brain.restart = lambda: asked.append("restart") or "Restarting."
    page._restart = None
    assert page.restart(LOGIN) == {"success": True, "message": "Restarting."} and asked == ["restart"]


# The clock displays

def _with_displays(files, **parts):
    """A page over a brain with the bedroom and the kitchen, and clocks kept in the test's own folder."""
    displays = Displays(str(files / "displays.json"))
    return _page(known=["bedroom", "kitchen"], displays=displays, **parts), displays


def test_a_removed_satellites_clocks_go_to_the_default_and_the_answer_says_so(files, caplog):
    # They went on naming it: dead for good, with nothing to say why.
    page, displays = _with_displays(files, sessions={"bedroom": FakeSession(), "kitchen": FakeSession()})
    counter, _ = displays.add("Kitchen counter", "kitchen")
    displays.add("Bedside", "bedroom")
    with caplog.at_level(logging.INFO):
        said = page.remove_satellite("kitchen", LOGIN)
    assert said == {"success": True, "message": "Removed kitchen. Its clock now hears through the default."}
    assert {each["name"]: each["satellite"] for each in displays.listed()} == {"Kitchen counter": None,
                                                                               "Bedside": "bedroom"}
    assert "Settings page: the Kitchen counter clock hears through the default now, as kitchen was removed" \
        in caplog.text
    # Two say so as two; none says nothing of clocks.
    displays.change(counter["id"], {"satellite": "bedroom"})
    displays.add("Hall", "bedroom")
    page.brain.sessions.pop("bedroom")
    assert page.remove_satellite("bedroom", LOGIN)["message"].endswith(
        "before switching it on. Its 3 clocks now hear through the default.")
    displays.add("Spare", None)
    page.brain.known.append("hall")
    assert page.remove_satellite("hall", LOGIN)["message"] == ("Removed hall. It wasn't connected, so it still has "
                                                                "a copy of its alarms for the next week - wipe it or "
                                                                "connect it before switching it on.")


def test_add_display_shows_the_key_once(files, caplog):
    caplog.set_level(logging.INFO)
    page, displays = _with_displays(files, display_server=SimpleNamespace(port=8767, serving=True))

    result = page.add_display("Desk", "bedroom", LOGIN)

    key = result["key"]
    assert result["success"] and result["message"] == "Added the Desk clock. Its password is shown only this once."
    assert result["display"] == {"id": "desk", "name": "Desk", "satellite": "bedroom", "brightness": 70,
                                 "home_after": 60}
    # Only the part after the address, which the page doesn't know - it's the brain's on the Wi-Fi.
    assert result["path"] == "/display#key=" + key
    assert displays.find(key)["id"] == "desk"
    state = page.state()
    assert state["displays"] == {"list": [result["display"]], "port": 8767}
    assert key not in json.dumps(state) and key not in caplog.text
    assert f"Settings page: {LOGIN} added the Desk clock" in caplog.text
    # One for no satellite of its own hears for the default.
    assert page.add_display("Hall", None, LOGIN)["display"]["satellite"] is None


def test_the_displays_port_is_0_while_the_server_isnt_listening(files):
    # Its port taken, say - so a new key's address doesn't point at a port nothing's on.
    page, _ = _with_displays(files, display_server=SimpleNamespace(port=8767, serving=False))
    assert page.state()["displays"]["port"] == 0


def test_a_new_display_key_is_shown_once_and_the_old_one_refused(files, caplog):
    caplog.set_level(logging.INFO)
    page, displays = _with_displays(files)
    old = page.add_display("Desk", "bedroom", LOGIN)["key"]

    result = page.new_display_key("desk", LOGIN)

    assert result["success"] and result["message"] == "The Desk clock has a new password. It's shown only this once."
    assert result["path"] == "/display#key=" + result["key"] and result["display"]["id"] == "desk"
    assert displays.find(old) is None and displays.find(result["key"])["id"] == "desk"
    assert result["key"] not in caplog.text and f"Settings page: {LOGIN} gave the Desk clock a new password" in caplog.text
    assert page.new_display_key("ghost", LOGIN) == {"success": False, "message": "There is no such clock."}


def test_display_satellite_must_be_known(files):
    page, displays = _with_displays(files)
    said = {"success": False, "message": "There's no satellite called ghost."}

    assert page.add_display("Desk", "ghost", LOGIN) == said
    assert displays.listed() == []

    page.add_display("Desk", "bedroom", LOGIN)
    assert page.change_display("desk", {"satellite": "ghost"}, LOGIN) == said
    assert displays.listed()[0]["satellite"] == "bedroom"
    # Another the brain lets in, or none, which is the default's.
    assert page.change_display("desk", {"satellite": "kitchen"}, LOGIN)["display"]["satellite"] == "kitchen"
    assert page.change_display("desk", {"satellite": None}, LOGIN)["display"]["satellite"] is None

    # A satellites' file which can't be read can't tell, so a satellite named is refused.
    def broken():
        raise json.JSONDecodeError("Expecting value", "", 0)

    page.brain.satellites = broken
    unreadable = {"success": False, "message": "The satellites' file can't be read, so nothing was changed."}
    assert page.add_display("Hall", "bedroom", LOGIN) == unreadable
    assert page.change_display("desk", {"satellite": "bedroom"}, LOGIN) == unreadable
    assert page.change_display("desk", {"brightness": 40}, LOGIN)["success"]


def test_change_display_saves_brightness(files, caplog):
    caplog.set_level(logging.INFO)
    page, displays = _with_displays(files)
    page.add_display("Desk", "bedroom", LOGIN)

    result = page.change_display("desk", {"brightness": 30, "home_after": 120}, LOGIN)

    assert result["success"] and result["message"] == "Saved. The Desk clock has it straight away."
    assert (result["display"]["brightness"], result["display"]["home_after"]) == (30, 120)
    # Kept, for the brain's next start.
    assert Displays(str(files / "displays.json")).listed()[0]["brightness"] == 30
    assert f"Settings page: {LOGIN} changed the Desk clock" in caplog.text
    # Displays' own sentence, as it says what's wrong.
    refused = page.change_display("desk", {"brightness": 101}, LOGIN)
    assert not refused["success"] and "brightness" in refused["message"]
    assert displays.listed()[0]["brightness"] == 30
    assert page.change_display("ghost", {"brightness": 40}, LOGIN) == {"success": False,
                                                                       "message": "There is no such clock."}


def test_remove_display(files, caplog):
    caplog.set_level(logging.INFO)
    page, displays = _with_displays(files)
    key = page.add_display("Desk", "bedroom", LOGIN)["key"]

    assert page.remove_display("desk", LOGIN) == {"success": True, "message": "Removed the Desk clock."}

    assert displays.listed() == [] and displays.find(key) is None
    assert page.state()["displays"]["list"] == []
    assert f"Settings page: {LOGIN} removed the Desk clock" in caplog.text
    assert page.remove_display("desk", LOGIN) == {"success": False, "message": "There is no such clock."}


def test_a_display_change_that_couldnt_be_saved_says_so(files, caplog):
    # A file which couldn't be read as the brain started is never saved over, as that
    # would lose the clocks' keys in it.
    (files / "displays.json").write_text("not json")
    page, displays = _with_displays(files)
    said = {"success": False, "message": "Couldn't save the clocks. Recent problems, under Status, says why."}

    assert page.add_display("Desk", None, LOGIN) == said
    assert page.remove_display("desk", LOGIN) == said
    assert (files / "displays.json").read_text() == "not json"
    assert "Settings page: couldn't save the clocks" in caplog.text


def test_display_routes_need_the_page_headers(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page, displays = _with_displays(files)
    page.start()
    try:
        add = {"display": {"name": "Desk", "satellite": "bedroom"}}
        # As another website open in the user's browser would send it.
        assert _ask(page, "/api/displays/add", add)[0] == 403
        assert displays.listed() == []

        def post(path, body):
            status, _, answer = _ask(page, path, body, X_Nova="page")
            assert status == 200
            return json.loads(answer)

        # The page's script adds the satellite looked after to every change, which mustn't be taken for the clock's.
        added = post("/api/displays/add", {**add, "satellite": "kitchen"})
        assert added["success"] and added["display"]["satellite"] == "bedroom"
        assert _ask(page, "/api/displays/remove", {"id": "desk"})[0] == 403
        assert post("/api/displays/change", {"id": "desk", "changes": {"brightness": 20}})["display"]["brightness"] == 20
        renewed = post("/api/displays/key", {"id": "desk"})
        assert renewed["success"] and displays.find(renewed["key"])["id"] == "desk"
        assert post("/api/displays/remove", {"id": "desk"})["success"] and displays.listed() == []
    finally:
        page.stop()


def test_the_page_has_the_clock_displays_section(served):
    html = _ask(served, "/")[2]
    script = _ask(served, "/settings.js")[2]
    assert b'id="displays"' in html and b'id="add-display"' in html and b"Clock displays</h2>" in html
    for path in (b'"/api/displays/add"', b'"/api/displays/change"', b'"/api/displays/key"', b'"/api/displays/remove"'):
        assert path in script
    # The key is put on the page only as text, as a satellite's password is.
    assert b'getElementById("display-key-text").textContent = ' in script
    # Emptied whole once a clock's added - its satellite too, which left chosen held back the update reload.
    assert b'getElementById("add-display").reset();' in script
    assert _page().state()["displays"] == {"list": [], "port": 0}


# The batteries

BATTERIES_NOW = 1_800_000_000.0


class FakeBatteryHome:
    """Answers batteries() as Home Assistant does, from what a test sets."""

    def __init__(self):
        self.fails = None
        self.people_now = []
        self.found = [
            # Not in name order, so the page's sorting is what puts the MacBook first.
            {"id": "sensor.s25_battery_level", "name": "s25", "level": 80, "changed": BATTERIES_NOW - 7200,
             "device": "d2", "maker": "samsung", "model": "SM-S938B", "charging": "Charging", "app": True},
            {"id": "sensor.macbook_battery_level", "name": "macbook", "level": 40, "changed": BATTERIES_NOW,
             "device": "d1", "maker": "Apple", "model": "Mac16,8", "charging": "Not Charging", "app": True},
        ]

    def batteries(self):
        if self.fails:
            raise self.fails
        return list(self.found)

    def people(self):
        return self.people_now


def _watched(tmp_path):
    """A page over a real battery watcher, which a test can find fault in Home Assistant with."""
    home = FakeBatteryHome()
    choices = BatteryChoices(str(tmp_path / "batteries.json"), mobile_marks=[5], other_marks=[15, 5])
    watcher = BatteryWatcher(home, choices, lambda message: True, lambda message, title: False, lambda: False,
                             check_every=60, stale_after=3600)
    return _page(batteries=watcher), home, choices


def _device(page, battery_id):
    return next(d for d in page.batteries_state()["devices"] if d["id"] == battery_id)


MAC = "sensor.macbook_battery_level"
PHONE = "sensor.s25_battery_level"


def test_the_batteries_are_listed_with_their_choices(files, tmp_path, monkeypatch):
    page, home, choices = _watched(tmp_path)
    monkeypatch.setattr(page_module.time, "time", lambda: BATTERIES_NOW)
    state = page.batteries_state()
    assert state["available"] is True and state["also_send_when_said"] is True
    # In name order, each with its choices and the age of a reading which has gone stale.
    assert [d["id"] for d in state["devices"]] == [MAC, PHONE]
    mac, phone = state["devices"]
    assert mac == {"id": MAC, "name": "MacBook", "level": 40, "charging": False, "stale": None, "kind": "other",
                   "enabled": True, "marks": [15, 5], "default_marks": [15, 5], "send_to_phone": True,
                   "changed": False}
    assert phone["kind"] == "mobile" and phone["charging"] is True and phone["stale"] == "2 hours"
    assert phone["marks"] == [5] and phone["send_to_phone"] is False
    choices.set(page.brain.batteries.read()[1], marks=[30, 10])
    assert _device(page, MAC)["marks"] == [30, 10] and _device(page, MAC)["default_marks"] == [15, 5]
    assert _device(page, MAC)["changed"] is True


def test_each_device_shows_who_decides_home_only_with_more_than_one_person(files, tmp_path):
    page, home, choices = _watched(tmp_path)
    # One person (or none) decides everything, so there is nothing to show.
    assert all("person" not in d for d in page.batteries_state()["devices"])
    home.people_now = [{"id": "person.a", "name": "Amy", "state": "home", "devices": ["d2"]}]
    assert all("person" not in d for d in page.batteries_state()["devices"])
    # With two, the one whose trackers include the device, else the first - as the watcher chooses.
    home.people_now = [{"id": "person.a", "name": "Amy", "state": "home", "devices": ["d2"]},
                       {"id": "person.b", "name": "Ben", "state": "not_home", "devices": ["d1"]}]
    assert _device(page, MAC)["person"] == "Ben" and _device(page, PHONE)["person"] == "Amy"
    # The MacBook is Ben's by its trackers; with no device of its own to match them it is the first person's.
    home.found[1]["device"] = None
    assert _device(page, MAC)["person"] == "Amy"


def test_a_batterys_warnings_can_be_switched_off_and_it_works_straight_away(files, tmp_path, caplog):
    page, home, choices = _watched(tmp_path)
    home.found[1]["level"] = 10
    with caplog.at_level(logging.INFO):
        result = page.set_battery(MAC, LOGIN, enabled=False)
    assert result["success"] and "restart" not in result["message"].lower()
    assert LOGIN in caplog.text and MAC in caplog.text
    assert not _device(page, MAC)["enabled"]
    assert choices.due(page.brain.batteries.read()) == []
    page.set_battery(MAC, LOGIN, enabled=True)
    assert [w.mark for w in choices.due(page.brain.batteries.read())] == [15]
    # Marks and the phone switch work the same way, and the defaults come back.
    assert page.set_battery(PHONE, LOGIN, marks=[50], send_to_phone=True)["success"]
    assert _device(page, PHONE)["marks"] == [50] and _device(page, PHONE)["send_to_phone"] is True
    assert page.set_battery(PHONE, LOGIN, reset=True)["success"]
    assert _device(page, PHONE)["marks"] == [5] and _device(page, PHONE)["send_to_phone"] is False


@pytest.mark.parametrize("marks, said", [
    ([150, 5], "whole number"), ([5, 5], "must be different"), ([5, 10, 15], "needs two marks"),
    ([1.5, 10], "whole number"), ([0, 10], "whole number")])
def test_marks_which_dont_make_sense_are_refused(files, tmp_path, marks, said):
    page, home, choices = _watched(tmp_path)
    result = page.set_battery(MAC, LOGIN, marks=marks)
    assert not result["success"] and said in result["message"]
    assert _device(page, MAC)["marks"] == [15, 5]
    # One mark is too few for the Mac, and two too many for the phone.
    assert "needs two marks" in page.set_battery(MAC, LOGIN, marks=[5])["message"]
    assert "needs one mark" in page.set_battery(PHONE, LOGIN, marks=[5, 10])["message"]


def test_a_battery_change_which_cant_be_understood_or_saved_is_refused(files, tmp_path, monkeypatch):
    page, home, choices = _watched(tmp_path)
    # In Python bool("false") is True, so nothing is coerced.
    for bad in ({"enabled": "false"}, {"send_to_phone": 0}, {"marks": "15"}):
        assert page.set_battery(MAC, LOGIN, **bad) == {"success": False, "message": "That didn't make sense."}
    # A True in the marks is refused by the choices, with their own sentence.
    assert not page.set_battery(MAC, LOGIN, marks=[True, 5])["success"]
    assert page.set_battery_also_send("no", LOGIN)["success"] is False
    assert choices.also_send_when_said is True

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(choices._store, "change", full)
    assert page.set_battery(MAC, LOGIN, enabled=False) == {"success": False, "message": COULDNT_SAVE}
    assert page.set_battery(MAC, LOGIN, reset=True) == {"success": False, "message": COULDNT_SAVE}
    assert page.set_battery_also_send(False, LOGIN) == {"success": False, "message": COULDNT_SAVE}


def test_a_battery_home_assistant_doesnt_show_just_now_is_refused(files, tmp_path):
    page, home, choices = _watched(tmp_path)
    result = page.set_battery("sensor.gone_battery_level", LOGIN, enabled=False)
    assert not result["success"] and "sensor.gone_battery_level" not in choices._state["devices"]
    import requests
    home.fails = requests.ConnectionError("down")
    assert not page.set_battery(MAC, LOGIN, enabled=False)["success"]
    assert MAC not in choices._state["devices"]


def test_also_send_when_said_can_be_switched_off(files, tmp_path):
    page, home, choices = _watched(tmp_path)
    assert page.set_battery_also_send(False, LOGIN)["success"]
    assert choices.also_send_when_said is False and page.batteries_state()["also_send_when_said"] is False
    assert page.set_battery_also_send(True, LOGIN)["success"] and choices.also_send_when_said


def test_the_section_says_when_home_assistant_cant_be_reached(files, tmp_path):
    import requests
    page, home, choices = _watched(tmp_path)
    home.fails = requests.ConnectionError("down")
    state = page.batteries_state()
    assert state["available"] is False and "Home Assistant" in state["message"]
    # Nor does it with nothing to reach it with.
    assert _page().batteries_state()["available"] is False
    home.fails = ValueError("not JSON")
    assert page.batteries_state()["available"] is False


def test_a_battery_change_needs_the_pages_own_header(files, tmp_path):
    page, home, choices = _watched(tmp_path)
    page.start()
    try:
        body = {"id": MAC, "enabled": False}
        assert _ask(page, "/api/batteries", body)[0] == 403
        assert _ask(page, "/api/batteries/also", {"on": False})[0] == 403
        assert _ask(page, "/api/batteries", body, X_Nova="page", Sec_Fetch_Site="cross-site")[0] == 403
        assert choices.enabled(MAC) and choices.also_send_when_said
        assert json.loads(_ask(page, "/api/batteries")[2])["devices"][0]["id"] == MAC
        assert json.loads(_ask(page, "/api/batteries", body, X_Nova="page")[2])["success"]
        assert json.loads(_ask(page, "/api/batteries/also", {"on": False}, X_Nova="page")[2])["success"]
        assert not choices.enabled(MAC) and not choices.also_send_when_said
        # No server error for nonsense.
        assert json.loads(_ask(page, "/api/batteries", {"enabled": False}, X_Nova="page")[2])["success"] is False
    finally:
        page.stop()


# Football

# What the page says of a part, or a button, without Home Assistant: its NO_HOME, written out.
NOT_CONNECTED = "This needs Home Assistant, which isn't set up. Add its address under Everything else, and its token under Keys."


def _team(team_id, name, stale=False):
    """A followed team as Home Assistant shows it, with no matches."""
    return Team(id=team_id, name=name, asked=name, stale=stale, now=None, next=(), last=())


class FakeFootball:
    """Stands in for Football: what read() gives is the box as a test sets it, and a follow or unfollow is noted."""

    def __init__(self):
        self.fails = None
        self.reading = Reading(teams=(_team("285", "Stevenage"), _team("364", "Liverpool")),
                               unknown=("Stevnage",), trimmed=False)
        self.followed, self.unfollowed, self.put_back_asked = [], [], []
        # What putting a team back answers with, for a test which has it refused.
        self.put_back_says = {"success": True, "message": "You're following Everton again."}
        # Set for a test which has a follow wait, as one does for Home Assistant to show the team.
        self.waiting_in_follow = self.let_follow_finish = None

    def read(self):
        if self.fails:
            raise self.fails
        return self.reading

    def follow(self, name):
        self.followed.append(name)
        if self.waiting_in_follow:
            self.waiting_in_follow.set()
            assert self.let_follow_finish.wait(5)
        return {"success": True, "message": f"You're now following {name}."}

    def unfollow(self, name, keep=False):
        self.unfollowed.append(name)
        said = {"success": True, "message": f"You've stopped following {name}."}
        # As Football does: what it took out, only for a caller which keeps it.
        return {**said, "removed": {"entry": name, "at": 0, "called": name, "found": True}} if keep else said

    def put_back(self, removed):
        self.put_back_asked.append(removed)
        return self.put_back_says


def _football_page(tmp_path):
    """A page over a fake Football and the real choices the brain's watcher would have, to change and look at."""
    football = FakeFootball()
    choices = FootballChoices(str(tmp_path / "football.json"))
    return _page(football=football, football_watcher=SimpleNamespace(choices=choices)), football, choices


def test_the_followed_teams_are_listed_with_their_switches(files, tmp_path):
    page, football, choices = _football_page(tmp_path)
    choices.set("364", "Liverpool", "goals", False)
    state = page.football_state()
    assert state["available"] is True and state["unknown"] == ["Stevnage"] and state["trimmed"] is False
    assert [team["name"] for team in state["teams"]] == ["Stevenage", "Liverpool"]
    assert state["teams"][1] == {"id": "364", "name": "Liverpool", "stale": False,
                                 "switches": {"starting": True, "goals": False, "half_time": True,
                                              "second_half": True, "full_time": True}}
    # A team whose data is old says so, and Home Assistant leaving some out is passed on.
    football.reading = Reading(teams=(_team("285", "Stevenage", stale=True),), unknown=(), trimmed=True)
    state = page.football_state()
    assert state["teams"][0]["stale"] is True and state["unknown"] == [] and state["trimmed"] is True


def test_a_switch_is_changed_and_used_straight_away(files, tmp_path, caplog):
    page, football, choices = _football_page(tmp_path)
    with caplog.at_level(logging.INFO):
        result = page.set_football("285", "half_time", False, LOGIN)
    assert result["success"] and "restart" not in result["message"].lower()
    assert choices.enabled("285", "half_time") is False and choices.enabled("285", "goals") is True
    assert LOGIN in caplog.text and "285" in caplog.text
    # It is kept by the team's id, with its name beside it, and is what the page shows from then on.
    assert choices._state["teams"]["285"]["name"] == "Stevenage"
    assert page.football_state()["teams"][0]["switches"]["half_time"] is False
    assert page.set_football("285", "half_time", True, LOGIN)["success"]
    assert choices.enabled("285", "half_time") is True


def test_a_football_change_which_makes_no_sense_is_refused(files, tmp_path, monkeypatch):
    page, football, choices = _football_page(tmp_path)
    nonsense = {"success": False, "message": "That didn't make sense."}
    # In Python bool("false") is True, so nothing is coerced; and an id or a kind which isn't text isn't one.
    assert page.set_football("285", "goals", "false", LOGIN) == nonsense
    assert page.set_football("285", "goals", 0, LOGIN) == nonsense
    assert page.set_football(285, "goals", False, LOGIN) == nonsense
    assert page.set_football("285", None, False, LOGIN) == nonsense
    assert page.set_football(["285"], "goals", False, LOGIN) == nonsense
    # A kind there is no switch for, and a team Home Assistant isn't showing, are said as they are.
    refused = page.set_football("285", "corners", False, LOGIN)
    assert refused["success"] is False and "corners" in refused["message"]
    assert page.set_football("999", "goals", False, LOGIN) == {
        "success": False, "message": "Home Assistant isn't showing that team right now."}
    # Nor is one changed while football can't be read, which is said as the section says it.
    football.fails = FootballUnavailable(CANT_GET)
    assert page.set_football("285", "goals", False, LOGIN) == {"success": False, "message": CANT_GET}
    football.fails = None

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(choices._store, "change", full)
    assert page.set_football("285", "goals", False, LOGIN) == {"success": False, "message": COULDNT_SAVE}
    monkeypatch.undo()
    # Nothing was changed by any of it.
    assert choices._state["teams"] == {}
    assert page.football_state()["teams"][0]["switches"] == dict.fromkeys(
        ("starting", "goals", "half_time", "second_half", "full_time"), True)


def test_unfollowing_on_the_page_offers_an_undo_which_puts_the_team_back(files, tmp_path, caplog):
    # Remove under a team unfollowed it at once, with no way back but following it again.
    page, football, choices = _football_page(tmp_path)
    with caplog.at_level(logging.INFO):
        unfollowed = page.unfollow_football("Everton", LOGIN)
    # Only the token, never what was taken out, which stays on the brain.
    assert set(unfollowed) == {"success", "message", "undo"} and len(unfollowed["undo"]) >= 20
    assert unfollowed["undo"] not in caplog.text
    # Refused - Home Assistant out of reach, say - it can be tried again.
    football.put_back_says = {"success": False, "message": "I can't reach Home Assistant right now."}
    assert page.undo(unfollowed["undo"], LOGIN) == football.put_back_says
    football.put_back_says = {"success": True, "message": "You're following Everton again."}
    assert page.undo(unfollowed["undo"], LOGIN) == football.put_back_says
    assert football.put_back_asked == [{"entry": "Everton", "at": 0, "called": "Everton", "found": True}] * 2
    # Once, as any Undo.
    assert page.undo(unfollowed["undo"], LOGIN) == {"success": False, "message": "That can't be undone now."}
    # With nothing taken out there is nothing to undo.
    football.unfollow = lambda name, keep=False: {"success": False, "message": "You're not following Chelsea."}
    assert page.unfollow_football("Chelsea", LOGIN) == {"success": False, "message": "You're not following Chelsea."}


def test_following_and_unfollowing_from_the_page(files, tmp_path, caplog):
    page, football, choices = _football_page(tmp_path)
    with caplog.at_level(logging.INFO):
        assert page.follow_football("Arsenal", LOGIN) == {"success": True, "message": "You're now following Arsenal."}
        unfollowed = page.unfollow_football("Everton", LOGIN)
    assert (unfollowed["success"], unfollowed["message"]) == (True, "You've stopped following Everton.")
    assert football.followed == ["Arsenal"] and football.unfollowed == ["Everton"]
    assert LOGIN in caplog.text and "Arsenal" in caplog.text and "Everton" in caplog.text
    # Football takes what it's given to be text with a team's name in it, so nothing else gets that far.
    for bad in (None, 7, True, ["Arsenal"], {"name": "Arsenal"}, "", "   ", "\n"):
        assert page.follow_football(bad, LOGIN) == {"success": False, "message": "That didn't make sense."}
        assert page.unfollow_football(bad, LOGIN) == {"success": False, "message": "That didn't make sense."}
    assert football.followed == ["Arsenal"] and football.unfollowed == ["Everton"]


def test_a_follow_which_waits_for_home_assistant_doesnt_hold_up_other_changes(files, tmp_path):
    # A follow waits up to half a minute for Home Assistant to show the team, and the page's other
    # changes, which take its saving lock, mustn't wait with it.
    page, football, choices = _football_page(tmp_path)
    football.waiting_in_follow, football.let_follow_finish = threading.Event(), threading.Event()
    follow = threading.Thread(target=page.follow_football, args=("Arsenal", LOGIN))
    follow.start()
    try:
        assert football.waiting_in_follow.wait(5)
        assert page._saving.acquire(timeout=1), "a follow is holding the page's saving lock"
        page._saving.release()
        assert page.set_football("285", "goals", False, LOGIN)["success"]
    finally:
        football.let_follow_finish.set()
        follow.join(5)
    assert not follow.is_alive() and football.followed == ["Arsenal"]


def test_the_section_says_when_football_cant_be_read(files, tmp_path):
    page, football, choices = _football_page(tmp_path)
    football.fails = FootballUnavailable(CANT_GET)
    assert page.football_state() == {"available": False, "message": "I can't get football right now."}
    football.fails = FootballUnavailable(NOT_SET_UP)
    assert page.football_state() == {"available": False, "message": NOT_SET_UP}
    # Nor does it with nothing to reach Home Assistant with - and nothing is changed then, or raises.
    for bare in (_page(), _page(football=football), _page(football_watcher=SimpleNamespace(choices=choices))):
        assert bare.football_state() == {"available": False, "message": page_module.NO_HOME}
        assert bare.set_football("285", "goals", False, LOGIN) == {"success": False, "message": NOT_CONNECTED}
    bare = _page()
    assert bare.follow_football("Arsenal", LOGIN) == {"success": False, "message": NOT_CONNECTED}
    assert bare.unfollow_football("Arsenal", LOGIN) == {"success": False, "message": NOT_CONNECTED}
    assert football.followed == [] and football.unfollowed == [] and choices._state["teams"] == {}


def test_a_football_change_needs_the_pages_own_header(files, tmp_path):
    page, football, choices = _football_page(tmp_path)
    page.start()
    try:
        body = {"id": "285", "kind": "goals", "on": False}
        assert _ask(page, "/api/football", body)[0] == 403
        assert _ask(page, "/api/football/follow", {"name": "Arsenal"})[0] == 403
        assert _ask(page, "/api/football/unfollow", {"name": "Everton"})[0] == 403
        assert _ask(page, "/api/football", body, X_Nova="page", Sec_Fetch_Site="cross-site")[0] == 403
        assert choices.enabled("285", "goals") and football.followed == [] and football.unfollowed == []
        state = json.loads(_ask(page, "/api/football")[2])
        assert state["available"] is True and state["teams"][0]["id"] == "285"
        assert json.loads(_ask(page, "/api/football", body, X_Nova="page")[2])["success"]
        assert not choices.enabled("285", "goals")
        assert json.loads(_ask(page, "/api/football/follow", {"name": "Arsenal"}, X_Nova="page")[2])["success"]
        assert json.loads(_ask(page, "/api/football/unfollow", {"name": "Everton"}, X_Nova="page")[2])["success"]
        assert football.followed == ["Arsenal"] and football.unfollowed == ["Everton"]
        # No server error for nonsense: a missing key, or a name which isn't text.
        for path, nonsense in (("/api/football", {"kind": "goals"}), ("/api/football/follow", {}),
                               ("/api/football/follow", {"name": 7}), ("/api/football/unfollow", {"name": ["Everton"]})):
            assert json.loads(_ask(page, path, nonsense, X_Nova="page")[2]) == {
                "success": False, "message": "That didn't make sense."}
        assert football.followed == ["Arsenal"] and football.unfollowed == ["Everton"]
    finally:
        page.stop()


# Clean songs

class FakeCleanCheck:
    """Stands in for the library check - see clean_check.py - part way through, as it says so."""

    STATE = {"running": True, "phase": "checking", "done": 111, "total": 398, "current": "Gunna - endless",
             "last_finished": 1763290000.0, "paused": False, "error": None, "held": 2,
             "swapped": [{"name": "Travis Scott - SICKO MODE", "reason": "", "song_id": "d1"}],
             "only_clean": [], "unsure": [{"name": "Artist - Known", "reason": "heard 4 of 10 swears"}],
             "couldnt": []}

    def __init__(self):
        self.started = self.stopped = 0
        self.put_back_asked = []

    def state(self):
        return dict(self.STATE)

    def put_back(self, song_id):
        self.put_back_asked.append(song_id)
        return {"success": True, "message": "Gunna - endless is back in the library as explicit."}

    def start(self):
        self.started += 1
        return {"success": True, "message": "Checking the library."}

    def stop(self):
        self.stopped += 1
        return {"success": True, "message": "The library check will stop after this song."}


def test_the_clean_song_settings_are_under_music_and_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    labels = {name: shown[f"clean_check.{name}"]["label"] for name in ("swap_tries", "music_folder", "soulsync_admin")}
    assert labels == {"swap_tries": "Tries to swap a clean song", "music_folder": "Music folder",
                      "soulsync_admin": "SoulSync admin profile"}
    assert all(shown[f"clean_check.{name}"]["used"] == NOW for name in labels)
    tries = shown["clean_check.swap_tries"]
    assert (tries["value"], tries["min"], tries["max"], tries["whole"]) == (2, 0, 5, True)
    assert shown["clean_check.music_folder"]["value"] == "/mnt/music"
    # The thresholds were set from a test on real songs, so they stay in config.yaml.
    assert not {"clean_check.lyric_minimum", "clean_check.explicit_share", "clean_check.clean_share"} & set(shown)

    result = page.save_settings({"clean_check.swap_tries": "3", "clean_check.music_folder": "/srv/music",
                                 "clean_check.soulsync_admin": "nova"}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert running.section("clean_check")["swap_tries"] == 3
    assert running.section("clean_check")["music_folder"] == "/srv/music"
    assert running.section("clean_check")["soulsync_admin"] == "nova"
    for tries in ("6", "-1", "1.5"):
        assert not page.save_settings({"clean_check.swap_tries": tries}, LOGIN)["success"]
    assert running.section("clean_check")["swap_tries"] == 3


def test_keeping_clean_songs_out_is_one_switch_under_music_off_by_default_and_used_straight_away(files):
    page, running = _running(files)
    settings = page.state()["settings"]
    shown = {setting["key"]: setting for setting in settings}
    switch = shown["clean_check.enabled"]

    assert switch["label"] == "Keep clean songs out of the library"
    # It says what leaves the house when it's on, in the line under its label.
    assert "artist and title" in switch["help"] and "Deezer" in switch["help"] and "LRCLIB" in switch["help"]
    assert (switch["kind"], switch["value"], switch["used"]) == ("yes/no", False, NOW)
    # The first of the clean songs' settings, as it switches the rest.
    keys = [setting["key"] for setting in settings]
    assert keys.index("clean_check.enabled") < min(keys.index(key) for key in keys
                                                    if key.startswith("clean_check.") and key != "clean_check.enabled")

    assert page.save_settings({"clean_check.enabled": True}, LOGIN)["success"]
    assert running.section("clean_check")["enabled"] is True


def test_the_nightly_check_and_weekly_note_are_under_music_and_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    names = ("nightly", "nightly_time", "weekly_note", "weekly_day", "weekly_time")
    assert {name: shown[f"clean_check.{name}"]["label"] for name in names} == {
        "nightly": "Check the library every night", "nightly_time": "Nightly library check at",
        "weekly_note": "Send a weekly note", "weekly_day": "Weekly note on", "weekly_time": "Weekly note at"}
    assert all(shown[f"clean_check.{name}"]["used"] == NOW for name in names)
    assert {name: shown[f"clean_check.{name}"]["value"] for name in names} == {
        "nightly": True, "nightly_time": "05:30", "weekly_note": True, "weekly_day": "Monday", "weekly_time": "09:30"}
    assert shown["clean_check.nightly"]["kind"] == shown["clean_check.weekly_note"]["kind"] == "yes/no"
    assert shown["clean_check.nightly_time"]["form"] == shown["clean_check.weekly_time"]["form"] == "time"
    assert shown["clean_check.weekly_day"]["form"] == "day"
    keys = [setting["key"] for setting in page.state()["settings"]]
    assert keys.index("clean_check.soulsync_admin") < keys.index("clean_check.nightly") < keys.index(
        "clean_check.weekly_time") < keys.index("football.kickoff_minutes")

    result = page.save_settings({"clean_check.nightly": False, "clean_check.nightly_time": "04:45",
                                 "clean_check.weekly_day": "friday", "clean_check.weekly_time": "18:00"}, LOGIN)

    assert result == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    clean_check = running.section("clean_check")
    # The day is kept as it was written.
    assert (clean_check["nightly"], clean_check["nightly_time"], clean_check["weekly_day"],
            clean_check["weekly_time"]) == (False, "04:45", "friday", "18:00")
    assert page.save_settings({"clean_check.weekly_day": "Funday"}, LOGIN) == {
        "success": False, "message": "Weekly note on should be a day of the week, from Monday to Sunday."}
    assert not page.save_settings({"clean_check.nightly_time": "5am"}, LOGIN)["success"]
    assert running.section("clean_check")["weekly_day"] == "friday"


def test_soulsyncs_admin_password_is_saved_and_never_shown(files, caplog):
    caplog.set_level(logging.INFO)
    page = _page()
    assert {key["name"]: key["label"] for key in page.state()["keys"]}["SOULSYNC_ADMIN_PASSWORD"] == "SoulSync admin"

    assert page.set_key("SOULSYNC_ADMIN_PASSWORD", "made-up-admin-password", LOGIN)["success"]

    assert 'SOULSYNC_ADMIN_PASSWORD="made-up-admin-password"' in (files / ".env").read_text()
    state = page.state()
    assert {key["name"]: key["set"] for key in state["keys"]}["SOULSYNC_ADMIN_PASSWORD"]
    assert "made-up-admin-password" not in json.dumps(state) and "made-up-admin-password" not in caplog.text


def test_the_page_shows_the_library_check_and_starts_and_stops_it(files, caplog):
    caplog.set_level(logging.INFO)
    check = FakeCleanCheck()
    page = _page(clean_check=check)
    # With no settings to read the switch from, the check's own refusal says it.
    shown = {**FakeCleanCheck.STATE, "switched_off": None}
    assert page.clean_state() == shown
    page.start()
    try:
        assert json.loads(_ask(page, "/api/clean")[2]) == shown
        # Changes only from the page itself, as every other.
        assert _ask(page, "/api/clean/check", {})[0] == 403
        assert _ask(page, "/api/clean/stop", {})[0] == 403
        assert (check.started, check.stopped) == (0, 0)

        assert json.loads(_ask(page, "/api/clean/check", {}, X_Nova="page")[2]) == {
            "success": True, "message": "Checking the library."}
        assert json.loads(_ask(page, "/api/clean/stop", {}, X_Nova="page")[2]) == {
            "success": True, "message": "The library check will stop after this song."}
        assert (check.started, check.stopped) == (1, 1)
    finally:
        page.stop()
    assert f"Settings page: {LOGIN} asked to check the library for clean songs" in caplog.text
    assert f"Settings page: {LOGIN} asked to stop the library check" in caplog.text


def test_the_library_check_tells_the_page_when_keeping_clean_songs_out_is_switched_off(files):
    page, _ = _running(files, clean_check=FakeCleanCheck())
    # Off, as a new install has it: the block says so and where the switch is, by its label.
    off = page.clean_state()
    assert off["switched_off"] == ('Switched off. To check the library, switch on '
                                   '"Keep clean songs out of the library" below.')
    # Everything else is as the check says, so songs already listed stay listed.
    assert {key: value for key, value in off.items() if key != "switched_off"} == FakeCleanCheck.STATE

    assert page.save_settings({"clean_check.enabled": True}, LOGIN)["success"]
    assert page.clean_state()["switched_off"] is None


def test_the_page_puts_a_left_out_song_back_for_the_page_only(files, caplog):
    caplog.set_level(logging.INFO)
    check = FakeCleanCheck()
    page = _page(clean_check=check)
    page.start()
    try:
        assert _ask(page, "/api/clean/put-back", {"song_id": "e1"})[0] == 403
        assert check.put_back_asked == []

        answer = json.loads(_ask(page, "/api/clean/put-back", {"song_id": "e1"}, X_Nova="page")[2])
        assert answer == {"success": True, "message": "Gunna - endless is back in the library as explicit."}
        # A song id which isn't text is refused before anything is asked.
        refused = json.loads(_ask(page, "/api/clean/put-back", {"song_id": 7}, X_Nova="page")[2])
        assert refused["success"] is False
        assert check.put_back_asked == ["e1"]
    finally:
        page.stop()
    assert f"Settings page: {LOGIN} asked to put a Left out song back" in caplog.text


# Updates

class FakeUpdates:
    """Stands in for what is known of each machine's version - see updates.py - as it says it."""

    VERSIONS = {"brain": {"version": "b" * 40, "short": "bbbbbbb", "date": "2026-11-26"},
                "satellites": [
                    {"name": "pi", "version": "a" * 40, "short": "aaaaaaa", "date": "2026-11-20", "connected": True,
                     "state": "behind", "reason": None, "command": None},
                    {"name": "pc", "version": None, "short": "unknown", "date": None, "connected": False,
                     "state": "needs_you", "reason": "Needs a new package", "command": "pip install thing"}]}

    def __init__(self):
        self.asked = []

    def versions(self, known):
        self.asked.append(list(known))
        return self.VERSIONS


class FakeBrainUpdate:
    """Stands in for the brain's own update - see brain_update.py - with the outcome it kept."""

    OUTCOME = {"state": "done", "at": "2026-11-26T09:30:00+00:00", "from": "a" * 40, "to": "b" * 40,
               "reason": None, "command": None, "needs_you": []}

    def __init__(self, running=False):
        self.running = running
        self.waiting = None
        self.started = []

    def outcome(self):
        return dict(self.OUTCOME)

    def start(self, asked_at):
        self.started.append(asked_at)
        return "Updating. I'll be back in a minute."


def test_the_updates_section_lists_every_machine_and_its_state(files):
    updates, update = FakeUpdates(), FakeBrainUpdate(running=True)
    page = _page(known=["pi", "pc"], updates=updates, update=update)
    reads = []
    names = page.brain.satellites
    page.brain.satellites = lambda: reads.append(1) or names()
    shown = page.state()["updates"]
    assert shown == {"versions": FakeUpdates.VERSIONS, "last": FakeBrainUpdate.OUTCOME, "running": True,
                     "waiting": None}
    # Every satellite he has, in the order the brain lists them.
    # The names the page read once for the whole state, not read again.
    assert updates.asked == [["pi", "pc"]] and len(reads) == 1
    assert _page().state()["updates"] is None
    update.waiting = {"what": "talking", "satellite": "pi"}
    assert _page(known=["pi"], updates=FakeUpdates(), update=update).state()["updates"]["waiting"] == {
        "what": "talking", "satellite": "pi"}


def test_where_a_phones_app_is_fetched_from_is_told_only_at_the_tailscale_address(npm):
    # It names where Nova's code is published, which nothing through the proxy does: the page there
    # says that there's a newer app, and where to open the page for it.
    class WithPhone(FakeRelease):
        def versions(self, known):
            return {"brain": {}, "satellites": [
                {"name": "phone", "state": "new_app", "app": 1, "newest": 2,
                 "get": "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"}]}

    npm.brain.updates, npm.brain.update = WithPhone(), FakeBrainUpdate()
    status, _, body = _through_npm(npm, "/api/state", cookie=npm.logins.make())
    phone, = json.loads(body)["updates"]["versions"]["satellites"]
    assert (status, phone["state"], phone["newest"], phone["get"]) == (200, "new_app", 2, None)
    assert b"github.com" not in body
    phone, = json.loads(_ask(npm, "/api/state")[2])["updates"]["versions"]["satellites"]
    assert phone["get"] == "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"


def test_update_nova_starts_one_and_says_who(files, caplog):
    caplog.set_level(logging.INFO)
    update = FakeBrainUpdate()
    page = _page(updates=FakeUpdates(), update=update)
    assert page.start_update(LOGIN) == {"success": True, "message": "Updating. I'll be back in a minute."}
    # Asked at the settings page, not at a satellite.
    assert update.started == [None]
    assert f"Settings page: {LOGIN} started an update" in caplog.text
    page.start()
    try:
        assert _ask(page, "/api/update", {})[0] == 403
        assert update.started == [None]
        assert json.loads(_ask(page, "/api/update", {}, X_Nova="page")[2]) == {
            "success": True, "message": "Updating. I'll be back in a minute."}
        assert update.started == [None, None]
    finally:
        page.stop()


def test_update_nova_works_through_the_proxy_with_its_login(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    update = FakeBrainUpdate()
    page = _npm_page(files, password=PASSWORD)
    page.brain.updates, page.brain.update = FakeUpdates(), update
    page.start()
    try:
        assert _through_npm(page, "/api/update", {}, X_Nova="page")[0] == 401
        assert update.started == []
        _, token = _log_in(page)
        status, _, body = _through_npm(page, "/api/update", {}, cookie=token, X_Nova="page")
        assert (status, json.loads(body)["success"]) == (200, True)
        assert update.started == [None]
        assert _through_npm(page, "/api/state", cookie=token)[0] == 200
    finally:
        page.stop()


def test_the_idle_wait_is_a_setting_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}["updates.idle_wait_minutes"]
    assert shown["label"] == "Minutes to wait for Nova to be free before updating"
    assert shown["used"] == NOW
    assert (shown["value"], shown["min"], shown["max"], shown["whole"]) == (10, 1, 60, True)
    assert page.save_settings({"updates.idle_wait_minutes": "15"}, LOGIN)["success"]
    assert running.section("updates")["idle_wait_minutes"] == 15
    for bad in ("0", "61", "2.5"):
        assert not page.save_settings({"updates.idle_wait_minutes": bad}, LOGIN)["success"]
    assert running.section("updates")["idle_wait_minutes"] == 15


def _code_before(tmp_path, settings_before):
    """
    A scratch clone at two commits, as an update leaves the brain's: the code before, whose
    config.yaml is the one given, and the code now. Returns the clone and the two commits.
    """
    import subprocess

    clone = tmp_path / "clone"
    clone.mkdir()

    def git(*arguments):
        return subprocess.run(["git", "-C", str(clone), "-c", "user.name=Nova", "-c", "user.email=nova@example.com",
                               *arguments], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    (clone / "config.yaml").write_text(settings_before)
    git("add", "config.yaml")
    git("commit", "-q", "-m", "Before")
    before = git("rev-parse", "HEAD")
    shutil.copyfile(paths.DEFAULTS_FILE, clone / "config.yaml")
    git("commit", "-q", "-a", "--allow-empty", "-m", "The update")
    return clone, before, git("rev-parse", "HEAD")


def _just_updated(files, page, settings_before):
    """Gives a page's brain an update it has just restarted into, which can still be taken back."""
    from voice_assistant.brain_update import BrainUpdate

    clone, before, now = _code_before(files, settings_before)
    folder = files / "update"
    folder.mkdir()
    (folder / "previous").write_text(before + "\n")
    page.brain.update = BrainUpdate(page.brain, now, str(folder), lambda: {}, project=str(clone))
    return folder


def test_a_setting_the_code_before_doesnt_know_isnt_saved_while_the_update_can_be_taken_back(files, tmp_path):
    # The take-back moves only the code back. The code before refuses a settings file naming a
    # setting it doesn't know, so with one saved in the update's first minute, a brain taken back
    # then would never start again.
    before = "ntfy:\n  url: \"\"\n  quiet_from: \"\"\nmusic:\n  song_download_minutes: 10\n"
    page, running = _running(files)
    folder = _just_updated(files, page, before)
    own = (files / "config.yaml").read_text()

    refused = page.save_settings({"updates.idle_wait_minutes": "15"}, LOGIN)

    assert refused == {"success": False, "message": (
        "Minutes to wait for Nova to be free before updating can't be saved yet. Nova has just updated and "
        "could still go back to the version before, which doesn't have it. Try again in a minute.")}
    assert (files / "config.yaml").read_text() == own and running.section("updates")["idle_wait_minutes"] == 10
    # Which is what it is kept from: the code before, started on the file as it would have been saved.
    (tmp_path / "before.yaml").write_text(before)
    (tmp_path / "saved.yaml").write_text(own + "updates:\n  idle_wait_minutes: 15\n")
    with pytest.raises(ConfigError, match="there's no 'updates' section"):
        Config(path=str(tmp_path / "saved.yaml"), defaults=str(tmp_path / "before.yaml"))
    # A setting the code before has is saved as ever, and so is one put back to what ships,
    # which takes its line out.
    assert page.save_settings({"music.song_download_minutes": "5"}, LOGIN)["success"]
    assert page.save_settings({"updates.idle_wait_minutes": "10"}, LOGIN)["success"]
    # Once the new code has held, there is nothing to go back to, and it is saved.
    (folder / "previous").unlink()
    assert page.save_settings({"updates.idle_wait_minutes": "15"}, LOGIN)["success"]
    assert running.section("updates")["idle_wait_minutes"] == 15


def test_code_before_which_cant_be_read_is_taken_for_not_knowing_a_setting(files):
    page, running = _running(files)
    folder = _just_updated(files, page, "music:\n  song_download_minutes: 10\n")
    (folder / "previous").write_text("0" * 40 + "\n")
    assert not page.save_settings({"updates.idle_wait_minutes": "15"}, LOGIN)["success"]
    # A note which names the code now running is no way back at all.
    (folder / "previous").write_text(page.brain.update.version + "\n")
    assert page.save_settings({"updates.idle_wait_minutes": "15"}, LOGIN)["success"]


def test_what_updates_follow_is_a_row_under_updates_used_straight_away(files):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}["updates.follow"]
    assert (shown["label"], shown["help"], shown["used"]) == (
        "Updates follow", "Every change brings work in progress too", NOW)
    # An install whose file has no line follows every change, and the row says so.
    assert (shown["value"], shown["choices"]) == ("every_change", ["releases", "every_change"])
    saved = page.save_settings({"updates.follow": "releases"}, LOGIN)
    assert saved == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    # In the file, which is where the update scripts read it at the next press.
    assert yaml.safe_load((files / "config.yaml").read_text())["updates"] == {"follow": "releases"}
    assert running.section("updates")["follow"] == "releases"
    assert not page.save_settings({"updates.follow": "main"}, LOGIN)["success"]
    # Put back, its line goes, which is every change again.
    assert page.save_settings({"updates.follow": "every_change"}, LOGIN)["success"]
    assert "updates" not in yaml.safe_load((files / "config.yaml").read_text())


def test_updates_follow_isnt_saved_while_the_update_which_brought_it_can_be_taken_back(files, tmp_path):
    # The code before the row: this tree's config.yaml without the line. It can only meet
    # "follow: releases" in a brain's settings if the row was saved in the first minute of the
    # update which brought it (set-up writes the line only for a new install, which is never
    # taken back past its own code), and started on that it would stop for good.
    shipped = open(paths.DEFAULTS_FILE).read()
    before = re.sub(r"\n  follow: \"every_change\"\n", "\n", shipped)
    assert before != shipped
    page, running = _running(files)
    folder = _just_updated(files, page, before)
    own = (files / "config.yaml").read_text()

    refused = page.save_settings({"updates.follow": "releases"}, LOGIN)

    assert refused == {"success": False, "message": (
        "Updates follow can't be saved yet. Nova has just updated and could still go back to the version "
        "before, which doesn't have it. Try again in a minute.")}
    assert (files / "config.yaml").read_text() == own
    # The code before, started on what would have been saved.
    (tmp_path / "before.yaml").write_text(before)
    (tmp_path / "saved.yaml").write_text(own + "updates:\n  follow: releases\n")
    with pytest.raises(ConfigError, match="'updates.follow' isn't a setting"):
        Config(path=str(tmp_path / "saved.yaml"), defaults=str(tmp_path / "before.yaml"))
    # Once the new code has held, it is saved - and every later update is from code which has the row.
    (folder / "previous").unlink()
    assert page.save_settings({"updates.follow": "releases"}, LOGIN)["success"]
    assert yaml.safe_load((files / "config.yaml").read_text())["updates"] == {"follow": "releases"}


def test_updates_follow_is_saved_at_once_after_an_update_from_code_which_has_it(files):
    page, running = _running(files)
    _just_updated(files, page, open(paths.DEFAULTS_FILE).read())
    assert page.save_settings({"updates.follow": "releases"}, LOGIN)["success"]


def test_the_updates_section_is_in_the_list():
    with open(os.path.join(page_module.WEB_FOLDER, "settings_list.js")) as file:
        script = file.read()
    starts = {name: re.findall(r'"([a-z_]+\.)"', keys)
              for name, keys in re.findall(r'^\s*\{ id: "([a-z]+)", .* starts: (\[.*?\]) \},$', script, re.M)}
    assert starts["updates"] == ["updates."]
    assert '{ id: "updates", name: "Updates", group: "nova", icon: "i-server"' in script
    with open(os.path.join(page_module.WEB_FOLDER, "settings.html")) as file:
        html = file.read()
    assert 'id="section-updates"' in html and 'id="updates-button"' in html


# The lists, sending, the weather and the PCs

class FakeChoicesHome:
    """Stands in for Home Assistant's lists, weather, devices, PCs and Wake-on-LAN buttons. The ids are made up."""

    def __init__(self):
        self.fails = None
        self.pressed = []
        self.lists = [
            {"id": "todo.shopping_list", "name": "Shopping list", "count": 3, "aliases": ["groceries"]},
            {"id": "todo.todo", "name": "todo", "count": 0, "aliases": []}]
        self.weather = [{"id": "weather.forecast_home", "name": "Forecast Home", "state": "sunny", "attributes": {},
                         "reported": None},
                        {"id": "weather.cabin", "name": "Cabin", "state": "sunny", "attributes": {}, "reported": None}]
        self.devices = [
            {"device": "d1", "name": "s25-ultra", "maker": "samsung", "model": "SM-S938B", "notify": "mobile_app_s25",
             "tracker": None, "place": None},
            {"device": "d2", "name": "macbook", "maker": "Apple", "model": "Mac16,8", "notify": "mobile_app_macbook",
             "tracker": None, "place": None},
            {"device": "d3", "name": "old-tablet", "maker": "Amazon", "model": "Fire", "notify": None,
             "tracker": None, "place": None}]
        entries = [Entry("button.desk_off", "mqtt", "desk", None, "desk_shutdown", "Shutdown", (), False),
                   Entry("sensor.desk_cpu", "mqtt", "desk", None, "desk_cpu", "CPU Load", (), False),
                   Entry("button.wake_desk_pc", "wake_on_lan", None, None, "wake_desk_pc", None, (), False),
                   Entry("button.wake_nas", "wake_on_lan", None, None, "wake_nas", None, (), False)]
        self.registry_read = Snapshot(entries={entry.entity_id: entry for entry in entries},
                                      devices={"desk": {"name": "Desk PC", "maker": "HASS.Agent Team"}},
                                      areas={}, read_at=0.0)
        self.names = {"button.wake_desk_pc": "Wake Desk PC", "button.wake_nas": "Wake NAS"}

    def _fail(self):
        if self.fails:
            raise self.fails

    def todo_lists(self):
        self._fail()
        return [dict(found) for found in self.lists]

    def weather_entities(self):
        self._fail()
        return [dict(found) for found in self.weather]

    def app_devices(self):
        self._fail()
        return [dict(found) for found in self.devices]

    def snapshot(self):
        return self.registry_read

    def states(self):
        self._fail()
        # The PC is off, so every one of HASS.Agent's entities on it is unavailable.
        return [{"entity_id": entity, "state": "unavailable" if entry.platform == "mqtt" else "unknown",
                 "attributes": {"friendly_name": self.names[entity]} if entity in self.names else {}}
                for entity, entry in self.registry_read.entries.items()]

    def press(self, entity_id):
        self.pressed.append(entity_id)


def _home_page(files, phone="", **home_changes):
    """A page over Nova with Home Assistant set up, and its real lists, weather and PC choices."""
    home = FakeChoicesHome()
    for name, value in home_changes.items():
        setattr(home, name, value)

    def store(name, defaults):
        return ChoiceStore(str(files / name), defaults)

    page = _page(home=home, ntfy=Ntfy("http://ntfy.local", phone=phone),
                 lists=Lists(home, store("lists.json", {"main": None})),
                 weather=Weather(home, store("weather.json", {"entity": None})),
                 pc=PCPower(home, store("pcs.json", {"wake": {}})))
    return page, home


def test_sending_says_how_each_device_is_reached(files):
    page, home = _home_page(files, phone="my-phone")
    # The phone through ntfy, a Mac through Home Assistant - and a tablet with no notify service
    # isn't one Nova can send to.
    assert page.home_choices_state()["sending"] == [
        {"name": "MacBook", "how": "Through Home Assistant"},
        {"name": "S25 Ultra", "how": "Through ntfy, to the topic under Notifications"}]
    page, home = _home_page(files)
    assert page.home_choices_state()["sending"][1] == {
        "name": "S25 Ultra", "how": "Through ntfy, once a topic for your phone is set under Notifications"}


def test_the_lists_weather_and_pcs_are_shown_and_chosen_from_the_page(files, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page, home = _home_page(files)
    page.start()
    try:
        def change(path, body):
            return json.loads(_ask(page, path, body, X_Nova="page")[2])

        def shown():
            status, headers, body = _ask(page, "/api/home-choices")
            assert status == 200 and headers["Cache-Control"] == "no-store"
            return json.loads(body)

        caplog.set_level(logging.DEBUG)
        state = shown()
        assert state["lists"] == [
            {"id": "todo.shopping_list", "name": "Shopping list", "count": 3, "aliases": ["groceries"], "main": False},
            {"id": "todo.todo", "name": "todo", "count": 0, "aliases": [], "main": True}]
        # The first by entity id is the one used until another is chosen.
        assert [(entity["id"], entity["chosen"]) for entity in state["weather"]] == [
            ("weather.forecast_home", False), ("weather.cabin", True)]
        assert state["pcs"] == {"pcs": [{"device": "desk", "name": "Desk PC", "wake": None}],
                                "buttons": [{"id": "button.wake_desk_pc", "name": "Wake Desk PC"},
                                            {"id": "button.wake_nas", "name": "Wake NAS"}]}

        saved = {"success": True, "message": "Saved. It's used straight away."}
        assert change("/api/lists/main", {"id": "todo.shopping_list"}) == saved
        assert change("/api/weather", {"id": "weather.forecast_home"}) == saved
        assert change("/api/pcs/wake", {"device": "desk", "button": "button.wake_desk_pc"}) == saved
        state = shown()
        assert [found["main"] for found in state["lists"]] == [True, False]
        assert [entity["chosen"] for entity in state["weather"]] == [True, False]
        assert state["pcs"]["pcs"][0]["wake"] == "button.wake_desk_pc"
        # Used straight away.
        assert page.brain.pc.act("on")["message"] == "Turning your PC on."
        assert home.pressed == ["button.wake_desk_pc"]
        assert _ask(page, "/api/lists/main", {"id": "todo.todo"})[0] == 403

        # Only what Home Assistant has just now, never what the page says.
        gone = "Home Assistant isn't showing that"
        assert change("/api/lists/main", {"id": "todo.made_up"})["message"].startswith(gone)
        assert change("/api/weather", {"id": "light.kitchen"})["message"].startswith(gone)
        assert change("/api/pcs/wake", {"device": "desk", "button": "button.desk_off"})["message"].startswith(gone)
        assert change("/api/pcs/wake", {"device": "nobody", "button": "button.wake_nas"})["message"].startswith(gone)
        for path, body in (("/api/lists/main", {"id": 7}), ("/api/weather", {"id": ["weather.cabin"]}),
                           ("/api/pcs/wake", {"device": "desk", "button": None})):
            assert change(path, body) == {"success": False, "message": "That didn't make sense."}
        assert page.brain.lists.choices.get("main") == "todo.shopping_list"

        # A hardware address never reaches the journal: nothing is logged of an entity id.
        kept = " ".join(record.getMessage() for record in caplog.records if record.levelno >= logging.INFO)
        assert "chose which button wakes a PC" in kept
        for private in ("button.", "wake_desk_pc", "todo.", "weather."):
            assert private not in kept, private
    finally:
        page.stop()


def test_a_wake_button_chosen_for_another_pc_is_moved_and_the_page_says_so(files):
    page, home = _home_page(files)
    study = [Entry("button.study_off", "mqtt", "study", None, "study_shutdown", "Shutdown", (), False),
             Entry("sensor.study_cpu", "mqtt", "study", None, "study_cpu", "CPU Load", (), False)]
    home.registry_read = Snapshot(
        entries={**home.registry_read.entries, **{entry.entity_id: entry for entry in study}},
        devices={**home.registry_read.devices, "study": {"name": "Study PC", "maker": "HASS.Agent Team"}},
        areas={}, read_at=0.0)
    # Chosen the wrong way round, each can still be put right.
    assert page.choose_wake("desk", "button.wake_nas", LOGIN)["success"] is True
    assert page.choose_wake("study", "button.wake_desk_pc", LOGIN)["success"] is True
    assert page.choose_wake("desk", "button.wake_desk_pc", LOGIN) == {
        "success": True, "message": "Saved. Study PC no longer has a Wake-on-LAN button."}
    assert page.choose_wake("study", "button.wake_nas", LOGIN) == {
        "success": True, "message": "Saved. It's used straight away."}
    assert [pc["wake"] for pc in page.home_choices_state()["pcs"]["pcs"]] == ["button.wake_desk_pc", "button.wake_nas"]


def test_each_home_choice_needs_only_its_own_part(files):
    # Built together from Home Assistant on the brain - but each is checked by itself, so
    # one missing never raises in another's place.
    page, home = _home_page(files)
    page.brain.lists = None
    assert page.choose_main_list("todo.todo", LOGIN) == {"success": False, "message": NOT_CONNECTED}
    assert page.choose_weather("weather.cabin", LOGIN)["success"] is True
    assert page.choose_wake("desk", "button.wake_nas", LOGIN)["success"] is True
    state = page.home_choices_state()
    assert state["available"] and state["lists"] == [] and state["weather"] is not None

    page, home = _home_page(files)
    page.brain.weather = page.brain.pc = None
    assert page.choose_weather("weather.cabin", LOGIN)["success"] is False
    assert page.choose_wake("desk", "button.wake_nas", LOGIN)["success"] is False
    state = page.home_choices_state()
    assert state["available"] and state["lists"] and state["weather"] is None and state["pcs"] is None


def test_a_choice_which_cant_be_saved_or_read_says_so(files, monkeypatch):
    page, home = _home_page(files)

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(page.brain.lists.choices, "change", full)
    assert page.choose_main_list("todo.todo", LOGIN) == {"success": False, "message": COULDNT_SAVE}
    home.fails = requests.ConnectionError("down")
    gone = {"success": False, "message": "Nova can't reach Home Assistant right now."}
    assert page.choose_main_list("todo.todo", LOGIN) == gone
    assert page.choose_weather("weather.cabin", LOGIN) == gone
    assert page.choose_wake("desk", "button.wake_nas", LOGIN) == gone


def test_home_choices_without_home_assistant_say_so(files):
    page = _page()
    assert page.home_choices_state() == {"available": False, "message": NOT_CONNECTED}
    assert page.choose_main_list("todo.todo", LOGIN) == {"success": False, "message": NOT_CONNECTED}
    assert page.choose_weather("weather.cabin", LOGIN)["success"] is False
    assert page.choose_wake("desk", "button.wake_nas", LOGIN)["success"] is False

    # Unreachable is said as the batteries say it.
    page, home = _home_page(files)
    home.fails = requests.ConnectionError("down")
    assert page.home_choices_state() == {"available": False, "message": "Nova can't reach Home Assistant right now."}


def test_the_weather_and_pcs_are_left_out_without_a_choice(files):
    lonely = FakeChoicesHome().registry_read
    page, home = _home_page(files, weather=[], registry_read=Snapshot(
        entries={entity: entry for entity, entry in lonely.entries.items() if entity != "button.wake_nas"},
        devices=lonely.devices, areas={}, read_at=0.0))
    state = page.home_choices_state()
    # One entity, or none, is no choice - and neither is one PC with one button, or none.
    assert state["weather"] is None and state["pcs"] is None
    home.weather = [FakeChoicesHome().weather[0]]
    assert page.home_choices_state()["weather"] is None
    # Two buttons for the one PC are a choice.
    home.registry_read = FakeChoicesHome().registry_read
    assert page.home_choices_state()["pcs"] is not None


# Through Nginx Proxy Manager

PASSWORD = "correct horse battery"


def _npm_page(files, proxy_from=("127.0.0.1",), password=None):
    """
    A page with its NPM listener on, the test counting as NPM, and a password if given. Its
    port is found by binding to 0 - as 0 itself switches the listener off - and held until
    the page has started, so nothing else can be given it in between.
    """
    held = socket.socket()
    # So the page can bind it while it's held, as neither listens until the page does.
    held.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    held.bind(("127.0.0.1", 0))
    page = SettingsPage([LOGIN], port=0, brain=FakeBrain({"bedroom": FakeSession()}),
                        restart=lambda: "Restarting.", started=1_800_000_000,
                        proxy_port=held.getsockname()[1], proxy_from=list(proxy_from),
                        password=PagePassword(str(files / "page_password")),
                        logins=Logins(str(files / "page_logins.json")))
    start = page.start

    def start_then_let_go():
        try:
            start()
        finally:
            held.close()

    page.start = start_then_let_go
    if password:
        assert page.password.set(password, page.logins) is None
    return page


@pytest.fixture
def npm(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, password=PASSWORD)
    page.start()
    yield page
    page.stop()


def _through_npm(page, path, body=None, cookie=None, **headers):
    """Asks the page for something as NPM would pass a browser's request on."""
    request = urllib.request.Request(f"http://127.0.0.1:{page.proxy_port}{path}",
                                     data=None if body is None else json.dumps(body).encode())
    if cookie:
        request.add_header("Cookie", f"nova_login={cookie}")
    for name, value in headers.items():
        request.add_header(name.replace("_", "-"), value)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _log_in(page, password=PASSWORD, **headers):
    """Logs in through NPM, returning what was said and the login's token, or None."""
    status, headers, body = _through_npm(page, "/api/login", {"password": password}, X_Nova="page", **headers)
    assert status == 200
    cookie = headers.get("Set-Cookie")
    token = cookie.split(";")[0].split("=", 1)[1] if cookie else None
    return json.loads(body), token


@pytest.mark.parametrize("change", [{"home_assistant.url": "http://elsewhere.test:8123"},
                                    {"navidrome.url": "http://elsewhere.test:4533"},
                                    {"soulsync.url": "http://elsewhere.test:8008"}, {"mqtt.host": "elsewhere.test"},
                                    {"mqtt.port": 8883}, {"ntfy.quiet_from": "22:00", "Home_Assistant.URL ": "x"},
                                    {"plans.repository": "https://elsewhere.test/vault.git"},
                                    {"helper.url": "http://elsewhere.test:8780"},
                                    # What every computer's menu opens.
                                    {"settings_page.address": "https://elsewhere.test"}])
def test_server_addresses_are_changed_only_at_the_tailscale_address(npm, files, change):
    # Through NPM the only proof is the page's password: a server's address there could
    # otherwise send its key anywhere, and the vault's address the plans vault's copy.
    (files / ".env").write_text(KEYS_FILE)
    token = npm.logins.make()
    status, _, said = _through_npm(npm, "/api/settings", {"changes": change}, cookie=token, X_Nova="page")
    assert (status, json.loads(said)) == (403, {"success": False, "message": SERVER_ADDRESSES_ONLY_TAILNET})
    assert not (files / "config.yaml").exists() and (files / ".env").read_text() == KEYS_FILE
    # Anything else is saved there as before.
    status, _, said = _through_npm(npm, "/api/settings", {"changes": {"ntfy.quiet_from": "22:00"}}, cookie=token,
                                   X_Nova="page")
    assert status == 200 and json.loads(said)["success"]


@pytest.mark.parametrize("change", [{"updates.follow": "every_change"}, {"updates.follow": "releases"},
                                    {"ntfy.quiet_from": "22:00", "Updates.Follow ": "every_change"}])
def test_what_updates_follow_is_changed_only_at_the_tailscale_address(npm, files, change):
    # Through NPM the only proof is the page's password: whoever had it could otherwise have
    # Nova bring in unfinished code at the next update.
    token = npm.logins.make()
    status, _, said = _through_npm(npm, "/api/settings", {"changes": change}, cookie=token, X_Nova="page")
    assert (status, json.loads(said)) == (403, {
        "success": False, "message": "What updates follow is changed at the page's Tailscale address."})
    assert not (files / "config.yaml").exists()
    # It's still shown there, as the line under Update Nova says what an update brings.
    state = json.loads(_through_npm(npm, "/api/state", cookie=token)[2])
    assert "updates.follow" in [setting["key"] for setting in state["settings"]]
    # The rest of Updates is saved there as before, and this at the Tailscale address.
    status, _, said = _through_npm(npm, "/api/settings", {"changes": {"updates.idle_wait_minutes": 5}}, cookie=token,
                                   X_Nova="page")
    assert status == 200 and json.loads(said)["success"]
    status, _, said = _ask(npm, "/api/settings", {"changes": {"updates.follow": "releases"}}, X_Nova="page")
    assert status == 200 and json.loads(said)["success"]


def test_spotifys_redirect_address_is_one_of_the_keys_saved_and_never_shown_back(files, caplog):
    # A brain set up by hand had no way to give it but a file: two sentences sent the reader there.
    page = _page()
    names = [key["name"] for key in page.state()["keys"]]
    assert names[names.index("SPOTIFY_CLIENT_SECRET") + 1] == "SPOTIFY_REDIRECT_URI"
    tile = next(key for key in page.state()["keys"] if key["name"] == "SPOTIFY_REDIRECT_URI")
    assert tile == {"name": "SPOTIFY_REDIRECT_URI", "label": "Spotify redirect address", "set": False}
    with caplog.at_level(logging.INFO):
        assert page.set_key("SPOTIFY_REDIRECT_URI", " http://127.0.0.1:8888/callback ", LOGIN) == {
            "success": True, "message": "Saved. It's used once Nova restarts."}
    # Where Nova reads it from as it starts, as set-up writes it - and as the other keys, never sent back or logged.
    assert 'SPOTIFY_REDIRECT_URI="http://127.0.0.1:8888/callback"\n' in (files / ".env").read_text()
    state = page.state()
    assert next(key for key in state["keys"] if key["name"] == "SPOTIFY_REDIRECT_URI")["set"] is True
    assert "8888" not in json.dumps(state) and "8888" not in caplog.text


def test_spotifys_redirect_address_is_changed_only_at_the_tailscale_address(npm, files):
    # It is where a sign-in is sent back to, so through the proxy, where the page's password is the only
    # proof, it is refused as a server's address is - before anything is written.
    (files / ".env").write_text(KEYS_FILE)
    token = npm.logins.make()
    for body in ({"name": "SPOTIFY_REDIRECT_URI", "value": "https://elsewhere.test/callback"},
                 {"name": " spotify_redirect_uri ", "value": "https://elsewhere.test/callback"}):
        status, _, said = _through_npm(npm, "/api/keys", body, cookie=token, X_Nova="page")
        assert (status, json.loads(said)) == (403, {"success": False, "message": SERVER_ADDRESSES_ONLY_TAILNET})
    assert (files / ".env").read_text() == KEYS_FILE
    # Every other key is saved there as before.
    status, _, said = _through_npm(npm, "/api/keys", {"name": "NTFY_TOKEN", "value": "made-up-token"}, cookie=token,
                                   X_Nova="page")
    assert status == 200 and json.loads(said)["success"]
    # And at the Tailscale address it is saved.
    status, _, said = _ask(npm, "/api/keys", {"name": "SPOTIFY_REDIRECT_URI", "value": "http://127.0.0.1:8888/callback"},
                           X_Nova="page")
    assert status == 200 and json.loads(said)["success"]
    assert 'SPOTIFY_REDIRECT_URI="http://127.0.0.1:8888/callback"\n' in (files / ".env").read_text()


def test_only_npms_address_is_answered(files, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, proxy_from=["192.0.2.1"], password=PASSWORD)
    token = page.logins.make()
    page.start()
    try:
        with caplog.at_level(logging.WARNING):
            for path in ("/", "/settings.js", "/api/login-state", "/api/state"):
                status, _, body = _through_npm(page, path, cookie=token)
                assert (status, body) == (403, b"")
            for path in ("/api/login", "/api/volume", "/api/logout-everywhere"):
                assert _through_npm(page, path, {"password": PASSWORD}, cookie=token, X_Nova="page")[0] == 403
            # Whatever the method.
            connection = http.client.HTTPConnection("127.0.0.1", page.proxy_port, timeout=2)
            connection.request("HEAD", "/")
            assert connection.getresponse().status == 403
            connection.close()
        assert "isn't NPM's" in caplog.text and page.logins.check(token)
    finally:
        page.stop()


def test_npms_listener_needs_npms_address(files, caplog):
    page = _npm_page(files, proxy_from=[])
    with caplog.at_level(logging.WARNING):
        page.start()
    try:
        assert page._proxy_server is None and "settings_page.proxy_from" in caplog.text
        assert page._server.route == "tailnet"
    finally:
        page.stop()


def test_the_npm_settings_come_from_config(make_config):
    page = SettingsPage.from_config(make_config(settings_page={
        "port": 8765, "allow": [LOGIN], "proxy_port": 8766, "proxy_from": ["192.0.2.1"]}), FakeBrain({}))
    assert (page.proxy_port, page.proxy_from) == (8766, ["192.0.2.1"])
    page = SettingsPage.from_config(make_config(settings_page={"port": 8765, "allow": [LOGIN]}), FakeBrain({}))
    assert (page.proxy_port, page.proxy_from) == (0, [])


def test_a_tailscale_header_through_npm_lets_nobody_in(npm):
    assert npm._proxy_server.route == "npm"
    assert _through_npm(npm, "/api/state", Tailscale_User_Login=LOGIN)[0] == 401
    assert _through_npm(npm, "/api/volume", {"category": "music", "percent": 20},
                        Tailscale_User_Login=LOGIN, X_Nova="page")[0] == 401
    assert _bedroom(npm).volume.levels["music"] == 40


def test_with_no_password_npm_lets_nobody_in(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files)
    page.start()
    try:
        status, _, body = _through_npm(page, "/api/login-state")
        assert (status, json.loads(body)) == (200, {"route": "npm", "password_set": False, "logged_in": False,
                                                    "everything": False, "page": page.page_version})
        for typed in ("", PASSWORD, "anything at all"):
            said, token = _log_in(page, typed)
            assert said == {"success": False,
                            "message": "Set a page password at the page's Tailscale address first."}
            assert token is None
        status, _, body = _through_npm(page, "/api/state")
        assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."})
    finally:
        page.stop()


def test_the_right_password_logs_in_for_thirty_days(npm, caplog):
    caplog.set_level(logging.DEBUG)
    said, _ = _log_in(npm, "not the password")
    assert said == {"success": False, "message": "That's not the password."}

    status, headers, body = _through_npm(npm, "/api/login", {"password": PASSWORD}, X_Nova="page")
    cookie = headers["Set-Cookie"]
    token = cookie.split(";")[0].split("=", 1)[1]
    parts = [part.strip() for part in cookie.split(";")]
    assert parts[0] == f"nova_login={token}" and len(token) >= 40
    assert {"HttpOnly", "Secure", "SameSite=Strict", "Path=/", "Max-Age=2592000"} <= set(parts)
    assert json.loads(body)["success"]
    # Never the token or the password in the log.
    assert token not in caplog.text and PASSWORD not in caplog.text

    assert _through_npm(npm, "/api/state", cookie=token)[0] == 200
    status, _, body = _through_npm(npm, "/api/login-state", cookie=token)
    assert json.loads(body) == {"route": "npm", "password_set": True, "logged_in": True, "everything": False,
                                "page": npm.page_version}
    status, _, body = _through_npm(npm, "/api/volume", {"category": "music", "percent": 20},
                                   cookie=token, X_Nova="page")
    assert status == 200 and json.loads(body)["success"] and _bedroom(npm).volume.levels["music"] == 20
    assert "Settings page: password " in caplog.text
    assert "Settings page: password logged in" in caplog.text
    assert token not in caplog.text and PASSWORD not in caplog.text


def test_the_page_files_are_served_before_a_login(npm):
    for path in ("/", "/settings.js", "/settings_list.js", "/phone_app.js", "/settings.css", "/sky.js", "/base64url.js",
                 "/icon.svg"):
        status, headers, _ = _through_npm(npm, path)
        assert status == 200 and headers["Content-Type"] == page_module.FILES[path][1]
        assert headers["Content-Security-Policy"] == page_module.SAFETY_HEADERS["Content-Security-Policy"]
    for path in ("/api/music", "/api/state", "/api/live", "/nothing"):
        assert _through_npm(npm, path)[0] == 401
    # A cookie which isn't one, or isn't a login, is no login.
    assert _through_npm(npm, "/api/state", cookie="made-up")[0] == 401
    assert _through_npm(npm, "/api/state", Cookie='nova_login="unclosed')[0] == 401


def test_a_login_post_must_come_from_the_page(npm):
    for headers in ({}, {"X_Nova": "page", "Sec_Fetch_Site": "cross-site"}):
        status, sent, _ = _through_npm(npm, "/api/login", {"password": PASSWORD}, **headers)
        assert status == 403 and sent.get("Set-Cookie") is None


def test_an_overlong_password_or_cookie_is_never_checked(npm, monkeypatch):
    checked = []
    real_password_check, real_login_check = npm.password.check, npm.logins.check
    monkeypatch.setattr(npm.password, "check", lambda typed: checked.append("password") or real_password_check(typed))
    # None, for no cookie, isn't a check.
    monkeypatch.setattr(npm.logins, "check",
                        lambda token: (token is not None and checked.append("login")) or real_login_check(token))
    said, token = _log_in(npm, "x" * 1025)
    assert not said["success"] and token is None
    assert _through_npm(npm, "/api/state", cookie="x" * 257)[0] == 401
    assert checked == []
    # A body bigger than any change is refused unread.
    status, _, body = _through_npm(npm, "/api/login", {"password": "x" * (page_module.MOST_BODY + 1)}, X_Nova="page")
    assert (status, json.loads(body)) == (400, {"success": False, "message": "That didn't make sense."})
    assert checked == []


def test_a_login_which_cant_be_saved_is_answered(npm, monkeypatch):
    def full():
        raise OSError("No space left on device")

    monkeypatch.setattr(npm.logins, "make", full)
    assert _log_in(npm) == ({"success": False, "message": COULDNT_SAVE}, None)


def test_five_wrong_passwords_make_that_device_wait(npm):
    for _ in range(5):
        assert _log_in(npm, "not the password", X_Real_IP="192.0.2.7")[0]["message"] == "That's not the password."
    wait = {"success": False, "message": "Too many wrong passwords - try again in a minute."}
    assert _log_in(npm, PASSWORD, X_Real_IP="192.0.2.7") == (wait, None)
    said, token = _log_in(npm, PASSWORD, X_Real_IP="192.0.2.8")
    assert said["success"] and token


def test_log_out_ends_only_this_login(npm):
    _, this = _log_in(npm)
    _, other = _log_in(npm)
    status, headers, body = _through_npm(npm, "/api/logout", {}, cookie=this, X_Nova="page")
    assert status == 200 and json.loads(body)["success"]
    assert "nova_login=;" in headers["Set-Cookie"] and "Max-Age=0" in headers["Set-Cookie"]
    assert _through_npm(npm, "/api/state", cookie=this)[0] == 401
    assert _through_npm(npm, "/api/state", cookie=other)[0] == 200
    # One already ended is still cleared from the browser.
    status, headers, body = _through_npm(npm, "/api/logout", {}, cookie=this, X_Nova="page")
    assert status == 200 and json.loads(body)["success"] and "Max-Age=0" in headers["Set-Cookie"]
    assert _through_npm(npm, "/api/logout", {}, cookie=this)[0] == 403
    # On the tailnet there's no login to end.
    status, _, body = _ask(npm, "/api/logout", {}, X_Nova="page")
    assert status == 200 and json.loads(body)["success"]


def test_a_new_password_logs_everyone_out(npm):
    _, this = _log_in(npm)
    _, other = _log_in(npm)
    new = "a brand new page password"

    # With the wrong current password, nothing changes.
    status, headers, body = _through_npm(npm, "/api/page-password", {"password": new, "current": "wrong guess"},
                                         cookie=this, X_Nova="page")
    assert json.loads(body) == {"success": False, "message": "That's not the current password."}
    assert headers.get("Set-Cookie") is None
    status, _, body = _through_npm(npm, "/api/page-password", {"password": new}, cookie=this, X_Nova="page")
    assert not json.loads(body)["success"]
    assert npm.password.check(PASSWORD) and not npm.password.check(new)
    assert _through_npm(npm, "/api/state", cookie=other)[0] == 200

    # Too short is said, and changes nothing either.
    status, _, body = _through_npm(npm, "/api/page-password", {"password": "short", "current": PASSWORD},
                                   cookie=this, X_Nova="page")
    assert json.loads(body) == {"success": False, "message": "The page password needs at least 12 characters."}
    assert npm.password.check(PASSWORD)

    status, headers, body = _through_npm(npm, "/api/page-password", {"password": new, "current": PASSWORD},
                                         cookie=this, X_Nova="page")
    assert json.loads(body)["success"] and npm.password.check(new)
    fresh = headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
    assert fresh and fresh != this
    assert _through_npm(npm, "/api/state", cookie=other)[0] == 401
    assert _through_npm(npm, "/api/state", cookie=this)[0] == 401
    assert _through_npm(npm, "/api/state", cookie=fresh)[0] == 200

    # From the tailnet it's set without the current one, and nobody stays logged in.
    status, headers, body = _ask(npm, "/api/page-password", {"password": PASSWORD}, X_Nova="page")
    assert json.loads(body)["success"] and npm.password.check(PASSWORD) and headers.get("Set-Cookie") is None
    assert _through_npm(npm, "/api/state", cookie=fresh)[0] == 401


def test_log_out_everywhere_ends_every_login(npm):
    _, first = _log_in(npm)
    _, second = _log_in(npm)
    status, _, body = _ask(npm, "/api/logout-everywhere", {}, X_Nova="page")
    assert status == 200 and json.loads(body)["success"]
    assert _through_npm(npm, "/api/state", cookie=first)[0] == 401
    assert _through_npm(npm, "/api/state", cookie=second)[0] == 401


def test_the_tailnet_route_is_unchanged(npm):
    assert _ask(npm, "/api/state")[0] == 200
    status, _, body = _ask(npm, "/api/login-state")
    assert json.loads(body) == {"route": "tailnet", "password_set": True, "logged_in": True, "everything": True,
                                "page": npm.page_version}
    # Still only for the logins allowed, cookie or not.
    _, token = _log_in(npm)
    assert _ask(npm, "/api/state", login=None, Cookie=f"nova_login={token}")[0] == 403
    # And never slowed by wrong passwords through NPM.
    for _ in range(6):
        _log_in(npm, "not the password")
    assert _ask(npm, "/api/state")[0] == 200


# A page left open across an update

def test_the_page_is_told_which_version_of_its_files_the_brain_has(npm):
    version = npm.page_version
    assert re.fullmatch(r"[0-9a-f]{12}", version)
    assert json.loads(_ask(npm, "/api/state")[2])["page"] == version
    assert json.loads(_ask(npm, "/api/login-state")[2])["page"] == version
    # Through NPM before a login too - a hash of files served then anyway, and nothing more.
    status, _, body = _through_npm(npm, "/api/login-state")
    assert status == 200 and json.loads(body) == {"route": "npm", "password_set": True, "logged_in": False,
                                                  "everything": False, "page": version}


def test_the_version_changes_with_any_of_the_pages_files_and_only_then(files, monkeypatch):
    web = files / "web"
    shutil.copytree(page_module.WEB_FOLDER, web)
    monkeypatch.setattr(page_module, "WEB_FOLDER", str(web))
    first = _page()
    assert _page().page_version == first.page_version
    for name in ("settings.html", "settings_list.js", "phone_app.js", "settings.js", "settings.css", "sky.js",
                 "base64url.js", "pounds.js", "approve.html", "approve.js"):
        before = (web / name).read_bytes()
        (web / name).write_bytes(before + b"\n")
        assert _page().page_version != first.page_version, name
        (web / name).write_bytes(before)
    # Worked out once, as the brain starts - a file changed since is the next start's.
    (web / "settings.js").write_bytes(b"changed")
    assert first.state()["page"] == first.page_version


def test_a_cookie_which_cant_be_read_doesnt_hide_the_login(npm):
    # Another service behind NPM may set a cookie on the whole domain which isn't one
    # Python's parser reads.
    _, token = _log_in(npm)
    assert _through_npm(npm, "/api/state", Cookie=f'a="x y" z; nova_login={token}')[0] == 200
    assert _through_npm(npm, "/api/state", Cookie=f"junk; other=1;nova_login={token}; more=2")[0] == 200
    assert _through_npm(npm, "/api/state", Cookie="nova_login=" + "x" * 257)[0] == 401


def _raw(port, request):
    """Sends bytes as they are, returning the whole answer."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(request)
        answer = b""
        while chunk := connection.recv(65536):
            answer += chunk
    return answer


def test_anyone_but_npm_gets_a_bare_403_even_for_nonsense(files, monkeypatch, caplog):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, proxy_from=["192.0.2.1"])
    page.start()
    try:
        with caplog.at_level(logging.WARNING):
            for request in (b"NONSENSE\r\n\r\n", b"GET /" + b"x" * 70000 + b" HTTP/1.1\r\n\r\n",
                            b"POST /api/login HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: 5\r\n\r\n"):
                answer = _raw(page.proxy_port, request)
                head, _, body = answer.partition(b"\r\n\r\n")
                assert head.startswith(b"HTTP/1.1 403") and body == b"" and b"100 Continue" not in answer
                for name, value in page_module.SAFETY_HEADERS.items():
                    assert f"{name}: {value}".encode() in head
        # The same device three times - only its first is logged.
        assert caplog.text.count("isn't NPM's") == 1
    finally:
        page.stop()


def _timed_turn_aways(monkeypatch, finished=None):
    """How long each turn-away held its thread for, in seconds, as each finishes.

    Args:
        monkeypatch: pytest's, to wrap the handler's turn-away.
        finished: If given, a queue which gets one item as each turn-away finishes, to wait on.
    """
    held = []
    real = page_module._Handler._turn_away

    def timed(handler):
        start = time.monotonic()
        real(handler)
        held.append(time.monotonic() - start)
        if finished is not None:
            finished.put(None)

    monkeypatch.setattr(page_module._Handler, "_turn_away", timed)
    return held


def test_a_peer_which_keeps_sending_is_let_go_within_a_second(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    held = _timed_turn_aways(monkeypatch)
    page = _npm_page(files, proxy_from=["192.0.2.1"])
    page.start()
    try:
        # A byte every 0.3 seconds, each well within a second of the last - for three.
        with socket.create_connection(("127.0.0.1", page.proxy_port), timeout=5) as connection:
            assert connection.recv(65536).startswith(b"HTTP/1.1 403")
            for _ in range(10):
                try:
                    connection.sendall(b"x")
                except OSError:
                    break
                time.sleep(0.3)
        deadline = time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            time.sleep(0.02)
        assert held and held[0] < 1.5
    finally:
        page.stop()


def test_a_connection_from_npm_which_sends_nothing_is_let_go(npm, monkeypatch):
    # NPM's own address is let past the turn-away, so another program on its machine
    # could otherwise hold a thread of the brain's for good.
    assert page_module._Handler.timeout is not None
    monkeypatch.setattr(page_module._Handler, "timeout", 0.2)
    with socket.create_connection(("127.0.0.1", npm.proxy_port), timeout=5) as connection:
        connection.sendall(b"GET /api/login-state HTTP/1.1\r\n")
        # Closed, without an answer, once it's waited long enough.
        assert connection.recv(1024) == b""
    assert _through_npm(npm, "/api/login-state")[0] == 200


def test_only_so_many_are_turned_away_at_once(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(page_module, "TURN_AWAYS_AT_ONCE", 2)
    # Long enough that the two which say nothing more hold their slots until they're closed
    # below, however slow the machine - nothing here waits on a time.
    monkeypatch.setattr(page_module, "TURN_AWAY_WAIT", 60)
    finished = queue.Queue()
    held = _timed_turn_aways(monkeypatch, finished)
    page = _npm_page(files, proxy_from=["192.0.2.1"])
    page.start()
    waiting = []
    try:
        # Two which say nothing more hold theirs...
        for _ in range(2):
            waiting.append(socket.create_connection(("127.0.0.1", page.proxy_port), timeout=5))
        for connection in waiting:
            assert connection.recv(65536).startswith(b"HTTP/1.1 403")
        # ...so a third still gets its 403, but isn't waited for at all - it's let go
        # while the first two are still held.
        waiting.append(socket.create_connection(("127.0.0.1", page.proxy_port), timeout=5))
        assert waiting[-1].recv(65536).startswith(b"HTTP/1.1 403")
        finished.get(timeout=30)
        assert len(held) == 1
        # Closing the first two lets them go as well.
        for connection in waiting:
            connection.close()
        for _ in range(2):
            finished.get(timeout=30)
        assert len(held) == 3
    finally:
        for connection in waiting:
            connection.close()
        page.stop()


def test_a_log_limit_says_each_thing_at_most_once_a_minute():
    clock = SimpleNamespace(time=1000.0)
    limit = page_module.LogLimit(now=lambda: clock.time)
    assert limit.note("a") == 0
    assert limit.note("a") is None and limit.note("a") is None
    assert limit.note("b") == 0
    clock.time += 59
    assert limit.note("a") is None
    # A minute after its last line, the next is logged with the three held back since.
    clock.time += 1
    assert limit.note("a") == 3
    assert limit.note("a") is None
    # "b" went quiet, so its next is a first again, and it has been forgotten.
    assert limit.note("b") == 0
    clock.time += 120
    limit.note("c")
    assert set(limit._last) == {"c"}


def test_refusals_through_npm_are_logged_at_most_once_a_minute(npm, caplog):
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert _through_npm(npm, "/api/login", {"password": PASSWORD})[0] == 403
            assert _through_npm(npm, "/api/login", {"password": PASSWORD}, X_Real_IP="192.0.2.9")[0] == 403
    assert caplog.text.count("didn't come from the page") == 2
    assert "someone at 192.0.2.9 not logged in" in caplog.text


def test_a_device_key_from_x_real_ip_is_cut_to_64_characters(npm, monkeypatch, caplog):
    counted = []
    real = npm.wrong_tries.attempt
    monkeypatch.setattr(npm.wrong_tries, "attempt", lambda device, check: counted.append(device) or real(device, check))
    with caplog.at_level(logging.WARNING):
        _through_npm(npm, "/api/login", {"password": "wrong"}, X_Nova="page", X_Real_IP="a" * 10_000)
    assert counted == ["a" * 64]
    assert "from " + "a" * 64 + " through NPM" in caplog.text
    assert "a" * 65 not in caplog.text


def test_an_address_which_cant_be_split_is_answered(npm):
    # As a whole address, which the server doesn't shorten to a path as it does "//[x".
    assert _raw(npm.proxy_port, b"GET http://[x HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.0 401")
    _, token = _log_in(npm)
    answer = _raw(npm.proxy_port, f"GET http://[x HTTP/1.1\r\nCookie: nova_login={token}\r\n\r\n".encode())
    assert answer.startswith(b"HTTP/1.0 400") and b"That didn't make sense." in answer
    answer = _raw(npm.port, f"GET http://[x HTTP/1.1\r\nTailscale-User-Login: {LOGIN}\r\n\r\n".encode())
    assert answer.startswith(b"HTTP/1.0 400")
    assert _raw(npm.port, b"GET http://[x HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.0 403")


def test_a_login_with_the_old_password_never_outlives_a_change(npm, monkeypatch):
    # The login's check is held up until the change has finished - or, if the change
    # has to wait for the login, until it's plainly waiting.
    checked, go = threading.Event(), threading.Event()
    real_check = npm.password.check

    def slow_check(typed):
        right = real_check(typed)
        checked.set()
        assert go.wait(5)
        return right

    monkeypatch.setattr(npm.password, "check", slow_check)
    logged_in = []
    login = threading.Thread(target=lambda: logged_in.append(npm.log_in(PASSWORD, "192.0.2.7")))
    login.start()
    assert checked.wait(5)
    change = threading.Thread(target=npm.set_page_password, args=("a brand new page password", LOGIN))
    change.start()
    change.join(1)
    go.set()
    login.join(5)
    change.join(5)
    assert not login.is_alive() and not change.is_alive()
    said, token = logged_in[0]
    assert npm.password.check("a brand new page password")
    assert token is None or not npm.logins.check(token)


# The Wrapped

# November's top songs: two with Navidrome's id, and one SoulSync gave none for.
NOVEMBER_TRACKS = [
    {"name": "Song One", "artist": "Artist Two", "plays": 20, "album": "Album One", "song": "s1", "picture": 0},
    {"name": "Song Two", "artist": "Artist Two", "plays": 12, "album": None, "song": "s2", "picture": 1},
    {"name": "Song Three", "artist": "Artist Two", "plays": 9, "album": None, "song": None, "picture": None},
]


def _wrapped_store(files):
    """Two saved Wrappeds, made up: October's with a picture, and November's, the newest, with two."""
    store = WrappedStore(str(files / "wrapped"))
    # October's was made before the songs' ids were kept, so its song has no "song" at all.
    store.save({"key": "2026-10", "kind": "month", "plays": 300, "told": True,
                "top_artists": [{"name": "Artist One", "plays": 40, "picture": 0}],
                "top_tracks": [{"name": "Song Four", "artist": "Artist One", "plays": 7}]},
               [(b"october", "image/jpeg")])
    store.save({"key": "2026-11", "kind": "month", "plays": 480, "told": False,
                "top_artists": [{"name": "Artist Two", "plays": 50, "picture": 1}],
                "top_tracks": NOVEMBER_TRACKS},
               [(b"first", "image/webp"), (b"second", "image/png")])
    return store


@pytest.fixture
def wrapped_served(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(wrapped_store=_wrapped_store(files))
    page.start()
    yield page
    page.stop()


def test_wrapped_api_newest(wrapped_served):
    status, headers, body = _ask(wrapped_served, "/api/wrapped")
    answer = json.loads(body)
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert answer["keys"] == ["2026-11", "2026-10"]
    # Whether the phone was told is the watcher's own, not the page's.
    assert answer["wrapped"] == {"key": "2026-11", "kind": "month", "plays": 480,
                                 "top_artists": [{"name": "Artist Two", "plays": 50, "picture": 1}],
                                 "top_tracks": NOVEMBER_TRACKS}
    status, _, body = _ask(wrapped_served, "/api/wrapped?key=2026-10")
    assert status == 200 and json.loads(body)["wrapped"]["plays"] == 300
    assert json.loads(body)["keys"] == ["2026-11", "2026-10"]
    status, headers, body = _ask(wrapped_served, "/api/wrapped/picture?key=2026-11&n=1")
    assert (status, headers["Content-Type"], body) == (200, "image/png", b"second")
    status, headers, body = _ask(wrapped_served, "/api/wrapped/picture?key=2026-10&n=0")
    assert (status, headers["Content-Type"], body) == (200, "image/jpeg", b"october")
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value


def test_wrapped_api_with_none_saved(served, files):
    # None made yet, and the store's folder not made either.
    served.brain.wrapped_store = WrappedStore(str(files / "wrapped"))
    status, _, body = _ask(served, "/api/wrapped")
    assert status == 200 and json.loads(body) == {"keys": [], "wrapped": None}


def test_wrapped_key_checked(wrapped_served):
    for key in ("../x", "2026-13x", "2025-01", "2026-11/../2026-10", "2026-11.json", "x"):
        status, _, body = _ask(wrapped_served, f"/api/wrapped?key={quote(key)}")
        assert status == 404 and not json.loads(body)["success"], key
    for query in ("key=../x&n=0", "key=2026-13x&n=0", "key=2025-01&n=0", "key=2026-11&n=2", "key=2026-10&n=1",
                  "key=2026-11&n=-1", "key=2026-11&n=x", "key=2026-11&n=1.0", "key=2026-11&n=", "key=2026-11",
                  "n=0", "key=2026-11&n=99999999999999999999"):
        status, _, body = _ask(wrapped_served, f"/api/wrapped/picture?{query}")
        assert status == 404 and not json.loads(body)["success"], query


class FakeDownloads:
    """Stands in for the brain's Downloads: the library it gives, or None while Navidrome isn't set up."""

    def __init__(self, library):
        self._library = library

    def library(self):
        return self._library


class FakeClipLibrary:
    """Stands in for the NavidromeLibrary a Wrapped's clips come from: the songs it has, and failing when told to."""

    def __init__(self, songs=None, fails=None, error=None, sound=None, hold=None):
        """
        Args:
            songs: What Navidrome says of each song it has, by id: one not here is one it hasn't got.
            fails: "song" or "clip", to raise the error when that is asked for.
            error: What it raises, a NavidromeError if none is given.
            sound: What every clip is, if more than a few bytes which name its song is wanted.
            hold: An Event which a clip waits for, so another can be asked for while it's being made.
        """
        self.songs, self.fails, self.error = songs or {}, fails, error or NavidromeError("down")
        self.sound, self.hold = sound, hold
        # Each song looked up, each clip asked for - its song and where it starts - and the rate it was asked at.
        self.looked, self.asked, self.rates = [], [], []
        # Set when the first clip is asked for.
        self.began = threading.Event()

    def song(self, song_id):
        self.looked.append(song_id)
        if self.fails == "song":
            raise self.error
        return self.songs.get(song_id)

    def clip(self, song_id, start, bitrate=CLIP_BITRATE):
        self.asked.append((song_id, start))
        self.rates.append(bitrate)
        self.began.set()
        if self.hold is not None:
            self.hold.wait(5)
        if self.fails == "clip":
            raise self.error
        return b"mp3 " + song_id.encode() if self.sound is None else self.sound


def _navidrome(page, songs=None, **options):
    """Gives a page's brain a Navidrome of made-up songs to play clips from, and returns it."""
    library = FakeClipLibrary(songs, **options)
    page.brain.downloads = FakeDownloads(library)
    return library


# A clip long enough to ask a part of: 512 bytes, each of which is its place in it, as far as a byte goes.
CLIP_SOUND = bytes(range(256)) * 2


def test_wrapped_clip_plays_the_wrappeds_own_song_from_a_third_in(wrapped_served):
    library = _navidrome(wrapped_served, {"s1": {"duration": 100}, "s2": {"duration": 240}})
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")
    assert (status, headers["Content-Type"], body) == (200, "audio/mpeg", b"mp3 s2")
    assert library.asked == [("s2", 80)]
    # It says it can be asked for a part of: Safari plays nothing from a server which doesn't.
    assert headers["Accept-Ranges"] == "bytes"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    # Places count from 0, as the pictures do, and a third of 100 seconds is 33 whole ones.
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=0")
    assert (status, headers["Content-Type"], body) == (200, "audio/mpeg", b"mp3 s1")
    assert library.asked == [("s2", 80), ("s1", 33)]
    assert library.looked == ["s2", "s1"]


@pytest.mark.parametrize("song, start", [
    ({"duration": 240}, 80), ({"duration": 5}, 1), ({"duration": 2}, 0),
    # With no length it starts at the start - and with anything else than a whole number of seconds, which
    # is all Navidrome's start can be: a float would be sent as 80.0.
    ({}, 0), ({"duration": None}, 0), ({"duration": 0}, 0), ({"duration": -90}, 0),
    ({"duration": "240"}, 0), ({"duration": 240.5}, 0)])
def test_wrapped_clip_starts_a_third_in_only_if_the_song_says_how_long_it_is(wrapped_served, song, start):
    library = _navidrome(wrapped_served, {"s2": song})
    assert _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")[0] == 200
    assert library.asked == [("s2", start)] and type(library.asked[0][1]) is int


@pytest.mark.parametrize("song, rate", [
    # Navidrome sends an MP3 at CLIP_BITRATE or less as stored, from its start, unless it's asked for under its own
    # rate: so 32 under it, which is converted from where it's told, but never under 64.
    ({"suffix": "mp3", "bitRate": 128}, 96), ({"suffix": "MP3", "bitRate": 128}, 96),
    ({"suffix": "mp3", "bitRate": 192}, 160), ({"suffix": "mp3", "bitRate": 96}, 64),
    ({"suffix": "mp3", "bitRate": 65}, 64), ({"suffix": "mp3", "bitRate": 64}, 64),
    # And down to a rate an MP3 is made at, as 32 under the average rate of a file whose rate varies can fall
    # between two: one asked for between them is made at another, while the clip is cut at the size of 30 seconds
    # at the rate asked.
    ({"suffix": "mp3", "bitRate": 163}, 128), ({"suffix": "mp3", "bitRate": 118}, 80),
    ({"suffix": "mp3", "bitRate": 145}, 112), ({"suffix": "mp3", "bitRate": 191}, 128),
    ({"suffix": "mp3", "bitRate": 100}, 64), ({"suffix": "mp3", "bitRate": 97}, 64),
    # Under 64 it's asked for at its own rate, as any less would be under 64: then it's sent as stored, from its
    # start, and the clip's size, which follows the rate asked for, keeps it to 30 seconds of the song.
    ({"suffix": "mp3", "bitRate": 63}, 63), ({"suffix": "mp3", "bitRate": 48}, 48),
    ({"suffix": "MP3", "bitRate": 32}, 32),
    # Anything else is converted whatever its rate: a FLAC, and an MP3 above CLIP_BITRATE.
    ({"suffix": "flac", "bitRate": 900}, 192), ({"suffix": "flac", "bitRate": 128}, 192),
    ({"suffix": "flac", "bitRate": 48}, 192),
    ({"suffix": "mp3", "bitRate": 193}, 192), ({"suffix": "mp3", "bitRate": 320}, 192),
    # So a song which isn't an MP3 is asked for at CLIP_BITRATE when its rate isn't known too: none, 0 or less,
    # or one which isn't a whole number.
    ({"suffix": "flac"}, 192), ({"suffix": "FLAC", "bitRate": 0}, 192), ({"suffix": "flac", "bitRate": -48}, 192),
    ({"suffix": "ogg", "bitRate": None}, 192), ({"suffix": "m4a", "bitRate": "128"}, 192),
    ({"suffix": "flac", "bitRate": True}, 192),
    # Nor is one which isn't known to be an MP3, with its suffix missing or not text, any different.
    ({}, 192), ({"bitRate": 128}, 192), ({"bitRate": 0}, 192), ({"suffix": ["mp3"], "bitRate": 128}, 192),
    ({"suffix": None, "bitRate": 48}, 192)])
def test_wrapped_clip_is_asked_for_at_a_rate_which_keeps_it_to_30_seconds(wrapped_served, song, rate):
    library = _navidrome(wrapped_served, {"s2": {"duration": 240, **song}})
    assert _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")[0] == 200
    # Asked to start a third of the way in, whichever the rate: Navidrome starts there unless it sends the file as
    # stored, as it does an MP3 at 64 or under.
    assert library.asked == [("s2", 80)] and library.rates == [rate] and type(library.rates[0]) is int


@pytest.mark.parametrize("song", [
    {"suffix": "mp3"}, {"suffix": "MP3", "bitRate": 0}, {"suffix": "mp3", "bitRate": -48},
    {"suffix": "mp3", "bitRate": None}, {"suffix": "mp3", "bitRate": "128"}, {"suffix": "mp3", "bitRate": 128.0},
    {"suffix": "mp3", "bitRate": True}])
def test_wrapped_clip_404s_for_an_mp3_whose_rate_isnt_known(wrapped_served, song):
    # Navidrome sends an MP3 at the rate asked for or less as stored, from its start. What rate that is isn't
    # known, so a clip of it - cut at the size of 30 seconds at the rate asked - could hold far more than that.
    library = _navidrome(wrapped_served, {"s2": {"duration": 240, **song}})
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")
    assert status == 404 and headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"success": False, "message": "There's no such song."}
    # Navidrome was asked what the song is, and not for a clip.
    assert library.looked == ["s2"] and library.asked == [] and library.rates == []


@pytest.mark.parametrize("asked, first, last", [
    # Safari looks at two bytes, then asks for the rest.
    ("bytes=0-1", 0, 1), ("bytes=2-", 2, 511), ("bytes=0-", 0, 511), ("bytes=100-199", 100, 199),
    ("bytes=100-", 100, 511), ("bytes=511-511", 511, 511),
    # A span which runs past the end gives as far as it goes; the last bytes are asked for from the end.
    ("bytes=500-99999", 500, 511), ("bytes=-10", 502, 511), ("bytes=-99999", 0, 511),
    # The unit's name is any case.
    ("Bytes=0-1", 0, 1)])
def test_wrapped_clip_answers_the_range_which_is_asked_for(wrapped_served, asked, first, last):
    _navidrome(wrapped_served, {"s2": {"duration": 240}}, sound=CLIP_SOUND)
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1", Range=asked)
    assert (status, body) == (206, CLIP_SOUND[first:last + 1])
    assert headers["Content-Range"] == f"bytes {first}-{last}/512"
    assert headers["Content-Length"] == str(last - first + 1)
    assert headers["Accept-Ranges"] == "bytes" and headers["Content-Type"] == "audio/mpeg"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value


@pytest.mark.parametrize("asked", [
    # Starting at or past the end, asking for the last none of it, or the last before the first.
    "bytes=512-", "bytes=512-600", "bytes=99999-", "bytes=-0", "bytes=5-2",
    # More than one range, and what isn't well formed.
    "bytes=0-1,5-6", "bytes=0-1, 10-", "bytes=", "bytes=-", "bytes=abc", "bytes=1-x", "bytes=0x10-20", "bytes=+1-2",
    "bytes=1 -2", "bytes=0-1-2", "bytes=1.5-2"])
def test_wrapped_clip_416s_a_range_which_cant_be_given(wrapped_served, asked):
    _navidrome(wrapped_served, {"s2": {"duration": 240}}, sound=CLIP_SOUND)
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1", Range=asked)
    assert status == 416 and headers["Content-Range"] == "bytes */512"
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"success": False, "message": "That part of the clip isn't there."}
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value


@pytest.mark.parametrize("asked", ["items=0-1", "bits=5-6", "garbage", "0-1", ""])
def test_wrapped_clip_sends_all_of_it_for_a_range_which_isnt_in_bytes(wrapped_served, asked):
    # As browsers expect: a range in another unit, or none, is ignored.
    _navidrome(wrapped_served, {"s2": {"duration": 240}}, sound=CLIP_SOUND)
    status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1", Range=asked)
    assert (status, body) == (200, CLIP_SOUND)
    assert headers["Accept-Ranges"] == "bytes" and "Content-Range" not in headers


def test_wrapped_clip_is_made_once_for_all_the_ranges_asked_of_it(wrapped_served):
    library = _navidrome(wrapped_served, {"s1": {"duration": 90}, "s2": {"duration": 240}}, sound=CLIP_SOUND)
    path = "/api/wrapped/clip?key=2026-11&n=1"
    # As Safari asks: two bytes, the rest, the end - and then all of it, as a plain request would.
    assert _ask(wrapped_served, path, Range="bytes=0-1")[2] == CLIP_SOUND[:2]
    assert _ask(wrapped_served, path, Range="bytes=2-")[2] == CLIP_SOUND[2:]
    assert _ask(wrapped_served, path, Range="bytes=-10")[2] == CLIP_SOUND[-10:]
    assert _ask(wrapped_served, path)[2] == CLIP_SOUND
    assert library.looked == ["s2"] and library.asked == [("s2", 80)]
    # Another place is another clip.
    assert _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=0")[0] == 200
    assert library.asked == [("s2", 80), ("s1", 30)]


def test_wrapped_clip_keeps_the_last_four_and_drops_the_oldest(wrapped_served):
    # A Wrapped of five songs.
    wrapped_served.brain.wrapped_store.save({"key": "2026-09", "kind": "month", "plays": 1, "top_tracks": [
        {"name": "Song One", "song": "t0"}, {"name": "Song Two", "song": "t1"}, {"name": "Song Three", "song": "t2"},
        {"name": "Song Four", "song": "t3"}, {"name": "Song Five", "song": "t4"}]}, [])
    library = _navidrome(wrapped_served, {f"t{place}": {"duration": 90} for place in range(5)})

    def ask(place):
        return _ask(wrapped_served, f"/api/wrapped/clip?key=2026-09&n={place}")

    for place in range(4):
        assert ask(place)[0] == 200
    assert [song for song, _ in library.asked] == ["t0", "t1", "t2", "t3"]
    # A fifth takes the room of the first, which was the oldest, and of no other.
    assert ask(4)[2] == b"mp3 t4"
    assert len(library.asked) == 5
    for place in (1, 2, 3, 4):
        assert ask(place)[0] == 200
    assert len(library.asked) == 5
    assert ask(0)[2] == b"mp3 t0"
    assert library.asked[5:] == [("t0", 30)]


def test_wrapped_clip_isnt_kept_for_another_song_in_its_place(wrapped_served):
    library = _navidrome(wrapped_served, {"s2": {"duration": 240}, "s9": {"duration": 90}})
    path = "/api/wrapped/clip?key=2026-11&n=1"
    assert _ask(wrapped_served, path)[2] == b"mp3 s2"
    # The Wrapped is made again, with another song second.
    wrapped_served.brain.wrapped_store.save({"key": "2026-11", "kind": "month", "plays": 480, "top_tracks": [
        {"name": "Song One", "song": "s1"}, {"name": "Song Six", "song": "s9"}]}, [])
    assert _ask(wrapped_served, path)[2] == b"mp3 s9"
    assert library.asked == [("s2", 80), ("s9", 30)]


def test_wrapped_clip_which_couldnt_be_had_is_asked_for_again_and_one_which_was_isnt(wrapped_served):
    library = _navidrome(wrapped_served, {}, fails="clip")
    path = "/api/wrapped/clip?key=2026-11&n=1"
    assert _ask(wrapped_served, path)[0] == 404
    library.songs["s2"] = {"duration": 240}
    assert _ask(wrapped_served, path)[0] == 502
    library.fails = None
    assert _ask(wrapped_served, path)[2] == b"mp3 s2"
    assert _ask(wrapped_served, path)[2] == b"mp3 s2"
    assert library.looked == ["s2", "s2", "s2"] and library.asked == [("s2", 80), ("s2", 80)]


def test_wrapped_clip_asked_for_while_it_is_being_made_waits_rather_than_asks_again(wrapped_served):
    hold = threading.Event()
    library = _navidrome(wrapped_served, {"s2": {"duration": 240}}, sound=CLIP_SOUND, hold=hold)
    answered = []

    def ask(asked):
        status, _, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1", Range=asked)
        answered.append((status, body))

    # Safari asks for a clip's ranges on several connections at once.
    first = threading.Thread(target=ask, args=("bytes=0-1",))
    second = threading.Thread(target=ask, args=("bytes=2-",))
    try:
        first.start()
        assert library.began.wait(5)
        second.start()
        # Long enough for it to be waiting on the first's clip, as it should: this can pass without that, never fail.
        time.sleep(0.3)
    finally:
        hold.set()
    first.join(5)
    second.join(5)
    assert sorted(answered) == sorted([(206, CLIP_SOUND[:2]), (206, CLIP_SOUND[2:])])
    assert library.asked == [("s2", 80)]


def test_wrapped_clip_404s(wrapped_served):
    library = _navidrome(wrapped_served, {"s1": {"duration": 90}, "s2": {"duration": 240}})
    store = wrapped_served.brain.wrapped_store
    # Wrappeds which keep their songs oddly: with no id for any of them, or no songs at all.
    store.save({"key": "2026-09", "kind": "month", "plays": 1, "top_tracks": [
        5, {"name": "Song Five", "song": 7}, {"song": ""}, {"song": ["s1"]}, {"song": None}]}, [])
    store.save({"key": "2026-08", "kind": "month", "plays": 1, "top_tracks": "s1"}, [])
    store.save({"key": "2026-07", "kind": "month", "plays": 1}, [])
    for query in (
            # A place which isn't one digit, or isn't in the list - three songs here, and Navidrome has two.
            "key=2026-11&n=3", "key=2026-11&n=5", "key=2026-11&n=9", "key=2026-11&n=-1", "key=2026-11&n=x",
            "key=2026-11&n=1.0", "key=2026-11&n=", "key=2026-11&n=%201", "key=2026-11&n=1%0A", "key=2026-11&n=01",
            "key=2026-11&n=10", "key=2026-11&n=%D9%A1", "key=2026-11&n=99999999999999999999", "key=2026-11",
            # A Wrapped which isn't there, or a key which isn't one.
            "n=1", "key=&n=1", "key=2026-12&n=1", "key=../x&n=1", "key=2026-13x&n=1", "key=2025-01&n=1",
            "key=2026-11/../2026-10&n=1", "key=2026-11.json&n=1",
            # A song without an id: October's, made before they were kept, November's third, which SoulSync gave
            # none for, and the odd ones.
            "key=2026-10&n=0", "key=2026-11&n=2", "key=2026-09&n=0", "key=2026-09&n=1", "key=2026-09&n=2",
            "key=2026-09&n=3", "key=2026-09&n=4", "key=2026-08&n=0", "key=2026-07&n=0"):
        status, headers, body = _ask(wrapped_served, f"/api/wrapped/clip?{query}")
        assert status == 404 and headers["Content-Type"] == "application/json", query
        assert json.loads(body) == {"success": False, "message": "There's no such song."}, query
    # Asking for a part of a song which isn't there doesn't change that.
    status, _, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=2", Range="bytes=0-1")
    assert status == 404 and json.loads(body) == {"success": False, "message": "There's no such song."}
    # None of it got as far as Navidrome.
    assert library.looked == [] and library.asked == []
    # A song which Navidrome hasn't got - taken out of the library since its id was kept.
    library = _navidrome(wrapped_served, {"s2": {"duration": 240}})
    status, _, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=0")
    assert status == 404 and json.loads(body) == {"success": False, "message": "There's no such song."}
    assert library.looked == ["s1"] and library.asked == []
    # Navidrome which isn't set up, and a brain with no downloads at all.
    for downloads in (FakeDownloads(None), None):
        wrapped_served.brain.downloads = downloads
        status, _, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")
        assert status == 404 and json.loads(body) == {"success": False, "message": "There's no such song."}
    # And with no Wrappeds kept at all.
    _navidrome(wrapped_served, {"s2": {"duration": 240}})
    wrapped_served.brain.wrapped_store = None
    status, _, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")
    assert status == 404 and json.loads(body) == {"success": False, "message": "There's no such song."}


@pytest.mark.parametrize("fails", ["song", "clip"])
@pytest.mark.parametrize("error", [
    NavidromeError("secret-token at navidrome.example, song s2"),
    requests.ConnectionError("Max retries with url: http://navidrome.example/rest/stream?t=secret-token&id=s2"),
    ValueError("secret-token at navidrome.example, song s2")], ids=lambda error: type(error).__name__)
def test_wrapped_clip_502_when_navidrome_fails(wrapped_served, caplog, fails, error):
    _navidrome(wrapped_served, {"s2": {"duration": 240}}, fails=fails, error=error)
    with caplog.at_level(logging.WARNING):
        status, headers, body = _ask(wrapped_served, "/api/wrapped/clip?key=2026-11&n=1")
    assert status == 502 and headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"success": False, "message": "Navidrome couldn't play it."}
    # Only the kind of error is logged: its words can hold Navidrome's address and the token, and nor are the
    # Wrapped, its song's id or its name.
    logged = "\n".join(caplog.messages)
    assert type(error).__name__ in logged
    for private in ("secret-token", "navidrome.example", "2026-11", "s2", "Song Two", "Artist Two"):
        assert private not in logged, private


def test_wrapped_needs_login(npm, files):
    npm.brain.wrapped_store = _wrapped_store(files)
    library = _navidrome(npm, {"s1": {"duration": 90}})
    # The page itself is open before a login, as the settings page's own files are.
    for path in ("/wrapped", "/wrapped?key=2026-10", "/wrapped.js", "/wrapped_story.js", "/wrapped_cards.js",
                 "/wrapped_sound.js", "/wrapped_image.js", "/wrapped.css", "/wrapped_cards.css", "/Outfit.woff2",
                 "/BricolageGrotesque.woff2"):
        assert _through_npm(npm, path)[0] == 200, path
    # What it shows isn't.
    for path in ("/api/wrapped", "/api/wrapped?key=2026-10", "/api/wrapped/picture?key=2026-11&n=0",
                 "/api/wrapped/clip?key=2026-11&n=0"):
        status, _, body = _through_npm(npm, path)
        assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."}), path
    _, token = _log_in(npm)
    status, _, body = _through_npm(npm, "/api/wrapped", cookie=token)
    assert status == 200 and json.loads(body)["wrapped"]["key"] == "2026-11"
    assert _through_npm(npm, "/api/wrapped/picture?key=2026-11&n=0", cookie=token)[2] == b"first"
    status, headers, body = _through_npm(npm, "/api/wrapped/clip?key=2026-11&n=0", cookie=token)
    assert (status, headers["Content-Type"], body) == (200, "audio/mpeg", b"mp3 s1")
    # On the tailnet, only the logins allowed.
    assert _ask(npm, "/api/wrapped", login="someone@else.com")[0] == 403
    assert _ask(npm, "/api/wrapped/picture?key=2026-11&n=0", login=None)[0] == 403
    assert _ask(npm, "/api/wrapped/clip?key=2026-11&n=0", login="someone@else.com")[0] == 403
    assert _ask(npm, "/api/wrapped/clip?key=2026-11&n=0", login=None)[0] == 403
    # Only the logged-in one got as far as Navidrome.
    assert library.looked == ["s1"] and library.asked == [("s1", 30)]


def test_wrapped_files_served(wrapped_served):
    status, headers, page = _ask(wrapped_served, "/wrapped?key=2026-10")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    # Its own scripts, each after those it uses (the story's words, the cards, the sound, the saved picture, and
    # last the page's, which runs them) and style, and nothing inline, which its Content-Security-Policy wouldn't
    # run or use. Its font is asked for as soon as the page is.
    assert re.findall(rb"<script[^>]*>", page) == [
        b'<script src="wrapped_story.js" defer>', b'<script src="wrapped_cards.js" defer>',
        b'<script src="wrapped_sound.js" defer>', b'<script src="wrapped_image.js" defer>',
        b'<script src="wrapped.js" defer>']
    assert page.count(b"</script>") == 5 and b'<script src="wrapped.js" defer></script>' in page
    assert b'href="wrapped.css"' in page and b'href="BricolageGrotesque.woff2"' in page
    # The cards' looks after the stage's, so that a card's own style is the one which holds.
    assert page.index(b'href="wrapped.css"') < page.index(b'href="wrapped_cards.css"')
    assert b"<style" not in page and b" style=" not in page and b"http" not in page
    status, headers, script = _ask(wrapped_served, "/wrapped.js")
    assert status == 200 and headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert b'"/api/wrapped' in script and b'"/api/wrapped/picture' in script and b"innerHTML" not in script
    status, headers, style = _ask(wrapped_served, "/wrapped.css")
    assert status == 200 and headers["Content-Type"] == "text/css; charset=utf-8"
    assert b'url("BricolageGrotesque.woff2")' in style and b"prefers-reduced-motion" in style
    # The CSP allows no picture but the page's own, so nothing in the style is a data or blob address.
    assert b"data:" not in style and b"blob:" not in style
    status, headers, cards = _ask(wrapped_served, "/wrapped_cards.css")
    assert status == 200 and headers["Content-Type"] == "text/css; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    assert b".card-intro" in cards and b"data:" not in cards and b"blob:" not in cards and b"url(" not in cards
    # Not one of the settings page's own files, so changing it never reloads a settings page left open.
    assert not any(name.startswith("wrapped") for name in page_module.PAGE_FILES)


@pytest.mark.parametrize("name, sets", [("wrapped_cards.js", b"NovaWrappedCards"), ("wrapped_sound.js", b"NovaWrappedSound"),
                                        ("wrapped_image.js", b"NovaWrappedImage")])
def test_wrapped_other_scripts_served(wrapped_served, name, sets):
    status, headers, script = _ask(wrapped_served, f"/{name}")
    assert status == 200 and headers["Content-Type"] == "text/javascript; charset=utf-8"
    for header, value in page_module.SAFETY_HEADERS.items():
        assert headers[header] == value
    # Whatever it puts on the page goes on as text, never as markup. Each script sets its one global, which the
    # page looks for (the story plays without the sound's and the saved picture's, but they are there now).
    assert sets in script and b"innerHTML" not in script


def test_wrapped_font_served(wrapped_served):
    # Its own typeface, bundled so nothing is fetched from another site, as Outfit is for the other pages.
    status, headers, font = _ask(wrapped_served, "/BricolageGrotesque.woff2")
    assert status == 200 and headers["Content-Type"] == "font/woff2" and font[:4] == b"wOF2"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    # Its licence comes with it in the repository, not over the page, as Outfit's does.
    assert _ask(wrapped_served, "/BricolageGrotesque-OFL.txt")[0] == 404


def test_wrapped_story_script_served(wrapped_served):
    status, headers, script = _ask(wrapped_served, "/wrapped_story.js")
    assert status == 200 and headers["Content-Type"] == "text/javascript; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    # The words of the story alone: it makes no markup, and sets the one global the page's scripts after it use.
    assert b"NovaWrappedStory" in script and b"innerHTML" not in script


# The plans page

def _plans_folder(files):
    """A folder with two made-up plans, and a file outside it which must never be read."""
    folder = files / "plans"
    folder.mkdir()
    (folder / "2026-11-20-garage-shelving.md").write_text(
        "---\nupdated: 2026-11-20\n---\n# Garage shelving\n\n## Goal\n\nSomewhere for the tins.\n", encoding="utf-8")
    (folder / "2026-11-25-revision-timetable.md").write_text(
        "# Revision timetable\n\n- [ ] Pick the weeks\n", encoding="utf-8")
    (files / "secret.md").write_text("# Not a plan\n", encoding="utf-8")
    return folder


@pytest.fixture
def plans_served(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _page(plans=FakePlans([str(_plans_folder(files))], set_up=True))
    page.start()
    yield page
    page.stop()


def test_plans_api_lists_newest_first(plans_served):
    status, headers, body = _ask(plans_served, "/api/plans")
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"plans": [
        {"name": "2026-11-25-revision-timetable.md", "title": "Revision timetable", "day": "2026-11-25"},
        {"name": "2026-11-20-garage-shelving.md", "title": "Garage shelving", "day": "2026-11-20"}],
        "set_up": True, "enabled": True, "fetch_failed": False}


def _kept(day, text):
    return {"day": day, "written_at": 1_800_000_000, "version": 1, "spoken": "Morning.", "plain": False,
            "sections": [{"key": "lab", "title": "The lab", "text": text, "said": "said aloud", "jobs": ["a1" * 16]}],
            "lab": {"raw": "RAW-LAB-FACTS"}, "lab_at": 1_799_999_000}


def test_article_api_needs_password(npm):
    npm.brain.article = SimpleNamespace(store=SimpleNamespace(all=lambda: [_kept("2026-12-24", "Today.")]))
    for path in ("/article", "/article.js", "/article.css"):
        assert _through_npm(npm, path)[0] == 200, path
    status, _, body = _through_npm(npm, "/api/article")
    assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."})
    _, token = _log_in(npm)
    status, _, body = _through_npm(npm, "/api/article", cookie=token)
    assert status == 200 and [each["day"] for each in json.loads(body)["articles"]] == ["2026-12-24"]
    # Through Tailscale as someone not let in, or not through it at all.
    assert _ask(npm, "/api/article", login="someone@else.com")[0] == 403
    assert _ask(npm, "/api/article", login=None)[0] == 403


def test_article_api_lists_newest_first_without_raw_lab(served):
    served.brain.article = SimpleNamespace(store=SimpleNamespace(
        all=lambda: [_kept("2026-12-24", "Today."), _kept("2026-12-23", "Before.")]))
    status, headers, body = _ask(served, "/api/article")
    found = json.loads(body)
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert [each["day"] for each in found["articles"]] == ["2026-12-24", "2026-12-23"]
    assert found["articles"][0]["sections"] == [
        {"key": "lab", "title": "The lab", "text": "Today.", "jobs": ["a1" * 16]}]
    assert set(found["articles"][0]) == {"day", "written_at", "spoken", "plain", "sections"}
    assert b"RAW-LAB-FACTS" not in body and b"said aloud" not in body


def test_article_api_is_empty_while_there_is_no_article(served):
    served.brain.article = None
    assert json.loads(_ask(served, "/api/article")[2]) == {"articles": []}


@pytest.mark.parametrize("path", ["/article", "/article.js", "/article.css"])
def test_article_page_served_with_safety_headers(served, path):
    status, headers, body = _ask(served, path)
    assert status == 200 and headers["Content-Type"] == page_module.FILES[path][1] and body
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value


def test_plans_api_says_whether_plans_are_set_up_and_switched_on(served):
    # So the plans page can say why there are none, where "write that up" would write nothing.
    for set_up, enabled in ((False, True), (True, False), (True, True)):
        served.brain.plans = FakePlans(set_up=set_up, enabled=enabled)
        assert json.loads(_ask(served, "/api/plans")[2]) == {
            "plans": [], "set_up": set_up, "enabled": enabled, "fetch_failed": False}


def test_plans_api_says_that_the_vault_was_not_fetched_and_never_why(served):
    # So the page can say its list may be old. The reason can name a host or a key's file, and this
    # answer is also served through NPM: the settings page is where it is read.
    served.brain.plans = FakePlans(set_up=True, last_error="couldn't reach example.test")
    body = _ask(served, "/api/plans")[2]
    assert json.loads(body) == {"plans": [], "set_up": True, "enabled": True, "fetch_failed": True}
    assert b"example.test" not in body


def test_plans_api_does_not_follow_a_link_out(plans_served, files):
    os.symlink(files / "secret.md", files / "plans" / "2026-11-26-link.md")
    assert "2026-11-26-link.md" not in [one["name"] for one in json.loads(_ask(plans_served, "/api/plans")[2])["plans"]]
    status, _, body = _ask(plans_served, "/api/plans/note?name=2026-11-26-link.md")
    assert (status, json.loads(body)) == (404, {"success": False, "message": "There's no plan by that name."})


def test_plans_api_with_none_set_up(served):
    served.brain.plans = None
    assert json.loads(_ask(served, "/api/plans")[2]) == {
        "plans": [], "set_up": False, "enabled": False, "fetch_failed": False}
    assert _ask(served, "/api/plans/note?name=a.md")[0] == 404


def test_plans_note_read_only_if_listed(plans_served):
    status, _, body = _ask(plans_served, "/api/plans/note?name=2026-11-20-garage-shelving.md")
    answer = json.loads(body)
    assert status == 200 and answer["name"] == "2026-11-20-garage-shelving.md"
    assert "Somewhere for the tins." in answer["text"]
    for name in ("../secret.md", "..%2Fsecret.md", "secret.md", "nothing.md", "", "/etc/passwd"):
        status, _, body = _ask(plans_served, f"/api/plans/note?name={name}")
        assert (status, json.loads(body)) == (404, {"success": False, "message": "There's no plan by that name."}), name
    assert _ask(plans_served, "/api/plans/note")[0] == 404


def test_plans_needs_login(npm, files):
    npm.brain.plans = FakePlans([str(_plans_folder(files))])
    for path in ("/plans", "/plans.js", "/note.js", "/note.css", "/plans.css", "/Outfit.woff2"):
        assert _through_npm(npm, path)[0] == 200, path
    for path in ("/api/plans", "/api/plans/note?name=2026-11-20-garage-shelving.md"):
        status, _, body = _through_npm(npm, path)
        assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."}), path
    _, token = _log_in(npm)
    status, _, body = _through_npm(npm, "/api/plans", cookie=token)
    assert status == 200 and len(json.loads(body)["plans"]) == 2
    assert _ask(npm, "/api/plans", login="someone@else.com")[0] == 403
    assert _ask(npm, "/api/plans/note?name=2026-11-20-garage-shelving.md", login=None)[0] == 403


def test_plans_files_served(plans_served):
    status, headers, page = _ask(plans_served, "/plans")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    assert re.findall(rb"<script[^>]*>", page) == [b'<script src="note.js" defer>', b'<script src="plans.js" defer>']
    assert b'href="note.css"' in page and b'href="plans.css"' in page and b"<style" not in page and b" style=" not in page and b"http" not in page
    status, headers, script = _ask(plans_served, "/plans.js")
    assert status == 200 and headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert b'"/api/plans' in script and b"innerHTML" not in script
    status, headers, script = _ask(plans_served, "/note.js")
    assert status == 200 and headers["Content-Type"] == "text/javascript; charset=utf-8"
    assert b"function drawNote" in script and b"innerHTML" not in script
    status, headers, style = _ask(plans_served, "/plans.css")
    assert status == 200 and headers["Content-Type"] == "text/css; charset=utf-8"
    assert b'url("Outfit.woff2")' in style
    assert not any(name.startswith("plans") for name in page_module.PAGE_FILES)
    # The CSP allows no image but the page's own, and the stylesheet draws its ticks without one.
    assert b"url(" not in style.replace(b'url("Outfit.woff2")', b"") and b"data:" not in style
    assert style.count(b"\nbody {") == 1


# Approvals: passkeys, the phone's approval page and the gated settings - at the Tailscale address only

NEEDS_OK = "That needs your OK first, so nothing was changed."
CANT_ASK = ("Nova can't reach your phone or a computer you approve on to ask. Set the phone's ntfy topic under "
            "Notifications, or wake the computer first.")
ONLY_TAILNET = "Approvals are only at the page's Tailscale address."
SATELLITES_ONLY_TAILNET = "Satellites are added, removed and given passwords only at the page's Tailscale address."
SERVER_ADDRESSES_ONLY_TAILNET = "Server addresses are changed at the page's Tailscale address."
REQUEST_ID = "0123456789abcdef0123456789abcdef"


class ApprovalClock:
    """The approval service's monotonic and wall time, moved by hand."""

    def __init__(self):
        self.mono, self.epoch = 1000.0, 1_800_000_000.0

    def now(self):
        return self.mono

    def wall(self):
        return self.epoch

    def move(self, seconds):
        self.mono += seconds
        self.epoch += seconds


class PhoneNtfy:
    """ntfy as the approval service uses it: a phone topic, and what was sent to it."""

    phone = "phone-topic"

    def __init__(self):
        self.sent = []
        # Set, every try at sending gives up - the server down, or a wrong token.
        self.fails = False

    def send_soon(self, topic, message, title="", priority=0, click="", waits=(), failed=None):
        self.sent.append({"topic": topic, "message": message, "title": title, "click": click})
        if self.fails and failed is not None:
            threading.Thread(target=failed, daemon=True).start()


class Approving:
    """A page over a brain with a real approval service, passkey store and satellite rooms."""

    def __init__(self, files, tmp_path, passkeys=1, approvers=()):
        (files / "config.yaml").write_text("ntfy:\n  url: http://ntfy.test\n")
        self.running = Config()
        self.clock = ApprovalClock()
        self.ntfy = PhoneNtfy()
        self.passkeys = PasskeyStore(str(tmp_path / "passkeys.json"))
        self.rooms = SatelliteRooms(str(tmp_path / "satellite_rooms.json"))
        self.rooms.seen("bedroom", False, "pi")
        # The PC first, so it's let approve, as the first way set up.
        self.rooms.seen("pc", True, "pc", approves=True, guarded=False)
        self.approvers = list(approvers)
        self.approvals = Approvals(lambda: self.running.section("approvals"), self.passkeys, ntfy=self.ntfy,
                                   approvers=lambda: self.approvers,
                                   guards=lambda: bool(self.rooms.approving(["bedroom", "pc"])),
                                   now=self.clock.now, wall=self.clock.wall)
        self.page = _page(running=self.running, config=self.running, ntfy=Ntfy("http://ntfy.test"),
                          sessions={"bedroom": FakeSession()}, known=["bedroom", "pc"],
                          approvals=self.approvals, passkeys=self.passkeys, rooms=self.rooms)
        self.phones = [self.add_passkey(name) for name in ("Phone", "Spare")[:passkeys]]

    def add_passkey(self, name):
        phone = FakeAuthenticator()
        assert self.passkeys.add(Passkey(id=b64url(phone.credential_id), name=name,
                                         public_key=b64url(phone.public_key_der), algorithm=phone.algorithm,
                                         counter=0, origin=AUTH_ORIGIN, added=self.clock.wall())) is None
        return phone

    def post(self, path, body, origin=AUTH_ORIGIN, **headers):
        """Posts a change as the page does, with the Origin header a browser sends with it."""
        if origin:
            headers["Origin"] = origin
        status, _, answer = _ask(self.page, path, body, X_Nova="page", **headers)
        return status, json.loads(answer)

    def asked(self, path, body, answer):
        """
        Posts a change which waits for approval, answers the request it makes as the
        phone would - `answer(id)` - and gives what the change said.
        """
        before = len(self.ntfy.sent)
        out = {}
        thread = threading.Thread(target=lambda: out.update(said=self.post(path, body)))
        thread.start()
        _until_true(lambda: len(self.ntfy.sent) > before)
        answer(self.ntfy.sent[-1]["click"].rsplit("/", 1)[1].split("?")[0])
        thread.join(5)
        return out["said"]

    def approve_with(self, phone):
        """Approves a request through the page's own endpoint, with this passkey."""
        def approve(id):
            request = self.approvals.lookup(id)
            signed = phone.assert_(request.challenge)
            status, said = self.post("/api/approvals/answer", {
                "id": id, "credential_id": b64url(signed["credential_id"]),
                "client_data": b64url(signed["client_data_json"]),
                "authenticator_data": b64url(signed["authenticator_data"]),
                "signature": b64url(signed["signature"])})
            assert (status, said) == (200, {"success": True, "message": "Approved."})
        return approve

    def refuse(self, id):
        assert self.post("/api/approvals/refuse", {"id": id}) == (200, {"success": True, "message": "Refused."})


def _until_true(check, seconds=5.0):
    """Waits for something done on another thread."""
    give_up = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < give_up, "timed out waiting"
        time.sleep(0.01)


@pytest.fixture
def approving(files, tmp_path, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    world = Approving(files, tmp_path)
    world.page.start()
    yield world
    world.approvals.stop()
    world.page.stop()


def test_the_approve_page_is_served_for_a_request_id(approving):
    status, headers, body = _ask(approving.page, f"/approve/{REQUEST_ID}")
    with open(os.path.join(page_module.WEB_FOLDER, "approve.html"), "rb") as file:
        file_body = file.read()
    assert (status, body == file_body) == (200, True)
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    assert _ask(approving.page, "/approve.js")[0] == 200
    # A link which lost a character, or any other address under /approve/, gets the page too, whose
    # script says there's no such request, rather than a line of JSON.
    for path in ("/approve/xyz", f"/approve/{REQUEST_ID}0", f"/approve/{REQUEST_ID.upper()}", "/approve/"):
        status, headers, body = _ask(approving.page, path)
        assert (status, headers["Content-Type"], body == file_body) == (200, "text/html; charset=utf-8", True), path
    # Only for the logins allowed.
    assert _ask(approving.page, f"/approve/{REQUEST_ID}", login="someone@else.com")[0] == 403
    assert {"approve.html", "approve.js"} <= set(page_module.PAGE_FILES)


def _sentence_page(status, headers, body):
    """The sentence on a small page of its own, checked to load nothing at all; gives the sentence."""
    assert status == 403 and headers["Content-Type"] == "text/html; charset=utf-8"
    text = body.decode()
    style = text.split("<style>")[1].split("</style>")[0]
    allowed = "'sha256-" + base64.b64encode(hashlib.sha256(style.encode()).digest()).decode() + "'"
    assert headers["Content-Security-Policy"] == (f"default-src 'none'; style-src {allowed}; frame-ancestors 'none'; "
                                                  "base-uri 'none'; form-action 'none'")
    assert headers.get_all("Content-Security-Policy") == [headers["Content-Security-Policy"]]
    assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"
    for loads in ("<link", "<script", "src=", "href=", "url("):
        assert loads not in text, loads
    return text.split("<p>")[1].split("</p>")[0]


def test_a_login_not_let_in_is_told_on_a_small_page_of_its_own_and_sent_nothing_else(served):
    page = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    for path in ("/", f"/approve/{REQUEST_ID}"):
        said = _sentence_page(*_ask(served, path, login="Someone@github", Accept=page))
        assert said == ("Tailscale says you are someone@github, and that login isn&#x27;t let in. Add it to "
                        "settings_page.allow in ~/.config/nova/config.yaml on the brain, then restart Nova."), path
    said = _sentence_page(*_ask(served, "/", login=None, Accept=page))
    assert said.startswith("This request didn&#x27;t come through Tailscale.")
    # Its login is only ever text there.
    assert "&lt;b&gt;" in _sentence_page(*_ask(served, "/", login="<b>x</b>@github", Accept=page))
    # Anything but a page is answered as before, and no file is sent with any of it.
    for path in ("/settings.css", "/api/state", "/Outfit.woff2"):
        status, headers, body = _ask(served, path, login="Someone@github", Accept="*/*")
        assert (status, headers["Content-Type"], body.startswith(b"Tailscale says")) == (
            403, "text/plain; charset=utf-8", True), path


def test_an_open_request_is_described_with_its_challenge(approving):
    request = approving.approvals.request("Remove 'Dentist', Tue 25 Nov 10:00")
    status, _, body = _ask(approving.page, f"/api/approvals/request?id={request.id}")
    assert status == 200 and json.loads(body) == {
        "state": "open", "description": "Remove 'Dentist', Tue 25 Nov 10:00", "challenge": b64url(request.challenge),
        "credentials": [b64url(approving.phones[0].credential_id)], "rp_id": "nova.example.ts.net", "seconds_left": 120}
    for asked in (REQUEST_ID, "not-an-id", ""):
        assert json.loads(_ask(approving.page, f"/api/approvals/request?id={asked}")[2])["state"] == "unknown"
    assert json.loads(_ask(approving.page, "/api/approvals/request")[2])["state"] == "unknown"


def test_an_answered_one_says_answered_and_gives_no_challenge(approving):
    answered = approving.approvals.request("Remove 'Dentist'")
    approving.refuse(answered.id)
    said = json.loads(_ask(approving.page, f"/api/approvals/request?id={answered.id}")[2])
    assert said["state"] == "answered" and "challenge" not in said and said["credentials"] == []
    run_out = approving.approvals.request("Remove 'Gym'")
    approving.clock.move(3 * 60)
    approving.approvals.wait(run_out)
    said = json.loads(_ask(approving.page, f"/api/approvals/request?id={run_out.id}")[2])
    assert said["state"] == "expired" and "challenge" not in said


def test_an_open_request_says_how_long_is_left_and_one_past_its_wait_is_run_out(approving):
    request = approving.approvals.request("Remove 'Dentist'")
    asked = f"/api/approvals/request?id={request.id}"
    approving.clock.move(119.5)
    # Rounded up, so an open request never says it has no time left.
    assert json.loads(_ask(approving.page, asked)[2])["seconds_left"] == 1
    # Past its wait, though nothing has settled it yet: run out, with no challenge, as an answer would be told.
    approving.clock.move(1)
    said = json.loads(_ask(approving.page, asked)[2])
    assert (said["state"], said["outcome"], said["description"]) == ("expired", "timeout", "Remove 'Dentist'")
    assert "challenge" not in said and "seconds_left" not in said and said["credentials"] == []


def test_a_settled_request_says_how_it_ended_so_the_page_can_name_it(approving):
    refused = approving.approvals.request("Remove 'Gym'")
    approving.refuse(refused.id)
    run_out = approving.approvals.request("Remove 'Swim'")
    approving.clock.move(3 * 60)
    approving.approvals.wait(run_out)
    # Approved last, as an approval would cover any asked after it.
    approved = approving.approvals.request("Remove 'Dentist'")
    approving.approve_with(approving.phones[0])(approved.id)
    for request, state, outcome in ((approved, "answered", "approved"), (refused, "answered", "refused"),
                                    (run_out, "expired", "timeout")):
        said = json.loads(_ask(approving.page, f"/api/approvals/request?id={request.id}")[2])
        assert (said["state"], said.get("outcome"), said["description"]) == (state, outcome, request.description)
        assert "challenge" not in said and said["credentials"] == []
    # Nor is anything said of how a request nobody knows ended.
    assert "outcome" not in json.loads(_ask(approving.page, f"/api/approvals/request?id={REQUEST_ID}")[2])


def test_approving_through_the_page_settles_it(approving, caplog):
    caplog.set_level(logging.DEBUG)
    ran = []
    pending = approving.approvals.gate("Remove 'Dentist'", lambda: ran.append(1) or {"message": "Removed."}, None)
    assert pending["message"] == "That needs your OK. Check your phone."
    id = approving.ntfy.sent[-1]["click"].rsplit("/", 1)[1].split("?")[0]
    asked = json.loads(_ask(approving.page, f"/api/approvals/request?id={id}")[2])
    signed = approving.phones[0].assert_(from_b64url(asked["challenge"]))
    answer = {"id": id, "credential_id": b64url(signed["credential_id"]),
              "client_data": b64url(signed["client_data_json"]),
              "authenticator_data": b64url(signed["authenticator_data"]), "signature": b64url(signed["signature"])}
    # Anything but base64url text, in any field, is refused before it's checked, and leaves it open.
    for field in ("credential_id", "client_data", "authenticator_data", "signature"):
        for bad in (123, None, ["x"], "not base64url!"):
            status, said = approving.post("/api/approvals/answer", {**answer, field: bad})
            assert said["success"] is False, (field, bad)
    assert approving.approvals.lookup(id).outcome is None
    assert approving.post("/api/approvals/answer", answer) == (200, {"success": True, "message": "Approved."})
    _until_true(lambda: ran == [1])
    # The same assertion again settles nothing more.
    assert approving.post("/api/approvals/answer", answer)[1] == {"success": False, "message": "Already answered."}
    assert ran == [1]
    for secret in (id, asked["challenge"], answer["credential_id"], answer["signature"]):
        assert secret not in caplog.text


def test_refusing_through_the_page_needs_no_passkey(approving):
    request = approving.approvals.request("Remove 'Dentist'")
    approving.refuse(request.id)
    assert request.outcome == "refused"
    assert approving.post("/api/approvals/refuse", {"id": request.id})[1] == {"success": False,
                                                                               "message": "Already answered."}
    assert approving.post("/api/approvals/refuse", {"id": 5})[1]["success"] is False


def _register(world, phone, name="Phone", origin=AUTH_ORIGIN, begun=None):
    """Adds a passkey through the page, as its Add a passkey button does; gives what finishing said."""
    if begun is None:
        status, begun = world.post("/api/passkeys/begin", {})
        assert status == 200 and begun["success"], begun
    made = phone.register(from_b64url(begun["challenge"]), origin=origin)
    return world.post("/api/passkeys/finish", {
        "name": name, "credential_id": b64url(made["credential_id"]), "client_data": b64url(made["client_data_json"]),
        "authenticator_data": b64url(made["authenticator_data"]), "public_key": b64url(made["public_key_der"]),
        "algorithm": made["algorithm"]}, origin=origin)[1]


@pytest.fixture
def no_passkeys(files, tmp_path, monkeypatch):
    """No way to approve set up at all: no passkey, and the PC not let approve."""
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    world = Approving(files, tmp_path, passkeys=0)
    world.rooms.set_can_approve("pc", False)
    world.page.start()
    yield world
    world.approvals.stop()
    world.page.stop()


def test_registering_the_first_passkey_needs_no_approval(no_passkeys):
    phone = FakeAuthenticator()
    status, begun = no_passkeys.post("/api/passkeys/begin", {})
    assert set(begun) == {"success", "challenge", "rp_id", "user_id", "exclude"} and begun["exclude"] == []
    assert len(from_b64url(begun["challenge"])) >= 16 and from_b64url(begun["user_id"])
    assert _register(no_passkeys, phone, begun=begun) == {"success": True, "message": "Added Phone."}
    assert no_passkeys.ntfy.sent == []
    [kept] = no_passkeys.passkeys.all()
    assert (kept.id, kept.name, kept.origin, kept.algorithm) == (
        b64url(phone.credential_id), "Phone", AUTH_ORIGIN, phone.algorithm)
    assert from_b64url(kept.public_key) == phone.public_key_der
    # Listed on the page, without its key.
    listed = json.loads(_ask(no_passkeys.page, "/api/approvals")[2])
    assert listed["passkeys"] == [{"id": kept.id, "name": "Phone", "added": kept.added}]


def test_a_passkeys_name_and_credential_are_checked(no_passkeys):
    for name in ("", "   ", "x" * 31, "Ph\none", "Ph​one", 5):
        assert _register(no_passkeys, FakeAuthenticator(), name=name)["success"] is False, name
    # A credential id other than the one the authenticator made.
    phone = FakeAuthenticator()
    begun = no_passkeys.post("/api/passkeys/begin", {})[1]
    made = phone.register(from_b64url(begun["challenge"]))
    said = no_passkeys.post("/api/passkeys/finish", {
        "name": "Phone", "credential_id": b64url(b"another id"), "client_data": b64url(made["client_data_json"]),
        "authenticator_data": b64url(made["authenticator_data"]), "public_key": b64url(made["public_key_der"]),
        "algorithm": made["algorithm"]})[1]
    assert said == {"success": False, "message": "That passkey didn't check out."}
    assert no_passkeys.passkeys.all() == []


def test_a_second_passkey_needs_an_approval(approving):
    said = approving.asked("/api/passkeys/begin", {}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Add a passkey"
    status, begun = approving.asked("/api/passkeys/begin", {}, approving.approve_with(approving.phones[0]))
    assert begun["success"] and begun["exclude"] == [b64url(approving.phones[0].credential_id)]
    assert _register(approving, FakeAuthenticator(), "Mac", begun=begun) == {"success": True, "message": "Added Mac."}
    assert [each.name for each in approving.passkeys.all()] == ["Phone", "Mac"]
    # The approval a moment ago doesn't cover another: each passkey needs one of its own.
    assert approving.approvals.trusted()
    assert approving.asked("/api/passkeys/begin", {}, approving.refuse) == (200, {"success": False,
                                                                                  "message": NEEDS_OK})
    approving.add_passkey("Spare")
    # At most three, which is said before any approval is asked for.
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/passkeys/begin", {})[1] == {"success": False,
                                                            "message": "Nova keeps at most 3 passkeys."}
    assert len(approving.ntfy.sent) == sent


def test_a_passkey_begun_free_isnt_added_once_another_is_there(no_passkeys):
    phone = FakeAuthenticator()
    begun = no_passkeys.post("/api/passkeys/begin", {})[1]
    # Another added meanwhile - by a registration begun just before, say.
    no_passkeys.add_passkey("Spare")
    assert _register(no_passkeys, phone, begun=begun) == {
        "success": False, "message": "Start again: another passkey was added meanwhile."}
    assert [each.name for each in no_passkeys.passkeys.all()] == ["Spare"]


def test_a_registration_from_http_is_refused(no_passkeys):
    for origin in ("http://nova.example.ts.net", None):
        said = _register(no_passkeys, FakeAuthenticator(), origin=origin)
        # Saying where that is, and what has to be on for it to be there.
        assert said == {"success": False, "message": "Passkeys can only be added at the page's https address: "
                                                     "https:// and the brain's name on your tailnet, once HTTPS "
                                                     "certificates are on in Tailscale's admin page."}
        assert no_passkeys.post("/api/passkeys/begin", {}, origin=origin)[1] == said
    assert no_passkeys.passkeys.all() == []


def test_a_challenge_is_used_once_and_runs_out(no_passkeys):
    phone = FakeAuthenticator()
    begun = no_passkeys.post("/api/passkeys/begin", {})[1]
    # A failed finish uses it up too.
    assert _register(no_passkeys, phone, origin="https://elsewhere.example.ts.net", begun=begun)["success"] is False
    assert _register(no_passkeys, phone, begun=begun) == {"success": False,
                                                          "message": "Start again: that took too long."}
    begun = no_passkeys.post("/api/passkeys/begin", {})[1]
    started = time.monotonic()
    no_passkeys.page._now = lambda: started + 121
    assert _register(no_passkeys, phone, begun=begun) == {"success": False,
                                                          "message": "Start again: that took too long."}
    no_passkeys.page._now = time.monotonic
    assert no_passkeys.passkeys.all() == []
    assert _register(no_passkeys, phone) == {"success": True, "message": "Added Phone."}


def test_removing_the_only_way_needs_nothing_and_another_needs_an_approval(files, tmp_path, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    world = Approving(files, tmp_path, passkeys=2)
    world.page.start()
    try:
        phone, spare = world.phones
        said = world.asked("/api/passkeys/remove", {"id": b64url(spare.credential_id)}, world.refuse)
        assert said == (200, {"success": False, "message": NEEDS_OK})
        assert world.ntfy.sent[-1]["message"] == "Remove the passkey 'Spare'"
        # The one being removed can't answer for itself.
        assert world.approvals.lookup(world.ntfy.sent[-1]["click"].rsplit("/", 1)[1].split("?")[0]).credentials == (
            b64url(phone.credential_id),)
        said = world.asked("/api/passkeys/remove", {"id": b64url(spare.credential_id)}, world.approve_with(phone))
        assert said == (200, {"success": True, "message": "Removed Spare."})
        sent = len(world.ntfy.sent)
        # The PC is still a way to approve, though asleep, so the last passkey isn't free while it is.
        assert world.post("/api/passkeys/remove", {"id": b64url(phone.credential_id)}) == (
            200, {"success": False, "message": CANT_ASK})
        assert world.post("/api/approvals/can-approve", {"name": "pc", "on": False})[1]["success"]
        assert world.post("/api/passkeys/remove", {"id": b64url(phone.credential_id)}) == (
            200, {"success": True, "message": "Removed Phone."})
        assert len(world.ntfy.sent) == sent and world.passkeys.all() == []
        assert world.post("/api/passkeys/remove", {"id": b64url(phone.credential_id)})[1]["success"] is False
    finally:
        world.approvals.stop()
        world.page.stop()


UNREACHED = "Nova couldn't reach your phone to ask, so nothing was changed."


def test_a_raise_the_phone_couldnt_be_asked_about_says_so_and_changes_nothing(approving, files):
    # "That needs your OK first" read as if he had missed the notification, which never went.
    before = (files / "config.yaml").read_text()
    approving.ntfy.fails = True
    said = approving.post("/api/settings", {"changes": {"approvals.trust_minutes": 10}})
    assert said == (200, {"success": False, "message": UNREACHED})
    assert (files / "config.yaml").read_text() == before
    assert approving.running.section("approvals")["trust_minutes"] == 5


def test_letting_a_satellite_approve_when_the_phone_couldnt_be_asked_says_so_and_changes_nothing(approving):
    assert approving.post("/api/approvals/can-approve", {"name": "pc", "on": False})[1]["success"]
    approving.ntfy.fails = True
    said = approving.post("/api/approvals/can-approve", {"name": "pc", "on": True})
    assert said == (200, {"success": False, "message": UNREACHED})
    assert approving.rooms.can_approve("pc") is False


def _trust_minutes_saved(files):
    return (yaml.safe_load((files / "config.yaml").read_text()) or {}).get("approvals", {}).get("trust_minutes")


@pytest.mark.parametrize("name, label, raised, lowered", [
    ("stop_minutes", "Minutes a stop may last before hands-free ends", 30, 5),
    ("walk_minutes", "Minutes a walk lasts before Nova asks", 120, 20)])
def test_raising_a_drives_times_needs_an_approval_of_its_own_and_lowering_doesnt(approving, name, label, raised, lowered):
    was = approving.running.section("phone")[name]
    changes = {"changes": {f"phone.{name}": raised}}
    assert approving.asked("/api/settings", changes, approving.refuse) == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == f"Change '{label}' to {raised}"
    assert approving.running.section("phone")[name] == was
    assert approving.asked("/api/settings", changes, approving.approve_with(approving.phones[0]))[1]["success"]
    assert approving.running.section("phone")[name] == raised
    # Lowering it, and how sure the phone must be of its wake word, ask nothing.
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/settings", {"changes": {f"phone.{name}": lowered,
                                                        "phone.wake_word_confidence": 0.7}})[1]["success"]
    assert len(approving.ntfy.sent) == sent and approving.running.section("phone")[name] == lowered


def test_raising_the_trust_minutes_needs_an_approval_and_lowering_doesnt(approving, files):
    before = (files / "config.yaml").read_text()
    said = approving.asked("/api/settings", {"changes": {"approvals.trust_minutes": 10}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Change 'Minutes one approval lasts' to 10"
    assert (files / "config.yaml").read_text() == before
    assert approving.running.section("approvals")["trust_minutes"] == 5
    said = approving.asked("/api/settings", {"changes": {"approvals.trust_minutes": 10}},
                           approving.approve_with(approving.phones[0]))
    assert said[1]["success"] and _trust_minutes_saved(files) == 10
    assert approving.running.section("approvals")["trust_minutes"] == 10
    # Another raise asks again, though the trust window is open.
    assert approving.approvals.trusted()
    said = approving.asked("/api/settings", {"changes": {"approvals.album_count": 4}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    # Lowering, and a raise of one which isn't gated, ask nothing.
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/settings", {"changes": {"approvals.trust_minutes": 1}})[1]["success"]
    assert approving.post("/api/settings", {"changes": {"approvals.wait_minutes": 1,
                                                        "journeys.buffer_minutes": 30}})[1]["success"]
    assert len(approving.ntfy.sent) == sent and _trust_minutes_saved(files) == 1
    # One out of its limits is refused without asking.
    assert approving.post("/api/settings", {"changes": {"approvals.album_count": 99}})[1]["success"] is False
    assert len(approving.ntfy.sent) == sent
    # With no way to approve set up, a raise is free - once the approval's trust window has closed, so it's that
    # which lets it.
    approving.clock.move(2 * 60)
    approving.passkeys.remove(b64url(approving.phones[0].credential_id))
    approving.rooms.set_can_approve("pc", False)
    assert approving.post("/api/settings", {"changes": {"approvals.album_count": 20}})[1]["success"]
    assert len(approving.ntfy.sent) == sent


def test_the_approvals_section_is_told_whether_the_phone_can_be_asked(approving):
    # A passkey answers only from the phone's notification, so the page mustn't count the phone
    # as a way to approve, nor leave a new user thinking a passkey is all it takes, without a topic.
    assert json.loads(_ask(approving.page, "/api/approvals")[2])["phone_topic"] is True
    approving.ntfy.phone = ""
    assert json.loads(_ask(approving.page, "/api/approvals")[2])["phone_topic"] is False


def test_the_approvals_hint_and_the_settings_file_name_updating_by_voice_as_a_big_action():
    # "Update Nova" said aloud waits for an OK as removing an event does (ActionExecutor.update_nova), so
    # the two places which list the big actions name it too.
    with open(os.path.join(page_module.WEB_FOLDER, "settings.html")) as file:
        hint = re.search(r'<p class="hint">A big action - ([^<]*) - waits for your OK', file.read()).group(1)
    assert hint == "removing events, a big download, updating Nova by voice"
    with open(paths.DEFAULTS_FILE) as file:
        comment = re.search(r"# Big actions \(([^)]*)\)", file.read()).group(1)
    assert "updating Nova by voice" in " ".join(comment.replace("#", " ").split())


def test_switching_can_approve_on_needs_an_approval_and_off_doesnt(approving):
    listed = json.loads(_ask(approving.page, "/api/approvals")[2])
    # Only the satellites which said they approve.
    assert listed["satellites"] == [{"name": "pc", "spoken": "the PC", "connected": False, "can_approve": True}]
    assert listed["trusted_until"] is None and listed["recent"] == []
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/approvals/can-approve", {"name": "pc", "on": False}) == (
        200, {"success": True, "message": "Saved. The PC won't be asked to approve now."})
    assert len(approving.ntfy.sent) == sent and approving.rooms.can_approve("pc") is False
    said = approving.asked("/api/approvals/can-approve", {"name": "pc", "on": True}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Let the PC approve"
    assert approving.rooms.can_approve("pc") is False
    said = approving.asked("/api/approvals/can-approve", {"name": "pc", "on": True},
                           approving.approve_with(approving.phones[0]))
    assert said == (200, {"success": True, "message": "Saved. The PC can approve now."})
    assert approving.rooms.can_approve("pc") is True
    # Switched off and on again, it asks again, though the trust window is open.
    assert approving.post("/api/approvals/can-approve", {"name": "pc", "on": False})[1]["success"]
    assert approving.approvals.trusted()
    said = approving.asked("/api/approvals/can-approve", {"name": "pc", "on": True}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK}) and approving.rooms.can_approve("pc") is False
    # A satellite which never said it approves has no switch.
    for name, on in (("bedroom", True), ("bedroom", False), ("nowhere", True), ("pc", "yes")):
        assert approving.post("/api/approvals/can-approve", {"name": name, "on": on})[1]["success"] is False
    assert approving.rooms.can_approve("bedroom") is False


def test_after_a_re_key_switching_can_approve_on_asks_afresh(approving):
    # The trust window open, from an approval just given.
    request = approving.approvals.request("Remove 'Dentist'")
    approving.approve_with(approving.phones[0])(request.id)
    assert approving.approvals.trusted()
    # The PC re-keyed, as the brain does it.
    approving.rooms.forget_approval("pc", approving.approvals.guarded())
    assert approving.rooms.can_approve("pc") is False
    sent = len(approving.ntfy.sent)
    said = approving.asked("/api/approvals/can-approve", {"name": "pc", "on": True}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK}) and len(approving.ntfy.sent) == sent + 1
    assert approving.rooms.can_approve("pc") is False


class AnsweringPC:
    """A connected PC which approves, answering each prompt as it's set to."""

    name = "pc"

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def ask_approval(self, id, description, wait):
        self.asked.append(description)
        return self.answer

    def withdraw_approval(self, id):
        return True


def test_a_blank_phone_topic_never_makes_a_security_change_free(approving, files):
    # The topic blanked and the PC asleep: nothing can be asked, but a way is still set up - so each is refused.
    approving.ntfy.phone = ""
    phone = approving.phones[0]
    config = (files / "config.yaml").read_text()
    for path, body in (("/api/passkeys/remove", {"id": b64url(phone.credential_id)}),
                       ("/api/passkeys/begin", {}),
                       ("/api/settings", {"changes": {"approvals.trust_minutes": 10}})):
        assert approving.post(path, body) == (200, {"success": False, "message": CANT_ASK}), path
    assert approving.post("/api/approvals/can-approve", {"name": "pc", "on": False})[1]["success"]
    # A passkey guards them too, the PC switched off: removing the spare leaves the phone's.
    spare = approving.add_passkey("Spare")
    for path, body in (("/api/passkeys/remove", {"id": b64url(spare.credential_id)}),
                       ("/api/passkeys/begin", {}),
                       ("/api/settings", {"changes": {"approvals.album_count": 5}}),
                       ("/api/approvals/can-approve", {"name": "pc", "on": True})):
        assert approving.post(path, body) == (200, {"success": False, "message": CANT_ASK}), path
    assert len(approving.passkeys.all()) == 2 and approving.rooms.can_approve("pc") is False
    assert (files / "config.yaml").read_text() == config and approving.ntfy.sent == []


def test_changing_where_the_phones_approvals_go_needs_an_approval(approving, files):
    said = approving.asked("/api/settings", {"changes": {"ntfy.phone": "another-topic"}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    # Named, never with the topic, which is as good as a password to the phone's notifications.
    assert approving.ntfy.sent[-1]["message"] == "Change 'Topic for sending things to your phone'"
    assert "another-topic" not in (files / "config.yaml").read_text()
    said = approving.asked("/api/settings", {"changes": {"ntfy.url": "http://elsewhere.test"}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Change 'Your ntfy server'"
    # A fresh approval each time, which the trust window never gives.
    said = approving.asked("/api/settings", {"changes": {"ntfy.phone": "another-topic"}},
                           approving.approve_with(approving.phones[0]))
    assert said[1]["success"] and "another-topic" in (files / "config.yaml").read_text()
    assert approving.approvals.trusted()
    said = approving.asked("/api/settings", {"changes": {"ntfy.url": "http://elsewhere.test"}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})


def test_the_phones_topic_is_free_to_set_when_nothing_can_be_asked(approving, files):
    # Setting it is how he gets a way to be asked back, so it's never refused for the lack of one.
    approving.ntfy.phone = ""
    assert approving.post("/api/settings", {"changes": {"ntfy.phone": "new-topic"}})[1]["success"]
    assert "new-topic" in (files / "config.yaml").read_text() and approving.ntfy.sent == []


def test_with_no_way_set_up_the_phones_topic_is_free(no_passkeys, files):
    assert no_passkeys.post("/api/settings", {"changes": {"ntfy.phone": "new-topic"}})[1]["success"]
    assert no_passkeys.ntfy.sent == []


def test_the_first_passkey_needs_the_pcs_ok_once_it_approves(files, tmp_path, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    pc = AnsweringPC(False)
    world = Approving(files, tmp_path, passkeys=0, approvers=[pc])
    world.page.start()
    try:
        assert world.post("/api/passkeys/begin", {}) == (200, {"success": False, "message": NEEDS_OK})
        assert pc.asked == ["Add a passkey"]
        pc.answer = True
        status, begun = world.post("/api/passkeys/begin", {})
        assert status == 200 and begun["success"]
        assert _register(world, FakeAuthenticator(), begun=begun) == {"success": True, "message": "Added Phone."}
        # The PC let approve but asleep is still set up: refused, as it can't be asked.
        world.passkeys.remove(world.passkeys.all()[0].id)
        world.approvers.clear()
        assert world.post("/api/passkeys/begin", {}) == (200, {"success": False, "message": CANT_ASK})
    finally:
        world.approvals.stop()
        world.page.stop()


def test_a_passkey_begun_free_isnt_added_once_a_pc_may_approve(no_passkeys):
    phone = FakeAuthenticator()
    begun = no_passkeys.post("/api/passkeys/begin", {})[1]
    assert begun["success"]
    # Switched on free meanwhile, as nothing was set up: the passkey begun free is no longer the first way.
    assert no_passkeys.post("/api/approvals/can-approve", {"name": "pc", "on": True})[1]["success"]
    assert _register(no_passkeys, phone, begun=begun) == {
        "success": False, "message": "Start again: a way to approve was set up meanwhile."}
    assert no_passkeys.passkeys.all() == []


def test_without_approvals_each_endpoint_says_so(served):
    assert json.loads(_ask(served, "/api/approvals")[2]) == {"passkeys": [], "satellites": [],
                                                              "trusted_until": None, "recent": [],
                                                              "phone_topic": False}
    assert json.loads(_ask(served, f"/api/approvals/request?id={REQUEST_ID}")[2])["state"] == "unknown"
    for path, body in (("/api/approvals/answer", {"id": REQUEST_ID}), ("/api/approvals/refuse", {"id": REQUEST_ID}),
                       ("/api/passkeys/begin", {}), ("/api/passkeys/remove", {"id": "abc"}),
                       ("/api/approvals/can-approve", {"name": "bedroom", "on": True})):
        said = json.loads(_ask(served, path, body, X_Nova="page")[2])
        assert said == {"success": False, "message": "Approvals aren't set up."}, path


def test_approvals_are_refused_through_npm(files, tmp_path, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    world = Approving(files, tmp_path)
    page = _npm_page(files, password=PASSWORD)
    page.brain, page.running = world.page.brain, world.running
    page.start()
    try:
        _, token = _log_in(page)
        request = world.approvals.request("Remove 'Dentist'")
        config, keys = (files / "config.yaml").read_text(), world.passkeys.all()
        phone = world.phones[0]
        gets = [f"/approve/{request.id}", "/approve.js", "/approve.js?v=1", "/api/approvals",
                f"/api/approvals/request?id={request.id}"]
        posts = [("/api/approvals/answer", {"id": request.id}), ("/api/approvals/refuse", {"id": request.id}),
                 ("/api/passkeys/begin", {}), ("/api/passkeys/finish", {"name": "Phone"}),
                 ("/api/passkeys/remove", {"id": b64url(phone.credential_id)}),
                 ("/api/approvals/can-approve", {"name": "pc", "on": False}),
                 ("/api/settings", {"changes": {"approvals.trust_minutes": 1}}),
                 ("/api/settings", {"changes": {"ntfy.quiet_from": "22:00", "approvals.wait_minutes": 1}}),
                 # Where the phone's approvals go is guarded as they are.
                 ("/api/settings", {"changes": {"ntfy.phone": "another-topic"}}),
                 ("/api/settings", {"changes": {"ntfy.url": "http://elsewhere.test"}})]
        # A satellite's password lets a PC in, and a PC can approve - refused with a sentence of their own,
        # as adding a satellite has nothing to do with approvals to the one who pressed it.
        satellites = [("/api/satellites/add", {"name": "laptop"}), ("/api/satellites/password", {"name": "pc"}),
                      ("/api/satellites/remove", {"name": "pc"}), ("/api/satellites/password?x=1", {"name": "pc"})]
        for path in gets:
            status, _, body = _through_npm(page, path, cookie=token)
            assert (status, json.loads(body)) == (403, {"success": False, "message": ONLY_TAILNET}), path
        # A browser opening the page there is told so on a small page of its own, logged in or not, with
        # nothing of the request in it; the script and the API stay JSON, whatever is asked for.
        browser = "text/html,application/xhtml+xml,*/*;q=0.8"
        for cookie in (token, None):
            said = _sentence_page(*_through_npm(page, f"/approve/{request.id}?go=1", cookie=cookie, Accept=browser))
            assert said == "Approvals are only at the page&#x27;s Tailscale address."
        status, _, body = _through_npm(page, "/approve.js", cookie=token, Accept="*/*")
        assert (status, json.loads(body)) == (403, {"success": False, "message": ONLY_TAILNET})
        status, _, body = _through_npm(page, f"/api/approvals/request?id={request.id}", cookie=token, Accept="*/*")
        assert (status, json.loads(body)) == (403, {"success": False, "message": ONLY_TAILNET})
        for path, body in posts:
            status, _, said = _through_npm(page, path, body, cookie=token, X_Nova="page")
            assert (status, json.loads(said)) == (403, {"success": False, "message": ONLY_TAILNET}), path
        for path, body in satellites:
            status, _, said = _through_npm(page, path, body, cookie=token, X_Nova="page")
            assert (status, json.loads(said)) == (403, {"success": False, "message": SATELLITES_ONLY_TAILNET}), path
        assert request.outcome is None and world.passkeys.all() == keys
        assert page.brain.satellites() == ["bedroom", "pc"]
        assert (files / "config.yaml").read_text() == config and world.rooms.can_approve("pc")
        # Nor are the approval settings shown there; the rest of the page is as before.
        status, _, body = _through_npm(page, "/api/state", cookie=token)
        keys_shown = [each["key"] for each in json.loads(body)["settings"]]
        assert status == 200 and "ntfy.quiet_from" in keys_shown
        assert not any(key.startswith("approvals.") for key in keys_shown)
        assert "ntfy.phone" not in keys_shown and "ntfy.url" not in keys_shown
        # A path which only begins as the approval page's does is no approval path: it's answered as any other.
        status, _, body = _through_npm(page, "/approvement", cookie=token)
        assert status != 403
        assert any(key.startswith("approvals.") for key in (each["key"] for each in page.state()["settings"]))
        status, _, said = _through_npm(page, "/api/settings", {"changes": {"ntfy.quiet_from": "22:00"}},
                                       cookie=token, X_Nova="page")
        assert status == 200 and json.loads(said)["success"]
    finally:
        world.approvals.stop()
        page.stop()


PROXY_ORIGIN = "https://nova.example.com"
PROXY_EVERYTHING = "settings_page.proxy_everything"
PROXY_EVERYTHING_ONLY_TAILNET = "What the password address can do is changed at the page's Tailscale address."


@pytest.fixture
def everything(files, tmp_path, monkeypatch):
    """A page let do everything at its password address, over a brain with real approvals; it posts there, logged in."""
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setattr(approvals_module, "CHECK_EVERY", 0.01)
    world = Approving(files, tmp_path, passkeys=0)
    # The phone's passkey is an older one than any the page adds, as the page stamps those with the real time.
    world.clock.epoch = 1_700_000_000.0
    world.phones = [world.add_passkey("Phone")]
    world.running.apply({("settings_page", "proxy_everything"): True})
    world.npm = page = _npm_page(files, password=PASSWORD)
    page.brain, page.running = world.page.brain, world.running
    page.start()
    world.token = page.logins.make()

    def post(path, body, origin=PROXY_ORIGIN):
        status, _, said = _through_npm(page, path, body, cookie=world.token, X_Nova="page", Origin=origin)
        return status, json.loads(said)

    world.post = post
    world.get = lambda path, **headers: _through_npm(page, path, cookie=world.token, **headers)
    yield world
    world.approvals.stop()
    page.stop()


def test_a_password_address_let_do_everything_shows_and_answers_an_approval(everything):
    request = everything.approvals.request("Remove 'Dentist'")
    with open(os.path.join(page_module.WEB_FOLDER, "approve.html"), "rb") as file:
        served = file.read()
    status, _, body = everything.get(f"/approve/{request.id}?go=1")
    assert (status, body == served) == (200, True)
    assert everything.get("/approve.js")[0] == 200
    status, _, body = everything.get(f"/api/approvals/request?id={request.id}")
    assert (status, json.loads(body)["description"]) == (200, "Remove 'Dentist'")
    status, _, body = everything.get("/api/approvals")
    assert (status, [each["name"] for each in json.loads(body)["passkeys"]]) == (200, ["Phone"])
    assert everything.post("/api/approvals/refuse", {"id": request.id}) == (200, {"success": True, "message": "Refused."})
    assert request.outcome == "refused"


def test_a_passkey_added_at_the_password_address_is_where_the_phones_link_opens_from_then_on(everything):
    # One is there already, so this one needs its approval, as at the Tailscale address.
    said = everything.asked("/api/passkeys/begin", {}, everything.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    everything.clock.move(1)
    status, begun = everything.asked("/api/passkeys/begin", {}, everything.approve_with(everything.phones[0]))
    assert status == 200 and begun["rp_id"] == "nova.example.com"
    phone = FakeAuthenticator(origin=PROXY_ORIGIN)
    assert _register(everything, phone, "Here", origin=PROXY_ORIGIN, begun=begun) == {
        "success": True, "message": "Added Here."}
    assert [(each.name, each.origin) for each in everything.passkeys.all()] == [
        ("Phone", AUTH_ORIGIN), ("Here", PROXY_ORIGIN)]
    request = everything.approvals.request("Remove 'Dentist'", fresh=True)
    assert everything.ntfy.sent[-1]["click"] == f"{PROXY_ORIGIN}/approve/{request.id}?go=1"
    everything.approve_with(phone)(request.id)
    assert request.outcome == "approved"


def test_a_password_address_let_do_everything_still_needs_the_login(everything):
    request = everything.approvals.request("Remove 'Dentist'")
    # The phone's page is served without one, as the plans page is, and its script says to log in.
    assert _through_npm(everything.npm, f"/approve/{request.id}")[0] == 200
    for path in ("/api/approvals", f"/api/approvals/request?id={request.id}", "/api/state"):
        status, _, body = _through_npm(everything.npm, path, Tailscale_User_Login=LOGIN)
        assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."}), path
    for path, body in (("/api/approvals/refuse", {"id": request.id}), ("/api/passkeys/begin", {}),
                       ("/api/satellites/remove", {"name": "pc"}),
                       ("/api/settings", {"changes": {"updates.follow": "releases"}})):
        assert _through_npm(everything.npm, path, body, X_Nova="page")[0] == 401, path
    assert request.outcome is None and everything.npm.brain.satellites() == ["bedroom", "pc"]


def test_a_password_address_let_do_everything_saves_and_shows_what_it_was_refused(everything, files):
    for change in ({"updates.follow": "releases"}, {"approvals.trust_minutes": 1},
                   {"home_assistant.url": "http://elsewhere.test:8123"},
                   {"settings_page.address": PROXY_ORIGIN}):
        status, said = everything.post("/api/settings", {"changes": change})
        assert (status, said["success"]) == (200, True), change
    status, said = everything.post("/api/keys", {"name": "SPOTIFY_REDIRECT_URI",
                                                 "value": "http://127.0.0.1:8888/callback"})
    assert (status, said["success"]) == (200, True)
    shown = [each["key"] for each in json.loads(everything.get("/api/state")[2])["settings"]]
    assert {"approvals.trust_minutes", "ntfy.phone", "ntfy.url"} <= set(shown)
    # What needs an approval at the Tailscale address needs one here.
    assert everything.asked("/api/settings", {"changes": {"approvals.trust_minutes": 30}}, everything.refuse) == (
        200, {"success": False, "message": NEEDS_OK})


def test_a_password_address_let_do_everything_names_the_brain_as_it_was_seen_and_never_from_the_request(
        everything, tmp_path):
    app = {"newest": 2, "get": "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"}
    everything.npm.brain.updates = FakeRelease(app=app)
    everything.npm.brain.update = FakeBrainUpdate()
    everything.npm.brain.page_seen = seen = SeenAt(str(tmp_path / "page_address.json"))
    spoof = {"Host": "evil.example.ts.net", "X_Forwarded_Proto": "https"}
    # A satellite reaches the brain at its own name, not the proxy's, and any Host may be sent here.
    told = json.loads(everything.get("/api/state", **spoof)[2])["set_up"]
    assert (told["brain_address"], told["app"]) == (None, app["get"])
    seen.note("brain.example.ts.net", "https")
    told = json.loads(everything.get("/api/state", **spoof)[2])["set_up"]
    assert told["brain_address"] == "brain.example.ts.net:10400"
    everything.get("/", **spoof)
    assert seen.address() == "https://brain.example.ts.net"


def test_the_page_is_told_whether_its_password_address_does_everything(everything, npm):
    assert json.loads(everything.get("/api/login-state")[2])["everything"] is True
    assert json.loads(_through_npm(npm, "/api/login-state")[2])["everything"] is False
    assert json.loads(_ask(npm, "/api/login-state")[2])["everything"] is True


def test_what_the_password_address_can_do_is_opened_only_at_the_tailscale_address(npm, files):
    # Or whoever had the password could open the rest to it.
    page, running = _running(files)
    npm.brain, npm.running = page.brain, running
    token, before = npm.logins.make(), (files / "config.yaml").read_text()
    for change in ({PROXY_EVERYTHING: True}, {"ntfy.quiet_from": "22:00", " Settings_Page.Proxy_Everything": True}):
        status, _, said = _through_npm(npm, "/api/settings", {"changes": change}, cookie=token, X_Nova="page")
        assert (status, json.loads(said)) == (403, {"success": False, "message": PROXY_EVERYTHING_ONLY_TAILNET})
    assert (files / "config.yaml").read_text() == before
    # Switched on at the Tailscale address, it's used at once; switched off at the other, so is that.
    said = json.loads(_ask(npm, "/api/settings", {"changes": {PROXY_EVERYTHING: True}}, X_Nova="page")[2])
    assert said == {"success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    status, _, said = _through_npm(npm, "/api/settings", {"changes": {PROXY_EVERYTHING: False}}, cookie=token,
                                   X_Nova="page")
    assert (status, json.loads(said)["success"]) == (200, True)
    assert _through_npm(npm, "/api/approvals", cookie=token)[0] == 403


def test_opening_everything_to_the_password_needs_an_approval_and_closing_it_doesnt(approving, files):
    before = (files / "config.yaml").read_text()
    on = {"changes": {PROXY_EVERYTHING: True}}
    assert approving.asked("/api/settings", on, approving.refuse) == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Change 'Let the password address do everything'"
    assert (files / "config.yaml").read_text() == before
    assert approving.asked("/api/settings", on, approving.approve_with(approving.phones[0]))[1]["success"]
    sent = len(approving.ntfy.sent)
    # On already, or switched off, loosens nothing.
    assert approving.post("/api/settings", on)[1]["success"]
    assert approving.post("/api/settings", {"changes": {PROXY_EVERYTHING: False}})[1]["success"]
    assert len(approving.ntfy.sent) == sent
    # With a way to approve set up and none to ask, it's refused, as a raise is.
    approving.ntfy.phone = ""
    assert approving.post("/api/settings", on) == (200, {"success": False, "message": CANT_ASK})


def test_a_change_needs_the_pages_own_header(approving):
    request = approving.approvals.request("Remove 'Dentist'")
    phone = approving.phones[0]
    for path, body in (("/api/approvals/refuse", {"id": request.id}), ("/api/approvals/answer", {"id": request.id}),
                       ("/api/passkeys/begin", {}), ("/api/passkeys/finish", {"name": "Phone"}),
                       ("/api/passkeys/remove", {"id": b64url(phone.credential_id)}),
                       ("/api/approvals/can-approve", {"name": "pc", "on": False})):
        status, _, said = _ask(approving.page, path, body)
        assert (status, said) == (403, b"Changes can only be made from the page itself."), path
    assert request.outcome is None and len(approving.passkeys.all()) == 1 and approving.rooms.can_approve("pc")


# Find music: the page's own search, covers and Get

class FakeMusicSearch:
    """Stands in for the brain's MusicSearch: what it was asked, in order, and what it answers."""

    def __init__(self, found=None, known=("1", "2")):
        self.found = found or Found([Row("1", "Song One", ["Artist One"], "Album One", None, True, True),
                                     Row("2", "Song Two", ["Artist One"], "Album One", "Live", False, False)])
        self.known = set(known)
        self.calls = []
        # What each id stands at now, as shown() says, where it isn't Get.
        self.states = {}

    def find(self, query):
        self.calls.append(("find", query))
        return self.found

    def look_up(self, rows):
        self.calls.append(("look_up", [row.id for row in rows]))

    def shown(self, rows):
        self.calls.append(("shown", [row.id for row in rows]))
        return [replace(row, state=self.states.get(row.id, (row.state, None))[0]) for row in rows]

    def get(self, track_id):
        self.calls.append(("get", track_id))
        if track_id not in self.known:
            raise KeyError(track_id)
        return replace(self.found.rows[0], state="getting")

    def state_of(self, track_id):
        if track_id not in self.known:
            raise KeyError(track_id)
        return self.states.get(track_id, ("get", None))

    def cover_of(self, track_id):
        return (b"cover " + track_id.encode(), "image/jpeg") if track_id == "1" else None


def _searching(**kept):
    return _page(music_search=FakeMusicSearch(**kept))


def test_a_search_finds_looks_up_and_shows_before_it_answers():
    page = _searching()
    page.brain.music_search.states["2"] = ("getting", None)
    answer = page.search_music("Song One by Artist One")
    assert page.brain.music_search.calls == [("find", "Song One by Artist One"), ("look_up", ["1", "2"]),
                                             ("shown", ["1", "2"])]
    assert answer["problem"] is None
    assert [(row["id"], row["state"]) for row in answer["rows"]] == [("1", "get"), ("2", "getting")]
    assert answer["rows"][0]["title"] == "Song One" and answer["rows"][1]["label"] == "Live"


def test_a_blank_search_asks_nothing():
    page = _searching()
    for query in ("", "   ", None):
        assert page.search_music(query) == {"rows": [], "problem": None}
    assert page.brain.music_search.calls == []


def test_a_search_is_cut_to_a_hundred_characters():
    page = _searching()
    page.search_music("x" * 150)
    assert page.brain.music_search.calls[0] == ("find", "x" * 100)


def test_a_search_with_a_problem_says_it_and_looks_nothing_up():
    page = _searching(found=Found([], "No songs found."))
    assert page.search_music("nothing") == {"rows": [], "problem": "No songs found."}
    assert [call[0] for call in page.brain.music_search.calls] == ["find"]


def test_a_search_without_a_brain_search_says_so_rather_than_failing():
    answer = _page().search_music("Song One")
    assert answer["rows"] == [] and answer["problem"]


def test_the_search_words_are_logged_only_as_a_transcript(caplog):
    caplog.set_level(logging.INFO)
    _searching().search_music("Song One by Artist One")
    said = [record for record in caplog.records if record.name == page_module.__name__]
    assert said
    for record in said:
        if "Song One" in record.getMessage():
            assert getattr(record, "transcript", False)


def test_get_music_gets_by_id_and_says_who_without_the_title(caplog):
    caplog.set_level(logging.INFO)
    page = _searching()
    answer = page.get_music("1", LOGIN)
    assert answer["success"] and answer["row"]["id"] == "1" and answer["row"]["state"] == "getting"
    assert page.brain.music_search.calls == [("get", "1")]
    logged = [record.getMessage() for record in caplog.records]
    assert any("Get pressed from the page" in line and LOGIN in line for line in logged)
    assert not any("Song One" in line for line in logged)


def test_get_music_of_an_unknown_id_says_so():
    page = _searching()
    for track_id in ("nope", "", 5, None):
        assert page.get_music(track_id, LOGIN) == {"success": False,
                                                   "message": "That song isn't in a recent search."}


def test_get_music_that_cant_start_says_so_not_500():
    page = _searching()

    def broken(track_id):
        raise RuntimeError("secret detail")

    page.brain.music_search.get = broken
    answer = page.get_music("1", LOGIN)
    assert answer["success"] is False and "secret" not in answer["message"]
    # Logged as an error, so it says where the page shows why, as a failed save does.
    assert answer["message"] == "Couldn't start that. Recent problems, under Status, says why."


def test_the_states_of_the_ids_asked_for():
    page = _searching()
    page.brain.music_search.states["2"] = ("failed", "Not found")
    assert page.music_search_states(["1", "2", "gone"]) == {"states": {"1": {"state": "get", "reason": None},
                                                                      "2": {"state": "failed", "reason": "Not found"}}}
    assert page.music_search_states([]) == {"states": {}}


def test_at_most_24_states_are_asked_for():
    ids = [str(n) for n in range(40)]
    page = _searching(known=ids)
    assert len(page.music_search_states(ids)["states"]) == 24


def test_the_cover_of_an_id():
    page = _searching()
    assert page.music_cover("1") == (b"cover 1", "image/jpeg")
    assert page.music_cover("2") is None and page.music_cover("gone") is None and page.music_cover(None) is None


@pytest.fixture
def searching_served(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _searching()
    page.start()
    yield page
    page.stop()


def test_music_search_routes(searching_served):
    status, headers, body = _ask(searching_served, "/api/music/search?q=" + quote("Song One by Artist One"))
    answer = json.loads(body)
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert [row["id"] for row in answer["rows"]] == ["1", "2"] and answer["problem"] is None
    assert searching_served.brain.music_search.calls[0] == ("find", "Song One by Artist One")
    # No words, or none given: nothing is searched.
    for path in ("/api/music/search?q=", "/api/music/search"):
        assert json.loads(_ask(searching_served, path)[2]) == {"rows": [], "problem": None}
    assert sum(call[0] == "find" for call in searching_served.brain.music_search.calls) == 1

    status, _, body = _ask(searching_served, "/api/music/get", {"id": "1"}, X_Nova="page")
    assert status == 200 and json.loads(body)["row"]["state"] == "getting"
    assert json.loads(_ask(searching_served, "/api/music/get", {"id": "x"}, X_Nova="page")[2])["success"] is False
    # No id is a refusal, as for any change.
    assert json.loads(_ask(searching_served, "/api/music/get", {}, X_Nova="page")[2]) == {
        "success": False, "message": "That didn't make sense."}
    # A change, so only from the page itself.
    assert _ask(searching_served, "/api/music/get", {"id": "1"})[0] == 403

    status, _, body = _ask(searching_served, "/api/music/search/state?ids=1,gone,2")
    assert status == 200 and set(json.loads(body)["states"]) == {"1", "2"}
    assert json.loads(_ask(searching_served, "/api/music/search/state")[2]) == {"states": {}}

    status, headers, body = _ask(searching_served, "/api/music/search/cover?id=1")
    assert (status, headers["Content-Type"], body) == (200, "image/jpeg", b"cover 1")
    for path in ("/api/music/search/cover?id=2", "/api/music/search/cover?id=gone", "/api/music/search/cover"):
        status, _, body = _ask(searching_served, path)
        assert status == 404 and not json.loads(body)["success"], path
    # Only the tailnet's own login.
    for path in ("/api/music/search?q=x", "/api/music/search/state?ids=1", "/api/music/search/cover?id=1"):
        assert _ask(searching_served, path, login="someone@else.com")[0] == 403, path


def test_music_search_needs_login_through_npm(files, monkeypatch):
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    page = _npm_page(files, password=PASSWORD)
    page.brain.music_search = search = FakeMusicSearch()
    page.start()
    try:
        for path in ("/api/music/search?q=x", "/api/music/search/state?ids=1", "/api/music/search/cover?id=1"):
            status, _, body = _through_npm(page, path)
            assert (status, json.loads(body)) == (401, {"success": False, "message": "Log in first."}), path
        status, _, body = _through_npm(page, "/api/music/get", {"id": "1"}, X_Nova="page")
        assert status == 401
        assert search.calls == []
        _, token = _log_in(page)
        assert json.loads(_through_npm(page, "/api/music/search?q=x", cookie=token)[2])["problem"] is None
        assert _through_npm(page, "/api/music/search/cover?id=1", cookie=token)[2] == b"cover 1"
        status, _, body = _through_npm(page, "/api/music/get", {"id": "1"}, cookie=token, X_Nova="page")
        assert status == 200 and json.loads(body)["success"]
    finally:
        page.stop()


# The helper: the Jobs page, its three routes, and the Helper section's settings

HELPER_URL = "http://helper-host.example.test:8780"
HELPER_SECRET = "made-up-helper-key-0123456789"
JOB_ID = "a1" * 16
OTHER_JOB_ID = "b2" * 16
NO_HELPER_JOB = "c3" * 16


def _midnight():
    """Local midnight, as the Jobs page's "today" starts."""
    return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class HelperReply:
    """An answer as requests gives it, to the length Helper reads."""

    def __init__(self, status, body):
        self.status_code, self.headers, self.raw = status, {}, self
        self._left = json.dumps(body).encode() if body is not None else b""

    def read1(self, size, decode_content=True):
        piece, self._left = self._left[:size], self._left[size:]
        return piece

    def close(self):
        pass


class HelperAnswers:
    """Stands in for requests.request as the helper answers it, keeping what it was asked."""

    def __init__(self):
        self.jobs = {}
        self.steps = {}
        self.down = False
        self.asked = []
        self.spent = (0, 0)       # What the helper says it has spent today and this month, in dollars

    def add(self, id, asked_at, status="done", cost=0.0, **more):
        self.jobs[id] = {"id": id, "job": f"Look at thing {id[:2]}", "about": "the thing", "from": "somewhere",
                         "status": status, "asked_at": asked_at, "started_at": asked_at + 1,
                         "finished_at": None if status in ("queued", "running") else asked_at + 60,
                         "cost_usd": cost, "say": "It is fine.", **more}

    def __call__(self, method, url, headers=None, json=None, timeout=None, allow_redirects=True, stream=False):
        path = url.split(HELPER_URL, 1)[1]
        self.asked.append((method, path))
        if self.down:
            raise requests.ConnectionError(f"HTTPConnectionPool(host='helper-host.example.test', port=8780): "
                                           f"Max retries exceeded with url: {path}")
        if path == "/v1/about":
            return HelperReply(200, {"version": "1", "may": ["look"], "can": "look", "spent_today_usd": self.spent[0],
                                     "spent_month_usd": self.spent[1]})
        if path.startswith("/v1/jobs?"):
            return HelperReply(200, {"jobs": sorted(self.jobs.values(), key=lambda job: -job["asked_at"])})
        id = path.split("/")[3] if path.count("/") >= 3 else ""
        if id not in self.jobs:
            return HelperReply(404, {"error": "no such job"})
        if path.endswith("/stop"):
            self.jobs[id]["status"] = "stopped"
            return HelperReply(200, self.jobs[id])
        return HelperReply(200, {**self.jobs[id], "full": self.jobs[id].get("full", f"Everything about {id[:2]}"),
                                 "steps": self.steps.get(id, [])})


@pytest.fixture
def helping(files, monkeypatch, tmp_path):
    """A page over a real Helper talking to HelperAnswers, with pounds at half a dollar."""
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    monkeypatch.setenv("HELPER_KEY", HELPER_SECRET)
    answers = HelperAnswers()
    helper = Helper(lambda: {"url": HELPER_URL, "job_limit": 1, "day_limit": 5}, lambda: os.getenv("HELPER_KEY"),
                    lambda *said: None, str(tmp_path / "helper_jobs.json"), ask=answers)
    page, _ = _running(files, "usage:\n  pounds_per_dollar: 0.5\n", helper=helper)
    page.answers = answers
    page.start()
    yield page
    helper.close()
    page.stop()


def _json(answer):
    return answer[0], json.loads(answer[2])


def test_the_jobs_list_is_newest_first_in_pounds(helping):
    midnight = _midnight()
    helping.answers.add(JOB_ID, midnight + 120, cost=0.4)
    helping.answers.add(OTHER_JOB_ID, midnight - 3600, status="limit", cost=1.0)
    status, found = _json(_ask(helping, "/api/jobs"))
    assert status == 200 and found["set_up"] is True and found["reachable"] is True
    assert [job["id"] for job in found["jobs"]] == [JOB_ID, OTHER_JOB_ID]
    first = found["jobs"][0]
    assert (first["about"], first["status"], first["cost_pounds"], first["say"]) == ("the thing", "done", 0.2, "It is fine.")
    # Asked for nothing but the list: what was spent isn't worked out here, nor looked up with each ask.
    assert "spent_today" not in found and "spent_week" not in found and "spent_month" not in found


def test_what_was_spent_is_the_helpers_own_figure_in_pounds_and_only_asked_for_when_wanted(helping):
    helping.answers.add(JOB_ID, _midnight() + 120, cost=0.4)
    helping.answers.spent = (0.38, 2.06)
    status, found = _json(_ask(helping, "/api/jobs?spent=1"))
    # The pounds one dollar is here are 0.5: today's figure is the helper's, not the sum of the jobs shown.
    assert status == 200 and (found["spent_today"], found["spent_month"]) == (0.19, 1.03)
    assert found["jobs"][0]["cost_pounds"] == 0.2
    assert ("GET", "/v1/about") in helping.answers.asked


def test_a_helper_with_no_figure_for_what_was_spent_gives_none_and_the_list_still_comes(helping):
    helping.answers.add(JOB_ID, _midnight() + 120, cost=0.4)
    helping.answers.spent = (None, "x")
    status, found = _json(_ask(helping, "/api/jobs?spent=1"))
    assert status == 200 and found["spent_today"] is None and found["spent_month"] is None
    assert [job["id"] for job in found["jobs"]] == [JOB_ID]


def test_the_jobs_list_says_which_when_it_isnt_there(helping):
    helping.answers.down = True
    assert _json(_ask(helping, "/api/jobs")) == (200, {"set_up": True, "reachable": False, "jobs": []})
    assert _json(_ask(helping, "/api/jobs?spent=1")) == (200, {"set_up": True, "reachable": False, "jobs": [],
                                                               "spent_today": None, "spent_month": None})
    helping.brain.helper._settings = lambda: {"url": ""}
    assert _json(_ask(helping, "/api/jobs"))[1]["set_up"] is False
    # A brain with no helper at all, as an older one.
    helping.brain.helper = None
    assert _json(_ask(helping, "/api/jobs?spent=1"))[1] == {"set_up": False, "reachable": False, "jobs": [],
                                                            "spent_today": None, "spent_month": None}


def test_the_jobs_pages_answers_hold_neither_the_key_nor_the_address_even_when_the_helper_is_gone(helping, caplog):
    # What requests says of a failure has the address in it.
    helping.answers.add(JOB_ID, _midnight() + 5)
    helping.answers.down = True
    with caplog.at_level(logging.DEBUG):
        seen = [_ask(helping, "/api/jobs")[2], _ask(helping, f"/api/jobs/job?id={JOB_ID}")[2],
                _ask(helping, "/api/jobs/stop", {"id": JOB_ID}, X_Nova="page")[2]]
    helping.answers.down = False
    seen += [_ask(helping, "/api/jobs")[2], _ask(helping, f"/api/jobs/job?id={JOB_ID}")[2]]
    assert len(seen) == 5
    for body in seen:
        assert b"helper-host" not in body and b"8780" not in body and HELPER_SECRET.encode() not in body
    assert "helper-host" not in caplog.text and HELPER_SECRET not in caplog.text


def test_one_job_has_its_answer_and_every_step_and_nothing_the_helper_didnt_name(helping):
    helping.answers.add(JOB_ID, _midnight() + 5, cost=0.02, secret_field="x" * 10)
    helping.answers.steps[JOB_ID] = [
        {"at": _midnight() + 6, "what": "Read the log", "source": "files", "ok": True, "output": "line one\nline two"},
        {"at": _midnight() + 7, "what": "Ask the box", "source": "ssh", "ok": False, "output": "no answer"}]
    status, found = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))
    assert status == 200 and found["full"] == f"Everything about {JOB_ID[:2]}"
    assert [step["what"] for step in found["steps"]] == ["Read the log", "Ask the box"]
    assert found["steps"][1]["ok"] is False and found["steps"][0]["output"] == "line one\nline two"
    assert found["cost_pounds"] == 0.01
    assert "secret_field" not in found and "from" not in found
    assert found["steps_total"] == 2 and found["full_cut"] is False and found["steps"][0]["cut"] is False


def test_a_step_says_whether_its_still_going_only_where_the_helper_did(helping):
    helping.answers.add(JOB_ID, _midnight() + 5)
    helping.answers.steps[JOB_ID] = [
        {"at": _midnight() + 6, "what": "Wrote the change", "source": "workshop", "ok": True, "output": "", "going": False},
        {"at": _midnight() + 7, "what": "Running the tests", "source": "workshop", "ok": True, "output": "", "going": True},
        {"at": _midnight() + 8, "what": "Read the log", "source": "files", "ok": True, "output": ""},
        {"at": _midnight() + 9, "what": "Ask the box", "source": "ssh", "ok": True, "output": "", "going": "yes"}]
    steps = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))[1]["steps"]
    # A helper from before this names none, and the page then goes by the job's own state.
    assert [step.get("going") for step in steps] == [False, True, None, None]
    assert "going" not in steps[2] and "going" not in steps[3]


def test_a_look_on_websites_has_the_names_of_its_pictures(helping):
    helping.answers.add(JOB_ID, _midnight() + 5, pictures=["answer.png"])
    helping.answers.steps[JOB_ID] = [{"at": _midnight() + 6, "what": 'Clicked "Sometown"', "source": "web", "ok": True,
                                      "output": "Page 1 of 2"}]
    found = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))[1]
    assert found["pictures"] == ["answer.png"]
    assert (found["steps"][0]["what"], found["steps"][0]["source"]) == ('Clicked "Sometown"', "web")
    # The list draws none, and so names none.
    assert "pictures" not in _json(_ask(helping, "/api/jobs"))[1]["jobs"][0]


@pytest.mark.parametrize("sent, passed_on", [
    (["../x.png", "a.svg", "A.png", "x/y.png", "", None, 7, ["a.png"], "answer.png", "answer.png/.."], ["answer.png"]),
    ([f"n{number}.png" for number in range(20)], [f"n{number}.png" for number in range(10)]),
    ([], None), (["a.svg"], None), ("answer.png", None), ({"answer.png": 1}, None), (None, None)])
def test_what_is_no_name_of_a_picture_is_left_out_and_a_look_without_one_is_as_it_always_was(helping, sent, passed_on):
    helping.answers.add(JOB_ID, _midnight() + 5)
    before = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))
    assert before[0] == 200 and "pictures" not in before[1]
    helping.answers.jobs[JOB_ID]["pictures"] = sent
    after = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))
    assert after == (200, {**before[1], **({"pictures": passed_on} if passed_on else {})})


def test_text_which_was_cut_and_steps_which_were_left_out_are_said_to_be(helping):
    helping.answers.add(JOB_ID, _midnight() + 5)
    helping.answers.jobs[JOB_ID]["full"] = "y" * 30_000
    helping.answers.steps[JOB_ID] = [{"at": _midnight() + 6, "what": "Read", "source": "files", "ok": True,
                                      "output": "z" * 25_000}] + [
        {"at": _midnight() + 7, "what": f"Step {number}", "source": "files", "ok": True, "output": "short"}
        for number in range(339)]
    status, found = _json(_ask(helping, f"/api/jobs/job?id={JOB_ID}"))
    assert status == 200 and len(found["steps"]) == 200 and found["steps_total"] == 340
    assert len(found["steps"][0]["output"]) == 20_000 and found["steps"][0]["cut"] is True
    assert found["steps"][1]["cut"] is False and found["full_cut"] is True and len(found["full"]) == 20_000


def test_a_job_the_helper_hasnt_or_a_bad_id_is_not_found(helping):
    for id in (NO_HELPER_JOB, "short", "../x", "A" * 32, ""):
        status, found = _json(_ask(helping, f"/api/jobs/job?id={id}"))
        assert (status, found["success"]) == (404, False), id
    assert _ask(helping, "/api/jobs/job")[0] == 404


def test_the_log_says_a_job_was_told_to_stop_only_when_it_was(helping, caplog):
    helping.answers.add(JOB_ID, _midnight() + 5, status="running")
    with caplog.at_level(logging.INFO):
        for refused in ({"success": False, "message": "That one's just finished."}, RuntimeError("boom")):
            def stop_job(id, refused=refused):
                if isinstance(refused, Exception):
                    raise refused
                return refused
            helping.brain.helper.stop_job = stop_job
            assert _json(_ask(helping, "/api/jobs/stop", {"id": JOB_ID}, X_Nova="page"))[1]["success"] is False
            assert "to stop" not in caplog.text
        del helping.brain.helper.stop_job
        assert _json(_ask(helping, "/api/jobs/stop", {"id": JOB_ID}, X_Nova="page"))[1]["success"] is True
        assert "told one of the helper's jobs to stop" in caplog.text


def test_a_stop_the_helper_hasnt_carried_out_yet_is_no_failure_and_isnt_logged_as_done(helping, caplog, monkeypatch):
    # Nova goes on sending it, and the page says "Stopping..." until the job has ended.
    helping.answers.add(JOB_ID, _midnight() + 5, status="running")
    monkeypatch.setattr(helping.brain.helper, "_ask", lambda *asked, **more: HelperReply(503, {"error": "busy inside"}))
    with caplog.at_level(logging.INFO):
        status, told = _json(_ask(helping, "/api/jobs/stop", {"id": JOB_ID}, X_Nova="page"))
    assert (status, told["success"]) == (200, True) and "busy inside" not in str(told)
    assert "told one of the helper's jobs to stop" in caplog.text and "stopped" not in caplog.text


def test_stopping_a_job_goes_through_the_helper_and_asks_nothing(helping):
    helping.answers.add(JOB_ID, _midnight() + 5, status="running")
    assert _json(_ask(helping, "/api/jobs/stop", {"id": JOB_ID}, X_Nova="page")) == (
        200, {"success": True, "message": "Stopped."})
    assert ("POST", f"/v1/jobs/{JOB_ID}/stop") in helping.answers.asked
    assert _json(_ask(helping, "/api/jobs/stop", {"id": "nope"}, X_Nova="page"))[1]["success"] is False
    # Only the page itself may stop one.
    assert _ask(helping, "/api/jobs/stop", {"id": JOB_ID})[0] == 403


def test_the_jobs_page_and_its_routes_are_for_the_same_logins_as_the_plans(npm, files, monkeypatch, tmp_path):
    answers = HelperAnswers()
    answers.add(JOB_ID, _midnight() + 5, status="running")
    monkeypatch.setenv("HELPER_KEY", HELPER_SECRET)
    npm.brain.helper = Helper(lambda: {"url": HELPER_URL}, lambda: os.getenv("HELPER_KEY"), lambda *said: None,
                              str(tmp_path / "helper_jobs.json"), ask=answers)
    try:
        for path in ("/jobs", "/jobs.js", "/jobs.css", "/note.js", "/note.css", "/pounds.js", "/Outfit.woff2"):
            assert _through_npm(npm, path)[0] == 200, path
        for path, body in (("/api/jobs", None), (f"/api/jobs/job?id={JOB_ID}", None),
                           ("/api/jobs/stop", {"id": JOB_ID})):
            status, _, said = _through_npm(npm, path, body, X_Nova="page")
            assert (status, json.loads(said)) == (401, {"success": False, "message": "Log in first."}), path
        assert ("POST", f"/v1/jobs/{JOB_ID}/stop") not in answers.asked
        _, token = _log_in(npm)
        assert len(json.loads(_through_npm(npm, "/api/jobs", cookie=token)[2])["jobs"]) == 1
        assert _through_npm(npm, f"/api/jobs/job?id={JOB_ID}", cookie=token)[0] == 200
        assert json.loads(_through_npm(npm, "/api/jobs/stop", {"id": JOB_ID}, cookie=token, X_Nova="page")[2])["success"]
        # At the Tailscale address, a login which isn't let in gets nothing either.
        for path, body in (("/api/jobs", None), ("/api/jobs/stop", {"id": JOB_ID})):
            assert _ask(npm, path, body, login="someone@else.com", X_Nova="page")[0] == 403
        assert _ask(npm, "/jobs", login="someone@else.com")[0] == 403
    finally:
        npm.brain.helper.close()


def test_the_jobs_files_are_served_with_the_pages_safety_and_no_markup_from_the_helper(helping):
    status, headers, page = _ask(helping, "/jobs")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    for name, value in page_module.SAFETY_HEADERS.items():
        assert headers[name] == value
    assert re.findall(rb"<script[^>]*>", page) == [b'<script src="pounds.js" defer>', b'<script src="note.js" defer>',
                                                   b'<script src="jobs.js" defer>']
    assert b'href="note.css"' in page and b'href="jobs.css"' in page and b"<style" not in page and b" style=" not in page and b"http" not in page
    script = _ask(helping, "/jobs.js")
    assert script[0] == 200 and script[1]["Content-Type"] == "text/javascript; charset=utf-8"
    assert b"innerHTML" not in script[2] and b'"/api/jobs' in script[2]
    style = _ask(helping, "/jobs.css")
    assert style[0] == 200 and b"url(" not in style[2].replace(b'url("Outfit.woff2")', b"") and b"data:" not in style[2]
    for path in ("/note.css", "/pounds.js"):
        found = _ask(helping, path)
        assert found[0] == 200 and found[1]["Content-Type"] == page_module.FILES[path][1], path
    assert not any(name.startswith("jobs") for name in page_module.PAGE_FILES)
    # The settings page's own script needs the money function, so a change to it is a change to the page.
    assert "pounds.js" in page_module.PAGE_FILES


# What a helper which makes changes adds to the Jobs page: its questions and cards, and what he says to them

PICTURE = b"\x89PNG\r\n\x1a\n" + b"made up"
CHANGES_ONLY_TAILNET = ("What your helper changes is answered, stopped and put back only at the page's "
                        "Tailscale address.")
SAID_OF_A_CHANGE = [("/api/jobs/answer", {"n": 3, "answer": "This"}),
                    ("/api/jobs/again", {"n": 3, "why": "Too bright"}), ("/api/jobs/drop", {"n": 3}),
                    ("/api/jobs/take-over", {}), ("/api/jobs/put-back", {})]
A_CARD = {"kind": "card", "n": 3, "project": "Clock", "was": "Dark at six.", "now": "Dark at ten.",
          "tests": "All passed.", "also": ["A smaller font"], "flags": ["rules", "approvals"],
          "link": "https://door.example.test/p/1", "pictures": ["before.png", "after-2.png"]}


def _changer(monkeypatch, tmp_path):
    """A stand-in helper which makes changes, and Nova's end of it."""
    monkeypatch.setenv("HELPER_KEY", HELPER_SECRET)
    changer = Changer(SimpleNamespace(at=time.time()))
    helper = Helper(lambda: {"url": HELPER_URL}, lambda: os.getenv("HELPER_KEY"), lambda *said: None,
                    str(tmp_path / "helper_jobs.json"), ask=changer)
    return changer, helper


def _add_change(changer, id, needs=None, **more):
    """A change at the stand-in: one which waits for something if that's given, else one being built."""
    changer.jobs[id] = {"id": id, "job": "the clock goes dark at six", "about": "the clock's light", "from": "kitchen",
                        "status": "waiting" if needs else "running", "stage": "building", "needs": needs,
                        "update": False, "asked_at": 1_800_000_000, "started_at": 1_800_000_001,
                        "finished_at": None, "cost_usd": 0.5,
                        "say": None, "full": None, "items": None, "plan": None, "diff": None, "steps": [], **more}


@pytest.fixture
def changing(files, monkeypatch, tmp_path):
    """A page over a real Helper talking to one which makes changes, with pounds at half a dollar."""
    monkeypatch.setattr(page_module, "STOP_CHECK", 0.02)
    changer, helper = _changer(monkeypatch, tmp_path)
    page, _ = _running(files, "usage:\n  pounds_per_dollar: 0.5\n", helper=helper)
    page.answers = changer
    page.start()
    yield page
    helper.close()
    page.stop()


def _say(page, path, **body):
    status, said = _json(_ask(page, path, {"id": JOB_ID, **body}, X_Nova="page"))
    assert status == 200
    return said


def test_only_the_fields_the_page_draws_are_passed_on(changing):
    _add_change(changing.answers, JOB_ID, {**A_CARD, "secret_field": "x"}, secret_field="x", plan="1. Look",
                diff="-a\n+b")
    row = {"id": JOB_ID, "job": "the clock goes dark at six", "about": "the clock's light", "status": "waiting",
           "asked_at": 1_800_000_000, "started_at": 1_800_000_001, "finished_at": None, "cost_pounds": 0.25, "say": "",
           "change": True, "stage": "building", "needs": {"kind": "card", "n": 3}, "ready_at": None}
    assert _json(_ask(changing, "/api/jobs"))[1]["jobs"] == [row]
    status, found = _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))
    assert status == 200 and found == {
        **row, "needs": {**A_CARD, "also_more": 0}, "acts": True, "stopping": False, "can_put_back": False,
        "full": "", "full_cut": False,
        "plan": "1. Look", "plan_cut": False, "diff": "-a\n+b", "diff_cut": False, "steps": [], "steps_total": 0}


def test_the_pictures_of_a_change_are_its_cards_alone(changing):
    _add_change(changing.answers, JOB_ID, A_CARD, pictures=["answer.png"])
    found = _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]
    assert "pictures" not in found and found["needs"]["pictures"] == A_CARD["pictures"]


@pytest.mark.parametrize("sent,passed_on", [(1_800_000_600.5, 1_800_000_600.5), (None, None), ("soon", None), (True, None)])
def test_when_a_change_is_likely_to_be_ready_is_passed_on_if_its_a_time(changing, sent, passed_on):
    _add_change(changing.answers, JOB_ID, None, ready_at=sent)
    assert _json(_ask(changing, "/api/jobs"))[1]["jobs"][0]["ready_at"] == passed_on
    assert _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["ready_at"] == passed_on


def test_a_question_and_a_limit_are_passed_on_field_by_field(changing):
    _add_change(changing.answers, JOB_ID, {"kind": "question", "n": 1, "text": "Which?",
                                           "options": ["This", 7, " ", "That"], "x": 1})
    _add_change(changing.answers, OTHER_JOB_ID, {"kind": "limit", "n": 2, "until": 1_800_003_600, "x": 1})
    rows = {job["id"]: job["needs"] for job in _json(_ask(changing, "/api/jobs"))[1]["jobs"]}
    limit = {"kind": "limit", "n": 2, "until": 1_800_003_600}
    assert rows == {JOB_ID: {"kind": "question", "n": 1}, OTHER_JOB_ID: limit}
    assert _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["needs"] == {
        "kind": "question", "n": 1, "text": "Which?", "options": ["This", "That"]}
    assert _json(_ask(changing, f"/api/jobs/job?id={OTHER_JOB_ID}"))[1]["needs"] == limit


def test_whatever_a_change_holds_each_part_is_cut_to_its_size_or_left_out(changing):
    _add_change(changing.answers, JOB_ID, {
        "kind": "card", "n": 1, "project": "p" * 300, "was": "w" * 3000, "now": 7, "tests": ["x"],
        "also": [None, "", *["a" * 300] * 60], "flags": ["rules", "<b>", 7, "rules", "new"], "link": 7,
        "pictures": ["../x.png", "a.svg", "A.png", "ok.png", None, *[f"n{number}.png" for number in range(20)]]},
        plan="p" * 30_000, diff="d" * 200_000, stage="<b>", steps="x")
    found = _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]
    needs = found["needs"]
    # What was cut shows that it was.
    assert (len(needs["project"]), needs["project"][-4:]) == (200, "p...")
    assert (len(needs["was"]), needs["was"][-4:]) == (2000, "w...")
    assert (needs["now"], needs["tests"], needs["link"], found["stage"]) == ("", "", "", "")
    assert (len(needs["also"]), {len(line) for line in needs["also"]}, needs["also_more"]) == (50, {200}, 10)
    # One the page has no words for still says to take care.
    assert needs["flags"] == ["rules", "other"]
    assert needs["pictures"] == ["ok.png", *[f"n{number}.png" for number in range(9)]]
    assert (len(found["plan"]), found["plan_cut"]) == (20_000, True)
    assert (len(found["diff"]), found["diff_cut"]) == (100_000, True)


@pytest.mark.parametrize("needs", [None, 7, {}, {"kind": "card"}, {"kind": "card", "n": 0}, {"kind": "card", "n": True},
                                   {"kind": "other", "n": 1}, {"kind": ["card"], "n": 1}])
def test_a_change_which_waits_for_nothing_the_page_knows_says_so(changing, needs):
    _add_change(changing.answers, JOB_ID, needs, status="waiting")
    for path in ("/api/jobs", f"/api/jobs/job?id={JOB_ID}"):
        status, found = _json(_ask(changing, path))
        found = found["jobs"][0] if "jobs" in found else found
        assert (status, found["status"], found["change"], found["needs"]) == (200, "waiting", True, None)


GOOD_LINKS = ["https://door.example.test", "https://door.example.test/", "https://door.example.test/p/0a1b?go=1#x",
              "https://Door.Example.test:8443/p", "https://door/x", "https://192.0.2.7:8443/x"]


@pytest.mark.parametrize("link", [
    "http://door.example.test/p/1", "HTTP://door.example.test", "//door.example.test/p/1", "/p/1", "", " ", None, 7,
    "javascript:alert(1)//https://door.example.test", "data:text/html,x", "https:door.example.test", "https:///p/1",
    "https://", "https://?x", "https://user@door.example.test/", "https://user:pw@door.example.test/",
    "https://door.example.test@elsewhere.test/", "https://door.example.test\\@elsewhere.test/",
    "https://door.example.test/a b", " https://door.example.test/", "https://door.example.test/\n",
    "https://door.example.test\n", "https://d\u043e\u043er.example.test/", "https://door.example.test/\u202e",
    "https://door.example.test:/", "https://door.example.test:x/", "https://door.example.test:0/", "https://1/",
    "https://0x7f.1/", "https://010.0.0.1/", "https://192.0.2.777/", "https://-door.example.test/",
    "https://door..example.test/", "https://.door.example.test/", "https://[::1]/", "https://door.example.test/<b>",
    'https://door.example.test/"x', "https://door.example.test/" + "x" * 600])
def test_a_link_which_is_not_https_is_not_shown(changing, link):
    _add_change(changing.answers, JOB_ID, {**A_CARD, "link": link})
    assert _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["needs"]["link"] == ""


@pytest.mark.parametrize("link", GOOD_LINKS)
def test_a_plain_https_link_is_passed_on_as_it_is(changing, link):
    _add_change(changing.answers, JOB_ID, {**A_CARD, "link": link})
    assert _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["needs"]["link"] == link


def test_with_a_helper_which_only_looks_the_page_is_sent_what_it_always_was(helping):
    helping.answers.add(JOB_ID, _midnight() + 5)
    # Whatever such a helper puts in a look, it isn't a change.
    helping.answers.add(OTHER_JOB_ID, _midnight() + 4, status="waiting", needs=A_CARD, plan="x", diff="x")
    look = {"id", "job", "about", "status", "asked_at", "started_at", "finished_at", "cost_pounds", "say"}
    status, found = _json(_ask(helping, "/api/jobs"))
    assert set(found) == {"set_up", "reachable", "jobs"}
    assert [(set(job), job["status"]) for job in found["jobs"]] == [(look, "done"), (look, "unknown")]
    for id in (JOB_ID, OTHER_JOB_ID):
        found = _json(_ask(helping, f"/api/jobs/job?id={id}"))[1]
        assert set(found) == look | {"full", "full_cut", "steps", "steps_total"}
    asked = {path.split("?")[0] for _, path in helping.answers.asked}
    assert asked <= {"/v1/about", "/v1/jobs", f"/v1/jobs/{JOB_ID}", f"/v1/jobs/{OTHER_JOB_ID}"}


def test_what_he_says_of_a_change_goes_through_the_helper_and_a_word_comes_back(changing):
    changer = changing.answers
    _add_change(changer, JOB_ID)
    changer.needs(JOB_ID, "question", 3)
    assert _say(changing, "/api/jobs/answer", n=3, answer=" This ") == {"success": True, "came": "done"}
    changer.needs(JOB_ID, "card", 4)
    assert _say(changing, "/api/jobs/again", n=4, why="It's too bright") == {"success": True, "came": "done"}
    sent = [(call["path"].rsplit("/", 1)[1], call["json"]) for call in changer.calls if call["method"] == "POST"]
    assert sent == [("answer", {"n": 3, "answer": "This"}), ("again", {"n": 4, "why": "It's too bright"})]
    changer.needs(JOB_ID, "card", 5)
    # A yes to the card before it drops nothing.
    assert _say(changing, "/api/jobs/drop", n=4) == {"success": False, "came": "answered"}
    assert changer.jobs[JOB_ID]["status"] == "waiting"
    assert _say(changing, "/api/jobs/drop", n=5) == {"success": True, "came": "done"}
    assert changer.jobs[JOB_ID]["status"] == "stopped"


def test_a_second_tap_says_it_was_answered(changing):
    changer = changing.answers
    _add_change(changer, JOB_ID)
    changer.needs(JOB_ID, "question", 3)
    assert _say(changing, "/api/jobs/answer", n=3, answer="This")["came"] == "done"
    assert _say(changing, "/api/jobs/answer", n=3, answer="This") == {"success": False, "came": "answered"}
    changer.needs(JOB_ID, "card", 4)
    assert _say(changing, "/api/jobs/drop", n=4)["came"] == "done"
    assert _say(changing, "/api/jobs/drop", n=4) == {"success": False, "came": "answered"}


def test_taking_one_over_gives_the_line_and_gives_it_again(changing):
    _add_change(changing.answers, JOB_ID)
    for _ in range(2):
        assert _say(changing, "/api/jobs/take-over") == {"success": True, "came": "done", "line": "Carry on job 7."}


def test_putting_one_back_says_which_job_does_it(changing):
    changer = changing.answers
    _add_change(changer, JOB_ID, status="done", stage="")
    said = _say(changing, "/api/jobs/put-back")
    assert said == {"success": True, "came": "done", "new": changer.jobs[JOB_ID]["back"]}
    changer.ends(said["new"])
    assert _say(changing, "/api/jobs/put-back") == {"success": False, "came": "nothing_live"}


@pytest.mark.parametrize("ended", ["done", "failed"])
def test_the_page_is_told_whether_a_change_can_be_put_back(changing, ended):
    changer = changing.answers
    _add_change(changer, JOB_ID)

    def can():
        return _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["can_put_back"]

    assert can() is False
    # One which went wrong has something to put back only if some of it is still in place.
    changer.ends(JOB_ID, "failed")
    assert can() is False and _say(changing, "/api/jobs/put-back")["came"] == "nothing_live"
    changer.ends(JOB_ID, ended, left=ended == "failed")
    assert can() is True
    first = _say(changing, "/api/jobs/put-back")["new"]
    assert can() is False
    # It can be again once that was dropped, and not once it's done. Nor can the job which put it back.
    changer.needs(first, "card", 1)
    assert _say(changing, "/api/jobs/drop", id=first, n=1)["success"] and can() is True
    second = _say(changing, "/api/jobs/put-back")["new"]
    changer.ends(second)
    assert second != first and can() is False
    assert _json(_ask(changing, f"/api/jobs/job?id={second}"))[1]["can_put_back"] is False


def test_a_change_with_something_newer_in_place_can_be_put_back_once_that_has_been(changing):
    changer = changing.answers
    for id in (JOB_ID, OTHER_JOB_ID):
        _add_change(changer, id, status="done", stage="")

    def can():
        return [_json(_ask(changing, f"/api/jobs/job?id={id}"))[1]["can_put_back"] for id in (JOB_ID, OTHER_JOB_ID)]

    assert can() == [False, True]
    assert _say(changing, "/api/jobs/put-back") == {"success": False, "came": "nothing_live"}
    changer.ends(_say(changing, "/api/jobs/put-back", id=OTHER_JOB_ID)["new"])
    assert can() == [True, False] and _say(changing, "/api/jobs/put-back")["came"] == "done"


@pytest.mark.parametrize("says", [None, 1, "yes", [True]])
def test_a_helper_which_doesnt_say_that_a_change_can_be_put_back_has_no_button_for_it(changing, says):
    changer = changing.answers
    _add_change(changer, JOB_ID, status="done", stage="")
    more = {} if says is None else {"can_put_back": says}
    changer.get_for[JOB_ID] = HelperAnswer(200, {**changer.jobs[JOB_ID], **more})
    assert _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["can_put_back"] is False


def test_what_cant_be_said_of_a_change_comes_back_as_a_word_too(changing):
    changer = changing.answers
    _add_change(changer, JOB_ID, A_CARD)
    assert _say(changing, "/api/jobs/again", n=3, why=" ")["came"] == "refused"
    assert _say(changing, "/api/jobs/again", n="3", why="x")["came"] == "refused"
    assert _say(changing, "/api/jobs/drop", id="../x", n=3)["came"] == "no_such_job"
    assert _say(changing, "/api/jobs/drop", n=None)["came"] == "refused"
    # With a part missing nothing is sent.
    for path, body in (("/api/jobs/answer", {"n": 3}), ("/api/jobs/drop", {})):
        assert _json(_ask(changing, path, {"id": JOB_ID, **body}, X_Nova="page"))[1] == {
            "success": False, "message": "That didn't make sense."}
    assert not [call for call in changer.calls if call["method"] == "POST"]
    changer.down = True
    assert _say(changing, "/api/jobs/drop", n=3)["came"] == "unreachable"
    helper, changing.brain.helper = changing.brain.helper, None
    assert _say(changing, "/api/jobs/drop", n=3) == {"success": False, "came": "unreachable"}
    changing.brain.helper = helper
    helper.drop = lambda id, n: 1 / 0
    assert _say(changing, "/api/jobs/drop", n=3) == {"success": False, "came": "no_answer"}


def test_the_page_is_told_whether_a_change_is_being_stopped(changing):
    changer, helper = changing.answers, changing.brain.helper
    helper._watch_soon = lambda: None
    _add_change(changer, JOB_ID)

    def stopping():
        return _json(_ask(changing, f"/api/jobs/job?id={JOB_ID}"))[1]["stopping"]

    assert stopping() is False
    changer.stop_for[JOB_ID] = 503
    assert _say(changing, "/api/jobs/stop")["success"] and stopping() is True
    # The stop gets there as the job is read, and what was read is from just before: it isn't said to go on.
    changer.in_get = lambda id: helper._jobs.clear()
    assert stopping() is True
    changer.in_get = None
    assert _say(changing, "/api/jobs/stop")["success"] and stopping() is True
    # It went live first, so no stop reaches it, and the next try hears so.
    del changer.stop_for[JOB_ID]
    changer.goes_on(JOB_ID, "going_live")
    helper._jobs[0].due = 0
    helper._look()
    assert stopping() is False


def test_only_the_page_itself_may_say_something_of_a_change(changing):
    _add_change(changing.answers, JOB_ID, A_CARD)
    for path, body in SAID_OF_A_CHANGE:
        assert _ask(changing, path, {"id": JOB_ID, **body})[0] == 403, path
        assert _ask(changing, path, {"id": JOB_ID, **body}, login="someone@else.com", X_Nova="page")[0] == 403, path
    assert not [call for call in changing.answers.calls if call["method"] == "POST"]


def test_the_log_says_what_he_did_and_none_of_the_jobs_words(changing, caplog):
    changer = changing.answers
    _add_change(changer, JOB_ID)
    with caplog.at_level(logging.DEBUG):
        changer.needs(JOB_ID, "question", 3)
        _say(changing, "/api/jobs/answer", n=3, answer="A private answer")
        changer.needs(JOB_ID, "card", 4)
        _say(changing, "/api/jobs/again", n=4, why="A private reason")
        _say(changing, "/api/jobs/take-over")
        _ask(changing, f"/api/jobs/{JOB_ID}/pictures/private.png")
    assert "answered one of the helper's questions" in caplog.text
    assert "had one of the helper's changes built again" in caplog.text
    assert "had the line to carry on one of the helper's jobs with Claude" in caplog.text
    for word in ("private", "clock", "Dark", "door.example", HELPER_SECRET, "helper-host", "Carry on job"):
        assert word not in caplog.text, word


def test_a_picture_is_served_as_a_png_and_nothing_else(changing):
    changer = changing.answers
    _add_change(changer, JOB_ID, A_CARD)
    changer.get_for[JOB_ID] = HelperAnswer(200, raw=PICTURE)
    status, headers, body = _ask(changing, f"/api/jobs/{JOB_ID}/pictures/after-2.png?n=3")
    assert (status, body) == (200, PICTURE)
    for name, value in (("Content-Type", "image/png"), ("X-Content-Type-Options", "nosniff"),
                        ("Cache-Control", "private"), ("Referrer-Policy", "no-referrer")):
        assert headers.get_all(name) == [value], name
    # Opened by itself it runs nothing and loads nothing.
    (policy,) = headers.get_all("Content-Security-Policy")
    assert policy == "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; sandbox"
    asked = [call["path"] for call in changer.calls]
    assert asked == [f"/v1/jobs/{JOB_ID}/pictures/after-2.png"]
    for name in ("../after-2.png", "After.png", "after-2.svg", "after-2.png/", "a%2fb.png", "x" * 41 + ".png",
                 ".png", ""):
        assert _ask(changing, f"/api/jobs/{JOB_ID}/pictures/{name}")[0] == 404, name
    assert _ask(changing, "/api/jobs/short/pictures/after-2.png")[0] == 404
    assert [call["path"] for call in changer.calls] == asked
    # And whatever else the helper sends for it is no picture.
    for other in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<html><script>alert(1)</script>", b"", PICTURE[1:],
                  PICTURE + b"x" * 5 * 1024 * 1024):
        changer.get_for[JOB_ID] = HelperAnswer(200, raw=other)
        status, headers, body = _ask(changing, f"/api/jobs/{JOB_ID}/pictures/after-2.png")
        assert (status, json.loads(body)) == (404, {"success": False, "message": "There's no such picture."})
        assert headers["Content-Type"] == "application/json"
    changing.brain.helper = None
    assert _ask(changing, f"/api/jobs/{JOB_ID}/pictures/after-2.png")[0] == 404


@pytest.fixture
def npm_changing(npm, monkeypatch, tmp_path):
    """The page through NPM, logged in there, over a helper which makes changes; it posts there."""
    npm.answers, npm.brain.helper = _changer(monkeypatch, tmp_path)
    npm.brain.helper.can  # Asks what it can do.
    npm.brain.helper._about_thread.join(5)
    token = npm.logins.make()

    def post(path, **body):
        status, _, said = _through_npm(npm, path, {"id": JOB_ID, **body}, cookie=token, X_Nova="page")
        return status, json.loads(said)

    npm.post = post
    npm.get = lambda path: _through_npm(npm, path, cookie=token)
    yield npm
    npm.brain.helper.close()


def test_what_he_says_of_a_change_is_refused_at_the_public_address_and_looking_isnt(npm_changing):
    page, changer = npm_changing, npm_changing.answers
    _add_change(changer, JOB_ID, A_CARD)
    refused = (403, {"success": False, "message": CHANGES_ONLY_TAILNET})
    for path, body in SAID_OF_A_CHANGE:
        assert page.post(path, **body) == refused, path
        # Before the login is looked at, as approvals are.
        assert _through_npm(page, path, {"id": JOB_ID, **body}, X_Nova="page")[0] == 403, path
    assert page.post("/api/jobs/stop") == refused
    assert not [call for call in changer.calls if call["method"] == "POST"]
    # It's all there to be read, and the page is told that it can't be answered there.
    found = json.loads(page.get(f"/api/jobs/job?id={JOB_ID}")[2])
    assert found["needs"]["now"] == "Dark at ten." and found["acts"] is False
    changer.get_for[JOB_ID] = HelperAnswer(200, raw=PICTURE)
    assert page.get(f"/api/jobs/{JOB_ID}/pictures/before.png")[2] == PICTURE
    # But not without the login.
    assert _through_npm(page, f"/api/jobs/{JOB_ID}/pictures/before.png")[0] == 401
    # At the Tailscale address, all of it is done.
    del changer.get_for[JOB_ID]
    assert _json(_ask(page, f"/api/jobs/job?id={JOB_ID}"))[1]["acts"] is True
    assert _say(page, "/api/jobs/drop", n=3)["came"] == "done"


def test_a_look_is_stopped_at_the_public_address_as_ever_and_a_change_only_if_its_known_not_to_be_one(npm_changing):
    page, changer = npm_changing, npm_changing.answers
    changer.jobs[JOB_ID] = {"id": JOB_ID, "job": "x", "about": "y", "status": "running", "asked_at": 0, "say": None}
    assert page.post("/api/jobs/stop") == (200, {"success": True, "message": "Stopped."})
    # One Nova doesn't follow, and can't ask about.
    changer.jobs[OTHER_JOB_ID] = dict(changer.jobs[JOB_ID], id=OTHER_JOB_ID, status="running")
    changer.get_for[OTHER_JOB_ID] = 500
    assert page.post("/api/jobs/stop", id=OTHER_JOB_ID) == (403, {
        "success": False, "message": "Can't reach your helper right now."})
    assert changer.jobs[OTHER_JOB_ID]["status"] == "running"
    assert page.post("/api/jobs/stop", id="nope") == (200, {
        "success": False, "message": "That isn't one of the helper's jobs."})


def test_a_public_address_let_do_everything_says_all_of_it_of_a_change(npm_changing, files):
    page, changer = npm_changing, npm_changing.answers
    page.running = _running(files)[1]
    page.running.apply({("settings_page", "proxy_everything"): True})
    _add_change(changer, JOB_ID)
    changer.needs(JOB_ID, "question", 3)
    assert json.loads(page.get(f"/api/jobs/job?id={JOB_ID}")[2])["acts"] is True
    assert page.post("/api/jobs/answer", n=3, answer="This") == (200, {"success": True, "came": "done"})
    assert page.post("/api/jobs/stop") == (200, {"success": True, "message": "Stopped."})
    assert _through_npm(page, "/api/jobs/drop", {"id": JOB_ID, "n": 3}, X_Nova="page")[0] == 401


def test_the_helpers_address_is_refused_through_the_proxy_and_its_key_is_a_tile(npm, files):
    token = npm.logins.make()
    status, _, said = _through_npm(npm, "/api/settings", {"changes": {"helper.url": "http://elsewhere.test:8780"}},
                                   cookie=token, X_Nova="page")
    assert (status, json.loads(said)) == (403, {"success": False, "message": SERVER_ADDRESSES_ONLY_TAILNET})
    assert not (files / "config.yaml").exists()
    # Its limits are saved there as any other setting is.
    status, _, said = _through_npm(npm, "/api/settings", {"changes": {"helper.job_limit": 2}}, cookie=token,
                                   X_Nova="page")
    assert status == 200 and json.loads(said)["success"]
    tile = next(key for key in npm.state()["keys"] if key["name"] == "HELPER_KEY")
    assert tile == {"name": "HELPER_KEY", "label": "Your helper's key", "set": False}
    assert [setting["label"] for setting in npm.state()["settings"] if setting["key"].startswith("helper.")] == [
        "The helper's address", "Most one job may cost, in pounds", "Most your helper may spend in a day, in pounds",
        "Who pays for code work", "Most one piece of code work may cost, in pounds",
        "Most all code work may cost in a day, in pounds", "Use websites", "First half of your postcode"]


def test_the_first_half_of_the_postcode_is_kept_in_capitals_and_a_whole_one_is_not_taken(files, caplog):
    page, running = _running(files)
    shown = {setting["key"]: setting for setting in page.state()["settings"]}
    assert (shown["helper.websites"]["value"], shown["helper.outcode"]["value"]) == (True, "")
    assert shown["helper.websites"]["used"] == shown["helper.outcode"]["used"] == NOW
    for whole in ("AB1 2CD", "ab12cd", "1 Example Road"):
        assert page.save_settings({"helper.outcode": whole}, LOGIN) == {"success": False, "message": (
            "First half of your postcode should be the first half of a postcode, such as AB1, or blank.")}
    with caplog.at_level(logging.DEBUG):
        assert page.save_settings({"helper.outcode": " ab1 "}, LOGIN)["message"] == "Saved. It's used straight away."
    assert running.section("helper")["outcode"] == "AB1" and "outcode: AB1\n" in (files / "config.yaml").read_text()
    assert "helper.outcode" in caplog.text and "ab1" not in caplog.text.casefold()
    assert page.save_settings({"helper.outcode": "", "helper.websites": False}, LOGIN)["success"]
    assert (running.section("helper")["outcode"], running.section("helper")["websites"]) == ("", False)


def test_the_helpers_limits_are_in_pounds_and_start_at_80p_and_four(files):
    shown = {setting["key"]: setting["value"] for setting in _page().state()["settings"]}
    assert (shown["helper.job_limit"], shown["helper.day_limit"]) == (0.8, 4)


def test_code_work_is_paid_by_the_plan_until_he_picks_his_key_with_limits_of_three_and_ten_pounds(files):
    shown = {setting["key"]: setting for setting in _page().state()["settings"]}
    assert (shown["helper.code_pays"]["value"], list(shown["helper.code_pays"]["choices"])) == ("plan", ["plan", "key"])
    assert (shown["helper.code_job_limit"]["value"], shown["helper.code_day_limit"]["value"]) == (3, 10)
    page, running = _running(files)
    for wrong in ("", "both", None, True):
        assert not page.save_settings({"helper.code_pays": wrong}, LOGIN)["success"], wrong
    assert page.save_settings({"helper.code_pays": "key", "helper.code_job_limit": 2.5}, LOGIN) == {
        "success": True, "message": "Saved. It's used straight away.", "restart_needed": False}
    assert (running.section("helper")["code_pays"], running.section("helper")["code_job_limit"]) == ("key", 2.5)


def test_choosing_the_key_asks_for_an_ok_and_the_plan_does_not(approving, files):
    chosen = "/api/settings", {"changes": {"helper.code_pays": "key"}}
    before = (files / "config.yaml").read_text()
    assert approving.asked(*chosen, approving.refuse) == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Change 'Who pays for code work' to 'Your Claude key'"
    assert (files / "config.yaml").read_text() == before and approving.running.section("helper")["code_pays"] == "plan"
    assert approving.asked(*chosen, approving.approve_with(approving.phones[0]))[1]["success"]
    assert approving.running.section("helper")["code_pays"] == "key"
    # Nothing to ask of what's in force already, nor of going back to the plan. Then the key asks afresh.
    sent = len(approving.ntfy.sent)
    assert approving.post(*chosen)[1]["success"]
    assert approving.post("/api/settings", {"changes": {"helper.code_pays": "plan"}})[1]["success"]
    assert len(approving.ntfy.sent) == sent
    assert approving.asked(*chosen, approving.refuse) == (200, {"success": False, "message": NEEDS_OK})
    # A choice is read whatever its capitals, so none of those is a way round the question.
    for written in ("Key", " KEY "):
        assert approving.asked("/api/settings", {"changes": {"helper.code_pays": written}}, approving.refuse) == (
            200, {"success": False, "message": NEEDS_OK}), written
    # What isn't a choice is refused without asking.
    sent = len(approving.ntfy.sent)
    assert not approving.post("/api/settings", {"changes": {"helper.code_pays": "somebody"}})[1]["success"]
    assert len(approving.ntfy.sent) == sent


def test_choosing_the_key_is_refused_while_no_way_to_ask_can_be_had(approving, files):
    approving.page.brain.approvals.ways = lambda: []
    said = approving.post("/api/settings", {"changes": {"helper.code_pays": "key"}})
    assert said == (200, {"success": False, "message": page_module.CANT_ASK})
    assert approving.post("/api/settings", {"changes": {"helper.code_pays": "plan"}})[1]["success"]


def test_raising_a_helper_limit_needs_an_approval_and_lowering_one_doesnt(approving, files):
    for key, label, raised in (("job_limit", "Most one job may cost, in pounds", 2),
                               ("day_limit", "Most your helper may spend in a day, in pounds", 10),
                               ("code_job_limit", "Most one piece of code work may cost, in pounds", 3.5),
                               ("code_day_limit", "Most all code work may cost in a day, in pounds", 12)):
        before = (files / "config.yaml").read_text()
        said = approving.asked("/api/settings", {"changes": {f"helper.{key}": raised}}, approving.refuse)
        assert said == (200, {"success": False, "message": NEEDS_OK})
        assert approving.ntfy.sent[-1]["message"] == f"Change '{label}' to {raised}"
        assert (files / "config.yaml").read_text() == before
        said = approving.asked("/api/settings", {"changes": {f"helper.{key}": raised}},
                               approving.approve_with(approving.phones[0]))
        assert said[1]["success"] and approving.running.section("helper")[key] == raised
    # Lowering asks nothing, nor does a raise back to what is no higher than what is in force.
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/settings", {"changes": {"helper.job_limit": 0.5, "helper.day_limit": 3}})[1]["success"]
    assert len(approving.ntfy.sent) == sent


def test_a_helper_limit_lowered_and_then_raised_again_asks_as_the_lower_one_is_in_force_at_once(approving, files):
    label = "Most your helper may spend in a day, in pounds"
    assert approving.post("/api/settings", {"changes": {"helper.day_limit": 3}})[1]["success"]
    assert approving.running.section("helper")["day_limit"] == 3
    # Back up to 4, where it started, is a raise on 3.
    before = (files / "config.yaml").read_text()
    said = approving.asked("/api/settings", {"changes": {"helper.day_limit": 4}}, approving.refuse)
    assert said == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == f"Change '{label}' to 4"
    assert (files / "config.yaml").read_text() == before
    # Staying at 3, or going lower, asks nothing.
    sent = len(approving.ntfy.sent)
    assert approving.post("/api/settings", {"changes": {"helper.day_limit": 3}})[1]["success"]
    assert approving.post("/api/settings", {"changes": {"helper.day_limit": 2.5}})[1]["success"]
    assert len(approving.ntfy.sent) == sent


def test_a_helper_limit_a_file_holds_lower_than_what_runs_asks_nothing_to_raise_to_what_runs(approving, files):
    # Edited by hand to 3 while Nova runs on 4: saving 4 is no raise on what is in force.
    path = files / "config.yaml"
    path.write_text(path.read_text() + "helper:\n  day_limit: 3\n")
    sent = len(approving.ntfy.sent)
    assert approving.running.section("helper")["day_limit"] == 4
    assert approving.post("/api/settings", {"changes": {"helper.day_limit": 4}})[1]["success"]
    assert len(approving.ntfy.sent) == sent


def test_fewer_pounds_to_the_dollar_asks_as_it_raises_both_limits_only_with_a_helper_set_up(approving, files):
    def rate(pounds):
        return "/api/settings", {"changes": {"usage.pounds_per_dollar": pounds}}
    # With no helper there is no limit for it to loosen.
    assert approving.post(*rate(0.75))[1]["success"] and approving.ntfy.sent == []
    approving.page.brain.helper = SimpleNamespace(set_up=True)
    before = (files / "config.yaml").read_text()
    assert approving.asked(*rate(0.5), approving.refuse) == (200, {"success": False, "message": NEEDS_OK})
    assert approving.ntfy.sent[-1]["message"] == "Change 'Pounds per dollar, for what Claude costs' to 0.5"
    assert (files / "config.yaml").read_text() == before
    assert approving.asked(*rate(0.5), approving.approve_with(approving.phones[0]))[1]["success"]
    # More pounds to the dollar makes both limits fewer dollars, so asks nothing.
    sent = len(approving.ntfy.sent)
    assert approving.post(*rate(0.9))[1]["success"] and len(approving.ntfy.sent) == sent


def test_a_helper_limit_outside_its_range_is_refused_with_the_numbers_and_asks_nothing(approving, files):
    sent = len(approving.ntfy.sent)
    said = approving.post("/api/settings", {"changes": {"helper.job_limit": 4}})
    assert said == (200, {"success": False, "message": "Most one job may cost, in pounds should be from 0.2 to 3.5."})
    # Under the lowest a job may be held to, as the first call's worst case is above it.
    said = approving.post("/api/settings", {"changes": {"helper.job_limit": 0.1}})
    assert said == (200, {"success": False, "message": "Most one job may cost, in pounds should be from 0.2 to 3.5."})
    said = approving.post("/api/settings", {"changes": {"helper.day_limit": 25}})
    assert said == (200, {"success": False,
                          "message": "Most your helper may spend in a day, in pounds should be from 0.4 to 14."})
    assert len(approving.ntfy.sent) == sent


def test_the_settings_state_never_asks_the_helper_anything(helping):
    # It is asked at each look at the page: the Jobs look is a request of its own.
    helping.state()
    assert helping.answers.asked == []
