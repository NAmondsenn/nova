"""Tests for the satellite's connection to its brain, against a fake brain on a real socket."""

import logging
import re
import select
import socket
import struct
import threading
import time

import pytest

from voice_assistant import paths, protocol, satellite_link
from voice_assistant.config import ConfigError
from voice_assistant.satellite_link import SatelliteLink, Stream

PASSWORD = "hunter2"


class FakeBrain:
    """
    A listening socket which admits satellites, or refuses them, as told - and once it
    has admitted one, reads what it sends, unless told not to.
    """

    def __init__(self, refuse=False, answer_pings=True, host="127.0.0.1", reading=True):
        self.host = host
        self.listener = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
        try:
            self.listener.bind((host, 0))
        except OSError:
            self.listener.close()
            raise
        if not reading:
            # Small, so the satellite's sends fill the connection quickly. Set on the
            # listener, so each connection it accepts starts with it.
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        self.refuse = refuse
        # The hellos it refused.
        self.refused = []
        self.answer_pings = answer_pings
        self.reading = reading
        self.hellos = []
        self.received = []
        # Each message whole, with its audio.
        self.messages = []
        self.streams = []
        self.accepted = 0
        self.closed = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def address(self):
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"

    def _accept(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            self.accepted += 1
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        stream = sock.makefile("rwb")
        self.streams.append((sock, stream))
        try:
            if self.refuse:
                self.refused.append(protocol.receive(stream)[0])
                protocol.send(stream, "refused")
                sock.close()
                return
            self.hellos.append(protocol.admit(stream, lambda name: PASSWORD))
            if not self.reading:
                self.closed.wait(10)
                return
            while True:
                message, payload = protocol.receive(stream)
                self.received.append(message["type"])
                self.messages.append((message, payload))
                if message["type"] == "ping" and self.answer_pings:
                    protocol.send(stream, "pong")
        except (OSError, protocol.ProtocolError, protocol.Refused):
            pass

    def say(self, kind, **fields):
        sock, stream = self.streams[-1]
        protocol.send(stream, kind, **fields)

    def drop_everyone(self):
        for sock, _ in self.streams:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def close(self):
        self.closed.set()
        self.listener.close()
        self.drop_everyone()


def wait_for(condition, seconds=5):
    # Counted in loops, not read from a clock, as a test may patch the link's clock.
    for _ in range(int(seconds / 0.01)):
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(satellite_link, "SOCKET_TIMEOUT", 0.05)
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 0.02)
    monkeypatch.setattr(satellite_link, "RETRY_LONGEST", 0.08)
    # Next to nothing, so a test of a sleep isn't kept waiting: the tests of the wait set their own.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 0.01)


@pytest.fixture
def make():
    made = []

    def make(address, password=PASSWORD, unclean=True, **extra):
        events, messages = [], []
        link = SatelliteLink(address, "bedroom", "pi", password, 48000, unclean,
                             lambda message, payload: messages.append((message["type"], payload)),
                             events.append, **extra)
        made.append(link)
        return link, events, messages

    yield make
    for link in made:
        link.stop()


@pytest.fixture
def brain():
    brain = FakeBrain()
    yield brain
    brain.close()


@pytest.fixture
def asleep(monkeypatch):
    """
    Puts the computer to sleep for so many seconds, as the link's two clocks show it: the one
    which counts time asleep runs on, and the steady one stops, as on a Mac - or runs on too
    with counted=True, as on Windows. Awake, both keep real time - and asleep.awake(seconds)
    has that many more seconds pass awake, as far as anything which only counts them can tell:
    the steady clock alone moves on, so no wait has overrun and nothing was slept through.
    """
    ahead = {"through": 0.0, "steady": 0.0}
    # Not raising: a link from before it looked for sleep has no such clock, and sleeps on.
    monkeypatch.setattr(satellite_link, "_through_sleep", lambda: time.time() + ahead["through"], raising=False)
    monkeypatch.setattr(satellite_link, "monotonic", lambda: time.monotonic() + ahead["steady"])

    def asleep(seconds, counted=False):
        ahead["through"] += seconds
        if counted:
            ahead["steady"] += seconds

    def awake(seconds):
        ahead["steady"] += seconds

    asleep.awake = awake
    return asleep


def test_the_link_says_its_spotify_speaker_each_time_it_connects(brain, make):
    link, events, messages = make(brain.address, speaker="Bedroom Pi")
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["speaker"] for hello in brain.hellos] == ["Bedroom Pi", "Bedroom Pi"]


def test_the_link_sends_push_to_talk_in_hello(brain, make):
    link, events, messages = make(brain.address, push_to_talk=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["push_to_talk"] for hello in brain.hellos] == [True, True]


