"""
Press Test
Checks the local listener a push-to-talk satellite is pressed through: that it takes
one request and refuses everything else, before anything is called. It's a real server
on a free port of this machine's loopback address.
"""

import http.client
import socket
import threading
import time

import pytest

from voice_assistant import press
from voice_assistant.press import PRESS_DEBOUNCE, PressListener


@pytest.fixture
def listener():
    presses = []
    made = PressListener(0, lambda: presses.append(time.monotonic()))
    made.presses = presses
    made.start()
    yield made
    made.close()


def ask(listener, method="POST", path="/press", headers="default", host=None):
    """Sends one request, and returns the status it got."""
    if headers == "default":
        headers = {"X-Nova-Press": "1"}
    headers = dict(headers)
    connection = http.client.HTTPConnection("127.0.0.1", listener.port, timeout=5)
    try:
        # putrequest, so the Host is this test's to say.
        connection.putrequest(method, path, skip_host=True)
        connection.putheader("Host", host or f"127.0.0.1:{listener.port}")
        for name, value in headers.items():
            connection.putheader(name, value)
        connection.putheader("Content-Length", "0")
        connection.endheaders()
        return connection.getresponse().status
    finally:
        connection.close()


def test_a_post_with_the_header_presses(listener):
    assert ask(listener) == 204
    assert len(listener.presses) == 1


def test_open_calls_on_open(listener):
    opened = []
    listener._on_open = lambda: opened.append(threading.current_thread() is not threading.main_thread())
    assert ask(listener, path="/open") == 204
    # On the listener's thread, like a press, and no press counted.
    assert opened == [True]
    assert listener.presses == []


def test_open_without_the_header_is_refused(listener):
    opened = []
    listener._on_open = lambda: opened.append(1)
    assert ask(listener, path="/open", headers={}) == 403
    assert ask(listener, path="/open", headers={"X-Nova-Press": "0"}) == 403
    assert ask(listener, path="/open", host=f"evil.example:{listener.port}") == 403
    assert ask(listener, "GET", "/open") in (403, 404, 405)
    assert opened == []


def test_open_with_nothing_to_open_is_refused(listener):
    # The listener of a satellite which has no page to open, as the fixture's has none.
    assert ask(listener, path="/open") == 403
    assert listener.presses == []


def test_press_still_works_beside_open():
    opened, presses = [], []
    made = PressListener(0, lambda: presses.append(1), lambda: opened.append(1))
    made.start()
    try:
        assert ask(made, path="/open") == 204
        assert ask(made, path="/press") == 204
        assert ask(made, path="/open") == 204
        # Opening twice is not a bounce: each asks for a window.
        assert opened == [1, 1] and presses == [1]
    finally:
        made.close()


@pytest.fixture
def ending():
    """A listener which can be asked to end Nova, noting each time it is and on which thread."""
    ended, presses = [], []
    made = PressListener(0, lambda: presses.append(1),
                         on_quit=lambda: ended.append(threading.current_thread() is not threading.main_thread()))
    made.ended, made.presses = ended, presses
    made.start()
    yield made
    made.close()


