"""
Mac Main Test
Checks how the satellite shares a Mac with AppKit: work handed to the main thread comes back
or gives up in time, and run() makes the satellite on its own thread, stops it on a signal,
passes on a reopen and returns how it ended. AppKit itself is never reached: the main
thread's posting and its loop are fakes, so this runs anywhere.
"""

import os
import signal
import threading
import time

import pytest

from voice_assistant import mac_main
from voice_assistant.config import ConfigError


def test_on_main_runs_at_once_on_the_main_thread(monkeypatch):
    posted = []
    monkeypatch.setattr(mac_main, "_is_main", lambda: True)
    monkeypatch.setattr(mac_main, "_post", posted.append)

    assert mac_main.on_main(lambda: 42) == 42
    assert posted == []


def test_on_main_hands_the_work_over_and_waits(monkeypatch):
    ran_on = []
    monkeypatch.setattr(mac_main, "_is_main", lambda: False)
    monkeypatch.setattr(mac_main, "_post", lambda work: threading.Thread(target=work).start())

    def work():
        ran_on.append(threading.current_thread())
        return "done"

    def fails():
        raise KeyError("no such thing")

    assert mac_main.on_main(work) == "done"
    assert ran_on[0] is not threading.current_thread()
    with pytest.raises(KeyError):
        mac_main.on_main(fails)


def test_on_main_gives_up_after_its_wait(monkeypatch):
    posted = []
    monkeypatch.setattr(mac_main, "_is_main", lambda: False)
    monkeypatch.setattr(mac_main, "_post", posted.append)
    ran = []

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        mac_main.on_main(lambda: ran.append(1), wait=0.1)
    assert time.monotonic() - started < 0.5
    # Run late, the work which was given up on is dropped rather than done.
    posted[0]()
    assert ran == []


class FakeLoop:
    """The main thread's loop: calls tick until stopped, after an optional first step."""

    def __init__(self, first=None):
        self.first = first
        self.started = False
        self.stopped = threading.Event()

    def start(self, tick, reopen):
        self.started = True
        if self.first:
            self.first(reopen)
        deadline = time.monotonic() + 5
        while not self.stopped.is_set() and time.monotonic() < deadline:
            tick()
            time.sleep(0.01)

    def stop(self):
        self.stopped.set()


class FakeSatellite:
    """A satellite which runs until stopped, then exits with the code it was given."""

    def __init__(self, code=None):
        self.code = code
        self.running = threading.Event()
        self.stopped = threading.Event()
        self.stop_codes = []

    def run(self):
        self.running.set()
        if self.code is not None:
            raise SystemExit(self.code)
        self.stopped.wait(5)
        raise SystemExit(self.stop_codes[0] if self.stop_codes else 99)

    def stop(self, code=0):
        self.stop_codes.append(code)
        self.stopped.set()


def test_run_gives_the_satellites_exit_code():
    made_on = []
    satellite = FakeSatellite(code=10)

    def make():
        made_on.append(threading.current_thread())
        return satellite

    loop = FakeLoop()
    assert mac_main.run(make, loop=loop) == 10
    assert made_on[0] is not threading.main_thread()
    assert made_on[0].name == "satellite"
    assert loop.started and loop.stopped.is_set()


def test_run_gives_one_when_the_satellite_cannot_be_made():
    def make():
        raise ConfigError("no brain address")

    loop = FakeLoop()
    assert mac_main.run(make, loop=loop) == 1
    assert loop.stopped.is_set()


def test_a_signal_stops_the_satellite():
    satellite = FakeSatellite()
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)

    def first(reopen):
        assert satellite.running.wait(5)
        os.kill(os.getpid(), signal.SIGTERM)

    assert mac_main.run(lambda: satellite, loop=FakeLoop(first)) == 0
    assert satellite.stop_codes == [0]
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


def test_reopen_reaches_the_satellite():
    satellite = FakeSatellite()
    reopened = []

    def first(reopen):
        assert satellite.running.wait(5)
        reopen()
        satellite.stop(0)

    assert mac_main.run(lambda: satellite, on_reopen=reopened.append, loop=FakeLoop(first)) == 0
    assert reopened == [satellite]