def test_the_link_says_the_machine_and_notes_in_hello(brain, make):
    link, events, messages = make(brain.address, machine="pc", saves_notes=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [(hello["machine"], hello["saves_notes"]) for hello in brain.hellos] == [("pc", True)] * 2


def test_the_link_says_it_has_media_controls_each_time_it_connects(brain, make):
    link, events, messages = make(brain.address, media_controls=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["media_controls"] for hello in brain.hellos] == [True, True]


def test_the_link_says_it_opens_things_and_has_system_volume_each_time_it_connects(brain, make):
    link, events, messages = make(brain.address, opens=True, system_volume=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [(hello["opens"], hello["system_volume"]) for hello in brain.hellos] == [(True, True)] * 2


def test_approves_reaches_the_hello(brain, make):
    link, events, messages = make(brain.address, approves=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["approves"] for hello in brain.hellos] == [True, True]


def test_the_link_says_it_drives_feishin_each_time_it_connects(brain, make):
    link, events, messages = make(brain.address, feishin=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["feishin"] for hello in brain.hellos] == [True, True]


def test_the_link_says_it_knows_conversations_each_time_it_connects(brain, make):
    link, events, messages = make(brain.address, conversations=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert [hello["conversations"] for hello in brain.hellos] == [True, True]


def test_the_link_connects_and_reports_it(brain, make):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True] and len(brain.hellos) == 1)
    assert link.connected
    assert len(brain.hellos[0].pop("nonces")) == 2
    assert brain.hellos == [{"name": "bedroom", "hostname": "pi", "sample_rate": 48000, "unclean": True,
                             "speaker": None, "push_to_talk": False, "machine": None,
                             "saves_notes": False, "media_controls": False, "opens": False,
                             "system_volume": False, "approves": False, "conversations": False,
                             "fresh": True, "slept": False, "wake_word": None, "wake_stand_in": False,
                             "checks_voice": None, "feishin": False, "app": None, "drive": None, "version": None, "updates": False,
                             "update_format": None}]


def test_the_hello_says_what_the_satellite_listens_for(brain, make):
    link, events, messages = make(brain.address, wake_word="Hey Jarvis", wake_stand_in=True)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    assert (brain.hellos[0]["wake_word"], brain.hellos[0]["wake_stand_in"]) == ("Hey Jarvis", True)


def test_the_hello_says_whether_the_satellite_has_a_voice_check(brain, make):
    link, events, messages = make(brain.address, checks_voice=False)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1)
    assert brain.hellos[0]["checks_voice"] is False

    brain.say("listen")
    brain.say("phrase", rate=22050)
    assert wait_for(lambda: len(messages) == 2)
    assert [m[0] for m in messages] == ["listen", "phrase"]

    assert link.send("wake", talked_over=False) is True
    assert wait_for(lambda: "wake" in brain.received)
    link.stop()
    assert not link.connected
    assert events == [True, False]


def test_the_link_reconnects_after_the_brain_goes(brain, make):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    brain.drop_everyone()
    assert wait_for(lambda: events == [True, False, True])
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert link.connected
    # The brain has heard the first hello's word on it already.
    assert [h["unclean"] for h in brain.hellos] == [True, False]
    # And the brain is told only the first is its satellite's first since it started.
    assert [h["fresh"] for h in brain.hellos] == [True, False]


def test_a_stop_just_as_the_brain_accepts_tells_nothing(brain, make):
    # Neither connected nor lost: the satellite never heard it had the brain, so hearing
    # it had lost it at shutdown would be news of nothing.
    link, events, messages = make(brain.address)
    connect = link._connect

    def connect_then_stop():
        connect()
        # As stop() does, but from here, so it comes in just after the brain has
        # accepted the satellite. Joining is the test's to do.
        link._stopping.set()
        link._close()

    link._connect = connect_then_stop
    link.start()
    link._thread.join(timeout=5)
    assert not link._thread.is_alive()
    assert wait_for(lambda: len(brain.hellos) == 1)
    assert events == []
    assert not link.connected


def test_the_brain_can_be_an_ipv6_address_in_brackets(make):
    try:
        brain = FakeBrain(host="::1")
    except OSError:
        pytest.skip("This machine has no IPv6 loopback")
    try:
        link, events, messages = make(brain.address)
        assert link.address == ("::1", brain.port)
        link.start()
        assert wait_for(lambda: events == [True] and len(brain.hellos) == 1)
    finally:
        brain.close()


@pytest.mark.parametrize("address, host, port", [
    ("nova:10400", "nova", 10400),
    # As it always was, so an address which works now still does - the port is after
    # the last colon.
    ("2001:db8::1:10400", "2001:db8::1", 10400),
    ("[2001:db8::1]:10400", "2001:db8::1", 10400),
])
def test_the_address_is_a_name_and_a_port(make, address, host, port):
    link, events, messages = make(address)
    assert link.address == (host, port)


@pytest.mark.parametrize("address", ["nova", "nova:", "nova:port", ":10400", "nova:0", "nova:65536",
                                     "[::1]", "[::1]10400", "[]:10400", "[::1]:"])
def test_an_address_which_cant_be_one_is_refused_naming_the_setting(make, address):
    with pytest.raises(ConfigError, match=rf"backend\.address.*not {re.escape(repr(address))}"):
        make(address)


def test_pings_are_answered_inside_the_link(brain, make, monkeypatch):
    monkeypatch.setattr(satellite_link, "PING_EVERY", 0.05)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: brain.received.count("ping") >= 2)
    assert link.connected
    assert messages == []


def test_refusals_are_logged_once_and_backed_off(make, caplog):
    brain = FakeBrain(refuse=True)
    waits = []

    class Recording(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            return super().wait(timeout)

    try:
        link, events, messages = make(brain.address)
        link._stopping = Recording()
        with caplog.at_level(logging.WARNING):
            link.start()
            assert wait_for(lambda: brain.accepted >= 5)
        link.stop()
    finally:
        brain.close()
    assert len([r for r in caplog.records if "Can't connect" in r.message]) == 1
    assert waits[:4] == pytest.approx([0.02, 0.04, 0.08, 0.08])
    assert events == []


class LettingGo(FakeBrain):
    """A brain which lets each satellite in - and, while at_once is set, lets it go again straight away."""

    at_once = True
    # How many connections it has been given to keep.
    kept = 0

    def _serve(self, sock):
        if not self.at_once:
            self.kept += 1
            return super()._serve(sock)
        stream = sock.makefile("rwb")
        self.streams.append((sock, stream))
        try:
            self.hellos.append(protocol.admit(stream, lambda name: PASSWORD))
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, protocol.ProtocolError, protocol.Refused):
            pass


