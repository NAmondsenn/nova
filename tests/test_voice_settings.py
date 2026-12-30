"""
Voice Settings Test
Settings changed by saying so - see voice_settings.py and docs/decisions/0056 - through the settings page's own
save, with a stand-in for the brain it tells and for the approvals it asks.
"""

from types import SimpleNamespace

import pytest
import yaml

from tests.fake_approvals import FakeApprovals
from voice_assistant import paths
from voice_assistant.actions import Action, ActionExecutor
from voice_assistant.approvals import NO_WAY
from voice_assistant.config import Config
from voice_assistant.settings_page import EDITABLE, SettingsPage
from voice_assistant.undo import LastChange
from voice_assistant.voice_settings import SPOKEN, VoiceSettings


class World:
    """A settings page over a file of its own, and Nova's voice at the PC."""

    def __init__(self, folder, approvals=None):
        self.file = folder / "config.yaml"
        self.running = Config()
        self.approvals = approvals

        def apply(changes):
            self.running.apply(changes)
            return []

        self.brain = SimpleNamespace(apply_settings=apply, approvals=None, helper=None, update=None,
                                     config=self.running)
        self.page = SettingsPage(["you@example.com"], port=0, running=self.running, brain=self.brain)
        self.settings = VoiceSettings(self.page)
        self.actions = ActionExecutor(satellite="pc", settings=self.settings, approvals=approvals,
                                      last_change=LastChange())

    def change(self, setting, value):
        return self.actions.execute(Action("change_setting", {"setting": setting, "value": value}, from_model=True))

    def undo(self):
        return self.actions.execute(Action("undo_last_change", from_model=True))

    def saved(self):
        return yaml.safe_load(self.file.read_text()) if self.file.exists() else {}

    def now(self, key):
        section, name = key.split(".")
        return self.running.section(section)[name]


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.yaml"))
    monkeypatch.setattr(paths, "SECRETS_FILE", str(tmp_path / ".env"))
    return lambda **parts: World(tmp_path, **parts)


def test_the_snooze_is_changed_by_saying_so_and_the_old_length_is_said_too(make):
    world = make()
    result = world.change("timers.snooze_minutes", "5")
    assert (result.ok, result.say) == (True, "Snooze time has been updated to 5 minutes. It was previously 10.")
    assert world.now("timers.snooze_minutes") == 5 and world.saved() == {"timers": {"snooze_minutes": 5}}
    assert world.change("timers.snooze_minutes", "5").say == "Snooze time is 5 minutes already."


@pytest.mark.parametrize("key, said, value, spoken", [
    ("sounds.chime_enabled", "off", False, "The chime when I'm done has been turned off."),
    ("sounds.chime_enabled", False, False, "The chime when I'm done has been turned off."),
    ("article.enabled", "On", True, "The daily article has been turned on."),
    ("voice.speed", "1.25", 1.25, "My speaking speed has been updated to 1.25. It was previously 1."),
    ("voice.speed", 1.25, 1.25, "My speaking speed has been updated to 1.25. It was previously 1."),
    ("ntfy.quiet_from", "22:00", "22:00", "The start of quiet hours has been updated to 10:00 PM. It was previously 11:00 PM."),
    ("ntfy.quiet_until", "6:30", "06:30", "The end of quiet hours has been updated to 6:30 AM. It was previously 7:00 AM."),
    ("clean_check.weekly_day", "friday", "Friday", "The day of the weekly note has been updated to Friday. It was previously Monday."),
    ("journeys.distance_unit", "KM", "km", "The unit for distances has been updated to km. It was previously miles."),
    ("computer.screen_orb_place", "top left", "top left",
     "The orb's place on the screen has been updated to top left. It was previously bottom centre."),
    ("conversation.talk_over", "wake word or press", "wake_word_or_press",
     "What cuts in on my reply has been updated to wake word or press. It was previously voice at computers."),
    # One of something isn't several.
    ("timers.snooze_minutes", "1", 1, "Snooze time has been updated to 1 minute. It was previously 10."),
    ("usage.daily_limit", "10 pounds", 10.0, "The daily spending alert has been updated to 10 pounds. It was previously 0.25."),
])
def test_every_kind_of_setting_there_is_a_word_for_is_changed(make, key, said, value, spoken):
    world = make()
    assert world.change(key, said).say == spoken
    assert world.now(key) == value and type(world.now(key)) is type(value)


