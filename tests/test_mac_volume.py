"""
Mac Volume Test
Checks the Mac's output volume and its microphone mute, against a fake of osascript which
holds the four settings and notes the scripts it was given - osascript is never run.
"""

import ctypes
import json
import os
import re
import types

import pytest

from voice_assistant import mac_volume
from voice_assistant.mac_volume import MacAudio
from voice_assistant.pc_volume import CantBeMuted, SystemVolume


class FakeOsascript:
    """
    Holds `get volume settings`' four values, and changes them as `set volume` scripts say. Its
    input volume is the default input's, as AppleScript's is: given the Mac's inputs, whichever
    of them is the default at each script.
    """

    def __init__(self, output=44, input=75, muted=False, inputs=None):
        self.settings = {"output volume": output, "input volume": input, "alert volume": 100,
                         "output muted": muted}
        self.inputs = inputs
        self.scripts = []

    def __call__(self, script):
        self.scripts.append(script)
        if self.inputs is not None:
            self.settings["input volume"] = self.inputs.volumes[self.inputs.default]
        if script == "get volume settings":
            return ", ".join(f"{key}:{'missing value' if value is None else str(value).lower()}"
                             for key, value in self.settings.items())
        if script == "set volume with output muted":
            self.settings["output muted"] = True
        elif script == "set volume without output muted":
            self.settings["output muted"] = False
        else:
            match = re.fullmatch(r"set volume (output|input) volume (\d+)", script)
            assert match, script
            self.settings[f"{match.group(1)} volume"] = int(match.group(2))
            if self.inputs is not None and match.group(1) == "input":
                self.inputs.volumes[self.inputs.default] = int(match.group(2))
        return ""


class FakeInputs:
    """
    Stands in for MacDevices: the Mac's inputs by UID, each with its volume in percent (None for
    one with no volume to set), which of them is the default, and which are away.
    """

    def __init__(self, **volumes):
        self.volumes = volumes
        self.default = next(iter(volumes))
        self.away = set()
        self.calls = []

    def default_input(self):
        return self.default

    def _there(self, uid):
        if uid in self.away or uid not in self.volumes:
            raise OSError("That sound device isn't there now")
        if self.volumes[uid] is None:
            raise OSError("The input has no volume to set")

    def input_volume(self, uid):
        self.calls.append(("read", uid))
        self._there(uid)
        return self.volumes[uid] / 100

    def set_input_volume(self, uid, level):
        self.calls.append(("set", uid))
        self._there(uid)
        self.volumes[uid] = round(level * 100)


def _read(path):
    with open(path) as f:
        return json.load(f)


def volume(fake, tmp_path):
    # With no Core Audio to ask, as anywhere but a Mac: the microphone is the unnamed one, "".
    return SystemVolume(backend=lambda: MacAudio(run=fake, level_file=str(tmp_path / "level.json")))


def named(inputs, tmp_path, **settings):
    """The Mac's volume over these inputs, with the fake osascript acting on whichever is the default."""
    fake = FakeOsascript(inputs=inputs, **settings)
    system = SystemVolume(backend=lambda: MacAudio(run=fake, level_file=str(tmp_path / "level.json"),
                                                   devices=lambda: inputs))
    return system, fake


def test_settings_are_read():
    text = "output volume:44, input volume:75, alert volume:100, output muted:false"
    assert mac_volume.parse_settings(text) == {"output volume": 44, "input volume": 75, "alert volume": 100,
                                               "output muted": False}


def test_missing_value_is_none():
    parsed = mac_volume.parse_settings("output volume:missing value, input volume:30, alert volume:100, "
                                       "output muted:true")
    assert parsed["output volume"] is None and parsed["output muted"] is True


def test_output_level_and_mute(tmp_path):
    fake = FakeOsascript()
    system = volume(fake, tmp_path)
    assert system.change(level=40) == {"level": 40, "muted": False}
    assert system.change(mute=True)["muted"] is True
    assert "set volume output volume 40" in fake.scripts and "set volume with output muted" in fake.scripts
    assert system.change(mute=False)["muted"] is False
    assert "set volume without output muted" in fake.scripts