def test_a_connection_let_go_within_seconds_is_waited_longer_for_each_time(make, asleep):
    # Two computers set up under one name each pushed the other out and were back two
    # seconds later to do it again, for ever: every try was let in, so the wait never grew.
    brain = LettingGo()
    waits = []

    class Recording(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            return super().wait(timeout)

    try:
        link, events, messages = make(brain.address)
        link._stopping = Recording()
        link.start()
        assert wait_for(lambda: len(brain.hellos) >= 5)
        assert waits[:4] == pytest.approx([0.02, 0.04, 0.08, 0.08])

        # One which holds puts the wait back to the first, for when it next goes. The link
        # only connects again once its last connection is over, so one the brain was given
        # to keep is the one it is on.
        brain.at_once = False
        assert wait_for(lambda: brain.kept == 1 and link.connected)
        del waits[:]
        # A minute and more on, awake: it has held - and, nothing having been heard in all
        # that time, the link gives up on it.
        asleep.awake(satellite_link.HELD_AFTER + 1)
        assert wait_for(lambda: waits)
        assert waits[0] == pytest.approx(0.02)
        link.stop()
    finally:
        brain.close()


def test_a_hello_the_brain_refused_doesnt_use_up_the_fresh_one(make):
    # Only a connection which was let in is the first, so the one after a refusal still says so.
    brain = FakeBrain(refuse=True)
    try:
        link, events, messages = make(brain.address)
        link.start()
        assert wait_for(lambda: brain.refused)
        brain.refuse = False
        assert wait_for(lambda: brain.hellos)
        link.stop()
    finally:
        brain.close()
    assert brain.refused[0]["fresh"] is True and brain.hellos[0]["fresh"] is True


def test_an_unreachable_brain_is_logged_once(make, caplog):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    link, events, messages = make(f"127.0.0.1:{port}")
    with caplog.at_level(logging.WARNING):
        link.start()
        time.sleep(0.4)
    link.stop()
    assert len([r for r in caplog.records if "Can't connect" in r.message]) == 1


def cant_connect(caplog):
    """The link's lines saying it can't connect, as logged."""
    return [record.getMessage() for record in caplog.records if record.getMessage().startswith("Can't connect")]


def test_a_wrong_password_is_kept_as_why_and_the_log_says_what_to_do(brain, make, caplog):
    # It was "The brain couldn't prove it knows the password": the brain's fault, by the
    # sound of it, when it is nearly always this satellite's own password.
    told = []
    link, events, messages = make(brain.address, password="some-other-password-entirely",
                                  on_failure=lambda: told.append(link.failure))
    assert link.failure is None
    with caplog.at_level(logging.WARNING):
        link.start()
        assert wait_for(lambda: brain.accepted >= 3)
    assert link.failure == "password"
    # Told once, as it became so, not at every try.
    assert told == ["password"]
    assert cant_connect(caplog) == [
        "Can't connect to the brain at 127.0.0.1 (This satellite's password isn't the one the brain has for it), "
        "and will keep trying. Press New password beside this satellite on the settings page, then run "
        "'bash setup.sh --new-password' here"]


def test_a_computers_log_names_the_file_its_password_goes_in(brain, make, caplog):
    # setup.sh is the Pi's: a PC or a Mac has no such script to run.
    link, events, messages = make(brain.address, password="some-other-password-entirely", machine="mac")
    with caplog.at_level(logging.WARNING):
        link.start()
        assert wait_for(lambda: link.failure == "password")
    assert cant_connect(caplog)[0].endswith(
        f"then put it after NOVA_BACKEND_TOKEN= in {paths.SECRETS_FILE} and restart Nova")


def test_a_name_the_brain_doesnt_know_is_kept_as_why_and_the_log_says_what_to_do(make, caplog):
    brain = FakeBrain(refuse=True)
    try:
        link, events, messages = make(brain.address)
        with caplog.at_level(logging.WARNING):
            link.start()
            assert wait_for(lambda: link.failure == "unknown")
        assert cant_connect(caplog) == [
            "Can't connect to the brain at 127.0.0.1 (The brain doesn't know a satellite called bedroom), "
            f"and will keep trying. Add it on the settings page, under Satellites, or set backend.satellite in "
            f"{paths.CONFIG_FILE} to the name it was added as"]
        # Put right, it connects, and nothing is wrong any more.
        brain.refuse = False
        assert wait_for(lambda: link.connected)
        assert link.failure is None
    finally:
        brain.close()


def test_a_brain_whose_name_isnt_found_is_told_from_one_which_doesnt_answer(make, monkeypatch, caplog):
    # Tailscale switched off is the first, on a computer away from home: the brain's name is one of its.
    def no_such_name(address, timeout=None):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(satellite_link.socket, "create_connection", no_such_name)
    told = []
    link, events, messages = make("nova:10400", on_failure=lambda: told.append(link.failure))
    with caplog.at_level(logging.WARNING):
        link.start()
        assert wait_for(lambda: link.failure == "no_name")
        assert cant_connect(caplog) == [
            "Can't connect to the brain at nova (no computer of that name was found), and will keep trying. "
            f"Check Tailscale is on here, and backend.address in {paths.CONFIG_FILE}"]

        def nobody_home(address, timeout=None):
            raise ConnectionRefusedError(111, "Connection refused")

        monkeypatch.setattr(satellite_link.socket, "create_connection", nobody_home)
        assert wait_for(lambda: link.failure == "no_answer")
    assert told == ["no_name", "no_answer"]
    assert cant_connect(caplog)[1] == ("Can't connect to the brain at nova ([Errno 111] Connection refused), "
                                       "and will keep trying")


def test_a_brain_which_goes_is_why_once_a_try_to_reach_it_again_fails(brain, make, monkeypatch):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    assert link.failure is None

    def nobody_home(address, timeout=None):
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(satellite_link.socket, "create_connection", nobody_home)
    brain.drop_everyone()
    assert wait_for(lambda: link.failure == "no_answer")
    assert not link.connected


@pytest.mark.parametrize("counted", [False, True], ids=["the steady clock stops, as on a Mac",
                                                        "the steady clock runs on, as on Windows"])
def test_a_computer_which_slept_drops_its_dead_connection_and_connects_again_at_once(brain, make, asleep,
                                                                                    monkeypatch, counted):
    # It went on showing the connection it slept with as ready, until a ping met a reset or 15
    # seconds had passed, and then waited before trying again: a press meanwhile was lost.
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 30)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    before = satellite_link.monotonic()
    assert not link.slept_since(before)
    asleep(600, counted)
    # Without the thirty seconds a connection lost any other way waits. The brain notes a
    # hello a moment after it lets the satellite in, so that is waited for too.
    assert wait_for(lambda: events == [True, False, True] and len(brain.hellos) == 2, seconds=3)
    assert link.slept_since(before)
    # Not since it was noticed, though.
    assert not link.slept_since(satellite_link.monotonic())