@pytest.mark.parametrize("key, said, value", [
    ("timers.snooze_minutes", "5 minutes", 5), ("timers.snooze_minutes", "half", None),
    # The length is in the unit it was said in, whatever the setting's is: "5 minutes" isn't five seconds.
    ("conversation.history_max_age", "5 minutes", None), ("conversation.history_max_age", "10 minutes", 600),
    ("conversation.history_max_age", "1 hour", 3600), ("timers.snooze_minutes", "120 seconds", 2),
    ("timers.snooze_minutes", "1 hour 30 minutes", None),
    ("timers.snooze_minutes", "180 secs", 3), ("timers.snooze_minutes", "30 secs", None), ("timers.snooze_minutes", "5mins", 5),
    ("conversation.history_max_age", "10 mins", 600), ("new_music.days", "2 weeks", 14),
])
def test_a_length_is_taken_in_the_unit_it_was_said_in(make, key, said, value):
    world = make()
    before = world.now(key)
    world.change(key, said)
    assert world.now(key) == (before if value is None else value)


@pytest.mark.parametrize("key, said, answer", [
    ("timers.snooze_minutes", "61", "Snooze time should be a whole number from 1 to 60."),
    ("timers.snooze_minutes", "a while", "Snooze time should be a whole number from 1 to 60."),
    ("sounds.chime_enabled", "quieter", "The chime when I'm done should be on or off."),
    ("journeys.distance_unit", "leagues", "The unit for distances should be miles or km."),
    ("ntfy.quiet_from", "25:00", "The start of quiet hours should be a time of day, from 00:00 to 23:59."),
    ("clean_check.weekly_day", "someday", "The day of the weekly note should be a day of the week, from Monday to Sunday."),
])
def test_a_value_it_cant_be_is_refused_with_what_it_can(make, key, said, answer):
    world = make()
    result = world.change(key, said)
    assert (result.ok, result.say) == (False, answer) and world.saved() == {}


def test_a_setting_is_found_by_its_words_when_only_one_has_them(make):
    world = make()
    assert world.change("snooze", "5").ok and world.change("Speaking speed", "1.1").ok
    assert world.change("the snooze setting", "15").say == "Snooze time has been updated to 15 minutes. It was previously 5."
    for unknown in ("minutes", "the setting", "", None, "the moon"):
        result = world.change(unknown, "5")
        assert not result.ok and result.say == "I couldn't find that setting."


@pytest.mark.parametrize("key, value", [
    ("navidrome.url", "http://elsewhere.test"), ("ntfy.phone", "someone-elses"), ("ntfy.alerts", "topic"),
    ("news.sites", "example.com"), ("mqtt.port", "1884"), ("display.port", "9000"), ("plans.key_file", "/etc/passwd"),
    ("plans.repository", "git@example.com:x.git"), ("settings_page.address", "http://x.test"), ("mqtt.username", "x"),
    ("computer.home_network", "10.0.0.0/8"), ("clean_check.music_folder", "/"), ("helper.url", "http://x.test"),
    ("new_music.playlist", "Other"), ("helper.outcode", "AB1"),
])
def test_what_has_to_be_typed_is_never_changed_by_voice(make, key, value):
    world = make()
    result = world.change(key, value)
    assert not result.ok and result.say.endswith("is only changed on the settings page.")
    assert world.saved() == {}


def test_settings_not_on_the_page_cant_be_reached(make):
    world = make()
    for key in ("llm.model", "settings_page.allow", "satellite.token", "backend.address"):
        assert world.change(key, "x").say == "I couldn't find that setting."


def test_claude_reads_every_setting_with_what_it_is_and_may_be_but_no_value_which_was_typed(make):
    world = make()
    world.page.save_settings({"navidrome.username": "a-private-name", "ntfy.phone": "a-private-topic",
                              "journeys.town": "Sometown", "helper.outcode": "AB1"}, "you")
    world.change("timers.snooze_minutes", "5")
    listed = world.actions.execute(Action("read_settings", from_model=True)).say
    assert "timers.snooze_minutes: Minutes a snooze lasts. Now 5. A whole number from 1 to 60." in listed
    assert "sounds.chime_enabled: Sounds, The chime for done. Now on. On or off." in listed
    assert "journeys.distance_unit: Distances said in. Now miles. One of miles, km." in listed
    assert "ntfy.quiet_from: Quiet hours start at. Now 23:00. A time of day as HH:MM, 24-hour." in listed
    assert "usage.daily_limit: Daily spending alert, in pounds (0 for none). Now 0.25." in listed
    assert "Navidrome's address" in listed and "a-private" not in listed
    assert "First half of your postcode" in listed and "AB1" not in listed and "Sometown" not in listed
    # Each is there, one way or the other.
    assert all(label in listed for _, _, label, _ in EDITABLE)