def test_the_microphone_mute_is_input_volume_zero(tmp_path):
    fake = FakeOsascript(input=75)
    system = volume(fake, tmp_path)
    assert system.mute_microphone(True) == ("", True)
    assert fake.settings["input volume"] == 0 and system.microphone_muted() is True
    assert system.mute_microphone(False) == ("", False)
    assert fake.settings["input volume"] == 75


def test_the_level_before_a_mute_survives_a_restart(tmp_path):
    fake = FakeOsascript(input=60)
    path = str(tmp_path / "level.json")
    MacAudio(run=fake, level_file=path).microphone().set_mute(True)
    assert _read(path) == {"levels": {"": 60}, "level": 60, "level_of": ""}
    MacAudio(run=fake, level_file=path).microphone().set_mute(False)
    assert fake.settings["input volume"] == 60 and not os.path.exists(path)


def test_muting_twice_keeps_the_level_before_the_first(tmp_path):
    fake = FakeOsascript(input=60)
    mic = MacAudio(run=fake, level_file=str(tmp_path / "level.json")).microphone()
    mic.set_mute(True)
    mic.set_mute(True)
    mic.set_mute(False)
    assert fake.settings["input volume"] == 60


def test_an_unmute_with_nothing_saved_uses_the_restore_level(tmp_path):
    fake = FakeOsascript(input=0)
    system = volume(fake, tmp_path)
    assert system.microphone_muted() is True
    system.mute_microphone(False)
    assert fake.settings["input volume"] == mac_volume.RESTORE_INPUT == 75


def test_a_press_opens_a_muted_microphone(tmp_path):
    fake = FakeOsascript(input=50)
    system = volume(fake, tmp_path)
    system.mute_microphone(True)
    assert system.unmute_microphone_if_muted() == ("", True)
    assert system.unmute_microphone_if_muted() == ("", False)
    assert fake.settings["input volume"] == 50


def test_an_output_with_no_volume_is_an_error(tmp_path):
    system = volume(FakeOsascript(output=None), tmp_path)
    with pytest.raises(OSError):
        system.change()


def test_run_script_failure_and_timeout_are_oserror(monkeypatch):
    import subprocess

    def failing(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "osascript")

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired("osascript", mac_volume.SCRIPT_WAIT)

    for fake in (failing, slow):
        monkeypatch.setattr(mac_volume.subprocess, "run", fake)
        with pytest.raises(OSError):
            mac_volume.run_script("get volume settings")


def test_run_script_gives_osascripts_output(monkeypatch):
    seen = {}

    def fake(command, **kwargs):
        seen.update(command=command, timeout=kwargs["timeout"])
        return subprocess_result("output volume:1\n")

    class subprocess_result:
        def __init__(self, stdout):
            self.stdout = stdout

    monkeypatch.setattr(mac_volume.subprocess, "run", fake)
    assert mac_volume.run_script("get volume settings") == "output volume:1"
    assert seen == {"command": ["osascript", "-e", "get volume settings"], "timeout": mac_volume.SCRIPT_WAIT}


def test_an_unmute_of_a_microphone_which_is_on_leaves_its_level(tmp_path):
    fake = FakeOsascript(input=40)
    path = tmp_path / "level.json"
    path.write_text('{"level": 90}')
    system = volume(fake, tmp_path)
    assert system.mute_microphone(False) == ("", False)
    assert fake.settings["input volume"] == 40 and not path.exists()
    assert not any(script.startswith("set volume input") for script in fake.scripts)