def test_a_wake_shorter_than_the_wait_after_a_sleep_makes_no_try(brain, make, asleep, monkeypatch):
    # A sleeping laptop wakes by itself many times a day, for a second or two with nobody at
    # it, and the link tried the brain in every one: a connection made to be given up on.
    # A wait of three pieces, each a length which adds up exactly.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 0.375)
    monkeypatch.setattr(satellite_link, "WAKE_LOOK", 0.125)
    link, events, messages = make(brain.address)
    pieces, tried = [], []

    class Nudge(threading.Event):
        def wait(self, timeout=None):
            # How many connections the brain has had as each piece of the wait begins.
            tried.append(len(brain.hellos))
            pieces.append(timeout)
            if len(pieces) == 1:
                # Asleep again part way through the wait, and awake once more - on the link's
                # own thread, so no clock decides whether the test gets there in time.
                asleep(600)
            return super().wait(timeout)

    link._nudge = Nudge()
    link.start()
    assert wait_for(lambda: events == [True] and len(brain.hellos) == 1)
    asleep(600)
    assert wait_for(lambda: events == [True, False, True] and len(brain.hellos) == 2, seconds=5)
    # The sleep in its first piece started the wait again, so four pieces and not three, though
    # the two wakes together were longer than it - and the brain wasn't tried until the last was over.
    assert pieces == pytest.approx([0.125] * 4)
    assert tried == [1, 1, 1, 1]


@pytest.mark.parametrize("noticed_by", ["the link's own thread", "whoever hurries it"])
def test_a_link_hurried_inside_its_wait_after_a_sleep_tries_at_once(brain, make, asleep, monkeypatch, noticed_by):
    # The wait is for wakes nobody is at. What the user does never waits on it.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 30)
    if noticed_by == "whoever hurries it":
        # A read long enough that the link's own thread hasn't met the sleep by then.
        monkeypatch.setattr(satellite_link, "SOCKET_TIMEOUT", 5)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    time.sleep(0.2)
    before = satellite_link.monotonic()
    asleep(600)
    if noticed_by == "the link's own thread":
        assert wait_for(lambda: events == [True, False])
    else:
        assert link.slept_since(before)
    time.sleep(0.3)
    assert len(brain.hellos) == 1
    link.hurry()
    assert wait_for(lambda: events == [True, False, True], seconds=3)


def test_a_link_hurried_goes_on_trying_at_the_first_wait_while_somebody_is_there(brain, make, asleep, monkeypatch):
    # A press hurried only the link's first try. Each one which failed after it was waited
    # twice as long for, so the tries soon ran past the ten seconds the press waits.
    link, events, messages = make(brain.address)
    waits = []

    class Recording(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            return super().wait(timeout)

    link._stopping = Recording()
    link.start()
    assert wait_for(lambda: events == [True])

    def no_network(address, timeout=None):
        raise socket.timeout("timed out")

    monkeypatch.setattr(satellite_link.socket, "create_connection", no_network)
    asleep(600)
    # Left to itself, it backs off to its longest wait.
    assert wait_for(lambda: waits[-2:] == [0.08, 0.08])

    link.hurry()
    told = len(waits)
    assert wait_for(lambda: len(waits) >= told + 7)
    # But for a wait already begun, or chosen, as it was hurried.
    assert waits[told + 2:told + 7] == pytest.approx([0.02] * 5)

    # Ten seconds on, awake, nobody is waiting on it any more, and it backs off as it did.
    asleep.awake(satellite_link.HURRIED_FOR + 1)
    later = len(waits)
    assert wait_for(lambda: len(waits) >= later + 6)
    assert waits[later + 3:later + 6] == pytest.approx([0.08] * 3)


def test_stopping_inside_the_wait_after_a_sleep_stops_at_once(brain, make, asleep, monkeypatch):
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 30)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    asleep(600)
    assert wait_for(lambda: events == [True, False])
    time.sleep(0.2)
    stopping = threading.Thread(target=link.stop, daemon=True)
    stopping.start()
    stopping.join(timeout=5)
    assert not stopping.is_alive()


def test_a_computer_which_wakes_while_waiting_to_try_again_tries_at_once(make, asleep, monkeypatch):
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 30)
    monkeypatch.setattr(satellite_link, "RETRY_LONGEST", 30)
    monkeypatch.setattr(satellite_link, "WAKE_LOOK", 0.05, raising=False)
    tries = []

    def nobody_home(address, timeout=None):
        tries.append(address)
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(satellite_link.socket, "create_connection", nobody_home)
    link, events, messages = make("nova:10400")
    link.start()
    assert wait_for(lambda: len(tries) == 1)
    time.sleep(0.2)
    # Thirty seconds to wait, awake.
    assert len(tries) == 1
    asleep(600)
    assert wait_for(lambda: len(tries) == 2, seconds=3)


def link_lines(caplog, level=logging.INFO):
    """What the link has logged at a level or above, as (level, line)."""
    return [(record.levelno, record.getMessage()) for record in caplog.records
            if record.name == "voice_assistant.satellite_link" and record.levelno >= level]