def test_a_setting_which_waits_for_a_restart_says_so(make):
    world = make()
    said = world.change("music.player", "spotify").say
    assert said == "The music player has been updated to spotify. It wasn't chosen. It's used once I restart."


def test_undo_that_puts_a_setting_back(make):
    world = make()
    world.change("timers.snooze_minutes", "5")
    assert world.undo().say == "Snooze time has been updated to 10 minutes. It was previously 5."
    assert world.now("timers.snooze_minutes") == 10
    assert world.undo().say == "There's nothing to undo."


def test_undo_leaves_a_setting_changed_on_the_page_since(make):
    world = make()
    world.change("timers.snooze_minutes", "5")
    world.page.save_settings({"timers.snooze_minutes": 20}, "you")
    result = world.undo()
    assert (result.ok, result.say) == (False, "Snooze time has been changed since, so I've left it.")
    assert world.now("timers.snooze_minutes") == 20


def test_a_change_which_couldnt_be_saved_is_said(make, monkeypatch, caplog):
    world = make()

    def full(*args, **kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr("voice_assistant.storage.save_text", full)
    result = world.change("timers.snooze_minutes", "5")
    assert (result.ok, result.say) == (False, "I couldn't save that.")
    assert world.now("timers.snooze_minutes") == 10 and "No space left" in caplog.text


@pytest.mark.parametrize("key, said, named", [
    ("timers.snooze_minutes", "change the snooze to 5 minutes", True), ("timers.snooze_minutes", "make snoozes longer", True),
    ("sounds.chime_enabled", "turn off your chime", True), ("ntfy.quiet_from", "start quiet hours at half ten", True),
    ("usage.daily_limit", "raise my daily limit to 10 pounds", True), ("voice.speed", "speak a bit faster", True),
    ("news.bbc", "no more headlines from the BBC", True), ("conversation.bigger_model", "use the bigger model", True),
    ("helper.job_limit", "let a job cost five pounds", True),
    # Words which any request may have name nothing: a headline read a minute ago can't use them.
    ("timers.snooze_minutes", "turn the lamp off", False), ("timers.snooze_minutes", "set a timer for 5 minutes", False),
    ("journeys.buffer_minutes", "how many minutes is it for", False), ("sounds.chime_enabled", "what's the weather?", False),
    ("no.such", "no such", False),
])
def test_whether_the_users_words_name_a_setting(make, key, said, named):
    assert make().settings.names(key, said) is named


# What loosens what is guarded

LOOSENED = [
    ("approvals.trust_minutes", "30", "Change 'Minutes one approval lasts' to 30"),
    ("approvals.album_count", "10", "Change 'Albums that make a download need approval' to 10"),
    ("phone.stop_minutes", "30", "Change 'Minutes a stop may last before hands-free ends' to 30"),
    ("phone.walk_minutes", "90", "Change 'Minutes a walk lasts before Nova asks' to 90"),
    ("helper.day_limit", "10", "Change 'Most your helper may spend in a day, in pounds' to 10"),
    ("helper.code_day_limit", "20", "Change 'Most all code work may cost in a day, in pounds' to 20"),
    ("helper.code_pays", "key", "Change 'Who pays for code work' to 'Your Claude key'"),
    ("settings_page.proxy_everything", "on", "Change 'Let the password address do everything'"),
]


@pytest.mark.parametrize("key, value, description", LOOSENED)
def test_what_loosens_a_guard_waits_for_his_ok_of_its_own(make, key, value, description):
    approvals = FakeApprovals("wait")
    world = make(approvals=approvals)
    before = world.now(key)
    assert world.change(key, value).say == "That needs your OK. Check your phone."
    assert approvals.asked == [(description, "pc")] and world.now(key) == before
    # An approval of something else, a minute ago, doesn't cover it.
    assert approvals.fresh == [True]
    [reply] = approvals.approve_waiting()
    assert reply["success"] and world.now(key) != before
    # And it can be taken back, which only tightens it, so asks nothing.
    assert world.undo().ok and world.now(key) == before and len(approvals.asked) == 1


@pytest.mark.parametrize("approvals", [None, FakeApprovals("none")], ids=["no approvals", "no way to approve"])
@pytest.mark.parametrize("key, value, description", LOOSENED)
def test_with_no_way_to_approve_what_loosens_a_guard_is_refused(make, approvals, key, value, description):
    # The page lets it through until a way to approve is set up. Anyone in the room can speak.
    world = make(approvals=approvals)
    result = world.change(key, value)
    assert (result.ok, result.say) == (False, NO_WAY) and world.saved() == {}


def test_updates_bringing_unfinished_work_waits_for_his_ok(make):
    # The page only changes this at its Tailscale address.
    approvals = FakeApprovals("wait")
    world = make(approvals=approvals)
    assert world.change("updates.follow", "releases").ok and approvals.asked == []
    assert world.change("updates.follow", "every change").say == "That needs your OK. Check your phone."
    assert world.now("updates.follow") == "releases"


def test_the_exchange_rate_waits_for_his_ok_once_theres_a_helper_to_pay(make):
    # A dollar counted as fewer pounds lets the helper spend more of them.
    approvals = FakeApprovals("wait")
    world = make(approvals=approvals)
    world.brain.helper = SimpleNamespace(set_up=True)
    before = world.now("usage.pounds_per_dollar")
    assert world.change("usage.pounds_per_dollar", "0.2").say == "That needs your OK. Check your phone."
    assert world.now("usage.pounds_per_dollar") == before
    assert world.change("usage.pounds_per_dollar", "5").ok and len(approvals.asked) == 1


def test_tightening_a_guard_is_free_and_undoing_that_asks(make):
    approvals = FakeApprovals("wait")
    world = make(approvals=approvals)
    assert world.change("approvals.trust_minutes", "2").ok and approvals.asked == []
    assert world.undo().say == "That needs your OK. Check your phone."
    assert world.now("approvals.trust_minutes") == 2
    approvals.approve_waiting()
    assert world.now("approvals.trust_minutes") == 5


# Asked first

def test_a_change_offered_is_only_made_on_a_yes(make):
    world = make()
    asked = world.actions.execute(Action("offer_setting", {"setting": "timers.snooze_minutes", "value": "5"}))
    assert asked.say == "Change snooze time from 10 to 5 minutes?" and world.saved() == {}
    assert world.actions.execute(asked.ask_first).say == "Snooze time has been updated to 5 minutes. It was previously 10."


def test_a_switch_is_asked_about_as_one_is_said(make):
    for value, asked in (("off", "Turn off the chime when I'm done?"), ("on", "The chime when I'm done is on already.")):
        assert make().settings.question("sounds.chime_enabled", value)["message"] == asked


def test_every_setting_changed_by_voice_has_a_name_made_for_saying(make):
    settings = make().settings
    spoken = {(section, name) for section, name, _, _ in EDITABLE if settings._can_be_said(section, name)}
    assert set(SPOKEN) == spoken, "a new one on the page needs one in SPOKEN, voice_settings.py"
    names = [name for name, _ in SPOKEN.values()]
    assert len(set(names)) == len(names)


def test_an_offer_which_couldnt_be_carried_out_isnt_made(make):
    world = make()
    for setting, value, said in (("the moon", "5", "I couldn't find that setting."),
                                 ("timers.snooze_minutes", "10", "Snooze time is 10 minutes already."),
                                 ("timers.snooze_minutes", "61",
                                  "Snooze time should be a whole number from 1 to 60."),
                                 ("navidrome.url", "x", "Navidrome's address is only changed on the settings page.")):
        asked = world.actions.execute(Action("offer_setting", {"setting": setting, "value": value}))
        assert asked.say == said and asked.ask_first is None


def test_claude_is_offered_both_tools_only_with_a_settings_page_and_never_the_question(make):
    names = {tool["name"] for tool in make().actions.tool_schemas()}
    assert {"read_settings", "change_setting"} <= names and "offer_setting" not in names
    without = ActionExecutor()
    assert not {"read_settings", "change_setting"} & {tool["name"] for tool in without.tool_schemas()}
    assert "settings page" in without.execute(Action("change_setting", {"setting": "snooze", "value": "5"})).say