def test_a_level_which_cant_be_saved_still_mutes(tmp_path, monkeypatch):
    fake = FakeOsascript(input=60)

    def refuse(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(mac_volume.storage, "save_json", refuse)
    system = volume(fake, tmp_path)
    assert system.mute_microphone(True) == ("", True) and fake.settings["input volume"] == 0
    system.mute_microphone(False)
    assert fake.settings["input volume"] == mac_volume.RESTORE_INPUT


def test_a_change_reads_the_settings_once_before_it_writes(tmp_path):
    fake = FakeOsascript()
    volume(fake, tmp_path).change(level=30)
    # Once as the backend is made, once for the job's read of the result; none for the set.
    assert fake.scripts.count("get volume settings") <= 3


def test_a_script_is_given_less_time_than_a_job():
    from voice_assistant import pc_volume

    assert 2 * mac_volume.SCRIPT_WAIT < pc_volume.JOB_WAIT


# A microphone has a name, its Core Audio UID: Nova's mute is of the input which was the default
# then, and it is put back by that name whichever input is the default by now.

def test_the_default_microphone_is_named_by_its_uid(tmp_path):
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "AirPods:input": 50})
    system, fake = named(inputs, tmp_path)
    assert system.microphone() == ("BuiltInMicrophoneDevice", False)
    assert system.mute_microphone(True) == ("BuiltInMicrophoneDevice", True)
    assert inputs.volumes["BuiltInMicrophoneDevice"] == 0
    assert _read(tmp_path / "level.json")["levels"] == {"BuiltInMicrophoneDevice": 60}
    # The default input goes through AppleScript, as ever: Core Audio is only asked its name.
    assert "set volume input volume 0" in fake.scripts and inputs.calls == []


def test_a_muted_microphone_is_put_back_by_name_while_another_is_the_default(tmp_path):
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "AirPods:input": 50})
    system, fake = named(inputs, tmp_path)
    system.mute_microphone(True)
    # AirPods connect: theirs is the default input, at its own volume.
    inputs.default = "AirPods:input"
    assert system.microphone() == ("AirPods:input", False)
    assert system.mute_microphone(True) == ("AirPods:input", True)
    assert inputs.volumes == {"BuiltInMicrophoneDevice": 0, "AirPods:input": 0}
    assert _read(tmp_path / "level.json")["levels"] == {"BuiltInMicrophoneDevice": 60, "AirPods:input": 50}
    # Each is put back to its own level: the default by AppleScript, the other through Core Audio.
    fake.scripts.clear()
    assert system.unmute_microphones(["BuiltInMicrophoneDevice", "AirPods:input"]) == {
        "BuiltInMicrophoneDevice": True, "AirPods:input": True}
    assert inputs.volumes == {"BuiltInMicrophoneDevice": 60, "AirPods:input": 50}
    assert ("set", "BuiltInMicrophoneDevice") in inputs.calls and ("set", "AirPods:input") not in inputs.calls
    assert "set volume input volume 50" in fake.scripts
    assert not (tmp_path / "level.json").exists()


def test_a_microphone_which_is_away_keeps_its_level_until_it_is_back(tmp_path):
    inputs = FakeInputs(**{"AirPods:input": 50, "BuiltInMicrophoneDevice": 60})
    system, _ = named(inputs, tmp_path)
    system.mute_microphone(True)
    # Back in their case: gone, at 0 as Nova left them.
    inputs.away.add("AirPods:input")
    inputs.default = "BuiltInMicrophoneDevice"
    assert system.unmute_microphones(["AirPods:input"]) == {"AirPods:input": None}
    assert _read(tmp_path / "level.json")["levels"] == {"AirPods:input": 50}
    with pytest.raises(OSError):
        system.mute_microphone(False, device="AirPods:input")
    inputs.away.clear()
    assert system.unmute_microphones(["AirPods:input"]) == {"AirPods:input": True}
    assert inputs.volumes["AirPods:input"] == 50 and not (tmp_path / "level.json").exists()


def test_a_microphone_with_no_volume_core_audio_can_set_waits_until_it_is_the_default(tmp_path):
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "USB:input": 40})
    system, _ = named(inputs, tmp_path)
    system.mute_microphone(True)
    inputs.default = "USB:input"

    def refuse(uid, level):
        raise OSError("The input's volume can't be set")

    inputs.set_input_volume = refuse
    # Still muted, its level still kept, and said as not reached, so it stays owed.
    assert system.unmute_microphones(["BuiltInMicrophoneDevice"]) == {"BuiltInMicrophoneDevice": None}
    assert inputs.volumes["BuiltInMicrophoneDevice"] == 0
    # The default again: AppleScript puts it back.
    inputs.default = "BuiltInMicrophoneDevice"
    assert system.unmute_microphones(["BuiltInMicrophoneDevice"]) == {"BuiltInMicrophoneDevice": True}
    assert inputs.volumes["BuiltInMicrophoneDevice"] == 60