@pytest.mark.parametrize("counted", [False, True], ids=["the steady clock stops, as on a Mac",
                                                        "the steady clock runs on, as on Windows"])
def test_a_sleep_is_one_line_saying_how_long_and_no_warning(brain, make, asleep, caplog, counted):
    # Every sleep was two or three warnings - "Lost the brain", "Couldn't send 'ping'" with a
    # raw error number, "Can't connect" - which was every warning a laptop ever logged.
    link, events, messages = make(brain.address)
    with caplog.at_level(logging.INFO, logger="voice_assistant.satellite_link"):
        link.start()
        assert wait_for(lambda: events == [True])
        caplog.clear()
        asleep(42 * 60, counted)
        assert wait_for(lambda: events == [True, False, True], seconds=3)
    assert link_lines(caplog) == [
        (logging.INFO, "The computer slept for about 42 minutes, so its connection to the brain is made again"),
        (logging.INFO, "Connected to the brain at 127.0.0.1")]


def test_tries_which_fail_as_the_computer_wakes_are_warned_of_only_if_they_go_on(brain, make, asleep,
                                                                                 monkeypatch, caplog):
    # The network takes a few seconds to come back, which is no fault. A brain still out of
    # reach after that is one, and is said again as one, once.
    link, events, messages = make(brain.address)
    link.start()
    # Connected, which is logged a moment before it is told.
    assert wait_for(lambda: events == [True])

    def no_network(address, timeout=None):
        raise socket.timeout("timed out")

    monkeypatch.setattr(satellite_link.socket, "create_connection", no_network)
    with caplog.at_level(logging.INFO, logger="voice_assistant.satellite_link"):
        # Whatever was caught of the connection being made, where another test has left
        # the log taking INFO: only what follows the sleep is looked at.
        caplog.clear()
        asleep(600)
        assert wait_for(lambda: len(cant_connect(caplog)) == 1)
        # The half minute is nowhere near over, so nothing more can come yet.
        assert link_lines(caplog) == [
            (logging.INFO, "The computer slept for about 10 minutes, so its connection to the brain is made again"),
            (logging.INFO, "Can't connect to the brain at 127.0.0.1 (timed out), and will keep trying")]
        # Half a minute on, awake, and still failing.
        asleep.awake(satellite_link.WAKING_FOR + 1)
        assert wait_for(lambda: len(cant_connect(caplog)) == 2)
        time.sleep(0.3)
    # Once more, as a warning, and then no more of it.
    assert link_lines(caplog)[2:] == [
        (logging.WARNING, "Can't connect to the brain at 127.0.0.1 (timed out), and will keep trying")]


def test_a_connection_the_link_closed_itself_is_told_once(brain, make, monkeypatch, caplog):
    # A send which failed closed the socket, and the reading thread then tripped over the
    # closed one: one event, two warnings, the second "Bad file descriptor".
    link, events, messages = make(brain.address)
    real_send = satellite_link.send

    def send_failing_for_wake(stream, kind, payload=b"", /, **fields):
        if kind == "wake":
            raise BrokenPipeError("Broken pipe")
        real_send(stream, kind, payload, **fields)

    monkeypatch.setattr(satellite_link, "send", send_failing_for_wake)
    link.start()
    assert wait_for(lambda: link.connected)
    with caplog.at_level(logging.WARNING, logger="voice_assistant.satellite_link"):
        assert link.send("wake", talked_over=False) is False
        assert wait_for(lambda: events == [True, False, True])
    assert link_lines(caplog, logging.WARNING) == [
        (logging.WARNING, "Couldn't send 'wake' to the brain (Broken pipe), so the connection is closed")]


def test_a_brain_lost_while_awake_is_still_a_warning(brain, make, caplog):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    with caplog.at_level(logging.WARNING, logger="voice_assistant.satellite_link"):
        brain.drop_everyone()
        assert wait_for(lambda: events == [True, False, True])
    # One warning. Its reason is whichever way the socket said it: closed, or reset.
    (lost,) = link_lines(caplog, logging.WARNING)
    assert lost[1].startswith("Lost the brain at 127.0.0.1 (")


@pytest.mark.parametrize("seconds, words", [(12, "12 seconds"), (59.6, "1 minute"), (60, "1 minute"),
                                            (42 * 60, "42 minutes"), (3600, "1 hour"), (7.6 * 3600, "8 hours")])
def test_a_sleeps_length_is_said_in_its_largest_unit(seconds, words):
    assert satellite_link._how_long(seconds) == words


def test_the_hello_after_a_sleep_says_the_computer_slept_and_the_next_doesnt(brain, make, asleep):
    # So the brain can tell a satellite which went to sleep from one whose link only blinked.
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1 and link.connected)
    asleep(600)
    assert wait_for(lambda: len(brain.hellos) == 2 and link.connected)
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 3)
    assert [hello["slept"] for hello in brain.hellos] == [False, True, False]


def test_a_hello_the_brain_refused_doesnt_use_up_the_word_that_it_slept(make, asleep):
    # Only a connection which was let in has told the brain, as with its first since it started.
    brain = FakeBrain(refuse=True)
    try:
        link, events, messages = make(brain.address)
        link.start()
        assert wait_for(lambda: brain.refused)
        asleep(600)
        assert wait_for(lambda: brain.refused[-1].get("slept") is True)
        brain.refuse = False
        assert wait_for(lambda: brain.hellos)
        link.stop()
    finally:
        brain.close()
    assert "slept" not in brain.refused[0]
    assert brain.hellos[0]["slept"] is True


def test_a_nap_too_short_for_the_brain_to_give_up_leaves_the_connection(brain, make, asleep):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    before = satellite_link.monotonic()
    asleep(5)
    time.sleep(0.3)
    assert events == [True] and link.connected
    assert not link.slept_since(before)


