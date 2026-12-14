"""
Mac Main Test
Checks how the satellite shares a Mac with AppKit: work handed to the main thread comes back
or gives up in time, and run() makes the satellite on its own thread, stops it on a signal,
passes on a reopen and returns how it ended. AppKit itself is never reached: the main
thread's posting and its loop are fakes, so this runs anywhere.
"""

import logging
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


def test_a_signal_on_a_mac_stops_the_satellite_as_quit_does():
    # Activity Monitor's Quit sends the satellite SIGTERM alone, not macOS's request to end:
    # it exits with terminate_code (QUIT_CODE), so the launcher doesn't start it again.
    satellite = FakeSatellite()

    def first(reopen):
        assert satellite.running.wait(5)
        os.kill(os.getpid(), signal.SIGTERM)

    assert mac_main.run(lambda: satellite, loop=FakeLoop(first), terminate_code=10) == 10
    assert satellite.stop_codes == [10]


def test_reopen_reaches_the_satellite():
    satellite = FakeSatellite()
    reopened = []

    def first(reopen):
        assert satellite.running.wait(5)
        reopen()
        satellite.stop(0)

    assert mac_main.run(lambda: satellite, on_reopen=reopened.append, loop=FakeLoop(first)) == 0
    assert reopened == [satellite]


def test_on_main_takes_work_finished_just_as_its_wait_ends(monkeypatch):
    monkeypatch.setattr(mac_main, "_is_main", lambda: False)
    posted = []
    monkeypatch.setattr(mac_main, "_post", posted.append)

    class LateEvent(threading.Event):
        """An event whose wait times out, but only once the work has in fact finished."""

        def wait(self, timeout=None):
            posted[0]()
            return False

    monkeypatch.setattr(mac_main.threading, "Event", LateEvent)
    assert mac_main.on_main(lambda: "made it", wait=0.1) == "made it"


def test_run_gives_one_when_the_loop_fails():
    satellite = FakeSatellite()

    class BrokenLoop(FakeLoop):
        def start(self, tick, reopen):
            assert satellite.running.wait(5)
            raise RuntimeError("no window server")

    assert mac_main.run(lambda: satellite, loop=BrokenLoop()) == 1
    # The satellite is asked to stop rather than left running behind the error.
    assert satellite.stop_codes == [1]


class FakeApp:
    """NSApplication's stop: and replyToApplicationShouldTerminate:."""

    def __init__(self):
        self.calls = []

    def stop_(self, sender):
        self.calls.append("stop")

    def replyToApplicationShouldTerminate_(self, answer):
        self.calls.append(("reply", answer))


def test_a_request_to_terminate_is_answered_once_the_satellite_stops():
    satellite = FakeSatellite()
    app = FakeApp()

    class TerminatingLoop(mac_main._AppKitLoop):
        """AppKit's loop with its app a fake, asked to terminate as logging out does."""

        def start(self, tick, reopen):
            self._app = app
            assert satellite.running.wait(5)
            self._should_terminate()
            deadline = time.monotonic() + 5
            while not app.calls and time.monotonic() < deadline:
                tick()
                time.sleep(0.01)

    assert mac_main.run(lambda: satellite, loop=TerminatingLoop()) == 0
    assert satellite.stop_codes == [0]
    assert app.calls == [("reply", True)]


def test_macos_asking_the_app_to_end_is_told_to_the_satellite_before_it_is_stopped():
    # A log out or a shut down is the user's Quit; a signal alone (an update, a deploy) isn't.
    satellite = FakeSatellite()
    app = FakeApp()
    order = []
    real_stop = satellite.stop
    satellite.stop = lambda code=0: (order.append(f"stop {code}"), real_stop(code))[1]

    class TerminatingLoop(mac_main._AppKitLoop):
        def start(self, tick, reopen):
            self._app = app
            assert satellite.running.wait(5)
            self._should_terminate()
            deadline = time.monotonic() + 5
            while not app.calls and time.monotonic() < deadline:
                tick()
                time.sleep(0.01)

    assert mac_main.run(lambda: satellite, loop=TerminatingLoop(terminate_code=10), terminate_code=10,
                        on_terminate=lambda made: order.append(("quit", made is satellite))) == 10
    assert order == [("quit", True), "stop 10"]