def test_a_default_input_with_no_volume_cant_be_muted(tmp_path):
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "AirPods:input": None})
    system, _ = named(inputs, tmp_path)
    inputs.default = "AirPods:input"
    # Said as that, not as a look which failed: it is there, named, and has no mute.
    with pytest.raises(CantBeMuted):
        system.microphone()
    with pytest.raises(CantBeMuted):
        system.mute_microphone(True)
    assert system.microphones() == [("AirPods:input", None)]


def test_a_script_which_fails_is_not_taken_for_an_input_with_no_volume(tmp_path):
    def failing(script):
        raise OSError("osascript failed (TimeoutExpired)")

    system = SystemVolume(backend=lambda: MacAudio(run=failing, level_file=str(tmp_path / "level.json"),
                                                   devices=lambda: FakeInputs(**{"BuiltInMicrophoneDevice": 60})))
    with pytest.raises(OSError) as raised:
        system.microphones()
    assert not isinstance(raised.value, CantBeMuted)


# An update taken back in its first minutes lands, in the middle of a mute, on the code from
# before microphones had names, which reads one number from this file and nothing else.

def level_as_the_code_before_reads_it(path):
    """
    What the code before this puts the default input back to as the hour ends: the file's
    "level" if it is a number above 0 and no more than 100, else 75.
    """
    try:
        kept = _read(path)
    except (OSError, ValueError):
        return 75
    level = kept.get("level") if isinstance(kept, dict) else None
    if isinstance(level, (int, float)) and not isinstance(level, bool) and 0 < level <= 100:
        return round(level)
    return 75


def test_the_default_microphones_level_is_also_kept_where_the_code_before_looks_for_it(tmp_path):
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "AirPods:input": 50, "USB:input": 40})
    system, _ = named(inputs, tmp_path)
    path = tmp_path / "level.json"
    system.mute_microphone(True)
    # Its own level, not the 75 which a file with no "level" gives.
    assert level_as_the_code_before_reads_it(path) == 60
    assert _read(path) == {"levels": {"BuiltInMicrophoneDevice": 60}, "level": 60,
                           "level_of": "BuiltInMicrophoneDevice"}
    # AirPods arrive and are muted too: they are the default one the code before would put back.
    inputs.default = "AirPods:input"
    system.mute_microphone(True)
    assert level_as_the_code_before_reads_it(path) == 50 and _read(path)["level_of"] == "AirPods:input"
    # One which is not the default, muted by its name, is kept and changes nothing of that.
    system.mute_microphone(True, device="USB:input")
    assert _read(path) == {"levels": {"BuiltInMicrophoneDevice": 60, "AirPods:input": 50, "USB:input": 40},
                           "level": 50, "level_of": "AirPods:input"}
    # Another one back on leaves it; the default one back on takes it away with its own level.
    system.mute_microphone(False, device="USB:input")
    assert level_as_the_code_before_reads_it(path) == 50
    system.mute_microphone(False)
    assert _read(path) == {"levels": {"BuiltInMicrophoneDevice": 60}}


def test_the_copy_kept_for_the_code_before_is_never_read_back_as_a_microphones_own(tmp_path):
    # Only a file with no "levels" at all is an older Nova's, whose one level names no microphone.
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "USB:input": 0})
    system, _ = named(inputs, tmp_path)
    system.mute_microphone(True)
    # Found at 0 with nothing kept for it: the restore level, not the built-in one's 60.
    assert system.unmute_microphones(["USB:input"]) == {"USB:input": True}
    assert inputs.volumes["USB:input"] == mac_volume.RESTORE_INPUT
    # And putting that one back did not take the built-in one's level, or its copy, with it.
    assert _read(tmp_path / "level.json") == {"levels": {"BuiltInMicrophoneDevice": 60}, "level": 60,
                                              "level_of": "BuiltInMicrophoneDevice"}


