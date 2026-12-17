"""
PC Test
Turning the PC on and off through Home Assistant, with a fake Home Assistant whose states
and registry snapshot each test gives, and which notes each button pressed - so nothing is
ever pressed on a real machine. The Wake-on-LAN buttons' ids are made up: a real one holds
the PC's hardware address.
"""

import json

import pytest
import requests

from voice_assistant.choices import ChoiceStore
from voice_assistant.ha_registry import Entry, Snapshot
from voice_assistant.pc import PC, PCPower, find_pcs, own_devices

# HASS.Agent's buttons on the desk PC, by original name - the entity ids are the user's own.
DESK_BUTTONS = {"Shutdown": "button.desk_off", "Restart": "button.desk_again", "Sleep": "button.desk_nap",
                "MonitorSleep": "button.desk_dark", "Lock": "button.desk_locked", "LaunchUrl": "button.desk_web"}
AGENT = {"maker": "HASS.Agent Team", "model": "HASS.Agent"}


def _entry(entity, platform="mqtt", device=None, original_name=None, unique_id=None):
    return Entry(entity, platform, device, None, unique_id or entity.partition(".")[2], original_name, (), False)


def _pc(device="desk", name="Desk PC", buttons=None, sensor="sensor.desk_cpu"):
    """A HASS.Agent device's entries and its device, e.g. Desk PC's six buttons and a sensor."""
    entries = [_entry(entity, device=device, original_name=kind) for kind, entity in (buttons or DESK_BUTTONS).items()]
    entries.append(_entry(sensor, device=device, original_name="CPU Load"))
    return entries, {device: {"name": name, **AGENT}}


def _snapshot(*pcs, wake=("button.wake_desk_pc",), others=()):
    entries, devices = [], {}
    for pc_entries, pc_device in pcs:
        entries += pc_entries
        devices.update(pc_device)
    entries += [_entry(entity, platform="wake_on_lan") for entity in wake]
    entries += list(others)
    return Snapshot(entries={entry.entity_id: entry for entry in entries}, devices=devices, areas={}, read_at=0.0)


def _states(snapshot, on=True):
    """Every entity's state: each PC's sensor a number while it's on, and all of it unavailable while it's off."""
    states = []
    for entity, entry in snapshot.entries.items():
        if entry.platform == "wake_on_lan":
            state = "2026-10-25T09:00:00+00:00"
        elif not on:
            state = "unavailable"
        else:
            state = "12" if entity.startswith("sensor.") else "unknown"
        states.append({"entity_id": entity, "state": state, "attributes": {}})
    return states


class FakeHome:
    """Stands in for Home Assistant: its states and snapshot, and the buttons pressed."""

    def __init__(self, snapshot, on=True):
        self.registry_read = snapshot
        self.state_list = _states(snapshot, on) if snapshot else []
        self.pressed = []
        # What pressing raises, or None - and what reading the states does.
        self.fails = None
        self.states_fail = None
        # Whether the registry can't be read for want of an administrator's token.
        self.not_administrator = False

    def snapshot(self):
        return self.registry_read

    def needs_administrator(self):
        return self.not_administrator

    def states(self):
        if self.states_fail is not None:
            raise self.states_fail
        return self.state_list

    def press(self, entity_id):
        if isinstance(self.fails, Exception):
            raise self.fails
        self.pressed.append(entity_id)


def _power(tmp_path, snapshot, on=True):
    home = FakeHome(snapshot, on)
    return PCPower(home, ChoiceStore(str(tmp_path / "pcs.json"), {"wake": {}})), home


