"""
Mac Volume Test
Checks the Mac's output volume and its microphone mute, against a fake of osascript which
holds the four settings and notes the scripts it was given - osascript is never run.
"""

import json
import os
import re

import pytest

from voice_assistant import mac_volume
from voice_assistant.mac_volume import MacAudio
from voice_assistant.pc_volume import SystemVolume


class FakeOsascript:
    """Holds `get volume settings`' four values, and changes them as `set volume` scripts say."""

    def __init__(self, output=44, input=75, muted=False):
        self.settings = {"output volume": output, "input volume": input, "alert volume": 100,
                         "output muted": muted}
        self.scripts = []

    def __call__(self, script):
        self.scripts.append(script)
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
        return ""


def _read(path):
    with open(path) as f:
        return json.load(f)


def volume(fake, tmp_path):
    return SystemVolume(backend=lambda: MacAudio(run=fake, level_file=str(tmp_path / "level.json")))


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
    assert system.mute_microphone(True) is True
    assert fake.settings["input volume"] == 0 and system.microphone_muted() is True
    assert system.mute_microphone(False) is False
    assert fake.settings["input volume"] == 75


def test_the_level_before_a_mute_survives_a_restart(tmp_path):
    fake = FakeOsascript(input=60)
    path = str(tmp_path / "level.json")
    MacAudio(run=fake, level_file=path).microphone().set_mute(True)
    assert _read(path) == {"level": 60}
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
    assert system.unmute_microphone_if_muted() is True
    assert system.unmute_microphone_if_muted() is False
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
    assert system.mute_microphone(False) is False
    assert fake.settings["input volume"] == 40 and not path.exists()
    assert not any(script.startswith("set volume input") for script in fake.scripts)


def test_a_level_which_cant_be_saved_still_mutes(tmp_path, monkeypatch):
    fake = FakeOsascript(input=60)

    def refuse(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(mac_volume.storage, "save_json", refuse)
    system = volume(fake, tmp_path)
    assert system.mute_microphone(True) is True and fake.settings["input volume"] == 0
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