def test_the_level_an_older_nova_kept_is_the_named_microphones(tmp_path):
    # Updated in the middle of a mute: the file names no microphone, and neither does the hour.
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 0})
    (tmp_path / "level.json").write_text('{"level": 55}')
    system, _ = named(inputs, tmp_path)
    assert system.unmute_microphones([""]) == {"": True}
    assert inputs.volumes["BuiltInMicrophoneDevice"] == 55 and not (tmp_path / "level.json").exists()
    # And by its name, once the satellite has written the name in.
    inputs.volumes["BuiltInMicrophoneDevice"] = 0
    (tmp_path / "level.json").write_text('{"level": 55}')
    assert system.unmute_microphones(["BuiltInMicrophoneDevice"]) == {"BuiltInMicrophoneDevice": True}
    assert inputs.volumes["BuiltInMicrophoneDevice"] == 55 and not (tmp_path / "level.json").exists()


def test_without_core_audio_the_microphone_is_unnamed_and_said_once(tmp_path, caplog):
    def no_core_audio():
        raise OSError("no such framework")

    fake = FakeOsascript(input=60)
    system = SystemVolume(backend=lambda: MacAudio(run=fake, level_file=str(tmp_path / "level.json"),
                                                   devices=no_core_audio))
    assert system.mute_microphone(True) == ("", True)
    assert system.microphone() == ("", True)
    assert system.unmute_microphones([""]) == {"": True}
    assert fake.settings["input volume"] == 60
    assert caplog.text.count("Couldn't ask Core Audio which microphone is the default") == 1
    # Only the default one can be reached: a named one stays as it is, and is said so.
    assert system.unmute_microphones(["AirPods:input"]) == {"AirPods:input": None}


# MacDevices against fakes of the two frameworks, called as ctypes calls them: every argument is
# what the real function would be given.

def four(code):
    return int.from_bytes(code.encode("ascii"), "big")


class FakeFrameworks:
    """
    Core Audio's property calls and Core Foundation's strings, over a table of devices:
    {id: {"uid": text, "volumes": {element: 0 to 1}, "settable": bool}}.
    """

    # CFString's type, as CFStringGetTypeID gives it here, and the type of anything else.
    STRING, OTHER = 7, 18

    def __init__(self, devices, default_input=0, default_output=0):
        self.devices = devices
        self.default_input, self.default_output = default_input, default_output
        self.strings = {}
        self.released = []
        # The selectors answered with fewer bytes than were asked for, and the handles which
        # aren't strings, for the tests of an answer Core Audio shouldn't give.
        self.short = set()
        self.not_strings = set()
        self.reads = []
        self.audio = types.SimpleNamespace(
            AudioObjectHasProperty=lambda *args: self.has(*args),
            AudioObjectIsPropertySettable=lambda *args: self.settable(*args),
            AudioObjectGetPropertyData=lambda *args: self.get(*args),
            AudioObjectSetPropertyData=lambda *args: self.set(*args))
        self.foundation = types.SimpleNamespace(
            CFStringCreateWithCString=lambda *args: self.create(*args),
            CFStringGetCString=lambda *args: self.read(*args),
            CFGetTypeID=lambda handle: self.OTHER if handle in self.not_strings else self.STRING,
            CFStringGetTypeID=lambda: self.STRING,
            CFRelease=lambda *args: self.released.append(args[0]))

    def load(self, path):
        return {mac_volume.MacDevices.AUDIO: self.audio, mac_volume.MacDevices.FOUNDATION: self.foundation}[path]

    def _string(self, text):
        handle = 0x7000 + len(self.strings)
        self.strings[handle] = text
        return handle

    def create(self, allocator, text, encoding):
        assert allocator is None and encoding == 0x08000100
        return self._string(text.decode("utf-8"))

    def read(self, handle, buffer, size, encoding):
        assert encoding == 0x08000100 and size == len(buffer)
        self.reads.append(handle)
        buffer.value = self.strings[handle].encode("utf-8")
        return 1

    def _volume(self, device, address):
        where = (address.selector, address.scope) == (four("volm"), four("inpt"))
        return self.devices[device]["volumes"] if where and device in self.devices else {}

    def has(self, device, address):
        return int(address._obj.element in self._volume(device, address._obj))

    def settable(self, device, address, answer):
        answer._obj.value = int(self.devices[device]["settable"])
        return 0

    def get(self, target, address, qualifier_size, qualifier, size, value):
        address = address._obj
        assert size._obj.value == ctypes.sizeof(value._obj)
        if address.selector in self.short:
            # Fewer bytes than the value has: the rest is whatever was there.
            size._obj.value -= 2
        if target == 1 and address.scope == four("glob") and address.element == 0:
            if address.selector == four("dIn "):
                value._obj.value = self.default_input
                return 0
            if address.selector == four("dOut"):
                value._obj.value = self.default_output
                return 0
            if address.selector == four("uidd"):
                assert qualifier_size == ctypes.sizeof(ctypes.c_void_p)
                wanted = self.strings[qualifier._obj.value]
                value._obj.value = next((id for id, device in self.devices.items() if device["uid"] == wanted), 0)
                return 0
        if target in self.devices and (address.selector, address.scope, address.element) == (four("uid "),
                                                                                              four("glob"), 0):
            value._obj.value = self._string(self.devices[target]["uid"])
            return 0
        volumes = self._volume(target, address)
        if address.element in volumes:
            value._obj.value = volumes[address.element]
            return 0
        # kAudioHardwareUnknownPropertyError, 'who?'.
        return four("who?")

    def set(self, target, address, qualifier_size, qualifier, size, value):
        address = address._obj
        assert size == 4 and qualifier is None and address.element in self._volume(target, address)
        self.devices[target]["volumes"][address.element] = value._obj.value
        return 0