def test_the_pc_is_found_by_its_device_not_its_name():
    # A shutdown called windows_pc_shutdown on no HASS.Agent device isn't the PC's.
    stray = _entry("button.windows_pc_shutdown", original_name="Shutdown")
    snapshot = _snapshot(_pc(), others=[stray])
    found = find_pcs(_states(snapshot), snapshot, {})
    assert found == [PC(device="desk", name="Desk PC", on=True,
                        buttons={"shutdown": "button.desk_off", "restart": "button.desk_again",
                                 "sleep": "button.desk_nap", "monitorsleep": "button.desk_dark",
                                 "lock": "button.desk_locked"},
                        wake="button.wake_desk_pc")]

    # Off, every one of its entities is unavailable - live check 5.
    assert [pc.on for pc in find_pcs(_states(snapshot, on=False), snapshot, {})] == [False]
    # On while any isn't: the sensor reading a number is enough.
    states = _states(snapshot, on=False)
    next(state for state in states if state["entity_id"] == "sensor.desk_cpu")["state"] = "7"
    assert [pc.on for pc in find_pcs(states, snapshot, {})] == [True]


def test_every_power_command_confirms_with_the_chime(tmp_path):
    # His words, 21 Nov: the beep, not words - the words are kept for the log, and said if the chime's off.
    power, home = _power(tmp_path, _snapshot(_pc()), on=False)
    assert power.act("on") == {"success": True, "message": "Turning your PC on.", "chime": True}
    power, home = _power(tmp_path, _snapshot(_pc()))
    for action, said in (("off", "Shutting down the PC."), ("restart", "Restarting the PC."),
                         ("sleep", "Putting your PC to sleep."), ("screen_off", "Turning your PC's screen off."),
                         ("lock", "Locking your PC.")):
        assert power.act(action) == {"success": True, "message": said, "chime": True}
    assert home.pressed == ["button.desk_off", "button.desk_again", "button.desk_nap", "button.desk_dark",
                            "button.desk_locked"]


def test_failures_still_speak(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()), on=False)
    for action in ("off", "restart"):
        assert power.act(action) == {"success": False, "message": "Your PC's already off."}
    for action in ("sleep", "screen_off", "lock"):
        assert power.act(action) == {"success": False, "message": "Your PC's off."}
    assert power.act("status") == {"success": True, "message": "Your PC's off."}
    assert home.pressed == []

    stripped = {kind: entity for kind, entity in DESK_BUTTONS.items() if kind != "Shutdown"}
    power, home = _power(tmp_path, _snapshot(_pc(buttons=stripped)))
    result = power.act("off")
    assert result["success"] is False and "chime" not in result and home.pressed == []

    power, home = _power(tmp_path, None)
    assert "chime" not in power.act("off") and home.pressed == []


def test_at_the_pc_the_chime_comes_before_the_press(tmp_path):
    # Checked and answered now, pressed only when the chime has played.
    power, home = _power(tmp_path, _snapshot(_pc()))
    pressed = []
    for action, said, button in (("off", "Shutting down the PC.", "button.desk_off"),
                                 ("restart", "Restarting the PC.", "button.desk_again"),
                                 ("sleep", "Putting your PC to sleep.", "button.desk_nap"),
                                 ("screen_off", "Turning your PC's screen off.", "button.desk_dark"),
                                 ("lock", "Locking your PC.", "button.desk_locked")):
        result = power.act(action, defer=True)
        assert (result["success"], result["message"], result["chime"]) == (True, said, True)
        assert home.pressed == pressed
        assert result["after_said"]() == {"success": True, "message": said}
        pressed.append(button)
        assert home.pressed == pressed


def test_sleep_at_pc_is_still_checked_before_replying(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()), on=False)
    assert power.act("sleep", defer=True) == {"success": False, "message": "Your PC's off."}
    stripped = {kind: entity for kind, entity in DESK_BUTTONS.items() if kind != "Sleep"}
    power, home = _power(tmp_path, _snapshot(_pc(buttons=stripped)))
    result = power.act("sleep", defer=True)
    assert result["success"] is False and "after_said" not in result
    assert home.pressed == []


def test_sleep_from_pi_pressed_at_once(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()))
    assert power.act("sleep", defer=False) == {"success": True, "message": "Putting your PC to sleep.",
                                               "chime": True}
    assert home.pressed == ["button.desk_nap"]


def test_shutting_down_and_restarting_press_straight_away_with_the_chime(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()))
    shut = power.act("off")
    assert shut == {"success": True, "message": "Shutting down the PC.", "chime": True}
    assert home.pressed == ["button.desk_off"]
    assert power.act("restart")["chime"] is True and home.pressed == ["button.desk_off", "button.desk_again"]
    assert not hasattr(power, "press")


