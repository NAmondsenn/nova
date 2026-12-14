"""Tests for the Mac's power words, done by the Mac itself - nothing here runs pmset or osascript."""

import logging
import subprocess

import pytest

from voice_assistant import mac_power


class FakeRun:
    """Stands in for subprocess.run, keeping each command and how it was run - or raising as told."""

    def __init__(self, fails=None):
        self.commands = []
        self.fails = fails

    def __call__(self, command, **how):
        self.commands.append((command, how))
        if self.fails is not None:
            raise self.fails
        return subprocess.CompletedProcess(command, 0)


def _never_lock():
    raise AssertionError("the screen was locked")


@pytest.mark.parametrize("kind, command", [
    ("sleep", ["pmset", "sleepnow"]),
    ("screen_off", ["pmset", "displaysleepnow"]),
    ("off", ["osascript", "-e", 'tell application "System Events" to shut down']),
    ("restart", ["osascript", "-e", 'tell application "System Events" to restart']),
])
def test_each_kind_runs_its_command(kind, command):
    run = FakeRun()
    mac_power.act(kind, run=run, lock=_never_lock)
    assert run.commands == [(command, {"check": True, "timeout": 10})]


def test_lock_locks_the_screen_and_runs_nothing():
    run, locked = FakeRun(), []
    mac_power.act("lock", run=run, lock=lambda: locked.append(True))
    assert locked == [True] and run.commands == []


def test_lock_falls_back_to_display_sleep():
    def refused():
        raise OSError("login.framework isn't there")

    run = FakeRun()
    mac_power.act("lock", run=run, lock=refused)
    assert run.commands == [(["pmset", "displaysleepnow"], {"check": True, "timeout": 10})]


def test_a_refused_shut_down_raises():
    # macOS refusing Nova the Automation of System Events: osascript fails, and that's passed on.
    refused = subprocess.CalledProcessError(1, ["osascript"])
    with pytest.raises(subprocess.CalledProcessError):
        mac_power.act("off", run=FakeRun(fails=refused))
    with pytest.raises(subprocess.TimeoutExpired):
        mac_power.act("sleep", run=FakeRun(fails=subprocess.TimeoutExpired(["pmset"], 10)))


def test_another_kind_is_refused():
    run = FakeRun()
    for kind in ("on", "status", "", None):
        with pytest.raises(ValueError):
            mac_power.act(kind, run=run, lock=_never_lock)
    assert run.commands == []


def test_may_control_asks_system_events_something_harmless():
    run = FakeRun()
    assert mac_power.may_control(run=run) is True
    # A question System Events itself answers, so macOS checks the permission - "get name" is answered without it.
    assert run.commands == [(["osascript", "-e", 'tell application "System Events" to count processes'],
                             {"check": True, "timeout": 3, "capture_output": True})]
    assert mac_power.CHECK_WAIT < 5
    # Refused Automation, or osascript missing: not allowed.
    for fails in (subprocess.CalledProcessError(1, ["osascript"]), FileNotFoundError("osascript")):
        assert mac_power.may_control(run=FakeRun(fails=fails)) is False


def test_a_look_which_runs_out_of_time_is_no_answer_and_not_a_refusal(caplog):
    # A slow start of System Events, or macOS's own prompt still up, was told as a permission
    # he hadn't given - which he may well have.
    with caplog.at_level(logging.INFO):
        assert mac_power.may_control(run=FakeRun(fails=subprocess.TimeoutExpired(["osascript"], 3))) is None
    assert "System Events didn't answer within 3 seconds whether Nova may tell it what to do" in caplog.text
    assert "may not" not in caplog.text

    # A refusal is logged with macOS's own number for it, where osascript gave one, and nothing else of what it said.
    caplog.clear()
    refused = subprocess.CalledProcessError(1, ["osascript"], stderr=b"32:37: execution error: Not authorised to "
                                            b"send Apple events to System Events. (-1743)\n")
    assert mac_power.may_control(run=FakeRun(fails=refused)) is False
    assert "Nova may not tell System Events what to do (CalledProcessError, -1743)" in caplog.text
    assert "Apple events" not in caplog.text


def test_the_microphone_pane_is_opened_by_its_address():
    # The menu's line saying macOS won't let Nova have the microphone opens where it is allowed.
    run = FakeRun()
    mac_power.open_pane("microphone", run=run)
    assert run.commands == [(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"],
                             {"check": True, "timeout": 10, "capture_output": True})]
    mac_power.open_pane("login_items", run=run)
    assert run.commands[1][0] == ["open", "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"]
    del run.commands[1]
    # A pane Nova doesn't know opens nothing, and a failure to open is passed on.
    with pytest.raises(KeyError):
        mac_power.open_pane("camera", run=run)
    assert len(run.commands) == 1
    with pytest.raises(subprocess.CalledProcessError):
        mac_power.open_pane("microphone", run=FakeRun(fails=subprocess.CalledProcessError(1, ["open"])))


def test_the_kinds_are_the_protocols():
    from voice_assistant.protocol import POWER_KINDS
    assert POWER_KINDS == ("sleep", "lock", "screen_off", "off", "restart")