def test_a_send_into_a_connection_the_computer_slept_with_isnt_made(brain, make, asleep, monkeypatch):
    # Whichever thread first looks notices, and a press just after waking sends before the
    # link's own thread has looked.
    monkeypatch.setattr(satellite_link, "SOCKET_TIMEOUT", 5)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    # Let the link's thread settle into its five-second read.
    time.sleep(0.2)
    asleep(600)
    assert link.send("wake", talked_over=False) is False
    assert "wake" not in brain.received
    # And the link's thread is woken by it, to connect again.
    assert wait_for(lambda: events == [True, False, True], seconds=3)


def test_a_sleep_one_thread_is_part_way_through_noticing_is_whole_to_the_next(brain, make, asleep, monkeypatch):
    # A press looked just as the link's own thread had found the sleep and not yet closed the
    # connection: it was told of a sleep and shown a connection, and sent into it.
    monkeypatch.setattr(satellite_link, "SOCKET_TIMEOUT", 5)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: events == [True])
    # Let the link's thread settle into its five-second read.
    time.sleep(0.2)
    close = link._close_locked
    closing, let_close = threading.Event(), threading.Event()

    def close_once_let(*arguments, **named):
        closing.set()
        let_close.wait(5)
        close(*arguments, **named)

    link._close_locked = close_once_let
    before = satellite_link.monotonic()
    asleep(600)
    first = threading.Thread(target=link.slept_since, args=(before,), daemon=True)
    first.start()
    assert closing.wait(5)
    seen = []
    second = threading.Thread(target=lambda: seen.append((link.slept_since(before), link.connected)), daemon=True)
    second.start()
    time.sleep(0.2)
    let_close.set()
    for thread in (first, second):
        thread.join(5)
        assert not thread.is_alive()
    assert seen == [(True, False)]


def test_a_handler_which_takes_long_is_not_a_sleep(brain, make, asleep):
    # Nothing says how long a handler may take, so only a clock which stopped could show a
    # sleep in one - and here both ran on, as they do through a slow handler.
    link, events, messages = make(brain.address)
    link._on_message = lambda message, payload: asleep(12, counted=True)
    link.start()
    assert wait_for(lambda: events == [True])
    before = satellite_link.monotonic()
    brain.say("listen")
    time.sleep(0.3)
    assert not link.slept_since(before)
    assert link.connected


def test_the_sleep_watch_gives_a_sleep_once_and_only_past_what_the_wait_could_take(asleep):
    watch = satellite_link.SleepWatch()
    watch.waiting(2.0)
    asleep(9)
    assert watch.slept() == 0.0
    asleep(600)
    assert watch.slept() == pytest.approx(609, abs=1)
    # Given once.
    assert watch.slept() == 0.0

    # Where the steady clock counts the sleep too, the wait's own length is all it could have taken awake.
    watch.waiting(2.0)
    asleep(600, counted=True)
    assert watch.slept() == pytest.approx(598, abs=1)

    # With no telling how long, only a steady clock which stopped shows it.
    watch.waiting()
    asleep(600, counted=True)
    assert watch.slept() == 0.0
    asleep(600)
    assert watch.slept() == pytest.approx(600, abs=1)

    # A sleep nobody asked about before the next wait began is not forgotten with the wait.
    watch.waiting(2.0)
    asleep(600)
    watch.waiting(2.0)
    assert watch.slept() == pytest.approx(600, abs=1)
    assert watch.slept() == 0.0


def test_the_clock_which_counts_sleep_is_linuxs_own_where_there_is_one(monkeypatch):
    # The wall clock would do, but a Pi with no battery has it put right by hours as it starts,
    # which is no sleep.
    if hasattr(time, "CLOCK_BOOTTIME"):
        assert satellite_link._through_sleep() == pytest.approx(time.clock_gettime(time.CLOCK_BOOTTIME), abs=1)
    monkeypatch.setattr(satellite_link, "_BOOTTIME", None)
    assert satellite_link._through_sleep() == pytest.approx(time.time(), abs=1)


def test_nothing_heard_for_15_seconds_counts_as_dropped(make, monkeypatch):
    brain = FakeBrain(answer_pings=False)
    now = [1000.0]
    monkeypatch.setattr(satellite_link, "monotonic", lambda: now[0])
    try:
        link, events, messages = make(brain.address)
        link.start()
        assert wait_for(lambda: link.connected)
        now[0] += 14.0
        time.sleep(0.2)
        assert link.connected
        now[0] += 1.5
        assert wait_for(lambda: events[:2] == [True, False])
    finally:
        brain.close()


def test_a_message_which_keeps_arriving_is_never_taken_for_silence(make, monkeypatch):
    # An update's chunk over a slow link: a quarter of a megabyte which takes far longer than the
    # silence the link allows to arrive, but a little of it comes in every moment.
    monkeypatch.setattr(satellite_link, "SILENT_FOR", 0.5)
    brain = FakeBrain(answer_pings=False)
    try:
        link, events, messages = make(brain.address)
        link.start()
        assert wait_for(lambda: link.connected)
        sock, _ = brain.streams[-1]
        chunk = bytes(range(256)) * 256
        whole = b'{"type": "update_chunk", "id": "update-1", "index": 0, "bytes": %d}\n' % len(chunk) + chunk
        for start in range(0, len(whole), 2048):
            sock.sendall(whole[start:start + 2048])
            time.sleep(0.05)
        assert wait_for(lambda: messages)
        [(kind, payload)] = messages
        same = payload == chunk
        assert kind == "update_chunk" and same
        # Connected all along: the 1.6 seconds it took never counted as silence.
        assert events == [True] and link.connected
    finally:
        brain.close()