def frameworks():
    return FakeFrameworks({
        71: {"uid": "BuiltInMicrophoneDevice", "volumes": {0: 0.5}, "settable": True},
        82: {"uid": "USB:two-channels", "volumes": {1: 0.25, 2: 0.75}, "settable": True},
        93: {"uid": "AirPods:input", "volumes": {}, "settable": False},
        64: {"uid": "BuiltInSpeakerDevice", "volumes": {}, "settable": False},
    }, default_input=71, default_output=64)


def test_core_audio_names_the_default_input_and_output_and_releases_each_string():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    assert devices.default_input() == "BuiltInMicrophoneDevice"
    assert devices.default_output() == "BuiltInSpeakerDevice"
    # Each UID's CFString is the caller's to release.
    assert sorted(fake.released) == sorted(fake.strings)
    fake.default_input = 0
    with pytest.raises(OSError):
        devices.default_input()


def test_core_audio_reads_and_sets_a_named_inputs_volume_on_its_main_control():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    assert devices.input_volume("BuiltInMicrophoneDevice") == 0.5
    devices.set_input_volume("BuiltInMicrophoneDevice", 0)
    assert fake.devices[71]["volumes"] == {0: 0.0}
    devices.set_input_volume("BuiltInMicrophoneDevice", 1.4)
    assert fake.devices[71]["volumes"] == {0: 1.0}
    # The UID given as the qualifier was Nova's own string each time, and released.
    assert sorted(fake.released) == sorted(fake.strings)


def test_core_audio_uses_each_channels_control_where_there_is_no_main_one():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    # The loudest of them: at 0 only when every channel is.
    assert devices.input_volume("USB:two-channels") == 0.75
    devices.set_input_volume("USB:two-channels", 0)
    assert fake.devices[82]["volumes"] == {1: 0.0, 2: 0.0} and devices.input_volume("USB:two-channels") == 0


def test_core_audio_says_when_an_input_is_away_or_has_no_volume_it_can_set():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    with pytest.raises(OSError, match="isn't there now"):
        devices.input_volume("Headset:gone")
    with pytest.raises(OSError, match="no volume to set"):
        devices.input_volume("AirPods:input")
    with pytest.raises(OSError, match="no volume to set"):
        devices.set_input_volume("AirPods:input", 0.5)
    fake.devices[71]["settable"] = False
    with pytest.raises(OSError, match="can't be set"):
        devices.set_input_volume("BuiltInMicrophoneDevice", 0.5)
    assert fake.devices[71]["volumes"] == {0: 0.5}