def test_in_a_conversation_shutting_down_and_restarting_ask_first(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()))
    for action, asked in (("off", "Shut down the PC?"), ("restart", "Restart the PC?")):
        result = power.act(action, "desk", defer=True, ask=True)
        assert (result["success"], result["message"]) == (True, asked)
        assert (result["ask_first"].tool, result["ask_first"].params) == ("press_pc_button",
                                                                          {"action": action, "name": "desk"})
        assert "chime" not in result and "after_said" not in result
    # The rest don't, as each is undone by touching the PC.
    assert power.act("lock", ask=True) == {"success": True, "message": "Locking your PC.", "chime": True}
    assert home.pressed == ["button.desk_locked"]
    # Nor is one asked which couldn't be done.
    stripped = {kind: entity for kind, entity in DESK_BUTTONS.items() if kind != "Shutdown"}
    power, home = _power(tmp_path, _snapshot(_pc(buttons=stripped)))
    assert "ask_first" not in power.act("off", ask=True)
    power, home = _power(tmp_path, _snapshot(_pc()), on=False)
    assert power.act("off", ask=True) == {"success": False, "message": "Your PC's already off."}


def test_turning_on_presses_wake_on_lan(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()), on=False)
    assert power.act("on") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert home.pressed == ["button.wake_desk_pc"]

    power, home = _power(tmp_path, _snapshot(_pc()))
    assert power.act("on") == {"success": True, "message": "Your PC's already on."}
    assert home.pressed == []

    power, home = _power(tmp_path, _snapshot(_pc(), wake=()), on=False)
    assert power.act("on") == {"success": False,
                               "message": "There's no Wake-on-LAN button for your PC in Home Assistant."}
    assert home.pressed == []


def test_with_several_wake_buttons_the_chosen_one_is_pressed(tmp_path):
    snapshot = _snapshot(_pc(), wake=("button.wake_desk_pc", "button.wake_nas"))
    power, home = _power(tmp_path, snapshot, on=False)
    assert power.act("on") == {"success": False,
                               "message": "Turning your PC on needs its Wake-on-LAN button, which isn't chosen. "
                                          "Choose it on the settings page, under Calendars and lists."}
    assert home.pressed == []

    power.choices.change(lambda state: state["wake"].update(desk="button.wake_desk_pc"))
    assert power.act("on") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert home.pressed == ["button.wake_desk_pc"]

    # A chosen button that's gone from Home Assistant isn't pressed.
    gone = _snapshot(_pc(), wake=("button.wake_nas", "button.wake_tv"))
    assert find_pcs(_states(gone, on=False), gone, {"desk": "button.wake_desk_pc"})[0].wake is None


def test_whether_the_pc_is_on_is_said(tmp_path):
    assert _power(tmp_path, _snapshot(_pc()))[0].act("status") == {"success": True, "message": "Your PC's on."}
    assert _power(tmp_path, _snapshot(_pc()), on=False)[0].act("status") == {"success": True,
                                                                            "message": "Your PC's off."}


def test_without_a_snapshot_or_a_pc_nothing_is_pressed(tmp_path):
    power, home = _power(tmp_path, None)
    assert power.act("lock") == {"success": False, "message": "I can't check your PC's buttons right now."}

    power, home = _power(tmp_path, _snapshot())
    assert power.act("status") == {"success": False, "message": "I couldn't find your PC in Home Assistant."}
    assert home.pressed == []


def test_with_several_pcs_the_one_named_is_used(tmp_path):
    gaming = {kind: entity.replace("desk", "gaming") for kind, entity in DESK_BUTTONS.items()}
    snapshot = _snapshot(_pc(), _pc("gaming", "Gaming PC", gaming, "sensor.gaming_cpu"))
    power, home = _power(tmp_path, snapshot)
    assert power.act("lock") == {"success": False, "message": "Which PC, Desk PC or Gaming PC?"}
    assert power.act("lock", "the gaming PC") == {"success": True, "message": "Locking your PC.", "chime": True}
    assert power.act("off", "gaming")["success"]
    assert home.pressed == ["button.gaming_locked", "button.gaming_off"]