def test_asked_to_end_with_this_runs_key_it_ends_on_the_listeners_thread(ending):
    # On the listener's own thread, so it is done even while the satellite's main loop is stuck.
    assert ask(ending, path="/quit", headers={"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key}) == 204
    assert ending.ended == [True] and ending.presses == []


def test_asked_to_end_without_this_runs_key_nothing_ends(ending, caplog):
    # Anything on the computer can reach the port, another account's programs among them: only
    # one which can read this account's own files has the key, and the key is this run's alone.
    other = PressListener(0, lambda: None, on_quit=lambda: None)
    with caplog.at_level("WARNING"):
        for headers in ({"X-Nova-Press": "1"}, {"X-Nova-Press": "1", "X-Nova-Quit": ""},
                        {"X-Nova-Press": "1", "X-Nova-Quit": "0" * 64},
                        {"X-Nova-Press": "1", "X-Nova-Quit": other.quit_key},
                        {"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key.upper()},
                        {"X-Nova-Quit": ending.quit_key}):
            assert ask(ending, path="/quit", headers=headers) == 403
    assert ask(ending, path="/quit", headers={"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key},
               host=f"evil.example:{ending.port}") == 403
    assert ask(ending, "GET", "/quit", headers={"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key}) in (403, 405)
    assert ending.ended == [] and ending.presses == []
    # Said, as it is never Nova's own helper which gets it wrong.
    assert "A request to end Nova was refused" in caplog.text
    assert ending.quit_key not in caplog.text and other.quit_key not in caplog.text


def test_requests_to_end_nova_refused_again_and_again_are_logged_once(ending, caplog):
    # Whatever else on the computer is posting them can't fill the log.
    with caplog.at_level("WARNING"):
        for _ in range(5):
            assert ask(ending, path="/quit", headers={"X-Nova-Press": "1", "X-Nova-Quit": "0" * 64}) == 403
    assert caplog.text.count("A request to end Nova was refused") == 1


def test_asked_to_end_for_good_with_this_runs_key_it_ends_as_a_removal(ending):
    # Nova's removal from a PC: the same ask and the same key, saying Nova isn't coming back.
    removed = []
    ending._on_removal = lambda: removed.append(1)
    headers = {"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key, "X-Nova-For-Good": "1"}
    assert ask(ending, path="/quit", headers=headers) == 204
    assert removed == [1] and ending.ended == []
    # Any other value is the plain ask, as an update's is.
    assert ask(ending, path="/quit", headers=dict(headers, **{"X-Nova-For-Good": "0"})) == 204
    assert removed == [1] and ending.ended == [True]


def test_asked_to_end_for_good_without_this_runs_key_nothing_ends(ending):
    removed = []
    ending._on_removal = lambda: removed.append(1)
    for headers in ({"X-Nova-Press": "1", "X-Nova-For-Good": "1"},
                    {"X-Nova-Press": "1", "X-Nova-Quit": "0" * 64, "X-Nova-For-Good": "1"}):
        assert ask(ending, path="/quit", headers=headers) == 403
    assert removed == [] and ending.ended == []


def test_a_listener_with_no_removal_to_call_ends_as_an_update_asks(ending):
    # Never refused for it: whoever asked has the key, and an end is what they asked for.
    headers = {"X-Nova-Press": "1", "X-Nova-Quit": ending.quit_key, "X-Nova-For-Good": "1"}
    assert ask(ending, path="/quit", headers=headers) == 204
    assert ending.ended == [True]


def test_a_removal_is_passed_on_from_what_the_listener_was_made_with():
    removed = []
    made = PressListener(0, lambda: None, on_quit=lambda: None, on_removal=lambda: removed.append(1))
    made.start()
    try:
        headers = {"X-Nova-Press": "1", "X-Nova-Quit": made.quit_key, "X-Nova-For-Good": "1"}
        assert ask(made, path="/quit", headers=headers) == 204
    finally:
        made.close()
    assert removed == [1]


def test_each_run_has_a_key_of_its_own_and_one_with_nothing_to_end_has_none(listener):
    keys = {PressListener(0, lambda: None, on_quit=lambda: None).quit_key for _ in range(3)}
    assert len(keys) == 3 and all(len(key) == 64 for key in keys)
    # The fixture's listener was given nothing to end, so it can't be asked, whatever is sent.
    assert listener.quit_key is None
    assert ask(listener, path="/quit", headers={"X-Nova-Press": "1", "X-Nova-Quit": "None"}) == 403


def test_without_the_header_nothing_happens(listener):
    assert ask(listener, headers={}) == 403
    assert ask(listener, headers={"X-Nova-Press": "0"}) == 403
    assert listener.presses == []


def test_a_foreign_host_is_refused(listener):
    assert ask(listener, host=f"evil.example:{listener.port}") == 403
    assert ask(listener, host="evil.example") == 403
    assert ask(listener, host="127.0.0.1:1") == 403
    assert listener.presses == []


def test_other_paths_and_methods_are_refused(listener):
    assert ask(listener, "GET", "/press") in (403, 404, 405)
    assert ask(listener, "POST", "/other") in (403, 404, 405)
    assert ask(listener, "POST", "/press/more") in (403, 404, 405)
    assert ask(listener, "POST", "/press?x=1") in (403, 404, 405)
    assert ask(listener, "OPTIONS", "/press") in (403, 404, 405)
    assert ask(listener, "PUT", "/press") in (403, 404, 405)
    assert ask(listener, "FOO", "/press") in (403, 404, 405, 501)
    assert listener.presses == []


def test_presses_close_together_count_once(listener):
    assert ask(listener) == 204
    time.sleep(0.1)
    # Answered like any other, so a key's script isn't told something went wrong.
    assert ask(listener) == 204
    assert len(listener.presses) == 1
    time.sleep(PRESS_DEBOUNCE)
    assert ask(listener) == 204
    assert len(listener.presses) == 2


def test_it_listens_on_loopback_only(listener):
    assert listener._server.server_address[0] == "127.0.0.1"


def test_a_press_which_fails_is_answered_500_and_the_next_still_counts(caplog):
    calls = []

    def on_press():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("Broken")

    made = PressListener(0, on_press)
    made.start()
    try:
        with caplog.at_level("ERROR"):
            assert ask(made) == 500
        assert "A press failed" in caplog.text
        time.sleep(PRESS_DEBOUNCE)
        assert ask(made) == 204
        assert len(calls) == 2
    finally:
        made.close()


def test_the_port_is_the_one_bound_and_close_frees_it():
    made = PressListener(0, lambda: None)
    made.start()
    port = made.port
    assert port != 0
    made.close()
    # Closed twice, or never started, is fine - and the port can be had again.
    made.close()
    PressListener(0, lambda: None).close()
    again = PressListener(port, lambda: None)
    again.start()
    try:
        assert again.port == port
    finally:
        again.close()


def test_a_port_which_stays_taken_raises_after_five_tries_a_second_apart(listener, monkeypatch):
    waits = []
    monkeypatch.setattr(press.time, "sleep", waits.append)
    with pytest.raises(OSError):
        PressListener(listener.port, lambda: None).start()
    assert waits == [1.0] * 4


def test_a_port_freed_while_its_tried_for_is_had(monkeypatch):
    # A satellite started again at once, whose last run's port isn't free yet, gets it
    # rather than failing and being started again, and again.
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            taken.close()

    monkeypatch.setattr(press.time, "sleep", wait)
    again = PressListener(port, lambda: None)
    try:
        again.start()
        assert waits == [1.0, 1.0] and again.port == port
        assert ask(again) == 204
    finally:
        again.close()
        taken.close()


def test_it_stops_answering_once_closed(listener):
    port = listener.port
    listener.close()
    with pytest.raises(OSError):
        http.client.HTTPConnection("127.0.0.1", port, timeout=1).request("POST", "/press")


def test_the_press_runs_on_the_listeners_thread(listener):
    seen = []
    listener._on_press = lambda: seen.append(threading.current_thread() is not threading.main_thread())
    ask(listener)
    assert seen == [True]



class _SpySocket:
    """Takes the options a server sets before it binds, and binds nothing."""

    def __init__(self):
        self.options = []
        self.bound = None

    def setsockopt(self, level, name, value):
        self.options.append((level, name, value))

    def bind(self, address):
        self.bound = address

    def getsockname(self):
        return self.bound


def _bound(monkeypatch, windows):
    """The options a listener's server sets, as on Windows or not - whichever this machine is."""
    monkeypatch.setattr(press, "_on_windows", lambda: windows)
    # Windows only has it, so it's made up here.
    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", -5, raising=False)
    server = press._Server((press.ADDRESS, 0), press._Handler, bind_and_activate=False)
    server.socket.close()
    server.socket = _SpySocket()
    server.server_bind()
    return server.socket.options


def test_on_windows_the_port_cant_be_shared(monkeypatch):
    # SO_REUSEADDR there lets a second socket bind a port which is in use, so presses
    # would go to whichever of them Windows picks. Linux can't be tested for this, but
    # the options which are set can be.
    options = _bound(monkeypatch, windows=True)
    assert (socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1) in options
    assert all(name != socket.SO_REUSEADDR for level, name, value in options)


def test_elsewhere_the_port_can_be_had_again_at_once_after_a_restart(monkeypatch):
    # Where reusing the address only gets past connections still closing, which is all
    # a restart needs.
    options = _bound(monkeypatch, windows=False)
    assert (socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) in options
    assert all(name != socket.SO_EXCLUSIVEADDRUSE for level, name, value in options)