def test_a_brain_gone_silent_is_logged_as_silent(make, monkeypatch, caplog):
    # It was logged as "The connection was closed", which it never was.
    brain = FakeBrain(answer_pings=False)
    now = [1000.0]
    monkeypatch.setattr(satellite_link, "monotonic", lambda: now[0])
    try:
        link, events, messages = make(brain.address)
        with caplog.at_level(logging.WARNING):
            link.start()
            assert wait_for(lambda: link.connected)
            now[0] += 15.5
            assert wait_for(lambda: events[:2] == [True, False])
    finally:
        brain.close()

    lost = [record.message for record in caplog.records if record.message.startswith("Lost the brain")]
    assert lost[0] == "Lost the brain at 127.0.0.1 (Nothing heard from the brain for 15 seconds)"


def test_send_says_false_while_not_connected(brain, make):
    link, events, messages = make(brain.address)
    assert link.send("wake") is False
    link.start()
    assert wait_for(lambda: link.connected)
    assert link.send("wake") is True
    link.stop()
    assert link.send("wake") is False


def test_a_message_can_carry_a_field_named_kind(brain, make):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    assert link.send("note", kind="reply") is True
    # The field as well as the message's own type, which shares its name with send's.
    assert wait_for(lambda: ({"type": "note", "kind": "reply"}, b"") in brain.messages)


def test_a_send_which_fails_gives_up_on_the_connection_and_connects_again(brain, make, monkeypatch, caplog):
    link, events, messages = make(brain.address)
    real_send = satellite_link.send

    def send_failing_for_wake(stream, kind, payload=b"", /, **fields):
        if kind == "wake":
            raise BrokenPipeError("Broken pipe")
        real_send(stream, kind, payload, **fields)

    monkeypatch.setattr(satellite_link, "send", send_failing_for_wake)
    link.start()
    assert wait_for(lambda: link.connected)
    with caplog.at_level(logging.WARNING):
        assert link.send("wake", talked_over=False) is False
    assert not link.connected
    assert "Couldn't send 'wake' to the brain (Broken pipe)" in caplog.text
    assert wait_for(lambda: events == [True, False, True] and len(brain.hellos) == 2)


def test_a_send_to_a_brain_which_has_stopped_reading_gives_up_in_time(make, caplog):
    # Rather than waiting for the brain for good, with the lock held, so nothing else
    # could be sent either.
    brain = FakeBrain(reading=False)
    try:
        link, events, messages = make(brain.address)
        link.start()
        assert wait_for(lambda: events == [True])
        audio = bytes(protocol.MAX_AUDIO)
        took = []

        def send_until_one_fails():
            for _ in range(100):
                started = time.monotonic()
                if not link.send("audio", audio):
                    took.append(time.monotonic() - started)
                    return

        with caplog.at_level(logging.WARNING):
            # On a thread of its own, so a send which waited for good couldn't hold up
            # the tests after this one.
            sending = threading.Thread(target=send_until_one_fails, daemon=True)
            sending.start()
            sending.join(timeout=5)
            assert not sending.is_alive()
        assert len(took) == 1 and took[0] < 1
        assert "Couldn't send 'audio' to the brain (timed out)" in caplog.text
        assert wait_for(lambda: events[:2] == [True, False])
    finally:
        brain.close()


def test_messages_sent_from_several_threads_at_once_arrive_whole(brain, make):
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    # Each far bigger than what the socket holds, so it takes many writes, which could
    # interleave with another thread's without the link's lock. With the real timeout
    # rather than the quick one, as how fast the brain reads isn't what's tested.
    link._socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
    link._socket.settimeout(2.0)
    audio = bytes(range(256)) * (protocol.MAX_AUDIO // 256)
    sent = []

    def send_five(sender):
        for number in range(5):
            sent.append(link.send("audio", audio, sender=sender, number=number))

    senders = [threading.Thread(target=send_five, args=(sender,), daemon=True) for sender in range(4)]
    for thread in senders:
        thread.start()
    for thread in senders:
        thread.join(timeout=5)
        assert not thread.is_alive()

    def arrived():
        return [(message, payload) for message, payload in brain.messages if message["type"] == "audio"]

    assert sent == [True] * 20
    assert wait_for(lambda: len(arrived()) == 20)
    assert sorted((message["sender"], message["number"]) for message, _ in arrived()) == [
        (sender, number) for sender in range(4) for number in range(5)]
    assert all(payload == audio for _, payload in arrived())
    assert link.connected


def test_handlers_which_raise_are_logged_and_the_link_goes_on(brain, make, caplog):
    link, events, messages = make(brain.address)
    handled = []

    def on_message(message, payload):
        handled.append(message["type"])
        if message["type"] == "listen":
            raise RuntimeError("Can't listen")

    def on_connected(connected):
        events.append(connected)
        raise RuntimeError("Can't tell")

    link._on_message = on_message
    link._on_connected = on_connected
    with caplog.at_level(logging.ERROR):
        link.start()
        assert wait_for(lambda: events == [True])
        brain.say("listen")
        brain.say("phrase", rate=22050)
        assert wait_for(lambda: handled == ["listen", "phrase"])

    assert link.connected
    assert [record.getMessage() for record in caplog.records] == ["on_connected failed",
                                                                  "Handling 'listen' from the brain failed"]


def test_stopping_while_waiting_to_try_again_stops_at_once(make, monkeypatch):
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 30)
    # In one piece, where it is otherwise cut up to look for a sleep.
    monkeypatch.setattr(satellite_link, "WAKE_LOOK", 30, raising=False)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    waiting = threading.Event()

    class Noting(threading.Event):
        def wait(self, timeout=None):
            if timeout == 30:
                waiting.set()
            return super().wait(timeout)

    link, events, messages = make(f"127.0.0.1:{port}")
    link._stopping = Noting()
    link.start()
    assert waiting.wait(timeout=5)

    started = time.monotonic()
    stopping = threading.Thread(target=link.stop, daemon=True)
    stopping.start()
    stopping.join(timeout=5)
    assert not stopping.is_alive()
    # Not the thirty seconds it was waiting.
    assert time.monotonic() - started < 1