def test_only_hass_agents_own_entities_say_whether_the_pc_is_on(tmp_path):
    # Home Assistant can merge Wake-on-LAN's button, or another integration's entity, onto
    # HASS.Agent's device by its hardware address - and neither is ever unavailable.
    entries, device = _pc()
    merged = [_entry("button.wake_desk_pc", platform="wake_on_lan", device="desk"),
              _entry("sensor.desk_ping", platform="ping", device="desk")]
    snapshot = _snapshot((entries + merged, device), wake=())
    states = [{**state, "state": "2026-10-25T09:00:00+00:00" if state["entity_id"] in (
        "button.wake_desk_pc", "sensor.desk_ping") else "unavailable"} for state in _states(snapshot)]
    pcs = find_pcs(states, snapshot, {})
    assert [(pc.on, pc.wake) for pc in pcs] == [(False, "button.wake_desk_pc")]
    power, home = _power(tmp_path, snapshot)
    home.state_list = states
    assert power.act("on") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert power.act("off") == {"success": False, "message": "Your PC's already off."}


def test_the_hass_agent_integrations_own_device_isnt_a_second_pc(tmp_path):
    # The HASS.Agent integration from HACS makes a device of its own for the same machine,
    # with the same name and maker, holding only its media player - seen live on 17 Nov.
    player = _entry("media_player.desk_pc", platform="hass_agent", device="desk_player")
    snapshot = _snapshot(_pc(), ([player], {"desk_player": {"name": "Desk PC", **AGENT}}))
    assert [pc.device for pc in find_pcs(_states(snapshot), snapshot, {})] == ["desk"]
    power, home = _power(tmp_path, snapshot)
    assert power.act("lock") == {"success": True, "message": "Locking your PC.", "chime": True}

    # Nor does it leave the only Wake-on-LAN button needing to be chosen.
    power, home = _power(tmp_path, snapshot, on=False)
    assert power.act("on") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert home.pressed == ["button.wake_desk_pc"]


def _with_players(*pcs):
    """A snapshot of PCs, each with the HASS.Agent integration's second device, which holds its media player."""
    players = [([_entry(f"media_player.{device}", platform="hass_agent", device=f"{device}_player")],
                {f"{device}_player": {"name": name, **AGENT}}) for device, name in pcs]
    made = [_pc(device, name, {"Shutdown": f"button.{device}_off"}, f"sensor.{device}_cpu") for device, name in pcs]
    return _snapshot(*made, *players)


def test_a_satellites_pc_is_both_of_its_devices_in_home_assistant():
    # For telling that computer's own media player from another's: it is on the second device.
    snapshot = _with_players(("desk", "Desk PC"))
    assert own_devices(snapshot, None, alone=True) == {"desk", "desk_player"}
    # Chosen on the settings page, it's that one whatever else there is.
    assert own_devices(snapshot, "desk", alone=False) == {"desk", "desk_player"}
    two = _with_players(("desk", "Desk PC"), ("study", "Study PC"))
    assert own_devices(two, "study", alone=True) == {"study", "study_player"}


def test_a_satellites_pc_which_cant_be_told_is_none_of_them():
    two = _with_players(("desk", "Desk PC"), ("study", "Study PC"))
    # Several, and none chosen - or the one chosen has gone.
    assert own_devices(two, None, alone=True) == set()
    assert own_devices(two, "attic", alone=True) == set()
    # One, which another PC's satellite could just as well be.
    assert own_devices(_with_players(("desk", "Desk PC")), None, alone=False) == set()
    # None at all.
    assert own_devices(_snapshot(), None, alone=True) == set()