class RecordingFramework:
    """A framework whose every function is a stand-in which keeps the argtypes and restype it is given."""

    def __init__(self):
        self.functions = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self.functions.setdefault(name, lambda *arguments: 0)


def test_core_audio_declares_each_function_as_its_header_does():
    # The fakes above are plain Python, which never reads a declaration; ctypes reads nothing
    # else. One wrong word here is not a test which fails but the app ending on his Mac: a
    # restype left off CFStringCreateWithCString cuts its pointer to 32 bits, and CFRelease of
    # that ends the process, in the microphone watch, every two seconds. So each is pinned by
    # name against AudioHardware.h, AudioHardwareBase.h, CFString.h and CFBase.h: OSStatus a
    # 32-bit int, Boolean an unsigned char, AudioObjectID and CFStringEncoding a UInt32, CFIndex
    # a long, CFTypeID an unsigned long, and every reference a pointer.
    audio, foundation = RecordingFramework(), RecordingFramework()
    devices = mac_volume.MacDevices(load={mac_volume.MacDevices.AUDIO: audio,
                                          mac_volume.MacDevices.FOUNDATION: foundation}.__getitem__)
    c_void_p, c_uint32, c_int32, c_ubyte = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32, ctypes.c_ubyte

    # AudioObjectPropertyAddress: three UInt32, selector, scope and element in that order.
    Address = devices._Address
    assert ctypes.sizeof(Address) == 12
    assert list(Address._fields_) == [("selector", c_uint32), ("scope", c_uint32), ("element", c_uint32)]
    address = ctypes.POINTER(Address)

    expected = {
        audio: {
            # Boolean AudioObjectHasProperty(AudioObjectID, const AudioObjectPropertyAddress*)
            "AudioObjectHasProperty": ([c_uint32, address], c_ubyte),
            # OSStatus AudioObjectIsPropertySettable(AudioObjectID, const Address*, Boolean* outIsSettable)
            "AudioObjectIsPropertySettable": ([c_uint32, address, ctypes.POINTER(c_ubyte)], c_int32),
            # OSStatus AudioObjectGetPropertyData(AudioObjectID, const Address*, UInt32 inQualifierDataSize,
            #                                     const void* inQualifierData, UInt32* ioDataSize, void* outData)
            "AudioObjectGetPropertyData": ([c_uint32, address, c_uint32, c_void_p, ctypes.POINTER(c_uint32), c_void_p],
                                           c_int32),
            # OSStatus AudioObjectSetPropertyData(AudioObjectID, const Address*, UInt32, const void*,
            #                                     UInt32 inDataSize, const void* inData): the size by value here.
            "AudioObjectSetPropertyData": ([c_uint32, address, c_uint32, c_void_p, c_uint32, c_void_p], c_int32),
        },
        foundation: {
            # CFStringRef CFStringCreateWithCString(CFAllocatorRef, const char*, CFStringEncoding)
            "CFStringCreateWithCString": ([c_void_p, ctypes.c_char_p, c_uint32], c_void_p),
            # Boolean CFStringGetCString(CFStringRef, char* buffer, CFIndex bufferSize, CFStringEncoding)
            "CFStringGetCString": ([c_void_p, ctypes.c_char_p, ctypes.c_long, c_uint32], c_ubyte),
            # CFTypeID CFGetTypeID(CFTypeRef); CFTypeID CFStringGetTypeID(void); void CFRelease(CFTypeRef)
            "CFGetTypeID": ([c_void_p], ctypes.c_ulong),
            "CFStringGetTypeID": ([], ctypes.c_ulong),
            "CFRelease": ([c_void_p], None),
        },
    }
    for framework, functions in expected.items():
        # Every function it took from the framework is one of these, and each of these was taken.
        assert sorted(framework.functions) == sorted(functions)
        for name, (argtypes, restype) in functions.items():
            function = framework.functions[name]
            assert list(function.argtypes) == argtypes, name
            assert function.restype is restype, name


# What Core Audio shouldn't answer, but might: each is refused as a "couldn't", never used.