def test_pings_go_out_while_the_brain_keeps_talking(brain, make, monkeypatch):
    monkeypatch.setattr(satellite_link, "PING_EVERY", 0.1)
    link, events, messages = make(brain.address)
    link.start()
    assert wait_for(lambda: link.connected)
    # Pieces arriving faster than the socket timeout, so no read ever times out.
    for _ in range(40):
        brain.say("stream_audio", id="a")
        time.sleep(0.01)
    assert brain.received.count("ping") >= 2


# The stream

def loopback():
    """Both ends of a real connection on this machine: the far end's socket, and a Stream on the near end's."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        far = socket.create_connection(listener.getsockname(), timeout=5)
        near, _ = listener.accept()
    near.settimeout(5)
    return far, Stream(near)


def arrived(stream):
    """Waits until there's something to read on the stream's socket - more bytes, or the end."""
    assert select.select([stream._socket], [], [], 5)[0]


def test_a_message_split_across_a_quiet_moment_arrives_whole():
    # A read which times out keeps what it had, and carries on once when_idle has looked
    # at the clock - where socket.makefile's would leave its file unusable.
    far, stream = loopback()
    stream._socket.settimeout(0.05)
    rest = [b'dio", "bytes": 4}\n12', b"34"]
    quiet, heard = [], []

    def when_idle():
        quiet.append(True)
        if rest:
            far.sendall(rest.pop(0))
        elif len(quiet) > 100:
            raise TimeoutError("The rest of the message never came")

    stream.when_idle = when_idle
    stream.when_heard = lambda: heard.append(True)
    far.sendall(b'{"type": "au')

    assert protocol.receive(stream) == ({"type": "audio", "bytes": 4}, b"1234")
    assert len(quiet) >= 2
    # Once for each of the three times bytes arrived.
    assert len(heard) == 3
    far.close()
    stream._socket.close()


def test_a_line_is_read_no_further_than_its_limit():
    far, stream = loopback()
    far.sendall(b"abcdef\n" + b"x" * 10)
    # The end of the line is past the limit.
    assert stream.readline(3) == b"abc"
    assert stream.readline() == b"def\n"
    # No end of the line at all, but the limit's worth is there.
    assert stream.readline(4) == b"xxxx"
    assert stream.readline(6) == b"xxxxxx"

    # So a message's line which is too long is found out without reading all of it.
    far.sendall(b"y" * (protocol.MAX_LINE + 10) + b"\n")
    with pytest.raises(protocol.ProtocolError, match="too long"):
        protocol.receive(stream)
    far.close()
    stream._socket.close()


def test_a_message_cut_short_by_a_hang_up_is_never_taken_for_a_whole_one():
    far, stream = loopback()
    far.sendall(b'{"type": "audio", "bytes": 10}\n12345')
    far.close()
    with pytest.raises(ConnectionError, match="part way through"):
        protocol.receive(stream)
    stream._socket.close()

    far, stream = loopback()
    far.sendall(b'{"type": "au')
    far.close()
    with pytest.raises(protocol.ProtocolError, match="cut short"):
        protocol.receive(stream)
    stream._socket.close()


def test_the_stream_tells_a_hang_up_without_waiting():
    far, stream = loopback()
    started = time.monotonic()
    assert stream.hung_up() is False
    # Not the socket's five seconds, and the timeout is left as it was.
    assert time.monotonic() - started < 1
    assert stream._socket.gettimeout() == 5

    far.sendall(b'{"type": "hello"}\n')
    far.close()
    assert protocol.receive(stream)[0]["type"] == "hello"
    arrived(stream)
    assert stream.hung_up() is True
    assert stream._socket.gettimeout() == 5
    stream._socket.close()


def test_the_stream_takes_a_reset_for_a_hang_up():
    far, stream = loopback()
    # Closing with no time to linger resets the connection rather than closing it.
    far.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    far.close()
    arrived(stream)
    assert stream.hung_up() is True
    assert stream._socket.gettimeout() == 5
    stream._socket.close()


def test_the_stream_doesnt_take_bytes_still_to_read_for_a_hang_up():
    far, stream = loopback()
    # Both in one go, so the second is read into the stream's buffer with the first -
    # with the hang-up behind it on the socket.
    far.sendall(b'{"type": "hello"}\n{"type": "ping"}\n')
    far.close()
    assert protocol.receive(stream)[0]["type"] == "hello"
    assert stream._buffer
    arrived(stream)
    assert stream.hung_up() is False
    assert protocol.receive(stream)[0]["type"] == "ping"
    assert stream.hung_up() is True
    stream._socket.close()

    # And still on the socket, unread, ahead of the hang-up.
    far, stream = loopback()
    far.sendall(b"{")
    far.close()
    arrived(stream)
    assert stream.hung_up() is False
    assert stream.read(1) == b"{"
    arrived(stream)
    assert stream.hung_up() is True
    stream._socket.close()


def test_the_link_says_its_version_and_keeps_the_nonces(brain, make):
    link, events, messages = make(brain.address, version="d" * 40, update_format="bundle")
    assert link.nonces is None
    link.start()
    assert wait_for(lambda: len(brain.hellos) == 1 and link.connected)
    hello = brain.hellos[0]
    assert (hello["version"], hello["updates"], hello["update_format"]) == ("d" * 40, True, "bundle")
    assert link.nonces == hello["nonces"]
    first = link.nonces
    brain.drop_everyone()
    assert wait_for(lambda: len(brain.hellos) == 2 and link.nonces == brain.hellos[1]["nonces"])
    # Each connection has its own, which is what ties an update to one.
    assert link.nonces != first
    link.stop()
    assert link.nonces is None