def test_a_media_players_device_under_another_name_isnt_taken_for_the_pcs():
    # Only the same name says the integration's device is the same machine.
    player = _entry("media_player.laptop", platform="hass_agent", device="laptop_player")
    snapshot = _snapshot(_pc(), ([player], {"laptop_player": {"name": "Laptop", **AGENT}}))
    assert own_devices(snapshot, None, alone=True) == {"desk"}
    # In any case and punctuation, as a name typed twice may differ.
    renamed = _snapshot(_pc(), ([player], {"laptop_player": {"name": "desk-pc", **AGENT}}))
    assert own_devices(renamed, None, alone=True) == {"desk", "laptop_player"}


REFUSED_TOKEN = requests.HTTPError("401", response=type("Response", (), {"status_code": 401})())


@pytest.mark.parametrize("failure, said", [
    (requests.ConnectionError("down"), "I can't reach Home Assistant right now."),
    (REFUSED_TOKEN, "Home Assistant didn't accept my token. Check it on the settings page, under Keys."),
    (ValueError("not a list of states"), "Home Assistant had a problem with that.")])
@pytest.mark.parametrize("registry_read", [True, False])
def test_a_pc_command_says_why_home_assistant_couldnt_be_asked(tmp_path, failure, said, registry_read):
    # With or without the registry's snapshot - which goes within minutes of Home Assistant
    # going - the reason is the one the lights and lists give, not "can't reach" for a
    # refused token, nor "can't check your PC's buttons" for a Home Assistant that's down.
    power, home = _power(tmp_path, _snapshot(_pc()) if registry_read else None)
    home.states_fail = failure
    for action in ("status", "lock"):
        assert power.act(action) == {"success": False, "message": said}, action
    assert home.pressed == []


def test_a_pc_command_without_the_registry_says_when_an_administrator_is_what_it_needs(tmp_path):
    # "Just now" is untrue of a token which will never be an administrator's.
    power, home = _power(tmp_path, None)
    home.not_administrator = True
    assert power.act("lock") == {
        "success": False,
        "message": "Home Assistant only lets an administrator do that. My user there needs to be one."}
    # While Home Assistant answers and it's only the registry's read that's failing, it's as before.
    home.not_administrator = False
    assert power.act("lock") == {"success": False, "message": "I can't check your PC's buttons right now."}
    assert home.pressed == []


def test_a_press_that_never_reached_home_assistant_says_so(tmp_path):
    power, home = _power(tmp_path, _snapshot(_pc()))
    home.fails = requests.ConnectTimeout("connect timed out")
    assert power.act("lock") == {"success": False, "message": "I can't reach Home Assistant right now."}
    # Sent, but unanswered, it may have been pressed.
    home.fails = requests.ReadTimeout("read timed out")
    assert power.act("lock") == {"success": False, "message": (
        "Home Assistant didn't answer in time, so I can't tell whether your PC heard.")}


def test_the_pcs_choice_is_only_offered_with_more_than_one_of_either(tmp_path):
    # Named by their friendly names - the entity ids hold hardware addresses.
    def named(home):
        for state in home.state_list:
            if state["entity_id"].startswith("button.wake_"):
                state["attributes"] = {"friendly_name": state["entity_id"][len("button.wake_"):].replace("_", " ").title()}

    power, home = _power(tmp_path, _snapshot(_pc()))
    named(home)
    assert power.overview() == {"pcs": [{"device": "desk", "name": "Desk PC", "wake": "button.wake_desk_pc"}],
                                "buttons": [{"id": "button.wake_desk_pc", "name": "Desk Pc"}]}

    snapshot = _snapshot(_pc(), _pc("study", "Study PC", {"Shutdown": "button.study_off"}, "sensor.study_cpu"),
                         wake=("button.wake_desk_pc", "button.wake_nas"))
    power, home = _power(tmp_path, snapshot, on=False)
    named(home)
    shown = power.overview()
    assert [(pc["device"], pc["wake"]) for pc in shown["pcs"]] == [("desk", None), ("study", None)]
    assert [button["name"] for button in shown["buttons"]] == ["Desk Pc", "Nas"]

    assert power.act("on", "desk")["success"] is False
    power.choose_wake("desk", "button.wake_desk_pc")
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}
    # It is used at the next "turn on the desk PC".
    assert power.act("on", "desk") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert home.pressed == ["button.wake_desk_pc"]
    assert [pc["wake"] for pc in power.overview()["pcs"]] == ["button.wake_desk_pc", None]

    # Only a HASS.Agent PC, and a Wake-on-LAN button, which Home Assistant has.
    for device, button in (("made_up", "button.wake_nas"), ("desk", "button.made_up"),
                           ("desk", "button.desk_off"), ("", "")):
        with pytest.raises(ValueError, match="Home Assistant isn't showing that PC or button right now."):
            power.choose_wake(device, button)
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}