def test_core_audio_refuses_an_answer_which_isnt_the_size_asked_for():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    fake.short = {four("dIn ")}
    with pytest.raises(OSError, match="size"):
        devices.default_input()
    # A UID which came short is never read as a string: half a pointer is no pointer.
    fake.short = {four("uid ")}
    with pytest.raises(OSError, match="size"):
        devices.default_input()
    assert fake.reads == []
    fake.short = {four("volm")}
    with pytest.raises(OSError, match="size"):
        devices.input_volume("BuiltInMicrophoneDevice")


def test_core_audio_refuses_a_uid_which_isnt_a_string_and_still_releases_it():
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    fake.not_strings = {0x7000}
    with pytest.raises(OSError, match="isn't a string"):
        devices.default_input()
    assert fake.reads == [] and fake.released == [0x7000]


@pytest.mark.parametrize("volume", [7.5, -0.25, float("nan")])
def test_core_audio_refuses_a_volume_which_isnt_0_to_1(volume):
    fake = frameworks()
    devices = mac_volume.MacDevices(load=fake.load)
    fake.devices[71]["volumes"] = {0: volume}
    with pytest.raises(OSError, match="0 to 1"):
        devices.input_volume("BuiltInMicrophoneDevice")


def test_core_audio_with_a_call_missing_leaves_the_microphone_unnamed_and_the_mute_working(tmp_path, caplog):
    fake = frameworks()
    del fake.audio.AudioObjectIsPropertySettable
    osascript = FakeOsascript(input=60)
    system = SystemVolume(backend=lambda: MacAudio(run=osascript, level_file=str(tmp_path / "level.json"),
                                                   devices=lambda: mac_volume.MacDevices(load=fake.load)))
    assert system.mute_microphone(True) == ("", True) and osascript.settings["input volume"] == 0
    assert system.unmute_microphones([""]) == {"": True} and osascript.settings["input volume"] == 60
    assert caplog.text.count("Couldn't ask Core Audio which microphone is the default") == 1


def test_a_named_input_whose_volume_doesnt_change_when_set_is_said_as_not_reached(tmp_path):
    # Core Audio said yes and the level stayed at 0: taken at its word, the microphone would be
    # counted as back on, its level forgotten, and nothing would ever put it right.
    inputs = FakeInputs(**{"BuiltInMicrophoneDevice": 60, "AirPods:input": 50})
    system, _ = named(inputs, tmp_path)
    system.mute_microphone(True)
    inputs.default = "AirPods:input"
    inputs.set_input_volume = lambda uid, level: None
    assert system.unmute_microphones(["BuiltInMicrophoneDevice"]) == {"BuiltInMicrophoneDevice": None}
    assert _read(tmp_path / "level.json")["levels"] == {"BuiltInMicrophoneDevice": 60}
    # And a mute which didn't take is a "couldn't", not a mute.
    inputs.volumes["BuiltInMicrophoneDevice"] = 60
    with pytest.raises(OSError, match="didn't change"):
        system.mute_microphone(True, device="BuiltInMicrophoneDevice")


def test_off_a_mac_core_audio_cant_be_loaded():
    with pytest.raises(OSError):
        mac_volume.MacDevices()


# One slow osascript as Nova starts (a login, a busy Mac) took the volume, both mutes and the
# hour's timer away until Nova was restarted: nothing is run as the volume is made now.

def test_the_macs_volume_is_made_without_running_a_script(tmp_path):
    fake = FakeOsascript()
    system = volume(fake, tmp_path)
    assert system.available is True and fake.scripts == []


def test_a_first_script_which_takes_too_long_fails_that_call_alone(tmp_path):
    fake = FakeOsascript(input=60)
    scripts = []

    def slow_once(script):
        scripts.append(script)
        if len(scripts) == 1:
            # As run_script says a script which passed SCRIPT_WAIT.
            raise OSError("osascript failed (TimeoutExpired)")
        return fake(script)

    system = SystemVolume(backend=lambda: MacAudio(run=slow_once, level_file=str(tmp_path / "level.json")))
    assert system.available is True
    with pytest.raises(OSError):
        system.change()
    assert system.change() == {"level": 44, "muted": False}
    assert system.mute_microphone(True) == ("", True) and fake.settings["input volume"] == 0
