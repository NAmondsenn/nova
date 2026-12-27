"""Tests for what the brain keeps of each satellite's kind and room."""

import json
import logging

import pytest

from voice_assistant.satellite_rooms import SatelliteRooms


def _rooms(tmp_path):
    return SatelliteRooms(str(tmp_path / "satellite_rooms.json"))


def test_kind_and_area_survive_a_restart(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True)
    rooms.seen("bedroom", False)
    rooms.set_area("pc", "Study")

    again = _rooms(tmp_path)
    assert again.push_to_talk("pc") is True and again.push_to_talk("bedroom") is False
    assert again.area("pc") == "Study" and again.area("bedroom") is None


def test_a_satellite_never_seen_is_always_on_and_in_no_room(tmp_path):
    rooms = _rooms(tmp_path)
    assert rooms.push_to_talk("ghost") is False and rooms.area("ghost") is None


def test_an_unknown_area_is_a_room_of_its_own(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.set_area("pi", "Study")
    # Neither has been found in a room, so they aren't taken to share one.
    assert rooms.room_of("pc", ["pi", "pc", "kitchen"]) == ["pc"]
    assert rooms.room_of("kitchen", ["pi", "pc", "kitchen"]) == ["kitchen"]


def test_room_of_lists_the_same_area_first_self(tmp_path):
    rooms = _rooms(tmp_path)
    for name, area in (("pi", "Study"), ("pc", "Study"), ("kitchen", "Kitchen"), ("laptop", "Study")):
        rooms.set_area(name, area)
    assert rooms.room_of("pc", ["pi", "pc", "kitchen", "laptop"]) == ["pc", "pi", "laptop"]
    assert rooms.room_of("kitchen", ["pi", "pc", "kitchen", "laptop"]) == ["kitchen"]


def test_always_on_in_room_skips_push_to_talk_and_self(tmp_path):
    rooms = _rooms(tmp_path)
    for name, pressed in (("pc", True), ("laptop", True), ("pi", False), ("other", False)):
        rooms.seen(name, pressed)
        rooms.set_area(name, "Study")
    rooms.seen("kitchen", False)
    rooms.set_area("kitchen", "Kitchen")
    everyone = ["laptop", "kitchen", "pi", "pc", "other"]

    assert rooms.always_on_in_room("pc", everyone) == "pi"
    # The satellite asking is never the answer, even when it is always on.
    assert rooms.always_on_in_room("pi", everyone) == "other"
    assert rooms.always_on_in_room("kitchen", everyone) is None
    # Nothing is said of a room which isn't known.
    assert rooms.always_on_in_room("nowhere", everyone) is None


def test_none_keeps_the_known_area(tmp_path):
    # Home Assistant being down, or not having the device yet, isn't the satellite leaving its room.
    rooms = _rooms(tmp_path)
    rooms.set_area("pc", "Study")
    rooms.set_area("pc", None)
    assert rooms.area("pc") == "Study" and _rooms(tmp_path).area("pc") == "Study"


def test_a_new_kind_replaces_the_old_and_keeps_the_area(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", False)
    rooms.set_area("pc", "Study")
    rooms.seen("pc", True)
    assert _rooms(tmp_path).push_to_talk("pc") is True and _rooms(tmp_path).area("pc") == "Study"


def test_a_file_which_cant_be_read_starts_empty_and_is_replaced(tmp_path, caplog):
    (tmp_path / "satellite_rooms.json").write_text("not json")
    with caplog.at_level(logging.ERROR):
        rooms = _rooms(tmp_path)
    assert rooms.push_to_talk("pc") is False and "Could not read the satellites' rooms" in caplog.text
    rooms.seen("pc", True)
    assert _rooms(tmp_path).push_to_talk("pc") is True


def test_seen_keeps_machine_and_notes_across_a_restart(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.seen("pi", False, "pi")
    rooms.seen("bedroom", False)
    rooms.set_area("pc", "Study")

    for kept in (rooms, _rooms(tmp_path)):
        assert kept.machine("pc") == "pc" and kept.saves_notes("pc") is True
        assert kept.machine("pi") == "pi" and kept.saves_notes("pi") is False
        assert kept.machine("bedroom") is None and kept.saves_notes("bedroom") is False
        # Neither field costs the others theirs.
        assert kept.push_to_talk("pc") is True and kept.area("pc") == "Study"
    assert rooms.machine("ghost") is None and rooms.saves_notes("ghost") is False


def test_a_new_hello_replaces_the_machine_and_notes(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    # The satellite's latest word is the truth, e.g. its Downloads folder has gone, or it's an older program.
    rooms.seen("pc", True, "pc", False)
    assert _rooms(tmp_path).saves_notes("pc") is False
    rooms.seen("pc", True)
    assert _rooms(tmp_path).machine("pc") is None


def test_seen_only_saves_when_something_changed(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    path = tmp_path / "satellite_rooms.json"
    path.write_text("{}")
    rooms.seen("pc", True, "pc", True)
    assert path.read_text() == "{}"
    rooms.seen("pc", True, "mac", True)
    assert json.loads(path.read_text())["pc"]["machine"] == "mac"


def test_file_from_before_is_read(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": "Study"}, "bedroom": {"push_to_talk": False, "area": None}}))
    rooms = _rooms(tmp_path)
    assert rooms.push_to_talk("pc") is True and rooms.area("pc") == "Study"
    assert rooms.machine("pc") is None and rooms.saves_notes("pc") is False
    # And it takes what the satellite says next without losing the room.
    rooms.seen("pc", True, "pc", True)
    assert _rooms(tmp_path).area("pc") == "Study" and _rooms(tmp_path).machine("pc") == "pc"


def test_odd_machine_or_notes_in_the_file_are_unknown_not_a_lost_file(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": "Study", "machine": 5, "saves_notes": "yes"},
        "mac": {"push_to_talk": True, "area": None, "machine": "toaster", "saves_notes": 1}}))
    rooms = _rooms(tmp_path)
    assert rooms.area("pc") == "Study"
    for name in ("pc", "mac"):
        assert rooms.machine(name) is None and rooms.saves_notes(name) is False


def test_an_old_brain_can_still_read_the_new_file(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.seen("bedroom", False, "pi")
    rooms.set_area("pc", "Study")
    rooms.set_area("study", "Study")

    stored = json.loads((tmp_path / "satellite_rooms.json").read_text())
    assert set(stored) == {"pc", "bedroom", "study"}
    # What the brain before this one checks of each entry, or it throws the whole file away.
    for each in stored.values():
        assert isinstance(each["push_to_talk"], bool)
        assert each["area"] is None or isinstance(each["area"], str)


def test_called_is_kept_across_a_restart(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.set_area("pc", "Study")
    rooms.set_called("pc", ["Desk", "the computer"])

    for kept in (rooms, _rooms(tmp_path)):
        assert kept.called("pc") == ["Desk", "the computer"]
        # What it costs the others nothing.
        assert kept.push_to_talk("pc") is True and kept.machine("pc") == "pc" and kept.area("pc") == "Study"
    # The next hello, and the room being found, keep the names.
    rooms.seen("pc", True, "pc", True)
    rooms.seen("pc", False, "pc", False)
    rooms.set_area("pc", "Office")
    assert _rooms(tmp_path).called("pc") == ["Desk", "the computer"]
    # And no names clears them.
    rooms.set_called("pc", [])
    assert _rooms(tmp_path).called("pc") == []


def test_called_defaults_to_none(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True)
    rooms.set_area("study", "Study")
    assert rooms.called("pc") == [] and rooms.called("study") == [] and rooms.called("ghost") == []


def test_a_file_from_before_has_no_names(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": "Study", "machine": "pc", "saves_notes": True}}))
    rooms = _rooms(tmp_path)
    assert rooms.called("pc") == []
    rooms.set_called("pc", ["Desk"])
    assert _rooms(tmp_path).called("pc") == ["Desk"] and _rooms(tmp_path).machine("pc") == "pc"


def test_odd_names_in_the_file_are_none_not_a_lost_file(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": "Study", "called": "Desk"},
        "mac": {"push_to_talk": True, "area": None, "called": ["Desk", 5]},
        "pi": {"push_to_talk": False, "area": None, "called": None}}))
    rooms = _rooms(tmp_path)
    assert rooms.area("pc") == "Study"
    for name in ("pc", "mac", "pi"):
        assert rooms.called(name) == []


def test_called_gives_a_copy(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.set_called("pc", ["Desk"])
    rooms.called("pc").append("Other")
    assert rooms.called("pc") == ["Desk"]
    names = ["Desk"]
    rooms.set_called("pc", names)
    names.append("Other")
    assert rooms.called("pc") == ["Desk"]


def test_called_for_a_satellite_not_yet_seen_makes_its_entry(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.set_called("pc", ["Desk"])

    stored = json.loads((tmp_path / "satellite_rooms.json").read_text())
    # As seen makes it, so an old brain can read the file, and push_to_talk starts as False.
    assert stored["pc"]["push_to_talk"] is False and stored["pc"]["area"] is None
    assert stored["pc"]["called"] == ["Desk"]
    assert rooms.push_to_talk("pc") is False and rooms.machine("pc") is None and rooms.saves_notes("pc") is False
    # The satellite's hello then fills in the rest and keeps the names.
    rooms.seen("pc", True, "pc", True)
    again = _rooms(tmp_path)
    assert again.called("pc") == ["Desk"] and again.push_to_talk("pc") is True and again.machine("pc") == "pc"


def test_an_old_brain_can_still_read_a_file_with_names(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.set_called("pc", ["Desk"])
    rooms.set_called("new", ["Other"])

    stored = json.loads((tmp_path / "satellite_rooms.json").read_text())
    assert set(stored) == {"pc", "new"}
    for each in stored.values():
        assert isinstance(each["push_to_talk"], bool)
        assert each["area"] is None or isinstance(each["area"], str)


def test_set_called_raises_when_it_cant_be_saved_and_keeps_what_it_had(tmp_path, monkeypatch):
    from voice_assistant import satellite_rooms as rooms_module

    rooms = _rooms(tmp_path)
    rooms.set_called("pc", ["Desk"])

    def refuse(path, data, indent=None):
        raise OSError("disk full")

    monkeypatch.setattr(rooms_module, "save_json", refuse)
    with pytest.raises(OSError):
        rooms.set_called("pc", ["Other"])
    with pytest.raises(OSError):
        rooms.set_called("new", ["Other"])
    # The page is told it failed, so it mustn't also be doing what it was refused.
    assert rooms.called("pc") == ["Desk"] and rooms.called("new") == []


def test_opens_things_default_on_and_saved(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    # On until he says otherwise, for one nobody has seen too.
    assert rooms.opens_things("pc") is True and rooms.opens_things("ghost") is True
    rooms.set_opens_things("pc", False)
    for kept in (rooms, _rooms(tmp_path)):
        assert kept.opens_things("pc") is False
    # The next hello keeps it.
    rooms.seen("pc", False, "pc", False)
    assert _rooms(tmp_path).opens_things("pc") is False
    rooms.set_opens_things("pc", True)
    assert _rooms(tmp_path).opens_things("pc") is True


def test_the_ready_sound_defaults_on_and_is_saved(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pi", False, "pi", False)
    # On until he says otherwise, for one nobody has seen too.
    assert rooms.ready_sound("pi") is True and rooms.ready_sound("ghost") is True
    rooms.set_ready_sound("pi", False)
    for kept in (rooms, _rooms(tmp_path)):
        assert kept.ready_sound("pi") is False
    # The next hello keeps it.
    rooms.seen("pi", False, "pi", False)
    assert _rooms(tmp_path).ready_sound("pi") is False
    rooms.set_ready_sound("pi", True)
    assert _rooms(tmp_path).ready_sound("pi") is True


def test_music_in_defaults_to_nova(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    # Nova's own player for every satellite until he switches one, and for one nobody has seen.
    assert rooms.music_in("pc") == "nova" and rooms.music_in("ghost") == "nova"
    rooms.set_music_in("pc", "feishin")
    for kept in (rooms, _rooms(tmp_path)):
        assert kept.music_in("pc") == "feishin"
    # The next hello keeps it.
    rooms.seen("pc", True, "pc", True)
    assert _rooms(tmp_path).music_in("pc") == "feishin"
    rooms.set_music_in("pc", "nova")
    assert _rooms(tmp_path).music_in("pc") == "nova"


def test_a_file_from_before_music_in_or_with_something_odd_is_nova(tmp_path):
    path = tmp_path / "satellite_rooms.json"
    path.write_text(json.dumps({"old": {"push_to_talk": True, "area": None},
                                "odd": {"push_to_talk": True, "area": None, "music_in": "spotify"}}))
    rooms = SatelliteRooms(str(path))
    assert rooms.music_in("old") == "nova" and rooms.music_in("odd") == "nova"


@pytest.mark.parametrize("value", ["", "Feishin", "spotify", None, True, 1])
def test_set_music_in_rejects_other_values(tmp_path, value):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    with pytest.raises(ValueError):
        rooms.set_music_in("pc", value)
    assert rooms.music_in("pc") == "nova"
    assert _rooms(tmp_path).music_in("pc") == "nova"


def test_music_in_tells_the_listeners_after_it_is_saved_and_only_on_a_change(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    heard = []
    # What the listener reads is already saved when it is told.
    rooms.on_music_in_change(lambda name, value: heard.append((name, value, rooms.music_in(name))))
    rooms.set_music_in("pc", "nova")
    assert heard == []
    rooms.set_music_in("pc", "feishin")
    rooms.set_music_in("pc", "feishin")
    rooms.set_music_in("pc", "nova")
    assert heard == [("pc", "feishin", "feishin"), ("pc", "nova", "nova")]


def test_a_listener_which_fails_does_not_stop_the_others_or_the_save(tmp_path, caplog):
    rooms = _rooms(tmp_path)
    heard = []

    def fails(name, value):
        raise RuntimeError("boom")

    rooms.on_music_in_change(fails)
    rooms.on_music_in_change(lambda name, value: heard.append(value))
    with caplog.at_level(logging.ERROR):
        rooms.set_music_in("pc", "feishin")
    assert heard == ["feishin"] and _rooms(tmp_path).music_in("pc") == "feishin"
    assert "boom" in caplog.text


def test_music_in_which_cant_be_saved_is_not_kept_or_announced(tmp_path, monkeypatch):
    from voice_assistant import satellite_rooms as rooms_module

    def refuse(path, data, indent=None):
        raise OSError("disk full")

    rooms = _rooms(tmp_path)
    monkeypatch.setattr(rooms_module, "save_json", refuse)
    heard = []
    rooms.on_music_in_change(lambda name, value: heard.append(value))
    with pytest.raises(OSError):
        rooms.set_music_in("pc", "feishin")
    assert rooms.music_in("pc") == "nova" and heard == []


def test_app_names_and_the_pc_are_saved_and_default_to_none(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    assert rooms.app_names("pc") == {} and rooms.pc_device("pc") is None and rooms.app_names("ghost") == {}
    rooms.set_app_names("pc", {"gta": "Grand Theft Auto V Enhanced"})
    rooms.set_pc_device("pc", "desk")
    for kept in (rooms, _rooms(tmp_path)):
        assert kept.app_names("pc") == {"gta": "Grand Theft Auto V Enhanced"} and kept.pc_device("pc") == "desk"
    rooms.set_pc_device("pc", None)
    assert _rooms(tmp_path).pc_device("pc") is None


def test_a_file_from_before_opens_things_and_odd_values_are_read_as_the_defaults(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": None, "machine": "pc"},
        "mac": {"push_to_talk": True, "area": None, "opens_things": "no", "app_names": ["x"], "pc_device": 4}}))
    rooms = _rooms(tmp_path)
    assert rooms.opens_things("pc") is True and rooms.app_names("pc") == {} and rooms.pc_device("pc") is None
    assert rooms.opens_things("mac") is True and rooms.app_names("mac") == {} and rooms.pc_device("mac") is None


def test_can_approve_is_on_only_for_a_pc_or_mac_set_up_first(tmp_path):
    rooms = _rooms(tmp_path)
    # Saying it approves, with nothing else set up to: the first way, so on.
    for name, machine in (("pc", "pc"), ("mac", "mac"), ("pi", "pi"), ("bare", None)):
        rooms.seen(name, True, machine=machine, approves=True, guarded=False)
    assert [rooms.can_approve(n) for n in ("pc", "mac", "pi", "bare")] == [True, True, False, False]
    assert rooms.can_approve("ghost") is False
    # Stored, not worked out from the machine, so it outlasts a restart as it was.
    assert _rooms(tmp_path).can_approve("pc") is True
    # A PC which never said it approves has no switch on.
    rooms.seen("older", True, machine="pc")
    assert rooms.can_approve("older") is False


def test_a_pc_first_saying_it_approves_once_a_way_is_set_up_is_off(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=True)
    assert rooms.can_approve("pc") is False and _rooms(tmp_path).can_approve("pc") is False
    # Unless told, it's taken as guarded: never on by mistake.
    rooms.seen("mac", True, machine="mac", approves=True)
    assert rooms.can_approve("mac") is False
    # Once stored, a later hello leaves it as it was, either way.
    rooms.set_can_approve("pc", True)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=True)
    assert rooms.can_approve("pc") is True
    rooms.seen("mac", True, machine="mac", approves=True, guarded=False)
    assert rooms.can_approve("mac") is False


def test_a_satellite_which_becomes_a_pc_is_stored_afresh(tmp_path):
    rooms = _rooms(tmp_path)
    # A Pi he switched on, whose hello now says it's a PC: anything with its password could say so.
    rooms.seen("study", True, machine="pi", approves=True, guarded=False)
    rooms.set_can_approve("study", True)
    rooms.seen("study", True, machine="pc", approves=True, guarded=True)
    assert rooms.can_approve("study") is False
    # The same, with nothing set up yet, is the first way, so on.
    rooms.seen("den", True, machine="linux", approves=True, guarded=False)
    rooms.seen("den", True, machine="mac", approves=True, guarded=False)
    assert rooms.can_approve("den") is True


def test_approving_is_each_kept_satellite_which_approves_and_may(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=False)
    rooms.seen("mac", True, machine="mac", approves=True, guarded=True)
    rooms.seen("pi", True, machine="pi")
    rooms.set_can_approve("pi", True)
    assert rooms.approving(["pc", "mac", "pi", "ghost"]) == ["pc"]
    # Only those which may connect are looked at.
    assert rooms.approving(["mac", "pi"]) == []


def test_can_approve_switch_outlasts_a_restart(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=False)
    rooms.seen("pi", True, machine="pi")
    rooms.set_can_approve("pc", False)
    rooms.set_can_approve("pi", True)
    again = _rooms(tmp_path)
    assert again.can_approve("pc") is False and again.can_approve("pi") is True


def test_approves_is_what_it_last_said(tmp_path):
    rooms = _rooms(tmp_path)
    assert rooms.approves("pc") is False
    rooms.seen("pc", True, machine="pc", approves=True)
    assert rooms.approves("pc") is True and _rooms(tmp_path).approves("pc") is True
    rooms.seen("pc", True, machine="pc")
    assert rooms.approves("pc") is False


def test_forget_approval_follows_the_first_set_up_rule_and_is_saved(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=False)
    rooms.forget_approval("pc", guarded=True)
    assert rooms.can_approve("pc") is False and _rooms(tmp_path).can_approve("pc") is False
    rooms.forget_approval("pc", guarded=False)
    assert rooms.can_approve("pc") is True and _rooms(tmp_path).can_approve("pc") is True
    # Removed, it's forgotten entirely, so its next hello stores it afresh.
    rooms.forget_approval("pc", None)
    again = _rooms(tmp_path)
    assert again.approves("pc") is False and again.can_approve("pc") is False
    again.seen("pc", True, machine="pc", approves=True, guarded=True)
    assert again.can_approve("pc") is False
    # One never seen is left for its hello.
    rooms.forget_approval("nowhere", guarded=False)
    assert "nowhere" not in json.loads((tmp_path / "satellite_rooms.json").read_text())


def test_forget_approval_never_lets_a_pi_approve(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("bedroom", False, machine="pi", approves=True)
    rooms.set_can_approve("bedroom", True)
    # Re-keyed with nothing set up, a Pi isn't let approve by the first set-up rule.
    rooms.forget_approval("bedroom", guarded=False)
    assert rooms.can_approve("bedroom") is False and _rooms(tmp_path).can_approve("bedroom") is False
    assert json.loads((tmp_path / "satellite_rooms.json").read_text())["bedroom"]["can_approve"] is None


def test_forget_approval_raises_when_it_cant_be_saved_but_is_off_in_memory(tmp_path, monkeypatch):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, machine="pc", approves=True, guarded=False)

    def refuse(path, data, indent=None):
        raise OSError("disk full")

    monkeypatch.setattr("voice_assistant.satellite_rooms.save_json", refuse)
    with pytest.raises(OSError):
        rooms.forget_approval("pc", guarded=True)
    assert rooms.can_approve("pc") is False


def test_an_older_file_reads_with_no_switch(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": None, "machine": "pc"},
        "odd": {"push_to_talk": True, "area": None, "machine": "pi", "approves": "yes", "can_approve": "no"}}))
    rooms = _rooms(tmp_path)
    # No switch stored is no, until its hello stores one.
    assert rooms.approves("pc") is False and rooms.can_approve("pc") is False
    assert rooms.approves("odd") is False and rooms.can_approve("odd") is False
    rooms.seen("pc", True, machine="pc", approves=True, guarded=False)
    assert rooms.can_approve("pc") is True


def test_a_shortcut_is_the_default_until_saved(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    # The same for a satellite nobody has seen, so the page and the state never have to ask whether it's known.
    assert rooms.shortcut("pc") == "ctrl+alt+n" and rooms.shortcut("ghost") == "ctrl+alt+n"


def test_a_saved_shortcut_is_kept_across_a_restart(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.set_shortcut("pc", "ctrl+shift+f5")
    assert rooms.shortcut("pc") == "ctrl+shift+f5"
    assert _rooms(tmp_path).shortcut("pc") == "ctrl+shift+f5"
    # The next hello keeps it.
    rooms.seen("pc", True, "pc", False)
    assert _rooms(tmp_path).shortcut("pc") == "ctrl+shift+f5"


def test_an_emptied_shortcut_stays_empty(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)
    rooms.set_shortcut("pc", "")
    # No shortcut is his choice, not the same as never having chosen.
    for kept in (rooms, _rooms(tmp_path)):
        assert kept.shortcut("pc") == ""


def test_a_shortcut_which_cant_be_saved_is_refused_and_not_kept(tmp_path, monkeypatch):
    from voice_assistant import satellite_rooms as rooms_module

    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc", True)

    def refuse(path, data, indent=None):
        raise OSError("disk full")

    monkeypatch.setattr(rooms_module, "save_json", refuse)
    with pytest.raises(OSError):
        rooms.set_shortcut("pc", "ctrl+alt+m")
    assert rooms.shortcut("pc") == "ctrl+alt+n"


def test_a_shortcut_in_a_file_which_isnt_one_is_read_as_the_default(tmp_path):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "pc": {"push_to_talk": True, "area": None, "shortcut": "ALT + Ctrl + M"},
        "mac": {"push_to_talk": True, "area": None, "shortcut": "banana"},
        "old": {"push_to_talk": True, "area": None, "shortcut": 7},
        "none": {"push_to_talk": True, "area": None, "shortcut": ""}}))
    rooms = _rooms(tmp_path)
    assert [rooms.shortcut(name) for name in ("pc", "mac", "old", "none")] == ["ctrl+alt+m", "ctrl+alt+n", "ctrl+alt+n", ""]


def test_a_mac_approves_by_the_pcs_rules(tmp_path):
    # 0037's rules, which a Mac follows as a PC does.
    rooms = _rooms(tmp_path)
    rooms.seen("mac", True, machine="mac", approves=True, guarded=False)
    assert rooms.can_approve("mac") is True and _rooms(tmp_path).can_approve("mac") is True
    assert rooms.approving(["mac"]) == ["mac"]
    # Set up once another way is: off, until he switches it on, and kept as stored after.
    rooms.seen("other", True, machine="mac", approves=True, guarded=True)
    assert rooms.can_approve("other") is False
    rooms.set_can_approve("other", True)
    rooms.seen("other", True, machine="mac", approves=True, guarded=True)
    assert rooms.can_approve("other") is True
    # One which stops saying it approves is not asked, whatever the switch.
    rooms.seen("mac", True, machine="mac")
    assert rooms.approving(["mac", "other"]) == ["other"]
    # Re-keyed, it follows the first set-up rule; removed, it's forgotten.
    rooms.forget_approval("other", guarded=True)
    assert rooms.can_approve("other") is False
    rooms.forget_approval("other", None)
    assert _rooms(tmp_path).approves("other") is False


def test_a_satellite_first_known_now_has_entity_ids_of_its_own_and_one_known_before_keeps_the_shared(tmp_path):
    # Home Assistant may already have the entities of one an earlier brain knew, under the shared ids a
    # dashboard reads, so only one first known now is named after itself - and stays so after a restart.
    (tmp_path / "satellite_rooms.json").write_text(json.dumps({
        "bedroom": {"push_to_talk": False, "area": "Bedroom", "machine": "pi"}}))
    rooms = _rooms(tmp_path)
    assert rooms.own_entity_ids("bedroom") is False
    rooms.seen("bedroom", False, "pi", True)
    rooms.seen("kitchen", False, "pi")
    rooms.set_called("study", ["Desk"])
    assert rooms.own_entity_ids("kitchen") is True and rooms.own_entity_ids("study") is True
    again = _rooms(tmp_path)
    assert (again.own_entity_ids("bedroom"), again.own_entity_ids("kitchen"), again.own_entity_ids("study")) == (
        False, True, True)


def test_with_a_rooms_file_which_cant_be_read_no_satellite_is_taken_as_new_to_home_assistant(tmp_path):
    # Every satellite it held may be in Home Assistant already.
    (tmp_path / "satellite_rooms.json").write_text("not json")
    rooms = _rooms(tmp_path)
    rooms.seen("bedroom", False, "pi")
    assert rooms.own_entity_ids("bedroom") is False and _rooms(tmp_path).own_entity_ids("bedroom") is False


# A phone which listens for its wake word only on a drive (27 Dec)

def test_a_phone_is_kept_as_pressed_to_talk_whatever_it_says_on_a_drive(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("phone", False, "phone")
    rooms.seen("pi", False, "pi")
    # A drive may end with nothing said - a flat battery - so it isn't kept as one which is always on.
    assert rooms.push_to_talk("phone") is True and rooms.push_to_talk("pi") is False
    assert _rooms(tmp_path).push_to_talk("phone") is True


def test_a_phone_on_a_drive_is_never_the_rooms_always_on_satellite(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.seen("pc", True, "pc")
    rooms.seen("phone", False, "phone")
    for name in ("pc", "phone"):
        rooms.set_area(name, "Study")
    assert rooms.always_on_in_room("pc", ["phone", "pc"]) is None
    rooms.seen("pi", False, "pi")
    rooms.set_area("pi", "Study")
    assert rooms.always_on_in_room("pc", ["phone", "pi", "pc"]) == "pi"


CAR = {"id": "00112233445566aa", "name": "Example Car"}


def test_a_phones_bluetooth_devices_and_the_car_chosen_are_kept(tmp_path):
    rooms = _rooms(tmp_path)
    assert rooms.bluetooth("phone") == [] and rooms.car("phone") == ""
    rooms.set_bluetooth("phone", [CAR])
    rooms.set_car("phone", CAR["id"])

    again = _rooms(tmp_path)
    assert again.bluetooth("phone") == [CAR] and again.car("phone") == CAR["id"]
    assert again.bluetooth("pi") == [] and again.car("pi") == ""
    # Unpaired for a moment, or sent with Bluetooth off, the choice stands until another is made.
    again.set_bluetooth("phone", [])
    assert again.bluetooth("phone") == [] and again.car("phone") == CAR["id"]
    again.set_car("phone", "")
    assert _rooms(tmp_path).car("phone") == ""


def test_bluetooth_devices_are_given_as_a_copy_and_saved_only_when_they_change(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.set_bluetooth("phone", [CAR])
    rooms.bluetooth("phone")[0]["name"] = "Another"
    assert rooms.bluetooth("phone") == [CAR]
    path = tmp_path / "satellite_rooms.json"
    path.unlink()
    rooms.set_bluetooth("phone", [CAR])
    assert not path.exists()


def test_a_removed_phones_bluetooth_devices_and_car_are_forgotten_on_the_disk_too(tmp_path):
    rooms = _rooms(tmp_path)
    rooms.forget_bluetooth("phone")  # nothing is known of it, and nothing is made up
    assert not (tmp_path / "satellite_rooms.json").exists()
    rooms.set_bluetooth("phone", [CAR])
    rooms.set_car("phone", CAR["id"])
    rooms.forget_bluetooth("phone")
    assert rooms.bluetooth("phone") == [] and rooms.car("phone") == ""
    assert "Example" not in (tmp_path / "satellite_rooms.json").read_text()


def test_bluetooth_devices_which_cant_be_saved_are_logged_without_their_names(tmp_path, monkeypatch, caplog):
    rooms = _rooms(tmp_path)

    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("voice_assistant.satellite_rooms.save_json", full)
    with caplog.at_level(logging.DEBUG):
        rooms.set_bluetooth("phone", [CAR])
    assert "disk full" in caplog.text and "Example" not in caplog.text
    # Kept meanwhile, as the phone only says it as it connects.
    assert rooms.bluetooth("phone") == [CAR]


@pytest.mark.parametrize("odd", [None, "x", 7, {"id": "a"}, [7], [{"id": "a"}], [{"id": 1, "name": "x"}]])
def test_odd_bluetooth_devices_or_car_in_the_file_are_none_not_a_lost_file(tmp_path, odd):
    (tmp_path / "satellite_rooms.json").write_text(json.dumps(
        {"phone": {"push_to_talk": True, "area": "Hall", "bluetooth": odd, "car": [odd]}}))
    rooms = _rooms(tmp_path)
    assert (rooms.bluetooth("phone"), rooms.car("phone"), rooms.area("phone")) == ([], "", "Hall")