def test_a_signal_alone_isnt_told_to_the_satellite_as_macos_ending_the_app():
    satellite = FakeSatellite()
    told = []

    def first(reopen):
        assert satellite.running.wait(5)
        os.kill(os.getpid(), signal.SIGTERM)

    for loop in (FakeLoop(first), mac_main._AppKitLoop(terminate_code=10)):
        if isinstance(loop, mac_main._AppKitLoop):
            # AppKit's own loop, with no request from macOS: started and stopped as the fake is.
            fake = FakeLoop(first)
            loop.start, loop.stop = fake.start, fake.stop
        satellite.__init__()
        assert mac_main.run(lambda: satellite, loop=loop, terminate_code=10, on_terminate=told.append) == 10
        assert satellite.stop_codes == [10] and told == []


class StubbornSatellite(FakeSatellite):
    """A satellite which doesn't stop when asked, as one stuck in something which can't end - until the test lets it."""

    def __init__(self):
        super().__init__()
        self.let_go = threading.Event()

    def run(self):
        self.running.set()
        self.let_go.wait(10)
        raise SystemExit(self.stop_codes[0] if self.stop_codes else 99)

    def stop(self, code=0):
        self.stop_codes.append(code)


def test_macos_is_told_to_go_ahead_ten_seconds_after_it_asked_whatever_the_satellite_is_doing(monkeypatch, caplog):
    # Nothing bounded the wait: a satellite which never stopped never let macOS log out or shut
    # down, which it then gave up, saying an app had stopped it.
    assert mac_main.STOP_WAIT == 10
    monkeypatch.setattr(mac_main, "STOP_WAIT", 0.3)
    satellite = StubbornSatellite()
    app = FakeApp()
    times = {}

    class TerminatingLoop(mac_main._AppKitLoop):
        def start(self, tick, reopen):
            self._app = app
            assert satellite.running.wait(5)
            times["asked"] = time.monotonic()
            self._should_terminate()
            deadline = time.monotonic() + 3
            while not app.calls and time.monotonic() < deadline:
                tick()
                time.sleep(0.01)
            times["answered"] = time.monotonic()
            # A few more looks, as AppKit's timer goes on firing until the process has ended.
            for _ in range(5):
                tick()
            # AppKit would end the process here: the test lets the satellite go instead.
            satellite.let_go.set()

    with caplog.at_level(logging.WARNING):
        assert mac_main.run(lambda: satellite, loop=TerminatingLoop(terminate_code=10), terminate_code=10) == 10
    # Asked to stop as ever, and macOS answered yes, once, when the wait ran out and no sooner.
    assert satellite.stop_codes == [10]
    assert app.calls == [("reply", True)]
    assert 0.3 <= times["answered"] - times["asked"] < 2
    said = [record.getMessage() for record in caplog.records if "macOS asked Nova to end" in record.getMessage()]
    assert said == ["The satellite hadn't stopped 0.3 seconds after macOS asked Nova to end, so macOS is told to "
                    "go ahead without it"]


def test_a_request_to_terminate_is_answered_only_once():
    # tick goes on calling stop until AppKit ends the process: macOS is told only once.
    loop = mac_main._AppKitLoop()
    app = FakeApp()
    loop._app = app
    loop._terminating = True
    loop.stop()
    loop.stop()
    loop.stop()
    assert app.calls == [("reply", True)]


def test_macos_ending_the_app_exits_with_the_terminate_code(monkeypatch):
    # AppKit's own exit is 0, which the launcher takes for a satellite to start again: a log
    # out or Activity Monitor's Quit would have Nova back two seconds later.
    exits = []
    monkeypatch.setattr(mac_main, "_exit", exits.append)
    mac_main._AppKitLoop(terminate_code=10)._will_terminate()
    assert exits == [10]


def test_run_gives_appkits_loop_the_terminate_code(monkeypatch):
    made = []

    class Loop(FakeLoop):
        def __init__(self, terminate_code=0):
            super().__init__()
            made.append(terminate_code)
            self.stop()

    monkeypatch.setattr(mac_main, "_AppKitLoop", Loop)
    assert mac_main.run(lambda: FakeSatellite(code=0), terminate_code=10) == 0
    assert made == [10]