def test_without_a_snapshot_the_pcs_choice_offers_nothing_and_takes_nothing(tmp_path):
    power, _ = _power(tmp_path, None)
    assert power.overview() == {"pcs": [], "buttons": []}
    with pytest.raises(ValueError):
        power.choose_wake("desk", "button.wake_desk_pc")


def _two_pcs(tmp_path):
    snapshot = _snapshot(_pc(), _pc("study", "Study PC", {"Shutdown": "button.study_off"}, "sensor.study_cpu"),
                         wake=("button.wake_desk_pc", "button.wake_study_pc"))
    return _power(tmp_path, snapshot, on=False)


def test_a_button_chosen_for_one_pc_is_taken_off_any_other(tmp_path):
    # One button wakes one machine, or "turn on the study PC" would wake the desk PC. Chosen
    # the wrong way round, refusing would leave neither PC able to be put right.
    power, home = _two_pcs(tmp_path)
    assert power.choose_wake("desk", "button.wake_study_pc") == []
    assert power.choose_wake("study", "button.wake_desk_pc") == []

    assert power.choose_wake("desk", "button.wake_desk_pc") == ["Study PC"]
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}
    assert power.act("on", "study")["success"] is False and home.pressed == []
    assert power.choose_wake("study", "button.wake_study_pc") == []
    # Chosen again for the same PC, nothing's taken from anywhere.
    assert power.choose_wake("study", "button.wake_study_pc") == []
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc", "study": "button.wake_study_pc"}

    assert power.act("on", "study") == {"success": True, "message": "Turning your PC on.", "chime": True}
    assert home.pressed == ["button.wake_study_pc"]


def test_a_button_on_a_pc_home_assistant_no_longer_shows_is_taken_off_it_unnamed(tmp_path):
    power, _ = _two_pcs(tmp_path)
    power.choices.change(lambda state: state["wake"].update(gone="button.wake_desk_pc"))
    assert power.choose_wake("desk", "button.wake_desk_pc") == []
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}


@pytest.mark.parametrize("edited", [["button.wake_desk_pc"], "button.wake_desk_pc", None, 3])
def test_a_hand_edited_pcs_file_is_taken_as_no_choices(tmp_path, edited):
    # A "wake" which isn't a dict raised, dropping the page's connection.
    (tmp_path / "pcs.json").write_text(json.dumps({"wake": edited}))
    power, home = _two_pcs(tmp_path)
    assert [pc["wake"] for pc in power.overview()["pcs"]] == [None, None]
    assert power.act("on", "desk")["success"] is False and home.pressed == []

    assert power.choose_wake("desk", "button.wake_desk_pc") == []
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}
    assert power.act("on", "desk") == {"success": True, "message": "Turning your PC on.", "chime": True}


def test_a_button_chosen_from_a_stale_read_and_gone_since_is_never_pressed(tmp_path):
    # Read for the page, then removed from Home Assistant before the choice is saved.
    power, home = _two_pcs(tmp_path)
    seen = power.overview()
    home.registry_read = _snapshot(_pc(), _pc("study", "Study PC", {"Shutdown": "button.study_off"},
                                              "sensor.study_cpu"), wake=("button.wake_study_pc", "button.wake_tv"))
    home.state_list = _states(home.registry_read, on=False)
    power.choose_wake("desk", "button.wake_desk_pc", seen)
    assert power.choices.get("wake") == {"desk": "button.wake_desk_pc"}

    assert power.act("on", "desk")["success"] is False
    assert [pc["wake"] for pc in power.overview()["pcs"]] == [None, None]
    assert home.pressed == []
